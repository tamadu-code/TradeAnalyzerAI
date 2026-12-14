from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from src.config import TradeManagementConfig
from src.engine.indicators import IncrementalATR, IncrementalEMA
from src.models import Candle, Direction, TradeSignal


@dataclass(frozen=True)
class ForexSessionConfig:
    """Deterministic institutional Forex Session-Sweep (Judas Swing / PDH-PDL) config."""

    asian_start_utc: int = 0
    asian_end_utc: int = 7        # Asian range locked at 07:00 UTC (London Open)
    killzone_start_utc: int = 7   # London + NY active window
    killzone_end_utc: int = 16    # Stop taking new entries after 16:00 UTC
    atr_period: int = 14
    min_sweep_atr: float = 0.15   # Sweep must pierce at least 0.15 * M5 ATR past level
    min_rejection_body_ratio: float = 0.30
    use_h1_trend_filter: bool = False  # Pure session mean-reversion vs H1 EMA trend filter
    h1_ema_fast: int = 20
    h1_ema_slow: int = 50
    sl_buffer_atr: float = 0.30
    min_sl_atr: float = 0.8
    max_sl_atr: float = 8.0
    max_trades_per_day: int = 1


class ForexSessionSweepEngine:
    """Zero-lookahead Forex Session-Sweep Engine (Asian High/Low + Previous Day High/Low).

    Exposes the exact same `on_h1_close` / `on_m15_close` / `on_m5_close` interface as
    `LSFEngine`, so it plugs directly into `BacktestSimulator` and `LiveLSFScanner`.
    """

    def __init__(
        self,
        symbol: str,
        fx_config: ForexSessionConfig | None = None,
        tm_config: TradeManagementConfig | None = None,
    ) -> None:
        self.symbol = symbol
        self.fx = fx_config or ForexSessionConfig()
        self.tm = tm_config or TradeManagementConfig(tp1_r=1.0, tp2_r=2.0)

        self.m5_atr = IncrementalATR(period=self.fx.atr_period)
        self.h1_ema_fast = IncrementalEMA(self.fx.h1_ema_fast)
        self.h1_ema_slow = IncrementalEMA(self.fx.h1_ema_slow)

        self._cur_day: str | None = None
        self._cur_day_high: float | None = None
        self._cur_day_low: float | None = None
        self._pdh: float | None = None
        self._pdl: float | None = None

        self._asian_high: float | None = None
        self._asian_low: float | None = None
        self._asian_locked: bool = False

        self._swept_high_extreme: float | None = None
        self._swept_high_label: str | None = None
        self._swept_low_extreme: float | None = None
        self._swept_low_label: str | None = None
        self._trades_today: int = 0

    @property
    def h1_bias(self) -> Direction:
        f, s = self.h1_ema_fast.value, self.h1_ema_slow.value
        if f is None or s is None:
            return Direction.NEUTRAL
        if f > s:
            return Direction.LONG
        if f < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    def on_h1_close(self, h1_candle: Candle) -> Direction:
        self.h1_ema_fast.update(h1_candle.close)
        self.h1_ema_slow.update(h1_candle.close)
        return self.h1_bias

    def on_m15_close(self, m15_candle: Candle) -> list:
        # Session levels are tracked at M5 precision for zero delay at 07:00 UTC
        return []

    def on_m5_close(self, m5_candle: Candle) -> TradeSignal | None:
        atr = self.m5_atr.update(m5_candle)
        dt = datetime.fromtimestamp(m5_candle.epoch, tz=timezone.utc)
        day_str = dt.strftime("%Y-%m-%d")
        hour = dt.hour

        # Roll UTC day: promote completed day's high/low into PDH/PDL
        if self._cur_day is None:
            self._cur_day = day_str
        elif day_str != self._cur_day:
            self._pdh = self._cur_day_high
            self._pdl = self._cur_day_low
            self._cur_day = day_str
            self._cur_day_high = None
            self._cur_day_low = None
            self._asian_high = None
            self._asian_low = None
            self._asian_locked = False
            self._swept_high_extreme = None
            self._swept_high_label = None
            self._swept_low_extreme = None
            self._swept_low_label = None
            self._trades_today = 0

        # Track running day high/low
        self._cur_day_high = m5_candle.high if self._cur_day_high is None else max(self._cur_day_high, m5_candle.high)
        self._cur_day_low = m5_candle.low if self._cur_day_low is None else min(self._cur_day_low, m5_candle.low)

        # Build Asian session range (00:00 - 06:55 UTC)
        if self.fx.asian_start_utc <= hour < self.fx.asian_end_utc:
            self._asian_high = m5_candle.high if self._asian_high is None else max(self._asian_high, m5_candle.high)
            self._asian_low = m5_candle.low if self._asian_low is None else min(self._asian_low, m5_candle.low)
            return None

        if hour >= self.fx.asian_end_utc and not self._asian_locked:
            self._asian_locked = True

        # Only trade inside London + NY Killzone and respect daily cap
        if not (self.fx.killzone_start_utc <= hour < self.fx.killzone_end_utc):
            return None
        if self._trades_today >= self.fx.max_trades_per_day:
            return None
        if atr is None or atr <= 0:
            return None

        # Collect active ceiling (BSL) and floor (SSL) session levels
        high_levels: list[tuple[str, float]] = []
        low_levels: list[tuple[str, float]] = []
        if self._asian_high is not None:
            high_levels.append(("Asian High", self._asian_high))
        if self._pdh is not None:
            high_levels.append(("Previous Day High", self._pdh))
        if self._asian_low is not None:
            low_levels.append(("Asian Low", self._asian_low))
        if self._pdl is not None:
            low_levels.append(("Previous Day Low", self._pdl))

        min_pierce = self.fx.min_sweep_atr * atr

        # 1. Check SELL setup: sweep above Asian High or Previous Day High + bearish snap-back close inside
        for label, lvl in high_levels:
            if m5_candle.high >= lvl + min_pierce:
                if self._swept_high_extreme is None or m5_candle.high > self._swept_high_extreme:
                    self._swept_high_extreme = m5_candle.high
                    self._swept_high_label = label

        if (
            self._swept_high_extreme is not None
            and self._swept_high_label is not None
            and m5_candle.is_bearish
            and m5_candle.body_ratio >= self.fx.min_rejection_body_ratio
        ):
            ref_lvl = dict(high_levels).get(self._swept_high_label)
            if ref_lvl is not None and m5_candle.close < ref_lvl:
                if not self.fx.use_h1_trend_filter or self.h1_bias in (Direction.SHORT, Direction.NEUTRAL):
                    sig = self._build_signal(
                        direction=Direction.SHORT,
                        m5_candle=m5_candle,
                        sweep_extreme=self._swept_high_extreme,
                        level_label=self._swept_high_label,
                        level_price=ref_lvl,
                        atr=atr,
                    )
                    if sig is not None:
                        self._trades_today += 1
                        self._swept_high_extreme = None
                        return sig

        # 2. Check BUY setup: sweep below Asian Low or Previous Day Low + bullish snap-back close inside
        for label, lvl in low_levels:
            if m5_candle.low <= lvl - min_pierce:
                if self._swept_low_extreme is None or m5_candle.low < self._swept_low_extreme:
                    self._swept_low_extreme = m5_candle.low
                    self._swept_low_label = label

        if (
            self._swept_low_extreme is not None
            and self._swept_low_label is not None
            and m5_candle.is_bullish
            and m5_candle.body_ratio >= self.fx.min_rejection_body_ratio
        ):
            ref_lvl = dict(low_levels).get(self._swept_low_label)
            if ref_lvl is not None and m5_candle.close > ref_lvl:
                if not self.fx.use_h1_trend_filter or self.h1_bias in (Direction.LONG, Direction.NEUTRAL):
                    sig = self._build_signal(
                        direction=Direction.LONG,
                        m5_candle=m5_candle,
                        sweep_extreme=self._swept_low_extreme,
                        level_label=self._swept_low_label,
                        level_price=ref_lvl,
                        atr=atr,
                    )
                    if sig is not None:
                        self._trades_today += 1
                        self._swept_low_extreme = None
                        return sig

        return None

    def _build_signal(
        self,
        direction: Direction,
        m5_candle: Candle,
        sweep_extreme: float,
        level_label: str,
        level_price: float,
        atr: float,
    ) -> TradeSignal | None:
        entry = m5_candle.close
        buf = self.fx.sl_buffer_atr * atr
        if direction == Direction.LONG:
            sl = sweep_extreme - buf
            sl_dist = entry - sl
            tp1 = entry + self.tm.tp1_r * sl_dist
            tp2 = entry + self.tm.tp2_r * sl_dist
        else:
            sl = sweep_extreme + buf
            sl_dist = sl - entry
            tp1 = entry - self.tm.tp1_r * sl_dist
            tp2 = entry - self.tm.tp2_r * sl_dist

        if sl_dist < self.fx.min_sl_atr * atr or sl_dist > self.fx.max_sl_atr * atr:
            return None

        close_ep = m5_candle.close_epoch if m5_candle.close_epoch is not None else m5_candle.epoch + 300
        return TradeSignal(
            symbol=self.symbol,
            direction=direction,
            entry_price=entry,
            stop_loss=sl,
            tp1=tp1,
            tp2=tp2,
            timestamp=close_ep,
            reason=f"Forex Session Sweep | {level_label} ({level_price:.5f}) swept & snapped back inside during London/NY",
            order_type="MARKET",
            confluence_score=85,
            metadata={"level_label": level_label, "level_price": level_price, "sweep_extreme": sweep_extreme, "grade": "A+"},
        )
