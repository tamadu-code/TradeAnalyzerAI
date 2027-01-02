from __future__ import annotations

from pathlib import Path

from src.engine.scalping import (
    SCALP_DEFAULT_SYMBOLS,
    ScalpCircuitBreaker,
    ScalpConfig,
    compute_scalp_trailing_floor_r,
    evaluate_scalp_position_exit,
)
from src.engine.strength import InstrumentStrengthEvaluator, StrengthConfig
from src.learning.trade_dna import TradeDNARecorder
from src.models import Candle, Direction


def _trending_candles(n: int, step_sec: int, start_price: float = 1000.0, slope: float = 3.0) -> list[Candle]:
    out: list[Candle] = []
    px = start_price
    base_ep = 1700000000
    for i in range(n):
        ep = base_ep + i * step_sec
        # Realistic trend with small periodic pullbacks so ADX sits in healthy 30-48 zone
        delta = -slope * 1.15 if (i % 4 == 3) else slope
        o = px
        c = px + delta
        h = max(o, c) + abs(slope) * 0.7
        l = min(o, c) - abs(slope) * (1.2 if delta < 0 else 0.4)
        out.append(Candle(epoch=ep, open=o, high=h, low=l, close=c, close_epoch=ep + step_sec))
        px = c
    return out


def test_strength_evaluator_identifies_strong_trend_and_excludes_boom_crash() -> None:
    ev = InstrumentStrengthEvaluator("1HZ100V", spread=0.5, config=StrengthConfig())
    for hc in _trending_candles(60, 3600, start_price=1000.0, slope=5.0):
        ev.on_h1_candle(hc)
    for mc in _trending_candles(60, 900, start_price=1200.0, slope=3.0):
        ev.on_m15_candle(mc)
    snap = ev.snapshot
    for m5 in _trending_candles(30, 300, start_price=1300.0, slope=2.5):
        snap = ev.on_m5_candle(m5)

    assert snap.direction == Direction.LONG
    assert snap.score >= 70
    assert snap.regime == "STRONG_TREND"
    assert snap.scalp_ready is True

    # Boom/Crash must NEVER be marked scalp_ready even in a strong trend
    bc = InstrumentStrengthEvaluator("BOOM500", spread=0.5, config=StrengthConfig())
    for hc in _trending_candles(60, 3600, start_price=1000.0, slope=4.0):
        bc.on_h1_candle(hc)
    for mc in _trending_candles(60, 900, start_price=1200.0, slope=1.2):
        bc.on_m15_candle(mc)
    bc_snap = bc.snapshot
    for m5 in _trending_candles(30, 300, start_price=1260.0, slope=0.5):
        bc_snap = bc.on_m5_candle(m5)
    assert bc_snap.scalp_ready is False


def test_scalp_late_stage_ratchet_and_optional_invalidation_cut() -> None:
    assert compute_scalp_trailing_floor_r(0.55) is None
    assert compute_scalp_trailing_floor_r(1.10) is None
    assert compute_scalp_trailing_floor_r(1.35) == 0.90
    assert compute_scalp_trailing_floor_r(1.75) == 1.50

    # Triggers trailing lock when profit retraces to floor after +1.40R peak
    dec = evaluate_scalp_position_exit(direction="LONG", cur_r=0.88, peak_r=1.40, age_sec=600)
    assert dec.should_close is True
    assert dec.exit_kind == "SCALP_TRAILING_LOCK"

    # Momentum exhaustion harvest at >= +1.25R & extreme M5 RSI
    mom = evaluate_scalp_position_exit(direction="LONG", cur_r=1.30, peak_r=1.30, age_sec=600, m5_rsi=82.0)
    assert mom.should_close is True
    assert mom.exit_kind == "SCALP_MOMENTUM_HARVEST"

    # M5 invalidation cut OFF by default (backtest-verified)
    off_cut = evaluate_scalp_position_exit(
        direction="LONG",
        cur_r=-0.65,
        peak_r=0.10,
        age_sec=600,
        m5_close=99.0,
        m5_ema21=100.0,
        cfg=ScalpConfig(enable_invalidation_cut=False),
    )
    assert off_cut.should_close is False

    # M5 invalidation cut ON closes when M5 closes past EMA21 in drawdown
    on_cut = evaluate_scalp_position_exit(
        direction="LONG",
        cur_r=-0.65,
        peak_r=0.10,
        age_sec=600,
        m5_close=99.0,
        m5_ema21=100.0,
        cfg=ScalpConfig(enable_invalidation_cut=True),
    )
    assert on_cut.should_close is True
    assert on_cut.exit_kind == "SCALP_INVALIDATION_CUT"


def test_scalp_circuit_breaker_enforces_isolated_caps_and_streak_pauses() -> None:
    cfg = ScalpConfig(enabled=True, symbols=SCALP_DEFAULT_SYMBOLS, max_open_per_symbol=1, max_total_open=0)
    cb = ScalpCircuitBreaker(cfg=cfg)
    now = 1700000000.0

    # Rejects non-whitelisted symbol (e.g., Boom/Crash or Forex)
    ok, reason = cb.can_open("BOOM500", [], now, 1000.0)
    assert ok is False
    assert "WHITELIST" in str(reason)

    # Allows opening across all 5 instruments simultaneously (no total cap) while blocking duplicates on same symbol
    four_open = [
        {"symbol": "1HZ75V"},
        {"symbol": "1HZ50V"},
        {"symbol": "R_50"},
        {"symbol": "R_75"},
    ]
    ok_5th, _ = cb.can_open("1HZ100V", four_open, now, 1000.0)
    assert ok_5th is True
    ok_dup, dup_reason = cb.can_open("R_50", four_open, now, 1000.0)
    assert ok_dup is False
    assert "SCALP_MAX_OPEN_PER_SYMBOL" in str(dup_reason)

    # 2 consecutive losses on 1HZ100V pauses 1HZ100V for 60m, while R_50 stays open
    cb.record_trade_closed("1HZ100V", -5.0, now + 10, balance=1000.0)
    cb.record_trade_closed("1HZ100V", -5.0, now + 20, balance=995.0)
    ok_sym, r_sym = cb.can_open("1HZ100V", [], now + 30, 990.0)
    assert ok_sym is False
    assert "SYMBOL_STREAK_PAUSE" in str(r_sym)
    ok_other, _ = cb.can_open("R_50", [], now + 30, 990.0)
    assert ok_other is True

    # 3rd consecutive loss triggers global pause AND -1.5% daily scalp lock (-$15 on $1000)
    cb.record_trade_closed("R_50", -5.0, now + 40, balance=990.0)
    ok_global, r_glob = cb.can_open("R_75", [], now + 50, 985.0)
    assert ok_global is False
    assert "DAILY_LOSS_LOCK" in str(r_glob) or "STREAK_COOLDOWN" in str(r_glob)


def test_dna_and_scorecards_100_percent_isolated_between_day_and_scalp(tmp_path: Path) -> None:
    rec = TradeDNARecorder(store_path=tmp_path / "dna.json")

    # Record 10 losing SCALP trades on R_50
    for i in range(10):
        cid = 900000 + i
        rec.record_entry(
            contract_id=cid,
            symbol="R_50",
            direction="LONG",
            stake_usd=5.0,
            tp_usd=10.0,
            ticket_role="SCALP_DEMO",
            dna_context={"strategy": "m5_strength_scalp", "adx": 14.0, "h4_bias": "SHORT"},
            trade_mode="scalp",
        )
        rec.finalize_closed_trades([{"contract_id": cid, "profit": -5.0, "buy_price": 5.0, "sell_time": 1700001000 + i}])

    # Record 2 winning DAY trades on R_50
    for i in range(2):
        cid = 800000 + i
        rec.record_entry(
            contract_id=cid,
            symbol="R_50",
            direction="LONG",
            stake_usd=10.0,
            tp_usd=20.0,
            ticket_role="SINGLE_TRAILING_STOP",
            dna_context={"strategy": "h4_breakout_retest", "adx": 30.0, "h4_bias": "LONG"},
            trade_mode="day",
        )
        rec.finalize_closed_trades([{"contract_id": cid, "profit": 20.0, "buy_price": 10.0, "sell_time": 1700002000 + i}])

    # Day-Trading self-tweaks MUST ignore all 10 scalp losses (only 2 day trades diagnosed)
    tweaks = rec.compute_dna_tweaks(min_trades_per_symbol=8)
    assert tweaks["total_closed_diagnosed"] == 2
    assert "R_50" not in tweaks["symbol_tweaks"]

    # Side-by-side scorecards stay 100% separate
    scalp_sc = rec.compute_mode_scorecard("scalp")
    day_sc = rec.compute_mode_scorecard("day")
    assert scalp_sc["total_trades"] == 10
    assert scalp_sc["net_pnl_usd"] == -50.0
    assert day_sc["total_trades"] == 2
    assert day_sc["net_pnl_usd"] == 40.0
    assert day_sc["win_rate_pct"] == 100.0


def test_fundamental_nfp_surprise_mapping_and_post_news_window() -> None:
    from src.engine.news_scalping import (
        FundamentalNewsScalpEngine,
        evaluate_fundamental_surprise,
        map_currency_bias_to_symbol,
    )
    from src.live.news_shield import EconomicNewsShield

    # 1. Hot US NFP (256K vs 180K) -> USD BULLISH -> Gold/EURUSD SHORT, USDJPY LONG
    bias, _ = evaluate_fundamental_surprise("Non-Farm Employment Change", "USD", "256K", "180K")
    assert bias == "BULLISH"
    assert map_currency_bias_to_symbol("frxXAUUSD", "USD", bias) == Direction.SHORT
    assert map_currency_bias_to_symbol("frxEURUSD", "USD", bias) == Direction.SHORT
    assert map_currency_bias_to_symbol("frxUSDJPY", "USD", bias) == Direction.LONG

    # 2. Inverted indicator: Higher Unemployment Rate (4.4% vs 4.1%) -> USD BEARISH -> Gold LONG
    u_bias, _ = evaluate_fundamental_surprise("Unemployment Rate", "USD", "4.4%", "4.1%")
    assert u_bias == "BEARISH"
    assert map_currency_bias_to_symbol("frxXAUUSD", "USD", u_bias) == Direction.LONG

    # 3. Post-news window strictly skips 0-10m chaotic spike and activates at +10m..+90m
    nfp_ep = 1700007200
    shield = EconomicNewsShield()
    shield.set_events_for_test(
        [
            {
                "title": "Non-Farm Employment Change",
                "currency": "USD",
                "epoch": nfp_ep,
                "impact": "High",
                "forecast": "180K",
                "actual": "256K",
                "previous": "175K",
            },
            {
                "title": "Housing Starts",
                "currency": "USD",
                "epoch": nfp_ep + 1800,
                "impact": "Medium",
                "forecast": "1.35M",
                "actual": "",
                "previous": "1.31M",
            },
            {
                "title": "Baker Hughes Oil Rig Count",
                "currency": "USD",
                "epoch": nfp_ep + 3600,
                "impact": "Low",
                "forecast": "",
                "actual": "",
                "previous": "482",
            },
        ]
    )
    cal = shield.get_calendar_summary(now_epoch=nfp_ep + 15 * 60, limit=10)
    assert [e["impact"] for e in cal] == ["High", "Medium", "Low"]
    # Low/Medium events must NOT trigger post-news scalping or block Day Trading News Shield
    assert shield.get_post_news_events("frxXAUUSD", now_epoch=nfp_ep + 5 * 60) == []
    active_15m = shield.get_post_news_events("frxXAUUSD", now_epoch=nfp_ep + 15 * 60)
    assert len(active_15m) == 1
    assert active_15m[0]["impact"] == "High"
    assert shield.get_post_news_events("frxXAUUSD", now_epoch=nfp_ep + 100 * 60) == []

    # 4. FundamentalNewsScalpEngine fires SHORT on Gold after hot NFP impulse + M5 EMA9 pullback
    eng = FundamentalNewsScalpEngine("frxXAUUSD")
    # Warm up 25 pre-news M5 candles around $2650
    for i in range(25):
        ep = nfp_ep - (25 - i) * 300
        px = 2650.0 + (0.2 if i % 2 == 0 else -0.2)
        eng.on_m5_candle(Candle(epoch=ep, open=px, high=px + 1.2, low=px - 1.2, close=px, close_epoch=ep + 300), None)

    # Post-NFP drop: 0-5m spike, 5-10m continuation, 10-15m pullback to EMA9 + bearish close
    c1 = Candle(epoch=nfp_ep, open=2650.0, high=2651.0, low=2640.0, close=2642.0, close_epoch=nfp_ep + 300)
    c2 = Candle(epoch=nfp_ep + 300, open=2642.0, high=2643.0, low=2637.0, close=2639.0, close_epoch=nfp_ep + 600)
    eng.on_m5_candle(c1, None)
    eng.on_m5_candle(c2, None)

    ema9 = eng._m5_ema9.value
    assert ema9 is not None
    # Pullback candle touches EMA9 and closes cleanly bearish below EMA9
    c3 = Candle(
        epoch=nfp_ep + 600,
        open=ema9 - 0.5,
        high=ema9 + 0.8,
        low=ema9 - 5.2,
        close=ema9 - 4.5,
        close_epoch=nfp_ep + 900,
    )
    sig = eng.on_m5_candle(c3, active_15m)
    assert sig is not None
    assert sig.direction == Direction.SHORT
    assert sig.metadata["trade_mode"] == "scalp"
    assert sig.metadata["strategy"] == "fundamental_news_scalp"


def test_scalp_autolearner_all_three_features_and_day_isolation(tmp_path: Path) -> None:
    from src.learning.scalp_autolearn import ScalpAutoLearner

    dna = TradeDNARecorder(store_path=tmp_path / "dna.json")
    learner = ScalpAutoLearner(store_path=tmp_path / "scalp_rules.json", min_trades_per_symbol=10)

    # 1. Weak symbol R_75: 10 scalps (3 wins, 7 losses) where losses had ADX < 32, Score < 76, and peaked >= 1.0R
    for i in range(10):
        cid = 500000 + i
        is_win = i < 3
        dna.record_entry(
            contract_id=cid,
            symbol="R_75",
            direction="LONG",
            stake_usd=5.0,
            tp_usd=10.0,
            ticket_role="SCALP_DEMO",
            dna_context={"strategy": "m5_strength_scalp", "adx": 35.0 if is_win else 29.0, "indicator_score_pct": 80 if is_win else 72},
            trade_mode="scalp",
        )
        if not is_win:
            dna.update_open_excursion(cid, 5.5, profit_locked=False)  # Peaked +1.10R before reversing!
        dna.finalize_closed_trades([{"contract_id": cid, "profit": 8.0 if is_win else -5.0, "buy_price": 5.0, "sell_time": 1700010000 + i}])

    # 2. Strong symbol 1HZ100V: 10 scalps (7 big wins running to ~2.0R, 3 losses)
    for i in range(10):
        cid = 600000 + i
        is_win = i < 7
        dna.record_entry(
            contract_id=cid,
            symbol="1HZ100V",
            direction="LONG",
            stake_usd=5.0,
            tp_usd=10.0,
            ticket_role="SCALP_DEMO",
            dna_context={"strategy": "m5_strength_scalp", "adx": 36.0, "indicator_score_pct": 82},
            trade_mode="scalp",
        )
        dna.finalize_closed_trades([{"contract_id": cid, "profit": 9.5 if is_win else -5.0, "buy_price": 5.0, "sell_time": 1700020000 + i}])

    # 3. Day-Trading losing records on R_50 must be 100% ignored by ScalpAutoLearner
    for i in range(12):
        cid = 700000 + i
        dna.record_entry(
            contract_id=cid,
            symbol="R_50",
            direction="LONG",
            stake_usd=10.0,
            tp_usd=20.0,
            ticket_role="SINGLE_TRAILING_STOP",
            dna_context={"strategy": "h4_breakout_retest", "adx": 20.0},
            trade_mode="day",
        )
        dna.finalize_closed_trades([{"contract_id": cid, "profit": -10.0, "buy_price": 10.0, "sell_time": 1700030000 + i}])

    summary = learner.refresh(dna.records)

    # Feature 1: R_75 auto-paused, 1HZ100V active, R_50 (day trades) ignored
    assert learner.is_symbol_paused("R_75")[0] is True
    assert learner.is_symbol_paused("1HZ100V")[0] is False
    assert "R_50" not in summary["symbol_rules"]

    # Feature 2: R_75 Strength Gate raised (ADX 28 -> 32, Score 70 -> 76)
    r75 = learner.get_symbol_overrides("R_75")
    assert r75["min_adx_strong"] == 32.0
    assert r75["min_scalp_score"] == 76

    # Feature 3: R_75 ratchet tightened (+1.05R -> +0.55R) on MFE reversals; 1HZ100V widened (+1.45R -> +1.00R)
    assert r75["ratchet_arm_r"] == 1.05
    assert r75["ratchet_lock_r"] == 0.55
    hz = learner.get_symbol_overrides("1HZ100V")
    assert hz["ratchet_arm_r"] == 1.45
    assert hz["ratchet_lock_r"] == 1.00

    # Manual owner unpause works cleanly
    learner.unpause_symbol("R_75")
    assert learner.is_symbol_paused("R_75")[0] is False


def test_day_leaderboard_never_includes_scalp_trades(tmp_path: Path, monkeypatch) -> None:
    import src.api.server as srv

    dna = TradeDNARecorder(store_path=tmp_path / "dna_lb.json")
    monkeypatch.setattr(srv.LEARNER, "dna_recorder", dna)
    monkeypatch.setattr(srv, "SCALP_CONTRACT_IDS", {990001})
    monkeypatch.setattr(
        srv,
        "_DERIV_TRADES_CACHE",
        {
            "ts": 9999999999.0,
            "data": {
                "closed_trades": [
                    {
                        "contract_id": 990001,
                        "symbol": "1HZ50V",
                        "shortcode": "MULTUP_1HZ50V_5_80",
                        "profit": 12.50,
                        "sell_time": 1700050000,
                        "trade_mode": "scalp",
                    }
                ]
            },
        },
    )
    dna.record_entry(
        contract_id=990001,
        symbol="1HZ50V",
        direction="LONG",
        stake_usd=5.0,
        tp_usd=10.0,
        ticket_role="SCALP_DEMO",
        trade_mode="scalp",
    )
    dna.finalize_closed_trades([{"contract_id": 990001, "profit": 12.50, "buy_price": 5.0, "sell_time": 1700050000}])

    day_lb = {r["symbol"]: r for r in srv._build_market_leaderboard()}
    scalp_lb = {r["symbol"]: r for r in srv._build_scalp_leaderboard()}

    # 1HZ50V scalp win MUST NOT appear in Day-Trading leaderboard
    assert day_lb["1HZ50V"]["total"] == 0
    assert day_lb["1HZ50V"]["net_pnl_usd"] == 0.0

    # 1HZ50V scalp win MUST appear in isolated Scalp leaderboard
    assert scalp_lb["1HZ50V"]["total"] == 1
    assert scalp_lb["1HZ50V"]["wins"] == 1
    assert scalp_lb["1HZ50V"]["net_pnl_usd"] == 12.50


def test_scalp_alist_promotion_requires_20_trades_and_auto_demotes_on_3_losses(tmp_path: Path, monkeypatch) -> None:
    import src.api.server as srv
    from src.learning.scalp_autolearn import ScalpAutoLearner

    dna = TradeDNARecorder(store_path=tmp_path / "dna_alist.json")
    sl = ScalpAutoLearner(store_path=tmp_path / "sl_alist.json", min_trades_per_symbol=10)
    monkeypatch.setattr(srv.LEARNER, "dna_recorder", dna)
    monkeypatch.setattr(srv, "SCALP_LEARNER", sl)

    # 1. Only 4 winning scalps must NOT promote (stricter than Day Trading's 4-trade fast-track)
    for i in range(4):
        cid = 410000 + i
        dna.record_entry(cid, "1HZ100V", "LONG", 5.0, 10.0, ticket_role="SCALP_DEMO", trade_mode="scalp")
        dna.finalize_closed_trades([{"contract_id": cid, "profit": 9.0, "buy_price": 5.0, "sell_time": 1700060000 + i}])
    ok4, r4 = srv.is_scalp_real_money_ready("1HZ100V")
    assert ok4 is False
    assert "4/20" in r4

    # 2. Reach 20 scalps (12W/8L -> PF = (12*9)/(8*5) = 2.70 >= 1.30, ending on win) -> PROMOTED
    for i in range(4, 20):
        cid = 410000 + i
        is_win = (i % 2 == 1)  # ends on i=19 (win), total 12W/8L
        dna.record_entry(cid, "1HZ100V", "LONG", 5.0, 10.0, ticket_role="SCALP_DEMO", trade_mode="scalp")
        dna.finalize_closed_trades([{"contract_id": cid, "profit": 9.0 if is_win else -5.0, "buy_price": 5.0, "sell_time": 1700060000 + i}])
    ok20, r20 = srv.is_scalp_real_money_ready("1HZ100V")
    assert ok20 is True
    assert "SCALP A-LIST READY" in r20

    # 3. 3 consecutive scalp losses immediately auto-demote back to Demo
    for i in range(20, 23):
        cid = 410000 + i
        dna.record_entry(cid, "1HZ100V", "LONG", 5.0, 10.0, ticket_role="SCALP_DEMO", trade_mode="scalp")
        dna.finalize_closed_trades([{"contract_id": cid, "profit": -5.0, "buy_price": 5.0, "sell_time": 1700060000 + i}])
    ok_cd, r_cd = srv.is_scalp_real_money_ready("1HZ100V")
    assert ok_cd is False
    assert "SCALP_COOLDOWN" in r_cd


def test_candlestick_confirmation_fx_strength_and_daily_scalp_cap() -> None:
    from types import SimpleNamespace
    from src.engine.candlesticks import has_price_action_confirmation
    from src.engine.fx_strength import check_fx_strength_alignment, compute_fx_currency_strength

    # 1. Candlestick confirmation (Marubozu, Engulfing, Pinbar vs weak Doji)
    prev_bear = Candle(epoch=100, open=102.0, high=102.5, low=99.8, close=100.0)
    bull_eng = Candle(epoch=400, open=99.9, high=103.2, low=99.8, close=103.0)
    ok_eng, name_eng = has_price_action_confirmation(prev_bear, bull_eng, Direction.LONG)
    assert ok_eng is True
    assert name_eng in ("BULLISH_MARUBOZU", "BULLISH_ENGULFING")

    hammer = Candle(epoch=700, open=100.2, high=100.5, low=96.0, close=100.4)
    ok_pin, name_pin = has_price_action_confirmation(prev_bear, hammer, Direction.LONG)
    assert ok_pin is True
    assert name_pin == "BULLISH_PINBAR"

    weak_doji = Candle(epoch=1000, open=100.0, high=101.0, low=99.0, close=100.1)
    ok_doji, _ = has_price_action_confirmation(prev_bear, weak_doji, Direction.LONG)
    assert ok_doji is False

    # 2. BabyPips MarketMilk FX Currency Strength Matrix (Strong USD vs Weak JPY)
    def _mk_sc(h4: str, h1: str, rsi: float):
        return SimpleNamespace(status=SimpleNamespace(warmed_up=True, h4_bias=h4, h1_bias=h1, m15_rsi=rsi))

    fake_scanners = {
        "frxEURUSD": _mk_sc("SHORT", "SHORT", 35.0),
        "frxGBPUSD": _mk_sc("SHORT", "SHORT", 38.0),
        "frxUSDJPY": _mk_sc("LONG", "LONG", 68.0),
        "frxEURJPY": _mk_sc("LONG", "LONG", 60.0),
    }
    fx_snap = compute_fx_currency_strength(fake_scanners)
    assert fx_snap["ready"] is True
    assert fx_snap["strongest"] == "USD"
    assert fx_snap["weakest"] == "JPY"
    assert check_fx_strength_alignment("frxUSDJPY", Direction.LONG, fx_snap)[0] is True
    assert check_fx_strength_alignment("frxUSDJPY", Direction.SHORT, fx_snap)[0] is False

    # 3. Anti-Overtrading: Daily Max 8 Scalps & Max 2 Concurrent Scalps
    cb = ScalpCircuitBreaker(cfg=ScalpConfig(enabled=True, symbols=SCALP_DEFAULT_SYMBOLS, max_total_open=2, max_daily_trades=8))
    now = 1700100000.0
    ok_cap, r_cap = cb.can_open("1HZ100V", [{"symbol": "R_50"}, {"symbol": "R_75"}], now, 1000.0)
    assert ok_cap is False
    assert "MAX_TOTAL_OPEN" in str(r_cap)
    for i in range(8):
        cb.record_trade_opened("1HZ100V", now + i * 2000)
    ok_daily, r_daily = cb.can_open("R_50", [], now + 20000, 1000.0)
    assert ok_daily is False
    assert "DAILY_TRADE_CAP" in str(r_daily)


def test_fx_scalp_correlation_guard_and_day_late_ratchet() -> None:
    from src.api.server import (
        _has_correlated_fx_scalp,
        compute_trailing_floor_r,
        evaluate_time_decay_harvest,
        should_close_failing_momentum,
    )

    # 1. FX Scalp USD-Correlation Guard blocks simultaneous EURUSD LONG + GBPUSD LONG
    open_eur_long = [{"symbol": "frxEURUSD", "contract_type": "MULTUP"}]
    blocked, reason = _has_correlated_fx_scalp("frxGBPUSD", "LONG", open_eur_long)
    assert blocked is True
    assert "USD_SHORT" in str(reason)

    # USDJPY SHORT is also USD_SHORT -> blocked while EURUSD LONG is open
    blocked_jpy, _ = _has_correlated_fx_scalp("frxUSDJPY", "SHORT", open_eur_long)
    assert blocked_jpy is True

    # Opposite USD direction (GBPUSD SHORT = USD_LONG) is NOT correlated -> allowed
    blocked_opp, _ = _has_correlated_fx_scalp("frxGBPUSD", "SHORT", open_eur_long)
    assert blocked_opp is False

    # Recent in-memory open (before Deriv portfolio cache refreshes) ALSO blocks simultaneous correlated entry
    blocked_recent, _ = _has_correlated_fx_scalp(
        "frxGBPUSD", "LONG", [], recent_opens={"frxEURUSD": ("LONG", 1000.0)}, now_ts=1005.0
    )
    assert blocked_recent is True

    # Pure synthetics are never blocked by FX correlation guard
    blocked_syn, _ = _has_correlated_fx_scalp("R_50", "LONG", open_eur_long)
    assert blocked_syn is False

    # 2. Day-Trading Late-Stage Ratchet lets swing-day trades breathe until +1.35R
    assert compute_trailing_floor_r(0.55, target_rr=2.0) is None
    assert compute_trailing_floor_r(1.10, target_rr=2.0) is None
    assert compute_trailing_floor_r(1.35, target_rr=2.0) == 0.85
    assert compute_trailing_floor_r(1.75, target_rr=2.0) == 1.45

    # 3. Ultra-Stale Harvester no longer chops 5h/8h/10h H4 swing-day winners
    assert evaluate_time_decay_harvest(5.2 * 3600, 0.55, 0.75) == (False, None, "")
    assert evaluate_time_decay_harvest(10.0 * 3600, 0.49, 0.60) == (False, None, "")
    assert evaluate_time_decay_harvest(25.0 * 3600, 0.85, 0.90)[0] is True
    assert evaluate_time_decay_harvest(37.0 * 3600, 0.30, 0.40)[0] is True

    # 4. Momentum Guard waits until +1.20R+ peak (no +0.20R crumb exits)
    bear_ind = {"total_votes": 5, "bear_votes": 4, "bull_votes": 1, "supertrend": "DOWN"}
    assert should_close_failing_momentum(0.45, 0.75, "LONG", bear_ind)[0] is False
    assert should_close_failing_momentum(0.85, 1.30, "LONG", bear_ind)[0] is True

    # 5. Option B Real-Money Scalp Pilot Breaker is isolated (R_50 & 1HZ50V, balance-scaled open cap, no daily cap, 2-loss 4h pause, early trail)
    from src.api.server import REAL_SCALP_BREAKER, REAL_SCALP_DEFAULT_PILOT_SYMBOLS, compute_real_scalp_max_open
    assert set(REAL_SCALP_DEFAULT_PILOT_SYMBOLS) == {"R_50", "1HZ50V"}
    assert compute_real_scalp_max_open(8.16) == 2
    assert compute_real_scalp_max_open(18.0) == 3
    assert compute_real_scalp_max_open(40.0) == 4
    assert REAL_SCALP_BREAKER.cfg.max_total_open == 2
    assert REAL_SCALP_BREAKER.cfg.max_daily_trades == 0
    assert REAL_SCALP_BREAKER.cfg.max_consecutive_losses_global == 2
    assert REAL_SCALP_BREAKER.cfg.streak_pause_sec == 14400.0
    assert compute_scalp_trailing_floor_r(0.55, early_trail=True) == 0.10
    assert compute_scalp_trailing_floor_r(0.90, early_trail=True) == 0.40
    assert compute_scalp_trailing_floor_r(0.55, early_trail=False) is None


def test_real_scalp_closed_history_tagging_and_scalp_kind(tmp_path: Path) -> None:
    """Real scalp contract IDs not in DNA recorder must still be tagged trade_mode='scalp' in closed history."""
    rec = TradeDNARecorder(store_path=tmp_path / "dna_real_hist.jsonl")
    # Demo synthetic scalp + Demo FX news scalp in DNA recorder
    rec.record_entry(
        contract_id=2001,
        symbol="R_50",
        direction="LONG",
        stake_usd=5.0,
        tp_usd=10.0,
        ticket_role="SCALP_DEMO",
        dna_context={"strategy": "m5_strength_scalp"},
        trade_mode="scalp",
    )
    rec.record_entry(
        contract_id=2002,
        symbol="frxEURUSD",
        direction="LONG",
        stake_usd=5.0,
        tp_usd=10.0,
        ticket_role="SCALP_NEWS_DEMO",
        dna_context={"strategy": "fundamental_news_scalp"},
        trade_mode="scalp",
    )
    # Real scalp contract IDs live ONLY in REAL_SCALP_CONTRACT_IDS (never in Demo DNA)
    real_scalp_ids = {9001, 9002}
    closed = [
        {"contract_id": 9001, "symbol": "R_50", "profit": 1.25, "buy_price": 1.0},
        {"contract_id": 9002, "symbol": "frxEURUSD", "profit": 0.90, "buy_price": 1.0},
        {"contract_id": 9003, "symbol": "R_50", "profit": 2.00, "buy_price": 1.0},  # Real Day trade
        {"contract_id": 2001, "symbol": "R_50", "profit": 5.00, "buy_price": 5.0},
        {"contract_id": 2002, "symbol": "frxEURUSD", "profit": 4.00, "buy_price": 5.0},
    ]
    enriched = rec.enrich_closed_trades(
        closed,
        scalp_contract_ids={2001, 2002},
        real_scalp_contract_ids=real_scalp_ids,
    )
    by_cid = {int(t["contract_id"]): t for t in enriched}
    assert by_cid[9001]["trade_mode"] == "scalp"
    assert by_cid[9001]["scalp_kind"] == "synthetic"
    assert by_cid[9002]["trade_mode"] == "scalp"
    assert by_cid[9002]["scalp_kind"] == "fx_tech"
    assert by_cid[9003]["trade_mode"] == "day"
    assert by_cid[9003]["scalp_kind"] is None
    assert by_cid[2001]["trade_mode"] == "scalp"
    assert by_cid[2001]["scalp_kind"] == "synthetic"
    assert by_cid[2002]["trade_mode"] == "scalp"
    assert by_cid[2002]["scalp_kind"] == "fx_news"


def test_always_on_fx_scalp_session_and_promotion_logic(monkeypatch, tmp_path: Path) -> None:
    """Always-On FX Technical Scalper respects London/NY sessions and follows 20-trade Scalp A-List promotion."""
    from datetime import datetime, timezone
    from src.engine.scalping import SCALP_FX_SYMBOLS, is_fx_scalp_session_open
    import src.api.server as srv

    # Wednesday 08:30 UTC (London) -> OPEN
    assert is_fx_scalp_session_open(int(datetime(2027, 1, 6, 8, 30, tzinfo=timezone.utc).timestamp())) is True
    # Wednesday 14:15 UTC (London-NY overlap) -> OPEN
    assert is_fx_scalp_session_open(int(datetime(2027, 1, 6, 14, 15, tzinfo=timezone.utc).timestamp())) is True
    # Wednesday 21:00 UTC (Late NY / Asian rollover) -> CLOSED
    assert is_fx_scalp_session_open(int(datetime(2027, 1, 6, 21, 0, tzinfo=timezone.utc).timestamp())) is False
    # Saturday 10:00 UTC -> CLOSED
    assert is_fx_scalp_session_open(int(datetime(2027, 1, 9, 10, 0, tzinfo=timezone.utc).timestamp())) is False
    assert "frxEURUSD" in SCALP_FX_SYMBOLS

    # Promotion logic: News scalps do NOT count toward always-on technical promotion; 20 winning fx_tech scalps DO
    dna = TradeDNARecorder(store_path=tmp_path / "dna_fx_promo.jsonl")
    monkeypatch.setattr(srv.LEARNER, "dna_recorder", dna)
    monkeypatch.setattr(srv.SCALP_LEARNER, "is_symbol_paused", lambda _s: (False, None))

    # 20 News scalps should NOT promote frxEURUSD for always-on technical Real scalping
    for i in range(20):
        cid = 5000 + i
        dna.record_entry(
            contract_id=cid,
            symbol="frxEURUSD",
            direction="LONG",
            stake_usd=5.0,
            tp_usd=10.0,
            ticket_role="SCALP_NEWS_DEMO",
            dna_context={"strategy": "fundamental_news_scalp"},
            trade_mode="scalp",
        )
        dna.records[str(cid)]["closed"] = True
        dna.records[str(cid)]["pnl_usd"] = 6.0
        dna.records[str(cid)]["won"] = True
        dna.records[str(cid)]["closed_epoch"] = 1700000000 + i * 600
    ready_news, _ = srv.is_scalp_real_money_ready("frxEURUSD")
    assert ready_news is False

    # 20 Technical FX scalps with PF >= 1.30 DO promote frxEURUSD
    for i in range(20):
        cid = 6000 + i
        dna.record_entry(
            contract_id=cid,
            symbol="frxEURUSD",
            direction="LONG",
            stake_usd=5.0,
            tp_usd=8.0,
            ticket_role="SCALP_DEMO",
            dna_context={"strategy": "m5_fx_tech_scalp"},
            trade_mode="scalp",
        )
        dna.records[str(cid)]["closed"] = True
        dna.records[str(cid)]["pnl_usd"] = 5.0 if i % 4 != 0 else -3.0
        dna.records[str(cid)]["won"] = i % 4 != 0
        dna.records[str(cid)]["closed_epoch"] = 1700100000 + i * 600
    ready_tech, reason_tech = srv.is_scalp_real_money_ready("frxEURUSD")
    assert ready_tech is True, reason_tech


def test_real_cross_bot_one_trade_per_market_guard() -> None:
    """Option 1: Never allow both Day and Scalp to hold open Real trades on the same symbol."""
    import src.api.server as srv

    open_real_day = [{"contract_id": 77001, "symbol": "R_50"}]
    # Same symbol (R_50) is blocked for the other bot
    blocked, reason = srv.has_open_real_symbol_exposure("R_50", open_real_day)
    assert blocked is True
    assert "REAL_CROSS_BOT_SYMBOL_LOCK" in str(reason)

    # Different symbol (1HZ50V) is allowed (does not throttle growth across other markets)
    allowed_other, _ = srv.has_open_real_symbol_exposure("1HZ50V", open_real_day)
    assert allowed_other is False

    # In-memory recent open also blocks simultaneous cache-race double-entry within 180s
    blocked_recent, _ = srv.has_open_real_symbol_exposure(
        "R_50", [], recent_opens={"R_50": ("day", 1000.0)}, now_ts=1045.0
    )
    assert blocked_recent is True
    # After 180s window expires and trade is closed, allowed again
    expired_recent, _ = srv.has_open_real_symbol_exposure(
        "R_50", [], recent_opens={"R_50": ("day", 1000.0)}, now_ts=1200.0
    )
    assert expired_recent is False


def test_strict_h4_h1_and_indicator_alignment_gate_for_day_and_scalp() -> None:
    """Both Day Trading and Scalping require H4 + H1 + Indicator confluence (symmetric BUY/SELL)."""
    from src.config import load_config
    from src.live.scanner import LiveLSFScanner

    sc = LiveLSFScanner(load_config(), symbol="R_50", strategy="h4_breakout_retest")
    sc.get_indicator_summary = lambda: {  # type: ignore[method-assign]
        "verdict": "STRONG BUY",
        "bull_votes": 4,
        "bear_votes": 1,
        "total_votes": 5,
        "rsi": 58.0,
        "signals": [],
    }

    # Partial HTF alignment (H4=NEUTRAL + H1=LONG or H4=LONG + H1=NEUTRAL) must be blocked
    sc._ctx_h4_dir = lambda: "NEUTRAL"  # type: ignore[method-assign]
    sc._ctx_h1_dir = lambda: "LONG"  # type: ignore[method-assign]
    res_h4_flat = sc.evaluate_indicator_confluence("LONG")
    assert res_h4_flat["allow_trade"] is False
    assert "LONG_NEEDS_HTF_BULLISH" in str(res_h4_flat["block_reason"])

    sc._ctx_h4_dir = lambda: "LONG"  # type: ignore[method-assign]
    sc._ctx_h1_dir = lambda: "NEUTRAL"  # type: ignore[method-assign]
    res_h1_flat = sc.evaluate_indicator_confluence("LONG")
    assert res_h1_flat["allow_trade"] is False
    assert "LONG_NEEDS_HTF_BULLISH" in str(res_h1_flat["block_reason"])

    # Full alignment: H4=LONG + H1=LONG + indicators STRONG BUY -> allowed
    sc._ctx_h4_dir = lambda: "LONG"  # type: ignore[method-assign]
    sc._ctx_h1_dir = lambda: "LONG"  # type: ignore[method-assign]
    res_long_ok = sc.evaluate_indicator_confluence("LONG")
    assert res_long_ok["allow_trade"] is True

    # Symmetric SHORT: H4=SHORT + H1=NEUTRAL -> blocked; H4=SHORT + H1=SHORT + SELL indicators -> allowed
    sc.get_indicator_summary = lambda: {  # type: ignore[method-assign]
        "verdict": "STRONG SELL",
        "bull_votes": 1,
        "bear_votes": 4,
        "total_votes": 5,
        "rsi": 42.0,
        "signals": [],
    }
    sc._ctx_h4_dir = lambda: "SHORT"  # type: ignore[method-assign]
    sc._ctx_h1_dir = lambda: "NEUTRAL"  # type: ignore[method-assign]
    res_short_partial = sc.evaluate_indicator_confluence("SHORT")
    assert res_short_partial["allow_trade"] is False
    assert "SHORT_NEEDS_HTF_BEARISH" in str(res_short_partial["block_reason"])

    sc._ctx_h1_dir = lambda: "SHORT"  # type: ignore[method-assign]
    res_short_ok = sc.evaluate_indicator_confluence("SHORT")
    assert res_short_ok["allow_trade"] is True

    # Hybrid Scalping mode: allows H4=NEUTRAL when H1 + Indicators align & RSI <= 75 (still blocks Day Trading)
    sc.get_indicator_summary = lambda: {  # type: ignore[method-assign]
        "verdict": "STRONG BUY",
        "bull_votes": 4,
        "bear_votes": 1,
        "total_votes": 5,
        "rsi": 72.5,
        "signals": [],
    }
    sc._ctx_h4_dir = lambda: "NEUTRAL"  # type: ignore[method-assign]
    sc._ctx_h1_dir = lambda: "LONG"  # type: ignore[method-assign]
    assert sc.evaluate_indicator_confluence("LONG")["allow_trade"] is False  # Day Trading stays strict
    assert (
        sc.evaluate_indicator_confluence(
            "LONG", ignore_mean_reversion_bypass=True, allow_h4_neutral=True, rsi_overbought=75.0, rsi_oversold=25.0
        )["allow_trade"]
        is True
    )
    # Hybrid Scalping STILL blocks when H4 opposes (H4=SHORT vs LONG)
    sc._ctx_h4_dir = lambda: "SHORT"  # type: ignore[method-assign]
    res_scalp_oppose = sc.evaluate_indicator_confluence(
        "LONG", ignore_mean_reversion_bypass=True, allow_h4_neutral=True, rsi_overbought=75.0, rsi_oversold=25.0
    )
    assert res_scalp_oppose["allow_trade"] is False
    assert "LONG_HTF_CONFLICT" in str(res_scalp_oppose["block_reason"])

    # Scalp bypass guard: even on a mean-reversion day symbol (e.g. R_10), scalping enforces H4-not-opposed + H1 gate
    sc_mr = LiveLSFScanner(load_config(), symbol="R_10", strategy="mt5_mean_reversion")
    sc_mr._ctx_h4_dir = lambda: "SHORT"  # type: ignore[method-assign]
    sc_mr._ctx_h1_dir = lambda: "LONG"  # type: ignore[method-assign]
    assert (
        sc_mr.evaluate_indicator_confluence(
            "LONG", ignore_mean_reversion_bypass=True, allow_h4_neutral=True, rsi_overbought=75.0, rsi_oversold=25.0
        )["allow_trade"]
        is False
    )


def test_scalp_handler_blocks_synthetic_when_h4_h1_not_aligned(monkeypatch) -> None:
    """Synthetic scalps (e.g. R_50) must be blocked by _handle_scalp_signal_async when H4 opposes."""
    import asyncio
    import src.api.server as srv
    from src.config import load_config
    from src.live.scanner import LiveLSFScanner
    from src.models import Direction, TradeSignal

    sc = LiveLSFScanner(load_config(), symbol="R_50", strategy="h4_breakout_retest")
    sc._ctx_h4_dir = lambda: "SHORT"  # type: ignore[method-assign]
    sc._ctx_h1_dir = lambda: "LONG"  # type: ignore[method-assign]
    sc.get_indicator_summary = lambda: {  # type: ignore[method-assign]
        "verdict": "STRONG BUY",
        "bull_votes": 4,
        "bear_votes": 1,
        "total_votes": 5,
        "rsi": 55.0,
        "signals": [],
    }

    monkeypatch.setitem(srv.SCANNERS, "R_50", sc)
    monkeypatch.setattr(srv.STATE, "emergency_stop", False)
    monkeypatch.setattr(srv.STATE, "scalping_enabled", True)
    monkeypatch.setattr(srv.SCALP_LEARNER, "is_symbol_paused", lambda _s: (False, None))

    called = {"exec": False}

    def _fail_if_called():
        called["exec"] = True
        raise AssertionError("Should not reach Deriv execution when H4+H1+Indicator gate blocks")

    monkeypatch.setattr(srv, "_get_owner_deriv_client", _fail_if_called)

    sig = TradeSignal(
        symbol="R_50",
        direction=Direction.LONG,
        entry_price=200.0,
        stop_loss=198.0,
        tp1=202.0,
        tp2=204.0,
        confluence_score=80,
        reason="test scalp",
        timestamp=1700000000,
        metadata={"strategy": "m5_strength_scalp", "h1_bias": "LONG", "strength_score": 82, "m15_adx": 34.0},
    )
    asyncio.run(srv._handle_scalp_signal_async(sig))
    assert called["exec"] is False










