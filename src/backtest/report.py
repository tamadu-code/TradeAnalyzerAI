from __future__ import annotations

import csv
import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from src.backtest.metrics import PerformanceMetrics, compute_metrics
from src.backtest.simulator import BacktestResult


def generate_report(
    result: BacktestResult,
    output_dir: str | Path = "reports",
    run_label: str | None = None,
) -> tuple[Path, PerformanceMetrics]:
    """Export `summary.md`, `metrics.json`, `trades.csv`, and `equity_curve.png`."""
    metrics = compute_metrics(result)
    ts = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    folder_name = run_label or f"{result.symbol}_{ts}"
    run_dir = Path(output_dir) / folder_name
    run_dir.mkdir(parents=True, exist_ok=True)

    _write_trades_csv(result, run_dir / "trades.csv")
    _write_metrics_json(metrics, result, run_dir / "metrics.json")
    _plot_equity_curve(result, run_dir / "equity_curve.png")
    _write_summary_md(metrics, result, run_dir / "summary.md")

    return run_dir, metrics


def _fmt_utc(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _write_trades_csv(result: BacktestResult, path: Path) -> None:
    fields = [
        "trade_id",
        "symbol",
        "direction",
        "entry_utc",
        "exit_utc",
        "entry_price",
        "exit_price",
        "initial_size",
        "stop_loss",
        "tp1",
        "tp2",
        "tp1_hit",
        "exit_reason",
        "pnl",
        "r_multiple",
        "equity_after",
        "signal_reason",
    ]
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for t in result.trades:
            writer.writerow(
                {
                    "trade_id": t.trade_id,
                    "symbol": t.symbol,
                    "direction": t.direction.value,
                    "entry_utc": _fmt_utc(t.entry_epoch),
                    "exit_utc": _fmt_utc(t.exit_epoch),
                    "entry_price": f"{t.entry_price:.6f}",
                    "exit_price": f"{t.exit_price:.6f}",
                    "initial_size": f"{t.initial_size:.4f}",
                    "stop_loss": f"{t.stop_loss:.6f}",
                    "tp1": f"{t.tp1:.6f}",
                    "tp2": f"{t.tp2:.6f}",
                    "tp1_hit": t.tp1_hit,
                    "exit_reason": t.exit_reason,
                    "pnl": f"{t.pnl:.2f}",
                    "r_multiple": f"{t.r_multiple:.3f}",
                    "equity_after": f"{t.equity_after:.2f}",
                    "signal_reason": t.signal_reason,
                }
            )


def _write_metrics_json(
    metrics: PerformanceMetrics, result: BacktestResult, path: Path
) -> None:
    payload = asdict(metrics)
    payload["start_utc"] = _fmt_utc(result.start_epoch)
    payload["end_utc"] = _fmt_utc(result.end_epoch)
    payload["total_m5_bars"] = result.total_m5_bars
    payload["limit_orders_expired"] = result.limit_orders_expired
    payload["rejection_counts"] = result.rejection_counts
    # Downsample equity curve to <= 300 points for crisp, lightweight web UI charts
    eq = result.equity_curve
    if len(eq) > 300:
        step = max(1, len(eq) // 300)
        eq_sampled = eq[::step]
        if eq_sampled[-1] != eq[-1]:
            eq_sampled.append(eq[-1])
    else:
        eq_sampled = eq
    payload["equity_curve"] = [{"epoch": ep, "equity": round(val, 2)} for ep, val in eq_sampled]
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


def _plot_equity_curve(result: BacktestResult, path: Path) -> None:
    if not result.equity_curve:
        return

    times = [
        datetime.fromtimestamp(ep, tz=timezone.utc) for ep, _ in result.equity_curve
    ]
    equities = [eq for _, eq in result.equity_curve]

    peaks = []
    dds = []
    p = result.initial_balance
    for eq in equities:
        p = max(p, eq)
        peaks.append(p)
        dds.append(-((p - eq) / p * 100.0) if p > 0 else 0.0)

    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(11, 6.5), sharex=True, gridspec_kw={"height_ratios": [3, 1]}
    )
    ax1.plot(times, equities, color="#1f77b4", linewidth=1.6, label="Equity")
    ax1.axhline(result.initial_balance, color="#888888", linestyle="--", linewidth=0.9)
    ax1.set_title(f"{result.symbol} — L.S.F. Stage 1 Backtest Equity Curve")
    ax1.set_ylabel("Equity ($)")
    ax1.grid(True, alpha=0.3)
    ax1.legend(loc="upper left")

    ax2.fill_between(times, dds, 0, color="#d62728", alpha=0.35)
    ax2.set_ylabel("Drawdown (%)")
    ax2.set_xlabel("UTC Date")
    ax2.grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def _write_summary_md(
    m: PerformanceMetrics, result: BacktestResult, path: Path
) -> None:
    pf_str = "∞" if m.profit_factor == float("inf") else f"{m.profit_factor:.2f}"
    lines = [
        f"# Stage 1 Backtest Summary — {m.symbol}",
        "",
        f"- **Period (UTC):** `{_fmt_utc(result.start_epoch)}` → `{_fmt_utc(result.end_epoch)}`",
        f"- **M5 Bars Replayed:** `{result.total_m5_bars:,}`",
        f"- **Signals Generated / Rejected by Risk Guardian:** `{m.signals_generated}` / `{m.signals_rejected}`",
        f"- **Max Drawdown Kill-Switch Triggered:** `{m.max_dd_killed}`",
        "",
        "## Key Performance Metrics",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Initial Balance | \\${m.initial_balance:,.2f} |",
        f"| Final Equity | \\${m.final_equity:,.2f} |",
        f"| Net PnL | \\${m.net_pnl:+,.2f} ({m.total_return_pct:+.2f}%) |",
        f"| Total Trades | {m.total_trades} ({m.trades_per_day:.2f} / day) |",
        f"| Win / Loss / Breakeven | {m.wins} / {m.losses} / {m.breakevens} |",
        f"| Win Rate | {m.win_rate_pct:.2f}% |",
        f"| Profit Factor | {pf_str} |",
        f"| Expectancy (R) | {m.expectancy_r:+.3f}R |",
        f"| Avg Win / Avg Loss (R) | {m.avg_win_r:+.2f}R / {m.avg_loss_r:+.2f}R |",
        f"| Max Drawdown | {m.max_drawdown_pct:.2f}% |",
        f"| Sharpe / Sortino | {m.sharpe_ratio:.2f} / {m.sortino_ratio:.2f} |",
        f"| Max Consecutive Wins / Losses | {m.max_consecutive_wins} / {m.max_consecutive_losses} |",
        f"| Long Trades (Win Rate) | {m.long_trades} ({m.long_win_rate_pct:.1f}%) |",
        f"| Short Trades (Win Rate) | {m.short_trades} ({m.short_win_rate_pct:.1f}%) |",
        "",
    ]

    if result.rejection_counts:
        lines.extend(["## Risk Guardian Rejections", "", "| Reason | Count |", "|---|---|"])
        for reason, cnt in sorted(result.rejection_counts.items()):
            lines.append(f"| `{reason}` | {cnt} |")
        lines.append("")

    if m.monthly_pnl:
        lines.extend(["## Monthly PnL Breakdown (UTC)", "", "| Month | PnL |", "|---|---|"])
        for ym, pnl in m.monthly_pnl.items():
            lines.append(f"| {ym} | \\${pnl:+,.2f} |")
        lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")
