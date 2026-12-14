from __future__ import annotations

import argparse
import sys
from pathlib import Path

from src.backtest.optimizer import run_walk_forward_sweep
from src.backtest.report import generate_report
from src.backtest.simulator import BacktestSimulator
from src.config import load_config
from src.data.deriv_client import fetch_candles_sync
from src.data.storage import (
    DEFAULT_CACHE_DIR,
    cache_path,
    dataframe_to_candles,
    load_candles,
    resample_m5_to_htf,
    save_candles,
)


def cmd_fetch(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    print(f"[fetch] Downloading {args.months} months of M5 candles for {args.symbol} from Deriv...")

    def _progress(batch: int, total: int) -> None:
        if batch == 1 or batch % 10 == 0:
            print(f"  batch {batch:>3d} | {total:,} candles collected...")

    df = fetch_candles_sync(
        symbol=args.symbol,
        timeframe="M5",
        months=args.months,
        config=cfg.deriv,
        progress_cb=_progress,
    )
    if df.empty:
        print(f"[fetch] No candles returned for {args.symbol}.", file=sys.stderr)
        return 1

    out_path = save_candles(df, symbol=args.symbol, timeframe="M5", cache_dir=Path(args.cache_dir))
    print(f"[fetch] Saved {len(df):,} M5 candles to {out_path}")
    return 0


def cmd_backtest(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    c_dir = Path(args.cache_dir)
    c_file = cache_path(args.symbol, "M5", c_dir)

    if not c_file.exists() or args.refresh:
        fetch_args = argparse.Namespace(
            config=args.config,
            symbol=args.symbol,
            months=args.months,
            cache_dir=args.cache_dir,
        )
        rc = cmd_fetch(fetch_args)
        if rc != 0:
            return rc

    m5_df = load_candles(args.symbol, "M5", c_dir)
    if args.months and not m5_df.empty:
        max_ep = int(m5_df["epoch"].max())
        min_ep = max_ep - int(args.months * 30 * 86400)
        m5_df = m5_df[m5_df["epoch"] >= min_ep].reset_index(drop=True)

    m15_df = resample_m5_to_htf(m5_df, "M15")
    h1_df = resample_m5_to_htf(m5_df, "H1")

    print(
        f"[backtest] {args.symbol} | M5={len(m5_df):,} | M15={len(m15_df):,} | H1={len(h1_df):,} "
        f"| Initial Balance=${args.balance:,.2f}"
    )

    sim = BacktestSimulator(config=cfg, symbol=args.symbol, initial_balance=args.balance)
    result = sim.run(
        m5_candles=dataframe_to_candles(m5_df, "M5"),
        m15_candles=dataframe_to_candles(m15_df, "M15"),
        h1_candles=dataframe_to_candles(h1_df, "H1"),
    )

    run_dir, m = generate_report(result, output_dir=args.output_dir, run_label=args.label)
    pf_str = "inf" if m.profit_factor == float("inf") else f"{m.profit_factor:.2f}"
    print(f"[backtest] Done! Report saved to: {run_dir}")
    print(
        f"  Trades={m.total_trades} ({m.trades_per_day:.2f}/day) | WinRate={m.win_rate_pct:.2f}% | "
        f"PF={pf_str} | Expectancy={m.expectancy_r:+.3f}R"
    )
    print(
        f"  Net PnL=${m.net_pnl:+,.2f} ({m.total_return_pct:+.2f}%) | "
        f"Final=${m.final_equity:,.2f} | MaxDD={m.max_drawdown_pct:.2f}%"
    )
    return 0


def cmd_optimize(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    c_dir = Path(args.cache_dir)
    m5_df = load_candles(args.symbol, "M5", c_dir)
    if args.months and not m5_df.empty:
        max_ep = int(m5_df["epoch"].max())
        min_ep = max_ep - int(args.months * 30 * 86400)
        m5_df = m5_df[m5_df["epoch"] >= min_ep].reset_index(drop=True)

    m15_df = resample_m5_to_htf(m5_df, "M15")
    h1_df = resample_m5_to_htf(m5_df, "H1")
    print(f"[optimize] Walk-forward sweep on {args.symbol} (65% In-Sample / 35% Out-of-Sample)...")

    results = run_walk_forward_sweep(
        base_config=cfg,
        symbol=args.symbol,
        m5_candles=dataframe_to_candles(m5_df, "M5"),
        m15_candles=dataframe_to_candles(m15_df, "M15"),
        h1_candles=dataframe_to_candles(h1_df, "H1"),
        initial_balance=args.balance,
    )
    print(f"Top 5 Walk-Forward Candidates for {args.symbol}:")
    for idx, cand in enumerate(results[:5], start=1):
        p = cand.params
        ins = cand.in_sample
        oos = cand.out_of_sample
        print(
            f"  #{idx} {p['entry_mode']:13s} EMA={str(p['use_h1_ema_filter']):5s} "
            f"Score>={p['min_confluence_score']} TP2={p['tp2_r']}R | "
            f"IS: {ins.total_trades:2d}t WR={ins.win_rate_pct:5.1f}% PF={ins.profit_factor:4.2f} Exp={ins.expectancy_r:+.2f}R | "
            f"OOS: {oos.total_trades:2d}t WR={oos.win_rate_pct:5.1f}% PF={oos.profit_factor:4.2f} Exp={oos.expectancy_r:+.2f}R"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="trade-analyzer-ai",
        description="Stage 1 Historical L.S.F. Backtester (Deriv WebSocket API)",
    )
    parser.add_argument(
        "--config",
        default="config/default_strategy.yaml",
        help="Path to strategy YAML config",
    )
    parser.add_argument(
        "--cache-dir",
        default=str(DEFAULT_CACHE_DIR),
        help="Local cache directory for historical OHLC CSVs",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_fetch = sub.add_parser("fetch", help="Download historical M5 candles from Deriv")
    p_fetch.add_argument("--symbol", required=True, help="Deriv symbol, e.g. R_10 or frxEURUSD")
    p_fetch.add_argument("--months", type=int, default=6, help="Months of history to fetch")
    p_fetch.set_defaults(func=cmd_fetch)

    p_bt = sub.add_parser("backtest", help="Run zero-lookahead L.S.F. backtest")
    p_bt.add_argument("--symbol", required=True, help="Deriv symbol, e.g. R_10 or frxEURUSD")
    p_bt.add_argument("--months", type=int, default=6, help="Months of history to replay")
    p_bt.add_argument("--balance", type=float, default=1000.0, help="Initial account balance ($)")
    p_bt.add_argument("--output-dir", default="reports", help="Directory for report outputs")
    p_bt.add_argument("--label", default=None, help="Optional custom report folder name")
    p_bt.add_argument("--refresh", action="store_true", help="Re-fetch candles even if cached")
    p_bt.set_defaults(func=cmd_backtest)

    p_opt = sub.add_parser("optimize", help="Run walk-forward optimization (65%% IS / 35%% OOS)")
    p_opt.add_argument("--symbol", required=True, help="Deriv symbol, e.g. R_10 or frxEURUSD")
    p_opt.add_argument("--months", type=int, default=6, help="Months of cached history")
    p_opt.add_argument("--balance", type=float, default=1000.0, help="Initial account balance ($)")
    p_opt.set_defaults(func=cmd_optimize)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
