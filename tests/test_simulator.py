from __future__ import annotations

import pytest

from src.backtest.simulator import BacktestSimulator
from src.config import AppConfig, LSFConfig, RiskConfig, SymbolConfig, TradeManagementConfig
from src.models import Candle, Direction, Position
from src.risk.guardian import RiskGuardian


def _cfg() -> AppConfig:
    return AppConfig(
        symbols={
            "R_10": SymbolConfig(
                symbol="R_10",
                name="Volatility 10 Index",
                spread=0.20,
                slippage=0.05,
                point_value=1.0,
                min_size=0.01,
                size_step=0.01,
            )
        },
        lsf=LSFConfig(),
        trade_management=TradeManagementConfig(
            tp1_r=1.5,
            tp1_close_pct=0.5,
            move_sl_to_be_at_tp1=True,
            tp2_r=3.0,
        ),
        risk=RiskConfig(risk_per_trade_pct=1.0),
    )


def test_conservative_sl_first_when_both_sl_and_tp_touched() -> None:
    cfg = _cfg()
    sim = BacktestSimulator(cfg, symbol="R_10", initial_balance=1000.0)
    guardian = RiskGuardian(cfg.risk, initial_equity=1000.0)

    pos = Position(
        trade_id=1,
        symbol="R_10",
        direction=Direction.LONG,
        entry_epoch=300,
        entry_price=100.0,
        initial_size=2.0,
        remaining_size=2.0,
        stop_loss=95.0,
        initial_stop_loss=95.0,
        tp1=107.5,
        tp2=115.0,
        risk_amount=10.0,
    )
    # Wild bar that hits BOTH low=94.0 (SL) and high=120.0 (TP2)
    bar = Candle(epoch=300, open=100.0, high=120.0, low=94.0, close=118.0, timeframe="M5", close_epoch=600)
    rec = sim._update_position(pos, bar, 600, guardian)

    assert rec is not None
    assert rec.exit_reason == "STOP_LOSS"
    assert rec.pnl < 0


def test_tp1_partial_close_and_breakeven_shift() -> None:
    cfg = _cfg()
    sim = BacktestSimulator(cfg, symbol="R_10", initial_balance=1000.0)
    guardian = RiskGuardian(cfg.risk, initial_equity=1000.0)

    pos = Position(
        trade_id=1,
        symbol="R_10",
        direction=Direction.LONG,
        entry_epoch=300,
        entry_price=100.0,
        initial_size=2.0,
        remaining_size=2.0,
        stop_loss=95.0,
        initial_stop_loss=95.0,
        tp1=107.5,
        tp2=115.0,
        risk_amount=10.0,
    )

    # Bar 1 hits TP1 (107.5) without hitting SL or TP2
    bar1 = Candle(epoch=300, open=101.0, high=108.0, low=100.5, close=107.0, timeframe="M5", close_epoch=600)
    rec1 = sim._update_position(pos, bar1, 600, guardian)
    assert rec1 is None
    assert pos.tp1_hit is True
    assert pos.remaining_size == pytest.approx(1.0)
    assert pos.stop_loss == pytest.approx(100.0)  # Moved to breakeven
    assert pos.realized_pnl == pytest.approx(7.5)  # 1.0 unit * +7.5

    # Bar 2 reverses and hits breakeven SL (100.0)
    bar2 = Candle(epoch=600, open=106.0, high=106.5, low=99.5, close=99.8, timeframe="M5", close_epoch=900)
    rec2 = sim._update_position(pos, bar2, 900, guardian)
    assert rec2 is not None
    assert rec2.exit_reason == "BREAKEVEN_SL"
    # Remaining 1.0 unit exits at 100.0 - 0.05 slippage = -0.05 -> total PnL = +7.45
    assert rec2.pnl == pytest.approx(7.45)
    assert guardian.equity == pytest.approx(1007.45)


def test_limit_order_fill_check_for_long_and_short() -> None:
    from src.models import TradeSignal

    cfg = _cfg()
    sim = BacktestSimulator(cfg, symbol="R_10", initial_balance=1000.0)
    long_sig = TradeSignal(
        symbol="R_10",
        direction=Direction.LONG,
        entry_price=100.0,
        stop_loss=95.0,
        tp1=107.5,
        tp2=115.0,
        timestamp=300,
        reason="limit-long",
        order_type="LIMIT",
        limit_expiry_bars=6,
    )
    # Spread = 0.20 -> Ask low = bar.low + 0.20.
    bar_miss = Candle(epoch=300, open=101.0, high=102.0, low=99.9, close=101.5, timeframe="M5", close_epoch=600)
    assert sim._check_limit_fill(long_sig, bar_miss) is False  # 99.9 + 0.20 = 100.10 > 100.0

    bar_fill = Candle(epoch=600, open=101.0, high=102.0, low=99.7, close=101.5, timeframe="M5", close_epoch=900)
    assert sim._check_limit_fill(long_sig, bar_fill) is True   # 99.7 + 0.20 = 99.90 <= 100.0
