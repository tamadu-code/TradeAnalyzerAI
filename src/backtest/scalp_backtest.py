from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.config import AppConfig, load_config
from src.data.storage import cache_path, dataframe_to_candles, load_candles, resample_m5_to_htf
from src.engine.scalping import (
    ScalpCircuitBreaker,
    ScalpConfig,
    ScalpSignalEngine,
    evaluate_scalp_position_exit,
)
from src.models import Candle, Direction


@dataclass
class ScalpBacktestResult:
    symbol: str
    variant: str
    total_trades: int
    wins: int
    losses: int
    win_rate_pct: float
    profit_factor: float
    net_pnl_usd: float
    return_pct: float
    max_drawdown_pct: float
    avg_r: float
    avg_hold_min: float
    exit_breakdown: dict[str, int]


def run_scalp_backtest_for_symbol(
    symbol: str,
    m5_candles: list[Candle],
    cfg: AppConfig,
    scalp_cfg: ScalpConfig,
    *,
    m15_candles: list[Candle] | None = None,
    h1_candles: list[Candle] | None = None,
    initial_equity: float = 1000.0,
    commission_pct_of_stake: float = 0.06,
    variant: str = "A_HARD_SL_RATCHET",
) -> ScalpBacktestResult:
    """Zero-lookahead M5 historical backtest for ScalpSignalEngine + 4-Layer Exit Evaluator.

    Models realistic Deriv Multiplier spread, slippage, and ~6% entry commission drag.
    """
    sym_cfg = cfg.get_symbol(symbol)
    if m15_candles is None or h1_candles is None:
        import pandas as pd

        m5_df = pd.DataFrame(
            [
                {
                    "epoch": c.epoch,
                    "open": c.open,
                    "high": c.high,
                    "low": c.low,
                    "close": c.close,
                }
                for c in m5_candles
            ]
        )
        if m15_candles is None:
            m15_candles = dataframe_to_candles(resample_m5_to_htf(m5_df, "M15"), timeframe="M15")
        if h1_candles is None:
            h1_candles = dataframe_to_candles(resample_m5_to_htf(m5_df, "H1"), timeframe="H1")

    engine = ScalpSignalEngine(symbol=symbol, spread=sym_cfg.spread, config=scalp_cfg)
    breaker = ScalpCircuitBreaker(cfg=scalp_cfg)

    m15_idx = 0
    h1_idx = 0

    equity = float(initial_equity)
    peak_equity = equity
    max_dd_pct = 0.0

    # Active single-symbol scalp position
    pos: dict[str, Any] | None = None
    trades_pnl: list[float] = []
    trades_r: list[float] = []
    hold_mins: list[float] = []
    exit_counts: dict[str, int] = {}

    cost_points = sym_cfg.spread + (2.0 * sym_cfg.slippage)

    for c in m5_candles:
        c_close_ep = c.close_epoch if c.close_epoch is not None else c.epoch + 300

        # Feed strictly closed HTF candles up to current M5 close
        while h1_idx < len(h1_candles):
            hc = h1_candles[h1_idx]
            h_ce = hc.close_epoch if hc.close_epoch is not None else hc.epoch + 3600
            if h_ce <= c_close_ep:
                engine.on_h1_candle(hc)
                h1_idx += 1
            else:
                break

        while m15_idx < len(m15_candles):
            mc = m15_candles[m15_idx]
            m_ce = mc.close_epoch if mc.close_epoch is not None else mc.epoch + 900
            if m_ce <= c_close_ep:
                engine.on_m15_candle(mc)
                m15_idx += 1
            else:
                break

        # 1. Manage open position on this M5 bar BEFORE evaluating a new signal
        if pos is not None:
            d = pos["direction"]
            entry = pos["entry"]
            sl = pos["sl"]
            tp = pos["tp"]
            risk_dist = pos["risk_dist"]
            stake = pos["stake"]

            # Worst-case intrabar check: SL checked before TP if both touched in same bar
            hit_sl = (c.low <= sl) if d == Direction.LONG else (c.high >= sl)
            hit_tp = (c.high >= tp) if d == Direction.LONG else (c.low <= tp)

            best_px = c.high if d == Direction.LONG else c.low
            favorable_r = (
                ((best_px - entry) / risk_dist) if d == Direction.LONG else ((entry - best_px) / risk_dist)
            ) - commission_pct_of_stake
            pos["peak_r"] = max(pos["peak_r"], favorable_r)

            close_r_raw = (
                ((c.close - entry) / risk_dist) if d == Direction.LONG else ((entry - c.close) / risk_dist)
            )
            cur_r = close_r_raw - commission_pct_of_stake
            age_sec = max(0.0, float(c_close_ep - pos["entry_epoch"]))

            exit_kind: str | None = None
            realized_r: float | None = None

            if hit_sl:
                exit_kind = "HARD_SL"
                realized_r = -1.0
            elif hit_tp:
                exit_kind = "FULL_TP"
                realized_r = scalp_cfg.tp_r - commission_pct_of_stake
            else:
                # Update engine indicators first so M5 RSI/EMA21 reflect this closed candle
                sig_ignored = engine.on_m5_candle(c)
                _ = sig_ignored
                is_counter = (d == Direction.LONG and c.is_bearish and c.body_ratio >= 0.55) or (
                    d == Direction.SHORT and c.is_bullish and c.body_ratio >= 0.55
                )
                decision = evaluate_scalp_position_exit(
                    direction=d.value,
                    cur_r=cur_r,
                    peak_r=pos["peak_r"],
                    age_sec=age_sec,
                    m5_rsi=engine.strength.m5_rsi,
                    m5_close=c.close,
                    m5_ema21=engine.strength.m5_ema21,
                    m5_is_counter_candle=is_counter,
                    cfg=scalp_cfg,
                )
                if decision.should_close:
                    exit_kind = decision.exit_kind or "SCALP_EXIT"
                    # If trailing floor was hit intrabar, fill at floor_r (or cur_r if worse)
                    if exit_kind == "SCALP_TRAILING_LOCK" and decision.floor_r is not None:
                        realized_r = min(cur_r, decision.floor_r)
                    else:
                        realized_r = cur_r

            if exit_kind is not None and realized_r is not None:
                realized_r = max(-1.0, realized_r)
                pnl = round(stake * realized_r, 2)
                equity = max(1.0, equity + pnl)
                peak_equity = max(peak_equity, equity)
                dd = ((peak_equity - equity) / peak_equity) * 100.0
                max_dd_pct = max(max_dd_pct, dd)

                trades_pnl.append(pnl)
                trades_r.append(realized_r)
                hold_mins.append(age_sec / 60.0)
                exit_counts[exit_kind] = exit_counts.get(exit_kind, 0) + 1
                breaker.record_trade_closed(symbol, pnl, float(c_close_ep), balance=equity)
                pos = None
                # If we exited via HARD_SL or FULL_TP we still need to feed the M5 candle to engine
                if exit_kind in ("HARD_SL", "FULL_TP"):
                    engine.on_m5_candle(c)
            continue

        # 2. No open position: feed M5 candle and check for a new scalp entry
        sig = engine.on_m5_candle(c)
        if sig is None:
            continue

        allowed, _ = breaker.can_open(symbol, [], float(c_close_ep), equity)
        if not allowed:
            continue

        risk_dist = sig.risk_distance
        if risk_dist <= cost_points * 1.5:
            continue

        # Adjust entry for realistic spread+slippage
        adj_entry = (
            sig.entry_price + (cost_points * 0.5)
            if sig.direction == Direction.LONG
            else sig.entry_price - (cost_points * 0.5)
        )
        stake = round(max(1.0, equity * (scalp_cfg.risk_per_trade_pct / 100.0)), 2)
        pos = {
            "direction": sig.direction,
            "entry": adj_entry,
            "sl": sig.stop_loss,
            "tp": sig.tp2,
            "risk_dist": risk_dist,
            "stake": stake,
            "entry_epoch": c_close_ep,
            "peak_r": -commission_pct_of_stake,
        }
        breaker.record_trade_opened(symbol, float(c_close_ep))

    total = len(trades_pnl)
    wins = sum(1 for p in trades_pnl if p > 0.0)
    losses = total - wins
    gross_win = sum(p for p in trades_pnl if p > 0.0)
    gross_loss = sum(abs(p) for p in trades_pnl if p < 0.0)
    pf = (gross_win / gross_loss) if gross_loss > 0 else (9.99 if gross_win > 0 else 0.0)
    net = round(equity - initial_equity, 2)
    ret_pct = round((net / initial_equity) * 100.0, 2)

    return ScalpBacktestResult(
        symbol=symbol,
        variant=variant,
        total_trades=total,
        wins=wins,
        losses=losses,
        win_rate_pct=round((wins / total) * 100.0, 1) if total else 0.0,
        profit_factor=round(pf, 2),
        net_pnl_usd=net,
        return_pct=ret_pct,
        max_drawdown_pct=round(max_dd_pct, 2),
        avg_r=round(sum(trades_r) / total, 3) if total else 0.0,
        avg_hold_min=round(sum(hold_mins) / total, 1) if total else 0.0,
        exit_breakdown=exit_counts,
    )


def run_ab_comparison(
    symbols: tuple[str, ...] = ("1HZ100V", "R_50", "R_75", "R_25", "R_100"),
    config_path: str | Path = "config/default_strategy.yaml",
) -> list[ScalpBacktestResult]:
    cfg = load_config(config_path)
    results: list[ScalpBacktestResult] = []
    for sym in symbols:
        p = cache_path(sym, "M5")
        if not p.exists():
            continue
        df = load_candles(sym, "M5")
        candles = dataframe_to_candles(df, timeframe="M5")
        m15_c = dataframe_to_candles(resample_m5_to_htf(df, "M15"), timeframe="M15")
        h1_c = dataframe_to_candles(resample_m5_to_htf(df, "H1"), timeframe="H1")
        for variant_name, inv_cut in (
            ("A_HARD_SL_RATCHET", False),
            ("B_WITH_INVALIDATION_CUT", True),
        ):
            scfg = ScalpConfig(
                enabled=True,
                symbols=(sym,),
                enable_invalidation_cut=inv_cut,
            )
            results.append(
                run_scalp_backtest_for_symbol(
                    sym,
                    candles,
                    cfg,
                    scfg,
                    m15_candles=m15_c,
                    h1_candles=h1_c,
                    variant=variant_name,
                )
            )
    return results


if __name__ == "__main__":
    res = run_ab_comparison()
    print(f"{'SYM':<9} {'VARIANT':<24} {'TRADES':>6} {'WR%':>6} {'PF':>5} {'NET$':>9} {'DD%':>6} {'AVG_R':>7} {'HOLDm':>6}  EXITS")
    for r in res:
        print(
            f"{r.symbol:<9} {r.variant:<24} {r.total_trades:>6} {r.win_rate_pct:>5.1f}% "
            f"{r.profit_factor:>5.2f} {r.net_pnl_usd:>+9.2f} {r.max_drawdown_pct:>5.2f}% "
            f"{r.avg_r:>+7.3f} {r.avg_hold_min:>6.1f}  {r.exit_breakdown}"
        )
