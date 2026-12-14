from __future__ import annotations

from collections.abc import Sequence

from src.models import Candle, Direction


def is_displacement_candle(
    candle: Candle,
    atr: float | None,
    direction: Direction,
    min_displacement_atr: float,
    min_body_ratio: float,
) -> bool:
    """Return True if `candle` demonstrates strong directional displacement (Flow)."""
    if atr is None or atr <= 0:
        return False

    if direction == Direction.LONG and not candle.is_bullish:
        return False
    if direction == Direction.SHORT and not candle.is_bearish:
        return False

    return (
        candle.body >= (min_displacement_atr * atr)
        and candle.body_ratio >= min_body_ratio
    )


def has_fair_value_gap(candles_last_3: Sequence[Candle], direction: Direction) -> bool:
    """Check if the latest 3 M5 candles form a Fair Value Gap (FVG) in `direction`."""
    if len(candles_last_3) < 3:
        return False
    c0, _, c2 = candles_last_3[-3], candles_last_3[-2], candles_last_3[-1]
    if direction == Direction.LONG:
        return c0.high < c2.low
    if direction == Direction.SHORT:
        return c0.low > c2.high
    return False
