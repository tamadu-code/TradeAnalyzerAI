from __future__ import annotations

from src.config import load_config
from src.live.scanner import LiveLSFScanner


def test_live_scanner_warmup_and_bar_close_transition() -> None:
    cfg = load_config("config/default_strategy.yaml")
    scanner = LiveLSFScanner(config=cfg, symbol="R_10")

    # Build 60 synthetic M5 candles (5 hours)
    raw = []
    base = 1_700_000_000 - (1_700_000_000 % 3600)
    price = 4900.0
    for i in range(60):
        ep = base + i * 300
        o = price
        c = price + (0.5 if i % 2 == 0 else -0.2)
        raw.append({"epoch": ep, "open": o, "high": max(o, c) + 0.4, "low": min(o, c) - 0.4, "close": c})
        price = c

    scanner.warmup_from_candles(raw)
    assert scanner.status.warmed_up is True
    assert scanner.status.m5_bars_closed == 0

    # Tick within the SAME forming bar -> does NOT close a bar
    last_ep = raw[-1]["epoch"]
    scanner.process_ohlc_tick({"open_time": last_ep, "open": price, "high": price + 1.0, "low": price - 0.5, "close": price + 0.8})
    assert scanner.status.m5_bars_closed == 0

    # Tick on the NEXT 5-minute open_time -> closes the previous M5 bar cleanly
    scanner.process_ohlc_tick({"open_time": last_ep + 300, "open": price + 0.8, "high": price + 1.2, "low": price + 0.6, "close": price + 1.0})
    assert scanner.status.m5_bars_closed == 1
    assert scanner.status.last_m5_epoch == last_ep
