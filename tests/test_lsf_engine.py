from __future__ import annotations

import pytest

from src.config import LSFConfig, TradeManagementConfig
from src.engine.lsf_engine import LSFEngine
from src.models import Candle, Direction


def _c(epoch: int, o: float, h: float, l: float, c: float, tf: str, step: int) -> Candle:
    return Candle(epoch=epoch, open=o, high=h, low=l, close=c, timeframe=tf, close_epoch=epoch + step)


def _seed_bullish_h1_bias(engine: LSFEngine) -> None:
    # Create a confirmed H1 swing high at 110 (left=2, right=2), then close above 110
    bars = [
        (100, 104, 99, 102),
        (102, 106, 101, 105),
        (105, 110, 104, 108),  # swing high @ 110 (idx 2)
        (108, 109, 104, 105),
        (105, 107, 102, 104),  # confirms idx 2 at idx 4
        (104, 113, 103, 112),  # BOS close > 110 -> LONG bias
    ]
    for i, (o, h, l, c) in enumerate(bars):
        engine.on_h1_close(_c(i * 3600, o, h, l, c, "H1", 3600))
    assert engine.h1_bias == Direction.LONG


def _seed_m15_ssl_and_sweep(engine: LSFEngine, sweep_closes_inside: bool = True) -> None:
    # Form confirmed M15 swing low at 100.0 (left=2, right=2)
    bars = [
        (105, 106, 103, 104),
        (104, 105, 102, 103),
        (103, 104, 100, 102),  # swing low @ 100.0 (idx 2)
        (102, 104, 101, 103),
        (103, 105, 102, 104),  # confirms swing low @ 100.0
    ]
    for i, (o, h, l, c) in enumerate(bars):
        engine.on_m15_close(_c(i * 900, o, h, l, c, "M15", 900))

    # Next M15 bar sweeps below 100.0
    if sweep_closes_inside:
        # Pierces to 99.0, closes back at 101.5 (lower wick = 2.5 / range 3.0 = 0.83)
        sweeps = engine.on_m15_close(_c(5 * 900, 101.8, 102.0, 99.0, 101.5, "M15", 900))
        assert len(sweeps) == 1
        assert sweeps[0].direction == Direction.LONG
        assert sweeps[0].sweep_extreme == pytest.approx(99.0)
    else:
        # Closes BELOW 100.0 -> breakout, NOT a sweep
        sweeps = engine.on_m15_close(_c(5 * 900, 101.8, 102.0, 98.5, 99.2, "M15", 900))
        assert len(sweeps) == 0


def test_lsf_engine_emits_valid_long_signal() -> None:
    lsf_cfg = LSFConfig(
        atr_period=5,
        h1_pivot_left=2,
        h1_pivot_right=2,
        m15_pivot_left=2,
        m15_pivot_right=2,
        m5_pivot_left=2,
        m5_pivot_right=2,
        use_h1_ema_filter=False,
        use_session_filter=False,
        entry_mode="MARKET",
        min_confluence_score=55,
        min_displacement_atr=1.1,
        min_body_ratio=0.55,
        sl_buffer_atr=0.2,
    )
    tm_cfg = TradeManagementConfig(tp1_r=1.5, tp2_r=3.0)
    engine = LSFEngine("R_10", lsf_cfg, tm_cfg)

    _seed_bullish_h1_bias(engine)

    # Seed M5 ATR (~1.0) and a confirmed M5 swing high at 102.0
    m5_seed = [
        (100.5, 101.0, 100.0, 100.8),
        (100.8, 101.5, 100.5, 101.2),
        (101.2, 102.0, 101.0, 101.5),  # M5 swing high @ 102.0
        (101.5, 101.8, 100.8, 101.0),
        (101.0, 101.4, 100.4, 100.8),  # confirms M5 swing high @ 102.0 & ATR(5)=1.0
    ]
    for i, (o, h, l, c) in enumerate(m5_seed):
        assert engine.on_m5_close(_c(i * 300, o, h, l, c, "M5", 300)) is None

    # M15 SSL sweep occurs
    _seed_m15_ssl_and_sweep(engine, sweep_closes_inside=True)

    # M5 confirmation bar: closes above 102.0 (BOS) with strong bullish displacement (body=2.2 >= 1.1*ATR)
    sig = engine.on_m5_close(_c(5 * 300, 100.8, 103.2, 100.7, 103.0, "M5", 300))
    assert sig is not None
    assert sig.direction == Direction.LONG
    assert sig.entry_price == pytest.approx(103.0)
    assert sig.stop_loss < 99.0
    assert sig.tp1 > sig.entry_price
    assert sig.tp2 > sig.tp1
    assert sig.rr_ratio == pytest.approx(3.0)


def test_lsf_engine_rejects_breakout_instead_of_sweep() -> None:
    lsf_cfg = LSFConfig(
        atr_period=5,
        h1_pivot_left=2,
        h1_pivot_right=2,
        m15_pivot_left=2,
        m15_pivot_right=2,
        m5_pivot_left=2,
        m5_pivot_right=2,
    )
    engine = LSFEngine("R_10", lsf_cfg, TradeManagementConfig())
    _seed_bullish_h1_bias(engine)

    for i in range(5):
        engine.on_m5_close(_c(i * 300, 100.5, 101.5, 100.0, 101.0, "M5", 300))

    _seed_m15_ssl_and_sweep(engine, sweep_closes_inside=False)
    sig = engine.on_m5_close(_c(5 * 300, 100.8, 103.5, 100.7, 103.2, "M5", 300))
    assert sig is None


def test_lsf_engine_rejects_weak_displacement() -> None:
    lsf_cfg = LSFConfig(
        atr_period=5,
        h1_pivot_left=2,
        h1_pivot_right=2,
        m15_pivot_left=2,
        m15_pivot_right=2,
        m5_pivot_left=2,
        m5_pivot_right=2,
        min_displacement_atr=1.5,
        min_body_ratio=0.60,
    )
    engine = LSFEngine("R_10", lsf_cfg, TradeManagementConfig())
    _seed_bullish_h1_bias(engine)

    m5_seed = [
        (100.5, 101.5, 100.0, 100.8),
        (100.8, 101.8, 100.5, 101.2),
        (101.2, 102.0, 101.0, 101.5),
        (101.5, 101.8, 100.8, 101.0),
        (101.0, 101.4, 100.4, 100.8),
    ]
    for i, (o, h, l, c) in enumerate(m5_seed):
        engine.on_m5_close(_c(i * 300, o, h, l, c, "M5", 300))

    _seed_m15_ssl_and_sweep(engine, sweep_closes_inside=True)

    # Weak doji candle that closes barely above 102.0 -> must NOT trigger
    sig = engine.on_m5_close(_c(5 * 300, 101.9, 103.0, 101.0, 102.1, "M5", 300))
    assert sig is None
