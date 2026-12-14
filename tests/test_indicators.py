from __future__ import annotations

import pytest

from src.engine.indicators import IncrementalATR, IncrementalSwingDetector
from src.models import Candle


def _bar(i: int, o: float, h: float, l: float, c: float) -> Candle:
    return Candle(epoch=i * 300, open=o, high=h, low=l, close=c, timeframe="M5", close_epoch=(i + 1) * 300)


def test_incremental_atr_wilder_smoothing() -> None:
    atr = IncrementalATR(period=3)
    # 3 flat-range bars of range=2.0 -> initial SMA ATR = 2.0
    assert atr.update(_bar(0, 10, 11, 9, 10)) is None
    assert atr.update(_bar(1, 10, 11, 9, 10)) is None
    val3 = atr.update(_bar(2, 10, 11, 9, 10))
    assert val3 == pytest.approx(2.0)

    # Bar 4 has TR = 5.0 -> Wilder ATR = (2.0 * 2 + 5.0) / 3 = 3.0
    val4 = atr.update(_bar(3, 10, 15, 10, 14))
    assert val4 == pytest.approx(3.0)


def test_swing_detector_zero_lookahead() -> None:
    det = IncrementalSwingDetector(left_bars=2, right_bars=2)
    # Peak at index 2 (high=20)
    highs = [10, 12, 20, 14, 11]
    emitted = []
    for i, h in enumerate(highs):
        sh, sl = det.update(_bar(i, h - 1, h, h - 2, h - 0.5))
        emitted.append((i, sh, sl))

    # Peak at index 2 MUST NOT be emitted at index 2 or 3 — ONLY at index 4 (2 + right_bars=2)
    assert emitted[0][1] is None
    assert emitted[1][1] is None
    assert emitted[2][1] is None
    assert emitted[3][1] is None
    assert emitted[4][1] is not None
    assert emitted[4][1].index == 2
    assert emitted[4][1].price == 20.0
    assert emitted[4][1].confirmed_at_index == 4


def test_swing_detector_flat_top_emits_once() -> None:
    det = IncrementalSwingDetector(left_bars=2, right_bars=2)
    # Two adjacent equal highs at index 2 and 3
    highs = [10, 12, 20, 20, 15, 11]
    peaks = []
    for i, h in enumerate(highs):
        sh, _ = det.update(_bar(i, h - 1, h, h - 2, h - 0.5))
        if sh is not None:
            peaks.append(sh)

    # Only index 3 (rightmost of the flat top) should emit
    assert len(peaks) == 1
    assert peaks[0].index == 3
    assert peaks[0].price == 20.0
