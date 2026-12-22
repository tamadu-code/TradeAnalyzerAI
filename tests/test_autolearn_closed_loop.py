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


def test_oos_gate_rejects_tiny_samples_and_selects_robust_candidate() -> None:
    from src.backtest.metrics import PerformanceMetrics
    from src.backtest.optimizer import WalkForwardCandidate
    from src.learning.autolearn import _passes_oos_gate, _select_best_candidate

    def _m(trades: int, pf: float, dd: float = 4.0) -> PerformanceMetrics:
        return PerformanceMetrics(
            symbol="R_100",
            initial_balance=1000.0,
            final_equity=1100.0,
            net_pnl=100.0,
            total_return_pct=10.0,
            total_trades=trades,
            wins=trades,
            losses=0,
            breakevens=0,
            win_rate_pct=100.0 if trades else 0.0,
            profit_factor=pf,
            expectancy_r=0.5,
            avg_win_r=2.0,
            avg_loss_r=-1.0,
            max_drawdown_pct=dd,
            sharpe_ratio=1.5,
            sortino_ratio=2.0,
            max_consecutive_wins=trades,
            max_consecutive_losses=1,
            trades_per_day=0.5,
            long_trades=trades,
            long_win_rate_pct=100.0 if trades else 0.0,
            short_trades=0,
            short_win_rate_pct=0.0,
            signals_generated=trades,
            signals_rejected=0,
            max_dd_killed=False,
            monthly_pnl={},
        )

    # 1 lucky OOS win (PF=inf) MUST NOT pass
    lucky_1_trade = WalkForwardCandidate(
        params={"min_confluence_score": 75, "tp2_r": 3.0},
        in_sample=_m(20, 2.0),
        out_of_sample=_m(1, float("inf")),
    )
    assert _passes_oos_gate(lucky_1_trade) is False

    # Losing OOS strategy (PF=0.95) MUST NOT pass
    losing_oos = WalkForwardCandidate(
        params={"min_confluence_score": 75, "tp2_r": 2.0},
        in_sample=_m(25, 1.8),
        out_of_sample=_m(14, 0.95),
    )
    assert _passes_oos_gate(losing_oos) is False

    # Solid #2 candidate (>=8 OOS trades, PF>=1.15, DD<=12%) SHOULD be selected over overfitted #1
    solid_second = WalkForwardCandidate(
        params={"min_confluence_score": 80, "tp2_r": 2.0},
        in_sample=_m(22, 1.6),
        out_of_sample=_m(12, 1.55, dd=5.2),
    )
    assert _passes_oos_gate(solid_second) is True
    chosen, passed = _select_best_candidate([lucky_1_trade, solid_second, losing_oos])
    assert passed is True
    assert chosen is solid_second


def test_live_guardrails_auto_recover_after_cooldown() -> None:
    now_ts = 1_800_000_000
    old_ts = now_ts - (16 * 86400)  # 16 days ago -> past 14-day cooldown, still within 30-day window
    recent_ts = now_ts - (2 * 86400)  # 2 days ago -> active mute

    old_losses = [
        {
            "source": "live_demo",
            "trade_id": f"old-{i}",
            "symbol": "R_10",
            "direction": "SHORT",
            "entry_hour": 10,
            "won": False,
            "pnl": -10.0,
            "r_multiple": -1.0,
            "sell_time": old_ts,
        }
        for i in range(10)
    ]
    recent_losses = [
        {
            "source": "live_demo",
            "trade_id": f"new-{i}",
            "symbol": "R_25",
            "direction": "SHORT",
            "entry_hour": 11,
            "won": False,
            "pnl": -10.0,
            "r_multiple": -1.0,
            "sell_time": recent_ts,
        }
        for i in range(10)
    ]

    guards = compute_live_guardrails(
        old_losses + recent_losses,
        min_bucket_trades=8,
        window_days=30,
        cooldown_days=14,
        now_epoch=now_ts,
    )
    # R_10 expired cooldown -> auto-recovered; R_25 still muted
    assert not any(b["symbol"] == "R_10" for b in guards["blocked_directions"])
    assert any(b["symbol"] == "R_25" and b["direction"] == "SHORT" for b in guards["blocked_directions"])


def test_analyze_trades_isolates_live_from_backtest_once_live_accumulates() -> None:
    from src.learning.analyzer import analyze_trades

    live = [
        {"source": "live_demo", "symbol": "R_25", "direction": "LONG", "won": True, "pnl": 20.0, "r_multiple": 2.0}
        for _ in range(6)
    ]
    backtests = [
        {"source": "backtest:run1", "symbol": "R_10", "direction": "SHORT", "won": False, "pnl": -10.0, "r_multiple": -1.0}
        for _ in range(40)
    ]
    rep = analyze_trades(live + backtests, min_live_for_isolation=5)
    assert rep["attribution_scope"] == "live_only"
    assert rep["total_analyzed"] == 6
    assert rep["overall_win_rate"] == 100.0
    assert rep["backtest_trades_count"] == 40


def test_live_risk_guardian_enforces_daily_and_drawdown_locks() -> None:
    from src.api.server import _LIVE_GUARDIANS, _check_live_risk_guardian

    key = "test_audit_acct"
    _LIVE_GUARDIANS.pop(key, None)
    try:
        # Start at $1,000 -> allowed
        ok, reason, _ = _check_live_risk_guardian(key, 1000.0, [], "R_25")
        assert ok is True and reason is None

        # Drop 3.5% intraday ($965) -> Daily Loss Lock triggers
        ok_day, reason_day, _ = _check_live_risk_guardian(key, 965.0, [], "R_25")
        assert ok_day is False
        assert "DAILY_LOSS_LOCK" in (reason_day or "")

        # Drop 10.5% ($895) -> Max Drawdown Kill-Switch triggers
        ok_dd, reason_dd, _ = _check_live_risk_guardian(key, 895.0, [], "R_25")
        assert ok_dd is False
        assert "MAX_DRAWDOWN_KILL_SWITCH" in (reason_dd or "")
    finally:
        _LIVE_GUARDIANS.pop(key, None)


def test_all_live_markets_have_config_multipliers_and_fx_correlation_guard() -> None:
    from src.api.server import LIVE_SYMBOL_PROFILES, _LIVE_GUARDIANS, _check_live_risk_guardian
    from src.live.executor import DEFAULT_MULTIPLIERS

    cfg = load_config()
    assert len(LIVE_SYMBOL_PROFILES) == 13
    for sym in LIVE_SYMBOL_PROFILES:
        assert sym in cfg.symbols, f"{sym} missing from default_strategy.yaml"
        assert sym in DEFAULT_MULTIPLIERS, f"{sym} missing from DEFAULT_MULTIPLIERS"

    key = "test_fx_corr"
    _LIVE_GUARDIANS.pop(key, None)
    try:
        # EURUSD + XAUUSD share USD -> blocked
        ok_usd, reason_usd, _ = _check_live_risk_guardian(key, 1000.0, [{"symbol": "frxEURUSD"}], "frxXAUUSD")
        assert ok_usd is False and "USD" in (reason_usd or "")
        # GBPJPY + EURJPY share JPY -> blocked
        ok_jpy, reason_jpy, _ = _check_live_risk_guardian(key, 1000.0, [{"symbol": "frxGBPJPY"}], "frxEURJPY")
        assert ok_jpy is False and "JPY" in (reason_jpy or "")
        # EURUSD + GBPJPY share NO currency -> allowed
        ok_div, _, _ = _check_live_risk_guardian(key, 1000.0, [{"symbol": "frxEURUSD"}], "frxGBPJPY")
        assert ok_div is True
    finally:
        _LIVE_GUARDIANS.pop(key, None)
