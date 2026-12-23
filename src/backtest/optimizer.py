from __future__ import annotations

import math
from dataclasses import dataclass, replace
from itertools import product

from src.backtest.metrics import PerformanceMetrics, compute_metrics
from src.backtest.simulator import BacktestSimulator
from src.config import AppConfig
from src.engine.forex_strategies import (
    ForexAsianBreakoutConfig,
    ForexTrendPullbackConfig,
)
from src.engine.mt5_strategies import (
    MT5H4BreakoutRetestConfig,
    MT5MeanReversionConfig,
    MT5SqueezeMACDConfig,
    MT5SuperTrendConfig,
    MT5TrendlineConfig,
)
from src.models import Candle


@dataclass
class WalkForwardCandidate:
    params: dict[str, object]
    in_sample: PerformanceMetrics
    out_of_sample: PerformanceMetrics


def _robust_in_sample_rank(c: WalkForwardCandidate, min_is_trades: int = 10) -> tuple[int, float, float]:
    """Rank candidates by drawdown-adjusted in-sample quality with statistical sample floor."""
    ins = c.in_sample
    has_sample = 1 if ins.total_trades >= min_is_trades else 0
    pf = min(ins.profit_factor, 6.0) if math.isfinite(ins.profit_factor) else 6.0
    dd_penalty = 1.0 + max(0.0, ins.max_drawdown_pct) / 10.0
    quality = (ins.expectancy_r * math.sqrt(max(ins.total_trades, 1))) / dd_penalty
    return (has_sample, round(quality, 6), pf)


def _split_candles(
    m5_candles: list[Candle],
    m15_candles: list[Candle],
    h1_candles: list[Candle],
    train_ratio: float,
) -> tuple[list[Candle], list[Candle], list[Candle], list[Candle], list[Candle], list[Candle]]:
    split_idx = int(len(m5_candles) * train_ratio)
    split_epoch = m5_candles[split_idx].epoch
    is_m5, oos_m5 = m5_candles[:split_idx], m5_candles[split_idx:]
    is_m15 = [c for c in m15_candles if c.epoch < split_epoch]
    oos_m15 = [c for c in m15_candles if c.epoch >= split_epoch]
    is_h1 = [c for c in h1_candles if c.epoch < split_epoch]
    oos_h1 = [c for c in h1_candles if c.epoch >= split_epoch]
    return is_m5, oos_m5, is_m15, oos_m15, is_h1, oos_h1


def run_walk_forward_sweep(
    base_config: AppConfig,
    symbol: str,
    m5_candles: list[Candle],
    m15_candles: list[Candle],
    h1_candles: list[Candle],
    initial_balance: float = 1000.0,
    train_ratio: float = 0.65,
) -> list[WalkForwardCandidate]:
    """Evaluate L.S.F. parameter sets on an in-sample split, then validate strictly out-of-sample."""
    is_m5, oos_m5, is_m15, oos_m15, is_h1, oos_h1 = _split_candles(m5_candles, m15_candles, h1_candles, train_ratio)
    grid = list(
        product(
            ["MARKET", "LIMIT_RETRACE"],
            [True, False],
            [70, 75, 80, 85],
            [1.5, 2.0, 2.5, 3.0],
        )
    )
    candidates: list[WalkForwardCandidate] = []
    for entry_mode, use_ema, min_score, tp2_r in grid:
        new_lsf = replace(
            base_config.lsf,
            entry_mode=entry_mode,
            use_h1_ema_filter=use_ema,
            min_confluence_score=min_score,
        )
        new_tm = replace(
            base_config.trade_management,
            tp1_r=min(1.5, tp2_r * 0.5),
            tp1_close_pct=0.0,
            move_sl_to_be_at_tp1=False,
            tp2_r=tp2_r,
        )
        trial_cfg = replace(base_config, lsf=new_lsf, trade_management=new_tm)
        is_res = BacktestSimulator(trial_cfg, symbol, initial_balance).run(is_m5, is_m15, is_h1)
        oos_res = BacktestSimulator(trial_cfg, symbol, initial_balance).run(oos_m5, oos_m15, oos_h1)
        candidates.append(
            WalkForwardCandidate(
                params={
                    "strategy": "lsf",
                    "entry_mode": entry_mode,
                    "use_h1_ema_filter": use_ema,
                    "min_confluence_score": min_score,
                    "tp2_r": tp2_r,
                },
                in_sample=compute_metrics(is_res),
                out_of_sample=compute_metrics(oos_res),
            )
        )
    candidates.sort(key=lambda c: _robust_in_sample_rank(c, min_is_trades=10), reverse=True)
    return candidates


def run_fx_trend_walk_forward(
    base_config: AppConfig,
    symbol: str,
    m5_candles: list[Candle],
    m15_candles: list[Candle],
    h1_candles: list[Candle],
    initial_balance: float = 1000.0,
    train_ratio: float = 0.65,
    allow_partial_be: bool = False,
) -> list[WalkForwardCandidate]:
    """Strict 65/35 walk-forward sweep for `ForexTrendPullbackEngine`."""
    is_m5, oos_m5, is_m15, oos_m15, is_h1, oos_h1 = _split_candles(m5_candles, m15_candles, h1_candles, train_ratio)
    is_fx = symbol.lower().startswith("frx")
    kz_start, kz_end = (7, 17) if is_fx else (0, 24)
    tp1_options = [0.0, 0.5] if allow_partial_be else [0.0]
    grid = list(product(["H1", "M15"], [0.0, 20.0], [1.5, 2.0, 2.5, 3.0], tp1_options))
    candidates: list[WalkForwardCandidate] = []
    for entry_tf, min_adx, tp2_r, tp1_pct in grid:
        fx_cfg = ForexTrendPullbackConfig(
            entry_tf=entry_tf,
            min_h4_adx=min_adx,
            killzone_start_utc=kz_start,
            killzone_end_utc=kz_end,
        )
        new_tm = replace(
            base_config.trade_management,
            tp1_r=min(1.5, tp2_r * 0.5),
            tp1_close_pct=tp1_pct,
            move_sl_to_be_at_tp1=(tp1_pct > 0.0),
            tp2_r=tp2_r,
        )
        trial_cfg = replace(base_config, trade_management=new_tm)
        is_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="forex_trend_pullback", fx_trend_config=fx_cfg
        ).run(is_m5, is_m15, is_h1)
        oos_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="forex_trend_pullback", fx_trend_config=fx_cfg
        ).run(oos_m5, oos_m15, oos_h1)
        candidates.append(
            WalkForwardCandidate(
                params={
                    "strategy": "forex_trend_pullback",
                    "entry_tf": entry_tf,
                    "min_h4_adx": min_adx,
                    "tp2_r": tp2_r,
                    "partial_be": tp1_pct > 0.0,
                },
                in_sample=compute_metrics(is_res),
                out_of_sample=compute_metrics(oos_res),
            )
        )
    candidates.sort(key=lambda c: _robust_in_sample_rank(c, min_is_trades=10), reverse=True)
    return candidates


def run_fx_breakout_walk_forward(
    base_config: AppConfig,
    symbol: str,
    m5_candles: list[Candle],
    m15_candles: list[Candle],
    h1_candles: list[Candle],
    initial_balance: float = 1000.0,
    train_ratio: float = 0.65,
    allow_partial_be: bool = False,
) -> list[WalkForwardCandidate]:
    """Strict 65/35 walk-forward sweep for `ForexAsianBreakoutEngine`."""
    is_m5, oos_m5, is_m15, oos_m15, is_h1, oos_h1 = _split_candles(m5_candles, m15_candles, h1_candles, train_ratio)
    partial_options = [(0.0, 1.0), (0.60, 0.85)] if allow_partial_be else [(0.0, 1.0)]
    grid = list(
        product(
            ["MARKET", "LIMIT_RETEST"],
            [True, False],
            [0.55, 0.75],
            ["RANGE_MID", "OPPOSITE_RANGE"],
            [1.5, 2.0, 2.5, 3.0],
            partial_options,
        )
    )
    candidates: list[WalkForwardCandidate] = []
    for entry_mode, use_h4, max_rng, sl_mode, tp2_r, (tp1_pct, tp1_r) in grid:
        fx_cfg = ForexAsianBreakoutConfig(
            entry_mode=entry_mode,
            use_h4_trend_filter=use_h4,
            max_asian_range_atr=max_rng,
            sl_mode=sl_mode,
        )
        new_tm = replace(
            base_config.trade_management,
            tp1_r=tp1_r,
            tp1_close_pct=tp1_pct,
            move_sl_to_be_at_tp1=(tp1_pct > 0.0),
            tp2_r=tp2_r,
        )
        trial_cfg = replace(base_config, trade_management=new_tm)
        is_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="forex_asian_breakout", fx_breakout_config=fx_cfg
        ).run(is_m5, is_m15, is_h1)
        oos_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="forex_asian_breakout", fx_breakout_config=fx_cfg
        ).run(oos_m5, oos_m15, oos_h1)
        candidates.append(
            WalkForwardCandidate(
                params={
                    "strategy": "forex_asian_breakout",
                    "entry_mode": entry_mode,
                    "use_h4_trend": use_h4,
                    "max_asian_atr": max_rng,
                    "sl_mode": sl_mode,
                    "tp2_r": tp2_r,
                    "partial_be": tp1_pct > 0.0,
                    "tp1_r": tp1_r if tp1_pct > 0.0 else None,
                },
                in_sample=compute_metrics(is_res),
                out_of_sample=compute_metrics(oos_res),
            )
        )
    candidates.sort(key=lambda c: _robust_in_sample_rank(c, min_is_trades=10), reverse=True)
    return candidates


def run_mt5_trendline_walk_forward(
    base_config: AppConfig,
    symbol: str,
    m5_candles: list[Candle],
    m15_candles: list[Candle],
    h1_candles: list[Candle],
    initial_balance: float = 1000.0,
    train_ratio: float = 0.65,
) -> list[WalkForwardCandidate]:
    """Strict 65/35 walk-forward sweep for `MT5TrendlineEngine` (Bounce & Breakout)."""
    is_m5, oos_m5, is_m15, oos_m15, is_h1, oos_h1 = _split_candles(m5_candles, m15_candles, h1_candles, train_ratio)
    is_fx = symbol.lower().startswith("frx")
    kz_start, kz_end = (7, 17) if is_fx else (0, 24)
    grid = list(
        product(
            ["BOUNCE", "BREAKOUT", "BOTH"],
            [(False, "H1"), (True, "H1"), (True, "H4")],
            [2.0, 2.5, 3.0],
        )
    )
    candidates: list[WalkForwardCandidate] = []
    for mode, (use_trend, trend_tf), tp2_r in grid:
        tl_cfg = MT5TrendlineConfig(
            mode=mode,
            use_h1_trend_filter=use_trend,
            trend_tf=trend_tf,
            killzone_start_utc=kz_start,
            killzone_end_utc=kz_end,
        )
        new_tm = replace(
            base_config.trade_management,
            tp1_r=min(1.5, tp2_r * 0.5),
            tp1_close_pct=0.0,
            move_sl_to_be_at_tp1=False,
            tp2_r=tp2_r,
        )
        trial_cfg = replace(base_config, trade_management=new_tm)
        is_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="mt5_trendline", mt5_trendline_config=tl_cfg
        ).run(is_m5, is_m15, is_h1)
        oos_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="mt5_trendline", mt5_trendline_config=tl_cfg
        ).run(oos_m5, oos_m15, oos_h1)
        candidates.append(
            WalkForwardCandidate(
                params={
                    "strategy": "mt5_trendline",
                    "mode": mode,
                    "use_h1_trend_filter": use_trend,
                    "trend_tf": trend_tf,
                    "tp2_r": tp2_r,
                },
                in_sample=compute_metrics(is_res),
                out_of_sample=compute_metrics(oos_res),
            )
        )
    candidates.sort(key=lambda c: _robust_in_sample_rank(c, min_is_trades=10), reverse=True)
    return candidates


def run_mt5_mean_reversion_walk_forward(
    base_config: AppConfig,
    symbol: str,
    m5_candles: list[Candle],
    m15_candles: list[Candle],
    h1_candles: list[Candle],
    initial_balance: float = 1000.0,
    train_ratio: float = 0.65,
) -> list[WalkForwardCandidate]:
    """Strict 65/35 walk-forward sweep for `MT5MeanReversionEngine` (Bollinger + RSI)."""
    is_m5, oos_m5, is_m15, oos_m15, is_h1, oos_h1 = _split_candles(m5_candles, m15_candles, h1_candles, train_ratio)
    is_fx = symbol.lower().startswith("frx")
    kz_start, kz_end = (7, 17) if is_fx else (0, 24)
    grid = list(product([(30.0, 70.0), (25.0, 75.0)], [0.0, 25.0], [1.5, 2.0, 2.5]))
    candidates: list[WalkForwardCandidate] = []
    for (rsi_lo, rsi_hi), max_adx, tp2_r in grid:
        mr_cfg = MT5MeanReversionConfig(
            rsi_oversold=rsi_lo,
            rsi_overbought=rsi_hi,
            max_h4_adx=max_adx,
            killzone_start_utc=kz_start,
            killzone_end_utc=kz_end,
        )
        new_tm = replace(
            base_config.trade_management,
            tp1_r=min(1.5, tp2_r * 0.5),
            tp1_close_pct=0.0,
            move_sl_to_be_at_tp1=False,
            tp2_r=tp2_r,
        )
        trial_cfg = replace(base_config, trade_management=new_tm)
        is_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="mt5_mean_reversion", mt5_mean_rev_config=mr_cfg
        ).run(is_m5, is_m15, is_h1)
        oos_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="mt5_mean_reversion", mt5_mean_rev_config=mr_cfg
        ).run(oos_m5, oos_m15, oos_h1)
        candidates.append(
            WalkForwardCandidate(
                params={
                    "strategy": "mt5_mean_reversion",
                    "rsi_oversold": rsi_lo,
                    "rsi_overbought": rsi_hi,
                    "max_h4_adx": max_adx,
                    "tp2_r": tp2_r,
                },
                in_sample=compute_metrics(is_res),
                out_of_sample=compute_metrics(oos_res),
            )
        )
    candidates.sort(key=lambda c: _robust_in_sample_rank(c, min_is_trades=10), reverse=True)
    return candidates


def run_mt5_squeeze_walk_forward(
    base_config: AppConfig,
    symbol: str,
    m5_candles: list[Candle],
    m15_candles: list[Candle],
    h1_candles: list[Candle],
    initial_balance: float = 1000.0,
    train_ratio: float = 0.65,
) -> list[WalkForwardCandidate]:
    """Strict 65/35 walk-forward sweep for `MT5SqueezeMACDEngine` (BB/Keltner Squeeze + MACD)."""
    is_m5, oos_m5, is_m15, oos_m15, is_h1, oos_h1 = _split_candles(m5_candles, m15_candles, h1_candles, train_ratio)
    is_fx = symbol.lower().startswith("frx")
    kz_start, kz_end = (7, 17) if is_fx else (0, 24)
    grid = list(product([True, False], [2, 4], [2.0, 2.5, 3.0]))
    candidates: list[WalkForwardCandidate] = []
    for use_h1, sq_bars, tp2_r in grid:
        sq_cfg = MT5SqueezeMACDConfig(
            use_h1_trend_filter=use_h1,
            min_squeeze_bars=sq_bars,
            killzone_start_utc=kz_start,
            killzone_end_utc=kz_end,
        )
        new_tm = replace(
            base_config.trade_management,
            tp1_r=min(1.5, tp2_r * 0.5),
            tp1_close_pct=0.0,
            move_sl_to_be_at_tp1=False,
            tp2_r=tp2_r,
        )
        trial_cfg = replace(base_config, trade_management=new_tm)
        is_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="mt5_squeeze_macd", mt5_squeeze_config=sq_cfg
        ).run(is_m5, is_m15, is_h1)
        oos_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="mt5_squeeze_macd", mt5_squeeze_config=sq_cfg
        ).run(oos_m5, oos_m15, oos_h1)
        candidates.append(
            WalkForwardCandidate(
                params={
                    "strategy": "mt5_squeeze_macd",
                    "use_h1_trend_filter": use_h1,
                    "min_squeeze_bars": sq_bars,
                    "tp2_r": tp2_r,
                },
                in_sample=compute_metrics(is_res),
                out_of_sample=compute_metrics(oos_res),
            )
        )
    candidates.sort(key=lambda c: _robust_in_sample_rank(c, min_is_trades=10), reverse=True)
    return candidates


def run_mt5_supertrend_walk_forward(
    base_config: AppConfig,
    symbol: str,
    m5_candles: list[Candle],
    m15_candles: list[Candle],
    h1_candles: list[Candle],
    initial_balance: float = 1000.0,
    train_ratio: float = 0.65,
) -> list[WalkForwardCandidate]:
    """Strict 65/35 walk-forward sweep for `MT5SuperTrendEngine` (H4/H1 trend + SuperTrend flip)."""
    is_m5, oos_m5, is_m15, oos_m15, is_h1, oos_h1 = _split_candles(m5_candles, m15_candles, h1_candles, train_ratio)
    is_fx = symbol.lower().startswith("frx")
    kz_start, kz_end = (7, 17) if is_fx else (0, 24)
    grid = list(product(["H4", "H1"], [2.5, 3.0], [0.0, 20.0], [2.0, 3.0]))
    candidates: list[WalkForwardCandidate] = []
    for trend_tf, mult, min_adx, tp2_r in grid:
        st_cfg = MT5SuperTrendConfig(
            atr_mult=mult,
            trend_tf=trend_tf,
            min_h4_adx=min_adx,
            killzone_start_utc=kz_start,
            killzone_end_utc=kz_end,
        )
        new_tm = replace(
            base_config.trade_management,
            tp1_r=min(1.5, tp2_r * 0.5),
            tp1_close_pct=0.0,
            move_sl_to_be_at_tp1=False,
            tp2_r=tp2_r,
        )
        trial_cfg = replace(base_config, trade_management=new_tm)
        is_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="mt5_supertrend", mt5_supertrend_config=st_cfg
        ).run(is_m5, is_m15, is_h1)
        oos_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="mt5_supertrend", mt5_supertrend_config=st_cfg
        ).run(oos_m5, oos_m15, oos_h1)
        candidates.append(
            WalkForwardCandidate(
                params={
                    "strategy": "mt5_supertrend",
                    "trend_tf": trend_tf,
                    "atr_mult": mult,
                    "min_h4_adx": min_adx,
                    "tp2_r": tp2_r,
                },
                in_sample=compute_metrics(is_res),
                out_of_sample=compute_metrics(oos_res),
            )
        )
    candidates.sort(key=lambda c: _robust_in_sample_rank(c, min_is_trades=10), reverse=True)
    return candidates



def run_h4_breakout_retest_walk_forward(
    base_config: AppConfig,
    symbol: str,
    m5_candles: list[Candle],
    m15_candles: list[Candle],
    h1_candles: list[Candle],
    initial_balance: float = 1000.0,
    train_ratio: float = 0.65,
) -> list[WalkForwardCandidate]:
    """Strict 65/35 walk-forward sweep for `MT5H4BreakoutRetestEngine` (H4 S/R breakout + H4/H1/M15/M5 retest)."""
    is_m5, oos_m5, is_m15, oos_m15, is_h1, oos_h1 = _split_candles(m5_candles, m15_candles, h1_candles, train_ratio)
    is_fx = symbol.lower().startswith("frx")
    kz_start, kz_end = (7, 17) if is_fx else (0, 24)
    grid = list(product(["H4", "H1", "M15", "M5"], [True, False], [2.0, 3.0]))
    candidates: list[WalkForwardCandidate] = []
    for retest_tf, use_trend, tp2_r in grid:
        br_cfg = MT5H4BreakoutRetestConfig(
            retest_tf=retest_tf,
            use_h4_trend_filter=use_trend,
            break_min_body_atr=0.40,
            killzone_start_utc=kz_start,
            killzone_end_utc=kz_end,
        )
        new_tm = replace(
            base_config.trade_management,
            tp1_r=min(1.5, tp2_r * 0.5),
            tp1_close_pct=0.0,
            move_sl_to_be_at_tp1=False,
            tp2_r=tp2_r,
        )
        trial_cfg = replace(base_config, trade_management=new_tm)
        is_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="h4_breakout_retest", h4_breakout_retest_config=br_cfg
        ).run(is_m5, is_m15, is_h1)
        oos_res = BacktestSimulator(
            trial_cfg, symbol, initial_balance, strategy="h4_breakout_retest", h4_breakout_retest_config=br_cfg
        ).run(oos_m5, oos_m15, oos_h1)
        candidates.append(
            WalkForwardCandidate(
                params={
                    "strategy": "h4_breakout_retest",
                    "retest_tf": retest_tf,
                    "use_h4_trend_filter": use_trend,
                    "break_min_body_atr": 0.40,
                    "tp2_r": tp2_r,
                },
                in_sample=compute_metrics(is_res),
                out_of_sample=compute_metrics(oos_res),
            )
        )
    candidates.sort(key=lambda c: _robust_in_sample_rank(c, min_is_trades=5), reverse=True)
    return candidates
