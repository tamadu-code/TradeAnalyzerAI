from __future__ import annotations

import asyncio
import time

from src.api import server
from src.live.deriv_hub import DerivStreamHub, _resample_bars
from src.models import Direction, TradeSignal


def test_resample_bars_m5_to_m15_and_h1() -> None:
    m5 = [
        {"time": 0, "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0},
        {"time": 300, "open": 101.0, "high": 105.0, "low": 100.5, "close": 104.0},
        {"time": 600, "open": 104.0, "high": 104.5, "low": 98.0, "close": 99.5},
        {"time": 900, "open": 99.5, "high": 103.0, "low": 99.0, "close": 102.5},
    ]
    m15 = _resample_bars(m5, 900)
    assert len(m15) == 2
    assert m15[0] == {"time": 0, "open": 100.0, "high": 105.0, "low": 98.0, "close": 99.5}
    assert m15[1] == {"time": 900, "open": 99.5, "high": 103.0, "low": 99.0, "close": 102.5}


def test_deriv_stream_hub_fans_out_ticks_to_multiple_chart_subscribers() -> None:
    hub = DerivStreamHub("wss://example.invalid")
    hub._update_m5_buffer(
        "cryBTCUSD",
        [
            {"epoch": 900, "open": 50000.0, "high": 50100.0, "low": 49900.0, "close": 50050.0},
            {"epoch": 1200, "open": 50050.0, "high": 50150.0, "low": 50000.0, "close": 50120.0},
        ],
    )
    q1, e1 = hub.subscribe_chart("cryBTCUSD", "M15")
    q2, e2 = hub.subscribe_chart("cryBTCUSD", "M5")

    hub._fanout_tick(
        "cryBTCUSD",
        {"open_time": 1200, "epoch": 1210, "open": 50050.0, "high": 50200.0, "low": 50000.0, "close": 50180.0},
    )

    msg1 = q1.get_nowait()
    msg2 = q2.get_nowait()
    assert msg1["timeframe"] == "M15"
    assert msg1["candle"]["time"] == 900
    assert msg1["candle"]["high"] == 50200.0
    assert msg1["candle"]["close"] == 50180.0
    assert msg2["timeframe"] == "M5"
    assert msg2["candle"]["time"] == 1200
    assert hub.get_live_price("cryBTCUSD") == 50180.0

    hub.unsubscribe_chart("cryBTCUSD", e1)
    hub.unsubscribe_chart("cryBTCUSD", e2)


def test_r100_is_paused_in_live_profile() -> None:
    paused, _ = server._is_symbol_paused("R_100")
    assert paused is True


def test_duplicate_trade_cooldown_blocks_second_rapid_signal() -> None:
    sym = "cryBTCUSD"
    prev = server._LAST_EXEC_TS.get(sym)
    server._LAST_EXEC_TS[sym] = time.time()
    server.STATE.pending_signal = {"symbol": sym, "status": "PENDING"}
    sig = TradeSignal(
        symbol=sym,
        direction=Direction.LONG,
        entry_price=50000.0,
        stop_loss=49800.0,
        tp1=50200.0,
        tp2=50400.0,
        confluence_score=80,
        reason="test",
        timestamp=int(time.time()),
    )
    try:
        asyncio.run(server._auto_execute_demo(sig))
        assert server.STATE.pending_signal["status"] == "SKIPPED (DUPLICATE_COOLDOWN)"
    finally:
        if prev is None:
            server._LAST_EXEC_TS.pop(sym, None)
        else:
            server._LAST_EXEC_TS[sym] = prev
