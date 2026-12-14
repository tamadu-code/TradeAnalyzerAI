from __future__ import annotations

from collections import deque

from src.models import Candle, SwingPoint


class IncrementalEMA:
    """O(1) Exponential Moving Average with zero lookahead."""

    def __init__(self, period: int) -> None:
        if period < 1:
            raise ValueError("EMA period must be >= 1")
        self.period = period
        self._k = 2.0 / (period + 1.0)
        self._seed: list[float] = []
        self._ema: float | None = None

    @property
    def value(self) -> float | None:
        return self._ema

    def update(self, price: float) -> float | None:
        if self._ema is None:
            self._seed.append(price)
            if len(self._seed) == self.period:
                self._ema = sum(self._seed) / self.period
        else:
            self._ema = (price * self._k) + (self._ema * (1.0 - self._k))
        return self._ema


class IncrementalATR:
    """O(1) Wilder's Average True Range (ATR) with zero lookahead."""

    def __init__(self, period: int = 14) -> None:
        if period < 1:
            raise ValueError("ATR period must be >= 1")
        self.period = period
        self._prev_close: float | None = None
        self._tr_seed: list[float] = []
        self._atr: float | None = None

    @property
    def value(self) -> float | None:
        return self._atr

    def update(self, candle: Candle) -> float | None:
        if self._prev_close is None:
            tr = candle.high - candle.low
        else:
            tr = max(
                candle.high - candle.low,
                abs(candle.high - self._prev_close),
                abs(candle.low - self._prev_close),
            )
        self._prev_close = candle.close

        if self._atr is None:
            self._tr_seed.append(tr)
            if len(self._tr_seed) == self.period:
                self._atr = sum(self._tr_seed) / self.period
        else:
            self._atr = ((self._atr * (self.period - 1)) + tr) / self.period

        return self._atr


class IncrementalSwingDetector:
    """Strictly lag-confirmed fractal swing high / swing low detector.

    A pivot at bar `k` is ONLY emitted once bar `k + right_bars` has closed,
    making lookahead bias mathematically impossible.
    """

    def __init__(self, left_bars: int = 3, right_bars: int = 3) -> None:
        if left_bars < 1 or right_bars < 1:
            raise ValueError("left_bars and right_bars must be >= 1")
        self.left_bars = left_bars
        self.right_bars = right_bars
        self._window_size = left_bars + 1 + right_bars
        self._window: deque[tuple[int, Candle]] = deque(maxlen=self._window_size)
        self._bar_index = -1

    def update(self, candle: Candle) -> tuple[SwingPoint | None, SwingPoint | None]:
        """Feed one newly closed candle; return `(swing_high, swing_low)` confirmed on this bar."""
        self._bar_index += 1
        self._window.append((self._bar_index, candle))

        if len(self._window) < self._window_size:
            return None, None

        items = list(self._window)
        center_pos = self.left_bars
        center_idx, center = items[center_pos]
        left_candles = [c for _, c in items[:center_pos]]
        right_candles = [c for _, c in items[center_pos + 1 :]]

        swing_high: SwingPoint | None = None
        swing_low: SwingPoint | None = None

        # >= on left and > on right ensures a flat 2-bar top emits at most one swing high
        if all(center.high >= c.high for c in left_candles) and all(
            center.high > c.high for c in right_candles
        ):
            swing_high = SwingPoint(
                index=center_idx,
                epoch=center.epoch,
                price=center.high,
                is_high=True,
                confirmed_at_index=self._bar_index,
            )

        if all(center.low <= c.low for c in left_candles) and all(
            center.low < c.low for c in right_candles
        ):
            swing_low = SwingPoint(
                index=center_idx,
                epoch=center.epoch,
                price=center.low,
                is_high=False,
                confirmed_at_index=self._bar_index,
            )

        return swing_high, swing_low
