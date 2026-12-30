from __future__ import annotations

from src.models import Candle, Direction


def has_price_action_confirmation(
    prev: Candle | None,
    cur: Candle,
    direction: Direction,
) -> tuple[bool, str | None]:
    """Deterministic price-action candlestick confirmation (Marubozu, Engulfing, Pinbar Rejection).

    Returns `(confirmed, pattern_name)` for the requested `direction`.
    """
    r = cur.range
    if r <= 0.0:
        return (False, None)
    br = cur.body_ratio

    if direction == Direction.LONG:
        # 1. Bullish Marubozu: strong body with minimal upper rejection wick
        if cur.is_bullish and br >= 0.70 and (cur.upper_wick / r) <= 0.18:
            return (True, "BULLISH_MARUBOZU")
        # 2. Bullish Engulfing: closes above prior bearish open & opens at/below prior close
        if (
            prev is not None
            and cur.is_bullish
            and prev.is_bearish
            and cur.close >= prev.open
            and cur.open <= prev.close
            and br >= 0.45
        ):
            return (True, "BULLISH_ENGULFING")
        # 3. Hammer / Bullish Rejection Pinbar: long lower wick rejecting lower prices
        if (
            cur.lower_wick >= max(cur.body * 1.6, r * 0.50)
            and cur.upper_wick <= (r * 0.25)
            and cur.close >= (cur.low + r * 0.58)
        ):
            return (True, "BULLISH_PINBAR")
        return (False, None)

    if direction == Direction.SHORT:
        # 1. Bearish Marubozu: strong body with minimal lower rejection wick
        if cur.is_bearish and br >= 0.70 and (cur.lower_wick / r) <= 0.18:
            return (True, "BEARISH_MARUBOZU")
        # 2. Bearish Engulfing: closes below prior bullish open & opens at/above prior close
        if (
            prev is not None
            and cur.is_bearish
            and prev.is_bullish
            and cur.close <= prev.open
            and cur.open >= prev.close
            and br >= 0.45
        ):
            return (True, "BEARISH_ENGULFING")
        # 3. Shooting Star / Bearish Rejection Pinbar: long upper wick rejecting higher prices
        if (
            cur.upper_wick >= max(cur.body * 1.6, r * 0.50)
            and cur.lower_wick <= (r * 0.25)
            and cur.close <= (cur.high - r * 0.58)
        ):
            return (True, "BEARISH_PINBAR")
        return (False, None)

    return (False, None)
