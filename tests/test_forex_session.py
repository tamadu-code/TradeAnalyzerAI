from __future__ import annotations

from datetime import datetime, timezone

from src.config import TradeManagementConfig
from src.engine.forex_session import ForexSessionConfig, ForexSessionSweepEngine
from src.models import Candle, Direction


def _utc_epoch(hour: int, minute: int = 0) -> int:
    return int(datetime(2026, 11, 2, hour, minute, tzinfo=timezone.utc).timestamp())


def test_forex_session_sweep_triggers_on_asian_low_snapback() -> None:
    engine = ForexSessionSweepEngine(
        symbol="frxEURUSD",
        fx_config=ForexSessionConfig(atr_period=5, min_sweep_atr=0.1, min_sl_atr=0.5, max_sl_atr=10.0),
        tm_config=TradeManagementConfig(tp1_r=1.0, tp2_r=2.0),
    )

    # Seed 6 Asian session M5 bars (05:00 - 05:25 UTC) with Asian Low = 1.1000
    for i in range(6):
        ep = _utc_epoch(5, i * 5)
        bar = Candle(epoch=ep, open=1.1010, high=1.1020, low=1.1000, close=1.1012, timeframe="M5", close_epoch=ep + 300)
        assert engine.on_m5_close(bar) is None

    # London Open (08:00 UTC): bar sweeps below 1.1000 to 1.0990 and closes bullish back above 1.1000 at 1.1010
    ep_sweep = _utc_epoch(8, 0)
    sweep_bar = Candle(
        epoch=ep_sweep,
        open=1.0998,
        high=1.1012,
        low=1.0990,
        close=1.1010,
        timeframe="M5",
        close_epoch=ep_sweep + 300,
    )
    sig = engine.on_m5_close(sweep_bar)
    assert sig is not None
    assert sig.direction == Direction.LONG
    assert sig.stop_loss < 1.0990
    assert sig.tp2 > sig.entry_price

    # Max 1 trade per day cap: a second sweep on the same day must NOT fire
    ep2 = _utc_epoch(9, 0)
    bar2 = Candle(epoch=ep2, open=1.0998, high=1.1012, low=1.0985, close=1.1010, timeframe="M5", close_epoch=ep2 + 300)
    assert engine.on_m5_close(bar2) is None
