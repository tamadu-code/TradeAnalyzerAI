from __future__ import annotations

from collections import deque
from datetime import datetime, timezone

from src.config import LSFConfig, TradeManagementConfig
from src.engine.flow import has_fair_value_gap, is_displacement_candle
from src.engine.indicators import IncrementalATR, IncrementalEMA
from src.engine.liquidity import LiquidityTracker
from src.engine.structure import H1StructureTracker, M5StructureTracker
from src.models import Candle, Direction, SweepEvent, TradeSignal


class LSFEngine:
    """Layer 1 — Deterministic L.S.F. (Liquidity, Structure, Flow) Engine.

    Consumes closed H1, M15, and M5 candles incrementally (zero lookahead), grades
    multi-confluence setups (0-100), and emits exact `TradeSignal` objects (MARKET
    or LIMIT_RETRACE) with Entry, SL, TP1, and TP2.
    """

    def __init__(
        self,
        symbol: str,
        lsf_config: LSFConfig,
        tm_config: TradeManagementConfig,
        session_start_utc: int | None = None,
        session_end_utc: int | None = None,
    ) -> None:
        self.symbol = symbol
        self.lsf = lsf_config
        self.tm = tm_config
        self.session_start_utc = session_start_utc
        self.session_end_utc = session_end_utc

        self.h1_structure = H1StructureTracker(lsf_config)
        self.h1_ema_fast = IncrementalEMA(lsf_config.h1_ema_fast)
        self.h1_ema_slow = IncrementalEMA(lsf_config.h1_ema_slow)

        self.m15_liquidity = LiquidityTracker(lsf_config)
        self.m5_structure = M5StructureTracker(lsf_config)
        self.m5_atr = IncrementalATR(period=lsf_config.atr_period)

        self._m5_recent: deque[Candle] = deque(maxlen=3)
        self._pending_sweep: SweepEvent | None = None
        self._bars_since_sweep: int = 0

    @property
    def h1_bias(self) -> Direction:
        return self.h1_structure.bias

    @property
    def h1_ema_trend(self) -> Direction:
        fast = self.h1_ema_fast.value
        slow = self.h1_ema_slow.value
        if fast is None or slow is None:
            return Direction.NEUTRAL
        if fast > slow:
            return Direction.LONG
        if fast < slow:
            return Direction.SHORT
        return Direction.NEUTRAL

    def on_h1_close(self, h1_candle: Candle) -> Direction:
        """Feed one newly closed H1 candle."""
        self.h1_ema_fast.update(h1_candle.close)
        self.h1_ema_slow.update(h1_candle.close)
        return self.h1_structure.update(h1_candle)

    def on_m15_close(self, m15_candle: Candle) -> list[SweepEvent]:
        """Feed one newly closed M15 candle."""
        sweeps = self.m15_liquidity.update(m15_candle)
        if not sweeps:
            return []

        prioritized = sorted(sweeps, key=lambda s: (s.is_equal_level,), reverse=True)
        for sweep in prioritized:
            if self._bias_allows(sweep.direction):
                self._pending_sweep = sweep
                self._bars_since_sweep = 0
                break
        return sweeps

    def on_m5_close(self, m5_candle: Candle) -> TradeSignal | None:
        """Feed one newly closed M5 candle and return a `TradeSignal` if L+S+F align."""
        atr = self.m5_atr.update(m5_candle)
        self._m5_recent.append(m5_candle)
        bos_dir = self.m5_structure.update(m5_candle)

        if self._pending_sweep is None:
            return None

        self._bars_since_sweep += 1
        if self._bars_since_sweep > self.lsf.sweep_validity_m5_bars:
            self._pending_sweep = None
            return None

        close_ep = (
            m5_candle.close_epoch
            if m5_candle.close_epoch is not None
            else m5_candle.epoch + 300
        )

        # 0. UTC Session killzone filter (for Forex pairs)
        if not self._in_active_session(close_ep):
            return None

        sweep = self._pending_sweep
        direction = sweep.direction

        # 1. Re-verify H1 directional bias & optional EMA regime filter
        if not self._bias_allows(direction):
            self._pending_sweep = None
            return None

        if self.lsf.use_h1_ema_filter and self.h1_ema_trend != Direction.NEUTRAL:
            if self.h1_ema_trend != direction:
                self._pending_sweep = None
                return None

        # 2. Structure confirmation: M5 CHoCH / BOS in sweep direction
        if bos_dir != direction:
            return None

        # 3. Flow confirmation: M5 displacement candle (+ optional FVG)
        if not is_displacement_candle(
            candle=m5_candle,
            atr=atr,
            direction=direction,
            min_displacement_atr=self.lsf.min_displacement_atr,
            min_body_ratio=self.lsf.min_body_ratio,
        ):
            return None

        fvg_present = has_fair_value_gap(self._m5_recent, direction)
        if self.lsf.require_fvg and not fvg_present:
            return None

        assert atr is not None and atr > 0

        # 4. Multi-confluence grading (0-100)
        score = self._score_setup(
            sweep=sweep,
            m5_candle=m5_candle,
            atr=atr,
            direction=direction,
            fvg_present=fvg_present,
        )
        if score < self.lsf.min_confluence_score:
            return None

        # 5. Entry price calculation (MARKET vs LIMIT_RETRACE / OTE)
        order_type = "MARKET"
        limit_expiry = 0
        if self.lsf.entry_mode == "LIMIT_RETRACE":
            order_type = "LIMIT"
            limit_expiry = max(1, self.lsf.limit_expiry_m5_bars)
            if direction == Direction.LONG:
                entry = m5_candle.close - (self.lsf.retrace_ratio * m5_candle.body)
            else:
                entry = m5_candle.close + (self.lsf.retrace_ratio * m5_candle.body)
        else:
            entry = m5_candle.close

        sl_buffer = self.lsf.sl_buffer_atr * atr
        if direction == Direction.LONG:
            stop_loss = sweep.sweep_extreme - sl_buffer
            sl_dist = entry - stop_loss
        else:
            stop_loss = sweep.sweep_extreme + sl_buffer
            sl_dist = stop_loss - entry

        if sl_dist <= 0:
            self._pending_sweep = None
            return None
        if sl_dist < self.lsf.min_sl_atr * atr or sl_dist > self.lsf.max_sl_atr * atr:
            self._pending_sweep = None
            return None

        if direction == Direction.LONG:
            tp1 = entry + (self.tm.tp1_r * sl_dist)
            tp2 = entry + (self.tm.tp2_r * sl_dist)
        else:
            tp1 = entry - (self.tm.tp1_r * sl_dist)
            tp2 = entry - (self.tm.tp2_r * sl_dist)

        pool_tag = "EQH/EQL" if sweep.is_equal_level else sweep.pool_kind.value
        grade = "A+" if score >= 85 else ("A" if score >= 75 else "B")
        reason = (
            f"Grade {grade} ({score}/100) | H1={self.h1_bias.value} | "
            f"M15 {pool_tag} sweep @ {sweep.pool_price:.5f} | "
            f"M5 BOS + Flow ({m5_candle.body / atr:.2f}xATR"
            f"{', FVG' if fvg_present else ''}) | {order_type}"
        )

        self._pending_sweep = None
        return TradeSignal(
            symbol=self.symbol,
            direction=direction,
            entry_price=entry,
            stop_loss=stop_loss,
            tp1=tp1,
            tp2=tp2,
            timestamp=close_ep,
            reason=reason,
            order_type=order_type,
            limit_expiry_bars=limit_expiry,
            confluence_score=score,
            metadata={
                "h1_bias": self.h1_bias.value,
                "h1_ema_trend": self.h1_ema_trend.value,
                "pool_kind": sweep.pool_kind.value,
                "pool_price": sweep.pool_price,
                "is_equal_level": sweep.is_equal_level,
                "sweep_extreme": sweep.sweep_extreme,
                "fvg_present": fvg_present,
                "m5_atr": atr,
                "sl_dist_atr": sl_dist / atr,
                "grade": grade,
            },
        )

    def _bias_allows(self, direction: Direction) -> bool:
        if not self.lsf.require_h1_bias:
            return True
        return self.h1_bias == direction

    def _in_active_session(self, epoch: int) -> bool:
        if not self.lsf.use_session_filter:
            return True
        if self.session_start_utc is None or self.session_end_utc is None:
            return True
        hour = datetime.fromtimestamp(epoch, tz=timezone.utc).hour
        if self.session_start_utc < self.session_end_utc:
            return self.session_start_utc <= hour < self.session_end_utc
        # Wrap-around session (e.g., 22 -> 6 UTC)
        return hour >= self.session_start_utc or hour < self.session_end_utc

    def _score_setup(
        self,
        sweep: SweepEvent,
        m5_candle: Candle,
        atr: float,
        direction: Direction,
        fvg_present: bool,
    ) -> int:
        # Base score for passing all 3 L.S.F. pillars
        score = 55
        if self.h1_ema_trend == direction:
            score += 15
        elif self.h1_ema_trend == Direction.NEUTRAL:
            score += 10  # Warmup neutrality doesn't penalize early bars
        if sweep.is_equal_level:
            score += 10
        if fvg_present:
            score += 10
        if (m5_candle.body >= 1.4 * atr) and (m5_candle.body_ratio >= 0.62):
            score += 10
        elif m5_candle.body >= 1.15 * atr:
            score += 5
        return min(score, 100)
