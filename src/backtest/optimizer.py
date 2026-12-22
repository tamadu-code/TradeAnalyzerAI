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
    # Expectancy weighted by sqrt(trades) and penalized by drawdown avoids 2-trade lucky outliers
    quality = (ins.expectancy_r * math.sqrt(max(ins.total_trades, 1))) / dd_penalty
    return (has_sample, round(quality, 6), pf)


def run_walk_forward_sweep(
    base_config: AppConfig,
    symbol: str,
    m5_candles: list[Candle],
    m15_candles: list[Candle],
    h1_candles: list[Candle],
    initial_balance: float = 1000.0,
    train_ratio: float = 0.65,
) -> list[WalkForwardCandidate]:
    """Evaluate L.S.F. parameter sets on an in-sample split, then validate strictly out-of-sample.

    Grid values strictly match `AutonomousLearner` safety bounds (`min_confluence_score` in 70..85,
    `tp2_r` in 1.5..3.0) so there is zero post-optimization clamping mismatch.
    """
    split_idx = int(len(m5_candles) * train_ratio)
    split_epoch = m5_candles[split_idx].epoch

    is_m5 = m5_candles[:split_idx]
    oos_m5 = m5_candles[split_idx:]

    is_m15 = [c for c in m15_candles if c.epoch < split_epoch]
    oos_m15 = [c for c in m15_candles if c.epoch >= split_epoch]

    is_h1 = [c for c in h1_candles if c.epoch < split_epoch]
    oos_h1 = [c for c in h1_candles if c.epoch >= split_epoch]

    grid = list(
        product(
            ["MARKET", "LIMIT_RETRACE"],   # entry_mode
            [True, False],                 # use_h1_ema_filter
            [70, 75, 80, 85],              # min_confluence_score (matches ALLOWED_SCORE_MIN..MAX)
            [1.5, 2.0, 2.5, 3.0],          # tp2_r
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
        # Live Deriv Multipliers execute single SL + single TP2 (no broker-side partial close)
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
    split_idx = int(len(m5_candles) * train_ratio)
    split_epoch = m5_candles[split_idx].epoch

    is_m5, oos_m5 = m5_candles[:split_idx], m5_candles[split_idx:]
    is_m15 = [c for c in m15_candles if c.epoch < split_epoch]
    oos_m15 = [c for c in m15_candles if c.epoch >= split_epoch]
    is_h1 = [c for c in h1_candles if c.epoch < split_epoch]
    oos_h1 = [c for c in h1_candles if c.epoch >= split_epoch]

    tp1_options = [0.0, 0.5] if allow_partial_be else [0.0]
    grid = list(
        product(
            ["H1", "M15"],        # entry_tf
            [0.0, 20.0],          # min_h4_adx
            [1.5, 2.0, 2.5, 3.0], # tp2_r
            tp1_options,          # tp1_close_pct
        )
    )

    candidates: list[WalkForwardCandidate] = []
    for entry_tf, min_adx, tp2_r, tp1_pct in grid:
        fx_cfg = ForexTrendPullbackConfig(
            entry_tf=entry_tf,
            min_h4_adx=min_adx,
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
    """Strict 65/35 walk-forward sweep for `ForexAsianBreakoutEngine`.

    `allow_partial_be` defaults to `False` so the learner only promotes exit mechanics that
    match Deriv Multiplier single-SL / single-TP live execution 1:1.
    """
    split_idx = int(len(m5_candles) * train_ratio)
    split_epoch = m5_candles[split_idx].epoch

    is_m5, oos_m5 = m5_candles[:split_idx], m5_candles[split_idx:]
    is_m15 = [c for c in m15_candles if c.epoch < split_epoch]
    oos_m15 = [c for c in m15_candles if c.epoch >= split_epoch]
    is_h1 = [c for c in h1_candles if c.epoch < split_epoch]
    oos_h1 = [c for c in h1_candles if c.epoch >= split_epoch]

    partial_options = [(0.0, 1.0), (0.60, 0.85)] if allow_partial_be else [(0.0, 1.0)]
    grid = list(
        product(
            ["MARKET", "LIMIT_RETEST"],       # entry_mode
            [True, False],                    # use_h4_trend_filter
            [0.55, 0.75],                     # max_asian_range_atr
            ["RANGE_MID", "OPPOSITE_RANGE"],  # sl_mode
            [1.5, 2.0, 2.5, 3.0],             # tp2_r
            partial_options,                  # (tp1_close_pct, tp1_r)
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
