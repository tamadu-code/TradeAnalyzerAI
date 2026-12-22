from __future__ import annotations

from pathlib import Path

from src.config import load_config
from src.engine.forex_strategies import ForexAsianBreakoutConfig
from src.learning.analyzer import (
    collect_trade_history,
    compute_live_guardrails,
    sync_closed_demo_trades,
)
from src.learning.autolearn import AutonomousLearner
from src.live.scanner import LiveLSFScanner


def test_sync_closed_demo_trades_parses_and_deduplicates(tmp_path: Path) -> None:
    mem = tmp_path / "trade_memory.jsonl"
    closed = [
        {
            "contract_id": 1001,
            "shortcode": "MULTUP_R_25_10_160_1734000000_0_0",
            "buy_price": 10.0,
            "sell_price": 30.0,
            "profit": 20.0,
            "purchase_time": 1734000000,
            "sell_time": 1734003600,
        },
        {
            "contract_id": 1002,
            "shortcode": "MULTDOWN_FRXEURUSD_10_50_1734003600_0_0",
            "buy_price": 10.0,
            "sell_price": 0.0,
            "profit": -10.0,
            "purchase_time": 1734003600,
            "sell_time": 1734007200,
        },
        {
            "contract_id": 1003,
            "shortcode": "MULTUP_CRYBTCUSD_10_100_1734007200_0_0",
            "buy_price": 10.0,
            "sell_price": 40.0,
            "profit": 30.0,
            "purchase_time": 1734007200,
            "sell_time": 1734010800,
        },
    ]

    assert sync_closed_demo_trades(closed, memory_path=mem) == 3
    # Calling again with same contract IDs adds 0 duplicates
    assert sync_closed_demo_trades(closed, memory_path=mem) == 0

    trades = collect_trade_history(reports_dir=tmp_path / "empty", memory_path=mem)
    assert len(trades) == 3
    by_id = {t["trade_id"]: t for t in trades}
    assert by_id["1001"]["symbol"] == "R_25"
    assert by_id["1001"]["direction"] == "LONG"
    assert by_id["1001"]["won"] is True
    assert by_id["1001"]["r_multiple"] == 2.0
    assert by_id["1002"]["symbol"] == "frxEURUSD"
    assert by_id["1002"]["direction"] == "SHORT"
    assert by_id["1002"]["won"] is False
    assert by_id["1002"]["r_multiple"] == -1.0
    assert by_id["1003"]["symbol"] == "cryBTCUSD"
    assert by_id["1003"]["direction"] == "LONG"
    assert by_id["1003"]["r_multiple"] == 3.0


def test_live_guardrails_mutes_losing_buckets_and_throttles_drift(tmp_path: Path) -> None:
    # 15 live SHORT trades on frxEURUSD at 14:00 UTC: only 2 wins -> WR 13.3%, avg R < -0.20
    trades = []
    for i in range(15):
        won = i < 2
        trades.append(
            {
                "source": "live_demo",
                "trade_id": str(i),
                "symbol": "frxEURUSD",
                "direction": "SHORT",
                "entry_hour": 14,
                "won": won,
                "pnl": 15.0 if won else -10.0,
                "r_multiple": 1.5 if won else -1.0,
            }
        )

    guards = compute_live_guardrails(trades, min_bucket_trades=8, drift_window=15)
    assert guards["live_trades_total"] == 15
    assert any(b["symbol"] == "frxEURUSD" and b["direction"] == "SHORT" for b in guards["blocked_directions"])
    assert any(b["symbol"] == "frxEURUSD" and b["utc_hour"] == 14 for b in guards["blocked_hours"])
    assert "frxEURUSD" in guards["drift_throttled_symbols"]

    learner = AutonomousLearner(state_path=tmp_path / "learned.json", memory_path=tmp_path / "mem.jsonl")
    learner.live_guardrails = guards

    blocked_short, reason = learner.should_block_signal("frxEURUSD", "SHORT", 9)
    assert blocked_short is True
    assert "SHORT" in (reason or "")

    blocked_hr, reason_hr = learner.should_block_signal("frxEURUSD", "LONG", 14)
    assert blocked_hr is True
    assert "H14" in (reason_hr or "")

    ok_long, _ = learner.should_block_signal("frxEURUSD", "LONG", 9)
    assert ok_long is False
    assert learner.risk_multiplier_for("frxEURUSD") == 0.5
    assert learner.risk_multiplier_for("R_25") == 1.0


def test_fx_scanner_snapshot_and_layer3_risk_immutability(tmp_path: Path) -> None:
    cfg = load_config()
    learner = AutonomousLearner(state_path=tmp_path / "learned.json", memory_path=tmp_path / "mem.jsonl")
    learner.profiles["frxGBPUSD"] = {
        "symbol": "frxGBPUSD",
        "strategy": "forex_asian_breakout",
        "entry_mode": "LIMIT_RETEST",
        "use_h4_trend_filter": True,
        "max_asian_range_atr": 0.75,
        "sl_mode": "OPPOSITE_RANGE",
        "partial_be": True,
        "tp1_r": 0.85,
        "tp1_close_pct": 0.60,
        "tp2_r": 2.0,
        "active": True,
    }
    patched = learner.apply_profile_to_config(cfg, "frxGBPUSD")
    # Layer 3 Risk is strictly immutable
    assert patched.risk == cfg.risk

    fx_cfg, _ = learner.build_fx_breakout_config("frxGBPUSD")
    assert isinstance(fx_cfg, ForexAsianBreakoutConfig)
    assert fx_cfg.entry_mode == "LIMIT_RETEST"

    sc = LiveLSFScanner(
        config=patched,
        symbol="frxGBPUSD",
        strategy="forex_asian_breakout",
        fx_breakout_config=fx_cfg,
    )
    snap = sc.get_analysis_snapshot()
    assert snap["symbol"] == "frxGBPUSD"
    assert snap["strategy"] == "forex_asian_breakout"
    assert isinstance(snap["liquidity_pools"], list)
