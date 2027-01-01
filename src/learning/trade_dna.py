from __future__ import annotations

import json
import os
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DNA_STORE_PATH = PROJECT_ROOT / "data" / "trade_dna.json"

_STRATEGY_LABELS = {
    "mt5_trendline": "MT5 Trendlines",
    "mt5_mean_reversion": "MT5 Bollinger + RSI",
    "mt5_squeeze_macd": "MT5 Squeeze + MACD",
    "mt5_supertrend": "SuperTrend",
    "h4_breakout_retest": "H4 Breakout & Retest",
    "forex_trend_pullback": "MT5 Trend Pullback",
    "forex_asian_breakout": "Asian Breakout",
    "lsf": "L.S.F. Smart Money",
}

_MARKET_LABELS = {
    "R_10": "Volatility 10",
    "R_25": "Volatility 25",
    "R_50": "Volatility 50",
    "R_75": "Volatility 75",
    "R_100": "Volatility 100",
    "frxEURUSD": "EUR / USD",
    "frxGBPUSD": "GBP / USD",
    "frxUSDJPY": "USD / JPY",
    "frxGBPJPY": "GBP / JPY",
    "frxEURJPY": "EUR / JPY",
    "frxXAUUSD": "Gold / USD",
    "cryBTCUSD": "Bitcoin / USD",
    "cryETHUSD": "Ethereum / USD",
}

_TAG_EXPLANATIONS = {
    "TP_TOO_GREEDY": "This trade actually moved nicely into profit (over +1.15x your risk) before turning around and closing at a loss. The profit goal was stretched too far for this move.",
    "COUNTER_H4_TREND": "This trade was taken against the bigger 4-Hour market direction. Fighting the main 4-Hour trend makes follow-through much harder.",
    "CHOPPY_LOW_ADX": "The market was moving sideways with weak strength (ADX below 18), which often causes whipsaws and stop-outs.",
    "CHASED_RSI": "Price had already moved very far before entry (stretched RSI), leaving little room left before a pullback.",
    "FAST_STOPOUT": "Price moved straight against the entry with almost no profit peak — a classic sudden reversal, fake breakout, or news spike.",
    "CLEAN_ALIGNED_WIN": "Both the 4-Hour and 1-Hour market directions lined up with the trade, giving clean momentum straight toward profit.",
    "PROFIT_LOCK_SAVED": "The automatic early Profit-Lock kicked in once the trade hit its first milestone, protecting your gains.",
    "STANDARD_WIN": "The setup played out cleanly as planned and reached its profit target with controlled risk.",
}


def _plain_bias(bias: Any) -> str:
    b = str(bias or "NEUTRAL").upper()
    if b == "LONG":
        return "Going Up"
    if b == "SHORT":
        return "Going Down"
    return "Sideways"


def _parse_shortcode_symbol_dir(shortcode: str) -> tuple[str, str]:
    m = re.match(r"^(MULTUP|MULTDOWN)_(R_\d+|FRX[A-Z]+|CRY[A-Z]+|[A-Z0-9]+)_", str(shortcode or ""), re.IGNORECASE)
    if not m:
        return ("", "")
    d = "LONG" if m.group(1).upper() == "MULTUP" else "SHORT"
    raw = m.group(2)
    up = raw.upper()
    if up.startswith("FRX"):
        sym = "frx" + up[3:]
    elif up.startswith("CRY"):
        sym = "cry" + up[3:]
    else:
        sym = up
    return (sym, d)


def build_plain_english_diagnosis(
    record: dict[str, Any] | None = None,
    closed_trade: dict[str, Any] | None = None,
    symbol_tweaks: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a clear, plain-English post-mortem report for any closed trade."""
    rec = record or {}
    ct = closed_trade or {}
    has_dna = bool(rec)

    sc_sym, sc_dir = _parse_shortcode_symbol_dir(str(ct.get("shortcode", "")))
    sym = str(rec.get("symbol") or sc_sym or "Market")
    sym_name = _MARKET_LABELS.get(sym, sym)
    direction = str(rec.get("direction") or sc_dir or "").upper()
    dir_txt = "BUY (Up)" if direction == "LONG" else ("SELL (Down)" if direction == "SHORT" else "Trade")

    stake = float(rec.get("stake_usd") if rec.get("stake_usd") is not None else ct.get("buy_price", 0.0) or 0.0)
    pnl = float(rec.get("pnl_usd") if rec.get("pnl_usd") is not None else ct.get("profit", 0.0) or 0.0)
    sell_px = float(ct.get("sell_price", max(0.0, stake + pnl)) or 0.0)
    won = bool(rec.get("won")) if rec.get("won") is not None else (pnl >= 0.0)
    r_mult = round(pnl / stake, 2) if stake > 0.01 else 0.0
    mfe = float(rec.get("mfe_usd", 0.0) or 0.0)
    mae = float(rec.get("mae_usd", 0.0) or 0.0)
    tags = list(rec.get("diagnosis_tags") or [])
    if has_dna and not tags and rec.get("closed"):
        tags = diagnose_trade_dna(rec)

    # 1. Plain-English Headline
    if won:
        if "CLEAN_ALIGNED_WIN" in tags:
            headline = f"Strong Win on {sym_name} — Aligned With the 4-Hour Trend"
        elif "PROFIT_LOCK_SAVED" in tags:
            headline = f"Protected Win on {sym_name} — Profit-Lock Secured Gains"
        else:
            headline = f"Winning {dir_txt} Trade on {sym_name} (+${pnl:.2f})"
    else:
        if "TP_TOO_GREEDY" in tags:
            headline = f"Loss on {sym_name} — Reversed After Reaching Good Profit"
        elif "COUNTER_H4_TREND" in tags:
            headline = f"Loss on {sym_name} — Traded Against the 4-Hour Trend"
        elif "CHOPPY_LOW_ADX" in tags:
            headline = f"Loss on {sym_name} — Caught in Sideways Chop"
        elif "CHASED_RSI" in tags:
            headline = f"Loss on {sym_name} — Entered Too Late (Stretched Price)"
        elif "FAST_STOPOUT" in tags:
            headline = f"Fast Stop-Out on {sym_name} — Safety Stop Protected Your Account"
        else:
            headline = f"Protected Loss on {sym_name} (-${abs(pnl):.2f})"

    # 2. Plain-English Outcome Summary
    pnl_sign = f"+${pnl:.2f}" if pnl >= 0 else f"-${abs(pnl):.2f}"
    r_str = f"{'+' if r_mult >= 0 else ''}{r_mult:.2f}R"
    outcome_parts = [
        f"You risked ${stake:.2f} on a {dir_txt} trade on {sym_name} and closed with {pnl_sign} ({r_str}, payout ${sell_px:.2f})."
    ]
    if has_dna:
        if mfe > 0.05:
            outcome_parts.append(f"At its best moment while open, this trade was up +${mfe:.2f}.")
        if mae < -0.05 and won:
            outcome_parts.append(f"It survived a temporary dip of -${abs(mae):.2f} before finishing in profit.")
    outcome_summary = " ".join(outcome_parts)

    # 3. Why It Happened (bullet list in plain English)
    why: list[str] = []
    if has_dna:
        for t in tags:
            if t in _TAG_EXPLANATIONS:
                why.append(_TAG_EXPLANATIONS[t])
        if not why:
            why.append(
                "The trade played out normally within your risk limits."
                if won
                else "The Safety Stop closed the trade automatically so the loss stayed strictly limited."
            )
    else:
        if won:
            why.append("Your trade moved in the right direction and closed in profit.")
        else:
            why.append("Price moved against this trade, and your automatic Safety Stop closed it to protect the rest of your balance.")
        why.append(
            "Note: This older trade closed before the Trade DNA Flight Recorder was active, so deeper entry readings (4H trend, ADX, RSI, peak profit) were not yet saved. All new trades include full DNA diagnosis."
        )

    # 4. What the Bot Learned / Will Adjust
    active_tweak = (symbol_tweaks or {}).get(sym) if isinstance(symbol_tweaks, dict) else None
    if active_tweak and active_tweak.get("reasons"):
        what_learned = "Active self-learned rule on this market: " + " ".join(active_tweak["reasons"])
    elif not has_dna:
        what_learned = "This deal is counted in your win-rate history. New live trades automatically record full Trade DNA so the bot can fine-tune rules for this market."
    elif won:
        what_learned = "The bot saved this winning DNA fingerprint so it keeps favoring aligned setups like this one on " + sym_name + "."
    else:
        if "TP_TOO_GREEDY" in tags:
            what_learned = f"Recorded under 'Profit Target Too Far'. If this happens repeatedly on {sym_name} (after 8+ closed DNA trades), the bot will automatically tighten the profit target by 0.5R."
        elif "COUNTER_H4_TREND" in tags:
            what_learned = f"Recorded under 'Against 4-Hour Trend'. If counter-trend losses repeat on {sym_name}, the bot will automatically lock 4-Hour Trend Alignment ON."
        elif "CHOPPY_LOW_ADX" in tags:
            what_learned = f"Recorded under 'Sideways Chop'. If low-momentum losses repeat on {sym_name}, the bot will raise the minimum ADX filter to 20 to sit out flat markets."
        elif "CHASED_RSI" in tags:
            what_learned = f"Recorded under 'Stretched Entry'. If late entries repeat on {sym_name}, the bot will lock the Anti-Chase RSI guard ON."
        else:
            what_learned = f"Saved to Trade DNA memory. The bot tracks every loss pattern on {sym_name} and only adjusts rules once a clear pattern appears across 8+ closed trades."

    # 5. Plain-English Entry Snapshot Facts
    facts: list[dict[str, str]] = [
        {"label": "Market", "value": sym_name},
        {"label": "Direction", "value": dir_txt},
        {"label": "Result", "value": f"{'WIN' if won else 'LOSS'} ({pnl_sign} · {r_str})"},
    ]
    post_exit = rec.get("post_exit") if isinstance(rec.get("post_exit"), dict) else None
    post_exit_verdict: str | None = None
    post_exit_badge: str | None = None
    if post_exit:
        post_exit_verdict = str(post_exit.get("verdict") or "WATCHING").upper()
        is_manual = str(post_exit.get("exit_kind") or "").upper() == "MANUAL_CLOSE"
        close_actor = "you closed this trade manually" if is_manual else "the bot locked your profit early"
        if post_exit_verdict == "GOOD_SAVE":
            post_exit_badge = "Good Save"
            why.append(
                f"What Happened Next: Good Save — after {close_actor}, price reversed all the way past your old Safety Stop. Closing early saved you from a full loss."
            )
            facts.append({"label": "What Happened Next", "value": "Good Save (Avoided Full Loss)"})
        elif post_exit_verdict == "CLOSED_TOO_EARLY":
            post_exit_badge = "Closed Too Early"
            why.append(
                f"What Happened Next: Closed Too Early — after {close_actor}, price moved on to hit your original full Take-Profit within 4 hours."
            )
            facts.append({"label": "What Happened Next", "value": "Closed Too Early (Later Hit Full TP)"})
        elif post_exit_verdict == "STALLED_IN_RANGE":
            post_exit_badge = "Stalled in Range"
            why.append(
                f"What Happened Next: Stalled in Range — after {close_actor}, price drifted sideways for 4 hours without reaching your original full target."
            )
            facts.append({"label": "What Happened Next", "value": "Stalled in Range (4h)"})
        else:
            post_exit_badge = "Watching 4h..."
            facts.append({"label": "What Happened Next", "value": "Still watching price (4h check)"})
    if has_dna:
        strat_code = str(rec.get("strategy", "unknown"))
        facts.append({"label": "Strategy Used", "value": _STRATEGY_LABELS.get(strat_code, strat_code)})
        facts.append({"label": "4-Hour Trend", "value": _plain_bias(rec.get("h4_bias"))})
        facts.append({"label": "1-Hour Trend", "value": _plain_bias(rec.get("h1_bias"))})
        if rec.get("adx") is not None:
            adx_v = float(rec["adx"])
            adx_lbl = "Strong Trend" if adx_v >= 25 else ("Moderate" if adx_v >= 18 else "Weak / Sideways")
            facts.append({"label": "Trend Strength (ADX)", "value": f"{adx_v:.1f} ({adx_lbl})"})
        if rec.get("rsi") is not None:
            rsi_v = float(rec["rsi"])
            rsi_lbl = "Overbought" if rsi_v >= 70 else ("Oversold" if rsi_v <= 30 else "Healthy")
            facts.append({"label": "Momentum (RSI)", "value": f"{rsi_v:.1f} ({rsi_lbl})"})
        if rec.get("indicator_verdict"):
            facts.append({"label": "Chart Indicators", "value": str(rec["indicator_verdict"])})
        facts.append({"label": "Peak Profit Reached", "value": f"+${mfe:.2f}"})
        if mae < 0:
            facts.append({"label": "Worst Dip While Open", "value": f"-${abs(mae):.2f}"})
        if rec.get("session"):
            facts.append({"label": "Market Session", "value": str(rec["session"]).replace("_", " ").title()})
    else:
        facts.append({"label": "Amount Risked", "value": f"${stake:.2f}"})
        facts.append({"label": "Payout Returned", "value": f"${sell_px:.2f}"})
        facts.append({"label": "Trade DNA Recorded", "value": "Pre-DNA Trade"})

    return {
        "has_dna": has_dna,
        "won": won,
        "headline": headline,
        "outcome_summary": outcome_summary,
        "why_it_happened": why,
        "what_bot_learned": what_learned,
        "facts": facts,
        "post_exit_verdict": post_exit_verdict,
        "post_exit_badge": post_exit_badge,
    }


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
        trade_mode: str = "day",
    ) -> dict[str, Any]:
        cid = str(contract_id)
        ctx = dna_context or {}
        now_ep = int(time.time())
        utc_hr = datetime.fromtimestamp(now_ep, tz=timezone.utc).hour
        mode_norm = "scalp" if str(trade_mode or "day").lower() == "scalp" else "day"
        rec: dict[str, Any] = {
            "contract_id": cid,
            "symbol": symbol,
            "direction": direction.upper(),
            "trade_mode": mode_norm,
            "ticket_role": ticket_role,
            "strategy": str(ctx.get("strategy", "unknown")),
            "h4_bias": str(ctx.get("h4_bias", "NEUTRAL")),
            "h1_bias": str(ctx.get("h1_bias", "NEUTRAL")),
            "h4_h1_aligned": bool(ctx.get("h4_h1_aligned", False)),
            "adx": ctx.get("adx"),
            "rsi": ctx.get("rsi"),
            "atr": ctx.get("atr"),
            "indicator_verdict": ctx.get("indicator_verdict"),
            "indicator_score_pct": ctx.get("indicator_score_pct"),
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

    def start_post_exit_watch(
        self,
        contract_id: int | str,
        *,
        symbol: str,
        direction: str,
        exit_kind: str,
        entry_spot: float | None,
        exit_spot: float | None,
        orig_sl_price: float | None,
        orig_tp_price: float | None,
        locked_pnl_usd: float,
        watch_hours: float = 4.0,
        now_epoch: int | None = None,
    ) -> dict[str, Any] | None:
        """Start a 4-hour post-exit shadow watch after an early Trailing Stop / Momentum Guard close."""
        if entry_spot is None or exit_spot is None or orig_sl_price is None or orig_tp_price is None:
            return None
        cid = str(contract_id)
        rec = self.records.get(cid)
        if rec is None:
            rec = self.record_entry(
                contract_id=cid,
                symbol=symbol,
                direction=direction,
                stake_usd=max(1.0, abs(float(locked_pnl_usd))),
                tp_usd=max(2.0, abs(float(locked_pnl_usd)) * 2.0),
                ticket_role=exit_kind,
            )
        now = int(now_epoch if now_epoch is not None else time.time())
        watch: dict[str, Any] = {
            "active": True,
            "exit_kind": str(exit_kind),
            "exit_epoch": now,
            "watch_until_epoch": now + int(max(1.0, float(watch_hours)) * 3600),
            "entry_spot": float(entry_spot),
            "exit_spot": float(exit_spot),
            "orig_sl_price": float(orig_sl_price),
            "orig_tp_price": float(orig_tp_price),
            "locked_pnl_usd": round(float(locked_pnl_usd), 2),
            "best_after_spot": float(exit_spot),
            "worst_after_spot": float(exit_spot),
            "hit_orig_tp": False,
            "hit_orig_sl": False,
            "resolved_epoch": None,
            "verdict": "WATCHING",
        }
        rec["post_exit"] = watch
        self._save()
        return watch

    def update_post_exit_watches(
        self,
        market_bars: dict[str, tuple[float, float, float]],
        now_epoch: int | None = None,
    ) -> list[dict[str, Any]]:
        """Update active post-exit watches with live `(high, low, close)` per symbol.

        Returns a list of newly resolved watch summaries (`contract_id`, `symbol`, `verdict`,
        `locked_pnl_usd`, `stake_usd`, `exit_kind`) so the server can send Telegram follow-ups.
        """
        now = int(now_epoch if now_epoch is not None else time.time())
        resolved_events: list[dict[str, Any]] = []
        changed = False

        for cid, rec in self.records.items():
            pe = rec.get("post_exit")
            if not isinstance(pe, dict) or not pe.get("active"):
                continue
            sym = str(rec.get("symbol") or "")
            bar = market_bars.get(sym)
            direction = str(rec.get("direction") or "").upper()
            entry_spot = float(pe["entry_spot"])
            orig_tp = float(pe["orig_tp_price"])
            orig_sl = float(pe["orig_sl_price"])

            if bar is not None:
                hi, lo, cl = float(bar[0]), float(bar[1]), float(bar[2])
                if direction == "LONG":
                    if hi > float(pe.get("best_after_spot", hi)):
                        pe["best_after_spot"] = hi
                        changed = True
                    if lo < float(pe.get("worst_after_spot", lo)):
                        pe["worst_after_spot"] = lo
                        changed = True
                    if hi >= orig_tp:
                        pe["hit_orig_tp"] = True
                        pe["verdict"] = "CLOSED_TOO_EARLY"
                        pe["active"] = False
                        pe["resolved_epoch"] = now
                        changed = True
                    elif lo <= orig_sl:
                        pe["hit_orig_sl"] = True
                        pe["verdict"] = "GOOD_SAVE"
                        pe["active"] = False
                        pe["resolved_epoch"] = now
                        changed = True
                elif direction == "SHORT":
                    if lo < float(pe.get("best_after_spot", lo)):
                        pe["best_after_spot"] = lo
                        changed = True
                    if hi > float(pe.get("worst_after_spot", hi)):
                        pe["worst_after_spot"] = hi
                        changed = True
                    if lo <= orig_tp:
                        pe["hit_orig_tp"] = True
                        pe["verdict"] = "CLOSED_TOO_EARLY"
                        pe["active"] = False
                        pe["resolved_epoch"] = now
                        changed = True
                    elif hi >= orig_sl:
                        pe["hit_orig_sl"] = True
                        pe["verdict"] = "GOOD_SAVE"
                        pe["active"] = False
                        pe["resolved_epoch"] = now
                        changed = True

                # 4-hour timeout resolution if neither full TP nor full SL was touched
                if pe.get("active") and now >= int(pe.get("watch_until_epoch", 0)):
                    reversed_past_entry = (cl < entry_spot) if direction == "LONG" else (cl > entry_spot)
                    pe["verdict"] = "GOOD_SAVE" if reversed_past_entry else "STALLED_IN_RANGE"
                    pe["active"] = False
                    pe["resolved_epoch"] = now
                    changed = True
            elif now >= int(pe.get("watch_until_epoch", 0)):
                pe["verdict"] = "STALLED_IN_RANGE"
                pe["active"] = False
                pe["resolved_epoch"] = now
                changed = True

            if not pe.get("active") and pe.get("resolved_epoch") == now:
                resolved_events.append(
                    {
                        "contract_id": cid,
                        "symbol": sym,
                        "direction": direction,
                        "verdict": pe["verdict"],
                        "exit_kind": pe.get("exit_kind", "TRAILING_STOP"),
                        "locked_pnl_usd": float(pe.get("locked_pnl_usd", 0.0)),
                        "stake_usd": float(rec.get("stake_usd", 0.0) or 0.0),
                    }
                )

        if changed:
            self._save()
        return resolved_events

    def compute_post_exit_summary(self) -> dict[str, Any]:
        """Summarize how early Trailing Stop / Momentum Guard exits performed after closing (global + per market)."""
        watching = 0
        good_saves = 0
        closed_too_early = 0
        stalled = 0
        per_sym: dict[str, dict[str, int]] = {}
        for rec in self.records.values():
            pe = rec.get("post_exit")
            if not isinstance(pe, dict):
                continue
            sym = str(rec.get("symbol") or "").strip()
            s_row = per_sym.setdefault(sym, {"watching": 0, "good_saves": 0, "closed_too_early": 0, "stalled": 0}) if sym else None
            v = str(pe.get("verdict") or "WATCHING").upper()
            if v == "GOOD_SAVE":
                good_saves += 1
                if s_row is not None:
                    s_row["good_saves"] += 1
            elif v == "CLOSED_TOO_EARLY":
                closed_too_early += 1
                if s_row is not None:
                    s_row["closed_too_early"] += 1
            elif v == "STALLED_IN_RANGE":
                stalled += 1
                if s_row is not None:
                    s_row["stalled"] += 1
            else:
                watching += 1
                if s_row is not None:
                    s_row["watching"] += 1

        by_symbol: dict[str, dict[str, Any]] = {}
        for sym, row in per_sym.items():
            gs = row["good_saves"]
            ce = row["closed_too_early"]
            st = row["stalled"]
            res = gs + ce + st
            sug: str | None = None
            reason = ""
            if res >= 3:
                if ce >= max(3, int(gs * 1.5)):
                    sug = "patient"
                    reason = f"{ce} Closed Too Early vs {gs} Good Saves — Patient mode gives winners more room."
                elif gs >= max(3, int(ce * 2.0)):
                    sug = "strict"
                    reason = f"{gs} Good Saves vs {ce} Closed Too Early — Strict mode locks choppy spikes faster."
            by_symbol[sym] = {
                **row,
                "resolved": res,
                "suggested_style": sug,
                "reason": reason,
            }

        resolved = good_saves + closed_too_early + stalled
        if resolved < 3:
            rec_txt = "Gathering live data — once 3+ early exits finish their 4-hour check, a clear verdict will appear here."
        elif closed_too_early >= max(3, int(good_saves * 1.5)):
            rec_txt = (
                f"{closed_too_early} early exits later hit full TP vs {good_saves} saves — "
                "consider switching Protection Style to Patient so more winners reach full target."
            )
        else:
            rec_txt = (
                f"Early profit-lock is working well: {good_saves} Good Saves (avoided reversals) "
                f"vs {closed_too_early} Closed Too Early."
            )
        return {
            "watching": watching,
            "good_saves": good_saves,
            "closed_too_early": closed_too_early,
            "stalled": stalled,
            "recommendation": rec_txt,
            "by_symbol": by_symbol,
        }

    def compute_dna_tweaks(self, min_trades_per_symbol: int = 8) -> dict[str, Any]:
        """Derive bounded, plain-English rule tweaks from diagnosed closed live trades."""
        by_sym: dict[str, list[dict[str, Any]]] = defaultdict(list)
        tag_counts: dict[str, int] = defaultdict(int)
        closed_all: list[dict[str, Any]] = []

        for rec in self.records.values():
            if not rec.get("closed"):
                continue
            # Strictly isolate Day-Trading self-learning from experimental Scalp Lab trades
            if str(rec.get("trade_mode", "day")).lower() == "scalp":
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

        recent_raw = sorted(
            self.records.values(),
            key=lambda r: int(r.get("entry_epoch", 0)),
            reverse=True,
        )[:12]
        recent = []
        for r in recent_raw:
            item = dict(r)
            if item.get("closed"):
                item["diagnosis"] = build_plain_english_diagnosis(record=item, symbol_tweaks=symbol_tweaks)
            recent.append(item)
        return {
            "total_recorded": len(self.records),
            "total_closed_diagnosed": len(closed_all),
            "min_trades_for_tweak": min_trades_per_symbol,
            "diagnosis_counts": dict(tag_counts),
            "symbol_tweaks": symbol_tweaks,
            "dna_lessons": lessons,
            "post_exit_summary": self.compute_post_exit_summary(),
            "recent_dna_trades": recent,
        }

    def get_diagnosis(
        self,
        contract_id: int | str,
        closed_trade: dict[str, Any] | None = None,
        symbol_tweaks: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cid = str(contract_id)
        rec = self.records.get(cid)
        return build_plain_english_diagnosis(record=rec, closed_trade=closed_trade, symbol_tweaks=symbol_tweaks)

    def compute_mode_scorecard(self, trade_mode: str = "scalp") -> dict[str, Any]:
        """Compute independent performance metrics for 'scalp' or 'day' closed trades."""
        want = "scalp" if str(trade_mode).lower() == "scalp" else "day"
        rows = [
            r
            for r in self.records.values()
            if r.get("closed") and str(r.get("trade_mode", "day")).lower() == want
        ]
        rows.sort(key=lambda r: int(r.get("closed_epoch") or r.get("entry_epoch") or 0))
        total = len(rows)
        wins = sum(1 for r in rows if bool(r.get("won")))
        losses = total - wins
        pnls = [float(r.get("pnl_usd") or 0.0) for r in rows]
        gross_win = sum(p for p in pnls if p > 0.0)
        gross_loss = sum(abs(p) for p in pnls if p < 0.0)
        pf = (gross_win / gross_loss) if gross_loss > 0.0 else (9.99 if gross_win > 0.0 else 0.0)
        net = round(sum(pnls), 2)
        r_vals = [float(r.get("r_multiple") or 0.0) for r in rows]
        avg_r = round(sum(r_vals) / total, 2) if total else 0.0
        holds: list[float] = []
        for r in rows:
            e_ep = int(r.get("entry_epoch") or 0)
            c_ep = int(r.get("closed_epoch") or 0)
            if e_ep > 0 and c_ep >= e_ep:
                holds.append((c_ep - e_ep) / 60.0)
        avg_hold_min = round(sum(holds) / len(holds), 1) if holds else 0.0

        # Peak-to-trough dollar drawdown on closed equity curve
        cum = 0.0
        peak = 0.0
        max_dd = 0.0
        for p in pnls:
            cum += p
            if cum > peak:
                peak = cum
            dd = peak - cum
            if dd > max_dd:
                max_dd = dd

        by_sym: dict[str, dict[str, Any]] = {}
        for r in rows:
            s = str(r.get("symbol") or "UNKNOWN")
            bucket = by_sym.setdefault(s, {"trades": 0, "wins": 0, "losses": 0, "net_pnl_usd": 0.0})
            bucket["trades"] += 1
            if r.get("won"):
                bucket["wins"] += 1
            else:
                bucket["losses"] += 1
            bucket["net_pnl_usd"] = round(bucket["net_pnl_usd"] + float(r.get("pnl_usd") or 0.0), 2)
        for s, b in by_sym.items():
            b["win_rate_pct"] = round((b["wins"] / b["trades"]) * 100.0, 1) if b["trades"] else 0.0

        return {
            "trade_mode": want,
            "total_trades": total,
            "wins": wins,
            "losses": losses,
            "win_rate_pct": round((wins / total) * 100.0, 1) if total else 0.0,
            "profit_factor": round(pf, 2),
            "net_pnl_usd": net,
            "avg_r": avg_r,
            "avg_hold_min": avg_hold_min,
            "max_drawdown_usd": round(max_dd, 2),
            "by_symbol": by_sym,
        }

    def enrich_closed_trades(
        self,
        closed_trades: list[dict[str, Any]],
        symbol_tweaks: dict[str, Any] | None = None,
        scalp_contract_ids: set[int] | None = None,
        real_scalp_contract_ids: set[int] | None = None,
    ) -> list[dict[str, Any]]:
        """Return copies of closed Deriv trades with plain-English `diagnosis`, `trade_mode`, & `scalp_kind` attached."""
        out: list[dict[str, Any]] = []
        s_ids = scalp_contract_ids or set()
        rs_ids = real_scalp_contract_ids or set()
        for t in closed_trades:
            item = dict(t)
            cid = str(t.get("contract_id", "")).strip()
            cid_int: int | None = None
            if cid:
                try:
                    cid_int = int(cid.removesuffix(".0"))
                except ValueError:
                    cid_int = None
            rec = self.records.get(cid) if cid else None
            if rec is None and cid_int is not None:
                rec = self.records.get(str(cid_int))

            is_scalp = (
                (cid_int is not None and (cid_int in s_ids or cid_int in rs_ids))
                or (rec is not None and str(rec.get("trade_mode", "day")).lower() == "scalp")
            )
            item["trade_mode"] = "scalp" if is_scalp else "day"
            sym = str(t.get("symbol") or (rec.get("symbol") if rec else "") or "")
            if is_scalp:
                strat = str((rec or {}).get("strategy") or "")
                role = str((rec or {}).get("ticket_role") or "")
                if strat == "fundamental_news_scalp" or role == "SCALP_NEWS_DEMO":
                    item["scalp_kind"] = "fx_news"
                elif sym.startswith("frx"):
                    item["scalp_kind"] = "fx_tech"
                else:
                    item["scalp_kind"] = "synthetic"
            else:
                item["scalp_kind"] = None
            item["diagnosis"] = build_plain_english_diagnosis(
                record=rec, closed_trade=t, symbol_tweaks=symbol_tweaks
            )
            out.append(item)
        return out
