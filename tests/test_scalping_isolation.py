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
