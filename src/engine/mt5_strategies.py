from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone

from src.config import TradeManagementConfig
from src.engine.candlesticks import has_price_action_confirmation
from src.engine.forex_strategies import H4CandleAggregator, IncrementalADX
from src.engine.indicators import IncrementalATR, IncrementalEMA
from src.models import Candle, Direction, TradeSignal


class IncrementalRSI:
    """O(1) Wilder's RSI (standard MT5 built-in RSI) with zero lookahead."""

    def __init__(self, period: int = 14) -> None:
        self.period = period
        self._prev_close: float | None = None
        self._gains: list[float] = []
        self._losses: list[float] = []
        self._avg_gain: float | None = None
        self._avg_loss: float | None = None
        self._rsi: float | None = None

    @property
    def value(self) -> float | None:
        return self._rsi

    def update(self, close: float) -> float | None:
        if self._prev_close is None:
            self._prev_close = close
            return None
        delta = close - self._prev_close
        self._prev_close = close
        gain = max(delta, 0.0)
        loss = max(-delta, 0.0)

        if self._avg_gain is None:
            self._gains.append(gain)
            self._losses.append(loss)
            if len(self._gains) < self.period:
                return None
            self._avg_gain = sum(self._gains) / self.period
            self._avg_loss = sum(self._losses) / self.period
        else:
            p = float(self.period)
            self._avg_gain = ((self._avg_gain * (p - 1.0)) + gain) / p
            self._avg_loss = ((self._avg_loss * (p - 1.0)) + loss) / p

        if self._avg_loss <= 1e-12:
            self._rsi = 100.0
        else:
            rs = self._avg_gain / self._avg_loss
            self._rsi = 100.0 - (100.0 / (1.0 + rs))
        return self._rsi


class IncrementalBollinger:
    """Rolling SMA + standard deviation Bollinger Bands (standard MT5 built-in)."""

    def __init__(self, period: int = 20, num_std: float = 2.0) -> None:
        self.period = period
        self.num_std = num_std
        self._buf: deque[float] = deque(maxlen=period)
        self.mid: float | None = None
        self.upper: float | None = None
        self.lower: float | None = None
        self.width: float | None = None

    def update(self, close: float) -> tuple[float, float, float] | None:
        self._buf.append(close)
        if len(self._buf) < self.period:
            return None
        mean = sum(self._buf) / self.period
        var = sum((x - mean) ** 2 for x in self._buf) / self.period
        std = math.sqrt(max(var, 0.0))
        self.mid = mean
        self.upper = mean + self.num_std * std
        self.lower = mean - self.num_std * std
        self.width = (self.upper - self.lower) / mean if mean > 1e-12 else 0.0
        return (self.lower, self.mid, self.upper)


class IncrementalMACD:
    """Standard MT5 MACD(12, 26, 9) oscillator with zero lookahead."""

    def __init__(self, fast: int = 12, slow: int = 26, signal: int = 9) -> None:
        self._fast = IncrementalEMA(fast)
        self._slow = IncrementalEMA(slow)
        self._signal = IncrementalEMA(signal)
        self.macd: float | None = None
        self.signal_line: float | None = None
        self.hist: float | None = None
        self.prev_hist: float | None = None

    def update(self, close: float) -> float | None:
        f = self._fast.update(close)
        s = self._slow.update(close)
        if f is None or s is None:
            return None
        self.prev_hist = self.hist
        self.macd = f - s
        self.signal_line = self._signal.update(self.macd)
        if self.signal_line is not None:
            self.hist = self.macd - self.signal_line
        return self.hist


# ==============================================================================
# STRATEGY 1: MT5 AUTOMATED TRENDLINE ENGINE (BOUNCE & BREAKOUT)
# ==============================================================================

@dataclass(frozen=True)
class TrendlineAnchor:
    index: int
    epoch: int
    price: float


@dataclass(frozen=True)
class ActiveTrendline:
    kind: str  # "SUPPORT" (rising lows) or "RESISTANCE" (falling highs)
    p1: TrendlineAnchor
    p2: TrendlineAnchor
    slope_per_bar: float

    def value_at(self, bar_index: int) -> float:
        return self.p2.price + self.slope_per_bar * (bar_index - self.p2.index)


@dataclass(frozen=True)
class MT5TrendlineConfig:
    """Deterministic MT5 Automated Trendline Bounce & Breakout configuration."""

    mode: str = "BOTH"                 # "BOUNCE", "BREAKOUT", or "BOTH"
    pivot_left: int = 3                # M15 pivot confirmation bars on each side
    pivot_right: int = 3
    min_anchor_gap: int = 6            # Minimum M15 bars between two trendline pivots
    max_anchor_gap: int = 80           # Maximum M15 bars between two trendline pivots
    touch_tol_atr: float = 0.35        # Proximity tolerance to trendline for bounce
    break_min_body_atr: float = 0.65   # Minimum breakout candle body in ATR multiples
    use_h1_trend_filter: bool = True
    trend_tf: str = "H1"               # "H1" or "H4" direction filter
    killzone_start_utc: int = 0
    killzone_end_utc: int = 24
    sl_buffer_atr: float = 0.40
    min_sl_atr: float = 0.8
    max_sl_atr: float = 4.5
    max_trades_per_day: int = 3


class MT5TrendlineEngine:
    """Zero-lookahead MT5 Automated Trendline Bounce & Breakout Engine on M15/H1.

    Maintains causal confirmed M15 swing highs (falling resistance trendline) and
    swing lows (rising support trendline), projects their live values onto every
    closed M15 candle, and fires either:
      - **Trendline Bounce:** Price tests a rising support line in an uptrend (or falling
        resistance line in a downtrend) and prints a rejection candle closing back with trend.
      - **Trendline Breakout:** Price decisively closes across a valid trendline with
        momentum confirmation (`body >= break_min_body_atr * ATR`).
    """

    def __init__(
        self,
        symbol: str,
        config: MT5TrendlineConfig | None = None,
        tm_config: TradeManagementConfig | None = None,
    ) -> None:
        self.symbol = symbol
        self.cfg = config or MT5TrendlineConfig()
        self.tm = tm_config or TradeManagementConfig(
            tp1_r=1.0, tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=2.0
        )

        self._h1_ema_fast = IncrementalEMA(20)
        self._h1_ema_slow = IncrementalEMA(50)
        self._h1_close: float | None = None
        self._h4_agg = H4CandleAggregator()
        self._h4_ema_fast = IncrementalEMA(20)
        self._h4_ema_slow = IncrementalEMA(50)
        self._h4_close: float | None = None

        self._m15_atr = IncrementalATR(14)
        win_len = self.cfg.pivot_left + self.cfg.pivot_right + 1
        self._m15_win: deque[tuple[int, Candle]] = deque(maxlen=win_len)
        self._m15_idx = 0

        self._swing_highs: deque[TrendlineAnchor] = deque(maxlen=12)
        self._swing_lows: deque[TrendlineAnchor] = deque(maxlen=12)
        self.support_line: ActiveTrendline | None = None
        self.resistance_line: ActiveTrendline | None = None

        self._cur_day: str | None = None
        self._trades_today = 0
        self._last_line_traded_id: str | None = None
        self._pending_signal: TradeSignal | None = None

    @property
    def h1_trend(self) -> Direction:
        f, s = self._h1_ema_fast.value, self._h1_ema_slow.value
        if f is None or s is None or self._h1_close is None:
            return Direction.NEUTRAL
        if f > s and self._h1_close > s:
            return Direction.LONG
        if f < s and self._h1_close < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    @property
    def h4_trend(self) -> Direction:
        f, s = self._h4_ema_fast.value, self._h4_ema_slow.value
        if f is None or s is None or self._h4_close is None:
            return Direction.NEUTRAL
        if f > s and self._h4_close > s:
            return Direction.LONG
        if f < s and self._h4_close < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    @property
    def active_trend(self) -> Direction:
        return self.h4_trend if self.cfg.trend_tf.upper() == "H4" else self.h1_trend

    def on_h1_close(self, h1_candle: Candle) -> Direction:
        self._h1_ema_fast.update(h1_candle.close)
        self._h1_ema_slow.update(h1_candle.close)
        self._h1_close = h1_candle.close
        for h4 in self._h4_agg.update(h1_candle):
            self._h4_ema_fast.update(h4.close)
            self._h4_ema_slow.update(h4.close)
            self._h4_close = h4.close
        return self.active_trend

    def _rebuild_trendlines(self) -> None:
        # Rising support trendline from latest 2 valid higher swing lows
        lows = list(self._swing_lows)
        self.support_line = None
        for i in range(len(lows) - 1, 0, -1):
            p2 = lows[i]
            found = False
            for j in range(i - 1, -1, -1):
                p1 = lows[j]
                gap = p2.index - p1.index
                if gap < self.cfg.min_anchor_gap or gap > self.cfg.max_anchor_gap:
                    continue
                if p2.price > p1.price:
                    slope = (p2.price - p1.price) / float(gap)
                    self.support_line = ActiveTrendline("SUPPORT", p1, p2, slope)
                    found = True
                    break
            if found:
                break

        # Falling resistance trendline from latest 2 valid lower swing highs
        highs = list(self._swing_highs)
        self.resistance_line = None
        for i in range(len(highs) - 1, 0, -1):
            p2 = highs[i]
            found = False
            for j in range(i - 1, -1, -1):
                p1 = highs[j]
                gap = p2.index - p1.index
                if gap < self.cfg.min_anchor_gap or gap > self.cfg.max_anchor_gap:
                    continue
                if p2.price < p1.price:
                    slope = (p2.price - p1.price) / float(gap)
                    self.resistance_line = ActiveTrendline("RESISTANCE", p1, p2, slope)
                    found = True
                    break
            if found:
                break

    def on_m15_close(self, bar: Candle) -> list:
        idx = self._m15_idx
        self._m15_idx += 1
        atr = self._m15_atr.update(bar)
        self._m15_win.append((idx, bar))

        # Causal pivot detection (confirmed `pivot_right` bars after pivot)
        if len(self._m15_win) == self._m15_win.maxlen:
            center_pos = self.cfg.pivot_left
            c_idx, c_bar = self._m15_win[center_pos]
            is_sh = all(
                c_bar.high >= b.high for pos, (_, b) in enumerate(self._m15_win) if pos != center_pos
            ) and any(
                c_bar.high > b.high for pos, (_, b) in enumerate(self._m15_win) if pos != center_pos
            )
            is_sl = all(
                c_bar.low <= b.low for pos, (_, b) in enumerate(self._m15_win) if pos != center_pos
            ) and any(
                c_bar.low < b.low for pos, (_, b) in enumerate(self._m15_win) if pos != center_pos
            )
            updated = False
            if is_sh:
                self._swing_highs.append(TrendlineAnchor(c_idx, c_bar.epoch, c_bar.high))
                updated = True
            if is_sl:
                self._swing_lows.append(TrendlineAnchor(c_idx, c_bar.epoch, c_bar.low))
                updated = True
            if updated:
                self._rebuild_trendlines()

        close_ep = bar.close_epoch if bar.close_epoch is not None else bar.epoch + 900
        dt = datetime.fromtimestamp(close_ep, tz=timezone.utc)
        day_str = dt.strftime("%Y-%m-%d")
        if day_str != self._cur_day:
            self._cur_day = day_str
            self._trades_today = 0

        if atr is None or atr <= 0.0:
            return []
        if not (self.cfg.killzone_start_utc <= dt.hour < self.cfg.killzone_end_utc):
            return []
        if self._trades_today >= self.cfg.max_trades_per_day:
            return []

        sig = self._evaluate_trendlines(idx, bar, atr, close_ep)
        if sig is not None:
            self._pending_signal = sig
            self._trades_today += 1
        return []

    def _evaluate_trendlines(
        self, idx: int, bar: Candle, atr: float, close_ep: int
    ) -> TradeSignal | None:
        trend = self.active_trend
        tol = self.cfg.touch_tol_atr * atr
        mode = self.cfg.mode.upper()

        # 1. Check Rising Support Trendline
        if self.support_line is not None and (idx - self.support_line.p2.index) <= 45:
            sup_px = self.support_line.value_at(idx)
            prev_sup = self.support_line.value_at(idx - 1)
            line_id = f"SUP:{self.support_line.p1.index}:{self.support_line.p2.index}"

            # Bounce LONG off rising support
            if (
                mode in ("BOUNCE", "BOTH")
                and line_id != self._last_line_traded_id
                and (not self.cfg.use_h1_trend_filter or trend == Direction.LONG)
                and bar.low <= sup_px + tol
                and bar.close > sup_px
                and bar.is_bullish
                and bar.body_ratio >= 0.45
            ):
                entry = bar.close
                sl = min(bar.low, sup_px) - self.cfg.sl_buffer_atr * atr
                sl_dist = entry - sl
                if self.cfg.min_sl_atr * atr <= sl_dist <= self.cfg.max_sl_atr * atr:
                    self._last_line_traded_id = line_id
                    return TradeSignal(
                        symbol=self.symbol,
                        direction=Direction.LONG,
                        entry_price=entry,
                        stop_loss=sl,
                        tp1=entry + self.tm.tp1_r * sl_dist,
                        tp2=entry + self.tm.tp2_r * sl_dist,
                        timestamp=close_ep,
                        reason=f"MT5 Support Trendline Bounce at {sup_px:.4f} (H1 {trend.value})",
                        confluence_score=82,
                        metadata={"strategy": "mt5_trendline", "setup": "BOUNCE", "trendline_price": sup_px},
                    )

            # Breakout SHORT below rising support
            if (
                mode in ("BREAKOUT", "BOTH")
                and line_id != self._last_line_traded_id
                and bar.open >= prev_sup - tol * 0.5
                and bar.close < sup_px - tol * 0.4
                and bar.is_bearish
                and bar.body >= self.cfg.break_min_body_atr * atr
                and (not self.cfg.use_h1_trend_filter or trend != Direction.LONG)
            ):
                entry = bar.close
                sl = max(bar.high, sup_px) + self.cfg.sl_buffer_atr * atr
                sl_dist = sl - entry
                if self.cfg.min_sl_atr * atr <= sl_dist <= self.cfg.max_sl_atr * atr:
                    self._last_line_traded_id = line_id
                    return TradeSignal(
                        symbol=self.symbol,
                        direction=Direction.SHORT,
                        entry_price=entry,
                        stop_loss=sl,
                        tp1=entry - self.tm.tp1_r * sl_dist,
                        tp2=entry - self.tm.tp2_r * sl_dist,
                        timestamp=close_ep,
                        reason=f"MT5 Support Trendline Breakdown at {sup_px:.4f}",
                        confluence_score=80,
                        metadata={"strategy": "mt5_trendline", "setup": "BREAKOUT", "trendline_price": sup_px},
                    )

        # 2. Check Falling Resistance Trendline
        if self.resistance_line is not None and (idx - self.resistance_line.p2.index) <= 45:
            res_px = self.resistance_line.value_at(idx)
            prev_res = self.resistance_line.value_at(idx - 1)
            line_id = f"RES:{self.resistance_line.p1.index}:{self.resistance_line.p2.index}"

            # Bounce SHORT off falling resistance
            if (
                mode in ("BOUNCE", "BOTH")
                and line_id != self._last_line_traded_id
                and (not self.cfg.use_h1_trend_filter or trend == Direction.SHORT)
                and bar.high >= res_px - tol
                and bar.close < res_px
                and bar.is_bearish
                and bar.body_ratio >= 0.45
            ):
                entry = bar.close
                sl = max(bar.high, res_px) + self.cfg.sl_buffer_atr * atr
                sl_dist = sl - entry
                if self.cfg.min_sl_atr * atr <= sl_dist <= self.cfg.max_sl_atr * atr:
                    self._last_line_traded_id = line_id
                    return TradeSignal(
                        symbol=self.symbol,
                        direction=Direction.SHORT,
                        entry_price=entry,
                        stop_loss=sl,
                        tp1=entry - self.tm.tp1_r * sl_dist,
                        tp2=entry - self.tm.tp2_r * sl_dist,
                        timestamp=close_ep,
                        reason=f"MT5 Resistance Trendline Rejection at {res_px:.4f} (H1 {trend.value})",
                        confluence_score=82,
                        metadata={"strategy": "mt5_trendline", "setup": "BOUNCE", "trendline_price": res_px},
                    )

            # Breakout LONG above falling resistance
            if (
                mode in ("BREAKOUT", "BOTH")
                and line_id != self._last_line_traded_id
                and bar.open <= prev_res + tol * 0.5
                and bar.close > res_px + tol * 0.4
                and bar.is_bullish
                and bar.body >= self.cfg.break_min_body_atr * atr
                and (not self.cfg.use_h1_trend_filter or trend != Direction.SHORT)
            ):
                entry = bar.close
                sl = min(bar.low, res_px) - self.cfg.sl_buffer_atr * atr
                sl_dist = entry - sl
                if self.cfg.min_sl_atr * atr <= sl_dist <= self.cfg.max_sl_atr * atr:
                    self._last_line_traded_id = line_id
                    return TradeSignal(
                        symbol=self.symbol,
                        direction=Direction.LONG,
                        entry_price=entry,
                        stop_loss=sl,
                        tp1=entry + self.tm.tp1_r * sl_dist,
                        tp2=entry + self.tm.tp2_r * sl_dist,
                        timestamp=close_ep,
                        reason=f"MT5 Resistance Trendline Breakout at {res_px:.4f}",
                        confluence_score=80,
                        metadata={"strategy": "mt5_trendline", "setup": "BREAKOUT", "trendline_price": res_px},
                    )

        return None

    def on_m5_close(self, m5_candle: Candle) -> TradeSignal | None:
        if self._pending_signal is not None:
            sig = self._pending_signal
            self._pending_signal = None
            return sig
        return None


# ==============================================================================
# STRATEGY 2: MT5 BOLLINGER + RSI MEAN REVERSION (RANGE HARVESTER)
# ==============================================================================

@dataclass(frozen=True)
class MT5MeanReversionConfig:
    """Built-in MT5 Bollinger Bands(20, 2.0) + RSI(14) + H4 ADX Range Filter."""

    bb_period: int = 20
    bb_std: float = 2.0
    rsi_period: int = 14
    rsi_oversold: float = 30.0
    rsi_overbought: float = 70.0
    max_h4_adx: float = 25.0          # Only mean-revert in ranging/moderate regimes (0 disables)
    killzone_start_utc: int = 0
    killzone_end_utc: int = 24
    sl_buffer_atr: float = 0.50
    min_sl_atr: float = 0.8
    max_sl_atr: float = 4.0
    max_trades_per_day: int = 3


class MT5MeanReversionEngine:
    """Zero-lookahead MT5 Bollinger Band + RSI Reversal Engine for ranging regimes."""

    def __init__(
        self,
        symbol: str,
        config: MT5MeanReversionConfig | None = None,
        tm_config: TradeManagementConfig | None = None,
    ) -> None:
        self.symbol = symbol
        self.cfg = config or MT5MeanReversionConfig()
        self.tm = tm_config or TradeManagementConfig(
            tp1_r=1.0, tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=1.5
        )

        self._h4_agg = H4CandleAggregator()
        self._h4_adx = IncrementalADX(14)
        self._bb = IncrementalBollinger(self.cfg.bb_period, self.cfg.bb_std)
        self._rsi = IncrementalRSI(self.cfg.rsi_period)
        self._atr = IncrementalATR(14)

        self._prev_bar: Candle | None = None
        self._prev_rsi: float | None = None
        self._prev_lower: float | None = None
        self._prev_upper: float | None = None
        self._cur_day: str | None = None
        self._trades_today = 0
        self._pending_signal: TradeSignal | None = None
        self._prev_retest_bar: Candle | None = None

    @property
    def h4_adx(self) -> float | None:
        return self._h4_adx.value

    def on_h1_close(self, h1_candle: Candle) -> Direction:
        for h4 in self._h4_agg.update(h1_candle):
            self._h4_adx.update(h4)
        return Direction.NEUTRAL

    def on_m15_close(self, bar: Candle) -> list:
        bands = self._bb.update(bar.close)
        rsi = self._rsi.update(bar.close)
        atr = self._atr.update(bar)

        close_ep = bar.close_epoch if bar.close_epoch is not None else bar.epoch + 900
        dt = datetime.fromtimestamp(close_ep, tz=timezone.utc)
        day_str = dt.strftime("%Y-%m-%d")
        if day_str != self._cur_day:
            self._cur_day = day_str
            self._trades_today = 0

        sig: TradeSignal | None = None
        if (
            bands is not None
            and rsi is not None
            and atr is not None
            and atr > 0.0
            and self._prev_bar is not None
            and self._prev_rsi is not None
            and self._prev_lower is not None
            and self._prev_upper is not None
            and self.cfg.killzone_start_utc <= dt.hour < self.cfg.killzone_end_utc
            and self._trades_today < self.cfg.max_trades_per_day
        ):
            adx = self._h4_adx.value
            regime_ok = (self.cfg.max_h4_adx <= 0.0) or (adx is not None and adx <= self.cfg.max_h4_adx)
            lower, mid, upper = bands
            if regime_ok:
                # LONG: previous bar pierced lower BB with oversold RSI; current bar snaps back bullish
                if (
                    self._prev_bar.low <= self._prev_lower
                    and self._prev_rsi <= self.cfg.rsi_oversold
                    and bar.is_bullish
                    and bar.close > lower
                    and bar.body_ratio >= 0.40
                ):
                    entry = bar.close
                    sl = min(self._prev_bar.low, bar.low) - self.cfg.sl_buffer_atr * atr
                    sl_dist = entry - sl
                    if self.cfg.min_sl_atr * atr <= sl_dist <= self.cfg.max_sl_atr * atr:
                        sig = TradeSignal(
                            symbol=self.symbol,
                            direction=Direction.LONG,
                            entry_price=entry,
                            stop_loss=sl,
                            tp1=entry + self.tm.tp1_r * sl_dist,
                            tp2=entry + self.tm.tp2_r * sl_dist,
                            timestamp=close_ep,
                            reason=f"MT5 BB+RSI Oversold Snapback (RSI {self._prev_rsi:.1f}, ADX {adx or 0:.1f})",
                            confluence_score=80,
                            metadata={"strategy": "mt5_mean_reversion", "bb_mid": mid},
                        )
                # SHORT: previous bar pierced upper BB with overbought RSI; current bar snaps back bearish
                elif (
                    self._prev_bar.high >= self._prev_upper
                    and self._prev_rsi >= self.cfg.rsi_overbought
                    and bar.is_bearish
                    and bar.close < upper
                    and bar.body_ratio >= 0.40
                ):
                    entry = bar.close
                    sl = max(self._prev_bar.high, bar.high) + self.cfg.sl_buffer_atr * atr
                    sl_dist = sl - entry
                    if self.cfg.min_sl_atr * atr <= sl_dist <= self.cfg.max_sl_atr * atr:
                        sig = TradeSignal(
                            symbol=self.symbol,
                            direction=Direction.SHORT,
                            entry_price=entry,
                            stop_loss=sl,
                            tp1=entry - self.tm.tp1_r * sl_dist,
                            tp2=entry - self.tm.tp2_r * sl_dist,
                            timestamp=close_ep,
                            reason=f"MT5 BB+RSI Overbought Snapback (RSI {self._prev_rsi:.1f}, ADX {adx or 0:.1f})",
                            confluence_score=80,
                            metadata={"strategy": "mt5_mean_reversion", "bb_mid": mid},
                        )

        self._prev_bar = bar
        self._prev_rsi = rsi
        if bands is not None:
            self._prev_lower, _, self._prev_upper = bands

        if sig is not None:
            self._pending_signal = sig
            self._trades_today += 1
        return []

    def on_m5_close(self, m5_candle: Candle) -> TradeSignal | None:
        if self._pending_signal is not None:
            sig = self._pending_signal
            self._pending_signal = None
            return sig
        return None


# ==============================================================================
# STRATEGY 4: FREECHART / MT5 SUPERTREND + H4/H1 TREND ALIGNMENT
# ==============================================================================

class IncrementalSuperTrend:
    """Zero-lookahead SuperTrend(ATR period, multiplier) indicator."""

    def __init__(self, atr_period: int = 10, multiplier: float = 3.0) -> None:
        self._atr = IncrementalATR(atr_period)
        self.multiplier = float(multiplier)
        self.final_upper: float | None = None
        self.final_lower: float | None = None
        self.direction: int = 0
        self.prev_direction: int = 0
        self.value: float | None = None
        self._prev_close: float | None = None

    def update(self, bar: Candle) -> tuple[int, float] | None:
        atr = self._atr.update(bar)
        if atr is None or atr <= 0.0:
            self._prev_close = bar.close
            return None
        hl2 = (bar.high + bar.low) * 0.5
        basic_upper = hl2 + self.multiplier * atr
        basic_lower = hl2 - self.multiplier * atr

        if self.final_upper is None or self.final_lower is None or self._prev_close is None:
            self.final_upper = basic_upper
            self.final_lower = basic_lower
            self.direction = 1 if bar.close >= hl2 else -1
            self.prev_direction = self.direction
            self.value = self.final_lower if self.direction == 1 else self.final_upper
            self._prev_close = bar.close
            return (self.direction, self.value)

        if basic_upper < self.final_upper or self._prev_close > self.final_upper:
            self.final_upper = basic_upper
        if basic_lower > self.final_lower or self._prev_close < self.final_lower:
            self.final_lower = basic_lower

        self.prev_direction = self.direction
        if self.direction == 1 and bar.close < self.final_lower:
            self.direction = -1
        elif self.direction == -1 and bar.close > self.final_upper:
            self.direction = 1

        self.value = self.final_lower if self.direction == 1 else self.final_upper
        self._prev_close = bar.close
        return (self.direction, self.value)


@dataclass(frozen=True)
class MT5SuperTrendConfig:
    """SuperTrend(10, 3.0) M15 flip aligned with H1 or H4 EMA trend + optional H4 ADX."""

    atr_period: int = 10
    atr_mult: float = 3.0
    trend_tf: str = "H4"
    min_h4_adx: float = 0.0
    killzone_start_utc: int = 0
    killzone_end_utc: int = 24
    sl_buffer_atr: float = 0.35
    min_sl_atr: float = 0.8
    max_sl_atr: float = 4.5
    max_trades_per_day: int = 3


class MT5SuperTrendEngine:
    """Zero-lookahead SuperTrend + H4/H1 Trend Alignment Engine."""

    def __init__(
        self,
        symbol: str,
        config: MT5SuperTrendConfig | None = None,
        tm_config: TradeManagementConfig | None = None,
    ) -> None:
        self.symbol = symbol
        self.cfg = config or MT5SuperTrendConfig()
        self.tm = tm_config or TradeManagementConfig(
            tp1_r=1.0, tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=2.5
        )
        self._h1_ema_fast = IncrementalEMA(20)
        self._h1_ema_slow = IncrementalEMA(50)
        self._h1_close: float | None = None
        self._h4_agg = H4CandleAggregator()
        self._h4_ema_fast = IncrementalEMA(20)
        self._h4_ema_slow = IncrementalEMA(50)
        self._h4_adx = IncrementalADX(14)
        self._h4_close: float | None = None

        self._st = IncrementalSuperTrend(self.cfg.atr_period, self.cfg.atr_mult)
        self._atr = IncrementalATR(14)
        self._cur_day: str | None = None
        self._trades_today = 0
        self._pending_signal: TradeSignal | None = None
        self._prev_retest_bar: Candle | None = None

    @property
    def h1_trend(self) -> Direction:
        f, s = self._h1_ema_fast.value, self._h1_ema_slow.value
        if f is None or s is None or self._h1_close is None:
            return Direction.NEUTRAL
        if f > s and self._h1_close > s:
            return Direction.LONG
        if f < s and self._h1_close < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    @property
    def h4_trend(self) -> Direction:
        f, s = self._h4_ema_fast.value, self._h4_ema_slow.value
        if f is None or s is None or self._h4_close is None:
            return Direction.NEUTRAL
        if f > s and self._h4_close > s:
            return Direction.LONG
        if f < s and self._h4_close < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    @property
    def active_trend(self) -> Direction:
        return self.h4_trend if self.cfg.trend_tf.upper() == "H4" else self.h1_trend

    def on_h1_close(self, h1_candle: Candle) -> Direction:
        self._h1_ema_fast.update(h1_candle.close)
        self._h1_ema_slow.update(h1_candle.close)
        self._h1_close = h1_candle.close
        for h4 in self._h4_agg.update(h1_candle):
            self._h4_ema_fast.update(h4.close)
            self._h4_ema_slow.update(h4.close)
            self._h4_adx.update(h4)
            self._h4_close = h4.close
        return self.active_trend

    def on_m15_close(self, bar: Candle) -> list:
        st_res = self._st.update(bar)
        atr = self._atr.update(bar)

        close_ep = bar.close_epoch if bar.close_epoch is not None else bar.epoch + 900
        dt = datetime.fromtimestamp(close_ep, tz=timezone.utc)
        day_str = dt.strftime("%Y-%m-%d")
        if day_str != self._cur_day:
            self._cur_day = day_str
            self._trades_today = 0

        if st_res is None or atr is None or atr <= 0.0:
            return []
        if not (self.cfg.killzone_start_utc <= dt.hour < self.cfg.killzone_end_utc):
            return []
        if self._trades_today >= self.cfg.max_trades_per_day:
            return []
        if self.cfg.min_h4_adx > 0.0:
            adx = self._h4_adx.value
            if adx is None or adx < self.cfg.min_h4_adx:
                return []

        cur_dir, st_val = st_res
        prev_dir = self._st.prev_direction
        trend = self.active_trend
        sig: TradeSignal | None = None

        if prev_dir == -1 and cur_dir == 1 and trend == Direction.LONG and bar.is_bullish:
            entry = bar.close
            sl = min(st_val, bar.low) - self.cfg.sl_buffer_atr * atr
            sl_dist = entry - sl
            if self.cfg.min_sl_atr * atr <= sl_dist <= self.cfg.max_sl_atr * atr:
                sig = TradeSignal(
                    symbol=self.symbol,
                    direction=Direction.LONG,
                    entry_price=entry,
                    stop_loss=sl,
                    tp1=entry + self.tm.tp1_r * sl_dist,
                    tp2=entry + self.tm.tp2_r * sl_dist,
                    timestamp=close_ep,
                    reason=f"SuperTrend Bullish Flip aligned with {self.cfg.trend_tf} Uptrend",
                    confluence_score=83,
                    metadata={"strategy": "mt5_supertrend", "trend_tf": self.cfg.trend_tf},
                )
        elif prev_dir == 1 and cur_dir == -1 and trend == Direction.SHORT and bar.is_bearish:
            entry = bar.close
            sl = max(st_val, bar.high) + self.cfg.sl_buffer_atr * atr
            sl_dist = sl - entry
            if self.cfg.min_sl_atr * atr <= sl_dist <= self.cfg.max_sl_atr * atr:
                sig = TradeSignal(
                    symbol=self.symbol,
                    direction=Direction.SHORT,
                    entry_price=entry,
                    stop_loss=sl,
                    tp1=entry - self.tm.tp1_r * sl_dist,
                    tp2=entry - self.tm.tp2_r * sl_dist,
                    timestamp=close_ep,
                    reason=f"SuperTrend Bearish Flip aligned with {self.cfg.trend_tf} Downtrend",
                    confluence_score=83,
                    metadata={"strategy": "mt5_supertrend", "trend_tf": self.cfg.trend_tf},
                )

        if sig is not None:
            self._pending_signal = sig
            self._trades_today += 1
        return []

    def on_m5_close(self, m5_candle: Candle) -> TradeSignal | None:
        if self._pending_signal is not None:
            sig = self._pending_signal
            self._pending_signal = None
            return sig
        return None


# ==============================================================================
# STRATEGY 3: MT5 VOLATILITY SQUEEZE + MACD BREAKOUT
# ==============================================================================

@dataclass(frozen=True)
class MT5SqueezeMACDConfig:
    """Built-in MT5 Bollinger/Keltner Volatility Squeeze + MACD(12,26,9) Breakout."""

    bb_period: int = 20
    bb_std: float = 2.0
    kc_atr_mult: float = 1.5
    min_squeeze_bars: int = 3         # Consecutive compressed M15 bars before breakout
    break_body_atr: float = 0.75
    use_h1_trend_filter: bool = True
    trend_tf: str = "H1"
    killzone_start_utc: int = 0
    killzone_end_utc: int = 24
    sl_atr_mult: float = 1.6
    max_trades_per_day: int = 3


class MT5SqueezeMACDEngine:
    """Zero-lookahead MT5 Bollinger/Keltner Squeeze + MACD Momentum Breakout Engine."""

    def __init__(
        self,
        symbol: str,
        config: MT5SqueezeMACDConfig | None = None,
        tm_config: TradeManagementConfig | None = None,
    ) -> None:
        self.symbol = symbol
        self.cfg = config or MT5SqueezeMACDConfig()
        self.tm = tm_config or TradeManagementConfig(
            tp1_r=1.0, tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=2.5
        )

        self._h1_ema_fast = IncrementalEMA(20)
        self._h1_ema_slow = IncrementalEMA(50)
        self._h1_close: float | None = None
        self._h4_agg = H4CandleAggregator()
        self._h4_ema_fast = IncrementalEMA(20)
        self._h4_ema_slow = IncrementalEMA(50)
        self._h4_close: float | None = None

        self._bb = IncrementalBollinger(self.cfg.bb_period, self.cfg.bb_std)
        self._kc_ema = IncrementalEMA(self.cfg.bb_period)
        self._atr = IncrementalATR(14)
        self._macd = IncrementalMACD(12, 26, 9)

        self._squeeze_count = 0
        self._cur_day: str | None = None
        self._trades_today = 0
        self._pending_signal: TradeSignal | None = None
        self._prev_retest_bar: Candle | None = None

    @property
    def h1_trend(self) -> Direction:
        f, s = self._h1_ema_fast.value, self._h1_ema_slow.value
        if f is None or s is None or self._h1_close is None:
            return Direction.NEUTRAL
        if f > s and self._h1_close > s:
            return Direction.LONG
        if f < s and self._h1_close < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    @property
    def h4_trend(self) -> Direction:
        f, s = self._h4_ema_fast.value, self._h4_ema_slow.value
        if f is None or s is None or self._h4_close is None:
            return Direction.NEUTRAL
        if f > s and self._h4_close > s:
            return Direction.LONG
        if f < s and self._h4_close < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    @property
    def active_trend(self) -> Direction:
        return self.h4_trend if self.cfg.trend_tf.upper() == "H4" else self.h1_trend

    def on_h1_close(self, h1_candle: Candle) -> Direction:
        self._h1_ema_fast.update(h1_candle.close)
        self._h1_ema_slow.update(h1_candle.close)
        self._h1_close = h1_candle.close
        for h4 in self._h4_agg.update(h1_candle):
            self._h4_ema_fast.update(h4.close)
            self._h4_ema_slow.update(h4.close)
            self._h4_close = h4.close
        return self.active_trend

    def on_m15_close(self, bar: Candle) -> list:
        bands = self._bb.update(bar.close)
        kc_mid = self._kc_ema.update(bar.close)
        atr = self._atr.update(bar)
        hist = self._macd.update(bar.close)

        close_ep = bar.close_epoch if bar.close_epoch is not None else bar.epoch + 900
        dt = datetime.fromtimestamp(close_ep, tz=timezone.utc)
        day_str = dt.strftime("%Y-%m-%d")
        if day_str != self._cur_day:
            self._cur_day = day_str
            self._trades_today = 0

        if bands is None or kc_mid is None or atr is None or atr <= 0.0 or hist is None:
            return []

        bb_lower, _, bb_upper = bands
        kc_upper = kc_mid + self.cfg.kc_atr_mult * atr
        kc_lower = kc_mid - self.cfg.kc_atr_mult * atr
        in_squeeze = (bb_upper <= kc_upper) and (bb_lower >= kc_lower)

        if in_squeeze:
            self._squeeze_count += 1
            return []

        was_squeezed = self._squeeze_count >= self.cfg.min_squeeze_bars
        self._squeeze_count = 0
        if not was_squeezed:
            return []
        if not (self.cfg.killzone_start_utc <= dt.hour < self.cfg.killzone_end_utc):
            return []
        if self._trades_today >= self.cfg.max_trades_per_day:
            return []

        trend = self.active_trend
        prev_h = self._macd.prev_hist or 0.0
        sig: TradeSignal | None = None

        if (
            bar.is_bullish
            and bar.close > bb_upper
            and bar.body >= self.cfg.break_body_atr * atr
            and hist > 0.0
            and hist > prev_h
            and (not self.cfg.use_h1_trend_filter or trend == Direction.LONG)
        ):
            entry = bar.close
            sl_dist = self.cfg.sl_atr_mult * atr
            sl = entry - sl_dist
            sig = TradeSignal(
                symbol=self.symbol,
                direction=Direction.LONG,
                entry_price=entry,
                stop_loss=sl,
                tp1=entry + self.tm.tp1_r * sl_dist,
                tp2=entry + self.tm.tp2_r * sl_dist,
                timestamp=close_ep,
                reason=f"MT5 Volatility Squeeze + MACD Bullish Breakout (H1 {trend.value})",
                confluence_score=84,
                metadata={"strategy": "mt5_squeeze_macd"},
            )
        elif (
            bar.is_bearish
            and bar.close < bb_lower
            and bar.body >= self.cfg.break_body_atr * atr
            and hist < 0.0
            and hist < prev_h
            and (not self.cfg.use_h1_trend_filter or trend == Direction.SHORT)
        ):
            entry = bar.close
            sl_dist = self.cfg.sl_atr_mult * atr
            sl = entry + sl_dist
            sig = TradeSignal(
                symbol=self.symbol,
                direction=Direction.SHORT,
                entry_price=entry,
                stop_loss=sl,
                tp1=entry - self.tm.tp1_r * sl_dist,
                tp2=entry - self.tm.tp2_r * sl_dist,
                timestamp=close_ep,
                reason=f"MT5 Volatility Squeeze + MACD Bearish Breakout (H1 {trend.value})",
                confluence_score=84,
                metadata={"strategy": "mt5_squeeze_macd"},
            )

        if sig is not None:
            self._pending_signal = sig
            self._trades_today += 1
        return []

    def on_m5_close(self, m5_candle: Candle) -> TradeSignal | None:
        if self._pending_signal is not None:
            sig = self._pending_signal
            self._pending_signal = None
            return sig
        return None


# ==============================================================================
# STRATEGY 4: FREECHART / MT5 SUPERTREND + H4/H1 TREND ALIGNMENT
# ==============================================================================

class IncrementalSuperTrend:
    """Zero-lookahead SuperTrend(ATR period, multiplier) indicator."""

    def __init__(self, atr_period: int = 10, multiplier: float = 3.0) -> None:
        self._atr = IncrementalATR(atr_period)
        self.multiplier = float(multiplier)
        self.final_upper: float | None = None
        self.final_lower: float | None = None
        self.direction: int = 0
        self.prev_direction: int = 0
        self.value: float | None = None
        self._prev_close: float | None = None

    def update(self, bar: Candle) -> tuple[int, float] | None:
        atr = self._atr.update(bar)
        if atr is None or atr <= 0.0:
            self._prev_close = bar.close
            return None
        hl2 = (bar.high + bar.low) * 0.5
        basic_upper = hl2 + self.multiplier * atr
        basic_lower = hl2 - self.multiplier * atr

        if self.final_upper is None or self.final_lower is None or self._prev_close is None:
            self.final_upper = basic_upper
            self.final_lower = basic_lower
            self.direction = 1 if bar.close >= hl2 else -1
            self.prev_direction = self.direction
            self.value = self.final_lower if self.direction == 1 else self.final_upper
            self._prev_close = bar.close
            return (self.direction, self.value)

        if basic_upper < self.final_upper or self._prev_close > self.final_upper:
            self.final_upper = basic_upper
        if basic_lower > self.final_lower or self._prev_close < self.final_lower:
            self.final_lower = basic_lower

        self.prev_direction = self.direction
        if self.direction == 1 and bar.close < self.final_lower:
            self.direction = -1
        elif self.direction == -1 and bar.close > self.final_upper:
            self.direction = 1

        self.value = self.final_lower if self.direction == 1 else self.final_upper
        self._prev_close = bar.close
        return (self.direction, self.value)


@dataclass(frozen=True)
class MT5SuperTrendConfig:
    """SuperTrend(10, 3.0) M15 flip aligned with H1 or H4 EMA trend + optional H4 ADX."""

    atr_period: int = 10
    atr_mult: float = 3.0
    trend_tf: str = "H4"
    min_h4_adx: float = 0.0
    killzone_start_utc: int = 0
    killzone_end_utc: int = 24
    sl_buffer_atr: float = 0.35
    min_sl_atr: float = 0.8
    max_sl_atr: float = 4.5
    max_trades_per_day: int = 3


class MT5SuperTrendEngine:
    """Zero-lookahead SuperTrend + H4/H1 Trend Alignment Engine."""

    def __init__(
        self,
        symbol: str,
        config: MT5SuperTrendConfig | None = None,
        tm_config: TradeManagementConfig | None = None,
    ) -> None:
        self.symbol = symbol
        self.cfg = config or MT5SuperTrendConfig()
        self.tm = tm_config or TradeManagementConfig(
            tp1_r=1.0, tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=2.5
        )
        self._h1_ema_fast = IncrementalEMA(20)
        self._h1_ema_slow = IncrementalEMA(50)
        self._h1_close: float | None = None
        self._h4_agg = H4CandleAggregator()
        self._h4_ema_fast = IncrementalEMA(20)
        self._h4_ema_slow = IncrementalEMA(50)
        self._h4_adx = IncrementalADX(14)
        self._h4_close: float | None = None

        self._st = IncrementalSuperTrend(self.cfg.atr_period, self.cfg.atr_mult)
        self._atr = IncrementalATR(14)
        self._cur_day: str | None = None
        self._trades_today = 0
        self._pending_signal: TradeSignal | None = None
        self._prev_retest_bar: Candle | None = None

    @property
    def h1_trend(self) -> Direction:
        f, s = self._h1_ema_fast.value, self._h1_ema_slow.value
        if f is None or s is None or self._h1_close is None:
            return Direction.NEUTRAL
        if f > s and self._h1_close > s:
            return Direction.LONG
        if f < s and self._h1_close < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    @property
    def h4_trend(self) -> Direction:
        f, s = self._h4_ema_fast.value, self._h4_ema_slow.value
        if f is None or s is None or self._h4_close is None:
            return Direction.NEUTRAL
        if f > s and self._h4_close > s:
            return Direction.LONG
        if f < s and self._h4_close < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    @property
    def active_trend(self) -> Direction:
        return self.h4_trend if self.cfg.trend_tf.upper() == "H4" else self.h1_trend

    def on_h1_close(self, h1_candle: Candle) -> Direction:
        self._h1_ema_fast.update(h1_candle.close)
        self._h1_ema_slow.update(h1_candle.close)
        self._h1_close = h1_candle.close
        for h4 in self._h4_agg.update(h1_candle):
            self._h4_ema_fast.update(h4.close)
            self._h4_ema_slow.update(h4.close)
            self._h4_adx.update(h4)
            self._h4_close = h4.close
        return self.active_trend

    def on_m15_close(self, bar: Candle) -> list:
        st_res = self._st.update(bar)
        atr = self._atr.update(bar)

        close_ep = bar.close_epoch if bar.close_epoch is not None else bar.epoch + 900
        dt = datetime.fromtimestamp(close_ep, tz=timezone.utc)
        day_str = dt.strftime("%Y-%m-%d")
        if day_str != self._cur_day:
            self._cur_day = day_str
            self._trades_today = 0

        if st_res is None or atr is None or atr <= 0.0:
            return []
        if not (self.cfg.killzone_start_utc <= dt.hour < self.cfg.killzone_end_utc):
            return []
        if self._trades_today >= self.cfg.max_trades_per_day:
            return []
        if self.cfg.min_h4_adx > 0.0:
            adx = self._h4_adx.value
            if adx is None or adx < self.cfg.min_h4_adx:
                return []

        cur_dir, st_val = st_res
        prev_dir = self._st.prev_direction
        trend = self.active_trend
        sig: TradeSignal | None = None

        if prev_dir == -1 and cur_dir == 1 and trend == Direction.LONG and bar.is_bullish:
            entry = bar.close
            sl = min(st_val, bar.low) - self.cfg.sl_buffer_atr * atr
            sl_dist = entry - sl
            if self.cfg.min_sl_atr * atr <= sl_dist <= self.cfg.max_sl_atr * atr:
                sig = TradeSignal(
                    symbol=self.symbol,
                    direction=Direction.LONG,
                    entry_price=entry,
                    stop_loss=sl,
                    tp1=entry + self.tm.tp1_r * sl_dist,
                    tp2=entry + self.tm.tp2_r * sl_dist,
                    timestamp=close_ep,
                    reason=f"SuperTrend Bullish Flip aligned with {self.cfg.trend_tf} Uptrend",
                    confluence_score=83,
                    metadata={"strategy": "mt5_supertrend", "trend_tf": self.cfg.trend_tf},
                )
        elif prev_dir == 1 and cur_dir == -1 and trend == Direction.SHORT and bar.is_bearish:
            entry = bar.close
            sl = max(st_val, bar.high) + self.cfg.sl_buffer_atr * atr
            sl_dist = sl - entry
            if self.cfg.min_sl_atr * atr <= sl_dist <= self.cfg.max_sl_atr * atr:
                sig = TradeSignal(
                    symbol=self.symbol,
                    direction=Direction.SHORT,
                    entry_price=entry,
                    stop_loss=sl,
                    tp1=entry - self.tm.tp1_r * sl_dist,
                    tp2=entry - self.tm.tp2_r * sl_dist,
                    timestamp=close_ep,
                    reason=f"SuperTrend Bearish Flip aligned with {self.cfg.trend_tf} Downtrend",
                    confluence_score=83,
                    metadata={"strategy": "mt5_supertrend", "trend_tf": self.cfg.trend_tf},
                )

        if sig is not None:
            self._pending_signal = sig
            self._trades_today += 1
        return []

    def on_m5_close(self, m5_candle: Candle) -> TradeSignal | None:
        if self._pending_signal is not None:
            sig = self._pending_signal
            self._pending_signal = None
            return sig
        return None



# ==============================================================================
# STRATEGY 5: H4 SUPPORT/RESISTANCE BREAKOUT & RETEST ENGINE
# ==============================================================================

@dataclass
class H4SRZone:
    """Causal H4 horizontal Support or Resistance zone built from confirmed H4 swing pivots."""

    kind: str  # "RESISTANCE" or "SUPPORT"
    price: float
    touches: int
    created_h4_idx: int
    last_h4_idx: int
    broken: bool = False


@dataclass
class PendingH4Retest:
    """Armed H4 breakout waiting for price to pull back and retest the broken H4 level."""

    direction: Direction
    level: float
    break_h4_atr: float
    zone_touches: int
    armed_epoch: int
    bars_remaining_h4: int


@dataclass(frozen=True)
class MT5H4BreakoutRetestConfig:
    """Zero-lookahead H4 Horizontal Support/Resistance Breakout & Retest configuration."""

    retest_tf: str = "H4"              # "H4", "H1", "M15", or "M5"
    break_tf: str = "H4"               # "H4" (classic), or "H1" / "M15" / "M5" (fast intraday breakout of H4 level)
    pivot_left: int = 2
    pivot_right: int = 2
    min_touches: int = 1
    cluster_tol_atr: float = 0.45
    max_zone_age_h4: int = 90
    break_margin_atr: float = 0.15
    break_min_body_atr: float = 0.40
    retest_window_h4: int = 8
    retest_tol_atr: float = 0.25
    max_pierce_atr: float = 0.60
    use_h4_trend_filter: bool = True
    strict_h4_trend: bool = False
    require_h1_align: bool = False
    fast_break_margin_atr: float = 0.25
    fast_break_min_body_atr: float = 0.50
    fast_retest_tol_atr: float = 0.40
    fast_max_pierce_atr: float = 0.80
    fast_retest_window_bars: int = 12
    min_h4_adx: float = 0.0
    killzone_start_utc: int = 0
    killzone_end_utc: int = 24
    sl_buffer_atr: float = 0.35
    min_sl_atr: float = 0.50
    max_sl_atr: float = 4.50
    max_trades_per_day: int = 2
    require_candle_confirm: bool = True  # Engulfing / Pinbar / Marubozu confirmation at retest zone


class MT5H4BreakoutRetestEngine:
    """Zero-lookahead H4 Horizontal Support & Resistance Breakout + Retest Engine."""

    def __init__(
        self,
        symbol: str,
        config: MT5H4BreakoutRetestConfig | None = None,
        tm_config: TradeManagementConfig | None = None,
    ) -> None:
        self.symbol = symbol
        self.cfg = config or MT5H4BreakoutRetestConfig()
        self.tm = tm_config or TradeManagementConfig(
            tp1_r=1.0, tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=2.5
        )

        self._h4_agg = H4CandleAggregator()
        self._h4_ema_fast = IncrementalEMA(20)
        self._h4_ema_slow = IncrementalEMA(50)
        self._h4_atr = IncrementalATR(14)
        self._h4_adx = IncrementalADX(14)
        self._h4_close: float | None = None

        self._h1_ema_fast = IncrementalEMA(20)
        self._h1_ema_slow = IncrementalEMA(50)
        self._h1_close_val: float | None = None

        self._h1_atr = IncrementalATR(14)
        self._m15_atr = IncrementalATR(14)
        self._m5_atr = IncrementalATR(14)

        win_len = self.cfg.pivot_left + self.cfg.pivot_right + 1
        self._h4_win: deque[tuple[int, Candle]] = deque(maxlen=win_len)
        self._h4_idx = 0
        self.zones: list[H4SRZone] = []
        self.pending_retests: list[PendingH4Retest] = []
        self._fast_pending: list[dict[str, object]] = []

        self._cur_day: str | None = None
        self._trades_today = 0
        self._pending_signal: TradeSignal | None = None
        self._prev_retest_bar: Candle | None = None

    @property
    def h4_trend(self) -> Direction:
        f, s = self._h4_ema_fast.value, self._h4_ema_slow.value
        if f is None or s is None or self._h4_close is None:
            return Direction.NEUTRAL
        if f > s and self._h4_close > s:
            return Direction.LONG
        if f < s and self._h4_close < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    @property
    def h1_trend(self) -> Direction:
        return self.h4_trend

    @property
    def active_trend(self) -> Direction:
        return self.h4_trend

    def _add_or_merge_zone(self, kind: str, price: float, h4_idx: int, h4_atr: float) -> None:
        tol = self.cfg.cluster_tol_atr * h4_atr
        for z in reversed(self.zones):
            if not z.broken and z.kind == kind and abs(z.price - price) <= tol:
                z.price = (z.price * z.touches + price) / (z.touches + 1)
                z.touches += 1
                z.last_h4_idx = h4_idx
                return
        self.zones.append(
            H4SRZone(
                kind=kind,
                price=price,
                touches=1,
                created_h4_idx=h4_idx,
                last_h4_idx=h4_idx,
                broken=False,
            )
        )
        if len(self.zones) > 16:
            self.zones = self.zones[-16:]

    def _trend_allows(self, direction: Direction) -> bool:
        if not self.cfg.use_h4_trend_filter:
            return True
        tr = self.h4_trend
        if self.cfg.strict_h4_trend:
            return tr == direction
        if direction == Direction.LONG:
            return tr != Direction.SHORT
        if direction == Direction.SHORT:
            return tr != Direction.LONG
        return False

    def _check_retest_candle(self, bar: Candle, bar_close_ep: int, local_atr: float, tf_name: str) -> None:
        prev_bar = self._prev_retest_bar
        self._prev_retest_bar = bar
        if not self.pending_retests or local_atr <= 0.0:
            return
        dt = datetime.fromtimestamp(bar_close_ep, tz=timezone.utc)
        day_str = dt.strftime("%Y-%m-%d")
        if day_str != self._cur_day:
            self._cur_day = day_str
            self._trades_today = 0
        if not (self.cfg.killzone_start_utc <= dt.hour < self.cfg.killzone_end_utc):
            return
        if self._trades_today >= self.cfg.max_trades_per_day:
            return

        remaining: list[PendingH4Retest] = []
        triggered = False
        for setup in self.pending_retests:
            if bar.epoch < setup.armed_epoch:
                remaining.append(setup)
                continue

            # Expire stale armed retests immediately if H4 or H1 trend has reversed against setup
            if not self._trend_allows(setup.direction):
                continue
            if self.cfg.require_h1_align and self.h1_trend != setup.direction:
                continue
            if setup.direction == Direction.LONG and self.h1_trend == Direction.SHORT:
                continue
            if setup.direction == Direction.SHORT and self.h1_trend == Direction.LONG:
                continue

            lvl = setup.level
            tol = self.cfg.retest_tol_atr * setup.break_h4_atr
            max_pierce = self.cfg.max_pierce_atr * setup.break_h4_atr

            if setup.direction == Direction.LONG and bar.close < lvl - max_pierce:
                continue
            if setup.direction == Direction.SHORT and bar.close > lvl + max_pierce:
                continue

            if triggered:
                remaining.append(setup)
                continue

            sig: TradeSignal | None = None
            if setup.direction == Direction.LONG:
                touched = bar.low <= lvl + tol and bar.low >= lvl - max_pierce
                lower_wick = min(bar.open, bar.close) - bar.low
                rejected = bar.close > lvl and (bar.is_bullish or lower_wick >= max(bar.body, 1e-9))
                pa_ok, pa_name = (
                    has_price_action_confirmation(prev_bar, bar, Direction.LONG)
                    if self.cfg.require_candle_confirm
                    else (True, None)
                )
                if touched and rejected and pa_ok:
                    entry = bar.close
                    sl = min(bar.low, lvl) - self.cfg.sl_buffer_atr * local_atr
                    sl_dist = entry - sl
                    if self.cfg.min_sl_atr * local_atr <= sl_dist <= self.cfg.max_sl_atr * local_atr:
                        sig = TradeSignal(
                            symbol=self.symbol,
                            direction=Direction.LONG,
                            entry_price=entry,
                            stop_loss=sl,
                            tp1=entry + self.tm.tp1_r * sl_dist,
                            tp2=entry + self.tm.tp2_r * sl_dist,
                            timestamp=bar_close_ep,
                            reason=f"H4 Resistance Breakout & {tf_name} Retest Bounce at {lvl:.4f} (H4 {self.h4_trend.value})",
                            confluence_score=84 if setup.zone_touches >= 2 else 80,
                            metadata={
                                "strategy": "h4_breakout_retest",
                                "retest_tf": tf_name,
                                "h4_level": lvl,
                                "zone_touches": setup.zone_touches,
                            },
                        )
            elif setup.direction == Direction.SHORT:
                touched = bar.high >= lvl - tol and bar.high <= lvl + max_pierce
                upper_wick = bar.high - max(bar.open, bar.close)
                rejected = bar.close < lvl and (bar.is_bearish or upper_wick >= max(bar.body, 1e-9))
                pa_ok, pa_name = (
                    has_price_action_confirmation(prev_bar, bar, Direction.SHORT)
                    if self.cfg.require_candle_confirm
                    else (True, None)
                )
                if touched and rejected and pa_ok:
                    entry = bar.close
                    sl = max(bar.high, lvl) + self.cfg.sl_buffer_atr * local_atr
                    sl_dist = sl - entry
                    if self.cfg.min_sl_atr * local_atr <= sl_dist <= self.cfg.max_sl_atr * local_atr:
                        sig = TradeSignal(
                            symbol=self.symbol,
                            direction=Direction.SHORT,
                            entry_price=entry,
                            stop_loss=sl,
                            tp1=entry - self.tm.tp1_r * sl_dist,
                            tp2=entry - self.tm.tp2_r * sl_dist,
                            timestamp=bar_close_ep,
                            reason=f"H4 Support Breakdown & {tf_name} Retest Rejection at {lvl:.4f} (H4 {self.h4_trend.value})",
                            confluence_score=84 if setup.zone_touches >= 2 else 80,
                            metadata={
                                "strategy": "h4_breakout_retest",
                                "retest_tf": tf_name,
                                "h4_level": lvl,
                                "zone_touches": setup.zone_touches,
                            },
                        )

            if sig is not None:
                self._pending_signal = sig
                self._trades_today += 1
                triggered = True
            else:
                remaining.append(setup)

        self.pending_retests = remaining

    def _on_h4_close(self, h4: Candle) -> None:
        idx = self._h4_idx
        self._h4_idx += 1
        self._h4_ema_fast.update(h4.close)
        self._h4_ema_slow.update(h4.close)
        h4_atr = self._h4_atr.update(h4)
        self._h4_adx.update(h4)
        self._h4_close = h4.close
        h4_close_ep = h4.close_epoch if h4.close_epoch is not None else h4.epoch + 14400

        if self.cfg.retest_tf.upper() == "H4" and h4_atr is not None and h4_atr > 0.0:
            self._check_retest_candle(h4, h4_close_ep, h4_atr, "H4")

        next_pending: list[PendingH4Retest] = []
        for s in self.pending_retests:
            s.bars_remaining_h4 -= 1
            if s.bars_remaining_h4 <= 0:
                continue
            if h4_atr is not None:
                if s.direction == Direction.LONG and h4.close < s.level - self.cfg.max_pierce_atr * h4_atr:
                    continue
                if s.direction == Direction.SHORT and h4.close > s.level + self.cfg.max_pierce_atr * h4_atr:
                    continue
            next_pending.append(s)
        self.pending_retests = next_pending

        self._h4_win.append((idx, h4))
        if len(self._h4_win) == self._h4_win.maxlen and h4_atr is not None and h4_atr > 0.0:
            center_pos = self.cfg.pivot_left
            c_idx, c_bar = self._h4_win[center_pos]
            is_sh = all(
                c_bar.high >= b.high for pos, (_, b) in enumerate(self._h4_win) if pos != center_pos
            ) and any(
                c_bar.high > b.high for pos, (_, b) in enumerate(self._h4_win) if pos != center_pos
            )
            is_sl = all(
                c_bar.low <= b.low for pos, (_, b) in enumerate(self._h4_win) if pos != center_pos
            ) and any(
                c_bar.low < b.low for pos, (_, b) in enumerate(self._h4_win) if pos != center_pos
            )
            if is_sh:
                self._add_or_merge_zone("RESISTANCE", c_bar.high, c_idx, h4_atr)
            if is_sl:
                self._add_or_merge_zone("SUPPORT", c_bar.low, c_idx, h4_atr)

        self.zones = [
            z for z in self.zones if (not z.broken) and (idx - z.last_h4_idx) <= self.cfg.max_zone_age_h4
        ]

        if h4_atr is None or h4_atr <= 0.0:
            return
        if self.cfg.min_h4_adx > 0.0:
            adx = self._h4_adx.value
            if adx is None or adx < self.cfg.min_h4_adx:
                return

        margin = self.cfg.break_margin_atr * h4_atr
        min_body = self.cfg.break_min_body_atr * h4_atr
        for z in self.zones:
            if z.broken or z.touches < self.cfg.min_touches:
                continue
            if (
                z.kind == "RESISTANCE"
                and h4.is_bullish
                and h4.open <= z.price + 0.35 * h4_atr
                and h4.close > z.price + margin
                and h4.body >= min_body
                and self._trend_allows(Direction.LONG)
            ):
                z.broken = True
                self.pending_retests.append(
                    PendingH4Retest(
                        direction=Direction.LONG,
                        level=z.price,
                        break_h4_atr=h4_atr,
                        zone_touches=z.touches,
                        armed_epoch=h4_close_ep,
                        bars_remaining_h4=self.cfg.retest_window_h4,
                    )
                )
            elif (
                z.kind == "SUPPORT"
                and h4.is_bearish
                and h4.open >= z.price - 0.35 * h4_atr
                and h4.close < z.price - margin
                and h4.body >= min_body
                and self._trend_allows(Direction.SHORT)
            ):
                z.broken = True
                self.pending_retests.append(
                    PendingH4Retest(
                        direction=Direction.SHORT,
                        level=z.price,
                        break_h4_atr=h4_atr,
                        zone_touches=z.touches,
                        armed_epoch=h4_close_ep,
                        bars_remaining_h4=self.cfg.retest_window_h4,
                    )
                )
        if len(self.pending_retests) > 4:
            self.pending_retests = self.pending_retests[-4:]

    @property
    def h1_real_trend(self) -> Direction:
        f, s = self._h1_ema_fast.value, self._h1_ema_slow.value
        if f is None or s is None or self._h1_close_val is None:
            return Direction.NEUTRAL
        if f > s and self._h1_close_val > s:
            return Direction.LONG
        if f < s and self._h1_close_val < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    def _fast_trend_allows(self, direction: Direction) -> bool:
        if not self._trend_allows(direction):
            return False
        if self.cfg.require_h1_align:
            if self.h1_real_trend != direction or self.h4_trend != direction:
                return False
        return True

    def _check_fast_breakout(self, bar: Candle, close_ep: int, local_atr: float) -> None:
        if local_atr <= 0.0 or not self.zones:
            return
        margin = self.cfg.fast_break_margin_atr * local_atr
        min_body = self.cfg.fast_break_min_body_atr * local_atr
        for z in self.zones:
            if z.broken or z.touches < self.cfg.min_touches:
                continue
            if (
                z.kind == "RESISTANCE"
                and bar.is_bullish
                and bar.open <= z.price + 0.50 * local_atr
                and bar.close > z.price + margin
                and bar.body >= min_body
                and self._fast_trend_allows(Direction.LONG)
            ):
                z.broken = True
                self._fast_pending.append(
                    {
                        "direction": Direction.LONG,
                        "level": z.price,
                        "break_atr": local_atr,
                        "zone_touches": z.touches,
                        "armed_epoch": close_ep,
                        "bars_left": self.cfg.fast_retest_window_bars,
                    }
                )
            elif (
                z.kind == "SUPPORT"
                and bar.is_bearish
                and bar.open >= z.price - 0.50 * local_atr
                and bar.close < z.price - margin
                and bar.body >= min_body
                and self._fast_trend_allows(Direction.SHORT)
            ):
                z.broken = True
                self._fast_pending.append(
                    {
                        "direction": Direction.SHORT,
                        "level": z.price,
                        "break_atr": local_atr,
                        "zone_touches": z.touches,
                        "armed_epoch": close_ep,
                        "bars_left": self.cfg.fast_retest_window_bars,
                    }
                )
        if len(self._fast_pending) > 4:
            self._fast_pending = self._fast_pending[-4:]

    def _check_fast_retest(self, bar: Candle, bar_close_ep: int, local_atr: float, tf_name: str) -> None:
        prev_bar = self._prev_retest_bar
        self._prev_retest_bar = bar
        if not self._fast_pending or local_atr <= 0.0:
            return
        dt = datetime.fromtimestamp(bar_close_ep, tz=timezone.utc)
        day_str = dt.strftime("%Y-%m-%d")
        if day_str != self._cur_day:
            self._cur_day = day_str
            self._trades_today = 0
        if not (self.cfg.killzone_start_utc <= dt.hour < self.cfg.killzone_end_utc):
            return
        if self._trades_today >= self.cfg.max_trades_per_day:
            return

        b_tf = self.cfg.break_tf.upper()
        remaining: list[dict[str, object]] = []
        triggered = False
        for setup in self._fast_pending:
            armed_ep = int(setup["armed_epoch"])  # type: ignore[arg-type]
            if bar.epoch < armed_ep:
                remaining.append(setup)
                continue
            bars_left = int(setup["bars_left"]) - 1  # type: ignore[arg-type]
            setup["bars_left"] = bars_left
            if bars_left <= 0:
                continue

            lvl = float(setup["level"])  # type: ignore[arg-type]
            ref_atr = max(local_atr, float(setup["break_atr"]))  # type: ignore[arg-type]
            tol = self.cfg.fast_retest_tol_atr * ref_atr
            max_pierce = self.cfg.fast_max_pierce_atr * ref_atr
            direction = setup["direction"]
            z_touches = int(setup["zone_touches"])  # type: ignore[arg-type]

            if direction == Direction.LONG and bar.close < lvl - max_pierce:
                continue
            if direction == Direction.SHORT and bar.close > lvl + max_pierce:
                continue
            if triggered:
                remaining.append(setup)
                continue

            sig: TradeSignal | None = None
            if direction == Direction.LONG:
                touched = bar.low <= lvl + tol and bar.low >= lvl - max_pierce
                lower_wick = min(bar.open, bar.close) - bar.low
                rejected = bar.close > lvl and (bar.is_bullish or lower_wick >= max(bar.body, 1e-9))
                pa_ok, pa_name = (
                    has_price_action_confirmation(prev_bar, bar, Direction.LONG)
                    if self.cfg.require_candle_confirm
                    else (True, None)
                )
                if touched and rejected and pa_ok:
                    entry = bar.close
                    sl = min(bar.low, lvl) - self.cfg.sl_buffer_atr * local_atr
                    sl_dist = entry - sl
                    if self.cfg.min_sl_atr * local_atr <= sl_dist <= self.cfg.max_sl_atr * local_atr:
                        sig = TradeSignal(
                            symbol=self.symbol,
                            direction=Direction.LONG,
                            entry_price=entry,
                            stop_loss=sl,
                            tp1=entry + self.tm.tp1_r * sl_dist,
                            tp2=entry + self.tm.tp2_r * sl_dist,
                            timestamp=bar_close_ep,
                            reason=f"H4 Resistance {b_tf}-Breakout & {tf_name} Retest Bounce at {lvl:.4f} (H4+H1 LONG)",
                            confluence_score=84 if z_touches >= 2 else 80,
                            metadata={
                                "strategy": "h4_breakout_retest",
                                "break_tf": b_tf,
                                "retest_tf": tf_name,
                                "h4_level": lvl,
                                "zone_touches": z_touches,
                            },
                        )
            elif direction == Direction.SHORT:
                touched = bar.high >= lvl - tol and bar.high <= lvl + max_pierce
                upper_wick = bar.high - max(bar.open, bar.close)
                rejected = bar.close < lvl and (bar.is_bearish or upper_wick >= max(bar.body, 1e-9))
                pa_ok, pa_name = (
                    has_price_action_confirmation(prev_bar, bar, Direction.SHORT)
                    if self.cfg.require_candle_confirm
                    else (True, None)
                )
                if touched and rejected and pa_ok:
                    entry = bar.close
                    sl = max(bar.high, lvl) + self.cfg.sl_buffer_atr * local_atr
                    sl_dist = sl - entry
                    if self.cfg.min_sl_atr * local_atr <= sl_dist <= self.cfg.max_sl_atr * local_atr:
                        sig = TradeSignal(
                            symbol=self.symbol,
                            direction=Direction.SHORT,
                            entry_price=entry,
                            stop_loss=sl,
                            tp1=entry - self.tm.tp1_r * sl_dist,
                            tp2=entry - self.tm.tp2_r * sl_dist,
                            timestamp=bar_close_ep,
                            reason=f"H4 Support {b_tf}-Breakdown & {tf_name} Retest Rejection at {lvl:.4f} (H4+H1 SHORT)",
                            confluence_score=84 if z_touches >= 2 else 80,
                            metadata={
                                "strategy": "h4_breakout_retest",
                                "break_tf": b_tf,
                                "retest_tf": tf_name,
                                "h4_level": lvl,
                                "zone_touches": z_touches,
                            },
                        )
            if sig is not None:
                self._pending_signal = sig
                self._trades_today += 1
                triggered = True
            else:
                remaining.append(setup)
        self._fast_pending = remaining

    def _on_h4_zones_only(self, h4: Candle) -> None:
        idx = self._h4_idx
        self._h4_idx += 1
        self._h4_ema_fast.update(h4.close)
        self._h4_ema_slow.update(h4.close)
        h4_atr = self._h4_atr.update(h4)
        self._h4_adx.update(h4)
        self._h4_close = h4.close
        self._h4_win.append((idx, h4))
        if len(self._h4_win) == self._h4_win.maxlen and h4_atr is not None and h4_atr > 0.0:
            center_pos = self.cfg.pivot_left
            c_idx, c_bar = self._h4_win[center_pos]
            is_sh = all(
                c_bar.high >= b.high for pos, (_, b) in enumerate(self._h4_win) if pos != center_pos
            ) and any(
                c_bar.high > b.high for pos, (_, b) in enumerate(self._h4_win) if pos != center_pos
            )
            is_sl = all(
                c_bar.low <= b.low for pos, (_, b) in enumerate(self._h4_win) if pos != center_pos
            ) and any(
                c_bar.low < b.low for pos, (_, b) in enumerate(self._h4_win) if pos != center_pos
            )
            if is_sh:
                self._add_or_merge_zone("RESISTANCE", c_bar.high, c_idx, h4_atr)
            if is_sl:
                self._add_or_merge_zone("SUPPORT", c_bar.low, c_idx, h4_atr)
        self.zones = [
            z for z in self.zones if (not z.broken) and (idx - z.last_h4_idx) <= self.cfg.max_zone_age_h4
        ]

    def on_h1_close(self, h1_candle: Candle) -> Direction:
        self._h1_ema_fast.update(h1_candle.close)
        self._h1_ema_slow.update(h1_candle.close)
        self._h1_close_val = h1_candle.close
        h1_atr = self._h1_atr.update(h1_candle)
        h1_close_ep = h1_candle.close_epoch if h1_candle.close_epoch is not None else h1_candle.epoch + 3600
        b_tf = self.cfg.break_tf.upper()
        if b_tf != "H4":
            if self.cfg.retest_tf.upper() == "H1" and h1_atr is not None and h1_atr > 0.0:
                self._check_fast_retest(h1_candle, h1_close_ep, h1_atr, "H1")
            if b_tf == "H1" and h1_atr is not None and h1_atr > 0.0:
                self._check_fast_breakout(h1_candle, h1_close_ep, h1_atr)
            for h4 in self._h4_agg.update(h1_candle):
                self._on_h4_zones_only(h4)
            return self.h4_trend
        if self.cfg.retest_tf.upper() == "H1" and h1_atr is not None and h1_atr > 0.0:
            self._check_retest_candle(h1_candle, h1_close_ep, h1_atr, "H1")
        for h4 in self._h4_agg.update(h1_candle):
            self._on_h4_close(h4)
        return self.h4_trend

    def on_m15_close(self, bar: Candle) -> list:
        m15_atr = self._m15_atr.update(bar)
        close_ep = bar.close_epoch if bar.close_epoch is not None else bar.epoch + 900
        b_tf = self.cfg.break_tf.upper()
        if b_tf != "H4":
            if self.cfg.retest_tf.upper() == "M15" and m15_atr is not None and m15_atr > 0.0:
                self._check_fast_retest(bar, close_ep, m15_atr, "M15")
            if b_tf == "M15" and m15_atr is not None and m15_atr > 0.0:
                self._check_fast_breakout(bar, close_ep, m15_atr)
            return []
        if self.cfg.retest_tf.upper() == "M15" and m15_atr is not None and m15_atr > 0.0:
            self._check_retest_candle(bar, close_ep, m15_atr, "M15")
        return []

    def on_m5_close(self, m5_candle: Candle) -> TradeSignal | None:
        m5_atr = self._m5_atr.update(m5_candle)
        close_ep = m5_candle.close_epoch if m5_candle.close_epoch is not None else m5_candle.epoch + 300
        b_tf = self.cfg.break_tf.upper()
        if b_tf != "H4":
            if self.cfg.retest_tf.upper() == "M5" and m5_atr is not None and m5_atr > 0.0:
                self._check_fast_retest(m5_candle, close_ep, m5_atr, "M5")
            if b_tf == "M5" and m5_atr is not None and m5_atr > 0.0:
                self._check_fast_breakout(m5_candle, close_ep, m5_atr)
        elif self.cfg.retest_tf.upper() == "M5" and m5_atr is not None and m5_atr > 0.0:
            self._check_retest_candle(m5_candle, close_ep, m5_atr, "M5")
        if self._pending_signal is not None:
            sig = self._pending_signal
            self._pending_signal = None
            return sig
        return None



# ==============================================================================
# SMART TOP-2 MULTI-STRATEGY ENSEMBLE ENGINE
# ==============================================================================

class MultiStrategyEnsembleEngine:
    """Runs 2+ OOS-verified strategy engines in lockstep on one market (strict max 1 open trade).

    Feeds every closed H1, M15, and M5 bar to each member engine in priority order and emits
    the highest-priority valid TradeSignal with `metadata['ensemble_member']` annotated.
    """

    def __init__(self, members: list[tuple[str, object]]) -> None:
        if not members:
            raise ValueError("MultiStrategyEnsembleEngine requires at least one member engine")
        self.members: list[tuple[str, object]] = list(members)
        self.primary_strategy: str = self.members[0][0]
        self.primary_engine: object = self.members[0][1]

    @property
    def active_trend(self) -> Direction:
        eng = self.primary_engine
        for attr in ("active_trend", "h4_trend", "h4_bias", "h1_bias"):
            val = getattr(eng, attr, None)
            if isinstance(val, Direction):
                return val
        return Direction.NEUTRAL

    @property
    def h4_trend(self) -> Direction:
        eng = self.primary_engine
        for attr in ("h4_trend", "h4_bias", "active_trend"):
            val = getattr(eng, attr, None)
            if isinstance(val, Direction):
                return val
        return Direction.NEUTRAL

    @property
    def h1_trend(self) -> Direction:
        eng = self.primary_engine
        for attr in ("h1_trend", "h1_bias", "active_trend"):
            val = getattr(eng, attr, None)
            if isinstance(val, Direction):
                return val
        return Direction.NEUTRAL

    def on_h1_close(self, h1_candle: Candle) -> Direction:
        first_dir: Direction | None = None
        for _, eng in self.members:
            d = eng.on_h1_close(h1_candle)  # type: ignore[attr-defined]
            if first_dir is None and isinstance(d, Direction):
                first_dir = d
        return first_dir if first_dir is not None else self.active_trend

    def on_m15_close(self, m15_candle: Candle) -> list:
        sweeps: list = []
        for _, eng in self.members:
            res = eng.on_m15_close(m15_candle)  # type: ignore[attr-defined]
            if res:
                sweeps.extend(res)
        return sweeps

    def on_m5_close(self, m5_candle: Candle) -> TradeSignal | None:
        chosen: TradeSignal | None = None
        for strat_name, eng in self.members:
            sig = eng.on_m5_close(m5_candle)  # type: ignore[attr-defined]
            if sig is not None and chosen is None:
                meta = dict(sig.metadata or {})
                meta["ensemble_member"] = strat_name
                chosen = TradeSignal(
                    symbol=sig.symbol,
                    direction=sig.direction,
                    entry_price=sig.entry_price,
                    stop_loss=sig.stop_loss,
                    tp1=sig.tp1,
                    tp2=sig.tp2,
                    timestamp=sig.timestamp,
                    reason=f"[{strat_name}] {sig.reason}",
                    order_type=sig.order_type,
                    limit_expiry_bars=sig.limit_expiry_bars,
                    confluence_score=sig.confluence_score,
                    metadata=meta,
                )
        return chosen


@dataclass(frozen=True)
class MT5DonchianBreakoutConfig:
    """20-bar M15 Donchian Channel Breakout aligned with H1 EMA(50) trend."""

    period: int = 20
    sl_atr_mult: float = 1.5
    cooldown_sec: int = 3600
    killzone_start_utc: int = 0
    killzone_end_utc: int = 24


class MT5DonchianBreakoutEngine:
    """Zero-lookahead M15 Donchian Channel Breakout aligned with H1 EMA(50)."""

    def __init__(
        self,
        symbol: str,
        config: MT5DonchianBreakoutConfig | None = None,
        tm_config: TradeManagementConfig | None = None,
    ) -> None:
        self.symbol = symbol
        self.config = config or MT5DonchianBreakoutConfig()
        self.tm_config = tm_config or TradeManagementConfig()
        self.h1_ema50 = IncrementalEMA(50)
        self.h1_close: float | None = None
        self._h4_agg = H4CandleAggregator()
        self._h4_ema_fast = IncrementalEMA(20)
        self._h4_ema_slow = IncrementalEMA(50)
        self._h4_close: float | None = None
        self.m15_atr = IncrementalATR(14)
        self._highs: deque[float] = deque(maxlen=self.config.period)
        self._lows: deque[float] = deque(maxlen=self.config.period)
        self._pending: TradeSignal | None = None
        self._last_sig_ts: int = 0
        self.active_trend: Direction = Direction.NEUTRAL

    @property
    def h4_trend(self) -> Direction:
        f, s = self._h4_ema_fast.value, self._h4_ema_slow.value
        if f is None or s is None or self._h4_close is None:
            return Direction.NEUTRAL
        if f > s and self._h4_close > s:
            return Direction.LONG
        if f < s and self._h4_close < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    def on_h1_close(self, h1_candle: Candle) -> Direction:
        ema = self.h1_ema50.update(h1_candle.close)
        self.h1_close = h1_candle.close
        for h4 in self._h4_agg.update(h1_candle):
            self._h4_ema_fast.update(h4.close)
            self._h4_ema_slow.update(h4.close)
            self._h4_close = h4.close
        if ema is not None:
            self.active_trend = Direction.LONG if h1_candle.close > ema else Direction.SHORT
        return self.active_trend

    def on_m15_close(self, m15_candle: Candle) -> list:
        atr = self.m15_atr.update(m15_candle)
        ema = self.h1_ema50.value
        hour = datetime.fromtimestamp(m15_candle.epoch, tz=timezone.utc).hour
        in_kz = self.config.killzone_start_utc <= hour < self.config.killzone_end_utc
        if (
            in_kz
            and len(self._highs) == self.config.period
            and atr is not None
            and atr > 0
            and ema is not None
            and self.h1_close is not None
            and (m15_candle.epoch - self._last_sig_ts) >= self.config.cooldown_sec
        ):
            prev_hi = max(self._highs)
            prev_lo = min(self._lows)
            tp1_r = float(self.tm_config.tp1_r)
            tp2_r = float(self.tm_config.tp2_r)
            h4_dir = self.h4_trend
            if m15_candle.close > prev_hi and self.h1_close > ema and h4_dir != Direction.SHORT:
                sl = m15_candle.close - self.config.sl_atr_mult * atr
                risk = m15_candle.close - sl
                if risk > 0:
                    self._last_sig_ts = m15_candle.epoch
                    self._pending = TradeSignal(
                        symbol=self.symbol,
                        direction=Direction.LONG,
                        entry_price=m15_candle.close,
                        stop_loss=sl,
                        tp1=m15_candle.close + tp1_r * risk,
                        tp2=m15_candle.close + tp2_r * risk,
                        confluence_score=80,
                        reason=f"Donchian {self.config.period}-bar M15 Breakout LONG (H4/H1 aligned)",
                        timestamp=m15_candle.epoch,
                    )
            elif m15_candle.close < prev_lo and self.h1_close < ema and h4_dir != Direction.LONG:
                sl = m15_candle.close + self.config.sl_atr_mult * atr
                risk = sl - m15_candle.close
                if risk > 0:
                    self._last_sig_ts = m15_candle.epoch
                    self._pending = TradeSignal(
                        symbol=self.symbol,
                        direction=Direction.SHORT,
                        entry_price=m15_candle.close,
                        stop_loss=sl,
                        tp1=m15_candle.close - tp1_r * risk,
                        tp2=m15_candle.close - tp2_r * risk,
                        confluence_score=80,
                        reason=f"Donchian {self.config.period}-bar M15 Breakout SHORT (H1 aligned)",
                        timestamp=m15_candle.epoch,
                    )
        self._highs.append(m15_candle.high)
        self._lows.append(m15_candle.low)
        return []

    def on_m5_close(self, m5_candle: Candle) -> TradeSignal | None:
        if self._pending is not None:
            sig = self._pending
            self._pending = None
            return sig
        return None
