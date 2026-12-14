from __future__ import annotations

import math
from datetime import datetime, timezone

from src.config import RiskConfig, SymbolConfig
from src.models import Direction, Position, RiskDecision, TradeSignal


class RiskGuardian:
    """Layer 3 — Hardcoded Risk Guardian & Kill-Switch (cannot be overridden by AI).

    Designed to be instantiated per user/account in Stages 2-4.
    Enforces:
      - Emergency kill-switch
      - Max Drawdown Kill-Switch (from equity high-water mark)
      - Daily Loss Lock (resets at 00:00 UTC)
      - Max 1 open trade per symbol (duplicate-order guard) & max total open trades
      - Mandatory valid SL & TP + minimum R:R ratio
      - Fixed % risk position sizing rounded down to symbol `size_step`
    """

    def __init__(self, config: RiskConfig, initial_equity: float) -> None:
        if initial_equity <= 0:
            raise ValueError("initial_equity must be > 0")
        self.config = config
        self.equity = float(initial_equity)
        self.peak_equity = float(initial_equity)
        self.day_start_equity = float(initial_equity)
        self._current_utc_day: str | None = None

        self.daily_locked: bool = False
        self.max_dd_killed: bool = False
        self.emergency_stop: bool = False

    def _utc_day(self, epoch: int) -> str:
        return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d")

    def on_timestamp(self, epoch: int, current_equity: float | None = None) -> None:
        """Advance UTC day state and update equity / drawdown locks."""
        if current_equity is not None:
            self.update_equity(current_equity)

        day = self._utc_day(epoch)
        if self._current_utc_day is None:
            self._current_utc_day = day
            self.day_start_equity = self.equity
            self.daily_locked = False
        elif day != self._current_utc_day:
            self._current_utc_day = day
            self.day_start_equity = self.equity
            self.daily_locked = False

        self._evaluate_locks()

    def update_equity(self, new_equity: float) -> None:
        self.equity = max(float(new_equity), 0.0)
        if self.equity > self.peak_equity:
            self.peak_equity = self.equity
        self._evaluate_locks()

    def trigger_emergency_stop(self) -> None:
        """1-tap manual emergency stop."""
        self.emergency_stop = True

    def reset_emergency_stop(self) -> None:
        self.emergency_stop = False

    @property
    def current_drawdown_pct(self) -> float:
        if self.peak_equity <= 0:
            return 100.0
        return max(0.0, (self.peak_equity - self.equity) / self.peak_equity * 100.0)

    @property
    def current_daily_loss_pct(self) -> float:
        if self.day_start_equity <= 0:
            return 100.0
        return max(0.0, (self.day_start_equity - self.equity) / self.day_start_equity * 100.0)

    def _evaluate_locks(self) -> None:
        if self.current_drawdown_pct >= self.config.max_drawdown_kill_pct:
            self.max_dd_killed = True
        if self.current_daily_loss_pct >= self.config.daily_loss_lock_pct:
            self.daily_locked = True

    def evaluate(
        self,
        signal: TradeSignal,
        symbol_cfg: SymbolConfig,
        open_positions: list[Position],
        current_epoch: int | None = None,
    ) -> RiskDecision:
        """Strictly validate a trade signal and compute exact safe position size."""
        ts = current_epoch if current_epoch is not None else signal.timestamp
        self.on_timestamp(ts)

        if self.emergency_stop:
            return RiskDecision(False, rejection_reason="EMERGENCY_STOP_ACTIVE")

        if self.max_dd_killed:
            return RiskDecision(
                False,
                rejection_reason=(
                    f"MAX_DRAWDOWN_KILL_SWITCH ({self.current_drawdown_pct:.2f}% >= "
                    f"{self.config.max_drawdown_kill_pct:.2f}%)"
                ),
            )

        if self.daily_locked:
            return RiskDecision(
                False,
                rejection_reason=(
                    f"DAILY_LOSS_LOCK ({self.current_daily_loss_pct:.2f}% >= "
                    f"{self.config.daily_loss_lock_pct:.2f}%)"
                ),
            )

        # Duplicate-order guard & max concurrent positions
        same_symbol_open = sum(1 for p in open_positions if p.symbol == signal.symbol)
        if same_symbol_open >= self.config.max_open_trades_per_symbol:
            return RiskDecision(
                False,
                rejection_reason=f"MAX_OPEN_PER_SYMBOL ({signal.symbol})",
            )

        if len(open_positions) >= self.config.max_total_open_trades:
            return RiskDecision(False, rejection_reason="MAX_TOTAL_OPEN_TRADES")

        # Mandatory valid SL & TP checks
        if signal.direction not in (Direction.LONG, Direction.SHORT):
            return RiskDecision(False, rejection_reason="INVALID_DIRECTION")

        if signal.stop_loss is None or signal.tp2 is None:
            return RiskDecision(False, rejection_reason="MISSING_SL_OR_TP")

        sl_dist = signal.risk_distance
        if sl_dist <= 0:
            return RiskDecision(False, rejection_reason="INVALID_SL_PLACEMENT")

        if signal.reward_distance <= 0:
            return RiskDecision(False, rejection_reason="INVALID_TP_PLACEMENT")

        if signal.rr_ratio + 1e-9 < self.config.min_rr_ratio:
            return RiskDecision(
                False,
                rejection_reason=(
                    f"RR_BELOW_MINIMUM ({signal.rr_ratio:.2f} < {self.config.min_rr_ratio:.2f})"
                ),
            )

        # Account for realistic execution cost (spread + 2*slippage) in effective stop distance
        effective_sl_dist = sl_dist + symbol_cfg.spread + (2.0 * symbol_cfg.slippage)
        if effective_sl_dist <= 0 or symbol_cfg.point_value <= 0:
            return RiskDecision(False, rejection_reason="INVALID_SYMBOL_COST_MODEL")

        risk_amount = self.equity * (self.config.risk_per_trade_pct / 100.0)
        raw_size = risk_amount / (effective_sl_dist * symbol_cfg.point_value)

        # Always floor to size_step so actual risk NEVER exceeds risk_per_trade_pct
        step = symbol_cfg.size_step
        floored_size = math.floor(raw_size / step) * step
        floored_size = round(floored_size, 8)

        if floored_size < symbol_cfg.min_size:
            return RiskDecision(
                False,
                rejection_reason=(
                    f"SIZE_BELOW_MIN ({floored_size} < {symbol_cfg.min_size})"
                ),
            )

        actual_risk = floored_size * effective_sl_dist * symbol_cfg.point_value
        return RiskDecision(
            approved=True,
            position_size=floored_size,
            risk_amount=actual_risk,
        )
