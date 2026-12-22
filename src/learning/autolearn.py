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

from src.backtest.optimizer import (
    WalkForwardCandidate,
    run_fx_breakout_walk_forward,
    run_walk_forward_sweep,
)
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
from src.engine.forex_strategies import ForexAsianBreakoutConfig
from src.learning.analyzer import (
    MEMORY_PATH,
    analyze_trades,
    collect_trade_history,
    compute_live_guardrails,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LEARNED_STATE_PATH = PROJECT_ROOT / "data" / "learned_profiles.json"

# Hardcoded safety bounds — autonomous learning can NEVER exceed these or touch Layer 3 Risk
ALLOWED_SCORE_MIN = 70
ALLOWED_SCORE_MAX = 90
ALLOWED_TP2_VALUES = (1.5, 2.0, 2.5, 3.0)
ALLOWED_FX_SL_MODES = ("RANGE_MID", "OPPOSITE_RANGE")
ALLOWED_FX_ENTRY_MODES = ("MARKET", "LIMIT_RETEST")

# Statistical walk-forward promotion gates (identical rigor for Synthetics, Crypto & Forex)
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
    """Validate up to top-3 in-sample candidates against the strict OOS gate.

    Avoids the single-candidate cliff where an overfitted #1 IS config causes a good symbol
    to be paused when the #2 robust IS config passes OOS cleanly.
    """
    shortlist = cands[:TOP_IS_CANDIDATES_TO_VALIDATE]
    for cand in shortlist:
        if _passes_oos_gate(cand):
            return cand, True
    return cands[0], False


class AutonomousLearner:
    """Bounded, Walk-Forward-Verified Autonomous Self-Learning Manager.

    Covers both 24/7 Deriv Synthetic Indices / Crypto (`LSFEngine`) and Forex majors
    (`ForexAsianBreakoutEngine`):
    1. Refreshes stale rolling 6-month M5 candle caches from Deriv into `/app/data/cache/`.
    2. Computes rolling, self-recovering live-trade guardrails from closed demo trades
       (`data/trade_memory.jsonl`): mutes losing (symbol, direction/hour) buckets with a
       14-day recovery cooldown and throttles size to 0.5x on live drift.
    3. Runs strict 65/35 walk-forward validation aligned 1:1 with live Deriv single-SL/TP
       execution, requiring `>= 8` OOS trades, `OOS PF >= 1.15`, `IS PF >= 1.10`, and
       `OOS Max DD <= 12%`.
    4. Stages all profile updates and commits atomically (`os.replace`) so readers never see
       half-updated state or corrupted JSON.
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
        self.last_run_utc: str | None = None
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
            self.last_run_utc = raw.get("last_run_utc")
        except Exception as exc:
            logger.warning("Failed to load learned state from %s: %s", self.state_path, exc)

    def _save(self) -> None:
        """Persist learned state atomically via temp file + os.replace."""
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {
                "enabled": self.enabled,
                "last_run_utc": self.last_run_utc,
                "profiles": self.profiles,
                "live_guardrails": self.live_guardrails,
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

        for sym in symbols:
            if sym not in base_config.symbols:
                continue
            c_file = cache_path(sym, "M5", self.cache_dir)
            if c_file.exists() and (now - c_file.stat().st_mtime) < max_age_sec:
                results[sym] = "fresh"
                continue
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
    ) -> tuple[bool, str | None]:
        """Check whether live-trade feedback or walk-forward gate currently blocks this signal."""
        prof = self.profiles.get(symbol)
        if prof is not None and not prof.get("active", True):
            return (True, f"AUTO_PAUSED_OOS_{symbol}")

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
    ) -> dict[str, Any]:
        """Run a full autonomous review + live guardrail update + walk-forward adaptation cycle.

        All updates are staged locally and swapped atomically at cycle completion so concurrent
        API readers never observe partially updated profiles.
        """
        now_utc = datetime.now(tz=WAT).strftime("%Y-%m-%d %I:%M %p WAT")
        trades = collect_trade_history(memory_path=self.memory_path)
        attribution = analyze_trades(trades)
        staged_guardrails = compute_live_guardrails(trades)
        staged_profiles = dict(self.profiles)
        staged_history = list(self.history)
        adaptations: list[dict[str, Any]] = []

        for sym in symbols:
            if sym not in base_config.symbols:
                continue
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

            if is_forex_symbol(sym):
                new_prof, event = self._adapt_forex_symbol(
                    base_config, sym, m5_c, m15_c, h1_c, initial_balance, now_utc, staged_profiles.get(sym)
                )
            else:
                new_prof, event = self._adapt_lsf_symbol(
                    base_config, sym, m5_c, m15_c, h1_c, initial_balance, now_utc, staged_profiles.get(sym)
                )

            if new_prof is not None:
                staged_profiles[sym] = new_prof
            if event is not None:
                adaptations.append(event)
                staged_history.insert(0, event)

        # Atomic in-memory swap + atomic disk save
        self.live_guardrails = staged_guardrails
        self.profiles = staged_profiles
        self.history = staged_history[:30]
        self.last_run_utc = now_utc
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

    def _adapt_lsf_symbol(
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
        cands = run_walk_forward_sweep(
            base_config=base_config,
            symbol=sym,
            m5_candles=m5_c,
            m15_candles=m15_c,
            h1_candles=h1_c,
            initial_balance=initial_balance,
        )
        if not cands:
            return None, None

        best, passed_gate = _select_best_candidate(cands)
        p = best.params
        oos = best.out_of_sample
        ins = best.in_sample

        score = max(ALLOWED_SCORE_MIN, min(ALLOWED_SCORE_MAX, int(p["min_confluence_score"])))
        tp2 = float(p["tp2_r"]) if float(p["tp2_r"]) in ALLOWED_TP2_VALUES else 2.0
        tp1 = min(1.5, tp2 * 0.5)
        oos_pf = _safe_pf(oos.profit_factor)
        ins_pf = _safe_pf(ins.profit_factor)

        new_profile = {
            "symbol": sym,
            "strategy": "lsf",
            "entry_mode": str(p["entry_mode"]),
            "use_h1_ema_filter": bool(p["use_h1_ema_filter"]),
            "min_confluence_score": score,
            "tp1_r": tp1,
            "tp2_r": tp2,
            "active": passed_gate,
            "in_sample_trades": ins.total_trades,
            "in_sample_wr": round(ins.win_rate_pct, 1),
            "in_sample_pf": round(ins_pf, 2),
            "oos_trades": oos.total_trades,
            "oos_wr": round(oos.win_rate_pct, 1),
            "oos_pf": round(oos_pf, 2),
            "oos_max_dd": round(oos.max_drawdown_pct, 2),
            "updated_utc": now_utc,
        }

        changed = (prev is None) or any(
            prev.get(k) != new_profile[k]
            for k in ("entry_mode", "use_h1_ema_filter", "min_confluence_score", "tp2_r", "active")
        )

        if passed_gate:
            entry_plain = "Pullback Limit Entry" if new_profile["entry_mode"] == "LIMIT_RETRACE" else "Instant Market Entry"
            msg = (
                f"{sym}: Auto-verified & kept ACTIVE using {entry_plain}, "
                f"Min Confidence {score}%, Target {tp2}R "
                f"(Unseen test: {oos.total_trades} trades, {new_profile['oos_wr']}% WR, PF {new_profile['oos_pf']}, DD {new_profile['oos_max_dd']}%)."
            )
        else:
            msg = (
                f"{sym}: Auto-PAUSED (Unseen test: {oos.total_trades} trades, PF {new_profile['oos_pf']}, "
                f"DD {new_profile['oos_max_dd']}% — requires >={MIN_OOS_TRADES} trades & PF >={MIN_OOS_PF})."
            )

        return new_profile, {
            "utc": now_utc,
            "symbol": sym,
            "action": "PROMOTED" if passed_gate else "PAUSED",
            "changed": changed,
            "message": msg,
        }

    def _adapt_forex_symbol(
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
        cands = run_fx_breakout_walk_forward(
            base_config=base_config,
            symbol=sym,
            m5_candles=m5_c,
            m15_candles=m15_c,
            h1_candles=h1_c,
            initial_balance=initial_balance,
            allow_partial_be=False,  # Matches live Deriv single-SL/TP execution 1:1
        )
        if not cands:
            return None, None

        best, passed_gate = _select_best_candidate(cands)
        p = best.params
        oos = best.out_of_sample
        ins = best.in_sample

        entry_mode = str(p["entry_mode"]) if str(p["entry_mode"]) in ALLOWED_FX_ENTRY_MODES else "LIMIT_RETEST"
        sl_mode = str(p["sl_mode"]) if str(p["sl_mode"]) in ALLOWED_FX_SL_MODES else "RANGE_MID"
        max_asian_atr = max(0.45, min(0.80, float(p["max_asian_atr"])))
        tp2 = float(p["tp2_r"]) if float(p["tp2_r"]) in ALLOWED_TP2_VALUES else 2.0
        partial_be = False
        tp1_r = min(1.0, tp2 * 0.5)
        tp1_close_pct = 0.0

        oos_pf = _safe_pf(oos.profit_factor)
        ins_pf = _safe_pf(ins.profit_factor)

        new_profile = {
            "symbol": sym,
            "strategy": "forex_asian_breakout",
            "entry_mode": entry_mode,
            "use_h4_trend_filter": bool(p["use_h4_trend"]),
            "max_asian_range_atr": max_asian_atr,
            "sl_mode": sl_mode,
            "partial_be": partial_be,
            "tp1_r": tp1_r,
            "tp1_close_pct": tp1_close_pct,
            "tp2_r": tp2,
            "active": passed_gate,
            "in_sample_trades": ins.total_trades,
            "in_sample_wr": round(ins.win_rate_pct, 1),
            "in_sample_pf": round(ins_pf, 2),
            "oos_trades": oos.total_trades,
            "oos_wr": round(oos.win_rate_pct, 1),
            "oos_pf": round(oos_pf, 2),
            "oos_max_dd": round(oos.max_drawdown_pct, 2),
            "updated_utc": now_utc,
        }

        changed = (prev is None) or any(
            prev.get(k) != new_profile[k]
            for k in ("entry_mode", "use_h4_trend_filter", "max_asian_range_atr", "sl_mode", "partial_be", "tp2_r", "active")
        )

        if passed_gate:
            entry_plain = "Breakout Retest Limit" if entry_mode == "LIMIT_RETEST" else "Breakout Market Entry"
            msg = (
                f"{sym}: Auto-verified FX Asian Breakout ({entry_plain}), "
                f"Target {tp2}R (Unseen test: {oos.total_trades} trades, {new_profile['oos_wr']}% WR, PF {new_profile['oos_pf']}, DD {new_profile['oos_max_dd']}%)."
            )
        else:
            msg = (
                f"{sym}: Auto-PAUSED FX Asian Breakout (Unseen test: {oos.total_trades} trades, PF {new_profile['oos_pf']}, "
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
        if prof.get("strategy") == "forex_asian_breakout" or is_forex_symbol(symbol):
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
        # Notice: base_config.risk is NEVER modified!
        return replace(base_config, lsf=new_lsf, trade_management=new_tm)

    def build_fx_breakout_config(
        self,
        symbol: str,
        defaults: dict[str, Any] | None = None,
    ) -> tuple[ForexAsianBreakoutConfig, TradeManagementConfig]:
        """Build a validated `ForexAsianBreakoutConfig` + `TradeManagementConfig` for `symbol`."""
        src = dict(defaults or {})
        if symbol in self.profiles:
            src.update(self.profiles[symbol])
        partial_be = bool(src.get("partial_be", False))
        tp2_r = float(src.get("tp2_r", 2.0))
        tp1_r = float(src.get("tp1_r", 0.85 if partial_be else 1.0))
        tp1_close_pct = float(src.get("tp1_close_pct", 0.60 if partial_be else 0.0))

        fx_cfg = ForexAsianBreakoutConfig(
            entry_mode=str(src.get("entry_mode", "LIMIT_RETEST")),
            use_h4_trend_filter=bool(src.get("use_h4_trend_filter", False)),
            max_asian_range_atr=float(src.get("max_asian_range_atr", 0.75)),
            sl_mode=str(src.get("sl_mode", "RANGE_MID")),
        )
        tm_cfg = TradeManagementConfig(
            tp1_r=tp1_r,
            tp1_close_pct=tp1_close_pct,
            move_sl_to_be_at_tp1=partial_be,
            tp2_r=tp2_r,
        )
        return fx_cfg, tm_cfg
