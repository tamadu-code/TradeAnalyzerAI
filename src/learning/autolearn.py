from __future__ import annotations

import json
import logging
import math
import os
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

WAT = timezone(timedelta(hours=1))
logger = logging.getLogger(__name__)

from src.backtest.metrics import compute_metrics
from src.backtest.optimizer import (
    WalkForwardCandidate,
    _split_candles,
    run_fx_breakout_walk_forward,
    run_fx_trend_walk_forward,
    run_h4_breakout_retest_walk_forward,
    run_mt5_mean_reversion_walk_forward,
    run_mt5_squeeze_walk_forward,
    run_mt5_supertrend_walk_forward,
    run_mt5_trendline_walk_forward,
    run_walk_forward_sweep,
)
from src.backtest.simulator import BacktestSimulator
from src.config import AppConfig, TradeManagementConfig
from src.data.deriv_client import DerivCandleFetcher
from src.data.storage import (
    DEFAULT_CACHE_DIR,
    cache_path,
    dataframe_to_candles,
    load_candles,
    resample_m5_to_htf,
    save_candles,
)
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
    MT5DonchianBreakoutConfig,
    MT5DonchianBreakoutEngine,
    MT5SuperTrendEngine,
    MT5TrendlineConfig,
    MT5TrendlineEngine,
    MultiStrategyEnsembleEngine,
)
from src.learning.analyzer import (
    MEMORY_PATH,
    analyze_trades,
    collect_trade_history,
    compute_live_guardrails,
)
from src.learning.trade_dna import TradeDNARecorder

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LEARNED_STATE_PATH = PROJECT_ROOT / "data" / "learned_profiles.json"

# Hardcoded safety bounds — autonomous learning can NEVER exceed these or touch Layer 3 Risk
ALLOWED_SCORE_MIN = 70
ALLOWED_SCORE_MAX = 90
ALLOWED_TP2_VALUES = (1.5, 2.0, 2.5, 3.0)
ALLOWED_FX_SL_MODES = ("RANGE_MID", "OPPOSITE_RANGE")
ALLOWED_FX_ENTRY_MODES = ("MARKET", "LIMIT_RETEST")
ALLOWED_TL_MODES = ("BOUNCE", "BREAKOUT", "BOTH")

# Statistical walk-forward promotion gates (identical rigor across every market & strategy)
MIN_OOS_TRADES = 8
MIN_OOS_PF = 1.15
MIN_IS_PF = 1.10
MAX_OOS_DD_PCT = 12.0
TOP_IS_CANDIDATES_TO_VALIDATE = 3


def is_forex_symbol(symbol: str) -> bool:
    return symbol.lower().startswith("frx")


def _safe_pf(pf: float) -> float:
    return 10.0 if (not math.isfinite(pf) or pf > 10.0) else float(pf)


def _passes_oos_gate(cand: WalkForwardCandidate) -> bool:
    """Strict out-of-sample verification gate: prevents 1-trade lucky promotions & losing edges."""
    ins = cand.in_sample
    oos = cand.out_of_sample
    oos_pf = _safe_pf(oos.profit_factor)
    ins_pf = _safe_pf(ins.profit_factor)
    return (
        oos.total_trades >= MIN_OOS_TRADES
        and oos_pf >= MIN_OOS_PF
        and ins_pf >= MIN_IS_PF
        and oos.max_drawdown_pct <= MAX_OOS_DD_PCT
    )


def _select_best_candidate(cands: list[WalkForwardCandidate]) -> tuple[WalkForwardCandidate, bool]:
    """Validate up to top-3 in-sample candidates against the strict OOS gate."""
    shortlist = cands[:TOP_IS_CANDIDATES_TO_VALIDATE]
    for cand in shortlist:
        if _passes_oos_gate(cand):
            return cand, True
    return cands[0], False


def _oos_portfolio_score(cand: WalkForwardCandidate) -> float:
    """Rank passing strategies by OOS net return * sqrt(PF) so weekly expectancy & quality both matter."""
    oos = cand.out_of_sample
    pf = _safe_pf(oos.profit_factor)
    return max(0.0, oos.expectancy_r * math.sqrt(max(oos.total_trades, 1))) * math.sqrt(max(pf, 0.1))


class AutonomousLearner:
    """Bounded, Walk-Forward-Verified Multi-Strategy Autonomous Self-Learning Manager.

    Automatically competes all inbuilt MT5 strategies per market:
      - `mt5_trendline` (Automated Support/Resistance Trendline Bounce & Breakout)
      - `mt5_mean_reversion` (MT5 Bollinger Bands + RSI + ADX Range Filter)
      - `mt5_squeeze_macd` (MT5 Bollinger/Keltner Volatility Squeeze + MACD)
      - `forex_trend_pullback` (H4 EMA/ADX + H1/M15 Pullback Continuation)
      - `forex_asian_breakout` (London/NY Asian Compression Breakout, FX/Gold)
      - `lsf` (Liquidity, Structure, Flow, 24/7 Synthetics/Crypto)

    Only promotes strategies that strictly pass `>= 8` OOS trades, `OOS PF >= 1.15`,
    `IS PF >= 1.10`, and `OOS Max DD <= 12%`, while keeping Layer 3 Risk strictly immutable.
    """

    def __init__(
        self,
        state_path: Path = LEARNED_STATE_PATH,
        cache_dir: Path | None = None,
        memory_path: Path = MEMORY_PATH,
    ) -> None:
        self.state_path = state_path
        self.cache_dir = cache_dir or (PROJECT_ROOT / DEFAULT_CACHE_DIR)
        self.memory_path = memory_path
        self.enabled: bool = True
        self.profiles: dict[str, dict[str, Any]] = {}
        self.history: list[dict[str, Any]] = []
        self.live_guardrails: dict[str, Any] = {
            "live_trades_total": 0,
            "blocked_directions": [],
            "blocked_hours": [],
            "drift_throttled_symbols": [],
            "live_stats": {},
        }
        self.dna_tweaks: dict[str, Any] = {
            "total_recorded": 0,
            "total_closed_diagnosed": 0,
            "diagnosis_counts": {},
            "symbol_tweaks": {},
            "dna_lessons": [],
        }
        self.dna_recorder = TradeDNARecorder()
        self.last_run_utc: str | None = None
        self.last_run_epoch: float = 0.0
        self.running: bool = False
        self.progress_pct: float = 0.0
        self.progress_message: str = ""
        self.current_symbol: str | None = None
        self._load()

    def _load(self) -> None:
        if not self.state_path.exists():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.enabled = bool(raw.get("enabled", True))
            self.profiles = dict(raw.get("profiles", {}))
            self.history = list(raw.get("history", []))
            if isinstance(raw.get("live_guardrails"), dict):
                self.live_guardrails = dict(raw["live_guardrails"])
            if isinstance(raw.get("dna_tweaks"), dict):
                self.dna_tweaks = dict(raw["dna_tweaks"])
            self.last_run_utc = raw.get("last_run_utc")
            try:
                self.last_run_epoch = float(raw.get("last_run_epoch") or 0.0)
            except Exception:
                self.last_run_epoch = 0.0
        except Exception as exc:
            logger.warning("Failed to load learned state from %s: %s", self.state_path, exc)

    def _save(self) -> None:
        """Persist learned state atomically via temp file + os.replace."""
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {
                "enabled": self.enabled,
                "last_run_utc": self.last_run_utc,
                "last_run_epoch": self.last_run_epoch,
                "profiles": self.profiles,
                "live_guardrails": self.live_guardrails,
                "dna_tweaks": self.dna_tweaks,
                "history": self.history[:30],
            },
            indent=2,
        )
        tmp_path = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, self.state_path)

    async def refresh_stale_caches(
        self,
        base_config: AppConfig,
        symbols: list[str],
        months: int = 6,
        max_age_hours: float = 24.0,
    ) -> dict[str, str]:
        """Fetch fresh rolling M5 candles from Deriv into `self.cache_dir` for missing/stale symbols."""
        fetcher = DerivCandleFetcher(config=base_config.deriv)
        results: dict[str, str] = {}
        now = time.time()
        max_age_sec = max_age_hours * 3600.0

        valid_syms = [s for s in symbols if s in base_config.symbols]
        total = max(1, len(valid_syms))
        for idx, sym in enumerate(valid_syms, start=1):
            # Smooth yield: releases GIL briefly between markets so live candle ticks & trade orders never lag
            if idx > 1:
                time.sleep(0.25)
            self.current_symbol = sym
            c_file = cache_path(sym, "M5", self.cache_dir)
            if c_file.exists() and (now - c_file.stat().st_mtime) < max_age_sec:
                results[sym] = "fresh"
                continue
            self.progress_pct = round(3.0 + (idx / total) * 12.0, 1)
            self.progress_message = f"Downloading 6-month Deriv prices for {sym} ({idx}/{total})..."
            try:
                df = await fetcher.fetch_candles(symbol=sym, timeframe="M5", months=months)
                if not df.empty:
                    save_candles(df, sym, "M5", self.cache_dir)
                    results[sym] = f"refreshed ({len(df)} bars)"
                else:
                    results[sym] = "empty"
            except Exception as exc:
                logger.warning("Cache refresh failed for %s: %s", sym, exc)
                results[sym] = f"error: {exc}"
        return results

    def should_block_signal(
        self,
        symbol: str,
        direction: str,
        utc_hour: int,
        dna_context: dict[str, Any] | None = None,
    ) -> tuple[bool, str | None]:
        """Check live guardrails, OOS pause gate, and closed-trade DNA self-tweaks."""
        prof = self.profiles.get(symbol)
        if prof is not None and not prof.get("active", True):
            return (True, f"AUTO_PAUSED_OOS_{symbol}")

        # Closed-trade Trade DNA self-tweaks (bounded rules learned from real wins & losses)
        sym_tw = (self.dna_tweaks.get("symbol_tweaks") or {}).get(symbol) or {}
        if sym_tw and dna_context:
            dir_u = direction.upper()
            if sym_tw.get("require_h4_alignment"):
                h4_b = str(dna_context.get("h4_bias", "NEUTRAL")).upper()
                if h4_b in ("LONG", "SHORT") and h4_b != dir_u:
                    return (True, f"DNA_LEARNED_H4_LOCK ({dir_u} vs H4 {h4_b})")
            min_adx = float(sym_tw.get("min_adx", 0.0) or 0.0)
            adx_val = dna_context.get("adx")
            if min_adx > 0.0 and adx_val is not None and float(adx_val) < min_adx:
                return (True, f"DNA_LEARNED_ADX_GUARD (ADX {float(adx_val):.1f} < {min_adx:.0f})")
            if sym_tw.get("anti_chase_rsi") and dna_context.get("rsi") is not None:
                rsi_v = float(dna_context["rsi"])
                if (dir_u == "LONG" and rsi_v >= 68.0) or (dir_u == "SHORT" and rsi_v <= 32.0):
                    return (True, f"DNA_LEARNED_RSI_ANTI_CHASE (RSI {rsi_v:.1f})")

        now_ts = int(time.time())
        dir_u = direction.upper()
        for b in self.live_guardrails.get("blocked_directions", []):
            exp = b.get("expires_epoch")
            if isinstance(exp, (int, float)) and exp > 0 and now_ts >= int(exp):
                continue
            if b.get("symbol") == symbol and str(b.get("direction", "")).upper() == dir_u:
                return (
                    True,
                    f"LIVE_GUARD_MUTED_{symbol}_{dir_u} ({b.get('win_rate')}% WR / {b.get('avg_r')}R)",
                )
        for b in self.live_guardrails.get("blocked_hours", []):
            exp = b.get("expires_epoch")
            if isinstance(exp, (int, float)) and exp > 0 and now_ts >= int(exp):
                continue
            if b.get("symbol") == symbol and int(b.get("utc_hour", -1)) == utc_hour:
                return (
                    True,
                    f"LIVE_GUARD_MUTED_{symbol}_H{utc_hour:02d} ({b.get('win_rate')}% WR / {b.get('avg_r')}R)",
                )
        return (False, None)

    def effective_tp2_r(self, symbol: str, default_tp2_r: float = 2.0) -> float:
        """Return profile `tp2_r` adjusted by bounded Trade DNA learning (clamped to 1.5R..3.0R)."""
        prof = self.profiles.get(symbol) or {}
        base = float(prof.get("tp2_r", default_tp2_r))
        sym_tw = (self.dna_tweaks.get("symbol_tweaks") or {}).get(symbol) or {}
        delta = float(sym_tw.get("tp_delta_r", 0.0) or 0.0)
        return round(max(1.5, min(3.0, base + delta)), 2)

    def refresh_dna_tweaks(self) -> dict[str, Any]:
        """Recompute closed-trade DNA post-mortem tweaks and persist them."""
        self.dna_tweaks = self.dna_recorder.compute_dna_tweaks()
        self._save()
        return self.dna_tweaks

    def risk_multiplier_for(self, symbol: str) -> float:
        """Return 0.5x when live drift is detected, otherwise 1.0x (never exceeds 1.0x)."""
        if symbol in self.live_guardrails.get("drift_throttled_symbols", []):
            return 0.5
        return 1.0

    def run_learning_cycle(
        self,
        base_config: AppConfig,
        symbols: list[str],
        initial_balance: float = 1000.0,
        on_symbol_done: Any = None,
    ) -> dict[str, Any]:
        """Run a full multi-strategy autonomous review + guardrail update + incremental walk-forward cycle."""
        now_utc = datetime.now(tz=WAT).strftime("%Y-%m-%d %I:%M %p WAT")
        trades = collect_trade_history(memory_path=self.memory_path)
        attribution = analyze_trades(trades)
        staged_guardrails = compute_live_guardrails(trades)
        self.live_guardrails = staged_guardrails
        self.dna_tweaks = self.dna_recorder.compute_dna_tweaks()
        staged_profiles = dict(self.profiles)
        staged_history = list(self.history)
        adaptations: list[dict[str, Any]] = []

        valid_syms = [s for s in symbols if s in base_config.symbols]
        total_syms = max(1, len(valid_syms))

        for idx, sym in enumerate(valid_syms, start=1):
            # Smooth yield: releases GIL briefly between markets so live candle ticks & trade orders never lag
            if idx > 1:
                time.sleep(0.25)
            self.current_symbol = sym
            self.progress_pct = round(15.0 + ((idx - 1) / total_syms) * 82.0, 1)
            self.progress_message = f"Optimizing {idx}/{total_syms}: {sym} across 6 MT5 strategies..."

            c_file = cache_path(sym, "M5", self.cache_dir)
            if not c_file.exists():
                continue

            m5_df = load_candles(sym, "M5", self.cache_dir)
            if len(m5_df) < 500:
                continue
            m15_df = resample_m5_to_htf(m5_df, "M15")
            h1_df = resample_m5_to_htf(m5_df, "H1")
            m5_c = dataframe_to_candles(m5_df, "M5")
            m15_c = dataframe_to_candles(m15_df, "M15")
            h1_c = dataframe_to_candles(h1_df, "H1")

            new_prof, event = self._adapt_symbol_multi_strategy(
                base_config, sym, m5_c, m15_c, h1_c, initial_balance, now_utc, staged_profiles.get(sym)
            )
            if new_prof is not None:
                staged_profiles[sym] = new_prof
                self.profiles[sym] = new_prof
            if event is not None:
                adaptations.append(event)
                staged_history.insert(0, event)
                self.history = staged_history[:30]
            # Persist incrementally after each market finishes so progress is never lost
            self.last_run_utc = now_utc
            self.last_run_epoch = time.time()
            self._save()
            if on_symbol_done is not None and new_prof is not None:
                try:
                    on_symbol_done(sym, new_prof)
                except Exception:
                    pass

        self.profiles = staged_profiles
        self.history = staged_history[:30]
        self.last_run_utc = now_utc
        self.last_run_epoch = time.time()
        self.progress_pct = 100.0
        self.current_symbol = None
        self.progress_message = f"Completed {len(valid_syms)} markets at {now_utc}"
        self._save()

        return {
            "last_run_utc": self.last_run_utc,
            "enabled": self.enabled,
            "attribution": attribution,
            "live_guardrails": self.live_guardrails,
            "profiles": self.profiles,
            "latest_adaptations": adaptations,
            "history": self.history[:20],
        }

    def _adapt_symbol_multi_strategy(
        self,
        base_config: AppConfig,
        sym: str,
        m5_c: list,
        m15_c: list,
        h1_c: list,
        initial_balance: float,
        now_utc: str,
        prev: dict[str, Any] | None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Compete all applicable inbuilt MT5 strategies on `sym` and promote the strongest OOS winner."""
        is_fx = is_forex_symbol(sym)
        sweeps: list[tuple[str, list[WalkForwardCandidate]]] = [
            ("mt5_trendline", run_mt5_trendline_walk_forward(base_config, sym, m5_c, m15_c, h1_c, initial_balance)),
            ("mt5_mean_reversion", run_mt5_mean_reversion_walk_forward(base_config, sym, m5_c, m15_c, h1_c, initial_balance)),
            ("mt5_squeeze_macd", run_mt5_squeeze_walk_forward(base_config, sym, m5_c, m15_c, h1_c, initial_balance)),
            ("mt5_supertrend", run_mt5_supertrend_walk_forward(base_config, sym, m5_c, m15_c, h1_c, initial_balance)),
            ("h4_breakout_retest", run_h4_breakout_retest_walk_forward(base_config, sym, m5_c, m15_c, h1_c, initial_balance)),
            ("forex_trend_pullback", run_fx_trend_walk_forward(base_config, sym, m5_c, m15_c, h1_c, initial_balance, allow_partial_be=False)),
        ]
        if is_fx:
            sweeps.append(
                ("forex_asian_breakout", run_fx_breakout_walk_forward(base_config, sym, m5_c, m15_c, h1_c, initial_balance, allow_partial_be=False))
            )
        else:
            sweeps.append(
                ("lsf", run_walk_forward_sweep(base_config, sym, m5_c, m15_c, h1_c, initial_balance))
            )

        evaluated: list[tuple[str, WalkForwardCandidate, bool]] = []
        for strat_name, cands in sweeps:
            if not cands:
                continue
            best, passed = _select_best_candidate(cands)
            evaluated.append((strat_name, best, passed))

        if not evaluated:
            return None, None

        passing = [row for row in evaluated if row[2]]
        if passing:
            passing.sort(key=lambda r: _oos_portfolio_score(r[1]), reverse=True)
            win_strat, best, passed_gate = passing[0]
        else:
            evaluated.sort(key=lambda r: _safe_pf(r[1].out_of_sample.profit_factor), reverse=True)
            win_strat, best, passed_gate = evaluated[0]

        p = best.params
        oos = best.out_of_sample
        ins = best.in_sample
        oos_pf = _safe_pf(oos.profit_factor)
        ins_pf = _safe_pf(ins.profit_factor)
        tp2 = float(p.get("tp2_r", 2.0)) if float(p.get("tp2_r", 2.0)) in ALLOWED_TP2_VALUES else 2.0
        kz_start, kz_end = (7, 17) if is_fx else (0, 24)

        new_profile: dict[str, Any] = {
            "symbol": sym,
            "strategy": win_strat,
            "tp1_r": min(1.5, tp2 * 0.5),
            "tp1_close_pct": 0.0,
            "partial_be": False,
            "tp2_r": tp2,
            "killzone_start_utc": kz_start,
            "killzone_end_utc": kz_end,
            "active": passed_gate,
            "in_sample_trades": ins.total_trades,
            "in_sample_wr": round(ins.win_rate_pct, 1),
            "in_sample_pf": round(ins_pf, 2),
            "oos_trades": oos.total_trades,
            "oos_wr": round(oos.win_rate_pct, 1),
            "oos_pf": round(oos_pf, 2),
            "oos_max_dd": round(oos.max_drawdown_pct, 2),
            "updated_utc": now_utc,
            "updated_epoch": int(time.time()),
        }

        if win_strat == "mt5_trendline":
            mode = str(p.get("mode", "BOTH")) if str(p.get("mode", "BOTH")) in ALLOWED_TL_MODES else "BOTH"
            t_tf = str(p.get("trend_tf", "H1")).upper() if str(p.get("trend_tf", "H1")).upper() in ("H1", "H4") else "H1"
            new_profile.update({"mode": mode, "use_h1_trend_filter": bool(p.get("use_h1_trend_filter", True)), "trend_tf": t_tf})
            strat_desc = f"MT5 Trendline ({mode}, {t_tf})"
        elif win_strat == "mt5_supertrend":
            t_tf = str(p.get("trend_tf", "H4")).upper() if str(p.get("trend_tf", "H4")).upper() in ("H1", "H4") else "H4"
            new_profile.update({
                "trend_tf": t_tf,
                "atr_mult": float(p.get("atr_mult", 3.0)),
                "min_h4_adx": float(p.get("min_h4_adx", 0.0)),
            })
            strat_desc = f"SuperTrend ({t_tf}, {new_profile['atr_mult']}x)"
        elif win_strat == "h4_breakout_retest":
            r_tf = str(p.get("retest_tf", "H4")).upper()
            if r_tf not in ("H4", "H1", "M15", "M5"):
                r_tf = "H4"
            new_profile.update({
                "retest_tf": r_tf,
                "use_h4_trend_filter": bool(p.get("use_h4_trend_filter", True)),
                "break_min_body_atr": float(p.get("break_min_body_atr", 0.40)),
            })
            strat_desc = f"H4 Breakout & {r_tf} Retest"
        elif win_strat == "mt5_mean_reversion":
            new_profile.update({
                "rsi_oversold": float(p.get("rsi_oversold", 30.0)),
                "rsi_overbought": float(p.get("rsi_overbought", 70.0)),
                "max_h4_adx": float(p.get("max_h4_adx", 25.0)),
            })
            strat_desc = f"MT5 BB+RSI ({int(new_profile['rsi_oversold'])}/{int(new_profile['rsi_overbought'])})"
        elif win_strat == "mt5_squeeze_macd":
            new_profile.update({
                "use_h1_trend_filter": bool(p.get("use_h1_trend_filter", True)),
                "min_squeeze_bars": int(p.get("min_squeeze_bars", 3)),
            })
            strat_desc = f"MT5 Squeeze+MACD ({new_profile['min_squeeze_bars']}b)"
        elif win_strat == "forex_trend_pullback":
            entry_tf = str(p.get("entry_tf", "H1")) if str(p.get("entry_tf", "H1")) in ("H1", "M15") else "H1"
            new_profile.update({"entry_tf": entry_tf, "min_h4_adx": float(p.get("min_h4_adx", 0.0))})
            strat_desc = f"MT5 Trend Pullback ({entry_tf})"
        elif win_strat == "forex_asian_breakout":
            entry_mode = str(p.get("entry_mode", "LIMIT_RETEST")) if str(p.get("entry_mode", "LIMIT_RETEST")) in ALLOWED_FX_ENTRY_MODES else "LIMIT_RETEST"
            sl_mode = str(p.get("sl_mode", "RANGE_MID")) if str(p.get("sl_mode", "RANGE_MID")) in ALLOWED_FX_SL_MODES else "RANGE_MID"
            new_profile.update({
                "entry_mode": entry_mode,
                "use_h4_trend_filter": bool(p.get("use_h4_trend", False)),
                "max_asian_range_atr": max(0.45, min(0.80, float(p.get("max_asian_atr", 0.75)))),
                "sl_mode": sl_mode,
            })
            strat_desc = f"FX Asian Breakout ({entry_mode})"
        else:
            score = max(ALLOWED_SCORE_MIN, min(ALLOWED_SCORE_MAX, int(p.get("min_confluence_score", 75))))
            new_profile.update({
                "entry_mode": str(p.get("entry_mode", "LIMIT_RETRACE")),
                "use_h1_ema_filter": bool(p.get("use_h1_ema_filter", True)),
                "min_confluence_score": score,
            })
            strat_desc = f"L.S.F. ({new_profile['entry_mode']}, {score}%)"

        # Smart Top-2 Ensemble Gate: only add the #2 passing strategy when Top-2 strictly beats Top-1 OOS!
        if passed_gate and len(passing) >= 2:
            sec_strat, sec_cand, _ = passing[1]
            sec_params = dict(sec_cand.params)
            try:
                _, oos_m5, _, oos_m15, _, oos_h1 = _split_candles(m5_c, m15_c, h1_c, 0.65)
                eng1 = self.build_child_engine(base_config, sym, win_strat, new_profile)
                eng2 = self.build_child_engine(base_config, sym, sec_strat, sec_params)
                ens = MultiStrategyEnsembleEngine([(win_strat, eng1), (sec_strat, eng2)])
                ens_tm = TradeManagementConfig(tp1_r=min(1.5, tp2 * 0.5), tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=tp2)
                ens_res = BacktestSimulator(replace(base_config, trade_management=ens_tm), sym, initial_balance, custom_engine=ens).run(oos_m5, oos_m15, oos_h1)
                ens_m = compute_metrics(ens_res)
                ens_pf = _safe_pf(ens_m.profit_factor)
                if (
                    ens_m.net_pnl > oos.net_pnl
                    and ens_pf >= 1.30
                    and ens_m.max_drawdown_pct <= MAX_OOS_DD_PCT
                    and ens_m.total_trades >= MIN_OOS_TRADES
                ):
                    new_profile["secondary_strategy"] = sec_strat
                    new_profile["secondary_params"] = sec_params
                    new_profile["ensemble_mode"] = "SMART_TOP2"
                    new_profile["oos_trades"] = ens_m.total_trades
                    new_profile["oos_wr"] = round(ens_m.win_rate_pct, 1)
                    new_profile["oos_pf"] = round(ens_pf, 2)
                    new_profile["oos_max_dd"] = round(ens_m.max_drawdown_pct, 2)
                    oos = ens_m
                    strat_desc = f"Smart Top-2: {strat_desc} + {sec_strat}"
            except Exception as ens_exc:
                logger.warning("Smart Top-2 ensemble evaluation skipped for %s: %s", sym, ens_exc)

        changed = (
            (prev is None)
            or (prev.get("strategy") != win_strat)
            or (prev.get("secondary_strategy") != new_profile.get("secondary_strategy"))
            or (prev.get("active") != passed_gate)
            or (prev.get("tp2_r") != tp2)
        )
        if passed_gate:
            msg = (
                f"{sym}: Auto-verified {strat_desc}, Target {tp2}R "
                f"(Unseen test: {oos.total_trades} trades, {new_profile['oos_wr']}% WR, PF {new_profile['oos_pf']}, DD {new_profile['oos_max_dd']}%)."
            )
        else:
            msg = (
                f"{sym}: Auto-PAUSED (Best: {strat_desc} — {oos.total_trades} OOS trades, PF {new_profile['oos_pf']}, "
                f"DD {new_profile['oos_max_dd']}% — requires >={MIN_OOS_TRADES} trades & PF >={MIN_OOS_PF})."
            )

        return new_profile, {
            "utc": now_utc,
            "symbol": sym,
            "action": "PROMOTED" if passed_gate else "PAUSED",
            "changed": changed,
            "message": msg,
        }

    def apply_profile_to_config(self, base_config: AppConfig, symbol: str) -> AppConfig:
        """Return an AppConfig patched with the verified learned profile for `symbol` (Risk untouched)."""
        prof = self.profiles.get(symbol)
        if not prof:
            return base_config
        strat = prof.get("strategy", "lsf")
        if strat in ("forex_trend_pullback", "mt5_trendline", "mt5_mean_reversion", "mt5_squeeze_macd", "mt5_supertrend", "h4_breakout_retest"):
            new_tm = replace(
                base_config.trade_management,
                tp1_r=float(prof.get("tp1_r", 1.0)),
                tp1_close_pct=0.0,
                move_sl_to_be_at_tp1=False,
                tp2_r=float(prof.get("tp2_r", base_config.trade_management.tp2_r)),
            )
            return replace(base_config, trade_management=new_tm)
        if strat == "forex_asian_breakout" or is_forex_symbol(symbol):
            partial_be = bool(prof.get("partial_be", False))
            new_tm = replace(
                base_config.trade_management,
                tp1_r=float(prof.get("tp1_r", 0.85 if partial_be else 1.0)),
                tp1_close_pct=float(prof.get("tp1_close_pct", 0.60 if partial_be else 0.0)),
                move_sl_to_be_at_tp1=partial_be,
                tp2_r=float(prof.get("tp2_r", base_config.trade_management.tp2_r)),
            )
            return replace(base_config, trade_management=new_tm)

        new_lsf = replace(
            base_config.lsf,
            entry_mode=str(prof.get("entry_mode", base_config.lsf.entry_mode)),
            use_h1_ema_filter=bool(prof.get("use_h1_ema_filter", base_config.lsf.use_h1_ema_filter)),
            min_confluence_score=max(
                ALLOWED_SCORE_MIN,
                min(ALLOWED_SCORE_MAX, int(prof.get("min_confluence_score", base_config.lsf.min_confluence_score))),
            ),
        )
        new_tm = replace(
            base_config.trade_management,
            tp1_r=float(prof.get("tp1_r", base_config.trade_management.tp1_r)),
            tp1_close_pct=0.0,
            move_sl_to_be_at_tp1=False,
            tp2_r=float(prof.get("tp2_r", base_config.trade_management.tp2_r)),
        )
        return replace(base_config, lsf=new_lsf, trade_management=new_tm)

    def build_fx_breakout_config(
        self,
        symbol: str,
        defaults: dict[str, Any] | None = None,
    ) -> tuple[ForexAsianBreakoutConfig, TradeManagementConfig]:
        src = dict(defaults or {})
        if symbol in self.profiles and self.profiles[symbol].get("strategy") == "forex_asian_breakout":
            src.update(self.profiles[symbol])
        partial_be = bool(src.get("partial_be", False))
        tp2_r = float(src.get("tp2_r", 2.0))
        tp1_r = float(src.get("tp1_r", 0.85 if partial_be else 1.0))
        tp1_close_pct = float(src.get("tp1_close_pct", 0.60 if partial_be else 0.0))
        return (
            ForexAsianBreakoutConfig(
                entry_mode=str(src.get("entry_mode", "LIMIT_RETEST")),
                use_h4_trend_filter=bool(src.get("use_h4_trend_filter", False)),
                max_asian_range_atr=float(src.get("max_asian_range_atr", 0.75)),
                sl_mode=str(src.get("sl_mode", "RANGE_MID")),
            ),
            TradeManagementConfig(tp1_r=tp1_r, tp1_close_pct=tp1_close_pct, move_sl_to_be_at_tp1=partial_be, tp2_r=tp2_r),
        )

    def build_trend_pullback_config(
        self,
        symbol: str,
        defaults: dict[str, Any] | None = None,
    ) -> tuple[ForexTrendPullbackConfig, TradeManagementConfig]:
        src = dict(defaults or {})
        if symbol in self.profiles and self.profiles[symbol].get("strategy") == "forex_trend_pullback":
            src.update(self.profiles[symbol])
        entry_tf = str(src.get("entry_tf", "H1"))
        if entry_tf not in ("H1", "M15"):
            entry_tf = "H1"
        is_fx = is_forex_symbol(symbol)
        tp2_r = float(src.get("tp2_r", 2.5))
        return (
            ForexTrendPullbackConfig(
                entry_tf=entry_tf,
                min_h4_adx=float(src.get("min_h4_adx", 0.0)),
                killzone_start_utc=int(src.get("killzone_start_utc", 7 if is_fx else 0)),
                killzone_end_utc=int(src.get("killzone_end_utc", 17 if is_fx else 24)),
            ),
            TradeManagementConfig(tp1_r=min(1.5, tp2_r * 0.5), tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=tp2_r),
        )

    def build_mt5_trendline_config(
        self,
        symbol: str,
        defaults: dict[str, Any] | None = None,
    ) -> tuple[MT5TrendlineConfig, TradeManagementConfig]:
        src = dict(defaults or {})
        if symbol in self.profiles and self.profiles[symbol].get("strategy") == "mt5_trendline":
            src.update(self.profiles[symbol])
        mode = str(src.get("mode", "BOTH")).upper()
        if mode not in ALLOWED_TL_MODES:
            mode = "BOTH"
        is_fx = is_forex_symbol(symbol)
        tp2_r = self.effective_tp2_r(symbol, float(src.get("tp2_r", 2.0)))
        t_tf = str(src.get("trend_tf", "H1")).upper()
        if t_tf not in ("H1", "H4"):
            t_tf = "H1"
        return (
            MT5TrendlineConfig(
                mode=mode,
                use_h1_trend_filter=bool(src.get("use_h1_trend_filter", True)),
                trend_tf=t_tf,
                killzone_start_utc=int(src.get("killzone_start_utc", 7 if is_fx else 0)),
                killzone_end_utc=int(src.get("killzone_end_utc", 17 if is_fx else 24)),
            ),
            TradeManagementConfig(tp1_r=min(1.5, tp2_r * 0.5), tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=tp2_r),
        )

    def build_mt5_mean_reversion_config(
        self,
        symbol: str,
        defaults: dict[str, Any] | None = None,
    ) -> tuple[MT5MeanReversionConfig, TradeManagementConfig]:
        src = dict(defaults or {})
        if symbol in self.profiles and self.profiles[symbol].get("strategy") == "mt5_mean_reversion":
            src.update(self.profiles[symbol])
        is_fx = is_forex_symbol(symbol)
        tp2_r = float(src.get("tp2_r", 2.0))
        return (
            MT5MeanReversionConfig(
                rsi_oversold=float(src.get("rsi_oversold", 30.0)),
                rsi_overbought=float(src.get("rsi_overbought", 70.0)),
                max_h4_adx=float(src.get("max_h4_adx", 25.0)),
                killzone_start_utc=int(src.get("killzone_start_utc", 7 if is_fx else 0)),
                killzone_end_utc=int(src.get("killzone_end_utc", 17 if is_fx else 24)),
            ),
            TradeManagementConfig(tp1_r=min(1.5, tp2_r * 0.5), tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=tp2_r),
        )

    def build_mt5_squeeze_config(
        self,
        symbol: str,
        defaults: dict[str, Any] | None = None,
    ) -> tuple[MT5SqueezeMACDConfig, TradeManagementConfig]:
        src = dict(defaults or {})
        if symbol in self.profiles and self.profiles[symbol].get("strategy") == "mt5_squeeze_macd":
            src.update(self.profiles[symbol])
        is_fx = is_forex_symbol(symbol)
        tp2_r = float(src.get("tp2_r", 2.0))
        return (
            MT5SqueezeMACDConfig(
                use_h1_trend_filter=bool(src.get("use_h1_trend_filter", True)),
                trend_tf=str(src.get("trend_tf", "H1")).upper() if str(src.get("trend_tf", "H1")).upper() in ("H1", "H4") else "H1",
                min_squeeze_bars=int(src.get("min_squeeze_bars", 3)),
                killzone_start_utc=int(src.get("killzone_start_utc", 7 if is_fx else 0)),
                killzone_end_utc=int(src.get("killzone_end_utc", 17 if is_fx else 24)),
            ),
            TradeManagementConfig(tp1_r=min(1.5, tp2_r * 0.5), tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=tp2_r),
        )

    def build_mt5_supertrend_config(
        self,
        symbol: str,
        defaults: dict[str, Any] | None = None,
    ) -> tuple[MT5SuperTrendConfig, TradeManagementConfig]:
        src = dict(defaults or {})
        if symbol in self.profiles and self.profiles[symbol].get("strategy") == "mt5_supertrend":
            src.update(self.profiles[symbol])
        is_fx = is_forex_symbol(symbol)
        tp2_r = self.effective_tp2_r(symbol, float(src.get("tp2_r", 2.5)))
        t_tf = str(src.get("trend_tf", "H4")).upper()
        if t_tf not in ("H1", "H4"):
            t_tf = "H4"
        return (
            MT5SuperTrendConfig(
                atr_mult=float(src.get("atr_mult", 3.0)),
                trend_tf=t_tf,
                min_h4_adx=float(src.get("min_h4_adx", 0.0)),
                killzone_start_utc=int(src.get("killzone_start_utc", 7 if is_fx else 0)),
                killzone_end_utc=int(src.get("killzone_end_utc", 17 if is_fx else 24)),
            ),
            TradeManagementConfig(tp1_r=min(1.5, tp2_r * 0.5), tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=tp2_r),
        )

    def build_h4_breakout_retest_config(
        self,
        symbol: str,
        defaults: dict[str, Any] | None = None,
    ) -> tuple[MT5H4BreakoutRetestConfig, TradeManagementConfig]:
        src = dict(defaults or {})
        if symbol in self.profiles and self.profiles[symbol].get("strategy") == "h4_breakout_retest":
            src.update(self.profiles[symbol])
        is_fx = is_forex_symbol(symbol)
        tp2_r = self.effective_tp2_r(symbol, float(src.get("tp2_r", 2.5)))
        r_tf = str(src.get("retest_tf", "H4")).upper()
        if r_tf not in ("H4", "H1", "M15", "M5"):
            r_tf = "H4"
        b_tf = str(src.get("break_tf", "H4")).upper()
        if b_tf not in ("H4", "H1", "M15", "M5"):
            b_tf = "H4"
        return (
            MT5H4BreakoutRetestConfig(
                retest_tf=r_tf,
                break_tf=b_tf,
                use_h4_trend_filter=bool(src.get("use_h4_trend_filter", True)),
                require_h1_align=bool(src.get("require_h1_align", False)),
                break_min_body_atr=float(src.get("break_min_body_atr", 0.40)),
                fast_break_margin_atr=float(src.get("fast_break_margin_atr", 0.25)),
                fast_break_min_body_atr=float(src.get("fast_break_min_body_atr", 0.50)),
                fast_retest_tol_atr=float(src.get("fast_retest_tol_atr", 0.40)),
                fast_max_pierce_atr=float(src.get("fast_max_pierce_atr", 0.80)),
                fast_retest_window_bars=int(src.get("fast_retest_window_bars", 12)),
                killzone_start_utc=int(src.get("killzone_start_utc", 7 if is_fx else 0)),
                killzone_end_utc=int(src.get("killzone_end_utc", 17 if is_fx else 24)),
            ),
            TradeManagementConfig(tp1_r=min(1.5, tp2_r * 0.5), tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=tp2_r),
        )

    def build_child_engine(
        self,
        base_config: AppConfig,
        symbol: str,
        strategy: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        """Instantiate any single strategy engine from explicit params (used by Smart Top-2 Ensemble)."""
        src = dict(params or {})
        is_fx = is_forex_symbol(symbol)
        kz_s = int(src.get("killzone_start_utc", 7 if is_fx else 0))
        kz_e = int(src.get("killzone_end_utc", 17 if is_fx else 24))
        tp2_r = self.effective_tp2_r(symbol, float(src.get("tp2_r", 2.0)))
        tm = TradeManagementConfig(tp1_r=min(1.5, tp2_r * 0.5), tp1_close_pct=0.0, move_sl_to_be_at_tp1=False, tp2_r=tp2_r)

        if strategy == "mt5_trendline":
            mode = str(src.get("mode", "BOTH")).upper()
            if mode not in ALLOWED_TL_MODES:
                mode = "BOTH"
            t_tf = str(src.get("trend_tf", "H1")).upper()
            if t_tf not in ("H1", "H4"):
                t_tf = "H1"
            return MT5TrendlineEngine(
                symbol=symbol,
                config=MT5TrendlineConfig(
                    mode=mode,
                    use_h1_trend_filter=bool(src.get("use_h1_trend_filter", True)),
                    trend_tf=t_tf,
                    killzone_start_utc=kz_s,
                    killzone_end_utc=kz_e,
                ),
                tm_config=tm,
            )
        if strategy == "mt5_donchian_breakout":
            return MT5DonchianBreakoutEngine(
                symbol=symbol,
                config=MT5DonchianBreakoutConfig(
                    period=int(src.get("period", 20)),
                    sl_atr_mult=float(src.get("sl_atr_mult", 1.5)),
                    killzone_start_utc=kz_s,
                    killzone_end_utc=kz_e,
                ),
                tm_config=tm,
            )
        if strategy == "mt5_mean_reversion":
            return MT5MeanReversionEngine(
                symbol=symbol,
                config=MT5MeanReversionConfig(
                    rsi_oversold=float(src.get("rsi_oversold", 30.0)),
                    rsi_overbought=float(src.get("rsi_overbought", 70.0)),
                    max_h4_adx=float(src.get("max_h4_adx", 25.0)),
                    killzone_start_utc=kz_s,
                    killzone_end_utc=kz_e,
                ),
                tm_config=tm,
            )
        if strategy == "mt5_squeeze_macd":
            t_tf = str(src.get("trend_tf", "H1")).upper()
            if t_tf not in ("H1", "H4"):
                t_tf = "H1"
            return MT5SqueezeMACDEngine(
                symbol=symbol,
                config=MT5SqueezeMACDConfig(
                    use_h1_trend_filter=bool(src.get("use_h1_trend_filter", True)),
                    trend_tf=t_tf,
                    min_squeeze_bars=int(src.get("min_squeeze_bars", 3)),
                    killzone_start_utc=kz_s,
                    killzone_end_utc=kz_e,
                ),
                tm_config=tm,
            )
        if strategy == "mt5_supertrend":
            t_tf = str(src.get("trend_tf", "H4")).upper()
            if t_tf not in ("H1", "H4"):
                t_tf = "H4"
            return MT5SuperTrendEngine(
                symbol=symbol,
                config=MT5SuperTrendConfig(
                    atr_mult=float(src.get("atr_mult", 3.0)),
                    trend_tf=t_tf,
                    min_h4_adx=float(src.get("min_h4_adx", 0.0)),
                    killzone_start_utc=kz_s,
                    killzone_end_utc=kz_e,
                ),
                tm_config=tm,
            )
        if strategy == "h4_breakout_retest":
            r_tf = str(src.get("retest_tf", "H4")).upper()
            if r_tf not in ("H4", "H1", "M15", "M5"):
                r_tf = "H4"
            b_tf = str(src.get("break_tf", "H4")).upper()
            if b_tf not in ("H4", "H1", "M15", "M5"):
                b_tf = "H4"
            return MT5H4BreakoutRetestEngine(
                symbol=symbol,
                config=MT5H4BreakoutRetestConfig(
                    retest_tf=r_tf,
                    break_tf=b_tf,
                    use_h4_trend_filter=bool(src.get("use_h4_trend_filter", True)),
                    require_h1_align=bool(src.get("require_h1_align", False)),
                    break_min_body_atr=float(src.get("break_min_body_atr", 0.40)),
                    fast_break_margin_atr=float(src.get("fast_break_margin_atr", 0.25)),
                    fast_break_min_body_atr=float(src.get("fast_break_min_body_atr", 0.50)),
                    fast_retest_tol_atr=float(src.get("fast_retest_tol_atr", 0.40)),
                    fast_max_pierce_atr=float(src.get("fast_max_pierce_atr", 0.80)),
                    fast_retest_window_bars=int(src.get("fast_retest_window_bars", 12)),
                    killzone_start_utc=kz_s,
                    killzone_end_utc=kz_e,
                ),
                tm_config=tm,
            )
        if strategy == "forex_trend_pullback":
            e_tf = str(src.get("entry_tf", "H1"))
            if e_tf not in ("H1", "M15"):
                e_tf = "H1"
            return ForexTrendPullbackEngine(
                symbol=symbol,
                config=ForexTrendPullbackConfig(
                    entry_tf=e_tf,
                    min_h4_adx=float(src.get("min_h4_adx", 0.0)),
                    killzone_start_utc=kz_s,
                    killzone_end_utc=kz_e,
                ),
                tm_config=tm,
            )
        if strategy == "forex_asian_breakout":
            return ForexAsianBreakoutEngine(
                symbol=symbol,
                config=ForexAsianBreakoutConfig(
                    entry_mode=str(src.get("entry_mode", "LIMIT_RETEST")),
                    use_h4_trend_filter=bool(src.get("use_h4_trend_filter", src.get("use_h4_trend", False))),
                    max_asian_range_atr=float(src.get("max_asian_range_atr", src.get("max_asian_atr", 0.75))),
                    sl_mode=str(src.get("sl_mode", "RANGE_MID")),
                ),
                tm_config=tm,
            )
        sym_cfg = base_config.get_symbol(symbol)
        lsf_cfg = replace(
            base_config.lsf,
            entry_mode=str(src.get("entry_mode", base_config.lsf.entry_mode)),
            use_h1_ema_filter=bool(src.get("use_h1_ema_filter", base_config.lsf.use_h1_ema_filter)),
            min_confluence_score=max(
                ALLOWED_SCORE_MIN,
                min(ALLOWED_SCORE_MAX, int(src.get("min_confluence_score", base_config.lsf.min_confluence_score))),
            ),
        )
        return LSFEngine(symbol=symbol, lsf_config=lsf_cfg, tm_config=tm, session_start_utc=sym_cfg.session_start_utc, session_end_utc=sym_cfg.session_end_utc)
