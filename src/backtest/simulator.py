from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from src.config import AppConfig
from src.engine.forex_session import ForexSessionConfig, ForexSessionSweepEngine
from src.engine.forex_strategies import (
    ForexAsianBreakoutConfig,
    ForexAsianBreakoutEngine,
    ForexTrendPullbackConfig,
    ForexTrendPullbackEngine,
)
from src.engine.lsf_engine import LSFEngine
from src.engine.mt5_strategies import (
    MT5H4BreakoutRetestConfig,
    MT5H4BreakoutRetestEngine,
    MT5MeanReversionConfig,
    MT5MeanReversionEngine,
    MT5SqueezeMACDConfig,
    MT5SqueezeMACDEngine,
    MT5SuperTrendConfig,
    MT5SuperTrendEngine,
    MT5TrendlineConfig,
    MT5TrendlineEngine,
)
from src.models import Candle, Direction, Position, TradeRecord, TradeSignal
from src.risk.guardian import RiskGuardian


@dataclass(slots=True)
class PendingLimitOrder:
    signal: TradeSignal
    position_size: float
    risk_amount: float
    bars_remaining: int


@dataclass
class BacktestResult:
    symbol: str
    initial_balance: float
    final_equity: float
    start_epoch: int
    end_epoch: int
    total_m5_bars: int
    signals_generated: int
    signals_rejected: int
    limit_orders_expired: int = 0
    rejection_counts: dict[str, int] = field(default_factory=dict)
    trades: list[TradeRecord] = field(default_factory=list)
    equity_curve: list[tuple[int, float]] = field(default_factory=list)
    max_dd_killed: bool = False


class BacktestSimulator:
    """Zero-lookahead bar-by-bar M5 backtest simulator with MARKET & LIMIT_RETRACE fills."""

    def __init__(
        self,
        config: AppConfig,
        symbol: str,
        initial_balance: float = 1000.0,
        strategy: str = "lsf",
        fx_config: ForexSessionConfig | None = None,
        fx_trend_config: ForexTrendPullbackConfig | None = None,
        fx_breakout_config: ForexAsianBreakoutConfig | None = None,
        mt5_trendline_config: MT5TrendlineConfig | None = None,
        mt5_mean_rev_config: MT5MeanReversionConfig | None = None,
        mt5_squeeze_config: MT5SqueezeMACDConfig | None = None,
        mt5_supertrend_config: MT5SuperTrendConfig | None = None,
        h4_breakout_retest_config: MT5H4BreakoutRetestConfig | None = None,
        custom_engine: Any = None,
    ) -> None:
        self.config = config
        self.symbol = symbol
        self.symbol_cfg = config.get_symbol(symbol)
        self.initial_balance = float(initial_balance)
        self.strategy = strategy
        self.fx_config = fx_config
        self.fx_trend_config = fx_trend_config
        self.fx_breakout_config = fx_breakout_config
        self.mt5_trendline_config = mt5_trendline_config
        self.mt5_mean_rev_config = mt5_mean_rev_config
        self.mt5_squeeze_config = mt5_squeeze_config
        self.mt5_supertrend_config = mt5_supertrend_config
        self.h4_breakout_retest_config = h4_breakout_retest_config
        self.custom_engine = custom_engine

    def run(
        self,
        m5_candles: list[Candle],
        m15_candles: list[Candle],
        h1_candles: list[Candle],
        progress_cb: Callable[[dict[str, Any]], None] | None = None,
    ) -> BacktestResult:
        if not m5_candles:
            raise ValueError("m5_candles cannot be empty")

        if self.custom_engine is not None:
            engine = self.custom_engine
        elif self.strategy == "forex_session":
            engine = ForexSessionSweepEngine(
                symbol=self.symbol,
                fx_config=self.fx_config,
                tm_config=self.config.trade_management,
            )
        elif self.strategy == "forex_trend_pullback":
            engine = ForexTrendPullbackEngine(
                symbol=self.symbol,
                config=self.fx_trend_config,
                tm_config=self.config.trade_management,
            )
        elif self.strategy == "forex_asian_breakout":
            engine = ForexAsianBreakoutEngine(
                symbol=self.symbol,
                config=self.fx_breakout_config,
                tm_config=self.config.trade_management,
            )
        elif self.strategy == "mt5_trendline":
            engine = MT5TrendlineEngine(
                symbol=self.symbol,
                config=self.mt5_trendline_config,
                tm_config=self.config.trade_management,
            )
        elif self.strategy == "mt5_mean_reversion":
            engine = MT5MeanReversionEngine(
                symbol=self.symbol,
                config=self.mt5_mean_rev_config,
                tm_config=self.config.trade_management,
            )
        elif self.strategy == "mt5_squeeze_macd":
            engine = MT5SqueezeMACDEngine(
                symbol=self.symbol,
                config=self.mt5_squeeze_config,
                tm_config=self.config.trade_management,
            )
        elif self.strategy == "mt5_supertrend":
            engine = MT5SuperTrendEngine(
                symbol=self.symbol,
                config=self.mt5_supertrend_config,
                tm_config=self.config.trade_management,
            )
        elif self.strategy == "h4_breakout_retest":
            engine = MT5H4BreakoutRetestEngine(
                symbol=self.symbol,
                config=self.h4_breakout_retest_config,
                tm_config=self.config.trade_management,
            )
        else:
            engine = LSFEngine(
                symbol=self.symbol,
                lsf_config=self.config.lsf,
                tm_config=self.config.trade_management,
                session_start_utc=self.symbol_cfg.session_start_utc,
                session_end_utc=self.symbol_cfg.session_end_utc,
            )
        guardian = RiskGuardian(
            config=self.config.risk,
            initial_equity=self.initial_balance,
        )

        open_positions: list[Position] = []
        pending_orders: list[PendingLimitOrder] = []
        closed_trades: list[TradeRecord] = []
        equity_curve: list[tuple[int, float]] = [(m5_candles[0].epoch, self.initial_balance)]
        rejection_counts: dict[str, int] = {}

        signals_generated = 0
        signals_rejected = 0
        limit_orders_expired = 0
        next_trade_id = 1

        m15_idx = 0
        h1_idx = 0
        n_m15 = len(m15_candles)
        n_h1 = len(h1_candles)
        total_bars = len(m5_candles)
        emit_every = max(1, total_bars // 60)
        wins_so_far = 0
        losses_so_far = 0

        for i, bar in enumerate(m5_candles):
            bar_close_ep = bar.close_epoch if bar.close_epoch is not None else bar.epoch + 300
            guardian.on_timestamp(bar_close_ep)
            latest_trade_event: dict[str, Any] | None = None

            # 1a. Check pending LIMIT orders for fills on this bar
            if pending_orders:
                next_pending: list[PendingLimitOrder] = []
                for po in pending_orders:
                    # Drop pending order if risk locks tripped or symbol already open
                    if (
                        guardian.max_dd_killed
                        or guardian.daily_locked
                        or guardian.emergency_stop
                        or any(p.symbol == po.signal.symbol for p in open_positions)
                    ):
                        limit_orders_expired += 1
                        continue

                    filled = self._check_limit_fill(po.signal, bar)
                    if filled:
                        fill_px = self._limit_fill_price(po.signal.direction, po.signal.entry_price)
                        pos = Position(
                            trade_id=next_trade_id,
                            symbol=self.symbol,
                            direction=po.signal.direction,
                            entry_epoch=bar.epoch,
                            entry_price=fill_px,
                            initial_size=po.position_size,
                            remaining_size=po.position_size,
                            stop_loss=po.signal.stop_loss,
                            initial_stop_loss=po.signal.stop_loss,
                            tp1=po.signal.tp1,
                            tp2=po.signal.tp2,
                            risk_amount=po.risk_amount,
                            reason=po.signal.reason,
                        )
                        open_positions.append(pos)
                        next_trade_id += 1
                    else:
                        po.bars_remaining -= 1
                        if po.bars_remaining > 0:
                            next_pending.append(po)
                        else:
                            limit_orders_expired += 1
                pending_orders = next_pending

            # 1b. Manage open positions against this bar's OHLC (conservative SL-first)
            if open_positions:
                still_open: list[Position] = []
                for pos in open_positions:
                    closed_rec = self._update_position(pos, bar, bar_close_ep, guardian)
                    if closed_rec is not None:
                        closed_trades.append(closed_rec)
                        if closed_rec.pnl > 0:
                            wins_so_far += 1
                        elif closed_rec.pnl < 0:
                            losses_so_far += 1
                        latest_trade_event = {
                            "trade_id": closed_rec.trade_id,
                            "direction": closed_rec.direction.value,
                            "pnl": round(closed_rec.pnl, 2),
                            "r_multiple": round(closed_rec.r_multiple, 2),
                            "exit_reason": closed_rec.exit_reason,
                            "date": datetime.fromtimestamp(bar_close_ep, tz=timezone.utc).strftime("%b %d, %Y"),
                        }
                        equity_curve.append((bar_close_ep, guardian.equity))
                    else:
                        still_open.append(pos)
                open_positions = still_open

            # 2. Feed ONLY fully closed H1 candles up to bar_close_ep
            while h1_idx < n_h1:
                h1_c = h1_candles[h1_idx]
                h1_ce = h1_c.close_epoch if h1_c.close_epoch is not None else h1_c.epoch + 3600
                if h1_ce <= bar_close_ep:
                    engine.on_h1_close(h1_c)
                    h1_idx += 1
                else:
                    break

            # 3. Feed ONLY fully closed M15 candles up to bar_close_ep
            while m15_idx < n_m15:
                m15_c = m15_candles[m15_idx]
                m15_ce = m15_c.close_epoch if m15_c.close_epoch is not None else m15_c.epoch + 900
                if m15_ce <= bar_close_ep:
                    engine.on_m15_close(m15_c)
                    m15_idx += 1
                else:
                    break

            # 4. Feed current closed M5 candle to Layer 1 L.S.F. Engine
            signal = engine.on_m5_close(bar)
            if signal is not None:
                signals_generated += 1
                decision = guardian.evaluate(
                    signal=signal,
                    symbol_cfg=self.symbol_cfg,
                    open_positions=open_positions,
                    current_epoch=bar_close_ep,
                )
                if decision.approved:
                    if signal.order_type == "LIMIT":
                        # Replace any older unfilled limit order on the same symbol
                        pending_orders = [
                            po for po in pending_orders if po.signal.symbol != signal.symbol
                        ]
                        pending_orders.append(
                            PendingLimitOrder(
                                signal=signal,
                                position_size=decision.position_size,
                                risk_amount=decision.risk_amount,
                                bars_remaining=max(1, signal.limit_expiry_bars),
                            )
                        )
                    else:
                        fill_price = self._entry_fill_price(signal.direction, signal.entry_price)
                        pos = Position(
                            trade_id=next_trade_id,
                            symbol=self.symbol,
                            direction=signal.direction,
                            entry_epoch=bar_close_ep,
                            entry_price=fill_price,
                            initial_size=decision.position_size,
                            remaining_size=decision.position_size,
                            stop_loss=signal.stop_loss,
                            initial_stop_loss=signal.stop_loss,
                            tp1=signal.tp1,
                            tp2=signal.tp2,
                            risk_amount=decision.risk_amount,
                            reason=signal.reason,
                        )
                        open_positions.append(pos)
                        next_trade_id += 1
                else:
                    signals_rejected += 1
                    key = (decision.rejection_reason or "UNKNOWN").split(" (")[0]
                    rejection_counts[key] = rejection_counts.get(key, 0) + 1

            # Sample equity curve hourly (every 12 M5 bars)
            if i % 12 == 0:
                equity_curve.append((bar_close_ep, guardian.equity))

            if progress_cb is not None and (
                latest_trade_event is not None or i % emit_every == 0 or i == total_bars - 1
            ):
                n_tr = len(closed_trades)
                progress_cb(
                    {
                        "stage": "replaying",
                        "pct": round(((i + 1) / total_bars) * 100.0, 1),
                        "bars_done": i + 1,
                        "total_bars": total_bars,
                        "current_date": datetime.fromtimestamp(bar_close_ep, tz=timezone.utc).strftime("%b %d, %Y"),
                        "equity": round(guardian.equity, 2),
                        "net_pnl": round(guardian.equity - self.initial_balance, 2),
                        "trades": n_tr,
                        "wins": wins_so_far,
                        "losses": losses_so_far,
                        "win_rate_pct": round((wins_so_far / n_tr) * 100.0, 1) if n_tr else 0.0,
                        "equity_point": {"epoch": bar_close_ep, "equity": round(guardian.equity, 2)},
                        "latest_trade": latest_trade_event,
                    }
                )

        # Force-close any open positions at the final bar's close
        last_bar = m5_candles[-1]
        last_close_ep = (
            last_bar.close_epoch if last_bar.close_epoch is not None else last_bar.epoch + 300
        )
        for pos in open_positions:
            exit_px = (
                last_bar.close
                if pos.direction == Direction.LONG
                else last_bar.close + self.symbol_cfg.spread
            )
            pnl_part = self._calc_pnl(pos.direction, pos.entry_price, exit_px, pos.remaining_size)
            pos.realized_pnl += pnl_part
            guardian.update_equity(guardian.equity + pnl_part)
            r_mult = (pos.realized_pnl / pos.risk_amount) if pos.risk_amount > 0 else 0.0
            closed_trades.append(
                TradeRecord(
                    trade_id=pos.trade_id,
                    symbol=pos.symbol,
                    direction=pos.direction,
                    entry_epoch=pos.entry_epoch,
                    exit_epoch=last_close_ep,
                    entry_price=pos.entry_price,
                    exit_price=exit_px,
                    initial_size=pos.initial_size,
                    stop_loss=pos.initial_stop_loss,
                    tp1=pos.tp1,
                    tp2=pos.tp2,
                    tp1_hit=pos.tp1_hit,
                    exit_reason="END_OF_DATA",
                    pnl=pos.realized_pnl,
                    r_multiple=r_mult,
                    equity_after=guardian.equity,
                    signal_reason=pos.reason,
                )
            )
        equity_curve.append((last_close_ep, guardian.equity))

        return BacktestResult(
            symbol=self.symbol,
            initial_balance=self.initial_balance,
            final_equity=guardian.equity,
            start_epoch=m5_candles[0].epoch,
            end_epoch=last_close_ep,
            total_m5_bars=len(m5_candles),
            signals_generated=signals_generated,
            signals_rejected=signals_rejected,
            limit_orders_expired=limit_orders_expired,
            rejection_counts=rejection_counts,
            trades=closed_trades,
            equity_curve=equity_curve,
            max_dd_killed=guardian.max_dd_killed,
        )

    def _check_limit_fill(self, signal: TradeSignal, bar: Candle) -> bool:
        spread = self.symbol_cfg.spread
        if signal.direction == Direction.LONG:
            # Buy limit fills when Ask (bar.low + spread) reaches <= limit price
            return (bar.low + spread) <= signal.entry_price
        # Sell limit fills when Bid (bar.high) reaches >= limit price
        return bar.high >= signal.entry_price

    def _limit_fill_price(self, direction: Direction, limit_price: float) -> float:
        # Limit orders fill at the exact limit price (zero adverse slippage)
        return limit_price

    def _entry_fill_price(self, direction: Direction, mid_or_bid_price: float) -> float:
        if direction == Direction.LONG:
            return mid_or_bid_price + self.symbol_cfg.spread + self.symbol_cfg.slippage
        return mid_or_bid_price - self.symbol_cfg.slippage

    def _calc_pnl(
        self, direction: Direction, entry_price: float, exit_price: float, size: float
    ) -> float:
        diff = (exit_price - entry_price) if direction == Direction.LONG else (entry_price - exit_price)
        gross = diff * size * self.symbol_cfg.point_value
        commission = self.symbol_cfg.commission_per_unit * size
        return gross - commission

    def _update_position(
        self,
        pos: Position,
        bar: Candle,
        bar_close_ep: int,
        guardian: RiskGuardian,
    ) -> TradeRecord | None:
        spread = self.symbol_cfg.spread
        slippage = self.symbol_cfg.slippage
        tm = self.config.trade_management

        if pos.direction == Direction.LONG:
            sl_hit = bar.low <= pos.stop_loss
            tp1_hit = bar.high >= pos.tp1
            tp2_hit = bar.high >= pos.tp2
        else:
            sl_hit = (bar.high + spread) >= pos.stop_loss
            tp1_hit = (bar.low + spread) <= pos.tp1
            tp2_hit = (bar.low + spread) <= pos.tp2

        if sl_hit:
            fill_sl = (pos.stop_loss - slippage) if pos.direction == Direction.LONG else (pos.stop_loss + slippage)
            pnl_part = self._calc_pnl(pos.direction, pos.entry_price, fill_sl, pos.remaining_size)
            pos.realized_pnl += pnl_part
            guardian.update_equity(guardian.equity + pnl_part)
            reason = "BREAKEVEN_SL" if pos.tp1_hit and tm.move_sl_to_be_at_tp1 else "STOP_LOSS"
            r_mult = (pos.realized_pnl / pos.risk_amount) if pos.risk_amount > 0 else 0.0
            return TradeRecord(
                trade_id=pos.trade_id,
                symbol=pos.symbol,
                direction=pos.direction,
                entry_epoch=pos.entry_epoch,
                exit_epoch=bar_close_ep,
                entry_price=pos.entry_price,
                exit_price=fill_sl,
                initial_size=pos.initial_size,
                stop_loss=pos.initial_stop_loss,
                tp1=pos.tp1,
                tp2=pos.tp2,
                tp1_hit=pos.tp1_hit,
                exit_reason=reason,
                pnl=pos.realized_pnl,
                r_multiple=r_mult,
                equity_after=guardian.equity,
                signal_reason=pos.reason,
            )

        if not pos.tp1_hit and tp1_hit and tm.tp1_close_pct > 0:
            close_qty = min(pos.initial_size * tm.tp1_close_pct, pos.remaining_size)
            pnl_part = self._calc_pnl(pos.direction, pos.entry_price, pos.tp1, close_qty)
            pos.realized_pnl += pnl_part
            pos.remaining_size = max(0.0, pos.remaining_size - close_qty)
            pos.tp1_hit = True
            guardian.update_equity(guardian.equity + pnl_part)

            if tm.move_sl_to_be_at_tp1:
                pos.stop_loss = pos.entry_price

            if pos.remaining_size <= 1e-12:
                r_mult = (pos.realized_pnl / pos.risk_amount) if pos.risk_amount > 0 else 0.0
                return TradeRecord(
                    trade_id=pos.trade_id,
                    symbol=pos.symbol,
                    direction=pos.direction,
                    entry_epoch=pos.entry_epoch,
                    exit_epoch=bar_close_ep,
                    entry_price=pos.entry_price,
                    exit_price=pos.tp1,
                    initial_size=pos.initial_size,
                    stop_loss=pos.initial_stop_loss,
                    tp1=pos.tp1,
                    tp2=pos.tp2,
                    tp1_hit=True,
                    exit_reason="TP1_FULL",
                    pnl=pos.realized_pnl,
                    r_multiple=r_mult,
                    equity_after=guardian.equity,
                    signal_reason=pos.reason,
                )

        if tp2_hit:
            pnl_part = self._calc_pnl(pos.direction, pos.entry_price, pos.tp2, pos.remaining_size)
            pos.realized_pnl += pnl_part
            pos.remaining_size = 0.0
            guardian.update_equity(guardian.equity + pnl_part)
            r_mult = (pos.realized_pnl / pos.risk_amount) if pos.risk_amount > 0 else 0.0
            return TradeRecord(
                trade_id=pos.trade_id,
                symbol=pos.symbol,
                direction=pos.direction,
                entry_epoch=pos.entry_epoch,
                exit_epoch=bar_close_ep,
                entry_price=pos.entry_price,
                exit_price=pos.tp2,
                initial_size=pos.initial_size,
                stop_loss=pos.initial_stop_loss,
                tp1=pos.tp1,
                tp2=pos.tp2,
                tp1_hit=pos.tp1_hit,
                exit_reason="TP2",
                pnl=pos.realized_pnl,
                r_multiple=r_mult,
                equity_after=guardian.equity,
                signal_reason=pos.reason,
            )

        return None
