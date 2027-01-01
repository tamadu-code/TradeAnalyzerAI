from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from src.engine.strength import InstrumentStrengthEvaluator, InstrumentStrengthSnapshot, StrengthConfig
from src.models import Candle, Direction, TradeSignal

# All 9 pure 24/7 Volatility synthetics (no Boom/Crash spikes, no Jump shocks)
SCALP_DEFAULT_SYMBOLS: tuple[str, ...] = (
    "1HZ100V",
    "1HZ75V",
    "1HZ50V",
    "1HZ25V",
    "R_100",
    "R_75",
    "R_50",
    "R_25",
    "R_10",
)

# Always-On FX & Gold Technical Scalp pairs (session-gated: London + NY overlap, spread-gated)
SCALP_FX_SYMBOLS: tuple[str, ...] = (
    "frxXAUUSD",
    "frxEURUSD",
    "frxGBPUSD",
    "frxUSDJPY",
)

SCALP_ALL_SYMBOLS: tuple[str, ...] = SCALP_DEFAULT_SYMBOLS + SCALP_FX_SYMBOLS


def is_fx_scalp_session_open(epoch: int) -> bool:
    """Return True during active institutional FX sessions (London 07:00-11:00 & NY overlap 12:00-16:30 UTC)."""
    dt = datetime.fromtimestamp(int(epoch), tz=timezone.utc)
    if dt.weekday() >= 5:
        return False
    h, m = dt.hour, dt.minute
    in_london = 7 <= h < 11
    in_ny_overlap = (12 <= h < 16) or (h == 16 and m < 30)
    return in_london or in_ny_overlap


@dataclass(frozen=True, slots=True)
class ScalpConfig:
    """Configuration for the isolated Demo-Only M5 Scalping Engine."""

    enabled: bool = False
    symbols: tuple[str, ...] = SCALP_DEFAULT_SYMBOLS
    risk_per_trade_pct: float = 0.50
    max_open_per_symbol: int = 1
    max_total_open: int = 0          # 0 = no total cap on Demo Scalp Lab (still 1/symbol + 30m cooldown)
    max_daily_trades: int = 0        # 0 = no daily cap on Demo Scalp Lab (faster sample collection across 9 synthetics)
    symbol_cooldown_sec: float = 1800.0  # 30-minute per-symbol cooldown (prevents rapid overtrading)
    daily_loss_lock_pct: float = 1.50
    max_consecutive_losses_symbol: int = 2
    max_consecutive_losses_global: int = 3
    streak_pause_sec: float = 3600.0
    min_sl_atr: float = 1.0
    max_sl_atr: float = 2.2
    sl_wick_buffer_atr: float = 0.35
    tp_r: float = 2.00
    fx_tp_r: float = 1.60            # Tighter target for non-news FX scalps (faster mean-reversion than synthetics)
    fx_max_spread_to_m5_atr_pct: float = 20.0  # Strict spread gate for FX technical scalps
    max_hold_minutes: int = 0
    enable_invalidation_cut: bool = False
    invalidation_cut_min_loss_r: float = -0.55
    min_body_ratio: float = 0.55
    strength: StrengthConfig = field(default_factory=StrengthConfig)


@dataclass(frozen=True, slots=True)
class ScalpExitDecision:
    """Exit verdict from the 4-Layer Scalp Profit-Extraction & Stop-Gap Evaluator."""

    should_close: bool
    exit_kind: str | None = None
    reason: str | None = None
    floor_r: float | None = None


def compute_scalp_trailing_floor_r(
    peak_r: float,
    *,
    arm_r: float = 1.35,
    lock_r: float = 0.90,
    early_trail: bool = False,
) -> float | None:
    """Multi-tier Peak-Trailing Ratchet for M5 synthetic scalps.

    - Default (`early_trail=False`, Demo backtest-proven):
      - Peak >= arm_r + 0.30R -> Tight trail at peak - 0.25R
      - Peak >= arm_r         -> Lock `lock_r` (default +0.90R after +1.35R peak)
    - Small-Account Rebuild Mode (`early_trail=True`, Real Scalp Pilot):
      - Peak >= 0.85R -> Lock +0.40R
      - Peak >= 0.50R -> Lock +0.10R (early Break-Even+ so green trades never flip to -1.0R losses)
    """
    runner_r = round(float(arm_r) + 0.30, 3)
    if peak_r >= runner_r:
        return round(peak_r - 0.25, 3)
    if peak_r >= float(arm_r):
        return round(float(lock_r), 3)
    if early_trail:
        if peak_r >= 0.85:
            return 0.40
        if peak_r >= 0.50:
            return 0.10
    return None


def evaluate_scalp_position_exit(
    *,
    direction: str,
    cur_r: float,
    peak_r: float,
    age_sec: float,
    m5_rsi: float | None = None,
    m5_close: float | None = None,
    m5_ema21: float | None = None,
    m5_is_counter_candle: bool = False,
    cfg: ScalpConfig | None = None,
    ratchet_arm_r: float = 1.35,
    ratchet_lock_r: float = 0.90,
    early_trail: bool = False,
) -> ScalpExitDecision:
    """Evaluate all Scalp Profit-Extraction & Stop-Gap layers deterministically.

    Shared by both live Demo monitoring (`_profit_lock_watcher`) and historical backtesting.
    """
    c = cfg or ScalpConfig()
    dir_up = direction.upper()
    floor_r = compute_scalp_trailing_floor_r(
        peak_r, arm_r=ratchet_arm_r, lock_r=ratchet_lock_r, early_trail=early_trail
    )

    # Layer 1: Late-Stage Peak-Trailing Ratchet (locks +0.90R after +1.35R peak; trails peak-0.25R after +1.65R)
    if floor_r is not None and cur_r <= floor_r:
        return ScalpExitDecision(
            should_close=True,
            exit_kind="SCALP_TRAILING_LOCK",
            reason=f"Scalp ratchet hit (+{floor_r:.2f}R floor after +{peak_r:.2f}R peak)",
            floor_r=floor_r,
        )

    # Layer 2: Momentum Exhaustion Harvest (exit near top when >= +1.25R and M5 RSI hits extreme)
    if cur_r >= 1.25:
        rsi_exhausted = m5_rsi is not None and (
            (dir_up == "LONG" and m5_rsi >= 80.0) or (dir_up == "SHORT" and m5_rsi <= 20.0)
        )
        if rsi_exhausted:
            return ScalpExitDecision(
                should_close=True,
                exit_kind="SCALP_MOMENTUM_HARVEST",
                reason=f"Momentum exhaustion harvest at +{cur_r:.2f}R (M5 RSI {m5_rsi:.1f})",
                floor_r=floor_r,
            )

    # Layer 3: Optional Stagnation Time-Stop (disabled by default since backtest showed 0m timeout improves PF)
    if c.max_hold_minutes > 0 and age_sec >= c.max_hold_minutes * 60 and cur_r < 0.65:
        return ScalpExitDecision(
            should_close=True,
            exit_kind="SCALP_STAGNATION_TIMEOUT",
            reason=f"Max scalp hold ({c.max_hold_minutes}m) reached at {cur_r:+.2f}R",
            floor_r=floor_r,
        )

    # Layer 4: Optional M5 Invalidation Cut (off by default — A/B backtest proved Hard SL beats early cut)
    if (
        c.enable_invalidation_cut
        and cur_r <= c.invalidation_cut_min_loss_r
        and m5_close is not None
        and m5_ema21 is not None
    ):
        broken = (dir_up == "LONG" and m5_close < m5_ema21) or (
            dir_up == "SHORT" and m5_close > m5_ema21
        )
        if broken:
            return ScalpExitDecision(
                should_close=True,
                exit_kind="SCALP_INVALIDATION_CUT",
                reason=f"M5 closed past EMA21 against {dir_up} at {cur_r:+.2f}R",
                floor_r=floor_r,
            )

    return ScalpExitDecision(should_close=False, floor_r=floor_r)


class ScalpCircuitBreaker:
    """Isolated account-level stop-gap for Scalping (never touches Day-Trading RiskGuardian).

    Tracks:
      - Per-symbol consecutive scalp losses (2 losses -> 60m symbol pause)
      - Global consecutive scalp losses (3 losses -> 60m global scalp pause)
      - Daily realized scalp P&L (auto-locks scalping for the UTC day at -daily_loss_lock_pct)
    """

    def __init__(self, cfg: ScalpConfig | None = None) -> None:
        self.cfg = cfg or ScalpConfig()
        self._utc_day: str | None = None
        self.daily_realized_pnl_usd: float = 0.0
        self.daily_trades_opened: int = 0
        self.daily_start_balance: float | None = None
        self.daily_locked: bool = False
        self.global_loss_streak: int = 0
        self.global_pause_until: float = 0.0
        self.symbol_loss_streak: dict[str, int] = {}
        self.symbol_pause_until: dict[str, float] = {}
        self.symbol_last_exec_ts: dict[str, float] = {}

    def _roll_utc_day(self, now_ts: float, balance: float | None = None) -> None:
        day = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        if self._utc_day != day:
            self._utc_day = day
            self.daily_realized_pnl_usd = 0.0
            self.daily_trades_opened = 0
            self.daily_locked = False
            self.global_loss_streak = 0
            self.symbol_loss_streak.clear()
            if balance is not None and balance > 0:
                self.daily_start_balance = float(balance)
        elif self.daily_start_balance is None and balance is not None and balance > 0:
            self.daily_start_balance = float(balance)

    def record_trade_opened(self, symbol: str, now_ts: float) -> None:
        self._roll_utc_day(now_ts)
        self.symbol_last_exec_ts[symbol] = float(now_ts)
        self.daily_trades_opened += 1

    def record_trade_closed(
        self,
        symbol: str,
        pnl_usd: float,
        now_ts: float,
        balance: float | None = None,
    ) -> None:
        self._roll_utc_day(now_ts, balance=balance)
        self.daily_realized_pnl_usd = round(self.daily_realized_pnl_usd + float(pnl_usd), 2)
        if pnl_usd > 0.0:
            self.global_loss_streak = 0
            self.symbol_loss_streak[symbol] = 0
        else:
            self.global_loss_streak += 1
            sym_streak = self.symbol_loss_streak.get(symbol, 0) + 1
            self.symbol_loss_streak[symbol] = sym_streak
            if sym_streak >= self.cfg.max_consecutive_losses_symbol:
                self.symbol_pause_until[symbol] = now_ts + self.cfg.streak_pause_sec
            if self.global_loss_streak >= self.cfg.max_consecutive_losses_global:
                self.global_pause_until = now_ts + self.cfg.streak_pause_sec

        base_bal = self.daily_start_balance or balance or 0.0
        if base_bal > 0.0:
            loss_pct = (-self.daily_realized_pnl_usd / base_bal) * 100.0
            if loss_pct >= self.cfg.daily_loss_lock_pct:
                self.daily_locked = True

    def can_open(
        self,
        symbol: str,
        open_scalp_trades: list[dict[str, Any]],
        now_ts: float,
        balance: float,
    ) -> tuple[bool, str | None]:
        self._roll_utc_day(now_ts, balance=balance)
        if not self.cfg.enabled:
            return (False, "SCALP_DISABLED")
        if symbol not in self.cfg.symbols:
            return (False, f"SYMBOL_NOT_IN_SCALP_WHITELIST ({symbol})")
        if self.daily_locked:
            return (False, f"SCALP_DAILY_LOSS_LOCK (${self.daily_realized_pnl_usd:+.2f})")
        if self.cfg.max_daily_trades > 0 and self.daily_trades_opened >= self.cfg.max_daily_trades:
            return (False, f"SCALP_DAILY_TRADE_CAP ({self.daily_trades_opened}/{self.cfg.max_daily_trades})")
        if now_ts < self.global_pause_until:
            rem = int((self.global_pause_until - now_ts) // 60) + 1
            return (False, f"SCALP_STREAK_COOLDOWN ({rem}m left)")
        sym_pause = self.symbol_pause_until.get(symbol, 0.0)
        if now_ts < sym_pause:
            rem = int((sym_pause - now_ts) // 60) + 1
            return (False, f"SCALP_SYMBOL_STREAK_PAUSE ({symbol}, {rem}m left)")
        last_exec = self.symbol_last_exec_ts.get(symbol, 0.0)
        if (now_ts - last_exec) < self.cfg.symbol_cooldown_sec:
            return (False, f"SCALP_COOLDOWN ({symbol})")
        same_sym = sum(1 for t in open_scalp_trades if str(t.get("symbol", "")) == symbol)
        if same_sym >= self.cfg.max_open_per_symbol:
            return (False, f"SCALP_MAX_OPEN_PER_SYMBOL ({symbol})")
        # FX currency correlation guard: never open two correlated Forex scalps sharing a currency (e.g. USD)
        if symbol.startswith("frx") and len(symbol) >= 9:
            sym_ccys = {symbol[3:6].upper(), symbol[6:9].upper()}
            for t in open_scalp_trades:
                osym = str(t.get("symbol", ""))
                if osym.startswith("frx") and len(osym) >= 9:
                    overlap = sym_ccys & {osym[3:6].upper(), osym[6:9].upper()}
                    if overlap:
                        return (False, f"SCALP_FX_CORRELATION_CAP ({'/'.join(sorted(overlap))} already open)")
        if self.cfg.max_total_open > 0 and len(open_scalp_trades) >= self.cfg.max_total_open:
            return (False, f"SCALP_MAX_TOTAL_OPEN ({self.cfg.max_total_open})")
        return (True, None)

    def status_dict(self, now_ts: float) -> dict[str, Any]:
        self._roll_utc_day(now_ts)
        return {
            "enabled": self.cfg.enabled,
            "daily_realized_pnl_usd": round(self.daily_realized_pnl_usd, 2),
            "daily_trades_opened": self.daily_trades_opened,
            "max_daily_trades": self.cfg.max_daily_trades,
            "daily_locked": self.daily_locked,
            "global_loss_streak": self.global_loss_streak,
            "global_pause_remaining_sec": max(0, int(self.global_pause_until - now_ts)),
            "paused_symbols": {
                sym: max(0, int(until - now_ts))
                for sym, until in self.symbol_pause_until.items()
                if until > now_ts
            },
        }


class ScalpSignalEngine:
    """Isolated M5 Pullback-Continuation Scalping Engine gated by InstrumentStrengthEvaluator.

    Entry criteria (zero lookahead, evaluated strictly on closed M5 candles):
      1. Strength Gate must pass (`scalp_ready == True`: H1 == M15 bias, M15 ADX >= 25,
         healthy ATR expansion, acceptable spread-to-ATR cost, score >= 65).
      2. M5 micro-trend aligned (EMA 9 > EMA 21 for LONG, EMA 9 < EMA 21 for SHORT).
      3. Pullback touch to M5 EMA 9/21 on current or prior M5 candle, followed by a clean
         momentum continuation close back past EMA 9 (`body_ratio >= min_body_ratio`).
      4. Anti-chase M5 RSI check (48-72 for LONG, 28-52 for SHORT).
    """

    def __init__(
        self,
        symbol: str,
        spread: float = 0.0,
        config: ScalpConfig | None = None,
    ) -> None:
        self.symbol = symbol
        self.cfg = config or ScalpConfig()
        self.strength = InstrumentStrengthEvaluator(
            symbol=symbol,
            spread=spread,
            config=self.cfg.strength,
        )
        self._prev_m5: Candle | None = None
        self._last_m5: Candle | None = None

    @property
    def last_strength(self) -> InstrumentStrengthSnapshot:
        return self.strength.snapshot

    def on_h1_candle(self, candle: Candle) -> None:
        self.strength.on_h1_candle(candle)

    def on_m15_candle(self, candle: Candle) -> None:
        self.strength.on_m15_candle(candle)

    def on_m5_candle(self, candle: Candle) -> TradeSignal | None:
        snap = self.strength.on_m5_candle(candle)
        prev = self._last_m5
        self._prev_m5 = prev
        self._last_m5 = candle

        if prev is None or not snap.scalp_ready:
            return None

        is_fx = self.symbol.startswith("frx")
        ts = candle.close_epoch if candle.close_epoch is not None else candle.epoch + 300
        if is_fx:
            if not is_fx_scalp_session_open(ts):
                return None
            if (
                snap.spread_to_atr_pct is not None
                and snap.spread_to_atr_pct > self.cfg.fx_max_spread_to_m5_atr_pct
            ):
                return None

        ema9 = self.strength.m5_ema9
        ema21 = self.strength.m5_ema21
        m5_rsi = self.strength.m5_rsi
        m5_atr = self.strength.m5_atr
        if ema9 is None or ema21 is None or m5_rsi is None or m5_atr is None or m5_atr <= 0.0:
            return None

        if candle.body_ratio < self.cfg.min_body_ratio:
            return None

        eff_tp_r = self.cfg.fx_tp_r if is_fx else self.cfg.tp_r
        direction = snap.direction
        if direction == Direction.LONG:
            if not (ema9 > ema21 and candle.is_bullish and candle.close > ema9 and candle.close > ema21):
                return None
            if not (48.0 <= m5_rsi <= 72.0):
                return None
            pulled_back = (candle.low <= ema9) or (prev.low <= ema9)
            if not pulled_back:
                return None
            # Reject if candle already crashed way below EMA21
            if candle.low < (ema21 - 0.8 * m5_atr):
                return None

            raw_sl = min(candle.low, prev.low) - (self.cfg.sl_wick_buffer_atr * m5_atr)
            sl_dist = candle.close - raw_sl
            sl_dist = max(self.cfg.min_sl_atr * m5_atr, min(self.cfg.max_sl_atr * m5_atr, sl_dist))
            stop_loss = candle.close - sl_dist
            tp1 = candle.close + (1.0 * sl_dist)
            tp2 = candle.close + (eff_tp_r * sl_dist)

        elif direction == Direction.SHORT:
            if not (ema9 < ema21 and candle.is_bearish and candle.close < ema9 and candle.close < ema21):
                return None
            if not (28.0 <= m5_rsi <= 52.0):
                return None
            pulled_back = (candle.high >= ema9) or (prev.high >= ema9)
            if not pulled_back:
                return None
            if candle.high > (ema21 + 0.8 * m5_atr):
                return None

            raw_sl = max(candle.high, prev.high) + (self.cfg.sl_wick_buffer_atr * m5_atr)
            sl_dist = raw_sl - candle.close
            sl_dist = max(self.cfg.min_sl_atr * m5_atr, min(self.cfg.max_sl_atr * m5_atr, sl_dist))
            stop_loss = candle.close + sl_dist
            tp1 = candle.close - (1.0 * sl_dist)
            tp2 = candle.close - (eff_tp_r * sl_dist)
        else:
            return None

        strat_name = "m5_fx_tech_scalp" if is_fx else "m5_strength_scalp"
        scalp_kind = "fx_tech" if is_fx else "synthetic"
        label_prefix = "M5 FX Tech Scalp" if is_fx else "M5 Scalp Pullback"
        return TradeSignal(
            symbol=self.symbol,
            direction=direction,
            entry_price=candle.close,
            stop_loss=stop_loss,
            tp1=tp1,
            tp2=tp2,
            timestamp=ts,
            reason=(
                f"{label_prefix} ({direction.value} · Strength {snap.score}/100 · "
                f"M15 ADX {snap.m15_adx:.1f} · M5 RSI {m5_rsi:.1f})"
            ),
            order_type="MARKET",
            confluence_score=snap.score,
            metadata={
                "trade_mode": "scalp",
                "scalp_kind": scalp_kind,
                "strategy": strat_name,
                "strength_score": snap.score,
                "strength_regime": snap.regime,
                "m15_adx": snap.m15_adx,
                "m15_rsi": snap.m15_rsi,
                "m5_rsi": m5_rsi,
                "m5_atr": m5_atr,
                "m5_ema9": ema9,
                "m5_ema21": ema21,
                "h1_bias": snap.h1_bias,
            },
        )
