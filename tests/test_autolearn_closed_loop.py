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


def test_trend_pullback_scanner_and_24_7_config_builder(tmp_path: Path) -> None:
    cfg = load_config()
    learner = AutonomousLearner(state_path=tmp_path / "learned.json", memory_path=tmp_path / "mem.jsonl")
    learner.profiles["R_100"] = {
        "symbol": "R_100",
        "strategy": "forex_trend_pullback",
        "entry_tf": "H1",
        "min_h4_adx": 0.0,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.5,
        "tp2_r": 3.0,
        "active": True,
    }
    tp_cfg, tm_cfg = learner.build_trend_pullback_config("R_100")
    assert tp_cfg.entry_tf == "H1"
    assert tp_cfg.killzone_start_utc == 0 and tp_cfg.killzone_end_utc == 24
    assert tm_cfg.tp2_r == 3.0 and tm_cfg.move_sl_to_be_at_tp1 is False

    patched = learner.apply_profile_to_config(cfg, "R_100")
    assert patched.risk == cfg.risk

    sc = LiveLSFScanner(
        config=patched,
        symbol="R_100",
        strategy="forex_trend_pullback",
        fx_trend_config=tp_cfg,
    )
    snap = sc.get_analysis_snapshot()
    assert snap["symbol"] == "R_100"
    assert snap["strategy"] == "forex_trend_pullback"
    assert isinstance(snap["liquidity_pools"], list)
    assert isinstance(snap["trendlines"], list)


def test_mt5_inbuilt_strategies_and_trendline_overlay(tmp_path: Path) -> None:
    from src.engine.mt5_strategies import (
        MT5MeanReversionConfig,
        MT5SqueezeMACDConfig,
        MT5TrendlineConfig,
        MT5TrendlineEngine,
    )
    from src.models import Candle

    cfg = load_config()
    learner = AutonomousLearner(state_path=tmp_path / "learned.json", memory_path=tmp_path / "mem.jsonl")
    learner.profiles["frxEURUSD"] = {
        "symbol": "frxEURUSD",
        "strategy": "mt5_trendline",
        "mode": "BREAKOUT",
        "use_h1_trend_filter": False,
        "tp2_r": 2.0,
        "active": True,
    }
    learner.profiles["R_10"] = {
        "symbol": "R_10",
        "strategy": "mt5_mean_reversion",
        "rsi_oversold": 25.0,
        "rsi_overbought": 75.0,
        "max_h4_adx": 25.0,
        "tp2_r": 2.0,
        "active": True,
    }
    learner.profiles["R_75"] = {
        "symbol": "R_75",
        "strategy": "mt5_squeeze_macd",
        "use_h1_trend_filter": True,
        "min_squeeze_bars": 2,
        "tp2_r": 2.0,
        "active": True,
    }

    tl_cfg, tl_tm = learner.build_mt5_trendline_config("frxEURUSD")
    mr_cfg, mr_tm = learner.build_mt5_mean_reversion_config("R_10")
    sq_cfg, sq_tm = learner.build_mt5_squeeze_config("R_75")

    assert isinstance(tl_cfg, MT5TrendlineConfig) and tl_cfg.mode == "BREAKOUT" and tl_tm.tp2_r == 2.0
    assert isinstance(mr_cfg, MT5MeanReversionConfig) and mr_cfg.rsi_oversold == 25.0 and mr_tm.tp2_r == 2.0
    assert isinstance(sq_cfg, MT5SqueezeMACDConfig) and sq_cfg.min_squeeze_bars == 2 and sq_tm.tp2_r == 2.0
    assert learner.apply_profile_to_config(cfg, "frxEURUSD").risk == cfg.risk

    # Verify causal rising support trendline forms cleanly across synthetic M15 swing lows
    # (pivot_left=3, pivot_right=3, min_anchor_gap=5 -> lows at idx 4 and idx 12)
    eng = MT5TrendlineEngine(symbol="frxEURUSD", config=tl_cfg, tm_config=tl_tm)
    prices = [
        1.110, 1.108, 1.105, 1.102, 1.098, 1.103, 1.107, 1.111, 1.114,
        1.110, 1.107, 1.105, 1.103, 1.106, 1.110, 1.115, 1.119, 1.122,
    ]
    base_ep = 1_750_000_000
    for idx, px in enumerate(prices):
        c = Candle(
            epoch=base_ep + idx * 900,
            open=px,
            high=px + 0.002,
            low=px - 0.002,
            close=px + 0.0005,
            timeframe="M15",
        )
        eng.on_m15_close(c)

    assert eng.support_line is not None
    assert eng.support_line.p2.price > eng.support_line.p1.price
    assert eng.support_line.value_at(len(prices) - 1) > eng.support_line.p2.price

    sc = LiveLSFScanner(
        config=learner.apply_profile_to_config(cfg, "frxEURUSD"),
        symbol="frxEURUSD",
        strategy="mt5_trendline",
        mt5_trendline_config=tl_cfg,
    )
    snap = sc.get_analysis_snapshot()
    assert snap["strategy"] == "mt5_trendline"
    assert isinstance(snap["trendlines"], list)


def test_deriv_oauth_token_and_account_selection() -> None:
    from src.api.server import _parse_deriv_oauth_query, _pick_oauth_account
    from src.data.deriv_account import (
        DerivDemoClient,
        generate_pkce_pair,
        is_oauth2_bearer_token,
        is_oauth_token,
        is_pkce_client_id,
        strip_oauth_prefix,
    )

    assert is_oauth_token("oauth:a1-sampletoken") is True
    assert is_oauth_token("a1-sampletoken") is True
    assert is_oauth_token("pat_abc123456789") is False
    assert is_oauth_token("oauth2:eyJabc123") is False
    assert is_oauth2_bearer_token("oauth2:eyJabc123") is True
    assert strip_oauth_prefix("oauth:a1-sampletoken") == "a1-sampletoken"
    assert strip_oauth_prefix("oauth2:eyJabc123") == "eyJabc123"
    assert is_pkce_client_id("35eFz90O8IlPZAUMBWCvC") is True
    assert is_pkce_client_id("1089") is False

    verifier, challenge = generate_pkce_pair()
    assert len(verifier) >= 43 and len(challenge) >= 40 and "=" not in challenge

    c_oauth2 = DerivDemoClient(env={"DERIV_PAT": "oauth2:tok123", "DERIV_APP_ID": "35eFz90O8IlPZAUMBWCvC"})
    assert c_oauth2.is_oauth2_bearer is True
    assert c_oauth2.is_oauth is False
    assert c_oauth2._headers()["Authorization"] == "Bearer tok123"
    assert "Deriv-App-ID" not in c_oauth2._headers()

    parsed = _parse_deriv_oauth_query(
        {
            "acct1": "CR123456",
            "token1": "a1-real-tok",
            "cur1": "USD",
            "acct2": "VRTC999999",
            "token2": "a1-demo-tok",
            "cur2": "USD",
        }
    )
    assert len(parsed) == 2
    assert _pick_oauth_account(parsed, "demo")["acct"] == "VRTC999999"
    assert _pick_oauth_account(parsed, "real")["acct"] == "CR123456"


def test_supertrend_h4_dna_self_tweaking_and_2pct_risk_scaling(tmp_path: Path) -> None:
    from src.api.server import _LIVE_GUARDIANS, _check_live_risk_guardian
    from src.data.deriv_account import DerivDemoClient
    from src.engine.mt5_strategies import MT5SuperTrendConfig, MT5SuperTrendEngine
    from src.learning.trade_dna import TradeDNARecorder
    from src.models import Candle

    # 1. SuperTrend + H4 scanner snapshot
    cfg = load_config()
    st_cfg = MT5SuperTrendConfig(atr_mult=2.5, trend_tf="H4")
    eng = MT5SuperTrendEngine(symbol="R_25", config=st_cfg)
    ep = 1_750_000_000
    for i in range(25):
        px = 100.0 + i * 0.5
        eng.on_m15_close(Candle(epoch=ep + i * 900, open=px, high=px + 0.4, low=px - 0.3, close=px + 0.2, timeframe="M15"))
    assert eng._st.value is not None

    sc = LiveLSFScanner(config=cfg, symbol="R_25", strategy="mt5_supertrend", mt5_supertrend_config=st_cfg)
    snap = sc.get_analysis_snapshot()
    assert snap["strategy"] == "mt5_supertrend"
    assert "h4_bias" in snap and "h1_bias" in snap

    # 2. Trade DNA Flight Recorder -> detects TP_TOO_GREEDY & tightens TP2 by -0.5R + enforces H4 lock
    rec = TradeDNARecorder(store_path=tmp_path / "dna.json")
    for i in range(8):
        cid = 5000 + i
        won = i < 2
        rec.record_entry(
            contract_id=cid,
            symbol="frxGBPJPY",
            direction="LONG",
            stake_usd=2.0,
            tp_usd=6.0,
            dna_context={"strategy": "mt5_trendline", "h4_bias": "LONG" if won else "SHORT", "h1_bias": "LONG", "adx": 24.0, "rsi": 52.0},
        )
        # Losses reached +$2.80 (+1.4R) before reversing to -$2.00
        rec.update_open_excursion(cid, 2.80 if not won else 6.0)
        rec.finalize_closed_trades([{"contract_id": cid, "profit": 6.0 if won else -2.0, "buy_price": 2.0, "sell_time": ep + i * 60}])

    tw = rec.compute_dna_tweaks(min_trades_per_symbol=8)
    assert "frxGBPJPY" in tw["symbol_tweaks"]
    assert tw["symbol_tweaks"]["frxGBPJPY"]["tp_delta_r"] == -0.5
    assert tw["min_trades_for_tweak"] == 8
    assert len(tw["recent_dna_trades"]) == 8

    learner = AutonomousLearner(state_path=tmp_path / "learned.json", memory_path=tmp_path / "mem.jsonl")
    learner.profiles["frxGBPJPY"] = {"symbol": "frxGBPJPY", "strategy": "mt5_trendline", "tp2_r": 3.0, "active": True}
    learner.dna_tweaks = tw
    assert learner.effective_tp2_r("frxGBPJPY", 3.0) == 2.5

    # 3. 2.0% risk scales Layer 3 locks to -6.0% daily / -20.0% kill-switch cleanly
    key = "test_2pct_acct"
    _LIVE_GUARDIANS.pop(key, None)
    try:
        ok1, _, _ = _check_live_risk_guardian(key, 100.0, [], "R_25", risk_pct=2.0)
        assert ok1 is True
        # -$4.00 (-4%) is allowed under 2% risk (-6% daily limit)
        ok2, _, _ = _check_live_risk_guardian(key, 96.0, [], "R_25", risk_pct=2.0)
        assert ok2 is True
        # -$6.50 (-6.5%) triggers Daily Loss Lock
        ok3, r3, _ = _check_live_risk_guardian(key, 93.5, [], "R_25", risk_pct=2.0)
        assert ok3 is False and "DAILY_LOSS_LOCK" in (r3 or "")
    finally:
        _LIVE_GUARDIANS.pop(key, None)

    # 4. Real-money Demo Lock refuses Real unless explicitly allowed
    c = DerivDemoClient(env={"DERIV_PAT": "pat_dummy", "DERIV_APP_ID": "1089"})
    try:
        c.get_active_account(account_mode="real", allow_real=False)
        assert False, "Expected PermissionError when allow_real=False"
    except PermissionError:
        pass


def test_h4_breakout_retest_and_live_indicator_confluence_gate() -> None:
    from src.engine.mt5_strategies import MT5H4BreakoutRetestConfig
    from src.models import Candle

    cfg = load_config()
    br_cfg = MT5H4BreakoutRetestConfig(retest_tf="M5")
    sc = LiveLSFScanner(
        config=cfg,
        symbol="frxUSDJPY",
        strategy="h4_breakout_retest",
        h4_breakout_retest_config=br_cfg,
    )
    # Feed 260 rising M15 bars into indicator context so EMA20>50, >EMA200, SuperTrend UP, MACD>0, RSI high
    ep = 1_750_000_000
    for i in range(260):
        px = 150.0 + i * 0.25
        bar = Candle(epoch=ep + i * 900, open=px - 0.1, high=px + 0.2, low=px - 0.2, close=px, timeframe="M15")
        sc._ctx_m15_rsi.update(bar.close)
        sc._ctx_m15_atr.update(bar)
        sc._ctx_m15_ema20.update(bar.close)
        sc._ctx_m15_ema50.update(bar.close)
        sc._ctx_m15_ema200.update(bar.close)
        sc._ctx_m15_st.update(bar)
        sc._ctx_m15_bb.update(bar.close)
        sc._ctx_m15_macd.update(bar.close)
        sc._ctx_m15_close = bar.close
        sc.status.last_price = bar.close

    snap = sc.get_analysis_snapshot()
    assert snap["strategy"] == "h4_breakout_retest"
    assert "indicators" in snap
    assert snap["indicators"]["verdict"] == "STRONG BUY"

    # Counter-indicator SHORT must be blocked (5/5 indicators bullish!)
    short_gate = sc.evaluate_indicator_confluence("SHORT")
    assert short_gate["allow_trade"] is False
    assert "OPPOSED" in (short_gate["block_reason"] or "")

    # Extreme RSI overbought LONG chase (RSI ~100) must also be blocked!
    long_gate = sc.evaluate_indicator_confluence("LONG")
    assert long_gate["allow_trade"] is False
    assert "OVERBOUGHT" in (long_gate["block_reason"] or "")


def test_plain_english_trade_diagnosis_dna_and_fallback(tmp_path: Path) -> None:
    from src.learning.trade_dna import TradeDNARecorder

    rec = TradeDNARecorder(store_path=tmp_path / "diag.json")
    rec.record_entry(
        contract_id=9901,
        symbol="cryBTCUSD",
        direction="LONG",
        stake_usd=10.0,
        tp_usd=30.0,
        dna_context={"strategy": "h4_breakout_retest", "h4_bias": "SHORT", "h1_bias": "LONG", "adx": 15.0, "rsi": 55.0},
    )
    rec.update_open_excursion(9901, 14.50)
    rec.finalize_closed_trades([{"contract_id": 9901, "profit": -10.0, "buy_price": 10.0, "sell_time": 1750005000}])

    enriched = rec.enrich_closed_trades([
        {"contract_id": 9901, "shortcode": "MULTUP_CRYBTCUSD_10_100", "buy_price": 10.0, "sell_price": 0.0, "profit": -10.0},
        {"contract_id": 8800, "shortcode": "MULTDOWN_R_10_10_100", "buy_price": 10.0, "sell_price": 18.5, "profit": 8.5},
    ])
    d1 = enriched[0]["diagnosis"]
    assert d1["has_dna"] is True and d1["won"] is False
    assert "Bitcoin" in d1["headline"]
    assert "+$14.50" in d1["outcome_summary"]
    assert len(d1["why_it_happened"]) >= 2

    d2 = enriched[1]["diagnosis"]
    assert d2["has_dna"] is False and d2["won"] is True
    assert "Volatility 10" in d2["headline"]
    assert len(d2["facts"]) >= 4


def test_smooth_stepped_trailing_stop_floor_tiers() -> None:
    from src.api.server import compute_trailing_floor_r

    # Below +1.40R -> None (full breathing room to reach 1:2 TP without early clipping)
    assert compute_trailing_floor_r(0.0) is None
    assert compute_trailing_floor_r(0.55) is None
    assert compute_trailing_floor_r(1.00) is None
    assert compute_trailing_floor_r(1.39) is None
    # +1.40R..1.99R -> Late Break-Even+ Lock (+0.05R) so near-winners never turn into losses
    assert compute_trailing_floor_r(1.40) == 0.05
    assert compute_trailing_floor_r(1.75) == 0.05
    assert compute_trailing_floor_r(1.99) == 0.05
    # >= +2.00R -> smoothly trails 0.50R behind peak for 1:3 / 1:4 runners
    assert compute_trailing_floor_r(2.00) == 1.50
    assert compute_trailing_floor_r(2.80) == 2.30


def test_smart_top2_multi_strategy_ensemble_scanner_and_simulator() -> None:
    from src.engine.mt5_strategies import (
        MT5H4BreakoutRetestConfig,
        MT5H4BreakoutRetestEngine,
        MT5SuperTrendConfig,
        MultiStrategyEnsembleEngine,
    )
    from src.models import Candle

    cfg = load_config()
    sec = MT5H4BreakoutRetestEngine(symbol="R_50", config=MT5H4BreakoutRetestConfig(retest_tf="H4"))
    sc = LiveLSFScanner(
        config=cfg,
        symbol="R_50",
        strategy="mt5_supertrend",
        mt5_supertrend_config=MT5SuperTrendConfig(trend_tf="H4"),
        secondary_strategy="h4_breakout_retest",
        secondary_engine=sec,
    )
    assert isinstance(sc.engine, MultiStrategyEnsembleEngine)
    assert sc.secondary_strategy == "h4_breakout_retest"
    assert sc.status.secondary_strategy == "h4_breakout_retest"
    ep = 1_750_000_000
    for i in range(60):
        px = 100.0 + i * 0.2
        bar = Candle(epoch=ep + i * 300, open=px, high=px + 0.3, low=px - 0.2, close=px + 0.1, timeframe="M5", close_epoch=ep + (i + 1) * 300)
        sc._on_closed_m5(bar)
    snap = sc.get_analysis_snapshot()
    assert snap["strategy"] == "mt5_supertrend"
    assert snap["secondary_strategy"] == "h4_breakout_retest"


def test_ask_me_first_expiry_and_price_drift_guard() -> None:
    from src.api.server import validate_pending_approval

    sig = {
        "direction": "LONG",
        "entry": 100.0,
        "stop_loss": 90.0,  # SL distance = 10.0; 40% drift threshold = 104.0
        "expires_epoch": 2000,
    }
    # 1. Valid inside time window and close to planned entry
    ok, err = validate_pending_approval(sig, current_price=102.0, now_epoch=1900)
    assert ok is True and err is None

    # 2. Expired timestamp -> blocked!
    ok_exp, err_exp = validate_pending_approval(sig, current_price=100.5, now_epoch=2001)
    assert ok_exp is False and "EXPIRED" in (err_exp or "")

    # 3. Price ran away (> 40% of SL distance past entry) -> blocked!
    ok_far, err_far = validate_pending_approval(sig, current_price=105.0, now_epoch=1900)
    assert ok_far is False and "RAN_AWAY" in (err_far or "")

    # 4. Price crossed Stop Loss -> blocked!
    ok_sl, err_sl = validate_pending_approval(sig, current_price=89.5, now_epoch=1900)
    assert ok_sl is False and "INVALIDATED" in (err_sl or "")


def test_auto_risk_shield_fixed_usd_and_pct_modes() -> None:
    from src.api.server import compute_auto_risk_shield

    # 1. $50 account risking $3 fixed (6%) -> daily cap 15% ($7.50), kill-switch 30% ($15), max 2 open
    s50 = compute_auto_risk_shield(balance=50.0, risk_pct=1.0, risk_mode="fixed_usd", risk_usd=3.0, role="friend")
    assert s50["risk_per_trade_usd"] == 3.0
    assert s50["effective_risk_pct"] == 6.0
    assert s50["was_capped"] is False
    assert s50["daily_loss_lock_pct"] == 15.0
    assert s50["daily_loss_lock_usd"] == 7.5
    assert s50["max_drawdown_kill_pct"] == 30.0
    assert s50["max_drawdown_kill_usd"] == 15.0
    assert s50["max_open_trades"] == 2
    assert s50["default_target_usd"] == 6.0
    assert s50["momentum_watch_usd"] == 4.2
    assert s50["high_risk_warning"] is not None

    # 2. $50 account requesting $20 fixed -> dynamically capped at 6% ($3.00)
    s50_cap = compute_auto_risk_shield(balance=50.0, risk_pct=1.0, risk_mode="fixed_usd", risk_usd=20.0, role="friend")
    assert s50_cap["risk_per_trade_usd"] == 3.0
    assert s50_cap["was_capped"] is True

    # 3. $100 owner at 2% -> $2.00 risk, 6% ($6) daily cap, 20% ($20) kill-switch, max 3 open
    s100 = compute_auto_risk_shield(balance=100.0, risk_pct=2.0, risk_mode="pct", risk_usd=0.0, role="owner")
    assert s100["risk_per_trade_usd"] == 2.0
    assert s100["daily_loss_lock_pct"] == 6.0
    assert s100["daily_loss_lock_usd"] == 6.0
    assert s100["max_drawdown_kill_pct"] == 20.0
    assert s100["max_open_trades"] == 3
    assert s100["high_risk_warning"] is None

    # 4. $1,000 account at 1% -> $10 risk, 3% ($30) daily cap, 10% ($100) kill-switch, max 5 open
    s1000 = compute_auto_risk_shield(balance=1000.0, risk_pct=1.0, risk_mode="pct", risk_usd=0.0, role="owner")
    assert s1000["risk_per_trade_usd"] == 10.0
    assert s1000["daily_loss_lock_pct"] == 3.0
    assert s1000["max_drawdown_kill_pct"] == 10.0
    assert s1000["max_open_trades"] == 5


def test_failing_momentum_profit_exit_activates_late_at_1_40r() -> None:
    from src.api.server import should_close_failing_momentum

    bearish_ind = {"total_votes": 5, "bull_votes": 1, "bear_votes": 4, "supertrend": "DOWN"}
    bullish_ind = {"total_votes": 5, "bull_votes": 4, "bear_votes": 1, "supertrend": "UP"}

    # Below +1.40R on 1:2 -> does NOT clip runners early!
    close_early, _ = should_close_failing_momentum(cur_r=1.05, peak_r=1.20, direction="LONG", ind_summary=bearish_ind)
    assert close_early is False

    # Above +1.40R with strong trend still intact -> let runner continue to 1:2!
    close_ok, _ = should_close_failing_momentum(cur_r=1.50, peak_r=1.60, direction="LONG", ind_summary=bullish_ind)
    assert close_ok is False

    # Above +1.40R (e.g. +1.55R peak) and 4/5 indicators collapse -> bank profit before reversal!
    close_mom, reason = should_close_failing_momentum(cur_r=1.20, peak_r=1.55, direction="LONG", ind_summary=bearish_ind)
    assert close_mom is True
    assert reason is not None and "collapsed" in reason.lower()


def test_auth_store_persists_risk_mode_and_fixed_usd(tmp_path: Path) -> None:
    from src.auth.store import AuthStore

    store = AuthStore(database_url="", sqlite_path=tmp_path / "risk_mode.db")
    u = store.create_user("friend@demo.app", "Sam", "secret123", role="friend", risk_pct=1.0)
    assert u["risk_mode"] == "pct"
    assert u["risk_usd"] == 0.0

    updated = store.update_user_settings(u["id"], risk_mode="fixed_usd", risk_usd=3.0, target_rr=3.0)
    assert updated is not None
    assert updated["risk_mode"] == "fixed_usd"
    assert updated["risk_usd"] == 3.0
    assert updated["target_rr"] == 3.0

    # Clamp out-of-range target_rr safely into [1.5, 4.0]
    clamped_low = store.update_user_settings(u["id"], target_rr=0.5)
    assert clamped_low is not None and clamped_low["target_rr"] == 1.5
    clamped_high = store.update_user_settings(u["id"], target_rr=9.0)
    assert clamped_high is not None and clamped_high["target_rr"] == 4.0


def test_custom_target_rr_scales_shield_and_momentum_guard() -> None:
    from src.api.server import LIVE_SYMBOL_PROFILES, compute_auto_risk_shield, should_close_failing_momentum

    # Custom 1:3 on $100 risking $2 -> $6 target, Momentum Guard arms at 70% = +2.10R ($4.20)
    s3 = compute_auto_risk_shield(balance=100.0, risk_pct=2.0, risk_mode="pct", role="owner", target_rr=3.0)
    assert s3["target_rr"] == 3.0
    assert s3["default_target_usd"] == 6.0
    assert s3["momentum_watch_r"] == 2.10
    assert s3["momentum_watch_usd"] == 4.20

    # Custom 1:1.5 on $100 risking $2 -> $3 target, Momentum Guard arms at 70% = +1.05R ($2.10)
    s15 = compute_auto_risk_shield(balance=100.0, risk_pct=2.0, risk_mode="pct", role="owner", target_rr=1.5)
    assert s15["target_rr"] == 1.5
    assert s15["default_target_usd"] == 3.0
    assert s15["momentum_watch_r"] == 1.05

    bearish_ind = {"total_votes": 5, "bull_votes": 1, "bear_votes": 4, "supertrend": "DOWN"}
    # On 1:3, peak +1.80R is BELOW +2.10R -> does NOT close early
    c_early, _ = should_close_failing_momentum(cur_r=1.60, peak_r=1.80, direction="LONG", ind_summary=bearish_ind, target_rr=3.0)
    assert c_early is False
    # On 1:3, peak +2.25R / cur +1.90R with 4/5 flipped -> closes in profit!
    c_hit, _ = should_close_failing_momentum(cur_r=1.90, peak_r=2.25, direction="LONG", ind_summary=bearish_ind, target_rr=3.0)
    assert c_hit is True
    # On 1:1.5, peak +1.15R / cur +0.85R with 4/5 flipped -> closes in profit!
    c_fast, _ = should_close_failing_momentum(cur_r=0.85, peak_r=1.15, direction="LONG", ind_summary=bearish_ind, target_rr=1.5)
    assert c_fast is True

    # Verified 6m OOS strategy upgrades & paused JPY crosses
    assert LIVE_SYMBOL_PROFILES["R_50"]["strategy"] == "h4_breakout_retest"
    assert LIVE_SYMBOL_PROFILES["frxXAUUSD"]["strategy"] == "h4_breakout_retest"
    assert LIVE_SYMBOL_PROFILES["R_100"]["entry_tf"] == "M15"
    assert LIVE_SYMBOL_PROFILES["frxEURJPY"].get("auto_trade_paused") is True
    assert LIVE_SYMBOL_PROFILES["frxGBPJPY"].get("auto_trade_paused") is True


def test_dynamic_multiplier_matching_and_rate_limit_safe_polling(tmp_path: Path) -> None:
    import asyncio
    from src.api import server as srv
    from src.data.deriv_account import DerivDemoClient
    from src.learning.trade_dna import TradeDNARecorder
    from src.live.executor import DerivDemoExecutor, select_multiplier_for_sl

    # 1. Dynamic Multiplier matching aligns Deriv SL/TP to strategy chart levels
    # GBPUSD tight 18.8-pip SL (0.147%) -> selects 500x (instead of 100x which stretched SL to 128 pips)
    assert select_multiplier_for_sl("frxGBPUSD", entry_price=1.27587, stop_loss=1.27775) == 500
    # XAUUSD 0.32% SL -> selects 300x
    assert select_multiplier_for_sl("frxXAUUSD", entry_price=3604.66, stop_loss=3616.20) == 300
    # R_10 tight 0.10% SL -> selects 1000x
    assert select_multiplier_for_sl("R_10", entry_price=4974.64, stop_loss=4969.66) == 1000
    # R_75 0.80% SL -> selects 100x
    assert select_multiplier_for_sl("R_75", entry_price=43157.0, stop_loss=43502.0) == 100
    # Wide 1.2% SL -> stays safely on base tier 100x
    assert select_multiplier_for_sl("frxEURUSD", entry_price=1.0700, stop_loss=1.0830) == 100

    # 2. Peak profit survives container restarts by hydrating from persisted Trade DNA MFE
    orig_dna = srv.LEARNER.dna_recorder
    try:
        dna = TradeDNARecorder(store_path=tmp_path / "restart_dna.json")
        dna.record_entry(contract_id=77701, symbol="frxXAUUSD", direction="SHORT", stake_usd=100.0, tp_usd=200.0)
        dna.update_open_excursion(77701, 152.0)  # +1.52R peak persisted to disk
        srv.LEARNER.dna_recorder = dna
        srv._PROFIT_LOCK_PEAKS.pop(77701, None)  # simulate fresh container restart (empty RAM)

        # Even if current profit dropped to +0.30R during restart, recovered peak is +1.52R -> floor +0.05R BE+!
        recovered = srv._effective_peak_r(77701, cur_r=0.30, stake=100.0)
        assert recovered == 1.52
        assert srv.compute_trailing_floor_r(recovered) == 0.05
    finally:
        srv.LEARNER.dna_recorder = orig_dna
        srv._PROFIT_LOCK_PEAKS.pop(77701, None)

    # 3. Executor caches `portfolio` & `profit_table` across 5s ticks and evicts instantly on close
    client = DerivDemoClient(env={"DERIV_PAT": "pat_dummy", "DERIV_APP_ID": "1089"})
    ex = DerivDemoExecutor(demo_client=client, account_mode="demo", allow_real=False)
    ex._demo_account = {"account_id": "DOT1", "currency": "USD", "account_type": "demo", "balance": 1000.0}

    rpc_calls: list[str] = []

    async def _fake_rpc(payload: dict, timeout: float = 12.0) -> dict:
        if "portfolio" in payload:
            rpc_calls.append("portfolio")
            return {"portfolio": {"contracts": [{"contract_id": 555, "symbol": "R_10", "contract_type": "MULTUP", "buy_price": 100.0, "purchase_time": 1000}]}}
        if "proposal_open_contract" in payload:
            rpc_calls.append("poc")
            return {"proposal_open_contract": {"contract_id": 555, "underlying_symbol": "R_10", "profit": 60.0, "profit_percentage": 60.0, "is_sold": 0, "status": "open", "is_valid_to_sell": 1}}
        if "profit_table" in payload:
            rpc_calls.append("profit_table")
            return {"profit_table": {"transactions": []}}
        if "sell" in payload:
            rpc_calls.append("sell")
            return {"sell": {"contract_id": 555, "sold_for": 160.0, "balance_after": 1060.0}}
        return {}

    ex._rpc = _fake_rpc  # type: ignore[method-assign]

    async def _run_poll_test() -> None:
        b1 = await ex.get_demo_trades(limit=25, portfolio_ttl=60.0, profit_table_ttl=60.0)
        assert len(b1["open_trades"]) == 1
        assert rpc_calls.count("portfolio") == 1
        assert rpc_calls.count("profit_table") == 1

        # Second & third 5s ticks MUST NOT call `portfolio` or `profit_table`, ONLY `poc`!
        await ex.get_demo_trades(limit=25, portfolio_ttl=60.0, profit_table_ttl=60.0)
        await ex.get_demo_trades(limit=25, portfolio_ttl=60.0, profit_table_ttl=60.0)
        assert rpc_calls.count("portfolio") == 1
        assert rpc_calls.count("profit_table") == 1
        assert rpc_calls.count("poc") == 3

        # Manual close immediately evicts #555 from cached open contracts without needing `portfolio`
        await ex.close_demo_contract(555)
        b4 = await ex.get_demo_trades(limit=25, portfolio_ttl=60.0, profit_table_ttl=60.0)
        assert b4["open_trades"] == []
        assert rpc_calls.count("portfolio") == 1

    asyncio.run(_run_poll_test())


def test_telegram_deep_link_webhook_and_inline_skip(tmp_path: Path, monkeypatch) -> None:
    import asyncio
    from src.api import server as srv
    from src.auth.store import AuthStore
    from src.live.notifier import AlertNotifier, friendly_direction, friendly_symbol

    assert friendly_symbol("cryBTCUSD") == "Bitcoin (BTC/USD)"
    assert friendly_direction("LONG") == "BUY (Up)"
    markup = AlertNotifier.build_approval_markup("SIG-R_25-1700000000")
    assert markup["inline_keyboard"][0][0]["callback_data"] == "sig:APPROVE:SIG-R_25-1700000000"
    assert markup["inline_keyboard"][0][1]["callback_data"] == "sig:SKIP:SIG-R_25-1700000000"

    store = AuthStore(database_url="", sqlite_path=tmp_path / "tg_test.db")
    user = store.create_user("owner@demo.app", "Tamadu", "secret123", role="owner", risk_pct=1.0)
    monkeypatch.setattr(srv, "AUTH_STORE", store)
    sent_msgs: list[tuple[str, str]] = []
    monkeypatch.setattr(srv.NOTIFIER, "send_to_bg", lambda cid, txt, reply_markup=None: sent_msgs.append((cid, txt)))
    monkeypatch.setattr(srv.NOTIFIER, "answer_callback_query", lambda cb_id, txt="", show_alert=False: True)
    edited_msgs: list[str] = []
    monkeypatch.setattr(srv.NOTIFIER, "edit_message_text", lambda cid, mid, txt, reply_markup=None: edited_msgs.append(txt) or True)
    monkeypatch.setattr(srv.NOTIFIER, "webhook_secret", "test_sec_123")

    class _FakeReq:
        def __init__(self, payload: dict, secret: str = "test_sec_123") -> None:
            self._payload = payload
            self.headers = {"x-telegram-bot-api-secret-token": secret}

        async def json(self):
            return self._payload

    # 1. Link user via `/start link_<code>`
    srv._TELEGRAM_LINK_CODES["abc12345"] = {"uid": user["id"], "exp": int(__import__("time").time()) + 300}
    res_link = asyncio.run(
        srv.telegram_webhook(_FakeReq({"message": {"chat": {"id": 99887766}, "text": "/start link_abc12345"}}))
    )
    assert res_link["linked"] is True
    found = store.get_user_by_telegram_chat_id("99887766")
    assert found is not None and found["id"] == user["id"]
    assert any("Connected to TradeAnalyzerAI" in m[1] for m in sent_msgs)

    # 2. Inline Skip button on pending signal
    srv._USER_PENDING_SIGNALS[user["id"]] = [
        {"id": "SIG-R_25-123", "symbol": "R_25", "direction": "LONG", "entry": 100.0, "stop_loss": 95.0, "status": "PENDING", "expires_epoch": int(__import__("time").time()) + 300}
    ]
    asyncio.run(
        srv.telegram_webhook(
            _FakeReq({
                "callback_query": {
                    "id": "cb1",
                    "data": "sig:SKIP:SIG-R_25-123",
                    "message": {"message_id": 42, "chat": {"id": 99887766}},
                }
            })
        )
    )
    assert srv._USER_PENDING_SIGNALS[user["id"]][0]["status"] == "SKIPPED"
    assert any("Skipped" in e for e in edited_msgs)


def test_chart_snapshot_png_rendering_and_telegram_chart_command(monkeypatch) -> None:
    import asyncio
    from src.api import server as srv
    from src.live.chart_snapshot import render_chart_snapshot

    ep0 = 1_750_000_000
    candles = []
    px = 45000.0
    for i in range(80):
        px += 18.0 if (i % 5) else -32.0
        candles.append({
            "epoch": ep0 + i * 300,
            "open": px - 8.0,
            "high": px + 22.0,
            "low": px - 20.0,
            "close": px + 6.0,
        })

    for strat in ("mt5_squeeze_macd", "mt5_mean_reversion", "mt5_trendline", "h4_breakout_retest"):
        png = render_chart_snapshot(
            symbol="cryBTCUSD",
            candles=candles,
            analysis={
                "strategy": strat,
                "h4_bias": "LONG",
                "h1_bias": "LONG",
                "indicators": {"verdict": "STRONG BUY", "bull_votes": 4, "bear_votes": 1, "total_votes": 5},
                "liquidity_pools": [{"price": px - 40.0, "label": "Support"}],
                "trendlines": [{"kind": "SUPPORT", "p1_epoch": ep0 + 30 * 300, "p1_price": px - 120.0, "end_epoch": ep0 + 79 * 300, "end_price": px - 25.0}],
            },
            direction="LONG",
            entry=px,
            stop_loss=px - 90.0,
            take_profit=px + 180.0,
            target_rr=2.0,
        )
        assert png is not None
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(png) > 10_000

    assert srv.resolve_telegram_symbol("BTC") == "cryBTCUSD"
    assert srv.resolve_telegram_symbol("gold") == "frxXAUUSD"
    assert srv.resolve_telegram_symbol("v25") == "R_25"

    # Test `/chart` menu and `/chart BTC` photo delivery via webhook
    sent_texts: list[tuple[str, str, dict | None]] = []
    sent_photos: list[tuple[str, bytes | None, str]] = []
    monkeypatch.setattr(srv.NOTIFIER, "send_to_bg", lambda cid, txt, reply_markup=None: sent_texts.append((cid, txt, reply_markup)))
    monkeypatch.setattr(srv.NOTIFIER, "send_photo_bg", lambda cid, png, caption="", reply_markup=None: sent_photos.append((cid, png, caption)))
    monkeypatch.setattr(srv.NOTIFIER, "webhook_secret", "sec")
    monkeypatch.setattr(srv, "_render_live_snapshot", lambda sym, *a, **k: (b"\x89PNG\r\n\x1a\nMOCK", {"strategy": "lsf", "h4_bias": "LONG", "h1_bias": "LONG", "indicators": {"verdict": "BUY", "bull_votes": 3, "total_votes": 5}, "liquidity_pools": []}))

    class _FakeReq:
        def __init__(self, payload: dict) -> None:
            self._p = payload
            self.headers = {"x-telegram-bot-api-secret-token": "sec"}
        async def json(self):
            return self._p

    asyncio.run(srv.telegram_webhook(_FakeReq({"message": {"chat": {"id": 555}, "text": "/chart"}})))
    assert sent_texts and sent_texts[0][2] is not None  # inline market picker menu

    asyncio.run(srv.telegram_webhook(_FakeReq({"message": {"chat": {"id": 555}, "text": "/chart BTC"}})))
    assert sent_photos and sent_photos[0][1] is not None and "Bitcoin" in sent_photos[0][2]


def test_h1_seed_warms_up_h4_trend_and_adx_immediately() -> None:
    cfg = load_config()
    sc = LiveLSFScanner(config=cfg, symbol="frxEURUSD", strategy="forex_trend_pullback")

    # 260 rising H1 candles (~65 H4 bars) followed by 60 M5 candles (only 5 hours!)
    base_h1 = 1_750_000_000 - (1_750_000_000 % 14400)
    h1_raw = []
    px = 1.0500
    for i in range(260):
        px += 0.00025
        h1_raw.append({
            "epoch": base_h1 + i * 3600,
            "open": px - 0.0001,
            "high": px + 0.0004,
            "low": px - 0.0003,
            "close": px,
        })

    m5_start = base_h1 + 255 * 3600
    m5_raw = []
    for j in range(60):
        px += 0.00002
        m5_raw.append({
            "epoch": m5_start + j * 300,
            "open": px - 0.00005,
            "high": px + 0.0001,
            "low": px - 0.0001,
            "close": px,
        })

    sc.warmup_from_candles(m5_raw, h1_raw_candles=h1_raw)
    assert sc.status.warmed_up is True
    # H4 trend and ADX MUST be immediately populated (not stuck on NEUTRAL/None!)
    assert sc.status.h4_bias == "LONG"
    assert sc.status.h4_adx is not None and sc.status.h4_adx > 0
    assert sc.status.h1_bias == "LONG"


def test_post_exit_shadow_tracker_verdicts_and_scoreboard(tmp_path: Path) -> None:
    from src.learning.trade_dna import TradeDNARecorder

    rec = TradeDNARecorder(store_path=tmp_path / "post_exit_dna.json")
    t0 = 1_760_000_000

    # Trade 1: LONG exited early at +$10 (entry 100, exit 105, orig SL 90, orig TP 120) -> later reverses to SL 89 => GOOD_SAVE
    rec.record_entry(contract_id=101, symbol="frxXAUUSD", direction="LONG", stake_usd=100.0, tp_usd=200.0)
    rec.start_post_exit_watch(
        101,
        symbol="frxXAUUSD",
        direction="LONG",
        exit_kind="TRAILING_STOP",
        entry_spot=100.0,
        exit_spot=105.0,
        orig_sl_price=90.0,
        orig_tp_price=120.0,
        locked_pnl_usd=10.0,
        now_epoch=t0,
    )

    # Trade 2: SHORT exited early at +$15 (entry 200, exit 192, orig SL 210, orig TP 180) -> later hits TP 179 => CLOSED_TOO_EARLY
    rec.record_entry(contract_id=102, symbol="R_10", direction="SHORT", stake_usd=100.0, tp_usd=200.0)
    rec.start_post_exit_watch(
        102,
        symbol="R_10",
        direction="SHORT",
        exit_kind="MOMENTUM_GUARD",
        entry_spot=200.0,
        exit_spot=192.0,
        orig_sl_price=210.0,
        orig_tp_price=180.0,
        locked_pnl_usd=15.0,
        now_epoch=t0,
    )

    # Trade 3: LONG stays sideways past 4h timeout => STALLED_IN_RANGE
    rec.record_entry(contract_id=103, symbol="cryBTCUSD", direction="LONG", stake_usd=100.0, tp_usd=200.0)
    rec.start_post_exit_watch(
        103,
        symbol="cryBTCUSD",
        direction="LONG",
        exit_kind="TRAILING_STOP",
        entry_spot=50000.0,
        exit_spot=50200.0,
        orig_sl_price=49500.0,
        orig_tp_price=51000.0,
        locked_pnl_usd=8.0,
        now_epoch=t0,
    )

    # Tick 1 (1h later): Gold crashes past 90 (GOOD_SAVE), R_10 drops to 179 (CLOSED_TOO_EARLY), BTC still watching
    ev1 = rec.update_post_exit_watches(
        {
            "frxXAUUSD": (104.0, 89.0, 91.0),
            "R_10": (194.0, 179.0, 181.0),
            "cryBTCUSD": (50300.0, 50100.0, 50250.0),
        },
        now_epoch=t0 + 3600,
    )
    verdicts_1 = {e["contract_id"]: e["verdict"] for e in ev1}
    assert verdicts_1 == {"101": "GOOD_SAVE", "102": "CLOSED_TOO_EARLY"}

    # Tick 2 (4.5h later): BTC resolves as STALLED_IN_RANGE
    ev2 = rec.update_post_exit_watches({"cryBTCUSD": (50350.0, 50150.0, 50220.0)}, now_epoch=t0 + 16200)
    assert len(ev2) == 1 and ev2[0]["verdict"] == "STALLED_IN_RANGE"

    # Plain-English diagnosis & summary scoreboard reflect all three
    d1 = rec.get_diagnosis(101)
    assert d1["post_exit_verdict"] == "GOOD_SAVE"
    assert d1["post_exit_badge"] == "Good Save"
    d2 = rec.get_diagnosis(102)
    assert d2["post_exit_verdict"] == "CLOSED_TOO_EARLY"
    assert d2["post_exit_badge"] == "Closed Too Early"

    summary = rec.compute_post_exit_summary()
    assert summary["good_saves"] == 1
    assert summary["closed_too_early"] == 1
    assert summary["stalled"] == 1
    assert summary["watching"] == 0

    # Manual close helper wires cached open trade into 4h post-exit watch cleanly
    from src.api import server as srv
    orig_dna = srv.LEARNER.dna_recorder
    orig_cache = srv._DERIV_TRADES_CACHE.get("data")
    try:
        srv.LEARNER.dna_recorder = rec
        srv._DERIV_TRADES_CACHE["data"] = {
            "open_trades": [
                {
                    "contract_id": 104,
                    "symbol": "frxEURUSD",
                    "contract_type": "MULTUP",
                    "buy_price": 10.0,
                    "entry_spot": 1.0700,
                    "current_spot": 1.0730,
                    "stop_loss_price": 1.0660,
                    "take_profit_price": 1.0780,
                    "profit": 6.0,
                }
            ]
        }
        srv._start_manual_close_post_exit_watch(104, sold_for=16.0)
        assert "104" in rec.records
        assert rec.records["104"]["post_exit"]["exit_kind"] == "MANUAL_CLOSE"
        assert rec.records["104"]["post_exit"]["locked_pnl_usd"] == 6.0
        ev_m = rec.update_post_exit_watches({"frxEURUSD": (1.0790, 1.0725, 1.0785)}, now_epoch=t0 + 1800)
        assert len(ev_m) == 1 and ev_m[0]["verdict"] == "CLOSED_TOO_EARLY"
        dm = rec.get_diagnosis(104)
        assert dm["post_exit_badge"] == "Closed Too Early"
        assert any("closed this trade manually" in w for w in dm["why_it_happened"])
    finally:
        srv.LEARNER.dna_recorder = orig_dna
        srv._DERIV_TRADES_CACHE["data"] = orig_cache
