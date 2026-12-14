from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Direction(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"
    NEUTRAL = "NEUTRAL"


class PoolKind(str, Enum):
    BSL = "BSL"  # Buy-Side Liquidity (above highs)
    SSL = "SSL"  # Sell-Side Liquidity (below lows)


@dataclass(frozen=True, slots=True)
class Candle:
    """OHLC candle with explicit open and close epoch timestamps (UTC seconds)."""

    epoch: int
    open: float
    high: float
    low: float
    close: float
    timeframe: str = "M5"
    close_epoch: int | None = None

    @property
    def range(self) -> float:
        return max(self.high - self.low, 0.0)

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def body_ratio(self) -> float:
        r = self.range
        return (self.body / r) if r > 0 else 0.0

    @property
    def is_bullish(self) -> bool:
        return self.close > self.open

    @property
    def is_bearish(self) -> bool:
        return self.close < self.open

    @property
    def upper_wick(self) -> float:
        return max(self.high - max(self.open, self.close), 0.0)

    @property
    def lower_wick(self) -> float:
        return max(min(self.open, self.close) - self.low, 0.0)


@dataclass(frozen=True, slots=True)
class SwingPoint:
    """Lag-confirmed swing high or swing low."""

    index: int
    epoch: int
    price: float
    is_high: bool
    confirmed_at_index: int


@dataclass(slots=True)
class LiquidityPool:
    """Active un-swept M15 liquidity level (single swing or EQH/EQL cluster)."""

    kind: PoolKind
    price: float
    created_epoch: int
    touches: int = 1
    swept: bool = False

    @property
    def is_equal_level(self) -> bool:
        return self.touches >= 2


@dataclass(frozen=True, slots=True)
class SweepEvent:
    """Detected M15 liquidity sweep (wick pierce + close back inside)."""

    pool_kind: PoolKind
    pool_price: float
    sweep_extreme: float
    is_equal_level: bool
    m15_epoch: int
    m15_close_epoch: int
    direction: Direction  # Expected trade direction after sweep (SSL sweep -> LONG, BSL sweep -> SHORT)


@dataclass(frozen=True, slots=True)
class TradeSignal:
    """Deterministic Layer 1 L.S.F. trade setup."""

    symbol: str
    direction: Direction
    entry_price: float
    stop_loss: float
    tp1: float
    tp2: float
    timestamp: int
    reason: str
    order_type: str = "MARKET"  # "MARKET" or "LIMIT"
    limit_expiry_bars: int = 0
    confluence_score: int = 100
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def risk_distance(self) -> float:
        if self.direction == Direction.LONG:
            return self.entry_price - self.stop_loss
        if self.direction == Direction.SHORT:
            return self.stop_loss - self.entry_price
        return 0.0

    @property
    def reward_distance(self) -> float:
        if self.direction == Direction.LONG:
            return self.tp2 - self.entry_price
        if self.direction == Direction.SHORT:
            return self.entry_price - self.tp2
        return 0.0

    @property
    def rr_ratio(self) -> float:
        risk = self.risk_distance
        return (self.reward_distance / risk) if risk > 0 else 0.0


@dataclass(frozen=True, slots=True)
class RiskDecision:
    """Layer 3 Hardcoded Risk Guardian verdict."""

    approved: bool
    position_size: float = 0.0
    risk_amount: float = 0.0
    rejection_reason: str | None = None


@dataclass(slots=True)
class Position:
    """Active open position tracked by simulator or live execution layer."""

    trade_id: int
    symbol: str
    direction: Direction
    entry_epoch: int
    entry_price: float
    initial_size: float
    remaining_size: float
    stop_loss: float
    initial_stop_loss: float
    tp1: float
    tp2: float
    risk_amount: float
    tp1_hit: bool = False
    realized_pnl: float = 0.0
    reason: str = ""


@dataclass(frozen=True, slots=True)
class TradeRecord:
    """Closed trade audit record."""

    trade_id: int
    symbol: str
    direction: Direction
    entry_epoch: int
    exit_epoch: int
    entry_price: float
    exit_price: float
    initial_size: float
    stop_loss: float
    tp1: float
    tp2: float
    tp1_hit: bool
    exit_reason: str
    pnl: float
    r_multiple: float
    equity_after: float
    signal_reason: str = ""
