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


def test_time_decay_profit_harvester_thresholds() -> None:
    # Under 5h: no time harvest (stops early clipping of +0.29R/+0.45R winners)
    assert server.evaluate_time_decay_harvest(4.2 * 3600, 0.45, 0.55)[0] is False
    assert server.evaluate_time_decay_harvest(4.2 * 3600, 0.45, 0.55)[1] is None

    # 5h+ with peak >= 0.70R: locks +0.30R floor without forcing immediate close
    close5, floor5, _ = server.evaluate_time_decay_harvest(5.2 * 3600, 0.55, 0.75)
    assert close5 is False
    assert floor5 == 0.30

    # 8h+ with cur_r >= 0.70R: banks strong multi-hour profit
    close8, _, _ = server.evaluate_time_decay_harvest(8.1 * 3600, 0.72, 0.80)
    assert close8 is True

    # 10h+ with cur_r >= 0.15R: banks stale green winner
    close10, _, _ = server.evaluate_time_decay_harvest(10.2 * 3600, 0.18, 0.30)
    assert close10 is True
    # 10h+ in drawdown: time-decay harvester does not close losses (stale-loser guard handles that)
    close10_loss, _, _ = server.evaluate_time_decay_harvest(10.2 * 3600, -0.20, 0.10)
    assert close10_loss is False

    # Small account (< $100): does NOT clip +0.29R at 4h anymore; waits for +0.60R @ 5h or +0.15R @ 8h
    c4_small, f4_small, _ = server.evaluate_time_decay_harvest(4.0 * 3600, 0.29, 0.35, balance=10.0)
    assert c4_small is False and f4_small is None
    c35, f35, _ = server.evaluate_time_decay_harvest(3.6 * 3600, 0.50, 0.65, balance=10.0)
    assert c35 is False and f35 == 0.25
    c5, _, _ = server.evaluate_time_decay_harvest(5.1 * 3600, 0.62, 0.70, balance=10.0)
    assert c5 is True


def test_stale_loser_guard_and_1hz75v_pause_and_short_htf_gate() -> None:
    # 1HZ75V and R_10 are paused
    assert server._is_symbol_paused("1HZ75V")[0] is True
    assert server._is_symbol_paused("R_10")[0] is True

    # Stale-Loser Guard cuts stalled underwater trade at 5h when >=3 indicators oppose
    opposed_ind = {"total_votes": 5, "bull_votes": 1, "bear_votes": 4}
    cut, reason = server.evaluate_stale_loser_cut(5.2 * 3600, -0.45, 0.10, "LONG", opposed_ind, balance=1000.0)
    assert cut is True and reason is not None

    # Does NOT cut if trade is younger than threshold, or showed momentum, or indicators agree
    assert server.evaluate_stale_loser_cut(2.0 * 3600, -0.45, 0.10, "LONG", opposed_ind, balance=1000.0)[0] is False
    assert server.evaluate_stale_loser_cut(5.2 * 3600, -0.45, 0.35, "LONG", opposed_ind, balance=1000.0)[0] is False
    agree_ind = {"total_votes": 5, "bull_votes": 4, "bear_votes": 1}
    assert server.evaluate_stale_loser_cut(5.2 * 3600, -0.45, 0.10, "LONG", agree_ind, balance=1000.0)[0] is False

    # Strict SHORT HTF alignment gate blocks counter-trend shorts
    from src.config import load_config
    from src.live.scanner import LiveLSFScanner

    sc = LiveLSFScanner(load_config(), symbol="R_50", strategy="h4_breakout_retest")
    sc._ctx_h4_dir = lambda: "LONG"  # type: ignore[method-assign]
    sc._ctx_h1_dir = lambda: "SHORT"  # type: ignore[method-assign]
    res_conflict = sc.evaluate_indicator_confluence("SHORT")
    assert res_conflict["allow_trade"] is False
    assert "SHORT_HTF_CONFLICT" in str(res_conflict["block_reason"])

    sc._ctx_h4_dir = lambda: "NEUTRAL"  # type: ignore[method-assign]
    sc._ctx_h1_dir = lambda: "NEUTRAL"  # type: ignore[method-assign]
    res_neutral = sc.evaluate_indicator_confluence("SHORT")
    assert res_neutral["allow_trade"] is False
    assert "SHORT_NEEDS_HTF_BEARISH" in str(res_neutral["block_reason"])

    sc._ctx_h4_dir = lambda: "SHORT"  # type: ignore[method-assign]
    sc._ctx_h1_dir = lambda: "SHORT"  # type: ignore[method-assign]
    res_aligned = sc.evaluate_indicator_confluence("SHORT")
    assert res_aligned["allow_trade"] is True

    # Symmetric LONG HTF gate blocks buying when H4=FLAT & H1=DOWN (exact BTCUSD bug!)
    sc._ctx_h4_dir = lambda: "NEUTRAL"  # type: ignore[method-assign]
    sc._ctx_h1_dir = lambda: "SHORT"  # type: ignore[method-assign]
    res_long_conflict = sc.evaluate_indicator_confluence("LONG")
    assert res_long_conflict["allow_trade"] is False
    assert "LONG_HTF_CONFLICT" in str(res_long_conflict["block_reason"])

    # Also blocks LONG when H4=LONG & H1=LONG but 3/5 indicators say SELL
    sc._ctx_h4_dir = lambda: "LONG"  # type: ignore[method-assign]
    sc._ctx_h1_dir = lambda: "LONG"  # type: ignore[method-assign]
    sc.get_indicator_summary = lambda: {  # type: ignore[method-assign]
        "verdict": "SELL", "bull_votes": 2, "bear_votes": 3, "total_votes": 5, "rsi": 44.0, "signals": []
    }
    res_3_of_5 = sc.evaluate_indicator_confluence("LONG")
    assert res_3_of_5["allow_trade"] is False
    assert "INDICATOR_CONFLUENCE_OPPOSED" in str(res_3_of_5["block_reason"])


def test_balance_unlocked_profit_goal_ladder_and_adaptive_be() -> None:
    # Balance-unlocked RR ladder
    assert server.max_allowed_rr_for_balance(10.0) == 1.5
    assert server.max_allowed_rr_for_balance(50.0) == 2.0
    assert server.max_allowed_rr_for_balance(250.0) == 2.5
    assert server.max_allowed_rr_for_balance(1000.0) == 4.0

    # $10 account automatically clamps 1:3.0 request down to 1:1.5 and arms BE at +0.70R
    sh10 = server.compute_auto_risk_shield(balance=10.0, risk_pct=2.0, role="owner", target_rr=3.0)
    assert sh10["target_rr"] == 1.5
    assert sh10["be_arm_r"] == 0.70
    assert sh10["max_open_trades"] == 2
    assert server.compute_trailing_floor_r(0.72, target_rr=1.5, balance=10.0) == 0.10
    assert server.compute_trailing_floor_r(0.60, target_rr=1.5, balance=10.0) is None

    # R_10 is paused
    assert server._is_symbol_paused("R_10")[0] is True

    # Real-Money A-List approves proven winners (R_50, cryBTCUSD) and holds unproven symbols on Demo
    assert server.is_real_money_approved("R_50")[0] is True
    assert server.is_real_money_approved("cryBTCUSD")[0] is True
    assert server.is_real_money_approved("R_10")[0] is False

    # Pro user on Real Money sees A-List only; Pro on Demo & Owner see all active markets
    assert server._is_pro_real_only_user({"role": "friend", "is_pro": True, "account_mode": "real"}) is True
    assert server._is_pro_real_only_user({"role": "friend", "is_pro": True, "account_mode": "demo"}) is False
    assert server._is_pro_real_only_user({"role": "friend", "is_pro": False, "account_mode": "real"}) is False
    assert server._is_pro_real_only_user({"role": "owner", "is_pro": True, "account_mode": "real"}) is False


def test_hybrid_4_5_trade_a_list_promotion_demotion_and_boom_crash() -> None:
    from src.config import load_config
    from src.live.executor import SUPPORTED_MULTIPLIERS

    cfg = load_config()
    for sym in ("CRASH500", "BOOM500", "BOOM1000"):
        assert sym in cfg.symbols
        assert sym in server.LIVE_SYMBOL_PROFILES
        assert sym in SUPPORTED_MULTIPLIERS
        # Start in Demo Lab (not Real-Money A-List until proven!)
        assert server.is_real_money_approved(sym)[0] is False

    orig_records = dict(server.LEARNER.dna_recorder.records)
    try:
        # 3 trades is too small (even 3W/0L stays Demo Lab)
        server.LEARNER.dna_recorder.records = {
            f"c{i}": {"symbol": "CRASH500", "closed": True, "pnl_usd": 15.0, "closed_at": 1000 + i}
            for i in range(3)
        }
        assert server.is_real_money_approved("CRASH500")[0] is False

        # 4 trades: 3W/1L (75% WR, PF 3.0) with latest win -> FAST-TRACK A-LIST!
        server.LEARNER.dna_recorder.records = {
            "c1": {"symbol": "CRASH500", "closed": True, "pnl_usd": 15.0, "closed_at": 1001},
            "c2": {"symbol": "CRASH500", "closed": True, "pnl_usd": -10.0, "closed_at": 1002},
            "c3": {"symbol": "CRASH500", "closed": True, "pnl_usd": 15.0, "closed_at": 1003},
            "c4": {"symbol": "CRASH500", "closed": True, "pnl_usd": 15.0, "closed_at": 1004},
        }
        ok4, reason4 = server.is_real_money_approved("CRASH500")
        assert ok4 is True and "FAST-TRACK" in reason4

        # 5 trades: 3W/2L (60% WR, PF 1.8) ending in win -> A-LIST PROVEN!
        server.LEARNER.dna_recorder.records["c5"] = {"symbol": "CRASH500", "closed": True, "pnl_usd": -10.0, "closed_at": 1005}
        server.LEARNER.dna_recorder.records["c6"] = {"symbol": "CRASH500", "closed": True, "pnl_usd": 12.0, "closed_at": 1006}
        ok6, _ = server.is_real_money_approved("CRASH500")
        assert ok6 is True

        # 3 consecutive losses -> INSTANT AUTO-DEMOTION back to Demo Lab!
        server.LEARNER.dna_recorder.records["c7"] = {"symbol": "CRASH500", "closed": True, "pnl_usd": -10.0, "closed_at": 1007}
        server.LEARNER.dna_recorder.records["c8"] = {"symbol": "CRASH500", "closed": True, "pnl_usd": -10.0, "closed_at": 1008}
        server.LEARNER.dna_recorder.records["c9"] = {"symbol": "CRASH500", "closed": True, "pnl_usd": -10.0, "closed_at": 1009}
        ok_cold, reason_cold = server.is_real_money_approved("CRASH500")
        assert ok_cold is False and "COOLDOWN" in reason_cold
    finally:
        server.LEARNER.dna_recorder.records = orig_records
