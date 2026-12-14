from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np

from src.backtest.simulator import BacktestResult
from src.models import Direction


@dataclass
class PerformanceMetrics:
    symbol: str
    initial_balance: float
    final_equity: float
    net_pnl: float
    total_return_pct: float
    total_trades: int
    wins: int
    losses: int
    breakevens: int
    win_rate_pct: float
    profit_factor: float
    expectancy_r: float
    avg_win_r: float
    avg_loss_r: float
    max_drawdown_pct: float
    sharpe_ratio: float
    sortino_ratio: float
    max_consecutive_wins: int
    max_consecutive_losses: int
    trades_per_day: float
    long_trades: int
    long_win_rate_pct: float
    short_trades: int
    short_win_rate_pct: float
    signals_generated: int
    signals_rejected: int
    max_dd_killed: bool
    monthly_pnl: dict[str, float] = field(default_factory=dict)


def compute_metrics(result: BacktestResult) -> PerformanceMetrics:
    trades = result.trades
    total_trades = len(trades)
    net_pnl = result.final_equity - result.initial_balance
    total_return_pct = (
        (net_pnl / result.initial_balance) * 100.0 if result.initial_balance > 0 else 0.0
    )

    wins = [t for t in trades if t.pnl > 1e-9]
    losses = [t for t in trades if t.pnl < -1e-9]
    breakevens = [t for t in trades if abs(t.pnl) <= 1e-9]

    win_rate = (len(wins) / total_trades * 100.0) if total_trades > 0 else 0.0

    gross_profit = sum(t.pnl for t in wins)
    gross_loss = abs(sum(t.pnl for t in losses))
    if gross_loss > 0:
        profit_factor = gross_profit / gross_loss
    elif gross_profit > 0:
        profit_factor = float("inf")
    else:
        profit_factor = 0.0

    r_vals = [t.r_multiple for t in trades]
    expectancy_r = float(np.mean(r_vals)) if r_vals else 0.0
    avg_win_r = float(np.mean([t.r_multiple for t in wins])) if wins else 0.0
    avg_loss_r = float(np.mean([t.r_multiple for t in losses])) if losses else 0.0

    # Peak-to-trough max drawdown from equity curve
    peak = result.initial_balance
    max_dd_pct = 0.0
    for _, eq in result.equity_curve:
        if eq > peak:
            peak = eq
        if peak > 0:
            dd = (peak - eq) / peak * 100.0
            if dd > max_dd_pct:
                max_dd_pct = dd

    # Streaks
    max_consec_wins = 0
    max_consec_losses = 0
    cur_w = 0
    cur_l = 0
    for t in trades:
        if t.pnl > 1e-9:
            cur_w += 1
            cur_l = 0
            max_consec_wins = max(max_consec_wins, cur_w)
        elif t.pnl < -1e-9:
            cur_l += 1
            cur_w = 0
            max_consec_losses = max(max_consec_losses, cur_l)
        else:
            cur_w = 0
            cur_l = 0

    # Trade-level Sharpe & Sortino (annualized using observed trades/year)
    span_days = max((result.end_epoch - result.start_epoch) / 86400.0, 1.0)
    trades_per_day = total_trades / span_days
    trades_per_year = max(trades_per_day * 365.0, 1.0)

    if total_trades >= 2:
        returns = np.array(r_vals, dtype=float)
        mean_r = float(np.mean(returns))
        std_r = float(np.std(returns, ddof=1))
        sharpe = (mean_r / std_r) * math.sqrt(trades_per_year) if std_r > 1e-12 else 0.0

        downside = returns[returns < 0.0]
        down_std = float(np.std(downside, ddof=1)) if len(downside) >= 2 else 0.0
        sortino = (mean_r / down_std) * math.sqrt(trades_per_year) if down_std > 1e-12 else 0.0
    else:
        sharpe = 0.0
        sortino = 0.0

    # Long vs Short breakdown
    longs = [t for t in trades if t.direction == Direction.LONG]
    shorts = [t for t in trades if t.direction == Direction.SHORT]
    long_wr = (sum(1 for t in longs if t.pnl > 1e-9) / len(longs) * 100.0) if longs else 0.0
    short_wr = (sum(1 for t in shorts if t.pnl > 1e-9) / len(shorts) * 100.0) if shorts else 0.0

    # Monthly PnL breakdown (UTC YYYY-MM)
    monthly: dict[str, float] = {}
    for t in trades:
        ym = datetime.fromtimestamp(t.exit_epoch, tz=timezone.utc).strftime("%Y-%m")
        monthly[ym] = monthly.get(ym, 0.0) + t.pnl

    return PerformanceMetrics(
        symbol=result.symbol,
        initial_balance=result.initial_balance,
        final_equity=result.final_equity,
        net_pnl=net_pnl,
        total_return_pct=total_return_pct,
        total_trades=total_trades,
        wins=len(wins),
        losses=len(losses),
        breakevens=len(breakevens),
        win_rate_pct=win_rate,
        profit_factor=profit_factor,
        expectancy_r=expectancy_r,
        avg_win_r=avg_win_r,
        avg_loss_r=avg_loss_r,
        max_drawdown_pct=max_dd_pct,
        sharpe_ratio=sharpe,
        sortino_ratio=sortino,
        max_consecutive_wins=max_consec_wins,
        max_consecutive_losses=max_consec_losses,
        trades_per_day=trades_per_day,
        long_trades=len(longs),
        long_win_rate_pct=long_wr,
        short_trades=len(shorts),
        short_win_rate_pct=short_wr,
        signals_generated=result.signals_generated,
        signals_rejected=result.signals_rejected,
        max_dd_killed=result.max_dd_killed,
        monthly_pnl=dict(sorted(monthly.items())),
    )
