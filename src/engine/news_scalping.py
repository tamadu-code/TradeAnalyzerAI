from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from typing import Any

from src.engine.indicators import IncrementalATR, IncrementalEMA
from src.engine.mt5_strategies import IncrementalRSI
from src.models import Candle, Direction, TradeSignal

# Top 4 institutional FX & Gold instruments for Post-News Fundamental Scalping
FUNDAMENTAL_SCALP_SYMBOLS: tuple[str, ...] = (
    "frxXAUUSD",
    "frxEURUSD",
    "frxGBPUSD",
    "frxUSDJPY",
)

# Macro releases where LOWER actual than forecast is BULLISH for the currency
_INVERTED_INDICATORS: tuple[str, ...] = (
    "unemployment",
    "jobless",
    "claims",
)


@dataclass(frozen=True, slots=True)
class FundamentalScalpConfig:
    """Configuration for the isolated Demo-Only Post-News Fundamental FX Scalp Engine."""

    enabled: bool = False
    symbols: tuple[str, ...] = FUNDAMENTAL_SCALP_SYMBOLS
    wait_after_release_min: int = 10   # Skip chaotic 0-10m spread spike & whipsaw
    window_end_min: int = 90           # Trade post-news institutional drift up to +90m
    min_impulse_atr_with_actual: float = 1.20
    min_impulse_atr_fallback: float = 1.60
    min_body_ratio: float = 0.45
    min_sl_atr: float = 1.0
    max_sl_atr: float = 2.4
    sl_wick_buffer_atr: float = 0.35
    tp_r: float = 2.00


def parse_calendar_number(raw: str | None) -> float | None:
    """Parse ForexFactory numeric strings like '256K', '-12K', '3.8%', '0.4%', '1.2M'."""
    if not raw:
        return None
    s = str(raw).strip().replace(",", "")
    m = re.match(r"^([+-]?\d+(?:\.\d+)?)\s*([KMB%]?)$", s, re.IGNORECASE)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).upper()
    if unit == "K":
        val *= 1_000.0
    elif unit == "M":
        val *= 1_000_000.0
    elif unit == "B":
        val *= 1_000_000_000.0
    return val


def evaluate_fundamental_surprise(
    title: str,
    currency: str,
    actual: str | None,
    forecast: str | None,
) -> tuple[str | None, str]:
    """Return `(currency_bias, reason)` where `currency_bias` is `'BULLISH'`, `'BEARISH'`, or `None`."""
    act_val = parse_calendar_number(actual)
    fc_val = parse_calendar_number(forecast)
    if act_val is None or fc_val is None:
        return (None, "Awaiting calendar actual vs forecast")
    if abs(act_val - fc_val) <= 1e-9:
        return (None, f"{currency} {title} printed in-line ({actual} vs {forecast})")

    t_low = title.lower()
    inverted = any(kw in t_low for kw in _INVERTED_INDICATORS)
    higher = act_val > fc_val
    is_bullish = (not higher) if inverted else higher
    bias = "BULLISH" if is_bullish else "BEARISH"
    return (bias, f"{currency} {title}: Actual {actual} vs Forecast {forecast} -> {currency} {bias}")


def map_currency_bias_to_symbol(symbol: str, currency: str, currency_bias: str) -> Direction:
    """Translate a currency's fundamental bias (`BULLISH`/`BEARISH`) into `LONG`/`SHORT` on `symbol`."""
    s = str(symbol or "").strip()
    ccy = str(currency or "").strip().upper()
    bias = str(currency_bias or "").strip().upper()
    if not s.startswith("frx") or len(s) < 9 or bias not in ("BULLISH", "BEARISH"):
        return Direction.NEUTRAL
    base = s[3:6].upper()
    quote = s[6:9].upper()
    if ccy == base:
        return Direction.LONG if bias == "BULLISH" else Direction.SHORT
    if ccy == quote:
        return Direction.SHORT if bias == "BULLISH" else Direction.LONG
    return Direction.NEUTRAL


class FundamentalNewsScalpEngine:
    """Isolated Post-News Fundamental FX & Gold M5 Scalping Engine.

    How it works around high-impact releases (e.g. US NFP, CPI, FOMC, GDP):
      1. Sits out the chaotic 0-10 minute release spike while spreads widen.
      2. Anchors the last M5 close strictly before `event_epoch` and measures the
         institutional post-news displacement at +10m..+90m.
      3. Combines Actual-vs-Forecast fundamental surprise (when published) with
         sustained M5 price-impulse confirmation (>= 1.2x ATR with calendar surprise,
         or >= 1.6x ATR sustained displacement fallback if calendar JSON lags).
      4. Enters ONLY in the confirmed fundamental direction on a clean M5 EMA 9/21
         pullback-continuation candle, keeping Day Trading 100% isolated.
    """

    def __init__(self, symbol: str, config: FundamentalScalpConfig | None = None) -> None:
        self.symbol = symbol
        self.cfg = config or FundamentalScalpConfig()
        self._m5_ema9 = IncrementalEMA(9)
        self._m5_ema21 = IncrementalEMA(21)
        self._m5_rsi = IncrementalRSI(14)
        self._m5_atr = IncrementalATR(14)
        self._recent_m5: deque[Candle] = deque(maxlen=60)
        self._last_signal_event_epoch: int | None = None

    def on_m5_candle(
        self,
        candle: Candle,
        active_post_news_events: list[dict[str, Any]] | None = None,
    ) -> TradeSignal | None:
        """Update M5 indicators and evaluate a Post-News Fundamental Scalp if inside +10m..+90m window."""
        prev = self._recent_m5[-1] if self._recent_m5 else None
        self._m5_ema9.update(candle.close)
        self._m5_ema21.update(candle.close)
        self._m5_rsi.update(candle.close)
        self._m5_atr.update(candle)
        self._recent_m5.append(candle)

        if not active_post_news_events or prev is None:
            return None

        ema9 = self._m5_ema9.value
        ema21 = self._m5_ema21.value
        rsi = self._m5_rsi.value
        atr = self._m5_atr.value
        if ema9 is None or ema21 is None or rsi is None or atr is None or atr <= 0.0:
            return None

        if candle.body_ratio < self.cfg.min_body_ratio:
            return None

        # Evaluate most recent active high-impact event for this symbol
        ev = active_post_news_events[0]
        ev_ep = int(ev.get("epoch") or 0)
        if ev_ep <= 0:
            return None
        # Cap to at most 1 scalp entry per high-impact news release
        if self._last_signal_event_epoch == ev_ep:
            return None

        # Locate pre-news anchor candle (last M5 bar closing at or before release epoch)
        anchor: Candle | None = None
        post_bars: list[Candle] = []
        for b in self._recent_m5:
            b_ce = b.close_epoch if b.close_epoch is not None else b.epoch + 300
            if b_ce <= ev_ep:
                anchor = b
            else:
                post_bars.append(b)
        if anchor is None or not post_bars:
            return None

        displacement = candle.close - anchor.close
        disp_atr = abs(displacement) / atr
        impulse_dir = Direction.LONG if displacement > 0 else (Direction.SHORT if displacement < 0 else Direction.NEUTRAL)
        if impulse_dir == Direction.NEUTRAL:
            return None

        # Anti-fading-spike guard: reject entries when price has already reversed >45% off the post-news extreme
        # or when the trigger candle itself shows a 60%+ rejection wick against the impulse.
        c_rng = float(candle.high) - float(candle.low)
        if impulse_dir == Direction.LONG:
            peak_high = max(float(b.high) for b in post_bars)
            spike_rng = peak_high - float(anchor.close)
            if spike_rng > 0.0 and (peak_high - float(candle.close)) > 0.45 * spike_rng:
                return None
            if c_rng > 0.0 and (float(candle.high) - max(float(candle.open), float(candle.close))) / c_rng >= 0.60:
                return None
        else:
            trough_low = min(float(b.low) for b in post_bars)
            spike_rng = float(anchor.close) - trough_low
            if spike_rng > 0.0 and (float(candle.close) - trough_low) > 0.45 * spike_rng:
                return None
            if c_rng > 0.0 and (min(float(candle.open), float(candle.close)) - float(candle.low)) / c_rng >= 0.60:
                return None

        ev_title = str(ev.get("title") or "High-Impact News")
        ev_ccy = str(ev.get("currency") or "")
        ccy_bias, surprise_reason = evaluate_fundamental_surprise(
            ev_title, ev_ccy, ev.get("actual"), ev.get("forecast")
        )

        if ccy_bias is not None:
            fund_dir = map_currency_bias_to_symbol(self.symbol, ev_ccy, ccy_bias)
            if fund_dir == Direction.NEUTRAL or fund_dir != impulse_dir:
                # Never fight a "buy the rumor, sell the news" reversal where price contradicts surprise
                return None
            if disp_atr < self.cfg.min_impulse_atr_with_actual:
                return None
            direction = fund_dir
            bias_source = surprise_reason
        else:
            # Institutional post-news impulse fallback when free calendar JSON lags on `actual`
            if disp_atr < self.cfg.min_impulse_atr_fallback:
                return None
            direction = impulse_dir
            bias_source = f"{ev_ccy} {ev_title} post-news impulse ({disp_atr:.1f}x ATR {direction.value})"

        # Crisp M5 Pullback-Continuation entry in the confirmed fundamental direction
        if direction == Direction.LONG:
            if not (ema9 > ema21 and candle.is_bullish and candle.close > ema9 and candle.close > ema21):
                return None
            if not (48.0 <= rsi <= 74.0):
                return None
            if not ((candle.low <= ema9) or (prev.low <= ema9)):
                return None
            raw_sl = min(candle.low, prev.low) - (self.cfg.sl_wick_buffer_atr * atr)
            sl_dist = max(self.cfg.min_sl_atr * atr, min(self.cfg.max_sl_atr * atr, candle.close - raw_sl))
            stop_loss = candle.close - sl_dist
            tp1 = candle.close + sl_dist
            tp2 = candle.close + (self.cfg.tp_r * sl_dist)
        else:
            if not (ema9 < ema21 and candle.is_bearish and candle.close < ema9 and candle.close < ema21):
                return None
            if not (26.0 <= rsi <= 52.0):
                return None
            if not ((candle.high >= ema9) or (prev.high >= ema9)):
                return None
            raw_sl = max(candle.high, prev.high) + (self.cfg.sl_wick_buffer_atr * atr)
            sl_dist = max(self.cfg.min_sl_atr * atr, min(self.cfg.max_sl_atr * atr, raw_sl - candle.close))
            stop_loss = candle.close + sl_dist
            tp1 = candle.close - sl_dist
            tp2 = candle.close - (self.cfg.tp_r * sl_dist)

        self._last_signal_event_epoch = ev_ep
        ts = candle.close_epoch if candle.close_epoch is not None else candle.epoch + 300
        return TradeSignal(
            symbol=self.symbol,
            direction=direction,
            entry_price=candle.close,
            stop_loss=stop_loss,
            tp1=tp1,
            tp2=tp2,
            timestamp=ts,
            reason=f"Fundamental Post-News Scalp ({bias_source})",
            order_type="MARKET",
            confluence_score=85,
            metadata={
                "trade_mode": "scalp",
                "strategy": "fundamental_news_scalp",
                "news_event": f"{ev_ccy} {ev_title}",
                "news_epoch": ev_ep,
                "news_bias_source": bias_source,
                "news_disp_atr": round(disp_atr, 2),
                "m5_rsi": rsi,
                "m5_atr": atr,
                "m5_ema9": ema9,
                "m5_ema21": ema21,
                "strength_score": 85,
                "m15_adx": 30.0,
            },
        )
