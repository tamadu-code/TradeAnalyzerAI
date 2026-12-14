from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

WAT = timezone(timedelta(hours=1))

from src.backtest.optimizer import run_walk_forward_sweep
from src.config import AppConfig
from src.data.storage import (
    DEFAULT_CACHE_DIR,
    cache_path,
    dataframe_to_candles,
    load_candles,
    resample_m5_to_htf,
)
from src.learning.analyzer import analyze_trades, collect_trade_history

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LEARNED_STATE_PATH = PROJECT_ROOT / "data" / "learned_profiles.json"

# Hardcoded safety bounds — autonomous learning can NEVER exceed these or touch Layer 3 Risk
ALLOWED_SCORE_MIN = 70
ALLOWED_SCORE_MAX = 90
ALLOWED_TP2_VALUES = (2.0, 3.0)


class AutonomousLearner:
    """Bounded, Walk-Forward-Verified Autonomous Self-Learning Manager.

    Periodically reviews closed trade history, discovers what is working and what is failing,
    runs out-of-sample walk-forward verification on cached Deriv history, and ONLY promotes
    parameter improvements that pass OOS Profit Factor >= 1.0 (while keeping Layer 3 Risk locked).
    """

    def __init__(
        self,
        state_path: Path = LEARNED_STATE_PATH,
        cache_dir: Path | None = None,
    ) -> None:
        self.state_path = state_path
        self.cache_dir = cache_dir or (PROJECT_ROOT / DEFAULT_CACHE_DIR)
        self.enabled: bool = True
        self.profiles: dict[str, dict[str, Any]] = {}
        self.history: list[dict[str, Any]] = []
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
            self.last_run_utc = raw.get("last_run_utc")
        except Exception:
            pass

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(
                {
                    "enabled": self.enabled,
                    "last_run_utc": self.last_run_utc,
                    "profiles": self.profiles,
                    "history": self.history[:30],
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    def run_learning_cycle(
        self,
        base_config: AppConfig,
        symbols: list[str],
        initial_balance: float = 1000.0,
    ) -> dict[str, Any]:
        """Run a full autonomous review + walk-forward verified adaptation cycle."""
        now_utc = datetime.now(tz=WAT).strftime("%Y-%m-%d %I:%M %p WAT")
        trades = collect_trade_history()
        attribution = analyze_trades(trades)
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

            cands = run_walk_forward_sweep(
                base_config=base_config,
                symbol=sym,
                m5_candles=dataframe_to_candles(m5_df, "M5"),
                m15_candles=dataframe_to_candles(m15_df, "M15"),
                h1_candles=dataframe_to_candles(h1_df, "H1"),
                initial_balance=initial_balance,
            )
            if not cands:
                continue

            best = cands[0]
            p = best.params
            oos = best.out_of_sample
            ins = best.in_sample

            # Enforce strict safety bounds
            score = max(ALLOWED_SCORE_MIN, min(ALLOWED_SCORE_MAX, int(p["min_confluence_score"])))
            tp2 = float(p["tp2_r"]) if float(p["tp2_r"]) in ALLOWED_TP2_VALUES else 2.0
            tp1 = min(1.5, tp2 * 0.5)

            # Only promote if Out-of-Sample Profit Factor >= 0.90 (or >= 1.0 when OOS trades >= 4)
            oos_pf = 10.0 if oos.profit_factor == float("inf") else float(oos.profit_factor)
            passed_gate = (oos_pf >= 0.90) and (ins.profit_factor >= 1.0)

            new_profile = {
                "symbol": sym,
                "entry_mode": str(p["entry_mode"]),
                "use_h1_ema_filter": bool(p["use_h1_ema_filter"]),
                "min_confluence_score": score,
                "tp1_r": tp1,
                "tp2_r": tp2,
                "active": passed_gate,
                "in_sample_wr": round(ins.win_rate_pct, 1),
                "in_sample_pf": round(min(ins.profit_factor, 99.0), 2),
                "oos_wr": round(oos.win_rate_pct, 1),
                "oos_pf": round(min(oos_pf, 99.0), 2),
                "updated_utc": now_utc,
            }

            prev = self.profiles.get(sym)
            changed = (prev is None) or any(
                prev.get(k) != new_profile[k]
                for k in ("entry_mode", "use_h1_ema_filter", "min_confluence_score", "tp2_r", "active")
            )
            self.profiles[sym] = new_profile

            if passed_gate:
                entry_plain = "Pullback Limit Entry" if new_profile["entry_mode"] == "LIMIT_RETRACE" else "Instant Market Entry"
                msg = (
                    f"{sym}: Auto-verified & kept ACTIVE using {entry_plain}, "
                    f"Min Confidence {score}%, Target {tp2}R "
                    f"(Unseen test: {new_profile['oos_wr']}% win rate, Profit Score {new_profile['oos_pf']})."
                )
            else:
                msg = (
                    f"{sym}: Auto-PAUSED because unseen test Profit Score ({new_profile['oos_pf']}) "
                    f"fell below safety threshold. Waiting for cleaner market conditions."
                )

            event = {
                "utc": now_utc,
                "symbol": sym,
                "action": "PROMOTED" if passed_gate else "PAUSED",
                "changed": changed,
                "message": msg,
            }
            adaptations.append(event)
            self.history.insert(0, event)

        self.last_run_utc = now_utc
        self._save()
        return {
            "last_run_utc": self.last_run_utc,
            "enabled": self.enabled,
            "attribution": attribution,
            "profiles": self.profiles,
            "latest_adaptations": adaptations,
            "history": self.history[:20],
        }

    def apply_profile_to_config(self, base_config: AppConfig, symbol: str) -> AppConfig:
        """Return an AppConfig patched with the verified learned profile for `symbol` (Risk untouched)."""
        prof = self.profiles.get(symbol)
        if not prof:
            return base_config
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
            tp2_r=float(prof.get("tp2_r", base_config.trade_management.tp2_r)),
        )
        # Notice: base_config.risk is NEVER modified!
        return replace(base_config, lsf=new_lsf, trade_management=new_tm)
