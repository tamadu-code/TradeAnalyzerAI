from __future__ import annotations

from src.config import LSFConfig
from src.engine.indicators import IncrementalATR, IncrementalSwingDetector
from src.models import Candle, Direction, LiquidityPool, PoolKind, SweepEvent, SwingPoint


class LiquidityTracker:
    """Tracks un-swept M15 liquidity pools (BSL/SSL + EQH/EQL) and detects sweeps."""

    def __init__(self, config: LSFConfig) -> None:
        self.config = config
        self.atr = IncrementalATR(period=config.atr_period)
        self.swings = IncrementalSwingDetector(
            left_bars=config.m15_pivot_left,
            right_bars=config.m15_pivot_right,
        )
        self.pools: list[LiquidityPool] = []

    def update(self, m15_candle: Candle) -> list[SweepEvent]:
        """Process one newly closed M15 candle and return any liquidity sweeps detected."""
        current_atr = self.atr.update(m15_candle)
        sweeps: list[SweepEvent] = []

        # 1. Evaluate active pools against the newly closed candle BEFORE adding new swings
        sweeps.extend(self._check_sweeps(m15_candle))

        # 2. Register any newly confirmed swings (lag-confirmed by m15_pivot_right bars)
        swing_high, swing_low = self.swings.update(m15_candle)
        tol = (current_atr or 0.0) * self.config.eq_tolerance_atr

        if swing_high is not None:
            self._register_pool(PoolKind.BSL, swing_high, tol)
        if swing_low is not None:
            self._register_pool(PoolKind.SSL, swing_low, tol)

        # Keep only active un-swept pools, capped at max_active_pools
        self.pools = [p for p in self.pools if not p.swept]
        if len(self.pools) > self.config.max_active_pools:
            self.pools = self.pools[-self.config.max_active_pools :]

        return sweeps

    def _register_pool(self, kind: PoolKind, swing: SwingPoint, tolerance: float) -> None:
        # Cluster into an existing EQH/EQL pool if within ATR tolerance
        for pool in reversed(self.pools):
            if pool.swept or pool.kind != kind:
                continue
            if tolerance > 0 and abs(pool.price - swing.price) <= tolerance:
                pool.touches += 1
                if kind == PoolKind.BSL:
                    pool.price = max(pool.price, swing.price)
                else:
                    pool.price = min(pool.price, swing.price)
                return

        self.pools.append(
            LiquidityPool(
                kind=kind,
                price=swing.price,
                created_epoch=swing.epoch,
                touches=1,
            )
        )

    def _check_sweeps(self, candle: Candle) -> list[SweepEvent]:
        events: list[SweepEvent] = []
        c_range = candle.range
        close_ep = candle.close_epoch if candle.close_epoch is not None else candle.epoch + 900

        for pool in self.pools:
            if pool.swept:
                continue

            if pool.kind == PoolKind.SSL:
                if candle.low < pool.price:
                    pool.swept = True
                    # Valid bullish sweep: wick pierces below SSL and closes back ABOVE SSL
                    wick_ratio = (candle.lower_wick / c_range) if c_range > 0 else 0.0
                    if (
                        candle.close > pool.price
                        and wick_ratio >= self.config.min_sweep_wick_ratio
                    ):
                        events.append(
                            SweepEvent(
                                pool_kind=PoolKind.SSL,
                                pool_price=pool.price,
                                sweep_extreme=candle.low,
                                is_equal_level=pool.is_equal_level,
                                m15_epoch=candle.epoch,
                                m15_close_epoch=close_ep,
                                direction=Direction.LONG,
                            )
                        )
            elif pool.kind == PoolKind.BSL:
                if candle.high > pool.price:
                    pool.swept = True
                    # Valid bearish sweep: wick pierces above BSL and closes back BELOW BSL
                    wick_ratio = (candle.upper_wick / c_range) if c_range > 0 else 0.0
                    if (
                        candle.close < pool.price
                        and wick_ratio >= self.config.min_sweep_wick_ratio
                    ):
                        events.append(
                            SweepEvent(
                                pool_kind=PoolKind.BSL,
                                pool_price=pool.price,
                                sweep_extreme=candle.high,
                                is_equal_level=pool.is_equal_level,
                                m15_epoch=candle.epoch,
                                m15_close_epoch=close_ep,
                                direction=Direction.SHORT,
                            )
                        )

        return events
