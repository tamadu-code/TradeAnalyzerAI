from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DNA_STORE_PATH = PROJECT_ROOT / "data" / "trade_dna.json"


def _utc_session(utc_hour: int) -> str:
    if 0 <= utc_hour < 7:
        return "ASIAN"
    if 7 <= utc_hour < 12:
        return "LONDON"
    if 12 <= utc_hour < 17:
        return "NY_OVERLAP"
    return "OFF_HOURS"


def diagnose_trade_dna(record: dict[str, Any]) -> list[str]:
    """Classify the root cause(s) behind a closed trade's win or loss from its DNA + MFE/MAE."""
    tags: list[str] = []
    won = bool(record.get("won", False))
    stake = max(0.01, float(record.get("stake_usd", 1.0)))
    mfe_r = float(record.get("mfe_usd", 0.0)) / stake
    direction = str(record.get("direction", "")).upper()
    h4_bias = str(record.get("h4_bias", "NEUTRAL")).upper()
    h1_bias = str(record.get("h1_bias", "NEUTRAL")).upper()
    adx = record.get("adx")
    rsi = record.get("rsi")
    strategy = str(record.get("strategy", ""))

    counter_h4 = h4_bias in ("LONG", "SHORT") and h4_bias != direction
    aligned = h4_bias == direction and h1_bias == direction
    chased = (
        rsi is not None
        and (
            (direction == "LONG" and float(rsi) >= 68.0)
            or (direction == "SHORT" and float(rsi) <= 32.0)
        )
    )
    low_adx = adx is not None and float(adx) < 18.0 and strategy != "mt5_mean_reversion"

    if not won:
        if mfe_r >= 1.15:
            tags.append("TP_TOO_GREEDY")
        if counter_h4:
            tags.append("COUNTER_H4_TREND")
        if low_adx:
            tags.append("CHOPPY_LOW_ADX")
        if chased:
            tags.append("CHASED_RSI")
        if mfe_r < 0.25 and not tags:
            tags.append("FAST_STOPOUT")
    else:
        if aligned:
            tags.append("CLEAN_ALIGNED_WIN")
        if record.get("profit_locked"):
            tags.append("PROFIT_LOCK_SAVED")
        if not tags:
            tags.append("STANDARD_WIN")
    return tags


class TradeDNARecorder:
    """Flight Recorder & Post-Mortem Self-Tweaking Engine.

    Captures full market DNA on every live trade entry, tracks peak unrealized profit
    (MFE) and max dip (MAE) while open, runs automatic root-cause post-mortem when the
    trade closes, and computes bounded, statistically-gated rule tweaks per market.
    """

    def __init__(self, store_path: Path = DNA_STORE_PATH) -> None:
        self.store_path = store_path
        self.records: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.store_path.exists():
            return
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.records = dict(raw)
        except Exception:
            self.records = {}

    def _save(self) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        # Keep the most recent 500 trade DNA records
        if len(self.records) > 500:
            ordered = sorted(
                self.records.items(),
                key=lambda kv: int(kv[1].get("entry_epoch", 0)),
                reverse=True,
            )[:500]
            self.records = dict(ordered)
        tmp = self.store_path.with_suffix(self.store_path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.records, indent=2), encoding="utf-8")
        os.replace(tmp, self.store_path)

    def record_entry(
        self,
        contract_id: int | str,
        symbol: str,
        direction: str,
        stake_usd: float,
        tp_usd: float,
        ticket_role: str = "FULL",
        dna_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cid = str(contract_id)
        ctx = dna_context or {}
        now_ep = int(time.time())
        utc_hr = datetime.fromtimestamp(now_ep, tz=timezone.utc).hour
        rec: dict[str, Any] = {
            "contract_id": cid,
            "symbol": symbol,
            "direction": direction.upper(),
            "ticket_role": ticket_role,
            "strategy": str(ctx.get("strategy", "unknown")),
            "h4_bias": str(ctx.get("h4_bias", "NEUTRAL")),
            "h1_bias": str(ctx.get("h1_bias", "NEUTRAL")),
            "h4_h1_aligned": bool(ctx.get("h4_h1_aligned", False)),
            "adx": ctx.get("adx"),
            "rsi": ctx.get("rsi"),
            "atr": ctx.get("atr"),
            "entry_epoch": now_ep,
            "entry_hour": utc_hr,
            "session": _utc_session(utc_hr),
            "stake_usd": round(float(stake_usd), 2),
            "tp_usd": round(float(tp_usd), 2),
            "mfe_usd": 0.0,
            "mae_usd": 0.0,
            "profit_locked": False,
            "closed": False,
            "won": None,
            "pnl_usd": None,
            "r_multiple": None,
            "diagnosis_tags": [],
        }
        self.records[cid] = rec
        self._save()
        return rec

    def update_open_excursion(
        self,
        contract_id: int | str,
        current_profit_usd: float,
        profit_locked: bool = False,
    ) -> None:
        cid = str(contract_id)
        rec = self.records.get(cid)
        if rec is None or rec.get("closed"):
            return
        changed = False
        if current_profit_usd > float(rec.get("mfe_usd", 0.0)):
            rec["mfe_usd"] = round(float(current_profit_usd), 2)
            changed = True
        if current_profit_usd < float(rec.get("mae_usd", 0.0)):
            rec["mae_usd"] = round(float(current_profit_usd), 2)
            changed = True
        if profit_locked and not rec.get("profit_locked"):
            rec["profit_locked"] = True
            changed = True
        if changed:
            self._save()

    def finalize_closed_trades(self, closed_trades: list[dict[str, Any]]) -> int:
        """Match newly closed Deriv contracts against stored entry DNA and tag root causes."""
        updated = 0
        for t in closed_trades:
            cid = str(t.get("contract_id", ""))
            if not cid or cid not in self.records:
                continue
            rec = self.records[cid]
            if rec.get("closed"):
                continue
            pnl = round(float(t.get("profit", 0.0)), 2)
            stake = max(0.01, float(rec.get("stake_usd", t.get("buy_price", 1.0))))
            rec["closed"] = True
            rec["won"] = pnl > 0
            rec["pnl_usd"] = pnl
            rec["r_multiple"] = round(pnl / stake, 2)
            rec["closed_epoch"] = int(t.get("sell_time", int(time.time())))
            rec["diagnosis_tags"] = diagnose_trade_dna(rec)
            updated += 1
        if updated:
            self._save()
        return updated

    def compute_dna_tweaks(self, min_trades_per_symbol: int = 8) -> dict[str, Any]:
        """Derive bounded, plain-English rule tweaks from diagnosed closed live trades."""
        by_sym: dict[str, list[dict[str, Any]]] = defaultdict(list)
        tag_counts: dict[str, int] = defaultdict(int)
        closed_all: list[dict[str, Any]] = []

        for rec in self.records.values():
            if not rec.get("closed"):
                continue
            closed_all.append(rec)
            by_sym[str(rec["symbol"])].append(rec)
            for tag in rec.get("diagnosis_tags", []):
                tag_counts[tag] += 1

        symbol_tweaks: dict[str, dict[str, Any]] = {}
        lessons: list[str] = []

        for sym, rows in by_sym.items():
            if len(rows) < min_trades_per_symbol:
                continue
            losses = [r for r in rows if not r.get("won")]
            tweak: dict[str, Any] = {}
            reasons: list[str] = []

            # 1. Greedy TP check: >=40% of losses (and >=3 losses) reached +1.15R+ before reversing
            greedy = [r for r in losses if "TP_TOO_GREEDY" in r.get("diagnosis_tags", [])]
            if len(losses) >= 4 and len(greedy) >= 3 and (len(greedy) / len(losses)) >= 0.40:
                tweak["tp_delta_r"] = -0.5
                reasons.append(
                    f"{len(greedy)} of {len(losses)} recent losses reached +1.15R+ profit before reversing — tightened Profit Target by 0.5R."
                )

            # 2. Counter-H4 trend check
            c_h4 = [r for r in rows if r.get("h4_bias") in ("LONG", "SHORT") and r.get("h4_bias") != r.get("direction")]
            a_h4 = [r for r in rows if r.get("h4_bias") == r.get("direction")]
            if len(c_h4) >= 4 and len(a_h4) >= 4:
                c_wr = sum(1 for r in c_h4 if r.get("won")) / len(c_h4)
                a_wr = sum(1 for r in a_h4 if r.get("won")) / len(a_h4)
                if c_wr < 0.35 and (a_wr - c_wr) >= 0.18:
                    tweak["require_h4_alignment"] = True
                    reasons.append(
                        f"Trades against the 4-Hour trend won only {c_wr * 100:.0f}% vs {a_wr * 100:.0f}% with the 4-Hour trend — locked 4-Hour Trend Alignment ON."
                    )

            # 3. Choppy low-ADX check
            low_adx_losses = [r for r in losses if "CHOPPY_LOW_ADX" in r.get("diagnosis_tags", [])]
            if len(losses) >= 4 and len(low_adx_losses) >= 3 and (len(low_adx_losses) / len(losses)) >= 0.40:
                tweak["min_adx"] = 20.0
                reasons.append(
                    f"{len(low_adx_losses)} of {len(losses)} losses happened in dead sideways chop (ADX < 18) — raised minimum ADX filter to 20."
                )

            # 4. Chased RSI exhaustion check
            chased_losses = [r for r in losses if "CHASED_RSI" in r.get("diagnosis_tags", [])]
            if len(losses) >= 4 and len(chased_losses) >= 3 and (len(chased_losses) / len(losses)) >= 0.35:
                tweak["anti_chase_rsi"] = True
                reasons.append(
                    f"{len(chased_losses)} of {len(losses)} losses chased stretched RSI extremes — enabled Anti-Chase RSI guard."
                )

            if tweak:
                tweak["reasons"] = reasons
                symbol_tweaks[sym] = tweak
                for r_txt in reasons:
                    lessons.append(f"{sym}: {r_txt}")

        recent = sorted(
            self.records.values(),
            key=lambda r: int(r.get("entry_epoch", 0)),
            reverse=True,
        )[:12]
        return {
            "total_recorded": len(self.records),
            "total_closed_diagnosed": len(closed_all),
            "min_trades_for_tweak": min_trades_per_symbol,
            "diagnosis_counts": dict(tag_counts),
            "symbol_tweaks": symbol_tweaks,
            "dna_lessons": lessons,
            "recent_dna_trades": recent,
        }
