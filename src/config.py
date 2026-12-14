from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class DerivConfig:
    app_id: int | None = None
    ws_url: str = "wss://api.derivws.com/trading/v1/options/ws/public"
    request_count: int = 5000
    request_delay_sec: float = 1.0
    max_retries: int = 6


@dataclass(frozen=True)
class SymbolConfig:
    symbol: str
    name: str
    spread: float
    slippage: float = 0.0
    commission_per_unit: float = 0.0
    point_value: float = 1.0
    min_size: float = 0.01
    size_step: float = 0.01
    session_start_utc: int | None = None  # Inclusive UTC hour (0-23), None = 24/7
    session_end_utc: int | None = None    # Exclusive UTC hour (1-24), None = 24/7


@dataclass(frozen=True)
class LSFConfig:
    atr_period: int = 14
    h1_pivot_left: int = 3
    h1_pivot_right: int = 3
    m15_pivot_left: int = 3
    m15_pivot_right: int = 3
    m5_pivot_left: int = 2
    m5_pivot_right: int = 2
    require_h1_bias: bool = True
    use_h1_ema_filter: bool = True
    h1_ema_fast: int = 20
    h1_ema_slow: int = 50
    use_session_filter: bool = True
    eq_tolerance_atr: float = 0.15
    max_active_pools: int = 20
    sweep_validity_m5_bars: int = 6
    min_sweep_wick_ratio: float = 0.25
    min_displacement_atr: float = 1.0
    min_body_ratio: float = 0.50
    require_fvg: bool = False
    entry_mode: str = "LIMIT_RETRACE"     # "MARKET" or "LIMIT_RETRACE"
    retrace_ratio: float = 0.50           # Pullback ratio into displacement candle/FVG (0.50 = midpoint)
    limit_expiry_m5_bars: int = 6         # Cancel unfilled limit order after 6 M5 bars (30m)
    min_confluence_score: int = 75        # 0-100 setup grade threshold
    sl_buffer_atr: float = 0.20
    max_sl_atr: float = 6.0
    min_sl_atr: float = 0.5


@dataclass(frozen=True)
class TradeManagementConfig:
    tp1_r: float = 1.5
    tp1_close_pct: float = 0.50
    move_sl_to_be_at_tp1: bool = True
    tp2_r: float = 3.0


@dataclass(frozen=True)
class RiskConfig:
    risk_per_trade_pct: float = 1.0
    min_rr_ratio: float = 1.5
    daily_loss_lock_pct: float = 3.0
    max_drawdown_kill_pct: float = 10.0
    max_open_trades_per_symbol: int = 1
    max_total_open_trades: int = 3


@dataclass(frozen=True)
class AppConfig:
    deriv: DerivConfig = field(default_factory=DerivConfig)
    symbols: dict[str, SymbolConfig] = field(default_factory=dict)
    lsf: LSFConfig = field(default_factory=LSFConfig)
    trade_management: TradeManagementConfig = field(default_factory=TradeManagementConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)

    def get_symbol(self, symbol: str) -> SymbolConfig:
        if symbol not in self.symbols:
            raise KeyError(
                f"Symbol '{symbol}' not configured. Available: {sorted(self.symbols.keys())}"
            )
        return self.symbols[symbol]


def load_config(path: str | Path = "config/default_strategy.yaml") -> AppConfig:
    cfg_path = Path(path)
    if not cfg_path.exists():
        raise FileNotFoundError(f"Strategy config not found: {cfg_path}")

    with cfg_path.open("r", encoding="utf-8") as f:
        raw: dict[str, Any] = yaml.safe_load(f) or {}

    deriv_cfg = DerivConfig(**raw.get("deriv", {}))
    lsf_cfg = LSFConfig(**raw.get("lsf", {}))
    tm_cfg = TradeManagementConfig(**raw.get("trade_management", {}))
    risk_cfg = RiskConfig(**raw.get("risk", {}))

    symbols_cfg: dict[str, SymbolConfig] = {}
    for sym, sym_raw in (raw.get("symbols") or {}).items():
        symbols_cfg[sym] = SymbolConfig(symbol=sym, **sym_raw)

    return AppConfig(
        deriv=deriv_cfg,
        symbols=symbols_cfg,
        lsf=lsf_cfg,
        trade_management=tm_cfg,
        risk=risk_cfg,
    )
