from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone

from src.config import TradeManagementConfig
from src.engine.indicators import IncrementalATR, IncrementalEMA
from src.models import Candle, Direction, TradeSignal


class IncrementalADX:
    """O(1) Wilder's Average Directional Index (ADX) with zero lookahead."""

    def __init__(self, period: int = 14) -> None:
        if period < 2:
            raise ValueError("ADX period must be >= 2")
        self.period = period
        self._prev: Candle | None = None
        self._tr_sum = 0.0
        self._plus_dm_sum = 0.0
        self._minus_dm_sum = 0.0
        self._count = 0

        self._smoothed_tr: float | None = None
        self._smoothed_plus_dm: float | None = None
        self._smoothed_minus_dm: float | None = None
        self._dx_seed: list[float] = []
        self._adx: float | None = None

    @property
    def value(self) -> float | None:
        return self._adx

    def update(self, candle: Candle) -> float | None:
        if self._prev is None:
            self._prev = candle
            return None

        up_move = candle.high - self._prev.high
        down_move = self._prev.low - candle.low
        plus_dm = up_move if (up_move > down_move and up_move > 0.0) else 0.0
        minus_dm = down_move if (down_move > up_move and down_move > 0.0) else 0.0
        tr = max(
            candle.high - candle.low,
            abs(candle.high - self._prev.close),
            abs(candle.low - self._prev.close),
        )
        self._prev = candle

        if self._smoothed_tr is None:
            self._tr_sum += tr
            self._plus_dm_sum += plus_dm
            self._minus_dm_sum += minus_dm
            self._count += 1
            if self._count < self.period:
                return None
            self._smoothed_tr = self._tr_sum
            self._smoothed_plus_dm = self._plus_dm_sum
            self._smoothed_minus_dm = self._minus_dm_sum
        else:
            p = float(self.period)
            self._smoothed_tr = self._smoothed_tr - (self._smoothed_tr / p) + tr
            self._smoothed_plus_dm = (
                self._smoothed_plus_dm - (self._smoothed_plus_dm / p) + plus_dm
            )
            self._smoothed_minus_dm = (
                self._smoothed_minus_dm - (self._smoothed_minus_dm / p) + minus_dm
            )

        if self._smoothed_tr <= 0.0:
            dx = 0.0
        else:
            plus_di = 100.0 * (self._smoothed_plus_dm / self._smoothed_tr)
            minus_di = 100.0 * (self._smoothed_minus_dm / self._smoothed_tr)
            di_sum = plus_di + minus_di
            dx = (100.0 * abs(plus_di - minus_di) / di_sum) if di_sum > 0.0 else 0.0

        if self._adx is None:
            self._dx_seed.append(dx)
            if len(self._dx_seed) == self.period:
                self._adx = sum(self._dx_seed) / self.period
        else:
            self._adx = ((self._adx * (self.period - 1)) + dx) / self.period

        return self._adx


class H4CandleAggregator:
    """Zero-lookahead H1 -> H4 UTC bucket aggregator (00, 04, 08, 12, 16, 20 UTC)."""

    BUCKET_SEC = 14400

    def __init__(self) -> None:
        self._bucket: int | None = None
        self._open = 0.0
        self._high = 0.0
        self._low = 0.0
        self._close = 0.0
        self._last_close_ep = 0

    def update(self, h1_candle: Candle) -> list[Candle]:
        """Feed one closed H1 candle; returns 0, 1, or 2 newly closed H4 candles."""
        closed: list[Candle] = []
        h1_ce = h1_candle.close_epoch if h1_candle.close_epoch is not None else h1_candle.epoch + 3600
        bucket = (h1_candle.epoch // self.BUCKET_SEC) * self.BUCKET_SEC

        # If a gap jumped straight into a later 4-hour bucket, emit the previous bucket first
        if self._bucket is not None and bucket > self._bucket:
            closed.append(
                Candle(
                    epoch=self._bucket,
                    open=self._open,
                    high=self._high,
                    low=self._low,
                    close=self._close,
                    timeframe="H4",
                    close_epoch=self._bucket + self.BUCKET_SEC,
                )
            )
            self._bucket = None

        if self._bucket is None:
            self._bucket = bucket
            self._open = h1_candle.open
            self._high = h1_candle.high
            self._low = h1_candle.low
            self._close = h1_candle.close
            self._last_close_ep = h1_ce
        else:
            self._high = max(self._high, h1_candle.high)
            self._low = min(self._low, h1_candle.low)
            self._close = h1_candle.close
            self._last_close_ep = h1_ce

        # Finalize immediately when the 4th hour of the UTC bucket closes
        if h1_ce >= self._bucket + self.BUCKET_SEC:
            closed.append(
                Candle(
                    epoch=self._bucket,
                    open=self._open,
                    high=self._high,
                    low=self._low,
                    close=self._close,
                    timeframe="H4",
                    close_epoch=self._bucket + self.BUCKET_SEC,
                )
            )
            self._bucket = None

        return closed


@dataclass(frozen=True)
class ForexTrendPullbackConfig:
    """Deterministic H4 Trend Continuation + H1/M15 Pullback config (zero-lookahead)."""

    entry_tf: str = "H1"             # "H1" or "M15"
    h4_ema_fast: int = 20
    h4_ema_slow: int = 50
    min_h4_adx: float = 20.0         # Require trending H4 regime (0.0 disables ADX filter)
    entry_ema_period: int = 20
    atr_period: int = 14
    killzone_start_utc: int = 7      # London + NY active window
    killzone_end_utc: int = 17
    pullback_lookback_bars: int = 3  # Recent bars allowed to have tagged the entry EMA
    pullback_atr_tol: float = 0.25   # Pullback zone tolerance around entry EMA
    min_body_ratio: float = 0.40     # Resumption candle body / full range
    require_prior_bar_break: bool = True
    sl_lookback_bars: int = 4        # Swing stop across last N execution-TF bars
    sl_buffer_atr: float = 0.35
    min_sl_atr: float = 1.0
    max_sl_atr: float = 4.5
    max_trades_per_day: int = 2


class ForexTrendPullbackEngine:
    """Zero-lookahead H4 Trend + H1/M15 Pullback Continuation Engine.

    Exposes `on_h1_close` / `on_m15_close` / `on_m5_close` so it plugs directly into
    `BacktestSimulator` without changing the simulator's bar-replay protocol.
    """

    def __init__(
        self,
        symbol: str,
        config: ForexTrendPullbackConfig | None = None,
        tm_config: TradeManagementConfig | None = None,
    ) -> None:
        self.symbol = symbol
        self.cfg = config or ForexTrendPullbackConfig()
        self.tm = tm_config or TradeManagementConfig(
            tp1_r=1.0, tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=2.5
        )
        if self.cfg.entry_tf not in ("H1", "M15"):
            raise ValueError(f"entry_tf must be 'H1' or 'M15', got {self.cfg.entry_tf!r}")

        self._h4_agg = H4CandleAggregator()
        self._h4_ema_fast = IncrementalEMA(self.cfg.h4_ema_fast)
        self._h4_ema_slow = IncrementalEMA(self.cfg.h4_ema_slow)
        self._h4_adx = IncrementalADX(period=14)
        self._last_h4_close: float | None = None

        self._entry_ema = IncrementalEMA(self.cfg.entry_ema_period)
        self._entry_atr = IncrementalATR(period=self.cfg.atr_period)
        buf_size = max(self.cfg.pullback_lookback_bars, self.cfg.sl_lookback_bars, 2) + 1
        self._recent_bars: deque[Candle] = deque(maxlen=buf_size)

        self._cur_day: str | None = None
        self._trades_today = 0
        self._pending_signal: TradeSignal | None = None

    @property
    def h4_trend(self) -> Direction:
        f = self._h4_ema_fast.value
        s = self._h4_ema_slow.value
        adx = self._h4_adx.value
        if f is None or s is None or self._last_h4_close is None:
            return Direction.NEUTRAL
        if self.cfg.min_h4_adx > 0.0 and (adx is None or adx < self.cfg.min_h4_adx):
            return Direction.NEUTRAL
        if f > s and self._last_h4_close > s:
            return Direction.LONG
        if f < s and self._last_h4_close < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    def on_h1_close(self, h1_candle: Candle) -> Direction:
        for h4 in self._h4_agg.update(h1_candle):
            self._h4_ema_fast.update(h4.close)
            self._h4_ema_slow.update(h4.close)
            self._h4_adx.update(h4)
            self._last_h4_close = h4.close

        if self.cfg.entry_tf == "H1":
            sig = self._evaluate_entry_bar(h1_candle)
            if sig is not None:
                self._pending_signal = sig

        return self.h4_trend

    def on_m15_close(self, m15_candle: Candle) -> list:
        if self.cfg.entry_tf == "M15":
            sig = self._evaluate_entry_bar(m15_candle)
            if sig is not None:
                self._pending_signal = sig
        return []

    def on_m5_close(self, m5_candle: Candle) -> TradeSignal | None:
        if self._pending_signal is not None:
            sig = self._pending_signal
            self._pending_signal = None
            return sig
        return None

    def _evaluate_entry_bar(self, bar: Candle) -> TradeSignal | None:
        prev_bar = self._recent_bars[-1] if self._recent_bars else None
        ema = self._entry_ema.update(bar.close)
        atr = self._entry_atr.update(bar)
        self._recent_bars.append(bar)

        close_ep = bar.close_epoch if bar.close_epoch is not None else bar.epoch + 900
        dt = datetime.fromtimestamp(close_ep, tz=timezone.utc)
        day_str = dt.strftime("%Y-%m-%d")
        if day_str != self._cur_day:
            self._cur_day = day_str
            self._trades_today = 0

        if ema is None or atr is None or atr <= 0.0 or prev_bar is None:
            return None
        if not (self.cfg.killzone_start_utc <= dt.hour < self.cfg.killzone_end_utc):
            return None
        if self._trades_today >= self.cfg.max_trades_per_day:
            return None

        trend = self.h4_trend
        if trend == Direction.NEUTRAL:
            return None

        tol = self.cfg.pullback_atr_tol * atr
        recent_list = list(self._recent_bars)
        pb_window = recent_list[-self.cfg.pullback_lookback_bars :]
        sl_window = recent_list[-self.cfg.sl_lookback_bars :]

        if trend == Direction.LONG:
            pulled_back = any(c.low <= ema + tol for c in pb_window)
            resumed = (
                bar.is_bullish
                and bar.close > ema
                and bar.body_ratio >= self.cfg.min_body_ratio
                and (not self.cfg.require_prior_bar_break or bar.close > prev_bar.high)
            )
            if not (pulled_back and resumed):
                return None

            swing_low = min(c.low for c in sl_window)
            entry = bar.close
            sl = swing_low - (self.cfg.sl_buffer_atr * atr)
            sl_dist = entry - sl
            if sl_dist < self.cfg.min_sl_atr * atr or sl_dist > self.cfg.max_sl_atr * atr:
                return None

            self._trades_today += 1
            return TradeSignal(
                symbol=self.symbol,
                direction=Direction.LONG,
                entry_price=entry,
                stop_loss=sl,
                tp1=entry + self.tm.tp1_r * sl_dist,
                tp2=entry + self.tm.tp2_r * sl_dist,
                timestamp=close_ep,
                reason=(
                    f"H4 Trend Pullback ({self.cfg.entry_tf}) | "
                    f"H4 EMA bullish (ADX={self._h4_adx.value or 0:.1f}) + pullback resumption"
                ),
                order_type="MARKET",
                confluence_score=85,
                metadata={"strategy": "forex_trend_pullback", "entry_tf": self.cfg.entry_tf, "grade": "A+"},
            )

        # SHORT continuation
        pulled_back = any(c.high >= ema - tol for c in pb_window)
        resumed = (
            bar.is_bearish
            and bar.close < ema
            and bar.body_ratio >= self.cfg.min_body_ratio
            and (not self.cfg.require_prior_bar_break or bar.close < prev_bar.low)
        )
        if not (pulled_back and resumed):
            return None

        swing_high = max(c.high for c in sl_window)
        entry = bar.close
        sl = swing_high + (self.cfg.sl_buffer_atr * atr)
        sl_dist = sl - entry
        if sl_dist < self.cfg.min_sl_atr * atr or sl_dist > self.cfg.max_sl_atr * atr:
            return None

        self._trades_today += 1
        return TradeSignal(
            symbol=self.symbol,
            direction=Direction.SHORT,
            entry_price=entry,
            stop_loss=sl,
            tp1=entry - self.tm.tp1_r * sl_dist,
            tp2=entry - self.tm.tp2_r * sl_dist,
            timestamp=close_ep,
            reason=(
                f"H4 Trend Pullback ({self.cfg.entry_tf}) | "
                f"H4 EMA bearish (ADX={self._h4_adx.value or 0:.1f}) + pullback resumption"
            ),
            order_type="MARKET",
            confluence_score=85,
            metadata={"strategy": "forex_trend_pullback", "entry_tf": self.cfg.entry_tf, "grade": "A+"},
        )


@dataclass(frozen=True)
class ForexAsianBreakoutConfig:
    """Deterministic Asian Range Compression Breakout (Continuation) config."""

    asian_start_utc: int = 0
    asian_end_utc: int = 7          # Asian range locked at 07:00 UTC
    breakout_start_utc: int = 7     # London Open window
    breakout_end_utc: int = 13      # Only take fresh London/early-NY breakouts
    min_asian_range_atr: float = 0.12   # Skip dead holiday ranges (< 12% Daily ATR)
    max_asian_range_atr: float = 0.65   # Compression filter: skip exhausted Asian sessions
    use_h4_trend_filter: bool = True
    h4_ema_fast: int = 20
    h4_ema_slow: int = 50
    breakout_buffer_atr: float = 0.15   # M15 close must clear range by 0.15 * M15 ATR
    min_body_ratio: float = 0.45
    entry_mode: str = "MARKET"      # "MARKET" or "LIMIT_RETEST"
    retrace_ratio: float = 0.75     # 1.0 = exact Asian level retest; 0.5 = breakout candle midpoint
    limit_expiry_m5_bars: int = 12  # Cancel unfilled retest limit after 12 M5 bars (60m)
    sl_mode: str = "RANGE_MID"      # "RANGE_MID", "OPPOSITE_RANGE", or "ATR"
    sl_atr_mult: float = 2.0        # Used when sl_mode == "ATR"
    sl_buffer_atr: float = 0.25
    min_sl_atr: float = 1.0
    max_sl_atr: float = 6.0
    max_trades_per_day: int = 1


class ForexAsianBreakoutEngine:
    """Zero-lookahead Asian Range Compression Breakout Engine (Momentum Continuation).

    Evaluates breakouts on closed M15 bars (reducing M5 noise & spread drag) when the
    prior Asian session range was compressed relative to Daily ATR(14).
    """

    def __init__(
        self,
        symbol: str,
        config: ForexAsianBreakoutConfig | None = None,
        tm_config: TradeManagementConfig | None = None,
    ) -> None:
        self.symbol = symbol
        self.cfg = config or ForexAsianBreakoutConfig()
        self.tm = tm_config or TradeManagementConfig(
            tp1_r=1.0, tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=2.0
        )

        self._h4_agg = H4CandleAggregator()
        self._h4_ema_fast = IncrementalEMA(self.cfg.h4_ema_fast)
        self._h4_ema_slow = IncrementalEMA(self.cfg.h4_ema_slow)
        self._m15_atr = IncrementalATR(period=14)
        self._daily_atr = IncrementalATR(period=14)

        self._cur_day: str | None = None
        self._day_open: float | None = None
        self._day_high: float | None = None
        self._day_low: float | None = None
        self._day_close: float | None = None
        self._day_epoch: int = 0

        self._asian_high: float | None = None
        self._asian_low: float | None = None
        self._asian_locked = False
        self._trades_today = 0
        self._pending_signal: TradeSignal | None = None

    @property
    def h4_bias(self) -> Direction:
        f, s = self._h4_ema_fast.value, self._h4_ema_slow.value
        if f is None or s is None:
            return Direction.NEUTRAL
        if f > s:
            return Direction.LONG
        if f < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    def on_h1_close(self, h1_candle: Candle) -> Direction:
        for h4 in self._h4_agg.update(h1_candle):
            self._h4_ema_fast.update(h4.close)
            self._h4_ema_slow.update(h4.close)
        return self.h4_bias

    def on_m15_close(self, m15_candle: Candle) -> list:
        m15_atr = self._m15_atr.update(m15_candle)
        close_ep = m15_candle.close_epoch if m15_candle.close_epoch is not None else m15_candle.epoch + 900
        bar_dt = datetime.fromtimestamp(m15_candle.epoch, tz=timezone.utc)
        day_str = bar_dt.strftime("%Y-%m-%d")
        hour = bar_dt.hour

        # Roll UTC day: push completed daily bar into Daily ATR(14)
        if self._cur_day is None:
            self._cur_day = day_str
            self._day_epoch = m15_candle.epoch
        elif day_str != self._cur_day:
            if (
                self._day_open is not None
                and self._day_high is not None
                and self._day_low is not None
                and self._day_close is not None
            ):
                self._daily_atr.update(
                    Candle(
                        epoch=self._day_epoch,
                        open=self._day_open,
                        high=self._day_high,
                        low=self._day_low,
                        close=self._day_close,
                        timeframe="D1",
                    )
                )
            self._cur_day = day_str
            self._day_epoch = m15_candle.epoch
            self._day_open = None
            self._day_high = None
            self._day_low = None
            self._day_close = None
            self._asian_high = None
            self._asian_low = None
            self._asian_locked = False
            self._trades_today = 0

        # Track running UTC day OHLC
        if self._day_open is None:
            self._day_open = m15_candle.open
        self._day_high = m15_candle.high if self._day_high is None else max(self._day_high, m15_candle.high)
        self._day_low = m15_candle.low if self._day_low is None else min(self._day_low, m15_candle.low)
        self._day_close = m15_candle.close

        # Build Asian range during 00:00 - 06:59 UTC
        if self.cfg.asian_start_utc <= hour < self.cfg.asian_end_utc:
            self._asian_high = m15_candle.high if self._asian_high is None else max(self._asian_high, m15_candle.high)
            self._asian_low = m15_candle.low if self._asian_low is None else min(self._asian_low, m15_candle.low)
            return []

        if hour >= self.cfg.asian_end_utc and not self._asian_locked:
            self._asian_locked = True

        # Check breakout window & prerequisites
        if not (self.cfg.breakout_start_utc <= hour < self.cfg.breakout_end_utc):
            return []
        if self._trades_today >= self.cfg.max_trades_per_day:
            return []
        if m15_atr is None or m15_atr <= 0.0:
            return []
        if self._asian_high is None or self._asian_low is None:
            return []

        asian_range = self._asian_high - self._asian_low
        if asian_range <= 0.0:
            return []

        daily_atr = self._daily_atr.value
        if daily_atr is None or daily_atr <= 0.0:
            return []
        range_ratio = asian_range / daily_atr
        if not (self.cfg.min_asian_range_atr <= range_ratio <= self.cfg.max_asian_range_atr):
            return []

        buf = self.cfg.breakout_buffer_atr * m15_atr
        asian_mid = 0.5 * (self._asian_high + self._asian_low)

        # Bullish breakout continuation
        if (
            m15_candle.is_bullish
            and m15_candle.body_ratio >= self.cfg.min_body_ratio
            and m15_candle.close >= self._asian_high + buf
            and (not self.cfg.use_h4_trend_filter or self.h4_bias == Direction.LONG)
        ):
            sig = self._build_signal(
                direction=Direction.LONG,
                bar=m15_candle,
                close_ep=close_ep,
                m15_atr=m15_atr,
                asian_mid=asian_mid,
                range_ratio=range_ratio,
            )
            if sig is not None:
                self._trades_today += 1
                self._pending_signal = sig
                return []

        # Bearish breakout continuation
        if (
            m15_candle.is_bearish
            and m15_candle.body_ratio >= self.cfg.min_body_ratio
            and m15_candle.close <= self._asian_low - buf
            and (not self.cfg.use_h4_trend_filter or self.h4_bias == Direction.SHORT)
        ):
            sig = self._build_signal(
                direction=Direction.SHORT,
                bar=m15_candle,
                close_ep=close_ep,
                m15_atr=m15_atr,
                asian_mid=asian_mid,
                range_ratio=range_ratio,
            )
            if sig is not None:
                self._trades_today += 1
                self._pending_signal = sig

        return []

    def on_m5_close(self, m5_candle: Candle) -> TradeSignal | None:
        if self._pending_signal is not None:
            sig = self._pending_signal
            self._pending_signal = None
            return sig
        return None

    def _build_signal(
        self,
        direction: Direction,
        bar: Candle,
        close_ep: int,
        m15_atr: float,
        asian_mid: float,
        range_ratio: float,
    ) -> TradeSignal | None:
        sl_buf = self.cfg.sl_buffer_atr * m15_atr
        is_limit = self.cfg.entry_mode == "LIMIT_RETEST"

        if direction == Direction.LONG:
            if is_limit and self._asian_high is not None:
                # Pullback retest toward the broken Asian High
                retrace = max(0.0, min(1.0, self.cfg.retrace_ratio))
                entry = self._asian_high + (bar.close - self._asian_high) * (1.0 - retrace)
            else:
                entry = bar.close

            if self.cfg.sl_mode == "OPPOSITE_RANGE":
                sl = (self._asian_low or entry) - sl_buf
            elif self.cfg.sl_mode == "ATR":
                sl = entry - (self.cfg.sl_atr_mult * m15_atr)
            else:  # RANGE_MID
                sl = min(asian_mid, bar.low) - sl_buf
            sl_dist = entry - sl
            tp1 = entry + self.tm.tp1_r * sl_dist
            tp2 = entry + self.tm.tp2_r * sl_dist
        else:
            if is_limit and self._asian_low is not None:
                # Pullback retest toward the broken Asian Low
                retrace = max(0.0, min(1.0, self.cfg.retrace_ratio))
                entry = self._asian_low - (self._asian_low - bar.close) * (1.0 - retrace)
            else:
                entry = bar.close

            if self.cfg.sl_mode == "OPPOSITE_RANGE":
                sl = (self._asian_high or entry) + sl_buf
            elif self.cfg.sl_mode == "ATR":
                sl = entry + (self.cfg.sl_atr_mult * m15_atr)
            else:  # RANGE_MID
                sl = max(asian_mid, bar.high) + sl_buf
            sl_dist = sl - entry
            tp1 = entry - self.tm.tp1_r * sl_dist
            tp2 = entry - self.tm.tp2_r * sl_dist

        if sl_dist < self.cfg.min_sl_atr * m15_atr or sl_dist > self.cfg.max_sl_atr * m15_atr:
            return None

        return TradeSignal(
            symbol=self.symbol,
            direction=direction,
            entry_price=entry,
            stop_loss=sl,
            tp1=tp1,
            tp2=tp2,
            timestamp=close_ep,
            reason=(
                f"Asian Compression Breakout ({self.cfg.entry_mode}) | Range={range_ratio:.2f}x Daily ATR "
                f"({self._asian_low:.5f}-{self._asian_high:.5f})"
            ),
            order_type="LIMIT" if is_limit else "MARKET",
            limit_expiry_bars=self.cfg.limit_expiry_m5_bars if is_limit else 0,
            confluence_score=85,
            metadata={
                "strategy": "forex_asian_breakout",
                "entry_mode": self.cfg.entry_mode,
                "range_ratio": round(range_ratio, 3),
                "grade": "A+",
            },
        )
