from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import product

from src.backtest.metrics import PerformanceMetrics, compute_metrics
from src.backtest.simulator import BacktestSimulator
from src.config import AppConfig
from src.models import Candle


@dataclass
class WalkForwardCandidate:
    params: dict[str, object]
    in_sample: PerformanceMetrics
    out_of_sample: PerformanceMetrics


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
            [65, 75, 80],                  # min_confluence_score
            [2.0, 3.0],                    # tp2_r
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
            tp2_r=tp2_r,
            tp1_r=min(1.5, tp2_r * 0.5),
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

    # Rank by in-sample expectancy & profit factor (only configs with >= 5 in-sample trades)
    def _rank(c: WalkForwardCandidate) -> tuple[int, float, float]:
        has_trades = 1 if c.in_sample.total_trades >= 5 else 0
        pf = min(c.in_sample.profit_factor, 10.0)
        return (has_trades, c.in_sample.expectancy_r, pf)

    candidates.sort(key=_rank, reverse=True)
    return candidates
