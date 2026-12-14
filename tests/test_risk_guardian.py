from __future__ import annotations

import pytest

from src.config import RiskConfig, SymbolConfig
from src.models import Direction, Position, TradeSignal
from src.risk.guardian import RiskGuardian


def _sym() -> SymbolConfig:
    return SymbolConfig(
        symbol="R_10",
        name="Volatility 10 Index",
        spread=0.35,
        slippage=0.05,
        point_value=1.0,
        min_size=0.01,
        size_step=0.01,
    )


def _sig(entry: float = 100.0, sl: float = 95.0, tp1: float = 107.5, tp2: float = 115.0) -> TradeSignal:
    return TradeSignal(
        symbol="R_10",
        direction=Direction.LONG,
        entry_price=entry,
        stop_loss=sl,
        tp1=tp1,
        tp2=tp2,
        timestamp=1_700_000_000,
        reason="test",
    )


def test_guardian_position_sizing_never_exceeds_risk_pct() -> None:
    g = RiskGuardian(RiskConfig(risk_per_trade_pct=1.0), initial_equity=1000.0)
    dec = g.evaluate(_sig(), _sym(), open_positions=[])
    assert dec.approved is True
    # Risk cap = $10.00; effective SL dist = 5.0 + 0.35 + 2*0.05 = 5.45 -> raw size = 1.8348 -> floored = 1.83
    assert dec.position_size == pytest.approx(1.83)
    assert dec.risk_amount <= 10.0 + 1e-9


def test_guardian_duplicate_symbol_guard() -> None:
    g = RiskGuardian(RiskConfig(max_open_trades_per_symbol=1), initial_equity=1000.0)
    existing = Position(
        trade_id=1,
        symbol="R_10",
        direction=Direction.LONG,
        entry_epoch=1_700_000_000,
        entry_price=100.0,
        initial_size=1.0,
        remaining_size=1.0,
        stop_loss=95.0,
        initial_stop_loss=95.0,
        tp1=107.5,
        tp2=115.0,
        risk_amount=5.0,
    )
    dec = g.evaluate(_sig(), _sym(), open_positions=[existing])
    assert dec.approved is False
    assert "MAX_OPEN_PER_SYMBOL" in (dec.rejection_reason or "")


def test_guardian_daily_loss_lock_and_utc_reset() -> None:
    g = RiskGuardian(RiskConfig(daily_loss_lock_pct=3.0), initial_equity=1000.0)
    day1 = 1_700_000_000  # 2023-11-14 UTC
    g.on_timestamp(day1)
    g.update_equity(969.0)  # -3.1% loss -> locks day 1
    assert g.daily_locked is True

    dec = g.evaluate(_sig(), _sym(), open_positions=[], current_epoch=day1 + 600)
    assert dec.approved is False
    assert "DAILY_LOSS_LOCK" in (dec.rejection_reason or "")

    # Next UTC day -> lock clears automatically
    day2 = day1 + 86400
    dec2 = g.evaluate(_sig(), _sym(), open_positions=[], current_epoch=day2)
    assert dec2.approved is True
    assert g.daily_locked is False


def test_guardian_max_drawdown_kill_switch_is_permanent() -> None:
    g = RiskGuardian(RiskConfig(max_drawdown_kill_pct=10.0), initial_equity=1000.0)
    g.on_timestamp(1_700_000_000)
    g.update_equity(895.0)  # -10.5% drawdown
    assert g.max_dd_killed is True

    # Even on a new UTC day, max DD kill-switch stays active
    dec = g.evaluate(_sig(), _sym(), open_positions=[], current_epoch=1_700_000_000 + 86400)
    assert dec.approved is False
    assert "MAX_DRAWDOWN_KILL_SWITCH" in (dec.rejection_reason or "")


def test_guardian_rejects_low_rr_and_emergency_stop() -> None:
    g = RiskGuardian(RiskConfig(min_rr_ratio=2.0), initial_equity=1000.0)
    # R:R = 1.0 (< 2.0)
    dec = g.evaluate(_sig(entry=100.0, sl=95.0, tp1=102.5, tp2=105.0), _sym(), open_positions=[])
    assert dec.approved is False
    assert "RR_BELOW_MINIMUM" in (dec.rejection_reason or "")

    g.trigger_emergency_stop()
    dec2 = g.evaluate(_sig(), _sym(), open_positions=[])
    assert dec2.approved is False
    assert dec2.rejection_reason == "EMERGENCY_STOP_ACTIVE"
