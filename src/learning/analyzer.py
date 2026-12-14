from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPORTS_DIR = PROJECT_ROOT / "reports"
MEMORY_PATH = PROJECT_ROOT / "data" / "trade_memory.jsonl"


def _utc_session_label(hour: int) -> str:
    if 0 <= hour < 6:
        return "Late Night (00:00-06:00 UTC)"
    if 6 <= hour < 12:
        return "Morning / London (06:00-12:00 UTC)"
    if 12 <= hour < 18:
        return "Afternoon / New York (12:00-18:00 UTC)"
    return "Evening (18:00-24:00 UTC)"


def _parse_hour(ts_str: str) -> int | None:
    if not ts_str:
        return None
    try:
        # Format: YYYY-MM-DD HH:MM:SS or ISO
        cleaned = ts_str.replace("T", " ")[:19]
        return datetime.strptime(cleaned, "%Y-%m-%d %H:%M:%S").hour
    except Exception:
        return None


def collect_trade_history(reports_dir: Path = REPORTS_DIR, memory_path: Path = MEMORY_PATH) -> list[dict[str, Any]]:
    """Collect normalized closed trades from persisted live Trade Memory + verified backtest logs."""
    trades: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    # 1. Live closed trades persisted in trade_memory.jsonl
    if memory_path.exists():
        for line in memory_path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                key = f"live:{row.get('trade_id')}:{row.get('symbol')}"
                if key not in seen_keys:
                    seen_keys.add(key)
                    trades.append(row)
            except Exception:
                continue

    # 2. Verified backtest trade logs (reports/*/trades.csv)
    if reports_dir.exists():
        for d in sorted(reports_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            tf = d / "trades.csv"
            if not d.is_dir() or not tf.exists():
                continue
            with tf.open("r", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    sym = row.get("symbol", "")
                    key = f"bt:{d.name}:{row.get('trade_id')}:{sym}"
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    pnl = float(row.get("pnl", 0.0))
                    r_mult = float(row.get("r_multiple", 0.0))
                    reason = row.get("signal_reason", "")
                    entry_utc = row.get("entry_utc", "")
                    trades.append(
                        {
                            "source": f"backtest:{d.name}",
                            "symbol": sym,
                            "direction": row.get("direction", ""),
                            "pnl": pnl,
                            "r_multiple": r_mult,
                            "won": pnl > 0,
                            "exit_reason": row.get("exit_reason", ""),
                            "entry_hour": _parse_hour(entry_utc),
                            "has_fvg": "FVG" in reason,
                            "is_equal_zone": "EQH/EQL" in reason,
                            "grade_aplus": "Grade A+" in reason,
                        }
                    )
    return trades


def analyze_trades(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute plain-English Win/Loss Attribution: What's Working vs. Where It Failed."""
    if not trades:
        return {
            "total_analyzed": 0,
            "overall_win_rate": 0.0,
            "whats_working": [],
            "whats_failing": [],
            "by_symbol": {},
        }

    total = len(trades)
    wins = sum(1 for t in trades if t.get("won"))
    overall_wr = round((wins / total) * 100.0, 1)

    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_symbol: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for t in trades:
        sym = t.get("symbol", "UNKNOWN")
        by_symbol[sym].append(t)

        dir_label = "BUY (Price Up)" if t.get("direction") == "LONG" else "SELL (Price Down)"
        buckets[f"{sym} · {dir_label}"].append(t)

        hr = t.get("entry_hour")
        if hr is not None:
            buckets[f"Time: {_utc_session_label(hr)}"].append(t)

        if t.get("grade_aplus"):
            buckets["High-Confidence Setups (85%+)"].append(t)
        if t.get("is_equal_zone"):
            buckets["Strong Equal Floor/Ceiling Zones"].append(t)
        if t.get("has_fvg"):
            buckets["Fast Price Gap (Momentum) Setups"].append(t)

    working: list[dict[str, Any]] = []
    failing: list[dict[str, Any]] = []

    for label, group in buckets.items():
        if len(group) < 4:
            continue
        g_wins = sum(1 for x in group if x.get("won"))
        wr = round((g_wins / len(group)) * 100.0, 1)
        avg_r = round(sum(float(x.get("r_multiple", 0.0)) for x in group) / len(group), 2)
        net = round(sum(float(x.get("pnl", 0.0)) for x in group), 2)

        entry = {
            "pattern": label,
            "trades": len(group),
            "win_rate": wr,
            "avg_r": avg_r,
            "net_pnl": net,
        }
        if wr >= 50.0 and avg_r > 0:
            entry["summary"] = (
                f"Winning pattern: {wr}% win rate across {len(group)} trades "
                f"(avg +{avg_r}R, net ${net:+.2f}). Maintain this rule."
            )
            working.append(entry)
        elif wr < 40.0 and avg_r < -0.15:
            entry["summary"] = (
                f"Weak pattern: only {wr}% win rate across {len(group)} trades "
                f"(avg {avg_r}R, net ${net:+.2f}). Bot should tighten or avoid."
            )
            failing.append(entry)

    working.sort(key=lambda x: (x["avg_r"], x["win_rate"]), reverse=True)
    failing.sort(key=lambda x: (x["avg_r"], x["win_rate"]))

    sym_summary: dict[str, dict[str, Any]] = {}
    for sym, group in by_symbol.items():
        g_wins = sum(1 for x in group if x.get("won"))
        sym_summary[sym] = {
            "trades": len(group),
            "win_rate": round((g_wins / len(group)) * 100.0, 1),
            "net_pnl": round(sum(float(x.get("pnl", 0.0)) for x in group), 2),
        }

    return {
        "total_analyzed": total,
        "overall_win_rate": overall_wr,
        "whats_working": working[:6],
        "whats_failing": failing[:6],
        "by_symbol": sym_summary,
    }


def record_live_trade_outcome(trade: dict[str, Any], memory_path: Path = MEMORY_PATH) -> None:
    """Append a closed live trade with full context to Trade Memory (`data/trade_memory.jsonl`)."""
    memory_path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "recorded_utc": datetime.now(tz=timezone.utc).isoformat(),
        "source": "live_demo",
        **trade,
    }
    with memory_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")
