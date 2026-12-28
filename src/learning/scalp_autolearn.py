from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCALP_RULES_PATH = PROJECT_ROOT / "data" / "scalp_learned_rules.json"


class ScalpAutoLearner:
    """100% Isolated Self-Learning Engine strictly for Demo Scalp Lab (`trade_mode == 'scalp'`).

    Never reads or mutates Day-Trading rules, Trade DNA tweaks, or Real-Money A-List status.
    Activates per-symbol once `min_trades_per_symbol` (default 10) closed scalp trades exist:
      1. Auto-Pause Weak Scalp Symbols: pauses any symbol whose rolling 15-scalp PF < 1.0
         (or WR < 35% with negative net P&L) while keeping winning symbols active.
      2. Auto-Tune Strength Gate: raises `min_adx_strong` (28 -> 32) and/or `min_scalp_score`
         (70 -> 76) when >=40% of losses happened in weaker trend conditions.
      3. Auto-Tune Profit-Extraction Ratchet: tightens the ratchet arm (1.35R -> 1.05R, floor
         +0.55R) if >=35% of losses peaked >= +1.00R before reversing; widens slightly (1.45R,
         floor +1.00R) when a symbol consistently runs to full TP with PF >= 1.25.
    """

    def __init__(
        self,
        store_path: Path = SCALP_RULES_PATH,
        min_trades_per_symbol: int = 10,
        rolling_window: int = 15,
    ) -> None:
        self.store_path = store_path
        self.min_trades_per_symbol = max(5, int(min_trades_per_symbol))
        self.rolling_window = max(self.min_trades_per_symbol, int(rolling_window))
        self.symbol_rules: dict[str, dict[str, Any]] = {}
        self.lessons: list[str] = []
        self.manual_unpaused: set[str] = set()
        self.last_updated_epoch: int = 0
        self._load()

    def _load(self) -> None:
        if not self.store_path.exists():
            return
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.symbol_rules = dict(raw.get("symbol_rules") or {})
                self.lessons = list(raw.get("lessons") or [])
                self.manual_unpaused = set(raw.get("manual_unpaused") or [])
                self.last_updated_epoch = int(raw.get("last_updated_epoch") or 0)
        except Exception:
            self.symbol_rules = {}
            self.lessons = []

    def _save(self) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store_path.with_suffix(self.store_path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "symbol_rules": self.symbol_rules,
                    "lessons": self.lessons,
                    "manual_unpaused": sorted(self.manual_unpaused),
                    "last_updated_epoch": self.last_updated_epoch,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        os.replace(tmp, self.store_path)

    def unpause_symbol(self, symbol: str) -> None:
        """Allow owner to manually re-enable an auto-paused scalp symbol."""
        sym = str(symbol).strip()
        self.manual_unpaused.add(sym)
        if sym in self.symbol_rules:
            self.symbol_rules[sym]["auto_paused"] = False
            self.symbol_rules[sym]["pause_reason"] = None
        self._save()

    def is_symbol_paused(self, symbol: str) -> tuple[bool, str | None]:
        rule = self.symbol_rules.get(symbol)
        if not rule or not rule.get("auto_paused"):
            return (False, None)
        if symbol in self.manual_unpaused:
            return (False, None)
        return (True, str(rule.get("pause_reason") or "Auto-paused by ScalpAutoLearner"))

    def get_symbol_overrides(self, symbol: str) -> dict[str, Any]:
        """Return active learned overrides (`min_adx_strong`, `min_scalp_score`, `ratchet_arm_r`, `ratchet_lock_r`)."""
        return dict(self.symbol_rules.get(symbol) or {})

    def refresh(self, dna_records: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """Recompute isolated per-symbol scalp rules from closed `trade_mode == 'scalp'` records."""
        by_sym: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for rec in dna_records.values():
            if not rec.get("closed"):
                continue
            if str(rec.get("trade_mode", "day")).lower() != "scalp":
                continue
            sym = str(rec.get("symbol") or "").strip()
            if sym:
                by_sym[sym].append(rec)

        new_rules: dict[str, dict[str, Any]] = {}
        new_lessons: list[str] = []

        for sym, rows in sorted(by_sym.items()):
            rows.sort(key=lambda r: int(r.get("closed_epoch") or r.get("entry_epoch") or 0))
            recent = rows[-self.rolling_window :]
            n = len(recent)
            pnls = [float(r.get("pnl_usd") or 0.0) for r in recent]
            wins = [r for r in recent if float(r.get("pnl_usd") or 0.0) > 0.0]
            losses = [r for r in recent if float(r.get("pnl_usd") or 0.0) <= 0.0]
            gross_win = sum(p for p in pnls if p > 0.0)
            gross_loss = sum(abs(p) for p in pnls if p < 0.0)
            pf = (gross_win / gross_loss) if gross_loss > 0.0 else (9.99 if gross_win > 0.0 else 0.0)
            wr = (len(wins) / n) if n > 0 else 0.0
            net = round(sum(pnls), 2)

            rule: dict[str, Any] = {
                "symbol": sym,
                "sample_size": n,
                "min_required": self.min_trades_per_symbol,
                "ready": n >= self.min_trades_per_symbol,
                "win_rate_pct": round(wr * 100.0, 1),
                "profit_factor": round(pf, 2),
                "net_pnl_usd": net,
                "auto_paused": False,
                "pause_reason": None,
                "min_adx_strong": 28.0,
                "min_scalp_score": 70,
                "ratchet_arm_r": 1.35,
                "ratchet_lock_r": 0.90,
                "reasons": [],
            }

            if n < self.min_trades_per_symbol:
                rule["reasons"].append(
                    f"Collecting sample ({n}/{self.min_trades_per_symbol} closed Demo scalps)"
                )
                new_rules[sym] = rule
                continue

            # 1. Auto-Pause Weak Scalp Symbols (PF < 1.0 or WR < 35% with net loss)
            if (pf < 1.0 or (wr < 0.35 and net < 0.0)) and sym not in self.manual_unpaused:
                reason = (
                    f"Auto-paused {sym} scalping: rolling {n} scalps PF {pf:.2f}, "
                    f"{wr * 100:.0f}% WR, ${net:+.2f}"
                )
                rule["auto_paused"] = True
                rule["pause_reason"] = reason
                rule["reasons"].append(reason)
                new_lessons.append(reason)

            # 2. Auto-Tune Strength Gate per Symbol (ADX + Strength Score)
            if len(losses) >= 3:
                low_adx_losses = [
                    r for r in losses if r.get("adx") is not None and float(r["adx"]) < 32.0
                ]
                if len(low_adx_losses) >= 3 and (len(low_adx_losses) / len(losses)) >= 0.40:
                    rule["min_adx_strong"] = 32.0
                    msg = (
                        f"{sym}: Raised Strength Gate M15 ADX 28 -> 32 "
                        f"({len(low_adx_losses)}/{len(losses)} losses had ADX < 32)"
                    )
                    rule["reasons"].append(msg)
                    new_lessons.append(msg)

                low_score_losses = [
                    r
                    for r in losses
                    if r.get("indicator_score_pct") is not None
                    and float(r["indicator_score_pct"]) < 76.0
                ]
                if len(low_score_losses) >= 3 and (len(low_score_losses) / len(losses)) >= 0.40:
                    rule["min_scalp_score"] = 76
                    msg = (
                        f"{sym}: Raised Strength Score gate 70 -> 76 "
                        f"({len(low_score_losses)}/{len(losses)} losses scored < 76)"
                    )
                    rule["reasons"].append(msg)
                    new_lessons.append(msg)

            # 3. Auto-Tune Profit-Extraction Ratchet from Live MFE/MAE Data
            reversed_from_profit = [
                r
                for r in losses
                if (float(r.get("mfe_usd") or 0.0) / max(0.01, float(r.get("stake_usd") or 1.0))) >= 1.00
            ]
            if len(losses) >= 3 and len(reversed_from_profit) >= 3 and (len(reversed_from_profit) / len(losses)) >= 0.35:
                rule["ratchet_arm_r"] = 1.05
                rule["ratchet_lock_r"] = 0.55
                msg = (
                    f"{sym}: Tightened Scalp Ratchet to +1.05R -> +0.55R "
                    f"({len(reversed_from_profit)}/{len(losses)} losses peaked >= +1.0R before reversing)"
                )
                rule["reasons"].append(msg)
                new_lessons.append(msg)
            elif pf >= 1.25 and len(wins) >= 4:
                big_wins = [
                    r
                    for r in wins
                    if (float(r.get("pnl_usd") or 0.0) / max(0.01, float(r.get("stake_usd") or 1.0))) >= 1.75
                ]
                if (len(big_wins) / len(wins)) >= 0.50:
                    rule["ratchet_arm_r"] = 1.45
                    rule["ratchet_lock_r"] = 1.00
                    msg = (
                        f"{sym}: Widened Scalp Ratchet to +1.45R -> +1.00R "
                        f"(PF {pf:.2f}, {len(big_wins)}/{len(wins)} wins ran to full target)"
                    )
                    rule["reasons"].append(msg)
                    new_lessons.append(msg)

            if not rule["reasons"]:
                rule["reasons"].append(
                    f"Active & healthy (rolling {n} scalps: PF {pf:.2f}, {wr * 100:.0f}% WR, ${net:+.2f})"
                )
            new_rules[sym] = rule

        self.symbol_rules = new_rules
        self.lessons = new_lessons
        self.last_updated_epoch = int(time.time())
        self._save()
        return self.summary()

    def summary(self) -> dict[str, Any]:
        paused_syms = [
            s for s, r in self.symbol_rules.items() if r.get("auto_paused") and s not in self.manual_unpaused
        ]
        return {
            "min_trades_per_symbol": self.min_trades_per_symbol,
            "rolling_window": self.rolling_window,
            "last_updated_epoch": self.last_updated_epoch,
            "auto_paused_symbols": paused_syms,
            "lessons": list(self.lessons),
            "symbol_rules": dict(self.symbol_rules),
        }
