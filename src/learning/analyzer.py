from __future__ import annotations

import csv
import json
import re
import time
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
        cleaned = ts_str.replace("T", " ")[:19]
        return datetime.strptime(cleaned, "%Y-%m-%d %H:%M:%S").hour
    except Exception:
        return None


def _trade_epoch(t: dict[str, Any]) -> int:
    """Extract best available UNIX timestamp for a live trade (0 if untimestamped)."""
    for k in ("sell_time", "purchase_time"):
        val = t.get(k)
        if isinstance(val, (int, float)) and val > 0:
            return int(val)
    rec = t.get("recorded_utc")
    if isinstance(rec, str) and rec:
        try:
            return int(datetime.fromisoformat(rec.replace("Z", "+00:00")).timestamp())
        except Exception:
            return 0
    return 0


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


def analyze_trades(trades: list[dict[str, Any]], min_live_for_isolation: int = 5) -> dict[str, Any]:
    """Compute plain-English Win/Loss Attribution: What's Working vs. Where It Failed.

    Prevents backtest simulator runs from drowning out live performance: once at least
    `min_live_for_isolation` live trades exist, attribution runs strictly on live trades
    while still reporting backtest counts separately.
    """
    live_trades = [t for t in trades if t.get("source") == "live_demo"]
    bt_trades = [t for t in trades if t.get("source") != "live_demo"]

    use_live_only = len(live_trades) >= min_live_for_isolation
    scoped = live_trades if use_live_only else trades
    scope_label = "live_only" if use_live_only else "bootstrap_combined"

    if not scoped:
        return {
            "total_analyzed": 0,
            "live_trades_count": len(live_trades),
            "backtest_trades_count": len(bt_trades),
            "attribution_scope": scope_label,
            "overall_win_rate": 0.0,
            "whats_working": [],
            "whats_failing": [],
            "by_symbol": {},
        }

    total = len(scoped)
    wins = sum(1 for t in scoped if t.get("won"))
    overall_wr = round((wins / total) * 100.0, 1)

    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_symbol: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for t in scoped:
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
        "live_trades_count": len(live_trades),
        "backtest_trades_count": len(bt_trades),
        "attribution_scope": scope_label,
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


_SHORTCODE_RE = re.compile(
    r"^(MULTUP|MULTDOWN)_(R_\d+|1HZ\d+V|FRX[A-Z]+|CRY[A-Z]+|[A-Z]+[A-Z0-9]*?)_",
    re.IGNORECASE,
)


def _parse_deriv_shortcode(shortcode: str) -> tuple[str, str]:
    """Extract `(symbol, direction)` from a Deriv multiplier shortcode."""
    m = _SHORTCODE_RE.match(shortcode.strip())
    if not m:
        return ("UNKNOWN", "LONG")
    ctype, raw_sym = m.group(1).upper(), m.group(2)
    direction = "LONG" if ctype == "MULTUP" else "SHORT"
    upper = raw_sym.upper()
    if upper.startswith("FRX"):
        sym = "frx" + upper[3:]
    elif upper.startswith("CRY"):
        sym = "cry" + upper[3:]
    else:
        sym = upper
    return (sym, direction)


def sync_closed_demo_trades(
    closed_trades: list[dict[str, Any]],
    memory_path: Path = MEMORY_PATH,
) -> int:
    """Persist newly closed Deriv demo trades into `data/trade_memory.jsonl` (deduplicated)."""
    existing_ids: set[str] = set()
    if memory_path.exists():
        for line in memory_path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                tid = row.get("trade_id")
                if tid is not None:
                    existing_ids.add(str(tid))
            except Exception:
                continue

    added = 0
    for tx in closed_trades:
        cid = tx.get("contract_id")
        if cid is None or str(cid) in existing_ids:
            continue
        shortcode = str(tx.get("shortcode", ""))
        sym, direction = _parse_deriv_shortcode(shortcode)
        if sym == "UNKNOWN" and tx.get("symbol"):
            sym = str(tx["symbol"])
        buy_px = float(tx.get("buy_price", 0.0))
        profit = float(tx.get("profit", 0.0))
        r_mult = round(profit / buy_px, 3) if buy_px > 0 else 0.0
        purchase_ts = int(tx.get("purchase_time", 0))
        entry_hour = (
            datetime.fromtimestamp(purchase_ts, tz=timezone.utc).hour
            if purchase_ts > 0
            else None
        )
        record_live_trade_outcome(
            {
                "trade_id": str(cid),
                "symbol": sym,
                "direction": direction,
                "pnl": round(profit, 2),
                "r_multiple": r_mult,
                "won": profit > 0,
                "exit_reason": "DEMO_CLOSED_TP" if profit > 0 else "DEMO_CLOSED_SL",
                "entry_hour": entry_hour,
                "shortcode": shortcode,
                "purchase_time": purchase_ts,
                "sell_time": int(tx.get("sell_time", 0)),
            },
            memory_path=memory_path,
        )
        existing_ids.add(str(cid))
        added += 1
    return added


def compute_live_guardrails(
    trades: list[dict[str, Any]],
    min_bucket_trades: int = 8,
    drift_window: int = 15,
    window_days: int = 30,
    cooldown_days: int = 14,
    now_epoch: int | None = None,
) -> dict[str, Any]:
    """Derive bounded, self-recovering safety guardrails from real live/demo outcomes.

    - Evaluates a rolling `window_days` window (default 30 days) for timestamped trades so stale
      losing regimes age out cleanly instead of permanently banning a symbol/hour.
    - Auto-expires a bucket mute after `cooldown_days` (default 14 days) since its last trade
      so blocked buckets can recover and re-prove themselves.
    - Flags `drift_throttled_symbols` (0.5x risk multiplier) when the last `drift_window`
      live trades for a symbol average < -0.15R (also recovers after `cooldown_days` quiet).
    """
    now_ts = int(now_epoch if now_epoch is not None else time.time())
    window_cutoff = now_ts - int(window_days * 86400)
    cooldown_cutoff = now_ts - int(cooldown_days * 86400)

    live_all = [t for t in trades if t.get("source") == "live_demo"]
    # Keep untimestamped trades (unit tests / legacy rows) + trades inside rolling window
    live = [
        t for t in live_all
        if (_trade_epoch(t) == 0) or (_trade_epoch(t) >= window_cutoff)
    ]

    by_sym: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_sym_dir: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    by_sym_hour: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)

    for t in live:
        sym = str(t.get("symbol", "UNKNOWN"))
        if sym == "UNKNOWN":
            continue
        by_sym[sym].append(t)
        direction = str(t.get("direction", "")).upper()
        if direction in ("LONG", "SHORT"):
            by_sym_dir[(sym, direction)].append(t)
        hr = t.get("entry_hour")
        if isinstance(hr, int) and 0 <= hr <= 23:
            by_sym_hour[(sym, hr)].append(t)

    def _cooldown_active(grp: list[dict[str, Any]]) -> tuple[bool, int | None]:
        """Return (is_active, expires_epoch). Expired mutes auto-recover."""
        epochs = [_trade_epoch(x) for x in grp if _trade_epoch(x) > 0]
        if not epochs:
            return (True, None)
        last_ts = max(epochs)
        if last_ts < cooldown_cutoff:
            return (False, None)
        return (True, last_ts + int(cooldown_days * 86400))

    blocked_directions: list[dict[str, Any]] = []
    for (sym, direction), grp in by_sym_dir.items():
        recent_grp = grp[-25:]
        if len(recent_grp) < min_bucket_trades:
            continue
        wr = (sum(1 for x in recent_grp if x.get("won")) / len(recent_grp)) * 100.0
        avg_r = sum(float(x.get("r_multiple", 0.0)) for x in recent_grp) / len(recent_grp)
        active, expires_ep = _cooldown_active(recent_grp)
        if active and wr < 35.0 and avg_r < -0.20:
            blocked_directions.append(
                {
                    "symbol": sym,
                    "direction": direction,
                    "trades": len(recent_grp),
                    "win_rate": round(wr, 1),
                    "avg_r": round(avg_r, 3),
                    "expires_epoch": expires_ep,
                }
            )

    blocked_hours: list[dict[str, Any]] = []
    for (sym, hr), grp in by_sym_hour.items():
        recent_grp = grp[-25:]
        if len(recent_grp) < min_bucket_trades:
            continue
        wr = (sum(1 for x in recent_grp if x.get("won")) / len(recent_grp)) * 100.0
        avg_r = sum(float(x.get("r_multiple", 0.0)) for x in recent_grp) / len(recent_grp)
        active, expires_ep = _cooldown_active(recent_grp)
        if active and wr < 35.0 and avg_r < -0.20:
            blocked_hours.append(
                {
                    "symbol": sym,
                    "utc_hour": hr,
                    "trades": len(recent_grp),
                    "win_rate": round(wr, 1),
                    "avg_r": round(avg_r, 3),
                    "expires_epoch": expires_ep,
                }
            )

    drift_throttled: list[str] = []
    live_stats: dict[str, dict[str, Any]] = {}
    for sym, grp in by_sym.items():
        wins = sum(1 for x in grp if x.get("won"))
        wr = round((wins / len(grp)) * 100.0, 1)
        avg_r = round(sum(float(x.get("r_multiple", 0.0)) for x in grp) / len(grp), 3)
        net = round(sum(float(x.get("pnl", 0.0)) for x in grp), 2)
        recent = grp[-drift_window:]
        recent_avg_r = (
            sum(float(x.get("r_multiple", 0.0)) for x in recent) / len(recent)
            if recent
            else 0.0
        )
        active, _ = _cooldown_active(recent)
        throttled = active and len(recent) >= drift_window and recent_avg_r < -0.15
        if throttled:
            drift_throttled.append(sym)
        live_stats[sym] = {
            "trades": len(grp),
            "win_rate": wr,
            "avg_r": avg_r,
            "net_pnl": net,
            "risk_multiplier": 0.5 if throttled else 1.0,
        }

    return {
        "live_trades_total": len(live),
        "live_trades_all_time": len(live_all),
        "window_days": window_days,
        "cooldown_days": cooldown_days,
        "blocked_directions": blocked_directions,
        "blocked_hours": blocked_hours,
        "drift_throttled_symbols": sorted(drift_throttled),
        "live_stats": live_stats,
    }
