from __future__ import annotations

from src.config import LSFConfig
from src.engine.indicators import IncrementalSwingDetector
from src.models import Candle, Direction, SwingPoint


class H1StructureTracker:
    """Tracks H1 market structure bias via confirmed swing highs/lows and BOS closes."""

    def __init__(self, config: LSFConfig) -> None:
        self.swings = IncrementalSwingDetector(
            left_bars=config.h1_pivot_left,
            right_bars=config.h1_pivot_right,
        )
        self.last_swing_high: SwingPoint | None = None
        self.last_swing_low: SwingPoint | None = None
        self.bias: Direction = Direction.NEUTRAL

    def update(self, h1_candle: Candle) -> Direction:
        """Process one newly closed H1 candle and return the updated directional bias."""
        broke_high = (
            self.last_swing_high is not None
            and h1_candle.close > self.last_swing_high.price
        )
        broke_low = (
            self.last_swing_low is not None
            and h1_candle.close < self.last_swing_low.price
        )

        if broke_high and not broke_low:
            self.bias = Direction.LONG
        elif broke_low and not broke_high:
            self.bias = Direction.SHORT
        elif broke_high and broke_low:
            self.bias = Direction.LONG if h1_candle.is_bullish else Direction.SHORT

        swing_high, swing_low = self.swings.update(h1_candle)
        if swing_high is not None:
            self.last_swing_high = swing_high
        if swing_low is not None:
            self.last_swing_low = swing_low

        return self.bias


class M5StructureTracker:
    """Tracks M5 local swings to detect CHoCH / BOS confirmation after an M15 sweep."""

    def __init__(self, config: LSFConfig) -> None:
        self.swings = IncrementalSwingDetector(
            left_bars=config.m5_pivot_left,
            right_bars=config.m5_pivot_right,
        )
        self.last_swing_high: SwingPoint | None = None
        self.last_swing_low: SwingPoint | None = None

    def update(self, m5_candle: Candle) -> Direction | None:
        """Process one closed M5 candle and return BOS/CHoCH direction if broken on close."""
        bos_dir: Direction | None = None
        broke_high = (
            self.last_swing_high is not None
            and m5_candle.close > self.last_swing_high.price
        )
        broke_low = (
            self.last_swing_low is not None
            and m5_candle.close < self.last_swing_low.price
        )

        if broke_high and not broke_low:
            bos_dir = Direction.LONG
        elif broke_low and not broke_high:
            bos_dir = Direction.SHORT
        elif broke_high and broke_low:
            bos_dir = Direction.LONG if m5_candle.is_bullish else Direction.SHORT

        swing_high, swing_low = self.swings.update(m5_candle)
        if swing_high is not None:
            self.last_swing_high = swing_high
        if swing_low is not None:
            self.last_swing_low = swing_low

        return bos_dir
