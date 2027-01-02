from __future__ import annotations

import asyncio
import csv
import hmac
import json
import logging
import os
import secrets
import time
import urllib.parse
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import websockets
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.auth.store import AuthStore

from src.backtest.report import generate_report
from src.backtest.simulator import BacktestSimulator
from src.config import load_config
from src.data.deriv_account import (
    DERIV_OAUTH2_AUTH_URL,
    OAUTH2_TOKEN_PREFIX,
    OAUTH_TOKEN_PREFIX,
    DerivDemoClient,
    exchange_deriv_oauth2_code,
    generate_pkce_pair,
    is_pkce_client_id,
    verify_deriv_oauth_token_async,
)
from src.data.candle_archive import CandleArchive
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
    ForexAsianBreakoutEngine,
    ForexTrendPullbackEngine,
)
from src.engine.mt5_strategies import (
    MT5DonchianBreakoutConfig,
    MT5DonchianBreakoutEngine,
    MT5H4BreakoutRetestEngine,
    MT5MeanReversionEngine,
    MT5SqueezeMACDEngine,
    MT5SuperTrendEngine,
    MT5TrendlineEngine,
    MultiStrategyEnsembleEngine,
)
from src.learning.analyzer import (
    analyze_trades,
    collect_trade_history,
    sync_closed_demo_trades,
)
from src.learning.autolearn import AutonomousLearner, is_forex_symbol
from src.learning.scalp_autolearn import ScalpAutoLearner
from src.live.chart_snapshot import FRIENDLY_STRATEGIES, render_chart_snapshot
from src.live.deriv_hub import DerivStreamHub
from src.live.executor import DerivDemoExecutor, select_multiplier_for_sl
from src.live.news_shield import EconomicNewsShield
from src.live.notifier import AlertNotifier, format_wat_timestamp, friendly_direction, friendly_symbol
from src.live.scanner import LiveLSFScanner
from src.engine.fx_strength import check_fx_strength_alignment, compute_fx_currency_strength
from src.engine.news_scalping import FUNDAMENTAL_SCALP_SYMBOLS
from src.engine.scalping import (
    SCALP_DEFAULT_SYMBOLS,
    SCALP_FX_SYMBOLS,
    ScalpCircuitBreaker,
    ScalpConfig,
    compute_scalp_trailing_floor_r,
    evaluate_scalp_position_exit,
)
from src.models import TradeSignal
from src.risk.guardian import RiskGuardian

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPORTS_DIR = PROJECT_ROOT / "reports"
WEB_DIR = PROJECT_ROOT / "web"

SCANNERS: dict[str, LiveLSFScanner] = {}
STREAM_HUB: DerivStreamHub | None = None
_ARCHIVE_DIR = Path(os.environ.get("DATA_DIR") or (PROJECT_ROOT / "data"))
CANDLE_ARCHIVE = CandleArchive(_ARCHIVE_DIR / "candles_archive.db")
EXECUTOR = DerivDemoExecutor(account_mode="demo", allow_real=False)
REAL_EXECUTOR = DerivDemoExecutor(account_mode="real", allow_real=True)
NOTIFIER = AlertNotifier()
NEWS_SHIELD = EconomicNewsShield(window_before_min=30, window_after_min=30)
LEARNER = AutonomousLearner()
AUTH_STORE = AuthStore()
_LEARN_TASK: asyncio.Task[None] | None = None
_MANUAL_LEARN_TASK: asyncio.Task[None] | None = None
_PROFIT_LOCK_TASK: asyncio.Task[None] | None = None
_LEARNING_LOCK = asyncio.Lock()
_EXEC_SYMBOL_LOCKS: dict[str, asyncio.Lock] = {}
_LAST_EXEC_TS: dict[str, float] = {}
_EXEC_SYMBOL_COOLDOWN_SEC: float = 3600.0  # 60-minute per-symbol Day-Trading cooldown (prevents overtrading)
_LIVE_GUARDIANS: dict[str, RiskGuardian] = {}
_LAST_ACCOUNT_BALANCES: dict[str, float] = {}
_PROFIT_LOCK_PEAKS: dict[int, float] = {}
SCALP_CONTRACT_IDS: set[int] = {
    int(cid)
    for cid, rec in LEARNER.dna_recorder.records.items()
    if str(rec.get("trade_mode", "day")).lower() == "scalp" and str(cid).isdigit()
}
_SCALP_CLOSED_FEED_CIDS: set[int] = {
    int(cid)
    for cid, rec in LEARNER.dna_recorder.records.items()
    if str(rec.get("trade_mode", "day")).lower() == "scalp" and rec.get("closed") and str(cid).isdigit()
}
_SCALP_EXEC_LOCKS: dict[str, asyncio.Lock] = {}
_SCALP_GLOBAL_EXEC_LOCK: asyncio.Lock = asyncio.Lock()
# In-memory guard for recently opened scalps (avoids 120s portfolio cache races on simultaneous signals)
_RECENT_SCALP_OPENS: dict[str, tuple[str, float]] = {}  # symbol -> (direction, unix_ts)
# Cross-Bot Real-Money One-Trade-Per-Market guard (prevents Day + Scalp double exposure on same Real symbol)
_RECENT_REAL_SYMBOL_OPENS: dict[str, tuple[str, float]] = {}  # SYMBOL_UPPER -> (mode, unix_ts)


def has_open_real_symbol_exposure(
    symbol: str,
    all_open_real_trades: list[dict[str, Any]],
    recent_opens: dict[str, tuple[str, float]] | None = None,
    now_ts: float | None = None,
) -> tuple[bool, str | None]:
    """Return `(True, reason)` if ANY Real trade (Day or Scalp) is already open on `symbol`.

    Enforces Option 1 (One Real Trade Per Market) across Day Trading and Scalping
    without restricting Demo proving-ground data collection.
    """
    target = str(symbol or "").strip().upper()
    if not target:
        return False, None
    for tr in all_open_real_trades or []:
        t_sym = str(tr.get("symbol") or "").strip().upper()
        if t_sym == target:
            cid = tr.get("contract_id")
            is_sc = cid is not None and str(cid).isdigit() and int(cid) in REAL_SCALP_CONTRACT_IDS
            owner_lbl = "Scalp" if is_sc else "Day"
            return True, f"REAL_CROSS_BOT_SYMBOL_LOCK ({symbol} already has an open Real {owner_lbl} trade)"
    if recent_opens:
        ts_now = float(now_ts if now_ts is not None else time.time())
        entry = recent_opens.get(target)
        if entry is not None:
            o_mode, o_ts = entry
            if (ts_now - o_ts) <= 180.0:
                return True, f"REAL_CROSS_BOT_SYMBOL_LOCK ({symbol} Real {o_mode} trade opened moments ago)"
    return False, None
SCALP_BREAKER = ScalpCircuitBreaker(cfg=ScalpConfig(enabled=False, symbols=SCALP_DEFAULT_SYMBOLS))
REAL_SCALP_DEFAULT_PILOT_SYMBOLS: tuple[str, ...] = ("R_50", "1HZ50V")
REAL_SCALP_CONTRACT_IDS: set[int] = set()
_REAL_SCALP_CLOSED_FEED_CIDS: set[int] = set()
def compute_real_scalp_max_open(balance: float) -> int:
    """Balance-scaled concurrent open trade cap for Real-Money Scalp Pilot (always 1/symbol)."""
    bal = max(0.0, float(balance or 0.0))
    if bal >= 35.0:
        return 4
    if bal >= 15.0:
        return 3
    return 2


REAL_SCALP_BREAKER = ScalpCircuitBreaker(
    cfg=ScalpConfig(
        enabled=False,
        symbols=REAL_SCALP_DEFAULT_PILOT_SYMBOLS,
        risk_per_trade_pct=0.5,
        tp_r=2.0,
        max_open_per_symbol=1,
        max_total_open=2,
        max_daily_trades=0,
        daily_loss_lock_pct=35.0,
        symbol_cooldown_sec=1800.0,
        max_consecutive_losses_symbol=2,
        max_consecutive_losses_global=2,
        streak_pause_sec=14400.0,  # 4-hour pause after 2 consecutive losses (sweet spot for 24/7 synthetics)
        enable_invalidation_cut=False,
    )
)
SCALP_LEARNER = ScalpAutoLearner()
SCALP_LEARNER.refresh(LEARNER.dna_recorder.records)
REAL_MONEY_SEED_WINNERS: set[str] = {"R_50", "cryBTCUSD"}


def max_allowed_rr_for_balance(balance: float) -> float:
    """Balance-Unlocked Profit Goal Ladder: protects small accounts and unlocks bigger goals as balance grows."""
    bal = max(0.0, float(balance or 0.0))
    if bal <= 0.0:
        return 2.0
    if bal < 50.0:
        return 1.5
    if bal < 200.0:
        return 2.0
    if bal < 500.0:
        return 2.5
    return 4.0


def is_real_money_approved(symbol: str, balance: float = 100.0) -> tuple[bool, str]:
    """Demo Proving Ground -> Real-Money A-List Hybrid Filter (4-5 Trades + Rolling 10-Trade Demotion).

    - Fast-Track Promotion (4 trades): >= 75% WR (3W/1L+), PF >= 1.40, net > 0, latest trade won.
    - Standard Promotion (5+ trades): >= 55% WR, PF >= 1.35, net > 0, last 2 trades not both losses.
    - Fast Auto-Demotion (rolling last 10 trades): 3 consecutive losses OR (6+ trades with PF < 1.0 or WR < 45% or net < 0).
    """
    is_paused, pause_reason = _is_symbol_paused(symbol)
    if is_paused:
        return (False, f"PAUSED ({pause_reason})")
    recs = [
        r for r in LEARNER.dna_recorder.records.values()
        if r.get("closed")
        and str(r.get("symbol", "")) == symbol
        and str(r.get("trade_mode", "day")).lower() != "scalp"
    ]
    recs.sort(key=lambda r: float(r.get("closed_at") or r.get("opened_at") or 0.0))
    recent = recs[-10:]
    n = len(recent)
    if n >= 3:
        pnls = [float(r.get("pnl_usd", 0.0) or 0.0) for r in recent]
        wins = sum(1 for p in pnls if p > 0.0)
        gross_win = sum(p for p in pnls if p > 0.0)
        gross_loss = sum(abs(p) for p in pnls if p < 0.0)
        net = sum(pnls)
        wr = wins / n
        pf = (gross_win / gross_loss) if gross_loss > 0.0 else (9.99 if gross_win > 0.0 else 0.0)
        last3_all_losses = all(p <= 0.0 for p in pnls[-3:])
        last2_all_losses = all(p <= 0.0 for p in pnls[-2:])

        # Fast cold-streak auto-demotion (protects Real money even on seed winners)
        if last3_all_losses:
            return (False, f"DEMO_COOLDOWN (3 consecutive losses · {wins}W/{n - wins}L)")
        if n >= 6 and (pf < 1.0 or wr < 0.45 or net < 0.0):
            return (False, f"DEMO_PROVING_ONLY (rolling {wins}W/{n - wins}L, PF {pf:.2f}, ${net:+.2f})")

        # Fast-track at 4 trades (hot confirmation: 3W/1L+, PF >= 1.40, latest won)
        if n == 4 and wr >= 0.75 and pf >= 1.40 and net > 0.0 and pnls[-1] > 0.0:
            return (True, f"A-LIST FAST-TRACK ({wins}W/{n - wins}L, {wr * 100:.0f}% WR, PF {pf:.2f}, +${net:.2f})")

        # Standard promotion at 5+ trades (WR >= 55%, PF >= 1.35, not on 2-loss skid)
        if n >= 5 and wr >= 0.55 and pf >= 1.35 and net > 0.0 and not last2_all_losses:
            return (True, f"A-LIST PROVEN ({wins}W/{n - wins}L, {wr * 100:.0f}% WR, PF {pf:.2f}, +${net:.2f})")
    if symbol in REAL_MONEY_SEED_WINNERS:
        return (True, "A-LIST VERIFIED")
    return (False, "DEMO_PROVING_ONLY (needs 4+ Demo trades @ 75% WR/PF>=1.40 or 5+ @ 55% WR/PF>=1.35)")
_FRIEND_EXECUTORS: dict[str, DerivDemoExecutor] = {}
_FRIEND_EXECUTOR_KEYS: dict[str, tuple[str, str, str]] = {}
_TELEGRAM_LINK_CODES: dict[str, dict[str, Any]] = {}
_NOTIFIED_CLOSED_CIDS: set[int] = set()
_CLOSED_ALERT_SEEDED: bool = False
_REAL_CLOSED_ALERT_SEEDED: bool = False
_PREV_OPEN_DEMO_CIDS: set[int] = set()
_PREV_OPEN_REAL_CIDS: set[int] = set()
_SHIELD_ALERTS_SENT: set[tuple[str, str, str]] = set()
SESSION_COOKIE_NAME = "tta_session"


def _claim_alert_once(alert_key: str, kind: str, chat_id: str | None = None) -> bool:
    """Persistently claim a one-time Telegram alert key in SQLite/Postgres so restarts NEVER resend it."""
    try:
        return AUTH_STORE.mark_alert_sent(alert_key, kind=kind, chat_id=chat_id)
    except Exception as exc:
        logger.debug("Persistent alert dedup check failed for %s: %s", alert_key, exc)
        return True


def _mark_closed_contract_notified(cid: int, kind: str = "closed_trade") -> None:
    """Record a closed contract_id in both RAM and persistent DB so after-trade alerts never repeat."""
    c_int = int(cid)
    _NOTIFIED_CLOSED_CIDS.add(c_int)
    try:
        AUTH_STORE.mark_alert_sent(f"closed:{c_int}", kind=kind, chat_id=_get_owner_telegram_chat_id())
    except Exception as exc:
        logger.debug("Failed persisting closed alert key for #%s: %s", c_int, exc)


def _get_friend_executor(
    user_id: str,
    pat: str,
    app_id: str,
    account_mode: str = "demo",
) -> DerivDemoExecutor:
    """Return a cached, warm DerivDemoExecutor for a friend (avoids cold OTP handshakes & rate limits)."""
    key = (str(pat), str(app_id), str(account_mode or "demo").lower())
    existing = _FRIEND_EXECUTORS.get(user_id)
    if existing is not None and _FRIEND_EXECUTOR_KEYS.get(user_id) == key:
        return existing
    if existing is not None:
        try:
            asyncio.create_task(existing.close())
        except RuntimeError:
            pass
    eff_mode = "real" if str(account_mode or "demo").lower() == "real" else "demo"
    allow_real = eff_mode == "real"
    client = DerivDemoClient(
        env={
            "DERIV_API_BASE": "https://api.derivws.com/trading/v1/options",
            "DERIV_PAT": pat,
            "DERIV_APP_ID": app_id,
            "DERIV_ACCOUNT_MODE": eff_mode,
        }
    )
    inst = DerivDemoExecutor(demo_client=client, account_mode=eff_mode, allow_real=allow_real)
    _FRIEND_EXECUTORS[user_id] = inst
    _FRIEND_EXECUTOR_KEYS[user_id] = key
    return inst


def _get_owner_telegram_chat_id() -> str | None:
    """Return owner's linked Telegram chat_id from DB, falling back to static TELEGRAM_CHAT_ID env."""
    try:
        owners = AUTH_STORE.list_users(role="owner")
        if owners and owners[0].get("telegram_chat_id"):
            return str(owners[0]["telegram_chat_id"]).strip()
    except Exception:
        pass
    return NOTIFIER.chat_id or None


def _notify_owner(
    text: str,
    reply_markup: dict[str, Any] | None = None,
    photo_bytes: bytes | None = None,
) -> None:
    chat_id = _get_owner_telegram_chat_id()
    if not chat_id:
        return
    if photo_bytes:
        NOTIFIER.send_photo_bg(chat_id, photo_bytes, caption=text, reply_markup=reply_markup)
    else:
        NOTIFIER.send_to_bg(chat_id, text, reply_markup=reply_markup)


def _notify_owner_with_chart_bg(
    text: str,
    *,
    symbol: str,
    direction: str,
    entry: float,
    stop_loss: float,
    target_rr: float,
    reply_markup: dict[str, Any] | None = None,
) -> None:
    """Render chart snapshot & send Telegram alert on a background thread without delaying order execution."""
    chat_id = _get_owner_telegram_chat_id()
    if not chat_id or not NOTIFIER.bot_configured:
        return

    def _worker() -> None:
        png: bytes | None = None
        try:
            png, _ = _render_live_snapshot(symbol, direction, entry, stop_loss, None, target_rr)
        except Exception as exc:
            logger.debug("Background chart snapshot failed for %s: %s", symbol, exc)
        if png:
            NOTIFIER.send_photo(chat_id, png, caption=text, reply_markup=reply_markup)
        else:
            NOTIFIER.send_to(chat_id, text, reply_markup=reply_markup)

    import threading
    threading.Thread(target=_worker, daemon=True).start()


SYMBOL_ALIASES: dict[str, str] = {
    "R10": "R_10", "R_10": "R_10", "V10": "R_10", "VOL10": "R_10",
    "R25": "R_25", "R_25": "R_25", "V25": "R_25", "VOL25": "R_25",
    "R50": "R_50", "R_50": "R_50", "V50": "R_50", "VOL50": "R_50",
    "R75": "R_75", "R_75": "R_75", "V75": "R_75", "VOL75": "R_75",
    "R100": "R_100", "R_100": "R_100", "V100": "R_100", "VOL100": "R_100",
    "1HZ25V": "1HZ25V", "V251S": "1HZ25V", "VOL251S": "1HZ25V",
    "1HZ50V": "1HZ50V", "V501S": "1HZ50V", "VOL501S": "1HZ50V",
    "1HZ75V": "1HZ75V", "V751S": "1HZ75V", "VOL751S": "1HZ75V",
    "1HZ100V": "1HZ100V", "V1001S": "1HZ100V", "VOL1001S": "1HZ100V",
    "JD50": "JD50", "JUMP50": "JD50",
    "EURUSD": "frxEURUSD", "EU": "frxEURUSD", "FRXEURUSD": "frxEURUSD",
    "GBPUSD": "frxGBPUSD", "GU": "frxGBPUSD", "FRXGBPUSD": "frxGBPUSD",
    "USDJPY": "frxUSDJPY", "UJ": "frxUSDJPY", "FRXUSDJPY": "frxUSDJPY",
    "GBPJPY": "frxGBPJPY", "GJ": "frxGBPJPY", "FRXGBPJPY": "frxGBPJPY",
    "EURJPY": "frxEURJPY", "EJ": "frxEURJPY", "FRXEURJPY": "frxEURJPY",
    "XAUUSD": "frxXAUUSD", "GOLD": "frxXAUUSD", "XAU": "frxXAUUSD", "FRXXAUUSD": "frxXAUUSD",
    "BTCUSD": "cryBTCUSD", "BTC": "cryBTCUSD", "BITCOIN": "cryBTCUSD", "CRYBTCUSD": "cryBTCUSD",
    "ETHUSD": "cryETHUSD", "ETH": "cryETHUSD", "ETHEREUM": "cryETHUSD", "CRYETHUSD": "cryETHUSD",
}


def resolve_telegram_symbol(query: str) -> str | None:
    clean = "".join(ch for ch in str(query or "").upper() if ch.isalnum() or ch == "_")
    if clean in LIVE_SYMBOL_PROFILES:
        return clean
    return SYMBOL_ALIASES.get(clean)


def _render_live_snapshot(
    symbol: str,
    direction: str | None = None,
    entry: float | None = None,
    stop_loss: float | None = None,
    take_profit: float | None = None,
    target_rr: float | None = None,
) -> tuple[bytes | None, dict[str, Any]]:
    sc = SCANNERS.get(symbol)
    analysis = sc.get_analysis_snapshot() if sc is not None else {"symbol": symbol, "strategy": "lsf"}
    candles: list[dict[str, Any]] = []
    if sc is not None:
        candles = sc.get_recent_m5_dicts(limit=120)
    if len(candles) < 15:
        try:
            df = load_candles(symbol, "M5", PROJECT_ROOT / DEFAULT_CACHE_DIR)
            if not df.empty:
                candles = df.tail(120)[["epoch", "open", "high", "low", "close"]].to_dict(orient="records")
        except Exception:
            pass
    # Compute user-scaled TP line when entry/SL + target_rr are provided without an explicit TP
    eff_tp = take_profit
    if eff_tp is None and entry is not None and stop_loss is not None and target_rr:
        sl_dist = abs(float(entry) - float(stop_loss))
        if sl_dist > 0:
            is_long = str(direction or "").upper() == "LONG"
            eff_tp = float(entry) + (sl_dist * float(target_rr)) if is_long else float(entry) - (sl_dist * float(target_rr))
    png = render_chart_snapshot(
        symbol=symbol,
        candles=candles,
        analysis=analysis,
        direction=direction,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=eff_tp,
        target_rr=target_rr,
        timeframe="M5",
    )
    return png, analysis


def _format_chart_analysis_caption(symbol: str, analysis: dict[str, Any], is_owner: bool = False) -> str:
    sym_name = friendly_symbol(symbol)
    strat = str(analysis.get("strategy") or "lsf")
    sec = analysis.get("secondary_strategy")
    if is_owner:
        strat_lbl = FRIENDLY_STRATEGIES.get(strat, strat)
        if sec and sec != strat:
            strat_lbl = f"{strat_lbl} + {FRIENDLY_STRATEGIES.get(str(sec), str(sec))}"
    else:
        strat_lbl = "TradeAnalyzerAI Engine"
    h4 = str(analysis.get("h4_bias") or "NEUTRAL").upper()
    h1 = str(analysis.get("h1_bias") or "NEUTRAL").upper()
    h4_txt = "Going Up 🟢" if h4 == "LONG" else ("Going Down 🔴" if h4 == "SHORT" else "Sideways ⚪")
    h1_txt = "Going Up 🟢" if h1 == "LONG" else ("Going Down 🔴" if h1 == "SHORT" else "Sideways ⚪")
    ind = analysis.get("indicators") or {}
    verdict = str(ind.get("verdict") or "NEUTRAL")
    votes = (
        f"{ind.get('bull_votes', 0)}/{ind.get('total_votes', 5)}"
        if "BUY" in verdict
        else (f"{ind.get('bear_votes', 0)}/{ind.get('total_votes', 5)}" if "SELL" in verdict else "0/5")
    )
    zones_cnt = len(analysis.get("liquidity_pools") or [])
    px = analysis.get("last_price")
    px_str = f" · Price: <code>{float(px):.4f}</code>" if px is not None else ""
    extra_line = f"Strategy: <b>{strat_lbl}</b>\n" if is_owner else f"Engine: <b>{strat_lbl}</b>\n"
    zones_part = f" · Watching {zones_cnt} key zones" if is_owner else ""
    return (
        f"📊 <b>{sym_name} Live Chart Analysis</b>{px_str}\n"
        f"{extra_line}"
        f"4H Trend: <b>{h4_txt}</b> | 1H Trend: <b>{h1_txt}</b>\n"
        f"5-Indicator Score: <b>{verdict} ({votes})</b>{zones_part}"
    )


def _notify_user(user: dict[str, Any] | None, text: str, reply_markup: dict[str, Any] | None = None) -> None:
    if not user:
        return
    chat_id = str(user.get("telegram_chat_id") or "").strip()
    if not chat_id and user.get("role") == "owner":
        chat_id = _get_owner_telegram_chat_id() or ""
    if chat_id:
        NOTIFIER.send_to_bg(chat_id, text, reply_markup=reply_markup)


def _notify_shield_pause(account_key: str, chat_id: str | None, reason: str | None) -> None:
    if not chat_id or not reason:
        return
    r_up = str(reason).upper()
    if "DAILY_LOSS_LOCK" in r_up:
        kind = "DAILY_LOSS_LOCK"
        headline = "🛡 <b>Daily Loss Cap Triggered</b>"
        body = "Your bot automatically paused new trades for the rest of today to protect your account."
    elif "MAX_DRAWDOWN_KILL_SWITCH" in r_up:
        kind = "MAX_DRAWDOWN_KILL_SWITCH"
        headline = "🚨 <b>Account Kill-Switch Triggered</b>"
        body = "Maximum account drawdown limit was reached. Trading is paused to protect your remaining balance."
    else:
        return
    utc_day = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
    dedup_key = (account_key, utc_day, kind)
    if dedup_key in _SHIELD_ALERTS_SENT:
        return
    _SHIELD_ALERTS_SENT.add(dedup_key)
    if not _claim_alert_once(f"shield:{account_key}:{utc_day}:{kind}", kind="shield", chat_id=chat_id):
        return
    NOTIFIER.send_to_bg(chat_id, f"{headline}\n{body}\n<i>Detail: {reason}</i>")


def _format_approval_alert(card: dict[str, Any], user_target_rr: float, ttl_sec: int) -> str:
    sym_name = friendly_symbol(str(card.get("symbol", "")))
    dir_txt = friendly_direction(str(card.get("direction", "")))
    mins = max(1, int(ttl_sec) // 60)
    rr = round(max(1.5, min(4.0, float(user_target_rr or 2.0))), 2)
    entry = float(card.get("entry", 0.0) or 0.0)
    score = int(card.get("score", 80) or 80)
    return (
        f"⏳ <b>Approval Needed ({mins}m window)</b>\n"
        f"<b>{dir_txt}</b> · {sym_name}\n"
        f"Planned Entry: <code>{entry:.4f}</code> · Confidence: <b>{score}%</b>\n"
        f"Your Profit Goal: <b>1:{rr:g}</b>\n\n"
        f"Tap a button below to place or skip before the entry window expires."
    )


def _fx_currencies(symbol: str) -> set[str]:
    """Return base & quote currencies for a `frxXXXXXX` symbol (e.g. `frxEURUSD` -> {'EUR','USD'})."""
    if not is_forex_symbol(symbol) or len(symbol) < 9:
        return set()
    pair = symbol[3:9].upper()
    return {pair[:3], pair[3:6]}


def compute_auto_risk_shield(
    balance: float,
    risk_pct: float = 1.0,
    risk_mode: str = "pct",
    risk_usd: float = 0.0,
    role: str = "friend",
    target_rr: float = 2.0,
) -> dict[str, Any]:
    """Auto-calculate personalized per-trade risk, daily cap, max open trades, kill-switch & custom R:R.

    Supports both `% of balance` mode and `Fixed $ per trade` mode (hard-capped at <= 6.0% of live
    balance with a $1.00 Deriv minimum floor), plus custom Risk-to-Reward (`1.5`..`4.0`).
    """
    bal = max(0.0, float(balance or 0.0))
    mode = "fixed_usd" if str(risk_mode or "pct").strip().lower() == "fixed_usd" else "pct"
    max_pct = 2.0 if str(role or "friend").lower() == "owner" else 1.0
    clamped_pct = round(max(0.25, min(max_pct, float(risk_pct or 0.5))), 2)
    req_usd = round(max(0.0, float(risk_usd or 0.0)), 2)
    max_allowed_rr = max_allowed_rr_for_balance(bal)
    requested_rr = round(max(1.5, min(4.0, float(target_rr or 2.0))), 2)
    rr = round(min(requested_rr, max_allowed_rr), 2) if bal > 0 else requested_rr
    momentum_watch_r = round(max(1.05, rr * 0.70), 2)
    be_arm_r = compute_adaptive_be_arm_r(rr, bal)
    rr_locked_hint: str | None = None
    if bal > 0 and max_allowed_rr < 4.0:
        next_tier = "$50 for 1:2.0" if bal < 50.0 else ("$200 for 1:2.5" if bal < 200.0 else "$500+ for all goals")
        rr_locked_hint = f"Unlocked up to 1:{max_allowed_rr:g} on ${bal:.2f} balance (reach {next_tier})."

    was_capped = False
    max_fixed_usd = round(max(1.0, bal * 0.06), 2) if bal > 0 else max(1.0, req_usd or 1.0)
    if mode == "fixed_usd" and req_usd > 0.0:
        desired_usd = max(1.0, req_usd)
        if bal > 0 and desired_usd > max_fixed_usd:
            actual_risk_usd = max_fixed_usd
            was_capped = True
        else:
            actual_risk_usd = round(desired_usd, 2)
        eff_risk_pct = round((actual_risk_usd / bal) * 100.0, 2) if bal > 0 else clamped_pct
    else:
        mode = "pct"
        actual_risk_usd = round(max(1.0, bal * (clamped_pct / 100.0)), 2) if bal > 0 else 1.0
        eff_risk_pct = round((actual_risk_usd / bal) * 100.0, 2) if bal > 0 else clamped_pct

    daily_loss_lock_pct = round(min(15.0, max(3.0, eff_risk_pct * 3.0)), 1)
    max_drawdown_kill_pct = round(min(30.0, max(10.0, eff_risk_pct * 10.0)), 1)
    daily_loss_lock_usd = round(bal * (daily_loss_lock_pct / 100.0), 2) if bal > 0 else round(actual_risk_usd * 3.0, 2)
    max_drawdown_kill_usd = round(bal * (max_drawdown_kill_pct / 100.0), 2) if bal > 0 else round(actual_risk_usd * 10.0, 2)
    max_open_trades = 2 if bal < 100.0 else (3 if bal < 500.0 else 5)

    warning: str | None = None
    if eff_risk_pct > 2.5:
        warning = (
            f"Aggressive risk ({eff_risk_pct:.1f}% per trade). Auto-shields cap daily loss at "
            f"-${daily_loss_lock_usd:.2f} ({daily_loss_lock_pct:.1f}%) and max {max_open_trades} open trades."
        )
    elif was_capped:
        warning = (
            f"Requested ${req_usd:.2f}/trade exceeded the 6% safety ceiling and was capped at "
            f"${actual_risk_usd:.2f}/trade for your ${bal:.2f} balance."
        )

    return {
        "balance": round(bal, 2),
        "risk_mode": mode,
        "requested_risk_pct": clamped_pct,
        "requested_risk_usd": req_usd,
        "risk_per_trade_usd": round(actual_risk_usd, 2),
        "effective_risk_pct": round(eff_risk_pct, 2),
        "max_fixed_usd": round(max_fixed_usd, 2),
        "was_capped": was_capped,
        "daily_loss_lock_pct": daily_loss_lock_pct,
        "daily_loss_lock_usd": daily_loss_lock_usd,
        "max_drawdown_kill_pct": max_drawdown_kill_pct,
        "max_drawdown_kill_usd": max_drawdown_kill_usd,
        "max_open_trades": max_open_trades,
        "target_rr": rr,
        "requested_rr": requested_rr,
        "max_allowed_rr": max_allowed_rr,
        "rr_locked_hint": rr_locked_hint,
        "be_arm_r": be_arm_r,
        "default_rr": rr,
        "default_target_usd": round(actual_risk_usd * rr, 2),
        "momentum_watch_r": momentum_watch_r,
        "momentum_watch_usd": round(actual_risk_usd * momentum_watch_r, 2),
        "high_risk_warning": warning,
    }


def _check_live_risk_guardian(
    account_key: str,
    balance: float,
    open_trades: list[dict[str, Any]],
    symbol: str,
    risk_pct: float = 1.0,
    risk_mode: str = "pct",
    risk_usd: float = 0.0,
    role: str = "owner",
) -> tuple[bool, str | None, RiskGuardian | None]:
    """Enforce auto-scaled Layer 3 Daily Loss Lock, Max Drawdown Kill-Switch, and open-trade caps."""
    cfg = load_config(PROJECT_ROOT / "config" / "default_strategy.yaml")
    if balance <= 0:
        return (False, "ZERO_OR_NEGATIVE_BALANCE", None)
    shield = compute_auto_risk_shield(
        balance=balance,
        risk_pct=risk_pct,
        risk_mode=risk_mode,
        risk_usd=risk_usd,
        role=role,
    )
    eff_risk_cfg = replace(
        cfg.risk,
        risk_per_trade_pct=shield["effective_risk_pct"],
        daily_loss_lock_pct=shield["daily_loss_lock_pct"],
        max_drawdown_kill_pct=shield["max_drawdown_kill_pct"],
        max_total_open_trades=shield["max_open_trades"],
    )
    guardian = _LIVE_GUARDIANS.get(account_key)
    prev_bal = _LAST_ACCOUNT_BALANCES.get(account_key)
    # Automatic Withdrawal Detection: if balance drops >15% & >$5 without open-trade losses,
    # reset shield peak/daily baseline cleanly so withdrawals NEVER falsely trip the Kill-Switch!
    if guardian is not None and prev_bal is not None and prev_bal > 0:
        drop_usd = prev_bal - balance
        drop_pct = (drop_usd / prev_bal) * 100.0
        if drop_usd >= 5.0 and drop_pct >= 15.0 and len(open_trades) == 0:
            logger.info(
                "Withdrawal detected for %s ($%.2f -> $%.2f): resetting RiskGuardian baseline cleanly.",
                account_key, prev_bal, balance,
            )
            guardian = RiskGuardian(config=eff_risk_cfg, initial_equity=balance)
            _LIVE_GUARDIANS[account_key] = guardian
    _LAST_ACCOUNT_BALANCES[account_key] = balance

    if guardian is None:
        guardian = RiskGuardian(config=eff_risk_cfg, initial_equity=balance)
        _LIVE_GUARDIANS[account_key] = guardian
    else:
        guardian.config = eff_risk_cfg
    guardian.on_timestamp(int(time.time()), current_equity=balance)

    if guardian.max_dd_killed:
        return (
            False,
            f"MAX_DRAWDOWN_KILL_SWITCH ({guardian.current_drawdown_pct:.2f}% >= {eff_risk_cfg.max_drawdown_kill_pct:.1f}%)",
            guardian,
        )
    if guardian.daily_locked:
        return (
            False,
            f"DAILY_LOSS_LOCK ({guardian.current_daily_loss_pct:.2f}% >= {eff_risk_cfg.daily_loss_lock_pct:.1f}%)",
            guardian,
        )
    if any(t.get("symbol") == symbol for t in open_trades):
        return (False, f"MAX_1_OPEN_{symbol}", guardian)
    sym_ccys = _fx_currencies(symbol)
    if sym_ccys:
        for t in open_trades:
            overlap = sym_ccys & _fx_currencies(str(t.get("symbol", "")))
            if overlap:
                shared = "/".join(sorted(overlap))
                return (False, f"FX_CORRELATION_CAP ({shared} already open)", guardian)
    # Count unique symbols open (so split TP1+TP2 tickets on 1 symbol count as 1 trade slot)
    unique_open_syms = {str(t.get("symbol", "")) for t in open_trades if t.get("symbol")}
    if len(unique_open_syms) >= eff_risk_cfg.max_total_open_trades:
        return (False, f"MAX_{eff_risk_cfg.max_total_open_trades}_TOTAL_OPEN", guardian)
    return (True, None, guardian)

# Per-symbol walk-forward validated live overrides (13 high-liquidity Deriv Multiplier markets)
LIVE_SYMBOL_PROFILES: dict[str, dict[str, Any]] = {
    # Verified 6-month 65/35 Out-of-Sample Winners (Single-SL/TP 1:1 with Deriv Multipliers)
    "R_10": {
        "strategy": "mt5_mean_reversion",
        "rsi_oversold": 25.0,
        "rsi_overbought": 75.0,
        "max_h4_adx": 25.0,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "auto_trade_paused": True,
        "paused_since_epoch": 1798283000,
    },
    "R_25": {
        "strategy": "mt5_squeeze_macd",
        "use_h1_trend_filter": True,
        "min_squeeze_bars": 4,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
        "secondary_strategy": "mt5_mean_reversion",
        "secondary_params": {
            "rsi_oversold": 25.0,
            "rsi_overbought": 75.0,
            "max_h4_adx": 25.0,
            "killzone_start_utc": 0,
            "killzone_end_utc": 24,
        },
    },
    "R_50": {
        "strategy": "h4_breakout_retest",
        "retest_tf": "M15",
        "use_h4_trend_filter": True,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
    },
    "R_75": {
        "strategy": "mt5_squeeze_macd",
        "use_h1_trend_filter": True,
        "min_squeeze_bars": 2,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
        "secondary_strategy": "mt5_mean_reversion",
        "secondary_params": {
            "rsi_oversold": 25.0,
            "rsi_overbought": 75.0,
            "max_h4_adx": 25.0,
            "killzone_start_utc": 0,
            "killzone_end_utc": 24,
        },
    },
    "R_100": {
        "strategy": "forex_trend_pullback",
        "entry_tf": "M15",
        "min_h4_adx": 20.0,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
        "auto_trade_paused": True,
        "paused_since_epoch": 1798276000,
    },
    # Proven 24/7 1-Second Volatility & Jump Indices (Deriv-Multiplier verified!)
    "1HZ25V": {
        "strategy": "forex_trend_pullback",
        "entry_tf": "M15",
        "min_h4_adx": 20.0,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
    },
    "1HZ50V": {
        "strategy": "mt5_trendline",
        "mode": "BOTH",
        "use_h1_trend_filter": True,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
    },
    "1HZ75V": {
        "strategy": "mt5_trendline",
        "mode": "BOTH",
        "use_h1_trend_filter": True,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
        "auto_trade_paused": True,
        "paused_since_epoch": 1798435200,
    },
    "1HZ100V": {
        "strategy": "forex_trend_pullback",
        "entry_tf": "M15",
        "min_h4_adx": 20.0,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
        "secondary_strategy": "mt5_donchian_breakout",
        "secondary_params": {
            "period": 20,
            "sl_atr_mult": 1.5,
            "killzone_start_utc": 0,
            "killzone_end_utc": 24,
        },
    },
    "JD50": {
        "strategy": "mt5_trendline",
        "mode": "BOTH",
        "use_h1_trend_filter": True,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
    },
    # 24/7 Boom & Crash Indices (OOS-verified, starting in Demo Lab Proving Ground!)
    "CRASH500": {
        "strategy": "forex_trend_pullback",
        "entry_tf": "M15",
        "min_h4_adx": 20.0,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
    },
    "BOOM500": {
        "strategy": "h4_breakout_retest",
        "retest_tf": "M15",
        "use_h4_trend_filter": True,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
    },
    "BOOM1000": {
        "strategy": "mt5_mean_reversion",
        "rsi_oversold": 25.0,
        "rsi_overbought": 75.0,
        "max_h4_adx": 25.0,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
    },
    # Forex & Gold (London/NY killzone 07:00-17:00 UTC)
    "frxEURUSD": {
        "strategy": "mt5_trendline",
        "mode": "BREAKOUT",
        "use_h1_trend_filter": False,
        "killzone_start_utc": 7,
        "killzone_end_utc": 17,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
    },
    "frxGBPUSD": {
        "strategy": "forex_asian_breakout",
        "entry_mode": "LIMIT_RETEST",
        "use_h4_trend_filter": True,
        "max_asian_range_atr": 0.75,
        "sl_mode": "OPPOSITE_RANGE",
        "partial_be": False,
        "tp1_r": 1.0,
        "tp1_close_pct": 0.0,
        "tp2_r": 2.0,
    },
    "frxUSDJPY": {
        "strategy": "mt5_mean_reversion",
        "rsi_oversold": 30.0,
        "rsi_overbought": 70.0,
        "max_h4_adx": 25.0,
        "killzone_start_utc": 7,
        "killzone_end_utc": 17,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
    },
    "frxGBPJPY": {
        "strategy": "mt5_trendline",
        "mode": "BOUNCE",
        "use_h1_trend_filter": True,
        "killzone_start_utc": 7,
        "killzone_end_utc": 17,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "auto_trade_paused": True,
        "paused_since_epoch": 1798127100,
    },
    "frxEURJPY": {
        "strategy": "mt5_trendline",
        "mode": "BOTH",
        "use_h1_trend_filter": True,
        "killzone_start_utc": 7,
        "killzone_end_utc": 17,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "auto_trade_paused": True,
        "paused_since_epoch": 1798127100,
    },
    "frxXAUUSD": {
        "strategy": "h4_breakout_retest",
        "retest_tf": "M15",
        "use_h4_trend_filter": True,
        "killzone_start_utc": 7,
        "killzone_end_utc": 17,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
        "secondary_strategy": "forex_asian_breakout",
        "secondary_params": {
            "entry_mode": "LIMIT_RETEST",
            "use_h4_trend_filter": True,
            "max_asian_range_atr": 0.75,
            "sl_mode": "OPPOSITE_RANGE",
            "partial_be": False,
            "killzone_start_utc": 7,
            "killzone_end_utc": 17,
        },
    },
    # 24/7 Crypto (Bitcoin & Ethereum)
    "cryBTCUSD": {
        "strategy": "lsf",
        "entry_mode": "LIMIT_RETRACE",
        "min_confluence_score": 75,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "pinned": True,
        "secondary_strategy": "h4_breakout_retest",
        "secondary_params": {
            "break_tf": "M15",
            "retest_tf": "M15",
            "use_h4_trend_filter": True,
            "require_h1_align": True,
            "fast_break_margin_atr": 0.25,
            "fast_break_min_body_atr": 0.50,
            "fast_retest_tol_atr": 0.40,
            "fast_max_pierce_atr": 0.80,
            "fast_retest_window_bars": 12,
            "killzone_start_utc": 0,
            "killzone_end_utc": 24,
        },
    },
    "cryETHUSD": {
        "strategy": "forex_trend_pullback",
        "entry_tf": "H1",
        "min_h4_adx": 20.0,
        "killzone_start_utc": 0,
        "killzone_end_utc": 24,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
    },
}


_USER_PENDING_SIGNALS: dict[str, list[dict[str, Any]]] = {}


def validate_pending_approval(
    sig: dict[str, Any],
    current_price: float | None,
    now_epoch: int | None = None,
) -> tuple[bool, str | None]:
    """Verify a pending 'Ask Me First' trade is still inside its valid time & price window."""
    now = int(now_epoch if now_epoch is not None else time.time())
    expires_ep = int(sig.get("expires_epoch", 0) or 0)
    if expires_ep > 0 and now > expires_ep:
        return (False, "ENTRY_EXPIRED: The optimum entry window has passed. Waiting for the next clean setup.")

    if current_price is None:
        return (True, None)

    entry = float(sig.get("entry", 0.0) or 0.0)
    sl = float(sig.get("stop_loss", 0.0) or 0.0)
    direction = str(sig.get("direction", "")).upper()
    sl_dist = abs(entry - sl)
    if entry <= 0.0 or sl_dist <= 0.0:
        return (True, None)

    if direction == "LONG":
        if current_price <= sl:
            return (False, "SETUP_INVALIDATED: Price already crossed the Safety Stop — skipped to protect your account.")
        if (current_price - entry) > 0.40 * sl_dist:
            return (False, "PRICE_RAN_AWAY: Price already moved too far past the optimal entry — refused to chase.")
    elif direction == "SHORT":
        if current_price >= sl:
            return (False, "SETUP_INVALIDATED: Price already crossed the Safety Stop — skipped to protect your account.")
        if (entry - current_price) > 0.40 * sl_dist:
            return (False, "PRICE_RAN_AWAY: Price already moved too far past the optimal entry — refused to chase.")

    return (True, None)


def _queue_user_pending_signal(user_id: str, payload: dict[str, Any]) -> None:
    now = int(time.time())
    existing = [
        s for s in _USER_PENDING_SIGNALS.get(user_id, [])
        if s.get("status") == "PENDING" and int(s.get("expires_epoch", 0)) > now
    ]
    # Replace any existing pending card for the same symbol so queue stays clean
    existing = [s for s in existing if s.get("symbol") != payload.get("symbol")]
    existing.insert(0, dict(payload))
    _USER_PENDING_SIGNALS[user_id] = existing[:10]


def _on_live_signal(sig: TradeSignal) -> None:
    """Handle a newly detected live setup (dispatches Auto-Trade or per-user Ask-Me-First)."""
    grade = str(sig.metadata.get("grade", "A+"))
    now_ep = int(time.time())
    strat_used = str((sig.metadata or {}).get("ensemble_member") or (sig.metadata or {}).get("strategy") or "")
    ttl_sec = 1800 if strat_used == "h4_breakout_retest" else 600
    expires_ep = now_ep + ttl_sec

    STATE.pending_signal = {
        "id": f"LIVE-{sig.symbol}-{sig.timestamp}",
        "symbol": sig.symbol,
        "direction": sig.direction.value,
        "grade": grade,
        "score": sig.confluence_score,
        "entry": round(sig.entry_price, 5),
        "stop_loss": round(sig.stop_loss, 5),
        "tp1": round(sig.tp1, 5),
        "tp2": round(sig.tp2, 5),
        "lot_size": 1.0,
        "risk_pct": 1.0,
        "liquidity": f"M15 {sig.metadata.get('pool_kind', 'Pool')} Swept",
        "structure": f"H1 {sig.metadata.get('h1_bias', '')} BOS + M5 CHoCH",
        "flow": sig.reason,
        "supervisor_verdict": f"LIVE {sig.symbol} SETUP DETECTED ({STATE.execution_mode})",
        "status": "PENDING",
        "created_epoch": now_ep,
        "expires_epoch": expires_ep,
        "ttl_sec": ttl_sec,
    }
    if not STATE.emergency_stop:
        asyncio.create_task(_auto_execute_demo(sig, expires_epoch=expires_ep, ttl_sec=ttl_sec))


def _get_owner_risk_prefs() -> tuple[float, str, float, float]:
    """Return owner's configured (risk_pct, risk_mode, risk_usd, target_rr), falling back to (1.0, 'pct', 0.0, 2.0)."""
    try:
        owners = AUTH_STORE.list_users(role="owner")
        if owners:
            o = owners[0]
            return (
                round(max(0.25, min(2.0, float(o.get("risk_pct", 1.0)))), 2),
                str(o.get("risk_mode") or "pct"),
                round(float(o.get("risk_usd") or 0.0), 2),
                round(max(1.5, min(4.0, float(o.get("target_rr") or 2.0))), 2),
            )
    except Exception:
        pass
    return (1.0, "pct", 0.0, 2.0)


def _get_owner_risk_pct() -> float:
    """Return owner's configured risk % (up to 2.0%), falling back to 1.0%."""
    return _get_owner_risk_prefs()[0]


def _get_owner_deriv_client() -> DerivDemoClient:
    """Build Deriv client for owner: uses owner's linked OAuth/token creds if present, else `.env`."""
    try:
        owners = AUTH_STORE.list_users(role="owner")
        if owners:
            creds = AUTH_STORE.get_user_broker_credentials(owners[0]["id"])
            if creds and creds.get("deriv_pat"):
                return DerivDemoClient(
                    env={
                        "DERIV_API_BASE": "https://api.derivws.com/trading/v1/options",
                        "DERIV_PAT": creds["deriv_pat"],
                        "DERIV_APP_ID": creds.get("deriv_app_id") or "",
                        "DERIV_ACCOUNT_MODE": STATE.trading_account_mode,
                    }
                )
    except Exception:
        pass
    return DerivDemoClient()


async def _auto_execute_demo(
    sig: TradeSignal,
    expires_epoch: int | None = None,
    ttl_sec: int = 600,
) -> None:
    sym_lock = _EXEC_SYMBOL_LOCKS.setdefault(sig.symbol, asyncio.Lock())
    async with sym_lock:
        await _auto_execute_demo_locked(sig, expires_epoch=expires_epoch, ttl_sec=ttl_sec)


async def _auto_execute_demo_locked(
    sig: TradeSignal,
    expires_epoch: int | None = None,
    ttl_sec: int = 600,
) -> None:
    try:
        # Strict per-symbol cooldown: prevents double-firing 2 identical trades seconds apart
        now_mono = time.time()
        last_ts = _LAST_EXEC_TS.get(sig.symbol, 0.0)
        if now_mono - last_ts < _EXEC_SYMBOL_COOLDOWN_SEC:
            sc_cd = SCANNERS.get(sig.symbol)
            if sc_cd is not None:
                sc_cd._log_event("COOLDOWN", f"Skipped duplicate {sig.direction.value} within {int(_EXEC_SYMBOL_COOLDOWN_SEC)}s")
            if STATE.pending_signal and STATE.pending_signal.get("symbol") == sig.symbol:
                STATE.pending_signal["status"] = "SKIPPED (DUPLICATE_COOLDOWN)"
            return

        # Closed-loop self-learning guardrail: respect auto-pause, muted buckets, and Trade DNA rules
        now_ep = int(now_mono)
        exp_ep = int(expires_epoch if expires_epoch is not None else (now_ep + ttl_sec))
        now_utc_hour = datetime.now(tz=timezone.utc).hour
        sc = SCANNERS.get(sig.symbol)
        # Paused markets stay monitored in background & auto-retested every 6h; never traded until AI reactivates
        is_paused_sym, pause_reason = _is_symbol_paused(sig.symbol)
        if is_paused_sym:
            if sc is not None:
                sc._log_event("PAUSED MARKET", f"Skipped {sig.direction.value}: {pause_reason}")
            if STATE.pending_signal and STATE.pending_signal.get("symbol") == sig.symbol:
                STATE.pending_signal["status"] = "PAUSED (Monitoring Only)"
            return
        dna_ctx = sc.get_market_dna_context() if sc is not None else {"symbol": sig.symbol, "strategy": "unknown"}
        if sig.metadata and sig.metadata.get("ensemble_member"):
            dna_ctx["strategy"] = str(sig.metadata["ensemble_member"])
        blocked, block_reason = LEARNER.should_block_signal(
            sig.symbol, sig.direction.value, now_utc_hour, dna_context=dna_ctx
        )
        if blocked:
            if STATE.pending_signal:
                STATE.pending_signal["status"] = f"SKIPPED ({block_reason})"
            return

        # Live Cold-Streak Cooldown (Demo Lab + Real): pause any symbol for 6h after 3 consecutive live losses
        cold_paused, cold_reason = _is_symbol_in_live_cold_streak(sig.symbol, now_ep=now_ep)
        if cold_paused:
            if sc is not None:
                sc._log_event("COLD STREAK COOLDOWN", f"Skipped {sig.direction.value}: {cold_reason}")
            if STATE.pending_signal and STATE.pending_signal.get("symbol") == sig.symbol:
                STATE.pending_signal["status"] = f"SKIPPED ({cold_reason})"
            return

        # Live Chart Multi-Indicator Confluence Gate (EMA20/50/200, SuperTrend, MACD, RSI)
        if sc is not None:
            ind_check = sc.evaluate_indicator_confluence(sig.direction.value)
            dna_ctx["indicator_score_pct"] = ind_check["score_pct"]
            dna_ctx["indicator_verdict"] = ind_check["verdict"]
            if not ind_check["allow_trade"]:
                ind_reason = str(ind_check["block_reason"] or "INDICATOR_CONFLUENCE_BLOCK")
                sc._log_event("INDICATOR FILTER", f"Skipped {sig.direction.value}: {ind_reason}")
                if STATE.pending_signal:
                    STATE.pending_signal["status"] = f"SKIPPED ({ind_reason})"
                return

        risk_mult = LEARNER.risk_multiplier_for(sig.symbol)  # 0.5x on live drift, 1.0x normal
        profile = LEARNER.profiles.get(sig.symbol) or LIVE_SYMBOL_PROFILES.get(sig.symbol, {"tp2_r": 2.0})
        tp2_r = LEARNER.effective_tp2_r(sig.symbol, float(profile.get("tp2_r", 2.0)))
        tp1_r = min(1.0, tp2_r * 0.5)

        base_card = {
            "id": f"SIG-{sig.symbol}-{sig.timestamp}",
            "symbol": sig.symbol,
            "direction": sig.direction.value,
            "entry": round(sig.entry_price, 5),
            "stop_loss": round(sig.stop_loss, 5),
            "tp1": round(sig.tp1, 5),
            "tp2": round(sig.tp2, 5),
            "tp1_r": tp1_r,
            "tp2_r": tp2_r,
            "score": sig.confluence_score,
            "reason": sig.reason,
            "created_epoch": now_ep,
            "expires_epoch": exp_ep,
            "ttl_sec": ttl_sec,
            "status": "PENDING",
            "dna_ctx": dna_ctx,
        }

        # Fundamental High-Impact Economic News Shield (Forex, Gold, and US-macro Crypto; Synthetics unaffected)
        news_ok, news_reason = NEWS_SHIELD.check_symbol(sig.symbol)
        if not news_ok:
            if STATE.pending_signal:
                STATE.pending_signal["status"] = f"SKIPPED ({news_reason})"
            logger.info("Signal skipped by Fundamental News Shield on %s: %s", sig.symbol, news_reason)
            return

        # BabyPips MarketMilk FX Currency Strength Gate (blocks choppy/counter-strength FX entries)
        fx_strength_snap = compute_fx_currency_strength(SCANNERS)
        fx_ok, fx_reason = check_fx_strength_alignment(sig.symbol, sig.direction, fx_strength_snap)
        if not fx_ok:
            if STATE.pending_signal:
                STATE.pending_signal["status"] = f"SKIPPED ({fx_reason})"
            logger.info("Signal skipped by FX Currency Strength Matrix on %s: %s", sig.symbol, fx_reason)
            return

        # Record cooldown timestamp before placing any trades so a second simultaneous signal cannot slip through
        _LAST_EXEC_TS[sig.symbol] = time.time()

        # 1. Owner handling: Auto-Trade vs Ask Me First (1-Tap Approval)
        recs: list[dict[str, Any]] = []
        owners = AUTH_STORE.list_users(role="owner")
        owner_id = owners[0]["id"] if owners else "owner"
        owner_rr_pref = _get_owner_risk_prefs()[3]
        setup_png: bytes | None = None

        if STATE.execution_mode == "1-Tap Approval":
            _queue_user_pending_signal(owner_id, base_card)
            _notify_owner_with_chart_bg(
                _format_approval_alert(base_card, owner_rr_pref, ttl_sec),
                symbol=sig.symbol,
                direction=sig.direction.value,
                entry=float(sig.entry_price),
                stop_loss=float(sig.stop_loss),
                target_rr=owner_rr_pref,
                reply_markup=NOTIFIER.build_approval_markup(base_card["id"]),
            )
        else:
            owner_risk_pct, owner_risk_mode, owner_risk_usd, owner_target_rr = _get_owner_risk_prefs()

            async def _run_owner_leg(is_real_leg: bool) -> list[dict[str, Any]]:
                leg_mode = "real" if is_real_leg else "demo"
                leg_exec = REAL_EXECUTOR if is_real_leg else EXECUTOR
                leg_key = "owner:real" if is_real_leg else "owner"
                leg_exec.client = _get_owner_deriv_client()
                leg_exec.set_account_mode(leg_mode, allow_real=is_real_leg)

                leg_book = await leg_exec.get_demo_trades(limit=25, portfolio_ttl=120.0, profit_table_ttl=90.0)
                if not is_real_leg:
                    closed_list = leg_book.get("closed_trades", [])
                    sync_closed_demo_trades(closed_list)
                    if LEARNER.dna_recorder.finalize_closed_trades(closed_list) > 0:
                        LEARNER.refresh_dna_tweaks()
                leg_open_raw = leg_book.get("open_trades", [])
                # 100% Isolation: Day Trading ignores open Scalp Lab contracts for symbol & total slot caps
                leg_open = [
                    t for t in leg_open_raw
                    if not (
                        not is_real_leg
                        and t.get("contract_id") is not None
                        and int(t["contract_id"]) in SCALP_CONTRACT_IDS
                    )
                ]
                leg_acc = _get_owner_deriv_client().get_active_account(
                    account_mode=leg_mode, allow_real=is_real_leg
                )
                leg_bal = float(leg_acc.get("balance", 0.0))
                if is_real_leg:
                    real_ok, real_reason = is_real_money_approved(sig.symbol, balance=leg_bal)
                    if not real_ok:
                        if STATE.pending_signal:
                            STATE.pending_signal["status"] = f"DEMO LAB ONLY ({real_reason})"
                        return []
                    # Option 1: Cross-Bot One Real Trade Per Market (never stack Day + Scalp on same Real symbol)
                    dup_real, dup_reason = has_open_real_symbol_exposure(
                        sig.symbol, leg_open_raw, _RECENT_REAL_SYMBOL_OPENS
                    )
                    if dup_real:
                        logger.info("Real Day trade skipped on %s: %s", sig.symbol, dup_reason)
                        return []
                leg_shield = compute_auto_risk_shield(
                    balance=leg_bal,
                    risk_pct=owner_risk_pct,
                    risk_mode=owner_risk_mode,
                    risk_usd=owner_risk_usd,
                    role="owner",
                    target_rr=owner_target_rr,
                )
                allowed, risk_reason, _ = _check_live_risk_guardian(
                    leg_key,
                    leg_bal,
                    leg_open,
                    sig.symbol,
                    risk_pct=owner_risk_pct,
                    risk_mode=owner_risk_mode,
                    risk_usd=owner_risk_usd,
                    role="owner",
                )
                if not allowed:
                    if not is_real_leg and STATE.pending_signal:
                        STATE.pending_signal["status"] = f"SKIPPED ({risk_reason})"
                    _notify_shield_pause(leg_key, _get_owner_telegram_chat_id(), risk_reason)
                    return []
                risk_usd = round(max(1.0, leg_shield["risk_per_trade_usd"] * risk_mult), 2)
                leg_tp2_r = leg_shield["target_rr"]
                leg_tp1_r = min(1.0, leg_tp2_r * 0.5)
                leg_recs = await leg_exec.execute_split_trade(
                    symbol=sig.symbol,
                    direction=sig.direction.value,
                    total_risk_usd=risk_usd,
                    tp1_r=leg_tp1_r,
                    tp2_r=leg_tp2_r,
                    entry_price=float(sig.entry_price),
                    stop_loss=float(sig.stop_loss),
                )
                if is_real_leg and leg_recs:
                    _RECENT_REAL_SYMBOL_OPENS[sig.symbol.upper()] = ("day", time.time())
                if not is_real_leg:
                    for rec in leg_recs:
                        if rec.get("contract_id") is not None:
                            LEARNER.dna_recorder.record_entry(
                                contract_id=rec["contract_id"],
                                symbol=sig.symbol,
                                direction=sig.direction.value,
                                stake_usd=float(rec.get("buy_price", risk_usd)),
                                tp_usd=float(rec.get("take_profit_usd", risk_usd * leg_tp2_r)),
                                ticket_role=str(rec.get("ticket_role", "SINGLE_TRAILING_STOP")),
                                dna_context=dna_ctx,
                            )
                if leg_recs:
                    owner_leg_alerts["real" if is_real_leg else "demo"] = {
                        "risk_usd": risk_usd,
                        "tp2_r": leg_tp2_r,
                        "be_r": leg_shield.get("be_arm_r", 1.35),
                        "multiplier": leg_recs[0].get("multiplier"),
                    }
                return leg_recs

            owner_leg_alerts: dict[str, dict[str, Any]] = {}
            # Owner True Dual-Run: Demo Lab ALWAYS runs 24/7; Real Money runs IN PARALLEL on A-List winners when enabled!
            if STATE.trading_account_mode == "real":
                demo_res, real_res = await asyncio.gather(
                    _run_owner_leg(False),
                    _run_owner_leg(True),
                    return_exceptions=True,
                )
                if isinstance(demo_res, list):
                    recs.extend(demo_res)
                if isinstance(real_res, list):
                    recs.extend(real_res)
            else:
                recs = await _run_owner_leg(False)

            # Send ONE unified Day-Trade Telegram open alert (+ 1 chart) when Real and/or Demo opened
            if owner_leg_alerts:
                sym_name = friendly_symbol(sig.symbol)
                dir_txt = friendly_direction(sig.direction.value)
                r_al = owner_leg_alerts.get("real")
                d_al = owner_leg_alerts.get("demo")
                primary = r_al or d_al or {}
                used_mult = primary.get("multiplier")
                mult_tag = f" · {used_mult}x" if used_mult else ""
                primary_rr = float(primary.get("tp2_r", 2.0))
                if r_al and d_al:
                    r_rk, r_rr = float(r_al["risk_usd"]), float(r_al["tp2_r"])
                    d_rk, d_rr = float(d_al["risk_usd"]), float(d_al["tp2_r"])
                    be_r = float(r_al.get("be_r", 1.35))
                    caption = (
                        f"🚀 <b>Day Trade Opened (REAL + DEMO)</b>\n"
                        f"<b>{dir_txt}</b> · {sym_name}{mult_tag}\n"
                        f"REAL: Risking <b>${r_rk:.2f}</b> · Target <b>1:{r_rr:g} (+${r_rk * r_rr:.2f})</b>\n"
                        f"DEMO: Risking <b>${d_rk:.2f}</b> · Target <b>1:{d_rr:g} (+${d_rk * d_rr:.2f})</b>\n"
                        f"Profit-Lock arms at +{be_r:g}R"
                    )
                else:
                    mode_tag = "REAL MONEY" if r_al else "DEMO LAB"
                    rk = float(primary["risk_usd"])
                    be_r = float(primary.get("be_r", 1.35))
                    caption = (
                        f"🚀 <b>Trade Opened ({mode_tag})</b>\n"
                        f"<b>{dir_txt}</b> · {sym_name}{mult_tag}\n"
                        f"Risking: <b>${rk:.2f}</b> · Target: <b>1:{primary_rr:g} (+${rk * primary_rr:.2f})</b>\n"
                        f"Break-Even+ locks at +${rk * be_r:.2f} (+{be_r:g}R)"
                    )
                _notify_owner_with_chart_bg(
                    caption,
                    symbol=sig.symbol,
                    direction=sig.direction.value,
                    entry=float(sig.entry_price),
                    stop_loss=float(sig.stop_loss),
                    target_rr=primary_rr,
                )

        # 2. Friends handling: TRUE 20-way bounded non-blocking parallel fan-out!
        _pro_exec_sem = asyncio.Semaphore(20)

        async def _execute_pro_friend(friend: dict[str, Any]) -> None:
            if not friend.get("is_pro"):
                return
            pat = friend.get("_deriv_pat")
            app_id = friend.get("_deriv_app_id")
            if not pat or not app_id:
                return
            if str(friend.get("execution_mode", "Demo Autonomous")) == "1-Tap Approval":
                _queue_user_pending_signal(friend["id"], base_card)
                if friend.get("telegram_chat_id"):
                    f_rr = float(friend.get("target_rr") or 2.0)
                    NOTIFIER.send_photo_bg(
                        friend["telegram_chat_id"],
                        setup_png,
                        caption=_format_approval_alert(base_card, f_rr, ttl_sec),
                        reply_markup=NOTIFIER.build_approval_markup(base_card["id"]),
                    )
                return

            async with _pro_exec_sem:
                try:
                    f_mode = "real" if str(friend.get("account_mode", "demo")).lower() == "real" else "demo"
                    is_real_f = f_mode == "real"
                    f_exec = _get_friend_executor(friend["id"], pat, app_id, account_mode=f_mode)
                    # Run sync HTTP account lookup in a worker thread so all 20 Pro legs truly run in parallel
                    f_accounts = await asyncio.to_thread(f_exec.client.get_accounts)
                    target_acc = next(
                        (a for a in f_accounts if a.get("account_id") == friend.get("deriv_account_id")),
                        None,
                    )
                    acc_type_ok = False
                    if target_acc:
                        t_type = str(target_acc.get("account_type", "")).lower()
                        acc_type_ok = (t_type in ("real", "live")) if is_real_f else (t_type == "demo")
                    if target_acc and acc_type_ok:
                        f_bal = float(target_acc.get("balance", 0.0))
                        if is_real_f:
                            f_real_ok, _ = is_real_money_approved(sig.symbol, balance=f_bal)
                            if not f_real_ok:
                                return
                        f_book = await f_exec.get_demo_trades(limit=10, portfolio_ttl=120.0, profit_table_ttl=90.0)
                        f_risk_pct = min(1.0, max(0.25, float(friend.get("risk_pct", 0.5))))
                        f_risk_mode = str(friend.get("risk_mode") or "pct")
                        f_risk_usd = float(friend.get("risk_usd") or 0.0)
                        f_target_rr = round(max(1.5, min(4.0, float(friend.get("target_rr") or 2.0))), 2)
                        f_shield = compute_auto_risk_shield(
                            balance=f_bal,
                            risk_pct=f_risk_pct,
                            risk_mode=f_risk_mode,
                            risk_usd=f_risk_usd,
                            role="friend",
                            target_rr=f_target_rr,
                        )
                        f_allowed, f_reason, _ = _check_live_risk_guardian(
                            f"friend:{friend['id']}:{f_mode}",
                            f_bal,
                            f_book.get("open_trades", []),
                            sig.symbol,
                            risk_pct=f_risk_pct,
                            risk_mode=f_risk_mode,
                            risk_usd=f_risk_usd,
                            role="friend",
                        )
                        if not f_allowed:
                            _notify_shield_pause(f"friend:{friend['id']}:{f_mode}", friend.get("telegram_chat_id"), f_reason)
                            return
                        f_risk = round(max(1.0, f_shield["risk_per_trade_usd"] * risk_mult), 2)
                        f_tp2_r = f_shield["target_rr"]
                        f_tp1_r = min(1.0, f_tp2_r * 0.5)
                        await f_exec.execute_split_trade(
                            symbol=sig.symbol,
                            direction=sig.direction.value,
                            total_risk_usd=f_risk,
                            tp1_r=f_tp1_r,
                            tp2_r=f_tp2_r,
                            entry_price=float(sig.entry_price),
                            stop_loss=float(sig.stop_loss),
                        )
                        if friend.get("telegram_chat_id"):
                            sym_name = friendly_symbol(sig.symbol)
                            dir_txt = friendly_direction(sig.direction.value)
                            mode_lbl = "REAL" if is_real_f else "DEMO"
                            NOTIFIER.send_photo_bg(
                                friend["telegram_chat_id"],
                                setup_png,
                                caption=(
                                    f"🚀 <b>Trade Opened ({mode_lbl})</b>\n"
                                    f"<b>{dir_txt}</b> · {sym_name}\n"
                                    f"Risking: <b>${f_risk:.2f}</b> · Target: <b>1:{f_tp2_r:g} (+${f_risk * f_tp2_r:.2f})</b>"
                                ),
                            )
                except Exception as f_exc:
                    logger.warning("Friend execution skipped for %s: %s", friend.get("id"), f_exc)

        pro_friends = AUTH_STORE.list_active_friends_with_creds()
        if pro_friends:
            await asyncio.gather(*[_execute_pro_friend(f) for f in pro_friends], return_exceptions=True)

        # 3. Built-in $10,000 Practice Wallet friends (users without Deriv linked yet!)
        for p_friend in AUTH_STORE.list_active_practice_friends():
            try:
                if str(p_friend.get("execution_mode", "Demo Autonomous")) == "1-Tap Approval":
                    _queue_user_pending_signal(p_friend["id"], base_card)
                    continue
                p_book = _practice_mark_and_protect_wallet(
                    p_friend["id"], default_rr=float(p_friend.get("target_rr") or 2.0)
                )
                p_bal = float(p_book["balance"])
                p_risk_pct = min(1.0, max(0.25, float(p_friend.get("risk_pct", 0.5))))
                p_risk_mode = str(p_friend.get("risk_mode") or "pct")
                p_risk_usd = float(p_friend.get("risk_usd") or 0.0)
                p_rr = round(max(1.5, min(4.0, float(p_friend.get("target_rr") or 2.0))), 2)
                p_shield = compute_auto_risk_shield(
                    balance=p_bal,
                    risk_pct=p_risk_pct,
                    risk_mode=p_risk_mode,
                    risk_usd=p_risk_usd,
                    role="friend",
                    target_rr=p_rr,
                )
                p_allowed, _, _ = _check_live_risk_guardian(
                    f"practice:{p_friend['id']}",
                    p_bal,
                    p_book.get("open_trades", []),
                    sig.symbol,
                    risk_pct=p_risk_pct,
                    risk_mode=p_risk_mode,
                    risk_usd=p_risk_usd,
                    role="friend",
                )
                if p_allowed:
                    p_risk = round(max(1.0, p_shield["risk_per_trade_usd"] * risk_mult), 2)
                    _practice_open_trade(
                        user_id=p_friend["id"],
                        symbol=sig.symbol,
                        direction=sig.direction.value,
                        entry_price=float(sig.entry_price),
                        stop_loss=float(sig.stop_loss),
                        risk_usd=p_risk,
                        target_rr=p_shield["target_rr"],
                        max_open=int(p_shield["max_open_trades"]),
                    )
            except Exception as p_exc:
                logger.warning("Practice wallet execution skipped for %s: %s", p_friend.get("id"), p_exc)
                continue

        _DERIV_TRADES_CACHE["ts"] = 0.0
        _DERIV_ACC_CACHE["ts"] = 0.0
        if STATE.pending_signal and recs:
            ids = ", ".join(f"#{r.get('contract_id')}" for r in recs)
            STATE.pending_signal["status"] = f"AUTO-EXECUTED ({ids})"
    except Exception as exc:
        if STATE.pending_signal:
            STATE.pending_signal["status"] = f"EXEC_ERROR: {exc}"


def _hot_apply_scalp_learned_rules() -> None:
    """Apply isolated ScalpAutoLearner Strength Gate overrides to all active scanners."""
    for sym, sc in list(SCANNERS.items()):
        ov = SCALP_LEARNER.get_symbol_overrides(sym)
        if not ov:
            continue
        sc.apply_scalp_strength_overrides(
            min_adx_strong=float(ov.get("min_adx_strong", 28.0)),
            min_scalp_score=int(ov.get("min_scalp_score", 70)),
        )


def _sync_scalp_breaker_from_state() -> None:
    """Keep `SCALP_BREAKER.cfg` and `REAL_SCALP_BREAKER.cfg` synchronized with persisted `_RuntimeState`."""
    active_syms = list(STATE.scalp_symbols)
    if STATE.scalping_enabled and STATE.fx_scalping_enabled:
        for fs in SCALP_FX_SYMBOLS:
            if fs not in active_syms:
                active_syms.append(fs)
    if STATE.news_scalping_enabled:
        for fs in FUNDAMENTAL_SCALP_SYMBOLS:
            if fs not in active_syms:
                active_syms.append(fs)
    SCALP_BREAKER.cfg = ScalpConfig(
        enabled=bool(STATE.scalping_enabled or STATE.news_scalping_enabled),
        symbols=tuple(active_syms),
        enable_invalidation_cut=bool(STATE.scalp_invalidation_cut),
    )
    real_syms = list(STATE.scalp_real_symbols)
    a_list_fn = globals().get("is_scalp_real_money_ready")
    if callable(a_list_fn):
        promo_pool = list(STATE.scalp_symbols)
        if STATE.fx_scalping_enabled:
            for fs in SCALP_FX_SYMBOLS:
                if fs not in promo_pool:
                    promo_pool.append(fs)
        for sym in promo_pool:
            if sym not in real_syms and a_list_fn(sym)[0]:
                real_syms.append(sym)
    real_acc_cache = globals().get("_DERIV_REAL_ACC_CACHE") or {}
    real_bal_now = float((real_acc_cache.get("data") or {}).get("balance") or 0.0)
    REAL_SCALP_BREAKER.cfg = ScalpConfig(
        enabled=bool(STATE.scalping_enabled and STATE.scalp_real_enabled),
        symbols=tuple(real_syms),
        risk_per_trade_pct=0.5,
        tp_r=2.0,
        max_open_per_symbol=1,
        max_total_open=compute_real_scalp_max_open(real_bal_now),
        max_daily_trades=0,
        daily_loss_lock_pct=35.0,
        symbol_cooldown_sec=1800.0,
        max_consecutive_losses_symbol=2,
        max_consecutive_losses_global=2,
        streak_pause_sec=14400.0,
        enable_invalidation_cut=False,
    )


def _get_post_news_events_for_scanner(symbol: str, epoch: int) -> list[dict[str, Any]]:
    """Return active post-news (+10m..+90m) high-impact events for FX/Gold scalp engines."""
    if not STATE.news_scalping_enabled or STATE.emergency_stop:
        return []
    NEWS_SHIELD.refresh_if_stale(force=False)
    return NEWS_SHIELD.get_post_news_events(symbol, now_epoch=epoch, min_after_min=10, max_after_min=90)


def _on_scalp_signal(sig: TradeSignal) -> None:
    """Isolated Scalp Lab signal callback (Demo-Only; never touches Day-Trading flow)."""
    if STATE.emergency_stop:
        return
    is_news_scalp = str(sig.metadata.get("strategy") or "") == "fundamental_news_scalp"
    if is_news_scalp:
        if not STATE.news_scalping_enabled or sig.symbol not in FUNDAMENTAL_SCALP_SYMBOLS:
            return
    elif sig.symbol in SCALP_FX_SYMBOLS:
        if not (STATE.scalping_enabled and STATE.fx_scalping_enabled):
            return
    else:
        if not STATE.scalping_enabled or sig.symbol not in STATE.scalp_symbols:
            return
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_handle_scalp_signal_async(sig))
    except RuntimeError:
        pass


def _usd_exposure_side(symbol: str, direction: str) -> str | None:
    """Return 'USD_LONG' or 'USD_SHORT' for USD-quoted/based FX/Gold pairs, else None."""
    sym = str(symbol or "").strip()
    if not sym.startswith("frx") or len(sym) < 9:
        return None
    base = sym[3:6].upper()
    quote = sym[6:9].upper()
    dir_u = str(direction or "").upper()
    if dir_u not in ("LONG", "SHORT"):
        return None
    if quote == "USD":
        return "USD_SHORT" if dir_u == "LONG" else "USD_LONG"
    if base == "USD":
        return "USD_LONG" if dir_u == "LONG" else "USD_SHORT"
    return None


def _has_correlated_fx_scalp(
    symbol: str,
    direction: str,
    open_scalps: list[dict[str, Any]],
    recent_opens: dict[str, tuple[str, float]] | None = None,
    now_ts: float | None = None,
) -> tuple[bool, str | None]:
    """Block opening two USD-correlated FX scalps in the same USD direction simultaneously.

    Example: EURUSD LONG and GBPUSD LONG both bet on USD weakness (~90% correlated).
    100% isolated to Scalp Lab — never affects Day Trading.
    """
    side = _usd_exposure_side(symbol, direction)
    if side is None:
        return False, None
    for tr in open_scalps:
        o_sym = str(tr.get("symbol") or "")
        if not o_sym or o_sym == symbol:
            continue
        o_dir = "LONG" if str(tr.get("contract_type", "")).upper() == "MULTUP" else "SHORT"
        if _usd_exposure_side(o_sym, o_dir) == side:
            return (
                True,
                f"Correlated FX scalp already open ({o_sym} {o_dir} shares {side} exposure)",
            )
    if recent_opens:
        ts_now = float(now_ts if now_ts is not None else time.time())
        for o_sym, (o_dir, o_ts) in list(recent_opens.items()):
            if ts_now - o_ts > 180.0:
                continue
            if o_sym == symbol:
                continue
            if _usd_exposure_side(o_sym, o_dir) == side:
                return (
                    True,
                    f"Correlated FX scalp recently opened ({o_sym} {o_dir} shares {side} exposure)",
                )
    return False, None


async def _handle_scalp_signal_async(sig: TradeSignal) -> None:
    """Execute one isolated Owner Demo-Only Scalp trade when Strength Gate & Circuit Breaker pass."""
    async with _SCALP_GLOBAL_EXEC_LOCK:
        is_news_scalp = str(sig.metadata.get("strategy") or "") == "fundamental_news_scalp"
        if STATE.emergency_stop:
            return
        if is_news_scalp and not STATE.news_scalping_enabled:
            return
        if not is_news_scalp and not STATE.scalping_enabled:
            return
        sc_paused, sc_pause_reason = SCALP_LEARNER.is_symbol_paused(sig.symbol)
        if sc_paused:
            logger.info("Scalp Lab auto-paused on %s: %s", sig.symbol, sc_pause_reason)
            return

        # Hybrid 4H-Not-Opposed + 1H + Live Indicator Confluence Gate (RSI 75/25) for ALL scalp instruments
        sc_obj = SCANNERS.get(sig.symbol)
        ind_check: dict[str, Any] | None = None
        if sc_obj is not None:
            ind_check = sc_obj.evaluate_indicator_confluence(
                sig.direction.value,
                ignore_mean_reversion_bypass=True,
                allow_h4_neutral=True,
                rsi_overbought=75.0,
                rsi_oversold=25.0,
            )
            if not ind_check["allow_trade"]:
                block_reason = str(ind_check.get("block_reason") or "HTF_INDICATOR_CONFLUENCE_BLOCK")
                logger.info(
                    "Scalp skipped on %s (%s): %s",
                    sig.symbol,
                    sig.direction.value,
                    block_reason,
                )
                sc_obj._log_event(
                    "SCALP HTF/INDICATOR FILTER",
                    f"Skipped {sig.direction.value} scalp: {block_reason}",
                )
                return

        # Forex / Gold scalp quality gates: news handoff + FX currency strength
        if sig.symbol.startswith("frx"):
            if not is_news_scalp:
                if not STATE.fx_scalping_enabled:
                    return
                NEWS_SHIELD.refresh_if_stale(force=False)
                now_ep = int(time.time())
                news_blocked, news_reason = NEWS_SHIELD.check_symbol(sig.symbol, now_epoch=now_ep)
                if news_blocked:
                    logger.info("Always-On FX Scalp paused for news blackout on %s: %s", sig.symbol, news_reason)
                    return
                if STATE.news_scalping_enabled and NEWS_SHIELD.get_post_news_events(
                    sig.symbol, now_epoch=now_ep, min_after_min=0, max_after_min=90
                ):
                    logger.info("Always-On FX Scalp deferred to Post-News Engine on %s", sig.symbol)
                    return
            fx_snap = compute_fx_currency_strength(SCANNERS)
            fx_ok, fx_reason = check_fx_strength_alignment(sig.symbol, sig.direction, fx_snap)
            if not fx_ok:
                logger.info("Forex Scalp skipped by FX Currency Strength on %s: %s", sig.symbol, fx_reason)
                return

        demo_opened: dict[str, Any] | None = None
        _sync_scalp_breaker_from_state()
        try:
            EXECUTOR.client = _get_owner_deriv_client()
            EXECUTOR.set_account_mode("demo", allow_real=False)
            book = await EXECUTOR.get_demo_trades(limit=25, portfolio_ttl=120.0, profit_table_ttl=90.0)
            open_scalps = [
                t
                for t in book.get("open_trades", [])
                if t.get("contract_id") is not None and int(t["contract_id"]) in SCALP_CONTRACT_IDS
            ]
            demo_acc = _get_owner_deriv_client().get_active_account(account_mode="demo", allow_real=False)
            demo_bal = float(demo_acc.get("balance", 0.0))
            if demo_bal > 0.0:
                now_ts = time.time()
                # Prune expired recent-open entries (>180s)
                for k, (_, ts_val) in list(_RECENT_SCALP_OPENS.items()):
                    if now_ts - ts_val > 180.0:
                        _RECENT_SCALP_OPENS.pop(k, None)
                corr_blocked = False
                if sig.symbol.startswith("frx"):
                    corr_blocked, corr_reason = _has_correlated_fx_scalp(
                        sig.symbol, sig.direction.value, open_scalps, _RECENT_SCALP_OPENS, now_ts
                    )
                    if corr_blocked:
                        logger.info("Forex Scalp skipped by Correlation Guard on %s: %s", sig.symbol, corr_reason)
                if not corr_blocked:
                    allowed, reject_reason = SCALP_BREAKER.can_open(sig.symbol, open_scalps, now_ts, demo_bal)
                    if not allowed:
                        logger.info("Scalp Lab skipped on %s: %s", sig.symbol, reject_reason)
                    else:
                        stake_usd = round(max(1.0, demo_bal * (SCALP_BREAKER.cfg.risk_per_trade_pct / 100.0)), 2)
                        is_fx_tech_scalp = (not is_news_scalp) and sig.symbol.startswith("frx")
                        tp_r = float(SCALP_BREAKER.cfg.fx_tp_r if is_fx_tech_scalp else SCALP_BREAKER.cfg.tp_r)
                        recs = await EXECUTOR.execute_split_trade(
                            symbol=sig.symbol,
                            direction=sig.direction.value,
                            total_risk_usd=stake_usd,
                            tp1_r=1.0,
                            tp2_r=tp_r,
                            entry_price=float(sig.entry_price),
                            stop_loss=float(sig.stop_loss),
                        )
                        SCALP_BREAKER.record_trade_opened(sig.symbol, now_ts)
                        if recs:
                            _RECENT_SCALP_OPENS[sig.symbol] = (sig.direction.value, now_ts)
                        live_dna = sc_obj.get_market_dna_context() if sc_obj is not None else {}
                        real_h4 = str(live_dna.get("h4_bias") or sig.metadata.get("h1_bias", "NEUTRAL"))
                        real_h1 = str(live_dna.get("h1_bias") or sig.metadata.get("h1_bias", "NEUTRAL"))
                        real_ind_verdict = (
                            str(ind_check.get("verdict"))
                            if ind_check and ind_check.get("verdict")
                            else (
                                f"NEWS_{sig.metadata.get('news_event', 'MACRO')}"
                                if is_news_scalp
                                else f"STRENGTH_{sig.metadata.get('strength_score', 0)}"
                            )
                        )
                        dna_ctx = {
                            "strategy": (
                                "fundamental_news_scalp"
                                if is_news_scalp
                                else ("m5_fx_tech_scalp" if is_fx_tech_scalp else "m5_strength_scalp")
                            ),
                            "h4_bias": real_h4,
                            "h1_bias": real_h1,
                            "h4_h1_aligned": (real_h1 != "NEUTRAL" and real_h1 == real_h4),
                            "adx": sig.metadata.get("m15_adx"),
                            "rsi": sig.metadata.get("m5_rsi"),
                            "atr": sig.metadata.get("m5_atr"),
                            "indicator_verdict": real_ind_verdict,
                            "indicator_score_pct": sig.metadata.get("strength_score", 0),
                        }
                        for rec in recs:
                            cid = rec.get("contract_id")
                            if cid is not None:
                                cid_int = int(cid)
                                SCALP_CONTRACT_IDS.add(cid_int)
                                LEARNER.dna_recorder.record_entry(
                                    contract_id=cid_int,
                                    symbol=sig.symbol,
                                    direction=sig.direction.value,
                                    stake_usd=float(rec.get("buy_price", stake_usd)),
                                    tp_usd=float(rec.get("take_profit_usd", stake_usd * tp_r)),
                                    ticket_role="SCALP_NEWS_DEMO" if is_news_scalp else "SCALP_DEMO",
                                    dna_context=dna_ctx,
                                    trade_mode="scalp",
                                )
                        if recs:
                            _DERIV_TRADES_CACHE["ts"] = 0.0
                            _DERIV_ACC_CACHE["ts"] = 0.0
                            demo_opened = {
                                "stake_usd": stake_usd,
                                "tp_r": tp_r,
                                "multiplier": recs[0].get("multiplier"),
                            }
        except Exception as exc:
            logger.warning("Scalp Lab execution failed on %s: %s", sig.symbol, exc)

        # Option B: Isolated Real-Money Scalp Pilot (explicit Owner opt-in)
        real_opened: dict[str, Any] | None = None
        if STATE.scalp_real_enabled and not is_news_scalp and not STATE.emergency_stop:
            real_opened = await _execute_real_scalp_pilot(sig)

        # Send ONE unified Telegram open alert (+ 1 chart) whenever Real and/or Demo opened
        if demo_opened or real_opened:
            sym_name = friendly_symbol(sig.symbol)
            dir_txt = friendly_direction(sig.direction.value)
            used_mult = (real_opened or demo_opened or {}).get("multiplier")
            mult_tag = f" · {used_mult}x" if used_mult else ""
            tp_r_eff = float((real_opened or demo_opened or {}).get("tp_r", SCALP_BREAKER.cfg.tp_r))
            detail_line = (
                f"Catalyst: <b>{sig.metadata.get('news_bias_source', sig.metadata.get('news_event', 'High-Impact News'))}</b>"
                if is_news_scalp
                else f"Strength: <b>{sig.metadata.get('strength_score', 0)}/100</b> (M15 ADX {sig.metadata.get('m15_adx', 0):.1f})"
            )
            lock_txt = (
                "+0.10R at +0.50R · +0.40R at +0.85R · +0.90R at +1.35R"
                if STATE.scalp_real_early_trail
                else "+0.90R at +1.35R · Trails -0.25R at +1.65R"
            )
            if real_opened and demo_opened:
                header = "💵⚡ <b>SCALP OPENED (REAL + DEMO)</b>"
                r_st = float(real_opened["stake_usd"])
                d_st = float(demo_opened["stake_usd"])
                risk_lines = (
                    f"REAL: Risking <b>${r_st:.2f}</b> · Target <b>1:{tp_r_eff:g} (+${r_st * tp_r_eff:.2f})</b>\n"
                    f"DEMO: Risking <b>${d_st:.2f}</b> · Target <b>1:{tp_r_eff:g} (+${d_st * tp_r_eff:.2f})</b>"
                )
            elif real_opened:
                header = "💵⚡ <b>[REAL MONEY] SCALP PILOT Opened</b>"
                r_st = float(real_opened["stake_usd"])
                risk_lines = f"Risking: <b>${r_st:.2f} REAL</b> · Target: <b>1:{tp_r_eff:g} (+${r_st * tp_r_eff:.2f})</b>"
            else:
                header = (
                    "📰 <b>FUNDAMENTAL NEWS SCALP (DEMO) Opened</b>"
                    if is_news_scalp
                    else "⚡ <b>SCALP LAB (DEMO) Opened</b>"
                )
                d_st = float(demo_opened["stake_usd"])  # type: ignore[index]
                risk_lines = f"Risking: <b>${d_st:.2f}</b> · Target: <b>1:{tp_r_eff:g} (+${d_st * tp_r_eff:.2f})</b>"
            _notify_owner_with_chart_bg(
                f"{header}\n"
                f"<b>{dir_txt}</b> · {sym_name}{mult_tag}\n"
                f"{detail_line}\n"
                f"{risk_lines}\n"
                f"Profit-Lock: {lock_txt}",
                symbol=sig.symbol,
                direction=sig.direction.value,
                entry=float(sig.entry_price),
                stop_loss=float(sig.stop_loss),
                target_rr=tp_r_eff,
            )


async def _execute_real_scalp_pilot(sig: TradeSignal) -> dict[str, Any] | None:
    """Execute one isolated Owner Real-Money Scalp Pilot trade on approved pilot/A-List symbols."""
    _sync_scalp_breaker_from_state()
    if sig.symbol not in REAL_SCALP_BREAKER.cfg.symbols:
        return None
    try:
        REAL_EXECUTOR.client = _get_owner_deriv_client()
        REAL_EXECUTOR.set_account_mode("real", allow_real=True)
        real_acc = _get_owner_deriv_client().get_active_account(account_mode="real", allow_real=True)
        real_bal = float(real_acc.get("balance", 0.0) or 0.0)
        stake_usd = round(max(1.0, min(5.0, float(STATE.scalp_real_stake_usd or 1.0))), 2)
        if real_bal < stake_usd:
            logger.info("Real Scalp Pilot skipped on %s: Real balance $%.2f < stake $%.2f", sig.symbol, real_bal, stake_usd)
            return None
        r_book = await REAL_EXECUTOR.get_demo_trades(limit=25, portfolio_ttl=60.0, profit_table_ttl=60.0)
        all_open_real = r_book.get("open_trades", [])
        now_ts = time.time()
        # Option 1: Cross-Bot One Real Trade Per Market (never stack Scalp on a symbol with an open Real Day trade)
        dup_real, dup_reason = has_open_real_symbol_exposure(
            sig.symbol, all_open_real, _RECENT_REAL_SYMBOL_OPENS, now_ts
        )
        if dup_real:
            logger.info("Real Scalp Pilot skipped on %s: %s", sig.symbol, dup_reason)
            return None
        open_real_scalps = [
            t
            for t in all_open_real
            if t.get("contract_id") is not None and int(t["contract_id"]) in REAL_SCALP_CONTRACT_IDS
        ]
        allowed, reject_reason = REAL_SCALP_BREAKER.can_open(sig.symbol, open_real_scalps, now_ts, real_bal)
        if not allowed:
            logger.info("Real Scalp Pilot skipped on %s: %s", sig.symbol, reject_reason)
            return None
        tp_r = float(
            REAL_SCALP_BREAKER.cfg.fx_tp_r
            if sig.symbol.startswith("frx")
            else REAL_SCALP_BREAKER.cfg.tp_r
        )
        recs = await REAL_EXECUTOR.execute_split_trade(
            symbol=sig.symbol,
            direction=sig.direction.value,
            total_risk_usd=stake_usd,
            tp1_r=1.0,
            tp2_r=tp_r,
            entry_price=float(sig.entry_price),
            stop_loss=float(sig.stop_loss),
        )
        REAL_SCALP_BREAKER.record_trade_opened(sig.symbol, now_ts)
        if recs:
            _RECENT_REAL_SYMBOL_OPENS[sig.symbol.upper()] = ("scalp", now_ts)
        for rec in recs:
            cid = rec.get("contract_id")
            if cid is not None:
                REAL_SCALP_CONTRACT_IDS.add(int(cid))
        if recs:
            STATE.save_vault()
            _DERIV_REAL_TRADES_CACHE["ts"] = 0.0
            _DERIV_REAL_ACC_CACHE["ts"] = 0.0
            return {
                "stake_usd": stake_usd,
                "tp_r": tp_r,
                "multiplier": recs[0].get("multiplier"),
            }
        return None
    except Exception as exc:
        logger.warning("Real Scalp Pilot execution failed on %s: %s", sig.symbol, exc)
        return None


def _build_scanner_for_symbol(
    sym: str,
    strategy: str,
    base_cfg,
    overrides: dict[str, Any],
) -> LiveLSFScanner:
    """Instantiate a `LiveLSFScanner` for any inbuilt strategy (plus optional Smart Top-2 secondary engine)."""
    prof = LEARNER.profiles.get(sym) or {}
    if overrides.get("secondary_strategy"):
        sec_strat = overrides.get("secondary_strategy")
        sec_params = overrides.get("secondary_params") or {}
    else:
        sec_strat = prof.get("secondary_strategy")
        sec_params = prof.get("secondary_params") or {}
    sec_engine = (
        LEARNER.build_child_engine(base_cfg, sym, str(sec_strat), sec_params)
        if sec_strat and str(sec_strat) != strategy
        else None
    )
    sec_name = str(sec_strat) if sec_engine is not None else None

    if strategy == "forex_asian_breakout":
        fx_cfg, tm_cfg = LEARNER.build_fx_breakout_config(sym, overrides)
        sym_cfg = replace(base_cfg, trade_management=tm_cfg)
        return LiveLSFScanner(
            config=sym_cfg,
            symbol=sym,
            on_signal=_on_live_signal,
            on_scalp_signal=_on_scalp_signal,
            news_events_provider=_get_post_news_events_for_scanner,
            strategy="forex_asian_breakout",
            fx_breakout_config=fx_cfg,
            secondary_strategy=sec_name,
            secondary_engine=sec_engine,
        )
    if strategy == "forex_trend_pullback":
        tp_cfg, tm_cfg = LEARNER.build_trend_pullback_config(sym, overrides)
        sym_cfg = replace(base_cfg, trade_management=tm_cfg)
        return LiveLSFScanner(
            config=sym_cfg,
            symbol=sym,
            on_signal=_on_live_signal,
            on_scalp_signal=_on_scalp_signal,
            news_events_provider=_get_post_news_events_for_scanner,
            strategy="forex_trend_pullback",
            fx_trend_config=tp_cfg,
            secondary_strategy=sec_name,
            secondary_engine=sec_engine,
        )
    if strategy == "mt5_trendline":
        tl_cfg, tm_cfg = LEARNER.build_mt5_trendline_config(sym, overrides)
        sym_cfg = replace(base_cfg, trade_management=tm_cfg)
        return LiveLSFScanner(
            config=sym_cfg,
            symbol=sym,
            on_signal=_on_live_signal,
            on_scalp_signal=_on_scalp_signal,
            news_events_provider=_get_post_news_events_for_scanner,
            strategy="mt5_trendline",
            mt5_trendline_config=tl_cfg,
            secondary_strategy=sec_name,
            secondary_engine=sec_engine,
        )
    if strategy == "mt5_mean_reversion":
        mr_cfg, tm_cfg = LEARNER.build_mt5_mean_reversion_config(sym, overrides)
        sym_cfg = replace(base_cfg, trade_management=tm_cfg)
        return LiveLSFScanner(
            config=sym_cfg,
            symbol=sym,
            on_signal=_on_live_signal,
            on_scalp_signal=_on_scalp_signal,
            news_events_provider=_get_post_news_events_for_scanner,
            strategy="mt5_mean_reversion",
            mt5_mean_rev_config=mr_cfg,
            secondary_strategy=sec_name,
            secondary_engine=sec_engine,
        )
    if strategy == "mt5_squeeze_macd":
        sq_cfg, tm_cfg = LEARNER.build_mt5_squeeze_config(sym, overrides)
        sym_cfg = replace(base_cfg, trade_management=tm_cfg)
        return LiveLSFScanner(
            config=sym_cfg,
            symbol=sym,
            on_signal=_on_live_signal,
            on_scalp_signal=_on_scalp_signal,
            news_events_provider=_get_post_news_events_for_scanner,
            strategy="mt5_squeeze_macd",
            mt5_squeeze_config=sq_cfg,
            secondary_strategy=sec_name,
            secondary_engine=sec_engine,
        )
    if strategy == "mt5_supertrend":
        st_cfg, tm_cfg = LEARNER.build_mt5_supertrend_config(sym, overrides)
        sym_cfg = replace(base_cfg, trade_management=tm_cfg)
        return LiveLSFScanner(
            config=sym_cfg,
            symbol=sym,
            on_signal=_on_live_signal,
            on_scalp_signal=_on_scalp_signal,
            news_events_provider=_get_post_news_events_for_scanner,
            strategy="mt5_supertrend",
            mt5_supertrend_config=st_cfg,
            secondary_strategy=sec_name,
            secondary_engine=sec_engine,
        )
    if strategy == "h4_breakout_retest":
        br_cfg, tm_cfg = LEARNER.build_h4_breakout_retest_config(sym, overrides)
        sym_cfg = replace(base_cfg, trade_management=tm_cfg)
        return LiveLSFScanner(
            config=sym_cfg,
            symbol=sym,
            on_signal=_on_live_signal,
            on_scalp_signal=_on_scalp_signal,
            news_events_provider=_get_post_news_events_for_scanner,
            strategy="h4_breakout_retest",
            h4_breakout_retest_config=br_cfg,
            secondary_strategy=sec_name,
            secondary_engine=sec_engine,
        )
    sym_lsf = replace(
        base_cfg.lsf,
        entry_mode=overrides.get("entry_mode", base_cfg.lsf.entry_mode),
        min_confluence_score=overrides.get("min_confluence_score", base_cfg.lsf.min_confluence_score),
    )
    sym_tm = replace(
        base_cfg.trade_management,
        tp1_r=overrides.get("tp1_r", base_cfg.trade_management.tp1_r),
        tp2_r=overrides.get("tp2_r", base_cfg.trade_management.tp2_r),
    )
    sym_cfg = replace(base_cfg, lsf=sym_lsf, trade_management=sym_tm)
    if sym in LEARNER.profiles:
        sym_cfg = LEARNER.apply_profile_to_config(sym_cfg, sym)
    return LiveLSFScanner(
        config=sym_cfg,
        symbol=sym,
        on_signal=_on_live_signal,
        on_scalp_signal=_on_scalp_signal,
        news_events_provider=_get_post_news_events_for_scanner,
        strategy="lsf",
        secondary_strategy=sec_name,
        secondary_engine=sec_engine,
    )


def _hot_apply_learned_profiles(base_cfg) -> None:
    """Apply verified learned profiles to running scanners in real time (Layer 3 Risk untouched)."""
    for sym, sc in list(SCANNERS.items()):
        if sym not in LEARNER.profiles:
            continue
        prof = LEARNER.profiles[sym]
        target_strat = str(prof.get("strategy", sc.strategy))
        target_sec = prof.get("secondary_strategy")
        if target_sec == target_strat:
            target_sec = None
        patched = LEARNER.apply_profile_to_config(base_cfg, sym)

        # If the learner switched strategy class or Smart Top-2 pairing, rebuild the scanner cleanly
        if target_strat != sc.strategy or target_sec != sc.secondary_strategy:
            asyncio.create_task(_restart_scanner_with_strategy(sym, target_strat, base_cfg))
            continue

        sc.config = patched
        overrides = LIVE_SYMBOL_PROFILES.get(sym)
        if isinstance(sc.engine, ForexAsianBreakoutEngine):
            fx_cfg, tm_cfg = LEARNER.build_fx_breakout_config(sym, overrides)
            sc.engine.cfg = fx_cfg
            sc.engine.tm = tm_cfg
        elif isinstance(sc.engine, ForexTrendPullbackEngine):
            tp_cfg, tm_cfg = LEARNER.build_trend_pullback_config(sym, overrides)
            sc.engine.cfg = tp_cfg
            sc.engine.tm = tm_cfg
        elif isinstance(sc.engine, MT5TrendlineEngine):
            tl_cfg, tm_cfg = LEARNER.build_mt5_trendline_config(sym, overrides)
            sc.engine.cfg = tl_cfg
            sc.engine.tm = tm_cfg
        elif isinstance(sc.engine, MT5MeanReversionEngine):
            mr_cfg, tm_cfg = LEARNER.build_mt5_mean_reversion_config(sym, overrides)
            sc.engine.cfg = mr_cfg
            sc.engine.tm = tm_cfg
        elif isinstance(sc.engine, MT5SqueezeMACDEngine):
            sq_cfg, tm_cfg = LEARNER.build_mt5_squeeze_config(sym, overrides)
            sc.engine.cfg = sq_cfg
            sc.engine.tm = tm_cfg
        elif isinstance(sc.engine, MT5SuperTrendEngine):
            st_cfg, tm_cfg = LEARNER.build_mt5_supertrend_config(sym, overrides)
            sc.engine.cfg = st_cfg
            sc.engine.tm = tm_cfg
        elif isinstance(sc.engine, MT5H4BreakoutRetestEngine):
            br_cfg, tm_cfg = LEARNER.build_h4_breakout_retest_config(sym, overrides)
            sc.engine.cfg = br_cfg
            sc.engine.tm = tm_cfg
        elif isinstance(sc.engine, MultiStrategyEnsembleEngine):
            asyncio.create_task(_restart_scanner_with_strategy(sym, target_strat, base_cfg))
        else:
            sc.engine.lsf = patched.lsf
            sc.engine.tm = patched.trade_management


async def _restart_scanner_with_strategy(sym: str, strategy: str, base_cfg) -> None:
    """Stop the old scanner for `sym` and register a fresh one on the shared Deriv Stream Hub."""
    old = SCANNERS.get(sym)
    if STREAM_HUB is not None:
        STREAM_HUB.unregister_scanner(sym)
    if old is not None:
        try:
            await old.stop()
        except Exception:
            pass
    overrides = LIVE_SYMBOL_PROFILES.get(sym, {})
    sc = _build_scanner_for_symbol(sym, strategy, base_cfg, overrides)
    SCANNERS[sym] = sc
    if STREAM_HUB is not None:
        STREAM_HUB.register_scanner(sc)
    else:
        sc.start()


async def _run_full_learning_cycle(refresh_candles: bool = True) -> dict[str, Any]:
    """Sync closed Demo trades, refresh stale Deriv M5 caches, run walk-forward learning, and hot-apply.

    Serialized by `_LEARNING_LOCK` so scheduled runs and manual clicks never overlap or mutate concurrently.
    Saves and hot-applies each market incrementally as it finishes.
    """
    async with _LEARNING_LOCK:
        LEARNER.running = True
        LEARNER.progress_pct = 2.0
        LEARNER.progress_message = "Syncing closed Demo trades..."
        try:
            cfg = load_config(PROJECT_ROOT / "config" / "default_strategy.yaml")
            symbols = list(LIVE_SYMBOL_PROFILES.keys())
            try:
                live_book = await EXECUTOR.get_demo_trades(limit=50, portfolio_ttl=120.0, profit_table_ttl=90.0)
                sync_closed_demo_trades(live_book.get("closed_trades", []))
            except Exception as exc:
                logger.warning("Closed demo trade sync skipped during learning cycle: %s", exc)

            cache_status: dict[str, str] = {}
            if refresh_candles:
                cache_status = await LEARNER.refresh_stale_caches(cfg, symbols, months=6, max_age_hours=24.0)

            loop = asyncio.get_running_loop()

            def _on_sym_done(_sym: str, _prof: dict[str, Any]) -> None:
                loop.call_soon_threadsafe(_hot_apply_learned_profiles, cfg)

            res = await asyncio.to_thread(
                LEARNER.run_learning_cycle,
                cfg,
                symbols,
                1000.0,
                _on_sym_done,
            )
            _hot_apply_learned_profiles(cfg)
            res["cache_refresh"] = cache_status
            try:
                _send_owner_learning_report_telegram(res)
            except Exception as rep_exc:
                logger.warning("Owner Telegram learning report skipped: %s", rep_exc)
            return res
        finally:
            LEARNER.running = False
            LEARNER.current_symbol = None


def _send_owner_learning_report_telegram(cycle_res: dict[str, Any]) -> None:
    """Send a concise plain-English summary of what the bot learned to the Owner ONLY on Telegram."""
    lb = _build_market_leaderboard()
    active_list = [m for m in lb if m["tier"] != "PAUSED"]
    paused_list = [m for m in lb if m["tier"] == "PAUSED"]
    recent_cutoff = int(time.time()) - 7 * 86400
    top_winners = [
        m for m in active_list
        if m["total"] > 0
        and m["net_pnl_usd"] > 0
        and int(m.get("last_trade_epoch") or 0) >= recent_cutoff
    ][:3]

    attr = cycle_res.get("attribution") or {}
    working = (attr.get("whats_working") or [])[:2]
    failing = (attr.get("whats_failing") or [])[:2]

    next_wat = datetime.fromtimestamp(
        time.time() + 6 * 3600, tz=timezone(timedelta(hours=1))
    ).strftime("%I:%M %p WAT")

    lines = [
        "🧠 <b>Self-Learning Cycle Complete</b>",
        f"Active Markets: <b>{len(active_list)}</b> · Auto-Paused: <b>{len(paused_list)}</b>",
    ]
    if top_winners:
        lines.append("\n🏆 <b>Top Live Performers:</b>")
        for idx, m in enumerate(top_winners, 1):
            lines.append(
                f"  {idx}. <b>{m['name']}</b> — {m['wins']}W/{m['losses']}L ({m['win_rate_pct']:.0f}%) · <b>+${m['net_pnl_usd']:.2f}</b> [{m['tier']}]"
            )
    if paused_list:
        p_names = ", ".join(m["name"] for m in paused_list[:8])
        lines.append(f"\n⏸ <b>Paused to Protect Balance:</b> {p_names}")
    if working:
        lines.append("\n✅ <b>What's Working:</b>")
        for w in working:
            lines.append(f"  • {w.get('pattern', '')}: {w.get('win_rate', 0):.0f}% wins (${float(w.get('net_pnl', 0)):+.2f})")
    if failing:
        lines.append("\n⚠️ <b>Avoid / Tightened:</b>")
        for f in failing:
            lines.append(f"  • {f.get('pattern', '')}: {f.get('win_rate', 0):.0f}% wins (${float(f.get('net_pnl', 0)):+.2f})")
    lines.append(f"\n⏰ Next automatic learning cycle: <b>{next_wat}</b>")
    _notify_owner("\n".join(lines))


def _launch_background_learning(refresh_candles: bool = True) -> dict[str, Any]:
    """Start a detached background learning task that survives client disconnects / browser closes."""
    global _MANUAL_LEARN_TASK
    already_running = LEARNER.running or (_MANUAL_LEARN_TASK is not None and not _MANUAL_LEARN_TASK.done())
    if not already_running:
        LEARNER.running = True
        LEARNER.progress_pct = 1.0
        LEARNER.progress_message = "Starting 13-market multi-strategy learning cycle..."

        async def _runner() -> None:
            try:
                await _run_full_learning_cycle(refresh_candles=refresh_candles)
            except Exception:
                logger.exception("Manual background learning cycle failed.")
                LEARNER.progress_message = "Learning cycle encountered an error — will retry automatically."
                LEARNER.running = False

        _MANUAL_LEARN_TASK = asyncio.create_task(_runner(), name="manual-learning-cycle")

    return {
        "started": not already_running,
        "already_running": already_running,
        "running": True,
        "progress_pct": LEARNER.progress_pct,
        "progress_message": LEARNER.progress_message,
    }


def _seconds_until_next_learning_cycle(interval_sec: int = 6 * 3600) -> int:
    """Compute exact sleep duration until the next 6h learning cycle (survives deploys/restarts!)."""
    if not LEARNER.profiles:
        return 60
    last_ep = float(getattr(LEARNER, "last_run_epoch", 0.0) or 0.0)
    if last_ep <= 0.0:
        raw_ts = str(LEARNER.last_run_utc or "").strip()
        if not raw_ts:
            return 60
        try:
            if raw_ts.endswith("WAT"):
                wat_tz = timezone(timedelta(hours=1))
                clean = raw_ts[:-3].strip()
                last_dt = datetime.strptime(clean, "%Y-%m-%d %I:%M %p").replace(tzinfo=wat_tz)
            else:
                iso = raw_ts.replace("Z", "+00:00")
                last_dt = datetime.fromisoformat(iso)
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
            last_ep = last_dt.timestamp()
        except Exception:
            return 60
    elapsed = time.time() - last_ep
    if elapsed >= interval_sec:
        return 60
    return max(60, int(interval_sec - elapsed))


async def _periodic_autonomous_learning() -> None:
    """Autonomous background self-learning loop: strictly runs every 6 hours even across restarts."""
    interval_sec = 6 * 3600
    while True:
        try:
            wait_sec = _seconds_until_next_learning_cycle(interval_sec)
            logger.info("Next autonomous learning cycle scheduled in %.1f minutes.", wait_sec / 60.0)
            await asyncio.sleep(wait_sec)
            # Re-check after waking up in case a manual cycle ran while sleeping
            remaining = _seconds_until_next_learning_cycle(interval_sec)
            if remaining > 120:
                continue
            if LEARNER.enabled and not LEARNER.running:
                await _run_full_learning_cycle(refresh_candles=True)
        except asyncio.CancelledError:
            break
        except Exception:
            logger.exception("Autonomous learning background cycle failed; retrying in 5 minutes.")
            await asyncio.sleep(300)


VALID_PROTECTION_STYLES = ("strict", "balanced", "patient")
_PROTECTION_STYLE_CACHE: dict[str, Any] = {"loaded": False, "default": "balanced", "overrides": {}}


def _get_protection_style_config(force_reload: bool = False) -> dict[str, Any]:
    """Return persisted Protection Style config: {'default': 'balanced', 'overrides': {'R_50': 'patient', ...}}."""
    if not _PROTECTION_STYLE_CACHE["loaded"] or force_reload:
        default_style = "balanced"
        overrides: dict[str, str] = {}
        try:
            raw = AUTH_STORE.get_setting("protection_style_config", "")
            if raw:
                parsed = json.loads(raw)
                d = str(parsed.get("default") or "balanced").strip().lower()
                if d in VALID_PROTECTION_STYLES:
                    default_style = d
                raw_ov = parsed.get("overrides") or {}
                if isinstance(raw_ov, dict):
                    for sym_k, st_v in raw_ov.items():
                        sv = str(st_v or "").strip().lower()
                        if sv in VALID_PROTECTION_STYLES and str(sym_k).strip():
                            overrides[str(sym_k).strip()] = sv
        except Exception as exc:
            logger.debug("Protection style config load fallback to balanced: %s", exc)
        _PROTECTION_STYLE_CACHE["default"] = default_style
        _PROTECTION_STYLE_CACHE["overrides"] = overrides
        _PROTECTION_STYLE_CACHE["loaded"] = True
    return {
        "default": str(_PROTECTION_STYLE_CACHE["default"]),
        "overrides": dict(_PROTECTION_STYLE_CACHE["overrides"]),
    }


def _save_protection_style_config(default_style: str, overrides: dict[str, str]) -> dict[str, Any]:
    d = str(default_style or "balanced").strip().lower()
    if d not in VALID_PROTECTION_STYLES:
        d = "balanced"
    clean_ov: dict[str, str] = {}
    for sym_k, st_v in (overrides or {}).items():
        sv = str(st_v or "").strip().lower()
        if sv in VALID_PROTECTION_STYLES and str(sym_k).strip():
            clean_ov[str(sym_k).strip()] = sv
    payload = {"default": d, "overrides": clean_ov}
    AUTH_STORE.set_setting("protection_style_config", json.dumps(payload))
    _PROTECTION_STYLE_CACHE["default"] = d
    _PROTECTION_STYLE_CACHE["overrides"] = dict(clean_ov)
    _PROTECTION_STYLE_CACHE["loaded"] = True
    return payload


def _protection_style_for_symbol(symbol: str | None = None) -> str:
    cfg = _get_protection_style_config()
    if symbol:
        ov = cfg["overrides"].get(str(symbol).strip())
        if ov in VALID_PROTECTION_STYLES:
            return ov
    return cfg["default"]


def compute_adaptive_be_arm_r(target_rr: float = 2.0, balance: float = 1000.0, style: str = "balanced") -> float:
    """Late-stage profit-ratchet arming threshold (in R) scaled to Profit Goal & Protection Style.

    Backtest-proven across 6m H4 Breakout-Retest data (+20.45R vs early +0.50R trailing):
    waits until +1.35R (balanced 1:2.0) before locking profit so H1/H4 swing-day setups
    aren't prematurely stopped out at +0.20R–+0.40R during normal pullbacks.
    """
    rr = max(1.5, min(4.0, float(target_rr or 2.0)))
    is_small = 0.0 < float(balance or 0.0) < 100.0
    st = str(style or "balanced").strip().lower()
    if rr <= 1.60:
        base = 1.05 if is_small else 1.10
    elif rr <= 2.10:
        base = 1.25 if is_small else 1.35
    else:
        base = 1.45 if is_small else 1.55
    if st == "strict":
        return round(max(0.95, base - 0.20), 2)
    if st == "patient":
        return round(min(rr - 0.25, base + 0.15), 2)
    return base


def compute_trailing_floor_r(
    peak_r: float,
    target_rr: float = 2.0,
    balance: float = 1000.0,
    style: str = "balanced",
) -> float | None:
    """Late-Stage Profit Ratchet scaled to Profit Goal, Account Size & Protection Style.

    Backtest-proven (+20.45R across 5 core symbols vs premature +0.50R trailing):
    - Below arm_r (e.g. +1.35R): returns None so swing-day trades can reach full TP.
    - Tier 1 (arm_r..trail_r, e.g. +1.35R..+1.65R): locks +0.85R so big winners never turn red.
    - Tier 2 (trail_r+, e.g. +1.65R+): trails peak - 0.30R to capture runners toward full TP.
    """
    rr = max(1.5, min(4.0, float(target_rr or 2.0)))
    st = str(style or "balanced").strip().lower()
    arm_r = compute_adaptive_be_arm_r(rr, balance, style=st)
    if peak_r < arm_r:
        return None
    gap_adj = -0.05 if st == "strict" else (0.05 if st == "patient" else 0.0)
    if rr <= 1.60:
        trail_r = round(arm_r + 0.25, 2)
        if peak_r < trail_r:
            return 0.65
        return round(max(0.80, peak_r - (0.25 + gap_adj)), 2)
    if rr <= 2.10:
        trail_r = round(arm_r + 0.30, 2)
        if peak_r < trail_r:
            return 0.85
        return round(max(1.10, peak_r - (0.30 + gap_adj)), 2)
    trail_r = round(arm_r + 0.40, 2)
    if peak_r < trail_r:
        return 1.00
    return round(max(1.30, peak_r - (0.35 + gap_adj)), 2)


def should_close_failing_momentum(
    cur_r: float,
    peak_r: float,
    direction: str,
    ind_summary: dict[str, Any] | None,
    target_rr: float = 2.0,
    style: str = "balanced",
) -> tuple[bool, str | None]:
    """Detect dying momentum in an established winning trade (+1.20R+ peak) to bank solid wins."""
    st = str(style or "balanced").strip().lower()
    if st == "strict":
        watch_r = 1.00
        min_lock_r = 0.50
    elif st == "patient":
        watch_r = 1.40
        min_lock_r = 0.80
    else:
        watch_r = 1.20
        min_lock_r = 0.65
    if peak_r < watch_r or cur_r < min_lock_r:
        return (False, None)
    if not ind_summary:
        return (False, None)

    total = int(ind_summary.get("total_votes", 0) or 0)
    if total < 3:
        return (False, None)

    dir_u = str(direction or "").upper()
    if dir_u not in ("LONG", "SHORT"):
        return (False, None)

    oppose = int(ind_summary.get("bear_votes", 0) or 0) if dir_u == "LONG" else int(ind_summary.get("bull_votes", 0) or 0)
    st_dir = str(ind_summary.get("supertrend", "")).upper()
    st_opposed = (dir_u == "LONG" and st_dir == "DOWN") or (dir_u == "SHORT" and st_dir == "UP")

    if st == "patient":
        if oppose >= 4 and st_opposed:
            return (True, f"Patient Guard: extreme reversal ({oppose}/{total} + SuperTrend flipped against {dir_u})")
        if cur_r <= (peak_r - 0.45) and oppose >= 3:
            return (True, f"Patient Guard: profit faded from +{peak_r:.2f}R to +{cur_r:.2f}R ({oppose}/{total} opposed)")
        return (False, None)
    if st == "strict":
        if oppose >= 3:
            return (True, f"Strict Guard: momentum shifted ({oppose}/{total} live indicators flipped against {dir_u})")
        if cur_r <= (peak_r - 0.25) and oppose >= 2:
            return (True, f"Strict Guard: profit faded from +{peak_r:.2f}R to +{cur_r:.2f}R ({oppose}/{total} opposed)")
        return (False, None)

    if oppose >= 4:
        return (True, f"Momentum collapsed ({oppose}/{total} live indicators flipped against {dir_u})")
    if oppose >= 3 and st_opposed:
        return (True, f"SuperTrend reversed + {oppose}/{total} indicators turned against {dir_u}")
    if cur_r <= (peak_r - 0.30) and oppose >= 2:
        return (True, f"Profit faded from +{peak_r:.2f}R to +{cur_r:.2f}R while {oppose}/{total} indicators rolled over")
    return (False, None)


def _position_target_rr(tr: dict[str, Any], default_rr: float) -> float:
    stake = float(tr.get("buy_price") or 0.0)
    tp_usd = float(tr.get("take_profit_usd") or 0.0)
    if stake > 0.0 and tp_usd > 0.0:
        ratio = tp_usd / stake
        if 1.4 <= ratio <= 4.5:
            return round(max(1.5, min(4.0, ratio)), 2)
    return round(max(1.5, min(4.0, float(default_rr or 2.0))), 2)


def _effective_peak_r(cid_int: int, cur_r: float, stake: float) -> float:
    """Return monotonic peak R for `cid_int`, ratcheting upward immediately & persisting Real peaks."""
    mem_peak = _PROFIT_LOCK_PEAKS.get(cid_int, 0.0)
    dna_peak = 0.0
    rec = LEARNER.dna_recorder.records.get(str(cid_int))
    if rec is not None and stake > 0.01:
        dna_mfe = float(rec.get("mfe_usd", 0.0) or 0.0)
        if dna_mfe > 0.0:
            dna_peak = dna_mfe / stake
    peak = max(mem_peak, dna_peak, cur_r, 0.0)
    if peak > mem_peak:
        _PROFIT_LOCK_PEAKS[cid_int] = peak
        if cid_int in REAL_SCALP_CONTRACT_IDS and (peak - mem_peak) >= 0.05 and "STATE" in globals():
            try:
                STATE.save_vault()
            except Exception:
                pass
    return peak


def _compute_trailing_stop_price(tr: dict[str, Any], floor_usd: float | None) -> float | None:
    """Compute the exact chart price where the engaged Trailing Stop / Break-Even floor sits."""
    if floor_usd is None:
        return None
    try:
        cur_spot = float(tr["current_spot"]) if tr.get("current_spot") is not None else None
        entry_spot = float(tr["entry_spot"]) if tr.get("entry_spot") is not None else None
        sl_px = float(tr["stop_loss_price"]) if tr.get("stop_loss_price") is not None else None
        tp_px = float(tr["take_profit_price"]) if tr.get("take_profit_price") is not None else None
        stake = abs(float(tr.get("buy_price") or 0.0))
        sl_usd = abs(float(tr.get("stop_loss_usd") if tr.get("stop_loss_usd") is not None else stake))
        tp_usd = abs(float(tr.get("take_profit_usd") or 0.0))
        profit = float(tr.get("profit", 0.0) or 0.0)

        slope: float | None = None
        if sl_px is not None and tp_px is not None and (tp_usd + sl_usd) > 0.01:
            slope = (tp_px - sl_px) / (tp_usd + sl_usd)
        elif cur_spot is not None and entry_spot is not None and abs(profit) > 1.0:
            slope = (cur_spot - entry_spot) / profit

        if slope is None or slope == 0.0:
            return None

        if cur_spot is not None:
            px = cur_spot + (float(floor_usd) - profit) * slope
        elif sl_px is not None:
            px = sl_px + (float(floor_usd) + sl_usd) * slope
        else:
            return None

        return round(px, 6) if px > 0.0 else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _enrich_open_trades_with_trailing(
    open_trades: list[dict[str, Any]],
    default_rr: float | None = None,
    balance: float = 1000.0,
) -> list[dict[str, Any]]:
    """Attach live Adaptive Trailing Stop peak, locked profit floor, moving SL price & Momentum Guard state."""
    eff_default_rr = float(default_rr) if default_rr is not None else _get_owner_risk_prefs()[3]
    out: list[dict[str, Any]] = []
    for tr in open_trades:
        item = dict(tr)
        cid = item.get("contract_id")
        cid_int = int(cid) if cid is not None else None
        sym_str = str(item.get("symbol") or "")
        # Auto-adopt open Real Pilot trade if Real Day-Trading is OFF (survives redeploys cleanly)
        if (
            cid_int is not None
            and cid_int not in REAL_SCALP_CONTRACT_IDS
            and cid_int not in SCALP_CONTRACT_IDS
            and STATE.scalp_real_enabled
            and STATE.trading_account_mode != "real"
            and sym_str in REAL_SCALP_BREAKER.cfg.symbols
            and balance < 100.0
        ):
            REAL_SCALP_CONTRACT_IDS.add(cid_int)
        is_real_scalp = cid_int is not None and cid_int in REAL_SCALP_CONTRACT_IDS
        is_scalp = (cid_int is not None and cid_int in SCALP_CONTRACT_IDS) or is_real_scalp
        item["trade_mode"] = "scalp" if is_scalp else "day"
        if is_scalp:
            rec_dna = LEARNER.dna_recorder.records.get(str(cid_int)) if cid_int is not None else None
            strat_dna = str((rec_dna or {}).get("strategy") or "")
            role_dna = str((rec_dna or {}).get("ticket_role") or "")
            if strat_dna == "fundamental_news_scalp" or role_dna == "SCALP_NEWS_DEMO":
                item["scalp_kind"] = "fx_news"
            elif sym_str.startswith("frx"):
                item["scalp_kind"] = "fx_tech"
            else:
                item["scalp_kind"] = "synthetic"
        else:
            item["scalp_kind"] = None
        stake = max(0.01, float(item.get("buy_price", 1.0) or 1.0))
        profit = float(item.get("profit", 0.0) or 0.0)
        cur_r = profit / stake
        peak_r = _effective_peak_r(cid_int, cur_r, stake) if cid_int is not None else max(0.0, cur_r)
        if is_scalp:
            ov = SCALP_LEARNER.get_symbol_overrides(sym_str)
            arm_r = float(ov.get("ratchet_arm_r", 1.35))
            lock_r = float(ov.get("ratchet_lock_r", 0.90))
            use_early = bool(STATE.scalp_real_early_trail)
            floor_r = compute_scalp_trailing_floor_r(
                peak_r, arm_r=arm_r, lock_r=lock_r, early_trail=use_early
            )
            floor_usd = round(floor_r * stake, 2) if floor_r is not None else None
            item["trailing_active"] = floor_r is not None
            item["trailing_arm_r"] = 0.50 if use_early else arm_r
            item["protection_style"] = "scalp_early_trail" if use_early else "scalp_ratchet"
            item["momentum_guard_r"] = 1.25
            item["momentum_guard_active"] = peak_r >= 1.25
            item["trailing_peak_usd"] = round(peak_r * stake, 2)
            item["trailing_floor_r"] = floor_r
            item["trailing_floor_usd"] = floor_usd
            item["trailing_stop_price"] = _compute_trailing_stop_price(item, floor_usd)
            out.append(item)
            continue
        pos_rr = _position_target_rr(item, eff_default_rr)
        sym_style = _protection_style_for_symbol(str(item.get("symbol") or ""))
        arm_r = compute_adaptive_be_arm_r(pos_rr, balance, style=sym_style)
        floor_r = compute_trailing_floor_r(peak_r, target_rr=pos_rr, balance=balance, style=sym_style)
        watch_r = round(max(1.05, pos_rr * 0.70), 2)
        floor_usd = round(floor_r * stake, 2) if floor_r is not None else None
        item["trailing_active"] = floor_r is not None
        item["trailing_arm_r"] = arm_r
        item["protection_style"] = sym_style
        item["momentum_guard_r"] = watch_r
        item["momentum_guard_active"] = peak_r >= watch_r
        item["trailing_peak_usd"] = round(peak_r * stake, 2)
        item["trailing_floor_r"] = floor_r
        item["trailing_floor_usd"] = floor_usd
        item["trailing_stop_price"] = _compute_trailing_stop_price(item, floor_usd)
        out.append(item)
    return out


def evaluate_time_decay_harvest(
    age_sec: float, cur_r: float, peak_r: float, balance: float = 1000.0, style: str = "balanced"
) -> tuple[bool, float | None, str]:
    """Ultra-Stale Swing-Day Time-Decay Harvester (only harvests 18h–36h+ stalled winners).

    Backtest-proven across 6m H4 Breakout-Retest data: removing the old 5h/8h/10h early
    harvester (+0.15R–+0.30R) improved portfolio P&L by +20R+ by letting H1/H4 swing-day
    trades finish their move toward +1.4R–+2.0R instead of clipping them mid-swing.
    """
    if age_sec <= 0:
        return False, None, ""
    is_small = 0.0 < float(balance or 0.0) < 100.0
    st = str(style or "balanced").strip().lower()
    if is_small:
        h_stale = 18.0 if st == "strict" else (36.0 if st == "patient" else 24.0)
        h_solid = 12.0 if st == "strict" else (24.0 if st == "patient" else 18.0)
        if age_sec >= h_stale * 3600 and cur_r >= 0.25:
            return True, None, f"Open {age_sec / 3600:.1f}h ({st}, small-acct) · banked ultra-stale winner (+{cur_r:.2f}R)"
        if age_sec >= h_solid * 3600 and cur_r >= 0.75:
            return True, None, f"Open {age_sec / 3600:.1f}h ({st}, small-acct) · banked aged profit (+{cur_r:.2f}R)"
        return False, None, ""
    h_stale = 24.0 if st == "strict" else (48.0 if st == "patient" else 36.0)
    h_solid = 18.0 if st == "strict" else (30.0 if st == "patient" else 24.0)
    if age_sec >= h_stale * 3600 and cur_r >= 0.25:
        return True, None, f"Open {age_sec / 3600:.1f}h ({st}) · banked ultra-stale winner (+{cur_r:.2f}R)"
    if age_sec >= h_solid * 3600 and cur_r >= 0.80:
        return True, None, f"Open {age_sec / 3600:.1f}h ({st}) · banked aged swing profit (+{cur_r:.2f}R)"
    return False, None, ""


def evaluate_stale_loser_cut(
    age_sec: float,
    cur_r: float,
    peak_r: float,
    direction: str,
    ind_summary: dict[str, Any] | None,
    balance: float = 1000.0,
    style: str = "balanced",
) -> tuple[bool, str | None]:
    """Cut stalled underwater trades early instead of bleeding 7-11h into a full -1.00R stop-loss.

    Only triggers when:
    - Trade has been open >= threshold hours (4h small / 5h balanced / 7h patient)
    - Trade never showed real momentum (`peak_r < 0.25R`)
    - Trade is currently red in the salvageable zone (`-0.75R <= cur_r <= -0.20R`)
    - Live chart indicators actively oppose the trade (`oppose >= 3`).
    """
    if age_sec <= 0 or cur_r > -0.20 or cur_r < -0.75 or peak_r >= 0.25:
        return False, None
    if not ind_summary or int(ind_summary.get("total_votes", 0) or 0) < 3:
        return False, None
    dir_u = str(direction or "").upper()
    if dir_u not in ("LONG", "SHORT"):
        return False, None
    is_small = 0.0 < float(balance or 0.0) < 100.0
    st = str(style or "balanced").strip().lower()
    if is_small:
        min_hours = 3.0 if st == "strict" else (6.0 if st == "patient" else 4.0)
    else:
        min_hours = 4.0 if st == "strict" else (7.0 if st == "patient" else 5.0)
    if age_sec < min_hours * 3600:
        return False, None
    oppose = int(ind_summary.get("bear_votes", 0) or 0) if dir_u == "LONG" else int(ind_summary.get("bull_votes", 0) or 0)
    total = int(ind_summary.get("total_votes", 0) or 0)
    if oppose >= 3:
        return (
            True,
            f"Stale-Loser Guard: open {age_sec / 3600:.1f}h without momentum (peak +{peak_r:.2f}R, now {cur_r:.2f}R, {oppose}/{total} opposed)",
        )
    return False, None


async def _evaluate_and_protect_open_trades(
    exec_inst: DerivDemoExecutor,
    open_trades: list[dict[str, Any]],
    default_rr: float,
    notify_fn,
    *,
    track_dna: bool = False,
    balance: float = 1000.0,
) -> set[int]:
    """Run Stepped Trailing Stop & Momentum Guard across open positions on one Deriv executor."""
    active_cids: set[int] = set()
    for tr in open_trades:
        cid = tr.get("contract_id")
        if cid is None:
            continue
        cid_int = int(cid)
        active_cids.add(cid_int)
        stake = max(0.01, float(tr.get("buy_price", 1.0)))
        profit = float(tr.get("profit", 0.0))
        sym = str(tr.get("symbol", ""))
        direction = "LONG" if str(tr.get("contract_type", "")).upper() == "MULTUP" else "SHORT"
        sc = SCANNERS.get(sym)

        if track_dna and str(cid_int) not in LEARNER.dna_recorder.records:
            dna_ctx = sc.get_market_dna_context() if sc is not None else {"symbol": sym, "strategy": "live"}
            tp_val = float(tr.get("take_profit_usd") or (stake * default_rr))
            LEARNER.dna_recorder.record_entry(
                contract_id=cid_int,
                symbol=sym,
                direction=direction,
                stake_usd=stake,
                tp_usd=abs(tp_val),
                ticket_role="LIVE_TRACKED",
                dna_context=dna_ctx,
            )

        cur_r = profit / stake
        peak_r = _effective_peak_r(cid_int, cur_r, stake)
        _PROFIT_LOCK_PEAKS[cid_int] = peak_r

        purchase_ep = int(tr.get("purchase_time") or 0)
        age_sec = max(0.0, time.time() - purchase_ep) if purchase_ep > 0 else 0.0

        # 100% Isolated Scalp Lab Protection Path (Demo & Real Pilot; never touches Day-Trading rules)
        is_real_scalp_cid = cid_int in REAL_SCALP_CONTRACT_IDS
        if cid_int in SCALP_CONTRACT_IDS or is_real_scalp_cid:
            _sync_scalp_breaker_from_state()
            ov = SCALP_LEARNER.get_symbol_overrides(sym)
            m5_rsi_val = sc._scalp_engine.strength.m5_rsi if sc is not None else None
            m5_ema21_val = sc._scalp_engine.strength.m5_ema21 if sc is not None else None
            m5_close_val = sc._recent_m5[-1].close if (sc is not None and sc._recent_m5) else None
            scalp_dec = evaluate_scalp_position_exit(
                direction=direction,
                cur_r=cur_r,
                peak_r=peak_r,
                age_sec=age_sec,
                m5_rsi=m5_rsi_val,
                m5_close=m5_close_val,
                m5_ema21=m5_ema21_val,
                cfg=REAL_SCALP_BREAKER.cfg if is_real_scalp_cid else SCALP_BREAKER.cfg,
                ratchet_arm_r=float(ov.get("ratchet_arm_r", 1.35)),
                ratchet_lock_r=float(ov.get("ratchet_lock_r", 0.90)),
                early_trail=bool(STATE.scalp_real_early_trail),
            )
            if track_dna:
                LEARNER.dna_recorder.update_open_excursion(
                    cid_int, profit, profit_locked=(scalp_dec.floor_r is not None)
                )
            if scalp_dec.should_close and tr.get("is_valid_to_sell", True):
                try:
                    await exec_inst.close_demo_contract(cid_int)
                    if track_dna:
                        LEARNER.dna_recorder.update_open_excursion(cid_int, profit, profit_locked=True)
                        LEARNER.dna_recorder.start_post_exit_watch(
                            cid_int,
                            symbol=sym,
                            direction=direction,
                            exit_kind=scalp_dec.exit_kind or "SCALP_TRAILING_LOCK",
                            entry_spot=tr.get("entry_spot"),
                            exit_spot=tr.get("current_spot"),
                            orig_sl_price=tr.get("stop_loss_price"),
                            orig_tp_price=tr.get("take_profit_price"),
                            locked_pnl_usd=profit,
                        )
                        _mark_closed_contract_notified(cid_int, kind="scalp_exit")
                        _DERIV_TRADES_CACHE["ts"] = 0.0
                        _DERIV_ACC_CACHE["ts"] = 0.0
                    else:
                        _DERIV_REAL_TRADES_CACHE["ts"] = 0.0
                        _DERIV_REAL_ACC_CACHE["ts"] = 0.0
                    active_cids.discard(cid_int)
                    _PROFIT_LOCK_PEAKS.pop(cid_int, None)
                    scalp_tag = "💵⚡ <b>[REAL MONEY] SCALP PILOT Exit</b>" if is_real_scalp_cid else "⚡ <b>SCALP LAB (DEMO) Exit</b>"
                    notify_fn(
                        f"{scalp_tag}\n"
                        f"{friendly_symbol(sym)} · Closed <b>${profit:+.2f}</b> ({cur_r:+.2f}R)\n"
                        f"{scalp_dec.reason}"
                    )
                except Exception as close_exc:
                    logger.warning("Scalp exit close failed for #%s: %s", cid_int, close_exc)
            continue

        pos_rr = _position_target_rr(tr, default_rr)
        sym_style = _protection_style_for_symbol(sym)
        time_close, time_floor_r, time_reason = evaluate_time_decay_harvest(
            age_sec, cur_r, peak_r, balance=balance, style=sym_style
        )

        floor_r = compute_trailing_floor_r(peak_r, target_rr=pos_rr, balance=balance, style=sym_style)
        if time_floor_r is not None:
            floor_r = max(floor_r, time_floor_r) if floor_r is not None else time_floor_r
        if track_dna:
            LEARNER.dna_recorder.update_open_excursion(cid_int, profit, profit_locked=(floor_r is not None))

        ind_summary = sc.get_indicator_summary() if sc is not None else None
        mom_close, mom_reason = should_close_failing_momentum(
            cur_r, peak_r, direction, ind_summary, target_rr=pos_rr, style=sym_style
        )
        stale_loss_close, stale_loss_reason = evaluate_stale_loser_cut(
            age_sec, cur_r, peak_r, direction, ind_summary, balance=balance, style=sym_style
        )

        if time_close and tr.get("is_valid_to_sell", True):
            try:
                await exec_inst.close_demo_contract(cid_int)
                if track_dna:
                    LEARNER.dna_recorder.update_open_excursion(cid_int, profit, profit_locked=True)
                    LEARNER.dna_recorder.start_post_exit_watch(
                        cid_int,
                        symbol=sym,
                        direction=direction,
                        exit_kind="TIME_HARVEST",
                        entry_spot=tr.get("entry_spot"),
                        exit_spot=tr.get("current_spot"),
                        orig_sl_price=tr.get("stop_loss_price"),
                        orig_tp_price=tr.get("take_profit_price"),
                        locked_pnl_usd=profit,
                    )
                    _mark_closed_contract_notified(cid_int, kind="time_harvest")
                    _DERIV_TRADES_CACHE["ts"] = 0.0
                    _DERIV_ACC_CACHE["ts"] = 0.0
                active_cids.discard(cid_int)
                _PROFIT_LOCK_PEAKS.pop(cid_int, None)
                if sc is not None and track_dna:
                    sc._log_event("TIME HARVEST", f"Closed {friendly_symbol(sym)} +${profit:.2f} ({time_reason})")
                notify_fn(
                    f"⏱ <b>Time-Profit Harvester Banked Win</b>\n"
                    f"{friendly_symbol(sym)} · Closed <b>${profit:+.2f}</b>\n{time_reason}"
                )
            except Exception as close_exc:
                logger.warning("Time-harvest close failed for #%s: %s", cid_int, close_exc)
        elif floor_r is not None and cur_r <= floor_r and tr.get("is_valid_to_sell", True):
            floor_usd = round(floor_r * stake, 2)
            peak_usd = round(peak_r * stake, 2)
            lock_reason = (
                f"Trailing Stop hit (+{floor_r:.2f}R / +${floor_usd:.2f} floor "
                f"after peaking +{peak_r:.2f}R / +${peak_usd:.2f})"
            )
            try:
                await exec_inst.close_demo_contract(cid_int)
                if track_dna:
                    LEARNER.dna_recorder.update_open_excursion(cid_int, profit, profit_locked=True)
                    LEARNER.dna_recorder.start_post_exit_watch(
                        cid_int,
                        symbol=sym,
                        direction=direction,
                        exit_kind="TRAILING_STOP",
                        entry_spot=tr.get("entry_spot"),
                        exit_spot=tr.get("current_spot"),
                        orig_sl_price=tr.get("stop_loss_price"),
                        orig_tp_price=tr.get("take_profit_price"),
                        locked_pnl_usd=profit,
                    )
                    _mark_closed_contract_notified(cid_int, kind="trailing_stop")
                    _DERIV_TRADES_CACHE["ts"] = 0.0
                    _DERIV_ACC_CACHE["ts"] = 0.0
                active_cids.discard(cid_int)
                _PROFIT_LOCK_PEAKS.pop(cid_int, None)
                notify_fn(
                    f"🔒 <b>Trailing Stop Locked Profit</b>\n"
                    f"{friendly_symbol(sym)} · Closed <b>${profit:+.2f}</b>\n{lock_reason}"
                )
            except Exception as close_exc:
                logger.warning("Trailing-stop close failed for #%s: %s", cid_int, close_exc)
        elif mom_close and tr.get("is_valid_to_sell", True):
            peak_usd = round(peak_r * stake, 2)
            exit_msg = (
                f"Secured +${profit:.2f} (+{cur_r:.2f}R after peaking +${peak_usd:.2f}): {mom_reason}"
            )
            try:
                await exec_inst.close_demo_contract(cid_int)
                if track_dna:
                    LEARNER.dna_recorder.update_open_excursion(cid_int, profit, profit_locked=True)
                    LEARNER.dna_recorder.start_post_exit_watch(
                        cid_int,
                        symbol=sym,
                        direction=direction,
                        exit_kind="MOMENTUM_GUARD",
                        entry_spot=tr.get("entry_spot"),
                        exit_spot=tr.get("current_spot"),
                        orig_sl_price=tr.get("stop_loss_price"),
                        orig_tp_price=tr.get("take_profit_price"),
                        locked_pnl_usd=profit,
                    )
                    _mark_closed_contract_notified(cid_int, kind="momentum_guard")
                    _DERIV_TRADES_CACHE["ts"] = 0.0
                    _DERIV_ACC_CACHE["ts"] = 0.0
                active_cids.discard(cid_int)
                _PROFIT_LOCK_PEAKS.pop(cid_int, None)
                if sc is not None and track_dna:
                    sc._log_event("MOMENTUM EXIT", exit_msg)
                notify_fn(
                    f"⚡ <b>Momentum Guard Secured Profit</b>\n"
                    f"{friendly_symbol(sym)} · Closed <b>${profit:+.2f}</b>\n{exit_msg}"
                )
            except Exception as close_exc:
                logger.warning("Momentum-exit close failed for #%s: %s", cid_int, close_exc)
        elif stale_loss_close and tr.get("is_valid_to_sell", True):
            try:
                await exec_inst.close_demo_contract(cid_int)
                if track_dna:
                    LEARNER.dna_recorder.update_open_excursion(cid_int, profit, profit_locked=False)
                    LEARNER.dna_recorder.start_post_exit_watch(
                        cid_int,
                        symbol=sym,
                        direction=direction,
                        exit_kind="STALE_LOSER_CUT",
                        entry_spot=tr.get("entry_spot"),
                        exit_spot=tr.get("current_spot"),
                        orig_sl_price=tr.get("stop_loss_price"),
                        orig_tp_price=tr.get("take_profit_price"),
                        locked_pnl_usd=profit,
                    )
                    _mark_closed_contract_notified(cid_int, kind="stale_loser_cut")
                    _DERIV_TRADES_CACHE["ts"] = 0.0
                    _DERIV_ACC_CACHE["ts"] = 0.0
                else:
                    _DERIV_REAL_TRADES_CACHE["ts"] = 0.0
                    _DERIV_REAL_ACC_CACHE["ts"] = 0.0
                active_cids.discard(cid_int)
                _PROFIT_LOCK_PEAKS.pop(cid_int, None)
                if sc is not None and track_dna:
                    sc._log_event("STALE LOSER CUT", f"Cut stalled {friendly_symbol(sym)} ${profit:+.2f} ({stale_loss_reason})")
                notify_fn(
                    f"✂️ <b>Stale-Loser Guard Protected Capital</b>\n"
                    f"{friendly_symbol(sym)} · Closed <b>${profit:+.2f}</b> (saved vs -1.0R SL)\n{stale_loss_reason}"
                )
            except Exception as close_exc:
                logger.warning("Stale-loser close failed for #%s: %s", cid_int, close_exc)
    return active_cids


def _process_owner_closed_trade_alerts(
    closed_trades: list[dict[str, Any]],
    *,
    seeded: bool,
    account_tag: str = "",
) -> bool:
    """Send deduplicated, timestamped after-trade alerts for newly closed Owner contracts.

    Returns updated `seeded` flag (never flips to True on an empty first Deriv response).
    """
    if not closed_trades:
        return seeded

    owner_chat = _get_owner_telegram_chat_id()
    now_ep = time.time()

    # On first non-empty cycle after boot, seed historical closed trades into persistent DB without spamming
    if not seeded:
        for ct in closed_trades:
            c_id = ct.get("contract_id")
            if c_id is not None:
                _mark_closed_contract_notified(int(c_id), kind="closed_trade_seeded")
        return True

    sym_tw = (LEARNER.dna_tweaks or {}).get("symbol_tweaks", {})
    for ct in closed_trades:
        c_id = ct.get("contract_id")
        if c_id is None:
            continue
        c_int = int(c_id)
        if c_int in _NOTIFIED_CLOSED_CIDS:
            continue
        _NOTIFIED_CLOSED_CIDS.add(c_int)

        # Recency safety net: never spam old historical trades (> 30 min old) if Deriv history shifts
        sell_ep = ct.get("sell_time")
        try:
            sell_ep_f = float(sell_ep) if sell_ep is not None else 0.0
        except Exception:
            sell_ep_f = 0.0
        if sell_ep_f > 0 and (now_ep - sell_ep_f) > 1800:
            _claim_alert_once(f"closed:{c_int}", kind="closed_trade_stale", chat_id=owner_chat)
            continue

        # Atomic persistent check — guarantees this contract_id can NEVER alert twice across restarts
        if not _claim_alert_once(f"closed:{c_int}", kind="closed_trade", chat_id=owner_chat):
            continue

        pnl = float(ct.get("profit", 0.0) or 0.0)
        stake = float(ct.get("buy_price", 0.0) or 0.0)
        diag = LEARNER.dna_recorder.get_diagnosis(str(c_int), closed_trade=ct, symbol_tweaks=sym_tw)
        headline = diag.get("headline") or ("Trade Won" if pnl >= 0 else "Trade Stopped")
        summary = diag.get("outcome_summary") or ""
        icon = "🎉" if pnl >= 0 else "🛡"
        tag_prefix = f"[{account_tag}] " if account_tag else ""
        rec_dna = LEARNER.dna_recorder.records.get(str(c_int)) or {}
        raw_sym = str(ct.get("symbol") or rec_dna.get("symbol") or "").strip()
        raw_dir = str(ct.get("contract_type") or rec_dna.get("direction") or "").strip().upper()
        if not raw_sym or not raw_dir:
            sc_str = str(ct.get("shortcode") or "")
            sc_parts = sc_str.split("_")
            if len(sc_parts) >= 2:
                if not raw_dir and sc_parts[0].upper() in ("MULTUP", "MULTDOWN"):
                    raw_dir = sc_parts[0].upper()
                if not raw_sym:
                    if sc_parts[1] == "R" and len(sc_parts) >= 3:
                        raw_sym = f"R_{sc_parts[2]}"
                    else:
                        cand = sc_parts[1]
                        if cand.upper().startswith("FRX"):
                            raw_sym = "frx" + cand[3:].upper()
                        elif cand.upper().startswith("CRY"):
                            raw_sym = "cry" + cand[3:].upper()
                        else:
                            raw_sym = cand.upper()
        dir_label = (
            "BUY" if raw_dir in ("LONG", "MULTUP", "BUY")
            else ("SELL" if raw_dir in ("SHORT", "MULTDOWN", "SELL") else "")
        )
        sym_label = friendly_symbol(raw_sym) if raw_sym else ""
        is_scalp_tr = (
            _is_scalp_contract(str(c_int), ct)
            or c_int in REAL_SCALP_CONTRACT_IDS
            or str(rec_dna.get("trade_mode", "")).lower() == "scalp"
        )
        trade_type_label = "Scalp Trade" if is_scalp_tr else "Day Trade"
        market_line = ""
        if sym_label:
            market_line = (
                f"\nInstrument: <b>{sym_label}</b>"
                + (f" · <b>{dir_label}</b>" if dir_label else "")
                + f" · Type: <b>{trade_type_label}</b>"
            )
        else:
            market_line = f"\nType: <b>{trade_type_label}</b>"
        closed_at_line = f"\nClosed: <b>{format_wat_timestamp(sell_ep_f)}</b>" if sell_ep_f > 0 else ""
        _notify_owner(
            f"{icon} <b>{tag_prefix}{headline}</b>{market_line}\n"
            f"Result: <b>${pnl:+.2f}</b> (Risked ${stake:.2f}){closed_at_line}\n"
            f"{summary}"
        )
    return True


def _sample_live_tick_peaks_1s() -> bool:
    """Sample live 1s streaming prices from SCANNERS to capture Real/Demo profit spikes between polls.

    Returns True if any open Real position appears to have retraced to or below its locked floor
    so `_profit_lock_watcher` can verify & close immediately without waiting 5 seconds.
    """
    trigger_urgent_real_check = False
    r_open = (_DERIV_REAL_TRADES_CACHE.get("data") or {}).get("open_trades") or []
    d_open = (_DERIV_TRADES_CACHE.get("data") or {}).get("open_trades") or []
    for is_real, trades in ((True, r_open), (False, d_open)):
        for tr in trades:
            cid = tr.get("contract_id")
            if cid is None:
                continue
            cid_int = int(cid)
            sym = str(tr.get("symbol") or "")
            sc = SCANNERS.get(sym)
            live_px = sc.status.last_price if sc is not None else None
            if live_px is None:
                continue
            try:
                sl_px = float(tr["stop_loss_price"]) if tr.get("stop_loss_price") is not None else None
                tp_px = float(tr["take_profit_price"]) if tr.get("take_profit_price") is not None else None
                stake = max(0.01, abs(float(tr.get("buy_price") or 0.0)))
                sl_usd = abs(float(tr.get("stop_loss_usd") if tr.get("stop_loss_usd") is not None else stake))
                tp_usd = abs(float(tr.get("take_profit_usd") or 0.0))
                est_profit: float | None = None
                if sl_px is not None and tp_px is not None and abs(tp_px - sl_px) >= 1e-12 and (tp_usd + sl_usd) > 0.01:
                    est_profit = (float(live_px) - sl_px) * ((tp_usd + sl_usd) / (tp_px - sl_px)) - sl_usd
                else:
                    entry_px = float(tr["entry_spot"]) if tr.get("entry_spot") is not None else None
                    if entry_px is not None and tp_px is not None and abs(tp_px - entry_px) >= 1e-12 and tp_usd > 0.01:
                        est_profit = (float(live_px) - entry_px) * (tp_usd / (tp_px - entry_px))
                if est_profit is None:
                    continue
                est_r = est_profit / stake
                # Sanity clamp against outlier ticks
                if est_r < -1.5 or est_r > 10.0:
                    continue
                peak_r = _effective_peak_r(cid_int, est_r, stake)
                if is_real and cid_int in REAL_SCALP_CONTRACT_IDS:
                    ov = SCALP_LEARNER.get_symbol_overrides(sym)
                    floor_r = compute_scalp_trailing_floor_r(
                        peak_r,
                        arm_r=float(ov.get("ratchet_arm_r", 1.35)),
                        lock_r=float(ov.get("ratchet_lock_r", 0.90)),
                        early_trail=bool(STATE.scalp_real_early_trail),
                    )
                    if floor_r is not None and est_r <= floor_r + 0.02:
                        trigger_urgent_real_check = True
            except (TypeError, ValueError, ZeroDivisionError):
                continue
    return trigger_urgent_real_check


async def _profit_lock_watcher() -> None:
    """Rate-limit-safe watcher with 1-second streaming peak capture for Owner & Friends."""
    global _CLOSED_ALERT_SEEDED, _REAL_CLOSED_ALERT_SEEDED, _PREV_OPEN_DEMO_CIDS, _PREV_OPEN_REAL_CIDS
    cycle_num = 0
    while True:
        try:
            # Capture live streaming peaks EVERY 1 second (0 extra API calls) while keeping Deriv RPCs at a rate-limit-safe 5s cadence
            for _ in range(5):
                await asyncio.sleep(1.0)
                if not STATE.emergency_stop and _sample_live_tick_peaks_1s():
                    break
            cycle_num += 1
            if STATE.emergency_stop:
                continue

            await EXECUTOR.keepalive_ping(idle_seconds=20.0)
            demo_port_ttl = 15.0 if _PREV_OPEN_DEMO_CIDS else 60.0
            book = await EXECUTOR.get_demo_trades(limit=200, portfolio_ttl=demo_port_ttl, profit_table_ttl=45.0)
            open_trades = book.get("open_trades", [])
            cur_open_cids = {int(t["contract_id"]) for t in open_trades if t.get("contract_id") is not None}
            # If an open Demo trade just closed on Deriv (SL/TP hit), force-refresh profit_table NOW for instant Telegram alert!
            if _PREV_OPEN_DEMO_CIDS and (_PREV_OPEN_DEMO_CIDS - cur_open_cids):
                book = await EXECUTOR.get_demo_trades(limit=200, portfolio_ttl=15.0, profit_table_ttl=0.0)
                open_trades = book.get("open_trades", [])
                cur_open_cids = {int(t["contract_id"]) for t in open_trades if t.get("contract_id") is not None}
            _PREV_OPEN_DEMO_CIDS = cur_open_cids
            closed_trades = book.get("closed_trades", [])
            sync_closed_demo_trades(closed_trades)
            if LEARNER.dna_recorder.finalize_closed_trades(closed_trades) > 0:
                LEARNER.refresh_dna_tweaks()
            # Feed newly closed Scalp Lab trades into the isolated ScalpCircuitBreaker & ScalpAutoLearner
            owner_bal_now = float((_DERIV_ACC_CACHE.get("data") or {}).get("balance") or 1000.0)
            scalp_closed_any = False
            for ct in closed_trades:
                c_raw = ct.get("contract_id")
                if c_raw is None:
                    continue
                c_i = int(c_raw)
                if c_i in SCALP_CONTRACT_IDS and c_i not in _SCALP_CLOSED_FEED_CIDS:
                    _SCALP_CLOSED_FEED_CIDS.add(c_i)
                    scalp_closed_any = True
                    dna_r = LEARNER.dna_recorder.records.get(str(c_i)) or {}
                    s_sym = str(dna_r.get("symbol") or "")
                    if s_sym:
                        SCALP_BREAKER.record_trade_closed(
                            s_sym,
                            float(ct.get("profit", 0.0) or 0.0),
                            float(ct.get("sell_time") or time.time()),
                            balance=owner_bal_now,
                        )
            if scalp_closed_any:
                SCALP_LEARNER.refresh(LEARNER.dna_recorder.records)
                _hot_apply_scalp_learned_rules()

            _CLOSED_ALERT_SEEDED = _process_owner_closed_trade_alerts(
                closed_trades, seeded=_CLOSED_ALERT_SEEDED, account_tag="DEMO LAB"
            )

            owner_rr = _get_owner_risk_prefs()[3]
            owner_bal_watch = float((_DERIV_ACC_CACHE.get("data") or {}).get("balance") or 1000.0)
            active_cids = await _evaluate_and_protect_open_trades(
                EXECUTOR,
                open_trades,
                default_rr=owner_rr,
                notify_fn=_notify_owner,
                track_dna=True,
                balance=owner_bal_watch,
            )

            # Share fresh verified snapshot (with live trailing floors) with REST endpoint
            still_open = [t for t in open_trades if t.get("contract_id") is not None and int(t["contract_id"]) in active_cids]
            book["open_trades"] = _enrich_open_trades_with_trailing(still_open, default_rr=owner_rr, balance=owner_bal_watch)
            _DERIV_TRADES_CACHE["ts"] = time.time()
            _DERIV_TRADES_CACHE["data"] = book

            # Also protect Owner Real open positions in background 24/7 whenever Real mode OR Real Scalp Pilot is active,
            # on first startup check (ts == 0), or while any Real trade remains open!
            real_active_cids: set[int] = set()
            if (
                STATE.trading_account_mode == "real"
                or STATE.scalp_real_enabled
                or bool(REAL_SCALP_CONTRACT_IDS)
                or float(_DERIV_REAL_TRADES_CACHE.get("ts") or 0.0) == 0.0
                or (_DERIV_REAL_TRADES_CACHE.get("data") or {}).get("open_trades")
            ):
                try:
                    REAL_EXECUTOR.client = _get_owner_deriv_client()
                    REAL_EXECUTOR.set_account_mode("real", allow_real=True)
                    real_port_ttl = 60.0
                    r_book = await REAL_EXECUTOR.get_demo_trades(limit=200, portfolio_ttl=real_port_ttl, profit_table_ttl=60.0)
                    r_open = r_book.get("open_trades", [])
                    # Auto-adopt open Real Scalp Pilot trades across redeploys when Day-Trading Real Mode is OFF
                    if STATE.scalp_real_enabled and STATE.trading_account_mode != "real":
                        adopted_any = False
                        for rt in r_open:
                            rcid = rt.get("contract_id")
                            rsym = str(rt.get("symbol") or "")
                            if rcid is not None and rsym in REAL_SCALP_BREAKER.cfg.symbols:
                                rcid_i = int(rcid)
                                if rcid_i not in REAL_SCALP_CONTRACT_IDS:
                                    REAL_SCALP_CONTRACT_IDS.add(rcid_i)
                                    adopted_any = True
                        if adopted_any:
                            STATE.save_vault()
                    cur_real_cids = {int(t["contract_id"]) for t in r_open if t.get("contract_id") is not None}
                    if _PREV_OPEN_REAL_CIDS and (_PREV_OPEN_REAL_CIDS - cur_real_cids):
                        r_book = await REAL_EXECUTOR.get_demo_trades(limit=200, portfolio_ttl=15.0, profit_table_ttl=0.0)
                        r_open = r_book.get("open_trades", [])
                        cur_real_cids = {int(t["contract_id"]) for t in r_open if t.get("contract_id") is not None}
                    _PREV_OPEN_REAL_CIDS = cur_real_cids
                    r_closed = r_book.get("closed_trades", [])
                    r_bal = float((_DERIV_REAL_ACC_CACHE.get("data") or {}).get("balance") or 10.0)
                    # Feed newly closed Real Scalp Pilot contracts into REAL_SCALP_BREAKER (2-loss 24h guard)
                    for rct in r_closed:
                        rc_raw = rct.get("contract_id")
                        if rc_raw is None:
                            continue
                        rc_i = int(rc_raw)
                        if rc_i in REAL_SCALP_CONTRACT_IDS and rc_i not in _REAL_SCALP_CLOSED_FEED_CIDS:
                            _REAL_SCALP_CLOSED_FEED_CIDS.add(rc_i)
                            REAL_SCALP_BREAKER.record_trade_closed(
                                str(rct.get("symbol") or "R_50"),
                                float(rct.get("profit", 0.0) or 0.0),
                                float(rct.get("sell_time") or time.time()),
                                balance=r_bal,
                            )
                    _REAL_CLOSED_ALERT_SEEDED = _process_owner_closed_trade_alerts(
                        r_closed, seeded=_REAL_CLOSED_ALERT_SEEDED, account_tag="REAL MONEY"
                    )
                    r_eff_rr = min(owner_rr, max_allowed_rr_for_balance(r_bal))
                    r_active = await _evaluate_and_protect_open_trades(
                        REAL_EXECUTOR,
                        r_open,
                        default_rr=r_eff_rr,
                        notify_fn=_notify_owner,
                        track_dna=False,
                        balance=r_bal,
                    )
                    real_active_cids = set(r_active)
                    r_still = [t for t in r_open if t.get("contract_id") is not None and int(t["contract_id"]) in r_active]
                    r_book["open_trades"] = _enrich_open_trades_with_trailing(r_still, default_rr=r_eff_rr, balance=r_bal)
                    _DERIV_REAL_TRADES_CACHE["ts"] = time.time()
                    _DERIV_REAL_TRADES_CACHE["data"] = r_book
                except Exception as real_watch_exc:
                    logger.debug("Owner Real profit-lock watch skipped: %s", real_watch_exc)

            # Refresh free Economic Calendar News Shield at most once every 3 hours (fail-open, ~0 CPU)
            await asyncio.to_thread(NEWS_SHIELD.refresh_if_stale)

            # Update "What Happened Next" 4-hour shadow watches on early-closed trades
            market_bars: dict[str, tuple[float, float, float]] = {}
            for sym_k, sc_k in SCANNERS.items():
                cf = sc_k._current_forming
                if cf is not None:
                    market_bars[sym_k] = (float(cf.high), float(cf.low), float(cf.close))
                elif sc_k.status.last_price is not None:
                    lp = float(sc_k.status.last_price)
                    market_bars[sym_k] = (lp, lp, lp)
            for ev in LEARNER.dna_recorder.update_post_exit_watches(market_bars):
                ev_sym = friendly_symbol(ev["symbol"])
                ev_v = ev["verdict"]
                ev_cid = ev.get("contract_id")
                if ev_cid is not None and not _claim_alert_once(
                    f"post_exit:{ev_cid}:{ev_v}", kind="post_exit", chat_id=_get_owner_telegram_chat_id()
                ):
                    continue
                locked_p = ev["locked_pnl_usd"]
                stake_v = ev["stake_usd"]
                manual_tag = " (Manual Close)" if str(ev.get("exit_kind") or "").upper() == "MANUAL_CLOSE" else ""
                ev_dna = LEARNER.dna_recorder.records.get(str(ev_cid)) if ev_cid is not None else None
                ev_is_scalp = (
                    (ev_cid is not None and _is_scalp_contract(str(ev_cid)))
                    or str((ev_dna or {}).get("trade_mode", "")).lower() == "scalp"
                    or str(ev.get("exit_kind") or "").upper().startswith("SCALP_")
                )
                ev_mode_lbl = "Scalp Trade" if ev_is_scalp else "Day Trade"
                if ev_v == "GOOD_SAVE":
                    _notify_owner(
                        f"✅ <b>Post-Exit Check{manual_tag} · Good Save</b>\n"
                        f"Instrument: <b>{ev_sym}</b> · Type: <b>{ev_mode_lbl}</b>\n"
                        f"{ev_sym} later reversed past your old Safety Stop — "
                        f"closing at <b>${locked_p:+.2f}</b> saved you from a <b>-${stake_v:.2f}</b> loss."
                    )
                elif ev_v == "CLOSED_TOO_EARLY":
                    _notify_owner(
                        f"👀 <b>Post-Exit Check{manual_tag} · Closed Too Early</b>\n"
                        f"Instrument: <b>{ev_sym}</b> · Type: <b>{ev_mode_lbl}</b>\n"
                        f"{ev_sym} later hit your original full Take-Profit within 4h "
                        f"(after closing at <b>${locked_p:+.2f}</b>)."
                    )

            # Protect invited friends' open positions every 3rd cycle (~15s) using warm executors
            friend_active_cids: set[int] = set()
            if cycle_num % 3 == 0:
                for p_friend in AUTH_STORE.list_active_practice_friends():
                    try:
                        _practice_mark_and_protect_wallet(
                            p_friend["id"], default_rr=float(p_friend.get("target_rr") or 2.0)
                        )
                    except Exception:
                        pass
                pro_friends_watch = AUTH_STORE.list_active_friends_with_creds()
                if pro_friends_watch:
                    _watch_sem = asyncio.Semaphore(20)

                    async def _watch_one_friend(idx: int, friend: dict[str, Any]) -> set[int]:
                        pat = friend.get("_deriv_pat")
                        app_id = friend.get("_deriv_app_id")
                        if not pat or not app_id:
                            return set()
                        # Gentle stagger across the 20-way batch so Deriv isn't spiked in 1ms
                        stagger = (idx % 20) * 0.08
                        if stagger > 0:
                            await asyncio.sleep(stagger)
                        async with _watch_sem:
                            try:
                                f_exec = _get_friend_executor(
                                    friend["id"], pat, app_id, account_mode=str(friend.get("account_mode", "demo"))
                                )
                                f_book = await f_exec.get_demo_trades(limit=10, portfolio_ttl=90.0, profit_table_ttl=120.0)
                                f_open = f_book.get("open_trades", [])
                                if not f_open:
                                    return set()
                                f_rr = round(max(1.5, min(4.0, float(friend.get("target_rr") or 2.0))), 2)
                                f_chat = str(friend.get("telegram_chat_id") or "").strip()

                                def _notify_f(msg: str, _cid: str = f_chat) -> None:
                                    if _cid:
                                        NOTIFIER.send_to_bg(_cid, msg)

                                return await _evaluate_and_protect_open_trades(
                                    f_exec,
                                    f_open,
                                    default_rr=f_rr,
                                    notify_fn=_notify_f,
                                    track_dna=False,
                                )
                            except Exception as f_exc:
                                logger.warning("Friend profit-lock watch skipped for %s: %s", friend.get("id"), f_exc)
                                return set()

                    watch_results = await asyncio.gather(
                        *[_watch_one_friend(i, fr) for i, fr in enumerate(pro_friends_watch)],
                        return_exceptions=True,
                    )
                    for res_cids in watch_results:
                        if isinstance(res_cids, set):
                            friend_active_cids.update(res_cids)

            # Prune closed contract IDs from peak memory (only on cycles where friends were also checked, or if no friends)
            if cycle_num % 3 == 0 or not _FRIEND_EXECUTORS:
                keep_cids = active_cids | real_active_cids | friend_active_cids | _PREV_OPEN_REAL_CIDS
                for stale_cid in [k for k in _PROFIT_LOCK_PEAKS if k not in keep_cids]:
                    _PROFIT_LOCK_PEAKS.pop(stale_cid, None)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Profit-lock watcher error (backing off 20s): %s", exc)
            await asyncio.sleep(20)


async def _register_telegram_webhook() -> None:
    if not NOTIFIER.bot_configured or not NOTIFIER.public_app_url:
        return
    webhook_url = f"{NOTIFIER.public_app_url}/api/telegram/webhook"
    try:
        res = await asyncio.to_thread(NOTIFIER.set_webhook, webhook_url, NOTIFIER.webhook_secret)
        logger.info("Telegram webhook registration (%s): %s", webhook_url, bool(res and res.get("ok")))
    except Exception as exc:
        logger.warning("Telegram webhook setup failed: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _LEARN_TASK, _PROFIT_LOCK_TASK, STREAM_HUB
    cfg = load_config(PROJECT_ROOT / "config" / "default_strategy.yaml")
    SCANNERS.clear()
    STREAM_HUB = DerivStreamHub(cfg.deriv.ws_url, archive=CANDLE_ARCHIVE)
    for sym, overrides in LIVE_SYMBOL_PROFILES.items():
        if sym not in cfg.symbols:
            continue
        learned_strat = None if overrides.get("pinned") else LEARNER.profiles.get(sym, {}).get("strategy")
        strategy = str(learned_strat or overrides.get("strategy", "lsf"))
        sc = _build_scanner_for_symbol(sym, strategy, cfg, overrides)
        SCANNERS[sym] = sc
        STREAM_HUB.register_scanner(sc)
    STREAM_HUB.start()
    # Restore persisted Owner trading mode (Demo vs Real) across restarts so 24/7 Real trading never drops unexpectedly.
    try:
        saved_owner_mode = AUTH_STORE.get_setting("owner_trading_account_mode", "demo").strip().lower()
        if saved_owner_mode == "real":
            STATE.trading_account_mode = "real"
            logger.info("Restored persisted Owner trading_account_mode=real across restart.")
    except Exception as exc:
        logger.warning("Could not restore owner_trading_account_mode: %s", exc)
    # Seed EXECUTOR with any open trades recorded in persisted trade_dna.json so
    # proposal_open_contract tracks them immediately even if Deriv rate-limits `portfolio` on boot.
    try:
        cutoff_ep = int(time.time()) - 72 * 3600
        open_seeds = []
        for r in LEARNER.dna_recorder.records.values():
            if not r.get("closed") and int(r.get("entry_epoch", 0) or 0) >= cutoff_ep:
                open_seeds.append(
                    {
                        "contract_id": r.get("contract_id"),
                        "symbol": r.get("symbol"),
                        "contract_type": "MULTUP" if str(r.get("direction", "")).upper() == "LONG" else "MULTDOWN",
                        "buy_price": r.get("stake_usd", 0.0),
                        "purchase_time": r.get("entry_epoch", 0),
                    }
                )
        if open_seeds:
            EXECUTOR.seed_open_contracts(open_seeds)
            logger.info("Seeded %d unclosed trade(s) from trade_dna.json into EXECUTOR.", len(open_seeds))
    except Exception as exc:
        logger.warning("Could not seed open contracts from trade_dna.json: %s", exc)

    asyncio.create_task(EXECUTOR.warmup())
    asyncio.create_task(_register_telegram_webhook())
    asyncio.create_task(asyncio.to_thread(NEWS_SHIELD.refresh_if_stale, True))
    _LEARN_TASK = asyncio.create_task(_periodic_autonomous_learning(), name="autonomous-learner")
    _PROFIT_LOCK_TASK = asyncio.create_task(_profit_lock_watcher(), name="profit-lock-watcher")
    try:
        yield
    finally:
        if _LEARN_TASK is not None:
            _LEARN_TASK.cancel()
        if _PROFIT_LOCK_TASK is not None:
            _PROFIT_LOCK_TASK.cancel()
        if STREAM_HUB is not None:
            await STREAM_HUB.stop()
            STREAM_HUB = None
        for sc in SCANNERS.values():
            await sc.stop()
        SCANNERS.clear()
        for f_exec in list(_FRIEND_EXECUTORS.values()):
            await f_exec.close()
        _FRIEND_EXECUTORS.clear()
        _FRIEND_EXECUTOR_KEYS.clear()
        await EXECUTOR.close()
        await REAL_EXECUTOR.close()


_IS_PROD_ENV = bool(os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("RAILWAY_PROJECT_ID"))

app = FastAPI(
    title="TradeAnalyzerAI — L.S.F. Command Center API",
    version="0.3.0",
    lifespan=lifespan,
    docs_url=None if _IS_PROD_ENV else "/docs",
    redoc_url=None if _IS_PROD_ENV else "/redoc",
    openapi_url=None if _IS_PROD_ENV else "/openapi.json",
)

def _build_allowed_cors_origins() -> list[str]:
    origins = [
        "https://trade-analyzer-ai-production.up.railway.app",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]
    for env_key in ("PUBLIC_APP_URL", "RAILWAY_PUBLIC_DOMAIN"):
        val = os.environ.get(env_key, "").strip().rstrip("/")
        if not val:
            continue
        if not val.startswith(("http://", "https://")):
            val = f"https://{val}"
        if val not in origins:
            origins.append(val)
    return origins


app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_build_allowed_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
)


@app.middleware("http")
async def _security_headers_middleware(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    resp.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' data: https:; "
        "connect-src 'self' wss: https:; "
        "frame-ancestors 'self'; "
        "base-uri 'self'; "
        "object-src 'none'",
    )
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    if proto == "https":
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp


# Sliding-window brute-force / spam protection for login & registration
_AUTH_RATE_BUCKETS: dict[str, list[float]] = {}


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        return xff.split(",")[0].strip()
    return (request.client.host if request.client else "unknown") or "unknown"


def _rate_limit_check(bucket: str, max_attempts: int, window_sec: int = 900) -> None:
    now = time.time()
    cutoff = now - window_sec
    hits = [ts for ts in _AUTH_RATE_BUCKETS.get(bucket, []) if ts >= cutoff]
    if hits:
        _AUTH_RATE_BUCKETS[bucket] = hits
    else:
        _AUTH_RATE_BUCKETS.pop(bucket, None)
    if len(hits) >= max_attempts:
        wait_min = max(1, int((hits[0] + window_sec - now + 59) // 60))
        raise HTTPException(
            status_code=429,
            detail=f"Too many attempts. Please wait about {wait_min} minute(s) and try again.",
        )


def _rate_limit_record(bucket: str, window_sec: int = 900) -> None:
    now = time.time()
    cutoff = now - window_sec
    hits = [ts for ts in _AUTH_RATE_BUCKETS.get(bucket, []) if ts >= cutoff]
    hits.append(now)
    _AUTH_RATE_BUCKETS[bucket] = hits
    # Keep memory bounded if attacked from many spoofed keys
    if len(_AUTH_RATE_BUCKETS) > 5000:
        for k in list(_AUTH_RATE_BUCKETS.keys())[:1000]:
            _AUTH_RATE_BUCKETS.pop(k, None)


def _rate_limit_clear(bucket: str) -> None:
    _AUTH_RATE_BUCKETS.pop(bucket, None)


VAULT_PATH = _ARCHIVE_DIR / "vault.json"


class _RuntimeState:
    def __init__(self) -> None:
        self.emergency_stop: bool = False
        self.execution_mode: str = "Demo Autonomous"  # "Demo Autonomous" | "1-Tap Approval"
        self.trading_account_mode: str = "demo"       # "demo" (safe default) | "real" (explicitly gated)
        self.scalping_enabled: bool = False           # Demo-only isolated Scalp Lab master switch
        self.fx_scalping_enabled: bool = True         # Always-On FX Technical Scalping (London/NY overlap, follows promotion logic)
        self.news_scalping_enabled: bool = False      # Demo-only Post-News Fundamental FX Scalp switch
        self.scalp_invalidation_cut: bool = False     # A/B-tested stop-gap toggle (False = Hard SL wins)
        self.scalp_symbols: list[str] = list(SCALP_DEFAULT_SYMBOLS)
        self.scalp_real_enabled: bool = False         # Option B: Isolated Real-Money Scalp Pilot (OFF by default)
        self.scalp_real_symbols: list[str] = list(REAL_SCALP_DEFAULT_PILOT_SYMBOLS)
        self.scalp_real_stake_usd: float = 1.0        # Fixed $1.00 micro-risk cap (clamped $1..$5)
        self.scalp_real_early_trail: bool = True      # Small-account rebuild mode (+0.50R->+0.10R, +0.85R->+0.40R)
        self.pending_signal: dict[str, Any] | None = None
        self.members: list[dict[str, Any]] = []
        self.member_secrets: dict[str, dict[str, str]] = {}
        self.invite_codes: list[dict[str, Any]] = []
        self._load_vault()

    def _load_vault(self) -> None:
        if VAULT_PATH.exists():
            try:
                raw = json.loads(VAULT_PATH.read_text(encoding="utf-8"))
                self.members = list(raw.get("members", []))
                self.member_secrets = dict(raw.get("member_secrets", {}))
                self.invite_codes = list(raw.get("invite_codes", []))
                self.scalping_enabled = bool(raw.get("scalping_enabled", False))
                self.fx_scalping_enabled = bool(raw.get("fx_scalping_enabled", True))
                self.news_scalping_enabled = bool(raw.get("news_scalping_enabled", False))
                self.scalp_invalidation_cut = bool(raw.get("scalp_invalidation_cut", False))
                saved_syms = raw.get("scalp_symbols")
                if isinstance(saved_syms, list) and saved_syms:
                    merged_syms = [str(s) for s in saved_syms]
                    for ds in SCALP_DEFAULT_SYMBOLS:
                        if ds not in merged_syms:
                            merged_syms.append(ds)
                    self.scalp_symbols = merged_syms
                self.scalp_real_enabled = bool(raw.get("scalp_real_enabled", False))
                self.scalp_real_early_trail = bool(raw.get("scalp_real_early_trail", True))
                saved_real_syms = raw.get("scalp_real_symbols")
                if isinstance(saved_real_syms, list) and saved_real_syms:
                    self.scalp_real_symbols = [str(s) for s in saved_real_syms]
                try:
                    self.scalp_real_stake_usd = round(max(1.0, min(5.0, float(raw.get("scalp_real_stake_usd", 1.0)))), 2)
                except (TypeError, ValueError):
                    self.scalp_real_stake_usd = 1.0
                saved_real_cids = raw.get("real_scalp_contract_ids")
                if isinstance(saved_real_cids, list):
                    for cid_val in saved_real_cids:
                        try:
                            REAL_SCALP_CONTRACT_IDS.add(int(cid_val))
                        except (TypeError, ValueError):
                            pass
                saved_peaks = raw.get("real_profit_lock_peaks")
                if isinstance(saved_peaks, dict):
                    for k_cid, v_pk in saved_peaks.items():
                        try:
                            cid_i = int(k_cid)
                            pk_f = float(v_pk)
                            if pk_f > _PROFIT_LOCK_PEAKS.get(cid_i, 0.0):
                                _PROFIT_LOCK_PEAKS[cid_i] = pk_f
                        except (TypeError, ValueError):
                            pass
                return
            except Exception:
                pass
        self.members = []
        self.member_secrets = {}
        self.invite_codes = []

    def save_vault(self) -> None:
        # Legacy JSON vault never persists plaintext member_secrets (encrypted SQLite AuthStore is authoritative).
        VAULT_PATH.parent.mkdir(parents=True, exist_ok=True)
        VAULT_PATH.write_text(
            json.dumps(
                {
                    "members": self.members,
                    "invite_codes": self.invite_codes,
                    "scalping_enabled": self.scalping_enabled,
                    "fx_scalping_enabled": self.fx_scalping_enabled,
                    "news_scalping_enabled": self.news_scalping_enabled,
                    "scalp_invalidation_cut": self.scalp_invalidation_cut,
                    "scalp_symbols": self.scalp_symbols,
                    "scalp_real_enabled": self.scalp_real_enabled,
                    "scalp_real_early_trail": self.scalp_real_early_trail,
                    "scalp_real_symbols": self.scalp_real_symbols,
                    "scalp_real_stake_usd": self.scalp_real_stake_usd,
                    "real_scalp_contract_ids": sorted(REAL_SCALP_CONTRACT_IDS)[-2000:],
                    "real_profit_lock_peaks": {
                        str(k): round(float(v), 4)
                        for k, v in _PROFIT_LOCK_PEAKS.items()
                        if k in REAL_SCALP_CONTRACT_IDS and float(v) > 0.0
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )


STATE = _RuntimeState()
_sync_scalp_breaker_from_state()


class BacktestRunRequest(BaseModel):
    symbol: str = Field(default="R_10")
    strategy: str = Field(default="auto")
    months: int = Field(default=6, ge=1, le=12)
    balance: float = Field(default=1000.0, gt=0)
    entry_mode: str = Field(default="LIMIT_RETRACE")
    use_h1_ema_filter: bool = Field(default=True)
    use_session_filter: bool = Field(default=True)
    min_confluence_score: int = Field(default=75, ge=50, le=100)
    tp2_r: float = Field(default=3.0, ge=1.5, le=6.0)


class SignalActionRequest(BaseModel):
    action: str = Field(..., pattern="^(APPROVE|VETO|RESET)$")


class EmergencyToggleRequest(BaseModel):
    active: bool


class ModeSwitchRequest(BaseModel):
    mode: str = Field(..., pattern="^(Demo Autonomous|1-Tap Approval)$")


class JoinVaultRequest(BaseModel):
    invite_code: str = Field(..., min_length=4)
    name: str = Field(..., min_length=2, max_length=40)
    deriv_pat: str = Field(..., min_length=10)
    deriv_app_id: str = Field(..., min_length=4)
    account_mode: str = Field(default="demo", pattern="^(demo|real)$")
    risk_pct: float = Field(default=0.5, ge=0.25, le=1.0)


class OwnerSetupRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=60)
    email: str = Field(..., min_length=4, max_length=120)
    password: str = Field(..., min_length=6, max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=4, max_length=120)
    password: str = Field(..., min_length=1, max_length=128)


class TradingAccountModeRequest(BaseModel):
    mode: str = Field(..., pattern="^(demo|real)$")
    confirm_real: bool = Field(default=False)


class FriendRegisterRequest(BaseModel):
    invite_code: str = Field(default="", max_length=60)
    name: str = Field(..., min_length=2, max_length=60)
    email: str = Field(..., min_length=4, max_length=120)
    password: str = Field(..., min_length=6, max_length=128)
    account_mode: str = Field(default="demo", pattern="^(demo|real)$")
    risk_pct: float = Field(default=0.5, ge=0.25, le=2.0)
    deriv_pat: str = Field(default="")
    deriv_app_id: str = Field(default="")
    telegram_chat_id: str = Field(default="")
    accepted_disclosure: bool = Field(default=True)


class RegistrationModeRequest(BaseModel):
    open_signup: bool
    deriv_signup_url: str | None = None


class MemberPlanUpdateRequest(BaseModel):
    plan: str = Field(..., pattern="^(free|pro)$")
    days: int | None = Field(default=None, ge=1, le=3650)


class ProOfferUpdateRequest(BaseModel):
    price_label: str | None = Field(default=None, max_length=60)
    payment_info: str | None = Field(default=None, max_length=600)
    payment_url: str | None = Field(default=None, max_length=300)
    community_url: str | None = Field(default=None, max_length=300)


def _require_pro(user: dict[str, Any], feature: str = "this Pro feature") -> None:
    if user.get("role") == "owner" or user.get("is_pro"):
        return
    offer = AUTH_STORE.get_pro_offer()
    raise HTTPException(
        status_code=403,
        detail=f"Pro Plan ({offer['price_label']}) required for {feature}. Your free $10,000 Practice Wallet stays unlimited!",
    )


class UserSettingsUpdateRequest(BaseModel):
    active: bool | None = None
    risk_pct: float | None = Field(default=None, ge=0.25, le=2.0)
    risk_mode: str | None = Field(default=None, pattern="^(pct|fixed_usd)$")
    risk_usd: float | None = Field(default=None, ge=0.0, le=500.0)
    target_rr: float | None = Field(default=None, ge=1.5, le=4.0)
    execution_mode: str | None = Field(default=None, pattern="^(Demo Autonomous|1-Tap Approval)$")
    telegram_chat_id: str | None = None


class UserBrokerConnectRequest(BaseModel):
    deriv_pat: str = Field(..., min_length=10)
    deriv_app_id: str = Field(..., min_length=4)
    account_mode: str = Field(default="demo", pattern="^(demo|real)$")


class OAuthStartRequest(BaseModel):
    account_mode: str = Field(default="demo", pattern="^(demo|real)$")
    source: str = Field(default="web", pattern="^(web|android)$")


class OAuthAccountItem(BaseModel):
    acct: str = Field(..., min_length=2)
    token: str = Field(..., min_length=6)
    cur: str = Field(default="USD")


class OAuthCompleteRequest(BaseModel):
    accounts: list[OAuthAccountItem] = Field(..., min_length=1)
    preferred_mode: str = Field(default="demo", pattern="^(demo|real)$")


def _set_session_cookie(response: Response, user: dict[str, Any], request: Request) -> None:
    token = AUTH_STORE.crypto.create_session_token(user["id"], user["role"])
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=is_https,
        max_age=30 * 86400,
        path="/",
    )


def _get_current_user(request: Request | None) -> dict[str, Any] | None:
    if request is None:
        return None
    raw = request.cookies.get(SESSION_COOKIE_NAME)
    payload = AUTH_STORE.crypto.verify_session_token(raw)
    if not payload:
        return None
    return AUTH_STORE.get_user_by_id(str(payload.get("uid", "")))


def _require_user(request: Request | None) -> dict[str, Any]:
    user = _get_current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Please sign in to continue.")
    return user


def _require_owner(request: Request | None) -> dict[str, Any] | None:
    if not AUTH_STORE.has_owner():
        return None
    user = _require_user(request)
    if user["role"] != "owner":
        raise HTTPException(status_code=403, detail="Owner admin access required.")
    return user


def _verify_deriv_credentials(deriv_pat: str, deriv_app_id: str, account_mode: str) -> dict[str, Any]:
    client = DerivDemoClient(
        env={
            "DERIV_API_BASE": "https://api.derivws.com/trading/v1/options",
            "DERIV_PAT": deriv_pat.strip(),
            "DERIV_APP_ID": deriv_app_id.strip(),
            "DERIV_ACCOUNT_MODE": account_mode,
        }
    )
    try:
        accounts = client.get_accounts()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not connect to Deriv: {exc}") from exc

    matched = next(
        (a for a in accounts if str(a.get("account_type", "")).lower() == account_mode),
        None,
    )
    if matched is None:
        raise HTTPException(
            status_code=400,
            detail=f"No active Deriv '{account_mode}' account found for this token.",
        )
    return matched


def _get_deriv_oauth_app_id() -> str:
    return (os.environ.get("DERIV_OAUTH_APP_ID") or os.environ.get("DERIV_APP_ID") or "").strip()


def _parse_deriv_oauth_query(params: Any) -> list[dict[str, str]]:
    accounts: list[dict[str, str]] = []
    for i in range(1, 20):
        acct = str(params.get(f"acct{i}", "") or "").strip()
        tok = str(params.get(f"token{i}", "") or "").strip()
        cur = str(params.get(f"cur{i}", "USD") or "USD").strip().upper()
        if acct and tok:
            accounts.append({"acct": acct, "token": tok, "cur": cur})
    return accounts


def _pick_oauth_account(accounts: list[dict[str, str]], preferred_mode: str = "demo") -> dict[str, str]:
    mode = (preferred_mode or "demo").lower()
    if mode == "demo":
        for a in accounts:
            if a["acct"].upper().startswith("VRT"):
                return a
    else:
        for a in accounts:
            if not a["acct"].upper().startswith("VRT"):
                return a
    return accounts[0]


def _public_base_url(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme or "https"
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}".rstrip("/")


@app.get("/api/auth/me")
def auth_me(request: Request) -> dict[str, Any]:
    user = _get_current_user(request)
    oauth_id = _get_deriv_oauth_app_id()
    return {
        "has_owner": AUTH_STORE.has_owner(),
        "authenticated": user is not None,
        "user": user,
        "open_signup": AUTH_STORE.is_open_signup(),
        "deriv_signup_url": AUTH_STORE.get_deriv_signup_url(),
        "pro_offer": AUTH_STORE.get_pro_offer(),
        "oauth_enabled": bool(oauth_id),
        "oauth_app_id": oauth_id or None,
        "telegram_bot_configured": NOTIFIER.bot_configured,
        "telegram_bot_username": NOTIFIER.bot_username or None,
        "db_backend": "postgres" if AUTH_STORE.is_postgres else "sqlite",
    }


@app.get("/api/oauth/deriv/config")
def deriv_oauth_config(request: Request) -> dict[str, Any]:
    oauth_id = _get_deriv_oauth_app_id()
    base = _public_base_url(request)
    pkce = is_pkce_client_id(oauth_id)
    callback_url = f"{base}/api/oauth/deriv/callback"
    return {
        "enabled": bool(oauth_id),
        "flow": "oauth2_pkce" if pkce else "legacy_implicit",
        "app_id": oauth_id or None,
        "authorize_url": DERIV_OAUTH2_AUTH_URL if pkce else (f"https://oauth.deriv.com/oauth2/authorize?app_id={oauth_id}&l=EN" if oauth_id else None),
        "callback_url": callback_url,
    }


@app.post("/api/oauth/deriv/start-link")
def deriv_oauth_start_link(req: OAuthStartRequest, request: Request) -> dict[str, Any]:
    """Generate a short-lived signed OAuth launch URL (works seamlessly in Web & Android Custom Tabs)."""
    user = _require_user(request)
    _require_pro(user, "connecting your Deriv account")
    oauth_id = _get_deriv_oauth_app_id()
    if not oauth_id:
        raise HTTPException(
            status_code=503,
            detail="Deriv OAuth App ID is not configured on the server yet.",
        )
    handoff = AUTH_STORE.crypto.create_session_token(
        user["id"], f"oauth:{req.account_mode}:{req.source}", ttl_seconds=600
    )
    base = _public_base_url(request)
    launch_url = f"{base}/api/oauth/deriv/launch?st={handoff}&mode={req.account_mode}&src={req.source}"
    return {"launch_url": launch_url, "app_id": oauth_id}


@app.get("/api/oauth/deriv/launch")
def deriv_oauth_launch(
    request: Request,
    st: str = "",
    mode: str = "demo",
    src: str = "web",
) -> Response:
    oauth_id = _get_deriv_oauth_app_id()
    if not oauth_id:
        raise HTTPException(status_code=503, detail="Deriv OAuth App ID is not configured.")
    clean_mode = "real" if mode.lower() == "real" else "demo"
    clean_src = "android" if src.lower() == "android" else "web"
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    base = _public_base_url(request)
    callback_url = f"{base}/api/oauth/deriv/callback"

    if is_pkce_client_id(oauth_id):
        verifier, challenge = generate_pkce_pair()
        csrf_state = secrets.token_urlsafe(24)
        qs = urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": oauth_id,
                "redirect_uri": callback_url,
                "scope": "trade",
                "state": csrf_state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        auth_url = f"{DERIV_OAUTH2_AUTH_URL}?{qs}"
        resp = RedirectResponse(url=auth_url, status_code=302)
        pkce_blob = AUTH_STORE.crypto.encrypt(
            json.dumps({"v": verifier, "s": csrf_state, "r": callback_url})
        )
        if pkce_blob:
            resp.set_cookie(
                "tta_oauth_pkce", pkce_blob, httponly=True, samesite="lax", secure=is_https, max_age=600, path="/"
            )
    else:
        resp = RedirectResponse(
            url=f"https://oauth.deriv.com/oauth2/authorize?app_id={oauth_id}&l=EN",
            status_code=302,
        )

    resp.set_cookie("tta_oauth_mode", clean_mode, httponly=True, samesite="lax", secure=is_https, max_age=600, path="/")
    resp.set_cookie("tta_oauth_src", clean_src, httponly=True, samesite="lax", secure=is_https, max_age=600, path="/")
    if st:
        resp.set_cookie("tta_oauth_handoff", st, httponly=True, samesite="lax", secure=is_https, max_age=600, path="/")
    return resp


@app.get("/api/oauth/deriv/callback")
async def deriv_oauth_callback(request: Request) -> Response:
    """Official Deriv OAuth callback: supports both OAuth 2.0 PKCE (`code`) and legacy (`acct1`/`token1`)."""
    oauth_id = _get_deriv_oauth_app_id()
    qp = request.query_params
    pref_mode = (request.cookies.get("tta_oauth_mode") or "demo").lower()
    src = (request.cookies.get("tta_oauth_src") or "web").lower()

    user = _get_current_user(request)
    if user is None:
        handoff_raw = request.cookies.get("tta_oauth_handoff")
        hp = AUTH_STORE.crypto.verify_session_token(handoff_raw)
        if hp and str(hp.get("role", "")).startswith("oauth:"):
            parts = str(hp["role"]).split(":")
            if len(parts) >= 3:
                pref_mode, src = parts[1], parts[2]
            user = AUTH_STORE.get_user_by_id(str(hp.get("uid", "")))

    def _clear_oauth_cookies(r: Response) -> Response:
        for k in ("tta_oauth_mode", "tta_oauth_src", "tta_oauth_handoff", "tta_oauth_pkce"):
            r.delete_cookie(k, path="/")
        return r

    def _err_resp(msg: str, status_code: int = 400) -> Response:
        if src == "android":
            return _clear_oauth_cookies(
                HTMLResponse(
                    f"<html><body style='background:#0B0E11;color:#E6EDF3;font-family:sans-serif;padding:32px;text-align:center;'>"
                    f"<h2>Connection Failed</h2><p>{msg}</p>"
                    f"<a href='tradeanalyzer://oauth-done?status=error' style='display:inline-block;margin-top:16px;padding:12px 22px;background:#2979FF;color:#fff;text-decoration:none;border-radius:6px;font-weight:bold;'>Return to App</a>"
                    f"</body></html>",
                    status_code=status_code,
                )
            )
        q = urllib.parse.urlencode({"oauth": "error", "msg": msg[:180]})
        return _clear_oauth_cookies(RedirectResponse(url=f"/?{q}", status_code=302))

    # 0. Handle provider error redirect (e.g. user denied consent)
    if qp.get("error"):
        err_desc = str(qp.get("error_description") or qp.get("error"))
        if qp.get("error") == "access_denied":
            if src == "android":
                return _clear_oauth_cookies(
                    HTMLResponse(
                        "<html><body style='background:#0B0E11;color:#E6EDF3;font-family:sans-serif;padding:32px;text-align:center;'>"
                        "<h2>Deriv Sign-In Cancelled</h2><p>You cancelled authorization. You can return to the app anytime.</p>"
                        "<a href='tradeanalyzer://oauth-done?status=cancelled' style='display:inline-block;margin-top:16px;padding:12px 22px;background:#2979FF;color:#fff;text-decoration:none;border-radius:6px;font-weight:bold;'>Return to TradeAnalyzerAI</a>"
                        "</body></html>"
                    )
                )
            return _clear_oauth_cookies(RedirectResponse(url="/?oauth=cancelled", status_code=302))
        return _err_resp(err_desc)

    if user is None:
        return _clear_oauth_cookies(RedirectResponse(url="/?oauth=login_required", status_code=302))

    # 1. Modern Deriv OAuth 2.0 Authorization Code + PKCE Flow (`?code=...&state=...`)
    auth_code = str(qp.get("code", "") or "").strip()
    if auth_code:
        pkce_raw = request.cookies.get("tta_oauth_pkce")
        try:
            pkce = json.loads(AUTH_STORE.crypto.decrypt(pkce_raw) or "{}")
        except Exception:
            pkce = {}
        expected_state = str(pkce.get("s", ""))
        got_state = str(qp.get("state", "") or "").strip()
        verifier = str(pkce.get("v", ""))
        redirect_uri = str(pkce.get("r", f"{_public_base_url(request)}/api/oauth/deriv/callback"))
        if not verifier or (expected_state and got_state != expected_state):
            return _err_resp("OAuth security check (PKCE/state) expired. Please tap Connect With Deriv again.")

        try:
            tok_payload = await asyncio.to_thread(
                exchange_deriv_oauth2_code,
                auth_code,
                oauth_id,
                redirect_uri,
                verifier,
            )
            access_token = str(tok_payload["access_token"]).strip()
            stored_token = f"{OAUTH2_TOKEN_PREFIX}{access_token}"
            client = DerivDemoClient(
                env={
                    "DERIV_API_BASE": "https://api.derivws.com/trading/v1/options",
                    "DERIV_PAT": stored_token,
                    "DERIV_APP_ID": oauth_id,
                    "DERIV_ACCOUNT_MODE": pref_mode,
                }
            )
            acct_list = await asyncio.to_thread(client.get_accounts)
            if not acct_list:
                return _err_resp("No Deriv trading accounts found on this login.")
            matched = next(
                (a for a in acct_list if str(a.get("account_type", "")).lower() == pref_mode),
                acct_list[0],
            )
            verified = {
                "account_id": str(matched["account_id"]),
                "account_type": str(matched.get("account_type", pref_mode)).lower(),
                "currency": str(matched.get("currency", "USD")).upper(),
                "balance": float(matched.get("balance", 0.0)),
            }
        except Exception as exc:
            return _err_resp(str(exc)[:180])

        AUTH_STORE.update_user_broker(
            user_id=user["id"],
            deriv_pat=stored_token,
            deriv_app_id=oauth_id,
            deriv_account_id=verified["account_id"],
            account_mode=verified["account_type"],
            deriv_currency=verified["currency"],
            deriv_balance=float(verified["balance"]),
        )
    else:
        # 2. Legacy Implicit Flow (`?acct1=...&token1=...&cur1=...`)
        accounts = _parse_deriv_oauth_query(qp)
        if not accounts:
            if src == "android":
                return _clear_oauth_cookies(
                    HTMLResponse(
                        "<html><body style='background:#0B0E11;color:#E6EDF3;font-family:sans-serif;padding:32px;text-align:center;'>"
                        "<h2>Deriv Sign-In Cancelled</h2><p>No account tokens were returned. You can close this tab and try again.</p>"
                        "<a href='tradeanalyzer://oauth-done?status=cancelled' style='display:inline-block;margin-top:16px;padding:12px 22px;background:#2979FF;color:#fff;text-decoration:none;border-radius:6px;font-weight:bold;'>Return to TradeAnalyzerAI</a>"
                        "</body></html>"
                    )
                )
            return _clear_oauth_cookies(RedirectResponse(url="/?oauth=cancelled", status_code=302))

        chosen = _pick_oauth_account(accounts, pref_mode)
        try:
            verified = await verify_deriv_oauth_token_async(chosen["token"], oauth_id)
        except Exception as exc:
            return _err_resp(str(exc)[:180])

        AUTH_STORE.update_user_broker(
            user_id=user["id"],
            deriv_pat=f"{OAUTH_TOKEN_PREFIX}{chosen['token']}",
            deriv_app_id=oauth_id,
            deriv_account_id=verified["account_id"],
            account_mode=verified["account_type"],
            deriv_currency=verified["currency"],
            deriv_balance=float(verified["balance"]),
        )

    if src == "android":
        acct = verified["account_id"]
        bal = f"{float(verified['balance']):,.2f} {verified['currency']}"
        deep = f"tradeanalyzer://oauth-done?status=connected&account={acct}"
        return _clear_oauth_cookies(
            HTMLResponse(
                f"<html><head><meta http-equiv='refresh' content='1;url={deep}' /></head>"
                f"<body style='background:#0B0E11;color:#E6EDF3;font-family:sans-serif;padding:36px;text-align:center;'>"
                f"<h2 style='color:#26A69A;'>Deriv Account Connected!</h2>"
                f"<p style='font-size:15px;'>Account <strong>{acct}</strong> ({verified['account_type'].upper()}) · Balance <strong>${bal}</strong></p>"
                f"<p style='color:#848E9C;font-size:13px;'>Returning to TradeAnalyzerAI automatically...</p>"
                f"<a href='{deep}' style='display:inline-block;margin-top:18px;padding:12px 24px;background:#2979FF;color:#fff;text-decoration:none;border-radius:6px;font-weight:bold;'>Open TradeAnalyzerAI</a>"
                f"</body></html>"
            )
        )
    return _clear_oauth_cookies(
        RedirectResponse(url=f"/?oauth=connected&account={verified['account_id']}", status_code=302)
    )


@app.post("/api/me/broker/oauth")
async def complete_my_broker_oauth(req: OAuthCompleteRequest, request: Request) -> dict[str, Any]:
    """Complete Deriv OAuth when Deriv redirects back to the root domain with `acct1`/`token1` params."""
    user = _require_user(request)
    _require_pro(user, "connecting your Deriv account")
    oauth_id = _get_deriv_oauth_app_id()
    if not oauth_id:
        raise HTTPException(status_code=503, detail="Deriv OAuth App ID is not configured on the server.")
    raw_accounts = [{"acct": a.acct, "token": a.token, "cur": a.cur} for a in req.accounts]
    chosen = _pick_oauth_account(raw_accounts, req.preferred_mode)
    try:
        verified = await verify_deriv_oauth_token_async(chosen["token"], oauth_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Deriv OAuth verification failed: {exc}") from exc

    updated = AUTH_STORE.update_user_broker(
        user_id=user["id"],
        deriv_pat=f"{OAUTH_TOKEN_PREFIX}{chosen['token']}",
        deriv_app_id=oauth_id,
        deriv_account_id=verified["account_id"],
        account_mode=verified["account_type"],
        deriv_currency=verified["currency"],
        deriv_balance=float(verified["balance"]),
    )
    return {"connected": True, "user": updated, "account": verified}


@app.post("/api/auth/setup-owner")
def auth_setup_owner(req: OwnerSetupRequest, request: Request, response: Response) -> dict[str, Any]:
    ip = _client_ip(request)
    _rate_limit_check(f"setup:{ip}", max_attempts=5, window_sec=900)
    if AUTH_STORE.has_owner():
        _rate_limit_record(f"setup:{ip}", window_sec=900)
        raise HTTPException(status_code=409, detail="Owner account already exists. Please sign in.")
    user = AUTH_STORE.create_user(
        email=req.email,
        name=req.name,
        password=req.password,
        role="owner",
        risk_pct=1.0,
        account_mode="demo",
        accepted_disclosure=True,
    )
    _set_session_cookie(response, user, request)
    return {"authenticated": True, "user": user}


@app.post("/api/auth/login")
def auth_login(req: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    ip = _client_ip(request)
    email_key = req.email.strip().lower()
    _rate_limit_check(f"login_ip:{ip}", max_attempts=20, window_sec=900)
    _rate_limit_check(f"login_acct:{ip}:{email_key}", max_attempts=6, window_sec=900)
    user = AUTH_STORE.authenticate(req.email, req.password)
    if user is None:
        _rate_limit_record(f"login_ip:{ip}", window_sec=900)
        _rate_limit_record(f"login_acct:{ip}:{email_key}", window_sec=900)
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    _rate_limit_clear(f"login_acct:{ip}:{email_key}")
    _set_session_cookie(response, user, request)
    return {"authenticated": True, "user": user}


@app.post("/api/auth/logout")
def auth_logout(response: Response) -> dict[str, Any]:
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return {"authenticated": False}


@app.post("/api/auth/register-friend")
def auth_register_friend(req: FriendRegisterRequest, request: Request, response: Response) -> dict[str, Any]:
    ip = _client_ip(request)
    _rate_limit_check(f"reg_ip:{ip}", max_attempts=10, window_sec=900)
    _rate_limit_record(f"reg_ip:{ip}", window_sec=900)
    open_signup = AUTH_STORE.is_open_signup()
    code = req.invite_code.strip().upper()
    inv = AUTH_STORE.get_valid_invite(code) if code else None
    if not open_signup and inv is None:
        raise HTTPException(status_code=400, detail="Invalid or already-used invite code.")

    deriv_account_id = None
    deriv_currency = "USD"
    deriv_balance = 0.0
    pat = req.deriv_pat.strip()
    app_id = req.deriv_app_id.strip()
    if pat and app_id:
        matched = _verify_deriv_credentials(pat, app_id, req.account_mode)
        deriv_account_id = matched["account_id"]
        deriv_currency = matched.get("currency", "USD")
        deriv_balance = float(matched.get("balance", 0.0))

    try:
        user = AUTH_STORE.create_user(
            email=req.email,
            name=req.name,
            password=req.password,
            role="friend",
            risk_pct=req.risk_pct,
            account_mode=req.account_mode,
            deriv_pat=pat or None,
            deriv_app_id=app_id or None,
            deriv_account_id=deriv_account_id,
            deriv_currency=deriv_currency,
            deriv_balance=deriv_balance,
            telegram_chat_id=req.telegram_chat_id or None,
            accepted_disclosure=True,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Account could not be created (email may already exist): {exc}") from exc

    if inv is not None and code:
        AUTH_STORE.mark_invite_used(code, user["id"], user["name"])
    # Initialize built-in $10,000 Practice Wallet right away so new users can test live demo trades immediately
    if not (pat and app_id):
        AUTH_STORE.get_practice_wallet(user["id"])
    _set_session_cookie(response, user, request)
    return {"authenticated": True, "user": user}


@app.post("/api/admin/registration-mode")
def update_registration_mode(req: RegistrationModeRequest, request: Request) -> dict[str, Any]:
    _require_owner(request)
    enabled = AUTH_STORE.set_open_signup(req.open_signup)
    signup_url = (
        AUTH_STORE.set_deriv_signup_url(req.deriv_signup_url)
        if req.deriv_signup_url is not None
        else AUTH_STORE.get_deriv_signup_url()
    )
    return {"open_signup": enabled, "deriv_signup_url": signup_url}


@app.post("/api/admin/members/{member_id}/plan")
def update_member_plan(member_id: str, req: MemberPlanUpdateRequest, request: Request) -> dict[str, Any]:
    _require_owner(request)
    updated = AUTH_STORE.set_user_plan(member_id, plan=req.plan, days=req.days)
    if updated is None:
        raise HTTPException(status_code=404, detail="Member not found.")
    offer = AUTH_STORE.get_pro_offer()
    if str(req.plan).strip().lower() == "pro" and not offer.get("early_bird_active", True):
        if _claim_alert_once("early_bird_sold_out", kind="pro_pricing", chat_id=_get_owner_telegram_chat_id()):
            _notify_owner(
                f"🎉 <b>All {offer.get('early_bird_limit', 50)} Early-Bird Pro Spots Filled!</b>\n"
                f"New signups now automatically see <b>{offer.get('standard_price_label', '$25 / month')}</b>, "
                f"while your Early-Bird members keep <b>{offer.get('early_bird_price_label', '$15 / month')}</b> locked forever."
            )
    return {"member": updated, "pro_offer": offer}


@app.post("/api/admin/pro-offer")
def update_pro_offer(req: ProOfferUpdateRequest, request: Request) -> dict[str, Any]:
    _require_owner(request)
    offer = AUTH_STORE.set_pro_offer(
        price_label=req.price_label,
        payment_info=req.payment_info,
        payment_url=req.payment_url,
        community_url=req.community_url,
    )
    return {"pro_offer": offer}


@app.post("/api/me/settings")
def update_my_settings(req: UserSettingsUpdateRequest, request: Request) -> dict[str, Any]:
    user = _require_user(request)
    if not user.get("is_pro"):
        wants_custom_risk = (
            (req.risk_pct is not None and abs(float(req.risk_pct) - float(user.get("risk_pct", 0.5))) > 1e-6)
            or (req.risk_mode is not None and req.risk_mode != str(user.get("risk_mode") or "pct"))
            or (req.risk_usd is not None and abs(float(req.risk_usd) - float(user.get("risk_usd") or 0.0)) > 1e-6)
            or (req.target_rr is not None and abs(float(req.target_rr) - float(user.get("target_rr") or 2.0)) > 1e-6)
            or (req.telegram_chat_id is not None and req.telegram_chat_id.strip() != "")
        )
        if wants_custom_risk:
            _require_pro(user, "custom risk, profit goals, and Telegram alerts")
    clean_mode = req.execution_mode
    if clean_mode is not None and clean_mode not in ("Demo Autonomous", "1-Tap Approval"):
        raise HTTPException(status_code=400, detail="Mode must be 'Demo Autonomous' or '1-Tap Approval'.")
    updated = AUTH_STORE.update_user_settings(
        user["id"],
        active=req.active,
        risk_pct=req.risk_pct,
        risk_mode=req.risk_mode,
        risk_usd=req.risk_usd,
        target_rr=req.target_rr,
        execution_mode=clean_mode,
        telegram_chat_id=req.telegram_chat_id,
    )
    if user.get("role") == "owner" and clean_mode is not None:
        STATE.execution_mode = clean_mode
    bal = float((updated or user).get("deriv_balance") or 0.0)
    if user.get("role") == "owner":
        acc = get_deriv_demo_account(refresh=False)
        if acc.get("connected") and float(acc.get("balance", 0.0) or 0.0) > 0:
            bal = float(acc["balance"])
    shield = compute_auto_risk_shield(
        balance=bal,
        risk_pct=float((updated or user).get("risk_pct", 0.5)),
        risk_mode=str((updated or user).get("risk_mode") or "pct"),
        risk_usd=float((updated or user).get("risk_usd") or 0.0),
        role=str((updated or user).get("role") or "friend"),
        target_rr=float((updated or user).get("target_rr") or 2.0),
    )
    return {"user": updated, "risk_shield": shield}


@app.get("/api/me/risk-shield")
def get_my_risk_shield(request: Request, balance: float | None = None) -> dict[str, Any]:
    """Return the signed-in user's live auto-calculated Risk Shield in dollars and percentages."""
    user = _require_user(request)
    bal = float(balance) if (balance is not None and balance > 0) else float(user.get("deriv_balance") or 0.0)
    if balance is None and user.get("role") == "owner":
        acc = get_deriv_demo_account(refresh=False)
        if acc.get("connected") and float(acc.get("balance", 0.0) or 0.0) > 0:
            bal = float(acc["balance"])
    return {
        "risk_shield": compute_auto_risk_shield(
            balance=bal,
            risk_pct=float(user.get("risk_pct", 0.5)),
            risk_mode=str(user.get("risk_mode") or "pct"),
            risk_usd=float(user.get("risk_usd") or 0.0),
            role=str(user.get("role") or "friend"),
            target_rr=float(user.get("target_rr") or 2.0),
        )
    }


@app.get("/api/me/pending-signals")
def get_my_pending_signals(request: Request) -> dict[str, Any]:
    """Return this user's active 'Ask Me First' pending approvals with live countdown & price-drift status."""
    user = _require_user(request)
    uid = user["id"]
    now = int(time.time())
    items = _USER_PENDING_SIGNALS.get(uid, [])
    live_items: list[dict[str, Any]] = []
    for s in items:
        if s.get("status") != "PENDING":
            continue
        rem = int(s.get("expires_epoch", 0)) - now
        if rem <= 0:
            s["status"] = "EXPIRED"
            continue
        sc = SCANNERS.get(str(s.get("symbol", "")))
        cur_px = sc.status.last_price if sc is not None else None
        ok, drift_msg = validate_pending_approval(s, cur_px, now_epoch=now)
        live_items.append({
            "id": s["id"],
            "symbol": s["symbol"],
            "direction": s["direction"],
            "entry": s["entry"],
            "stop_loss": s["stop_loss"],
            "tp1": s["tp1"],
            "tp2": s["tp2"],
            "tp2_r": round(max(1.5, min(4.0, float(user.get("target_rr") or s.get("tp2_r", 2.0)))), 2),
            "score": s.get("score", 80),
            "reason": s.get("reason", ""),
            "created_epoch": s.get("created_epoch", now),
            "expires_epoch": s.get("expires_epoch", now),
            "seconds_remaining": rem,
            "current_price": cur_px,
            "entry_still_valid": ok,
            "invalid_reason": drift_msg,
        })
    _USER_PENDING_SIGNALS[uid] = [s for s in items if s.get("status") == "PENDING" and int(s.get("expires_epoch", 0)) > now]
    return {"pending_signals": live_items}


async def _execute_pending_signal_for_user(
    user: dict[str, Any], signal_id: str, raw_action: str
) -> dict[str, Any]:
    """Shared execution engine for Web, Android APK, and Telegram Inline Button approvals."""
    uid = user["id"]
    items = _USER_PENDING_SIGNALS.get(uid, [])
    sig = next((s for s in items if s.get("id") == signal_id and s.get("status") == "PENDING"), None)
    if sig is None:
        raise HTTPException(status_code=404, detail="This trade alert has already expired or been handled.")

    action = raw_action.upper()
    if action in ("SKIP", "VETO"):
        sig["status"] = "SKIPPED"
        return {"status": "SKIPPED", "signal_id": signal_id}

    if action != "APPROVE":
        raise HTTPException(status_code=400, detail="Action must be APPROVE or SKIP.")

    if STATE.emergency_stop:
        raise HTTPException(status_code=409, detail="Global Emergency Stop is currently ON.")

    sc = SCANNERS.get(str(sig["symbol"]))
    cur_px = sc.status.last_price if sc is not None else None
    ok, err_reason = validate_pending_approval(sig, cur_px)
    if not ok:
        sig["status"] = "EXPIRED"
        raise HTTPException(status_code=409, detail=err_reason or "Optimal entry window closed.")

    risk_mult = LEARNER.risk_multiplier_for(str(sig["symbol"]))

    if user.get("role") == "owner":
        owner_risk_pct, owner_risk_mode, owner_risk_usd, owner_target_rr = _get_owner_risk_prefs()
        live_book = await EXECUTOR.get_demo_trades(limit=25, portfolio_ttl=120.0, profit_table_ttl=90.0)
        allow_real = STATE.trading_account_mode == "real"
        owner_acc = _get_owner_deriv_client().get_active_account(
            account_mode=STATE.trading_account_mode, allow_real=allow_real
        )
        owner_bal = float(owner_acc.get("balance", 0.0))
        owner_shield = compute_auto_risk_shield(
            balance=owner_bal,
            risk_pct=owner_risk_pct,
            risk_mode=owner_risk_mode,
            risk_usd=owner_risk_usd,
            role="owner",
            target_rr=owner_target_rr,
        )
        allowed, risk_reason, _ = _check_live_risk_guardian(
            "owner",
            owner_bal,
            live_book.get("open_trades", []),
            str(sig["symbol"]),
            risk_pct=owner_risk_pct,
            risk_mode=owner_risk_mode,
            risk_usd=owner_risk_usd,
            role="owner",
        )
        if not allowed:
            raise HTTPException(status_code=409, detail=risk_reason)
        risk_usd = round(max(1.0, owner_shield["risk_per_trade_usd"] * risk_mult), 2)
        owner_tp2_r = owner_shield["target_rr"]
        owner_tp1_r = min(1.0, owner_tp2_r * 0.5)
        EXECUTOR.client = _get_owner_deriv_client()
        EXECUTOR.set_account_mode(STATE.trading_account_mode, allow_real=allow_real)
        recs = await EXECUTOR.execute_split_trade(
            symbol=str(sig["symbol"]),
            direction=str(sig["direction"]),
            total_risk_usd=risk_usd,
            tp1_r=owner_tp1_r,
            tp2_r=owner_tp2_r,
            entry_price=float(sig.get("entry") or 0.0) or None,
            stop_loss=float(sig.get("stop_loss") or 0.0) or None,
        )
        for rec in recs:
            if rec.get("contract_id") is not None:
                LEARNER.dna_recorder.record_entry(
                    contract_id=rec["contract_id"],
                    symbol=str(sig["symbol"]),
                    direction=str(sig["direction"]),
                    stake_usd=float(rec.get("buy_price", risk_usd)),
                    tp_usd=float(rec.get("take_profit_usd", risk_usd * owner_tp2_r)),
                    ticket_role="APPROVED_TRAILING_STOP",
                    dna_context=sig.get("dna_ctx"),
                )
        sig["status"] = "EXECUTED"
        _DERIV_TRADES_CACHE["ts"] = 0.0
        _DERIV_ACC_CACHE["ts"] = 0.0
        return {
            "status": "EXECUTED",
            "signal_id": signal_id,
            "risk_usd": risk_usd,
            "target_rr": owner_tp2_r,
            "execution": recs[0] if recs else None,
        }

    # Invited friend approval: executes on their Deriv Demo account OR Built-in $10,000 Practice Wallet
    creds = AUTH_STORE.get_user_broker_credentials(uid)
    if not creds or not creds.get("deriv_pat") or not creds.get("deriv_app_id"):
        p_book = _practice_mark_and_protect_wallet(uid, default_rr=float(user.get("target_rr") or 2.0))
        p_bal = float(p_book["balance"])
        p_risk_pct = min(1.0, max(0.25, float(user.get("risk_pct", 0.5))))
        p_risk_mode = str(user.get("risk_mode") or "pct")
        p_risk_usd = float(user.get("risk_usd") or 0.0)
        p_rr = round(max(1.5, min(4.0, float(user.get("target_rr") or 2.0))), 2)
        p_shield = compute_auto_risk_shield(
            balance=p_bal, risk_pct=p_risk_pct, risk_mode=p_risk_mode, risk_usd=p_risk_usd, role="friend", target_rr=p_rr
        )
        p_allowed, p_reason, _ = _check_live_risk_guardian(
            f"practice:{uid}", p_bal, p_book.get("open_trades", []), str(sig["symbol"]),
            risk_pct=p_risk_pct, risk_mode=p_risk_mode, risk_usd=p_risk_usd, role="friend",
        )
        if not p_allowed:
            raise HTTPException(status_code=409, detail=f"Auto-Risk Shield paused entry: {p_reason}")
        p_risk = round(max(1.0, p_shield["risk_per_trade_usd"]), 2)
        rec = _practice_open_trade(
            user_id=uid,
            symbol=str(sig["symbol"]),
            direction=str(sig["direction"]),
            entry_price=float(sig["entry"]),
            stop_loss=float(sig["stop_loss"]),
            risk_usd=p_risk,
            target_rr=p_shield["target_rr"],
            max_open=int(p_shield["max_open_trades"]),
        )
        sig["status"] = "EXECUTED"
        return {"status": "EXECUTED", "signal_id": signal_id, "risk_usd": p_risk, "target_rr": p_shield["target_rr"], "execution": rec}
    f_exec = _get_friend_executor(uid, creds["deriv_pat"], creds["deriv_app_id"], account_mode="demo")
    f_accounts = f_exec.client.get_accounts()
    target_acc = next((a for a in f_accounts if a.get("account_id") == user.get("deriv_account_id")), None)
    if not target_acc or str(target_acc.get("account_type", "")).lower() != "demo":
        raise HTTPException(status_code=400, detail="Deriv Demo account not found or disconnected.")
    f_bal = float(target_acc.get("balance", 0.0))
    f_book = await f_exec.get_demo_trades(limit=10, portfolio_ttl=120.0, profit_table_ttl=90.0)
    f_risk_pct = min(1.0, max(0.25, float(user.get("risk_pct", 0.5))))
    f_risk_mode = str(user.get("risk_mode") or "pct")
    f_risk_usd = float(user.get("risk_usd") or 0.0)
    f_target_rr = round(max(1.5, min(4.0, float(user.get("target_rr") or 2.0))), 2)
    f_shield = compute_auto_risk_shield(
        balance=f_bal,
        risk_pct=f_risk_pct,
        risk_mode=f_risk_mode,
        risk_usd=f_risk_usd,
        role="friend",
        target_rr=f_target_rr,
    )
    f_allowed, f_reason, _ = _check_live_risk_guardian(
        f"friend:{uid}",
        f_bal,
        f_book.get("open_trades", []),
        str(sig["symbol"]),
        risk_pct=f_risk_pct,
        risk_mode=f_risk_mode,
        risk_usd=f_risk_usd,
        role="friend",
    )
    if not f_allowed:
        raise HTTPException(status_code=409, detail=f_reason)
    f_risk = round(max(1.0, f_shield["risk_per_trade_usd"] * risk_mult), 2)
    f_tp2_r = f_shield["target_rr"]
    f_tp1_r = min(1.0, f_tp2_r * 0.5)
    recs = await f_exec.execute_split_trade(
        symbol=str(sig["symbol"]),
        direction=str(sig["direction"]),
        total_risk_usd=f_risk,
        tp1_r=f_tp1_r,
        tp2_r=f_tp2_r,
        entry_price=float(sig.get("entry") or 0.0) or None,
        stop_loss=float(sig.get("stop_loss") or 0.0) or None,
    )
    sig["status"] = "EXECUTED"
    return {
        "status": "EXECUTED",
        "signal_id": signal_id,
        "risk_usd": f_risk,
        "target_rr": f_tp2_r,
        "execution": recs[0] if recs else None,
    }


@app.post("/api/me/pending-signals/{signal_id}/action")
async def act_on_my_pending_signal(signal_id: str, req: SignalActionRequest, request: Request) -> dict[str, Any]:
    """Approve or Skip a personal 'Ask Me First' signal with strict expiry + live price-drift protection."""
    user = _require_user(request)
    return await _execute_pending_signal_for_user(user, signal_id, req.action)


@app.post("/api/me/telegram/start-link")
async def start_my_telegram_link(request: Request) -> dict[str, Any]:
    """Generate a 1-Tap Telegram deep link (`https://t.me/<Bot>?start=link_<token>`) so users never type Chat IDs."""
    user = _require_user(request)
    _require_pro(user, "Telegram live alerts")
    if not NOTIFIER.bot_configured:
        raise HTTPException(status_code=503, detail="Telegram alerts bot is not configured on the server yet.")
    bot_user = await asyncio.to_thread(NOTIFIER.get_bot_username)
    if not bot_user:
        raise HTTPException(status_code=503, detail="Could not resolve Telegram bot username. Try again shortly.")
    now = int(time.time())
    # Prune expired link tokens
    for k in [k for k, v in _TELEGRAM_LINK_CODES.items() if int(v.get("exp", 0)) < now]:
        _TELEGRAM_LINK_CODES.pop(k, None)
    code = secrets.token_hex(8)
    _TELEGRAM_LINK_CODES[code] = {"uid": user["id"], "exp": now + 600}
    return {
        "connect_url": f"https://t.me/{bot_user}?start=link_{code}",
        "bot_username": bot_user,
        "expires_in_sec": 600,
    }


@app.post("/api/me/telegram/test")
async def send_my_telegram_test(request: Request) -> dict[str, Any]:
    """Send an instant live chart snapshot test alert to confirm Telegram notifications work."""
    user = _require_user(request)
    _require_pro(user, "Telegram live alerts")
    if not NOTIFIER.bot_configured:
        raise HTTPException(status_code=503, detail="Telegram alerts bot is not configured on the server.")
    chat_id = str(user.get("telegram_chat_id") or "").strip()
    if not chat_id and user.get("role") == "owner":
        chat_id = _get_owner_telegram_chat_id() or ""
    if not chat_id:
        raise HTTPException(status_code=400, detail="Telegram is not linked yet. Tap 'Connect Telegram (1-Tap)' first.")
    rr = float(user.get("target_rr") or 2.0)
    sample_sym = "cryBTCUSD" if "cryBTCUSD" in SCANNERS else (next(iter(SCANNERS.keys()), "R_10"))
    snap_png, snap_an = await asyncio.to_thread(_render_live_snapshot, sample_sym)
    caption = (
        f"✅ <b>TradeAnalyzerAI Test Alert</b>\n"
        f"Hi {user['name']}, your live Telegram alerts + chart snapshots are working!\n"
        f"Mode: <b>{user.get('execution_mode', 'Demo Autonomous')}</b> · Target: <b>1:{rr:g}</b>\n\n"
        f"{_format_chart_analysis_caption(sample_sym, snap_an)}\n\n"
        f"💡 Tip: Send <code>/chart</code> anytime for a live chart snapshot of any market."
    )
    ok = await asyncio.to_thread(NOTIFIER.send_photo, chat_id, snap_png, caption)
    if not ok:
        raise HTTPException(
            status_code=502,
            detail="Telegram rejected the message. Open @TamorukBot, tap Start, and reconnect.",
        )
    return {"sent": True, "chat_id": chat_id, "with_chart": bool(snap_png)}


@app.post("/api/me/telegram/disconnect")
def disconnect_my_telegram(request: Request) -> dict[str, Any]:
    user = _require_user(request)
    updated = AUTH_STORE.update_user_settings(user["id"], telegram_chat_id="")
    return {"connected": False, "user": updated}


@app.post("/api/telegram/webhook")
async def telegram_webhook(request: Request) -> dict[str, Any]:
    """Receive Telegram `/start link_...` deep-link messages and inline Approve/Skip button taps."""
    if NOTIFIER.webhook_secret:
        got_secret = request.headers.get("x-telegram-bot-api-secret-token", "")
        if not hmac.compare_digest(got_secret, NOTIFIER.webhook_secret):
            raise HTTPException(status_code=403, detail="Invalid webhook secret")

    try:
        update = await request.json()
    except Exception:
        return {"ok": True}

    # 1. Handle `/start link_<code>` or `/status` messages
    msg = update.get("message")
    if isinstance(msg, dict):
        chat = msg.get("chat") or {}
        chat_id = str(chat.get("id", "")).strip()
        text = str(msg.get("text") or "").strip()
        if chat_id and text.startswith("/start"):
            parts = text.split(maxsplit=1)
            payload = parts[1].strip() if len(parts) > 1 else ""
            if payload.startswith("link_"):
                code = payload[5:].strip()
                entry = _TELEGRAM_LINK_CODES.pop(code, None)
                now = int(time.time())
                if entry and int(entry.get("exp", 0)) >= now:
                    updated = AUTH_STORE.update_user_settings(str(entry["uid"]), telegram_chat_id=chat_id)
                    if updated:
                        NOTIFIER.send_to_bg(
                            chat_id,
                            f"✅ <b>Connected to TradeAnalyzerAI!</b>\n"
                            f"Welcome, <b>{updated['name']}</b>! You will now receive live alerts + chart snapshots for:\n"
                            f"• Trades Opened & Closed (Win/Loss)\n"
                            f"• Trailing Stop & Momentum Guard Locks\n"
                            f"• Ask Me First Approvals (Chart + 1-Tap Buttons)\n"
                            f"• Daily Loss Cap Safety Alerts\n\n"
                            f"💡 Send <code>/chart</code> anytime to view a live chart analysis snapshot!",
                        )
                        return {"ok": True, "linked": True}
                NOTIFIER.send_to_bg(
                    chat_id,
                    "⚠️ That connection link has expired. Open TradeAnalyzerAI → Manage Accounts & Safety and tap <b>Connect Telegram</b> again.",
                )
                return {"ok": True, "linked": False}
            existing = AUTH_STORE.get_user_by_telegram_chat_id(chat_id)
            if existing:
                raw_m = STATE.execution_mode if existing.get("role") == "owner" else str(existing.get("execution_mode") or "Demo Autonomous")
                friendly_m = "Ask Me First" if raw_m == "1-Tap Approval" else "Auto-Trade"
                NOTIFIER.send_to_bg(
                    chat_id,
                    f"👋 Hi <b>{existing['name']}</b>! Your TradeAnalyzerAI alerts are <b>ACTIVE</b>.\n"
                    f"Mode: <b>{friendly_m}</b> · Profit Goal: <b>1:{float(existing.get('target_rr') or 2.0):g}</b>",
                )
            else:
                NOTIFIER.send_to_bg(
                    chat_id,
                    "👋 Welcome to <b>TradeAnalyzerAI Alerts</b>!\n"
                    "To link your account automatically, open the TradeAnalyzerAI app → <b>Manage Accounts & Safety</b> → tap <b>Connect Telegram (1-Tap)</b>.",
                )
            return {"ok": True}
        if chat_id and text.startswith("/chart"):
            parts = text.split(maxsplit=1)
            arg = parts[1].strip() if len(parts) > 1 else ""
            if not arg:
                NOTIFIER.send_to_bg(
                    chat_id,
                    "📊 <b>Live Chart Analysis Snapshot</b>\nTap any market below (or type <code>/chart BTC</code>, <code>/chart GOLD</code>, <code>/chart V25</code>):",
                    reply_markup=NOTIFIER.build_chart_menu_markup(),
                )
                return {"ok": True}
            sym = resolve_telegram_symbol(arg)
            if not sym:
                NOTIFIER.send_to_bg(
                    chat_id,
                    f"Couldn't find market '<b>{arg}</b>'. Tap one below:",
                    reply_markup=NOTIFIER.build_chart_menu_markup(),
                )
                return {"ok": True}
            snap_png, snap_an = await asyncio.to_thread(_render_live_snapshot, sym)
            tg_user = AUTH_STORE.get_user_by_telegram_chat_id(chat_id)
            is_owner_tg = bool(tg_user and tg_user.get("role") == "owner") or (chat_id == (_get_owner_telegram_chat_id() or ""))
            NOTIFIER.send_photo_bg(chat_id, snap_png, caption=_format_chart_analysis_caption(sym, snap_an, is_owner=is_owner_tg))
            return {"ok": True}
        if chat_id and text.startswith("/status"):
            existing = AUTH_STORE.get_user_by_telegram_chat_id(chat_id)
            if existing:
                is_owner_tg = existing.get("role") == "owner"
                if is_owner_tg:
                    real_on = STATE.trading_account_mode == "real"
                    r_acc = _DERIV_REAL_ACC_CACHE.get("data") or {}
                    d_acc = _DERIV_ACC_CACHE.get("data") or {}
                    r_bal_str = f" (${float(r_acc['balance']):.2f})" if r_acc.get("balance") is not None else ""
                    d_bal_str = f" (${float(d_acc['balance']):.2f})" if d_acc.get("balance") is not None else ""
                    bot_lbl = "PAUSED (STOP ALL)" if STATE.emergency_stop else "ACTIVE 24/7"
                    mode_lbl = "Ask Me First" if STATE.execution_mode == "1-Tap Approval" else "Auto-Trade"
                    NOTIFIER.send_to_bg(
                        chat_id,
                        f"📊 <b>TradeAnalyzerAI Owner Status</b>\n"
                        f"Real Money: <b>{'LIVE (A-List 55%+ WR)' if real_on else 'OFF'}</b>{r_bal_str}\n"
                        f"Demo Lab: <b>ACTIVE 24/7</b>{d_bal_str}\n"
                        f"Bot: <b>{bot_lbl}</b> · Mode: <b>{mode_lbl}</b>\n"
                        f"Profit Goal: <b>1:{float(existing.get('target_rr') or 2.0):g}</b>",
                    )
                else:
                    user_mode_lbl = "Ask Me First" if str(existing.get("execution_mode") or "") == "1-Tap Approval" else "Auto-Trade"
                    NOTIFIER.send_to_bg(
                        chat_id,
                        f"📊 <b>TradeAnalyzerAI Status</b>\n"
                        f"Account: <b>{existing['name']}</b> ({existing.get('account_mode', 'demo').upper()})\n"
                        f"Bot: <b>{'ACTIVE' if existing.get('active') else 'PAUSED'}</b> · Mode: <b>{user_mode_lbl}</b>\n"
                        f"Profit Goal: <b>1:{float(existing.get('target_rr') or 2.0):g}</b>",
                    )
            else:
                NOTIFIER.send_to_bg(chat_id, "Your Telegram is not linked yet. Tap <b>Connect Telegram</b> inside TradeAnalyzerAI.")
            return {"ok": True}

    # 2. Handle inline button taps (`chart:<SYMBOL>` and `sig:APPROVE:<id>` / `sig:SKIP:<id>`)
    cb = update.get("callback_query")
    if isinstance(cb, dict):
        cb_id = str(cb.get("id", ""))
        data = str(cb.get("data", ""))
        cb_msg = cb.get("message") or {}
        chat_id = str((cb_msg.get("chat") or {}).get("id", "")).strip()
        msg_id = int(cb_msg.get("message_id", 0) or 0)
        has_photo = bool(cb_msg.get("photo"))

        if data.startswith("chart:") and chat_id:
            sym = data.split(":", 1)[1].strip()
            if sym in LIVE_SYMBOL_PROFILES:
                await asyncio.to_thread(
                    NOTIFIER.answer_callback_query, cb_id, f"Drawing {friendly_symbol(sym)} chart...", False
                )
                snap_png, snap_an = await asyncio.to_thread(_render_live_snapshot, sym)
                tg_user = AUTH_STORE.get_user_by_telegram_chat_id(chat_id)
                is_owner_tg = bool(tg_user and tg_user.get("role") == "owner") or (chat_id == (_get_owner_telegram_chat_id() or ""))
                NOTIFIER.send_photo_bg(chat_id, snap_png, caption=_format_chart_analysis_caption(sym, snap_an, is_owner=is_owner_tg))
            else:
                await asyncio.to_thread(NOTIFIER.answer_callback_query, cb_id, "Unknown market.", True)
            return {"ok": True}

        if data.startswith("sig:") and chat_id:
            parts = data.split(":", 2)
            if len(parts) == 3:
                _, action, sig_id = parts
                user = AUTH_STORE.get_user_by_telegram_chat_id(chat_id)
                if not user:
                    await asyncio.to_thread(
                        NOTIFIER.answer_callback_query, cb_id, "Account not linked to this Telegram.", True
                    )
                    return {"ok": True}

                async def _update_cb_msg(new_txt: str) -> None:
                    if not msg_id:
                        return
                    if has_photo:
                        await asyncio.to_thread(NOTIFIER.edit_message_caption, chat_id, msg_id, new_txt)
                    else:
                        await asyncio.to_thread(NOTIFIER.edit_message_text, chat_id, msg_id, new_txt)

                try:
                    res = await _execute_pending_signal_for_user(user, sig_id, action)
                    if res.get("status") == "EXECUTED":
                        risk_u = float(res.get("risk_usd", 0.0) or 0.0)
                        rr_u = float(res.get("target_rr", 2.0) or 2.0)
                        await asyncio.to_thread(NOTIFIER.answer_callback_query, cb_id, "Trade Approved & Placed!", False)
                        await _update_cb_msg(
                            f"✅ <b>Trade Approved & Placed!</b>\n"
                            f"Risking <b>${risk_u:.2f}</b> · Profit Goal <b>1:{rr_u:g} (+${risk_u * rr_u:.2f})</b>"
                        )
                    else:
                        await asyncio.to_thread(NOTIFIER.answer_callback_query, cb_id, "Trade Skipped.", False)
                        await _update_cb_msg("⏭ <b>Trade Skipped</b> — waiting for the next clean setup.")
                except HTTPException as exc:
                    err_txt = str(exc.detail)
                    await asyncio.to_thread(NOTIFIER.answer_callback_query, cb_id, err_txt, True)
                    await _update_cb_msg(f"⚠️ <b>Could Not Place Trade</b>\n{err_txt}")
                except Exception as exc:
                    await asyncio.to_thread(NOTIFIER.answer_callback_query, cb_id, str(exc)[:180], True)
    return {"ok": True}


@app.post("/api/me/broker")
def connect_my_broker(req: UserBrokerConnectRequest, request: Request) -> dict[str, Any]:
    user = _require_user(request)
    _require_pro(user, "connecting your Deriv account")
    matched = _verify_deriv_credentials(req.deriv_pat, req.deriv_app_id, req.account_mode)
    updated = AUTH_STORE.update_user_broker(
        user_id=user["id"],
        deriv_pat=req.deriv_pat.strip(),
        deriv_app_id=req.deriv_app_id.strip(),
        deriv_account_id=matched["account_id"],
        account_mode=req.account_mode,
        deriv_currency=matched.get("currency", "USD"),
        deriv_balance=float(matched.get("balance", 0.0)),
    )
    return {"connected": True, "user": updated}


def _practice_live_price(symbol: str, fallback: float) -> float:
    if STREAM_HUB is not None:
        px = STREAM_HUB.get_live_price(symbol)
        if px is not None and px > 0:
            return float(px)
    sc = SCANNERS.get(symbol)
    if sc is not None and sc.status.last_price is not None and float(sc.status.last_price) > 0:
        return float(sc.status.last_price)
    return float(fallback)


def _practice_open_trade(
    user_id: str,
    symbol: str,
    direction: str,
    entry_price: float,
    stop_loss: float,
    risk_usd: float,
    target_rr: float = 2.0,
    max_open: int = 5,
) -> dict[str, Any] | None:
    wallet = AUTH_STORE.get_practice_wallet(user_id)
    open_trades = list(wallet["open_trades"])
    if len(open_trades) >= max_open or any(t.get("symbol") == symbol for t in open_trades):
        return None
    entry = float(entry_price)
    sl = float(stop_loss)
    sl_dist = abs(entry - sl)
    if entry <= 0.0 or sl_dist <= 0.0:
        return None
    is_long = direction.upper() == "LONG"
    # Match Deriv Multipliers' exact SL/TP distance so Practice Wallet, Deriv Demo & Deriv Real align 100%!
    mult = select_multiplier_for_sl(symbol, entry_price=entry, stop_loss=sl)
    if mult > 0:
        sl_dist = entry * (0.94 / float(mult))
        sl = (entry - sl_dist) if is_long else (entry + sl_dist)
    rr = round(max(1.5, min(4.0, float(target_rr or 2.0))), 2)
    tp = (entry + sl_dist * rr) if is_long else (entry - sl_dist * rr)
    cid = int(wallet["next_cid"])
    now_ep = int(time.time())
    stake = round(max(1.0, float(risk_usd)), 2)
    tr = {
        "contract_id": cid,
        "symbol": symbol,
        "contract_type": "MULTUP" if is_long else "MULTDOWN",
        "buy_price": stake,
        "entry_spot": round(entry, 6),
        "current_spot": round(entry, 6),
        "stop_loss_price": round(sl, 6),
        "take_profit_price": round(tp, 6),
        "stop_loss_usd": stake,
        "take_profit_usd": round(stake * rr, 2),
        "profit": 0.0,
        "profit_percentage": 0.0,
        "purchase_time": now_ep,
        "currency": "USD",
        "is_valid_to_sell": True,
        "peak_r": 0.0,
        "target_rr": rr,
    }
    open_trades.append(tr)
    wallet["open_trades"] = open_trades
    wallet["next_cid"] = cid + 1
    AUTH_STORE.save_practice_wallet(user_id, wallet["balance"], wallet)
    return tr


def _practice_mark_and_protect_wallet(user_id: str, default_rr: float = 2.0) -> dict[str, Any]:
    wallet = AUTH_STORE.get_practice_wallet(user_id)
    bal = float(wallet["balance"])
    closed_trades = list(wallet["closed_trades"])
    still_open: list[dict[str, Any]] = []
    changed = False
    now_ep = int(time.time())

    for raw in list(wallet["open_trades"]):
        tr = dict(raw)
        sym = str(tr.get("symbol") or "")
        entry = float(tr.get("entry_spot") or 0.0)
        sl = float(tr.get("stop_loss_price") or 0.0)
        sl_dist = abs(entry - sl)
        stake = max(0.01, float(tr.get("buy_price") or 1.0))
        rr = float(tr.get("target_rr") or default_rr or 2.0)
        is_long = str(tr.get("contract_type", "")).upper() == "MULTUP"
        cur_px = _practice_live_price(sym, entry)

        raw_r = ((cur_px - entry) / sl_dist) if (is_long and sl_dist > 0) else (((entry - cur_px) / sl_dist) if sl_dist > 0 else 0.0)
        # Simulate Deriv's ~6% Multiplier opening commission so Practice P&L matches Deriv Demo & Real from second #1!
        cur_r = max(-1.0, raw_r - 0.06)
        prev_peak = float(tr.get("peak_r") or 0.0)
        peak_r = max(prev_peak, cur_r, 0.0)
        if peak_r > prev_peak + 0.01:
            tr["peak_r"] = round(peak_r, 4)
            changed = True

        purchase_ep = int(tr.get("purchase_time") or 0)
        age_sec = max(0.0, now_ep - purchase_ep) if purchase_ep > 0 else 0.0
        time_close, time_floor_r, _ = evaluate_time_decay_harvest(age_sec, cur_r, peak_r, balance=bal)

        floor_r = compute_trailing_floor_r(peak_r, target_rr=rr, balance=bal)
        if time_floor_r is not None:
            floor_r = max(floor_r, time_floor_r) if floor_r is not None else time_floor_r
        exit_r: float | None = None
        if cur_r >= rr:
            exit_r = rr
        elif cur_r <= -1.0:
            exit_r = -1.0
        elif time_close:
            exit_r = cur_r
        elif floor_r is not None and cur_r <= floor_r:
            exit_r = floor_r

        if exit_r is not None:
            pnl = round(exit_r * stake, 2)
            bal = round(max(0.0, bal + pnl), 2)
            sc_dir = "MULTUP" if is_long else "MULTDOWN"
            closed_trades.insert(
                0,
                {
                    "contract_id": tr["contract_id"],
                    "shortcode": f"{sc_dir}_{sym.upper()}_{stake:.2f}_100_{tr.get('purchase_time', now_ep)}_0_0_{stake*rr:.2f}_N1_0",
                    "buy_price": stake,
                    "sell_price": round(max(0.0, stake + pnl), 2),
                    "profit": pnl,
                    "purchase_time": int(tr.get("purchase_time") or now_ep),
                    "sell_time": now_ep,
                },
            )
            changed = True
            continue

        pnl = round(max(-stake, cur_r * stake), 2)
        tr["current_spot"] = round(cur_px, 6)
        tr["profit"] = pnl
        tr["profit_percentage"] = round((pnl / stake) * 100.0, 2)
        floor_usd = round(floor_r * stake, 2) if floor_r is not None else None
        watch_r = round(max(1.05, rr * 0.70), 2)
        tr["trailing_active"] = floor_r is not None
        tr["trailing_arm_r"] = compute_adaptive_be_arm_r(rr, bal)
        tr["momentum_guard_r"] = watch_r
        tr["momentum_guard_active"] = peak_r >= watch_r
        tr["trailing_peak_usd"] = round(peak_r * stake, 2)
        tr["trailing_floor_r"] = floor_r
        tr["trailing_floor_usd"] = floor_usd
        tr["trailing_stop_price"] = _compute_trailing_stop_price(tr, floor_usd)
        still_open.append(tr)

    if changed:
        wallet["balance"] = bal
        wallet["open_trades"] = still_open
        wallet["closed_trades"] = closed_trades  # Never clear full trade history!
        AUTH_STORE.save_practice_wallet(user_id, bal, wallet)

    sym_tw = (LEARNER.dna_tweaks or {}).get("symbol_tweaks", {})
    return {
        "account_id": "PRACTICE-10K",
        "balance": bal,
        "open_trades": still_open,
        "closed_trades": LEARNER.dna_recorder.enrich_closed_trades(closed_trades, sym_tw),
        "is_practice_wallet": True,
    }


def _practice_close_trade(user_id: str, contract_id: int) -> dict[str, Any]:
    wallet = AUTH_STORE.get_practice_wallet(user_id)
    bal = float(wallet["balance"])
    closed_trades = list(wallet["closed_trades"])
    remaining: list[dict[str, Any]] = []
    sold_rec: dict[str, Any] | None = None
    now_ep = int(time.time())

    for raw in list(wallet["open_trades"]):
        if int(raw.get("contract_id", -1)) == int(contract_id):
            sym = str(raw.get("symbol") or "")
            entry = float(raw.get("entry_spot") or 0.0)
            sl = float(raw.get("stop_loss_price") or 0.0)
            sl_dist = abs(entry - sl)
            stake = max(0.01, float(raw.get("buy_price") or 1.0))
            is_long = str(raw.get("contract_type", "")).upper() == "MULTUP"
            cur_px = _practice_live_price(sym, entry)
            raw_r = ((cur_px - entry) / sl_dist) if (is_long and sl_dist > 0) else (((entry - cur_px) / sl_dist) if sl_dist > 0 else 0.0)
            cur_r = max(-1.0, raw_r - 0.06)
            pnl = round(max(-stake, cur_r * stake), 2)
            sold_for = round(max(0.0, stake + pnl), 2)
            bal = round(max(0.0, bal + pnl), 2)
            sc_dir = "MULTUP" if is_long else "MULTDOWN"
            closed_trades.insert(
                0,
                {
                    "contract_id": raw["contract_id"],
                    "shortcode": f"{sc_dir}_{sym.upper()}_{stake:.2f}_100_{raw.get('purchase_time', now_ep)}_0_0_{stake*2.0:.2f}_N1_0",
                    "buy_price": stake,
                    "sell_price": sold_for,
                    "profit": pnl,
                    "purchase_time": int(raw.get("purchase_time") or now_ep),
                    "sell_time": now_ep,
                },
            )
            sold_rec = {"contract_id": contract_id, "sold_for": sold_for, "profit": pnl}
        else:
            remaining.append(raw)

    if sold_rec is None:
        raise HTTPException(status_code=404, detail="Practice trade not found or already closed.")
    wallet["balance"] = bal
    wallet["open_trades"] = remaining
    wallet["closed_trades"] = closed_trades[:80]
    AUTH_STORE.save_practice_wallet(user_id, bal, wallet)
    return sold_rec


@app.post("/api/me/practice/reset")
def reset_my_practice_wallet(request: Request) -> dict[str, Any]:
    user = _require_user(request)
    AUTH_STORE.save_practice_wallet(user["id"], 10000.0, {"open_trades": [], "closed_trades": [], "next_cid": 900001})
    return {"reset": True, "balance": 10000.0}


@app.get("/api/me/deriv/account")
def get_my_deriv_account(
    request: Request,
    refresh: bool = False,
    view_mode: str | None = None,
) -> dict[str, Any]:
    user = _get_current_user(request)
    if user is None and AUTH_STORE.has_owner():
        raise HTTPException(status_code=401, detail="Please sign in to continue.")
    if user is None or user["role"] == "owner":
        eff_mode = (view_mode or STATE.trading_account_mode or "demo").lower()
        if eff_mode not in ("demo", "real"):
            eff_mode = "demo"
        acc = dict(get_deriv_demo_account(refresh=refresh, view_mode=eff_mode))
        o_pct, o_mode, o_usd, o_rr = _get_owner_risk_prefs()
        acc["view_mode"] = eff_mode
        acc["real_auto_trade_active"] = STATE.trading_account_mode == "real"
        acc["risk_shield"] = compute_auto_risk_shield(
            balance=float(acc.get("balance", 0.0) or 0.0),
            risk_pct=o_pct,
            risk_mode=o_mode,
            risk_usd=o_usd,
            role="owner",
            target_rr=o_rr,
        )
        return acc
    creds = AUTH_STORE.get_user_broker_credentials(user["id"])
    if not creds:
        p_book = _practice_mark_and_protect_wallet(user["id"], default_rr=float(user.get("target_rr") or 2.0))
        p_bal = float(p_book["balance"])
        return {
            "connected": True,
            "is_practice_wallet": True,
            "account_id": "PRACTICE-10K",
            "account_type": "practice",
            "currency": "USD",
            "balance": p_bal,
            "deriv_signup_url": AUTH_STORE.get_deriv_signup_url(),
            "risk_shield": compute_auto_risk_shield(
                balance=p_bal,
                risk_pct=float(user.get("risk_pct", 0.5)),
                risk_mode=str(user.get("risk_mode") or "pct"),
                risk_usd=float(user.get("risk_usd") or 0.0),
                role="friend",
                target_rr=float(user.get("target_rr") or 2.0),
            ),
        }
    try:
        client = DerivDemoClient(
            env={
                "DERIV_API_BASE": "https://api.derivws.com/trading/v1/options",
                "DERIV_PAT": creds["deriv_pat"],
                "DERIV_APP_ID": creds["deriv_app_id"],
                "DERIV_ACCOUNT_MODE": creds["account_mode"],
            }
        )
        acc = dict(client.get_demo_account())
        acc["risk_shield"] = compute_auto_risk_shield(
            balance=float(acc.get("balance", 0.0) or 0.0),
            risk_pct=float(user.get("risk_pct", 0.5)),
            risk_mode=str(user.get("risk_mode") or "pct"),
            risk_usd=float(user.get("risk_usd") or 0.0),
            role="friend",
            target_rr=float(user.get("target_rr") or 2.0),
        )
        return acc
    except Exception as exc:
        return {"connected": False, "reason": str(exc)}


def _sanitize_trades_for_user(data: dict[str, Any], user: dict[str, Any] | None) -> dict[str, Any]:
    """Enforce 3-tier IP protection on open & closed trades (Owner > Pro > Free)."""
    if user is None or user.get("role") == "owner":
        return data
    is_pro = bool(user.get("is_pro"))
    now_ep = int(time.time())
    out = dict(data)

    # Hide AI Trade DNA diagnosis from both Free and Pro users (Owner-only trade secret)
    clean_closed: list[dict[str, Any]] = []
    for c in data.get("closed_trades") or []:
        cc = dict(c)
        cc.pop("diagnosis", None)
        clean_closed.append(cc)
    out["closed_trades"] = clean_closed

    clean_open: list[dict[str, Any]] = []
    for t in data.get("open_trades") or []:
        tt = dict(t)
        # Never leak internal 1.4R / Momentum Guard tuning formulas to non-owners
        tt.pop("trailing_arm_r", None)
        tt.pop("momentum_guard_r", None)
        tt.pop("momentum_guard_active", None)
        tt.pop("trailing_peak_usd", None)
        if not is_pro:
            # Free users: full live MT5 Practice view (entry/SL/TP visible), but hide all trailing/break-even/momentum-guard info
            tt["trailing_active"] = False
            tt["trailing_floor_usd"] = None
            tt["trailing_floor_r"] = None
            tt["trailing_stop_price"] = None
        clean_open.append(tt)
    out["open_trades"] = clean_open
    return out


@app.get("/api/me/deriv/trades")
async def get_my_deriv_trades(
    request: Request,
    refresh: bool = False,
    view_mode: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    user = _get_current_user(request)
    if user is None and AUTH_STORE.has_owner():
        raise HTTPException(status_code=401, detail="Please sign in to continue.")
    if user is None or user["role"] == "owner":
        eff_mode = (view_mode or STATE.trading_account_mode or "demo").lower()
        if eff_mode not in ("demo", "real"):
            eff_mode = "demo"
        return await get_deriv_demo_trades(refresh=refresh, view_mode=eff_mode, limit=min(500, max(20, limit)))
    creds = AUTH_STORE.get_user_broker_credentials(user["id"])
    if not creds:
        raw_p = _practice_mark_and_protect_wallet(user["id"], default_rr=float(user.get("target_rr") or 2.0))
        return _sanitize_trades_for_user(raw_p, user)
    f_exec = _get_friend_executor(
        user["id"], creds["deriv_pat"], creds["deriv_app_id"], account_mode=creds["account_mode"]
    )
    try:
        ttl = 60.0 if refresh else 120.0
        data = await f_exec.get_demo_trades(limit=min(500, max(200, limit)), portfolio_ttl=ttl, profit_table_ttl=ttl)
        f_rr = round(max(1.5, min(4.0, float(user.get("target_rr") or 2.0))), 2)
        data["open_trades"] = _enrich_open_trades_with_trailing(data.get("open_trades", []), default_rr=f_rr)
        sym_tw = (LEARNER.dna_tweaks or {}).get("symbol_tweaks", {})
        data["closed_trades"] = LEARNER.dna_recorder.enrich_closed_trades(data.get("closed_trades", []), sym_tw)
        return _sanitize_trades_for_user(data, user)
    except Exception as exc:
        return {"account_id": None, "open_trades": [], "closed_trades": [], "error": str(exc)}


@app.get("/api/health")
def health() -> dict[str, Any]:
    cfg = load_config(PROJECT_ROOT / "config" / "default_strategy.yaml")
    cached = [
        sym
        for sym in cfg.symbols
        if cache_path(sym, "M5", PROJECT_ROOT / DEFAULT_CACHE_DIR).exists()
    ]
    return {
        "status": "ok",
        "db_backend": "postgres" if AUTH_STORE.is_postgres else "sqlite",
        "has_owner": AUTH_STORE.has_owner(),
        "deriv_ws_url": cfg.deriv.ws_url,
        "cached_symbols": cached,
        "emergency_stop": STATE.emergency_stop,
        "execution_mode": STATE.execution_mode,
        "utc": datetime.now(tz=timezone.utc).isoformat(),
    }


_DERIV_ACC_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_DERIV_REAL_ACC_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}


@app.get("/api/deriv/account")
def get_deriv_demo_account_endpoint(
    request: Request, refresh: bool = False, view_mode: str | None = None
) -> dict[str, Any]:
    _require_owner(request)
    return get_deriv_demo_account(refresh=refresh, view_mode=view_mode)


def get_deriv_demo_account(refresh: bool = False, view_mode: str | None = None) -> dict[str, Any]:
    """Internal owner Deriv account fetch (supports independent Demo & Real views!)."""
    import time

    eff_mode = (view_mode or STATE.trading_account_mode or "demo").lower()
    is_real = eff_mode == "real"
    cache = _DERIV_REAL_ACC_CACHE if is_real else _DERIV_ACC_CACHE
    now = time.time()
    if not refresh and cache["data"] is not None and (now - cache["ts"]) < 30.0:
        return cache["data"]

    client = _get_owner_deriv_client()
    if not client.is_configured:
        return {"connected": False, "reason": "DERIV_PAT / DERIV_APP_ID not configured in .env"}
    try:
        data = client.get_active_account(account_mode=eff_mode, allow_real=is_real)
        cache["ts"] = now
        cache["data"] = data
        return data
    except Exception as exc:
        return {"connected": False, "reason": str(exc)}


_DERIV_TRADES_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_DERIV_REAL_TRADES_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}


class ScalpToggleRequest(BaseModel):
    enabled: bool
    fx_scalping_enabled: bool | None = None
    news_scalping_enabled: bool | None = None
    enable_invalidation_cut: bool | None = None
    scalp_real_enabled: bool | None = None
    scalp_real_early_trail: bool | None = None
    scalp_real_stake_usd: float | None = None
    scalp_real_symbols: list[str] | None = None


@app.get("/api/scalp/status")
def get_scalp_status(request: Request) -> dict[str, Any]:
    """Owner-only live status for the isolated Demo Scalp Lab + Instrument Strength Board + FX News Calendar."""
    _require_owner(request)
    _sync_scalp_breaker_from_state()
    NEWS_SHIELD.refresh_if_stale(force=False)
    now_ts = time.time()
    strength_board: list[dict[str, Any]] = []
    board_syms = list(STATE.scalp_symbols)
    for fs in SCALP_FX_SYMBOLS:
        if fs not in board_syms:
            board_syms.append(fs)
    for sym in board_syms:
        sc = SCANNERS.get(sym)
        if sc is not None:
            snap = sc.get_strength_snapshot()
            h4_b = sc._ctx_h4_dir()
            ind_sum = sc.get_indicator_summary()
            snap["h4_bias"] = h4_b
            snap["indicator_verdict"] = ind_sum.get("verdict", "NEUTRAL")
            sig_dir = str(snap.get("direction") or "NEUTRAL").upper()
            if sig_dir in ("LONG", "SHORT"):
                gate = sc.evaluate_indicator_confluence(
                    sig_dir,
                    ignore_mean_reversion_bypass=True,
                    allow_h4_neutral=True,
                    rsi_overbought=75.0,
                    rsi_oversold=25.0,
                )
                snap["htf_gate_ok"] = bool(gate.get("allow_trade"))
                snap["htf_gate_reason"] = gate.get("block_reason")
            else:
                snap["htf_gate_ok"] = False
                snap["htf_gate_reason"] = None
        else:
            snap = {
                "symbol": sym,
                "score": 0,
                "regime": "OFFLINE",
                "direction": "NEUTRAL",
                "h4_bias": "NEUTRAL",
                "h1_bias": "NEUTRAL",
                "indicator_verdict": "LOADING",
                "htf_gate_ok": False,
                "htf_gate_reason": None,
                "m15_adx": None,
                "m15_rsi": None,
                "m5_rsi": None,
                "m5_atr": None,
                "atr_expansion_ratio": None,
                "spread_to_atr_pct": None,
                "scalp_ready": False,
                "reason": "Scanner not active",
            }
        snap["name"] = friendly_symbol(sym)
        strength_board.append(snap)

    cached_open = (_DERIV_TRADES_CACHE.get("data") or {}).get("open_trades", [])
    open_scalps = [
        t
        for t in cached_open
        if t.get("contract_id") is not None and int(t["contract_id"]) in SCALP_CONTRACT_IDS
    ]
    return {
        "enabled": bool(STATE.scalping_enabled),
        "fx_scalping_enabled": bool(STATE.fx_scalping_enabled),
        "fx_scalp_symbols": list(SCALP_FX_SYMBOLS),
        "news_scalping_enabled": bool(STATE.news_scalping_enabled),
        "news_scalp_symbols": list(FUNDAMENTAL_SCALP_SYMBOLS),
        "upcoming_news": NEWS_SHIELD.get_calendar_summary(now_epoch=int(now_ts), limit=30),
        "demo_only_locked": not bool(STATE.scalp_real_enabled),
        "scalp_real_enabled": bool(STATE.scalp_real_enabled),
        "scalp_real_early_trail": bool(STATE.scalp_real_early_trail),
        "scalp_real_symbols": list(REAL_SCALP_BREAKER.cfg.symbols),
        "scalp_real_stake_usd": float(STATE.scalp_real_stake_usd),
        "scalp_real_circuit_breaker": REAL_SCALP_BREAKER.status_dict(now_ts),
        "day_trading_isolated": True,
        "enable_invalidation_cut": bool(STATE.scalp_invalidation_cut),
        "symbols": list(STATE.scalp_symbols),
        "timeframe": "M5 (M15 Strength + H1 Bias)",
        "risk_per_trade_pct": SCALP_BREAKER.cfg.risk_per_trade_pct,
        "tp_r": SCALP_BREAKER.cfg.tp_r,
        "max_open_per_symbol": SCALP_BREAKER.cfg.max_open_per_symbol,
        "max_total_open": SCALP_BREAKER.cfg.max_total_open,
        "open_scalp_count": len(open_scalps),
        "open_scalps": open_scalps,
        "circuit_breaker": SCALP_BREAKER.status_dict(now_ts),
        "scalp_scorecard": LEARNER.dna_recorder.compute_mode_scorecard("scalp"),
        "day_scorecard": LEARNER.dna_recorder.compute_mode_scorecard("day"),
        "scalp_leaderboard": _build_scalp_leaderboard(),
        "scalp_learning": SCALP_LEARNER.summary(),
        "fx_currency_strength": compute_fx_currency_strength(SCANNERS),
        "strength_board": strength_board,
    }


class ScalpUnpauseRequest(BaseModel):
    symbol: str


@app.post("/api/scalp/learning/unpause")
def unpause_scalp_symbol(req: ScalpUnpauseRequest, request: Request) -> dict[str, Any]:
    """Allow owner to manually unpause an auto-paused scalp symbol."""
    _require_owner(request)
    SCALP_LEARNER.unpause_symbol(req.symbol)
    _hot_apply_scalp_learned_rules()
    return {"ok": True, "symbol": req.symbol, "scalp_learning": SCALP_LEARNER.summary()}


@app.post("/api/scalp/toggle")
def toggle_scalp_mode(req: ScalpToggleRequest, request: Request) -> dict[str, Any]:
    """Toggle isolated Scalp Lab (Demo, FX News & Option B Real-Money Pilot) without affecting Day Trading."""
    _require_owner(request)
    STATE.scalping_enabled = bool(req.enabled)
    if req.fx_scalping_enabled is not None:
        STATE.fx_scalping_enabled = bool(req.fx_scalping_enabled)
    if req.news_scalping_enabled is not None:
        STATE.news_scalping_enabled = bool(req.news_scalping_enabled)
    if req.enable_invalidation_cut is not None:
        STATE.scalp_invalidation_cut = bool(req.enable_invalidation_cut)
    if req.scalp_real_enabled is not None:
        STATE.scalp_real_enabled = bool(req.scalp_real_enabled)
    if req.scalp_real_early_trail is not None:
        STATE.scalp_real_early_trail = bool(req.scalp_real_early_trail)
    if req.scalp_real_stake_usd is not None:
        STATE.scalp_real_stake_usd = round(max(1.0, min(5.0, float(req.scalp_real_stake_usd))), 2)
    if req.scalp_real_symbols is not None:
        allowed_pool = set(STATE.scalp_symbols) | set(SCALP_FX_SYMBOLS)
        valid = [str(s) for s in req.scalp_real_symbols if str(s) in allowed_pool]
        if valid:
            STATE.scalp_real_symbols = valid
    _sync_scalp_breaker_from_state()
    STATE.save_vault()
    logger.info(
        "Owner toggled Scalp Lab: synthetics=%s, fx_tech=%s, news_fx=%s, real_pilot=%s ($%.2f on %s)",
        STATE.scalping_enabled,
        STATE.fx_scalping_enabled,
        STATE.news_scalping_enabled,
        STATE.scalp_real_enabled,
        STATE.scalp_real_stake_usd,
        STATE.scalp_real_symbols,
    )
    return {
        "ok": True,
        "enabled": STATE.scalping_enabled,
        "fx_scalping_enabled": STATE.fx_scalping_enabled,
        "news_scalping_enabled": STATE.news_scalping_enabled,
        "enable_invalidation_cut": STATE.scalp_invalidation_cut,
        "scalp_real_enabled": STATE.scalp_real_enabled,
        "scalp_real_early_trail": STATE.scalp_real_early_trail,
        "scalp_real_stake_usd": STATE.scalp_real_stake_usd,
        "scalp_real_symbols": list(REAL_SCALP_BREAKER.cfg.symbols),
        "day_trading_affected": False,
        "message": "Scalp Lab settings updated — Day Trading unaffected.",
    }


@app.get("/api/deriv/trades")
async def get_deriv_demo_trades_endpoint(
    request: Request, refresh: bool = False, view_mode: str | None = None, limit: int = 100
) -> dict[str, Any]:
    _require_owner(request)
    return await get_deriv_demo_trades(refresh=refresh, view_mode=view_mode, limit=limit)


async def get_deriv_demo_trades(
    refresh: bool = False, view_mode: str | None = None, limit: int = 100
) -> dict[str, Any]:
    """Internal owner Deriv trades fetch (supports independent Demo & Real views + full 3-month history!)."""
    import time

    eff_mode = (view_mode or STATE.trading_account_mode or "demo").lower()
    is_real = eff_mode == "real"
    cache = _DERIV_REAL_TRADES_CACHE if is_real else _DERIV_TRADES_CACHE
    acc_cache = _DERIV_REAL_ACC_CACHE if is_real else _DERIV_ACC_CACHE
    bal_for_trail = float((acc_cache.get("data") or {}).get("balance") or (10.0 if is_real else 1000.0))
    now = time.time()
    sym_tw = (LEARNER.dna_tweaks or {}).get("symbol_tweaks", {})
    if not refresh and cache["data"] is not None and (now - cache["ts"]) < 15.0:
        cached = dict(cache["data"])
        cached["open_trades"] = _enrich_open_trades_with_trailing(cached.get("open_trades", []), balance=bal_for_trail)
        cached["closed_trades"] = LEARNER.dna_recorder.enrich_closed_trades(
            cached.get("closed_trades", []),
            sym_tw,
            scalp_contract_ids=SCALP_CONTRACT_IDS,
            real_scalp_contract_ids=REAL_SCALP_CONTRACT_IDS,
        )
        cached["view_mode"] = eff_mode
        return cached

    try:
        ttl = 60.0 if refresh else 120.0
        leg_exec = REAL_EXECUTOR if is_real else EXECUTOR
        leg_exec.client = _get_owner_deriv_client()
        leg_exec.set_account_mode(eff_mode, allow_real=is_real)
        data = await leg_exec.get_demo_trades(
            limit=min(500, max(25, int(limit))),
            portfolio_ttl=ttl,
            profit_table_ttl=ttl,
            force_portfolio=refresh,
            force_profit_table=refresh,
        )
        closed_raw = data.get("closed_trades", [])
        if not is_real:
            sync_closed_demo_trades(closed_raw)
            if LEARNER.dna_recorder.finalize_closed_trades(closed_raw) > 0:
                LEARNER.refresh_dna_tweaks()
                sym_tw = (LEARNER.dna_tweaks or {}).get("symbol_tweaks", {})
        data["open_trades"] = _enrich_open_trades_with_trailing(data.get("open_trades", []), balance=bal_for_trail)
        data["closed_trades"] = LEARNER.dna_recorder.enrich_closed_trades(
            closed_raw,
            sym_tw,
            scalp_contract_ids=SCALP_CONTRACT_IDS,
            real_scalp_contract_ids=REAL_SCALP_CONTRACT_IDS,
        )
        data["view_mode"] = eff_mode
        cache["ts"] = now
        cache["data"] = data
        return data
    except Exception as exc:
        if cache["data"] is not None:
            cached = dict(cache["data"])
            cached["open_trades"] = _enrich_open_trades_with_trailing(cached.get("open_trades", []), balance=bal_for_trail)
            cached["closed_trades"] = LEARNER.dna_recorder.enrich_closed_trades(
                cached.get("closed_trades", []),
                sym_tw,
                scalp_contract_ids=SCALP_CONTRACT_IDS,
                real_scalp_contract_ids=REAL_SCALP_CONTRACT_IDS,
            )
            cached["stale"] = True
            cached["view_mode"] = eff_mode
            return cached
        return {"account_id": None, "open_trades": [], "closed_trades": [], "error": str(exc), "view_mode": eff_mode}


@app.get("/api/trades/{contract_id}/diagnosis")
def get_trade_diagnosis(contract_id: str, request: Request) -> dict[str, Any]:
    _require_owner(request)
    sym_tw = (LEARNER.dna_tweaks or {}).get("symbol_tweaks", {})
    closed_match = None
    cached = _DERIV_TRADES_CACHE.get("data") or {}
    for t in cached.get("closed_trades", []):
        if str(t.get("contract_id", "")) == str(contract_id):
            closed_match = t
            break
    return {
        "contract_id": str(contract_id),
        "diagnosis": LEARNER.dna_recorder.get_diagnosis(contract_id, closed_trade=closed_match, symbol_tweaks=sym_tw),
    }


def _start_manual_close_post_exit_watch(cid_int: int, sold_for: Any = None) -> None:
    """Start 4-hour post-exit shadow tracking for a manually closed owner position using cached snapshot."""
    cached_open = (_DERIV_TRADES_CACHE.get("data") or {}).get("open_trades", [])
    snap = next((t for t in cached_open if t.get("contract_id") is not None and int(t["contract_id"]) == cid_int), None)
    if not snap:
        return
    sym = str(snap.get("symbol") or "")
    direction = "LONG" if str(snap.get("contract_type", "")).upper() == "MULTUP" else "SHORT"
    stake = float(snap.get("buy_price", 0.0) or 0.0)
    if sold_for is not None and stake > 0.0:
        locked_pnl = round(float(sold_for) - stake, 2)
    else:
        locked_pnl = float(snap.get("profit", 0.0) or 0.0)
    exit_spot = snap.get("current_spot")
    if exit_spot is None and sym in SCANNERS:
        exit_spot = SCANNERS[sym].status.last_price
    LEARNER.dna_recorder.start_post_exit_watch(
        cid_int,
        symbol=sym,
        direction=direction,
        exit_kind="MANUAL_CLOSE",
        entry_spot=snap.get("entry_spot"),
        exit_spot=exit_spot,
        orig_sl_price=snap.get("stop_loss_price"),
        orig_tp_price=snap.get("take_profit_price"),
        locked_pnl_usd=locked_pnl,
    )


@app.post("/api/deriv/trades/close-all")
async def close_all_deriv_demo_trades(request: Request) -> dict[str, Any]:
    _require_owner(request)
    view_mode = str(request.query_params.get("view_mode") or "").lower()
    try:
        demo_res: dict[str, Any] = {"closed_count": 0, "closed": [], "errors": []}
        real_res: dict[str, Any] = {"closed_count": 0, "closed": [], "errors": []}
        if view_mode != "real":
            demo_res = await EXECUTOR.close_all_demo_contracts()
            closed_map = {
                int(c["contract_id"]): c.get("sold_for")
                for c in demo_res.get("closed", [])
                if c.get("contract_id") is not None
            }
            closed_ids = set(closed_map.keys())
            for cid_int, sold_for in closed_map.items():
                _start_manual_close_post_exit_watch(cid_int, sold_for=sold_for)
                _PROFIT_LOCK_PEAKS.pop(cid_int, None)
                _mark_closed_contract_notified(cid_int, kind="manual_close_all")
            if _DERIV_TRADES_CACHE.get("data") is not None:
                _DERIV_TRADES_CACHE["data"]["open_trades"] = [
                    t for t in _DERIV_TRADES_CACHE["data"].get("open_trades", [])
                    if t.get("contract_id") is None or int(t["contract_id"]) not in closed_ids
                ]
            _DERIV_TRADES_CACHE["ts"] = 0.0
            _DERIV_ACC_CACHE["ts"] = 0.0
        if view_mode == "real" or STATE.trading_account_mode == "real" or STATE.scalp_real_enabled or _PREV_OPEN_REAL_CIDS:
            try:
                REAL_EXECUTOR.client = _get_owner_deriv_client()
                REAL_EXECUTOR.set_account_mode("real", allow_real=True)
                real_res = await REAL_EXECUTOR.close_all_demo_contracts()
                r_closed_ids = {
                    int(c["contract_id"]) for c in real_res.get("closed", []) if c.get("contract_id") is not None
                }
                for rcid in r_closed_ids:
                    _PROFIT_LOCK_PEAKS.pop(rcid, None)
                    _mark_closed_contract_notified(rcid, kind="manual_close_all")
                if _DERIV_REAL_TRADES_CACHE.get("data") is not None:
                    _DERIV_REAL_TRADES_CACHE["data"]["open_trades"] = [
                        t for t in _DERIV_REAL_TRADES_CACHE["data"].get("open_trades", [])
                        if t.get("contract_id") is None or int(t["contract_id"]) not in r_closed_ids
                    ]
                _DERIV_REAL_TRADES_CACHE["ts"] = 0.0
                _DERIV_REAL_ACC_CACHE["ts"] = 0.0
            except Exception as real_exc:
                real_res["errors"].append(str(real_exc))
        return {
            "closed_count": int(demo_res.get("closed_count", 0)) + int(real_res.get("closed_count", 0)),
            "closed": list(demo_res.get("closed", [])) + list(real_res.get("closed", [])),
            "errors": list(demo_res.get("errors", [])) + list(real_res.get("errors", [])),
        }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/deriv/trades/{contract_id}/close")
async def close_deriv_demo_trade(contract_id: int, request: Request) -> dict[str, Any]:
    user = _get_current_user(request)
    if user is not None and user["role"] == "friend":
        creds = AUTH_STORE.get_user_broker_credentials(user["id"])
        if not creds:
            sold = _practice_close_trade(user["id"], contract_id)
            return {"closed": True, "sell": sold}
        f_exec = _get_friend_executor(
            user["id"], creds["deriv_pat"], creds["deriv_app_id"], account_mode=creds["account_mode"]
        )
        try:
            res = await f_exec.close_demo_contract(contract_id)
            _PROFIT_LOCK_PEAKS.pop(int(contract_id), None)
            return {"closed": True, "sell": res}
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    _require_owner(request)
    cid_int = int(contract_id)
    real_open_cids = {
        int(t["contract_id"])
        for t in (_DERIV_REAL_TRADES_CACHE.get("data") or {}).get("open_trades", [])
        if t.get("contract_id") is not None
    }
    prefer_real = (
        str(request.query_params.get("view_mode") or "").lower() == "real"
        or cid_int in real_open_cids
        or cid_int in REAL_SCALP_CONTRACT_IDS
    )
    closed_on_real = False
    try:
        if prefer_real:
            REAL_EXECUTOR.client = _get_owner_deriv_client()
            REAL_EXECUTOR.set_account_mode("real", allow_real=True)
            try:
                res = await REAL_EXECUTOR.close_demo_contract(cid_int)
                closed_on_real = True
            except Exception as real_exc:
                if "not found" in str(real_exc).lower():
                    res = await EXECUTOR.close_demo_contract(cid_int)
                else:
                    raise
        else:
            try:
                res = await EXECUTOR.close_demo_contract(cid_int)
            except Exception as demo_exc:
                if "not found" in str(demo_exc).lower():
                    REAL_EXECUTOR.client = _get_owner_deriv_client()
                    REAL_EXECUTOR.set_account_mode("real", allow_real=True)
                    res = await REAL_EXECUTOR.close_demo_contract(cid_int)
                    closed_on_real = True
                else:
                    raise
        if not closed_on_real:
            _start_manual_close_post_exit_watch(cid_int, sold_for=res.get("sold_for"))
        _PROFIT_LOCK_PEAKS.pop(cid_int, None)
        _mark_closed_contract_notified(cid_int, kind="manual_close")
        # Immediately evict closed contract from cached open_trades so UI never flickers stale rows
        target_trades_cache = _DERIV_REAL_TRADES_CACHE if closed_on_real else _DERIV_TRADES_CACHE
        target_acc_cache = _DERIV_REAL_ACC_CACHE if closed_on_real else _DERIV_ACC_CACHE
        if target_trades_cache.get("data") is not None:
            target_trades_cache["data"]["open_trades"] = [
                t for t in target_trades_cache["data"].get("open_trades", [])
                if t.get("contract_id") is None or int(t["contract_id"]) != cid_int
            ]
        if target_acc_cache.get("data") is not None and res.get("balance_after") is not None:
            try:
                target_acc_cache["data"]["balance"] = float(res["balance_after"])
            except Exception:
                pass
        _DERIV_TRADES_CACHE["ts"] = 0.0
        _DERIV_ACC_CACHE["ts"] = 0.0
        return {"closed": True, "sell": res}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/state")
def get_state(request: Request = None) -> dict[str, Any]:
    cfg = load_config(PROJECT_ROOT / "config" / "default_strategy.yaml")
    user = _get_current_user(request)
    has_owner = AUTH_STORE.has_owner()
    if has_owner and user is None:
        return {
            "emergency_stop": False,
            "execution_mode": "Demo Autonomous",
            "trading_account_mode": "demo",
            "profit_lock_active": True,
            "open_signup": AUTH_STORE.is_open_signup(),
            "deriv_signup_url": AUTH_STORE.get_deriv_signup_url(),
            "pro_offer": AUTH_STORE.get_pro_offer(user=user),
            "members": [],
            "invite_codes": [],
            "current_user": None,
        }
    is_owner = (not has_owner) or (user is not None and user["role"] == "owner")
    owner_g = _LIVE_GUARDIANS.get("owner")
    owner_risk, owner_mode, owner_usd, owner_rr = _get_owner_risk_prefs()
    owner_acc = _DERIV_ACC_CACHE.get("data") or {}
    owner_bal = float(owner_acc.get("balance", 0.0) or 0.0)
    active_user_shield = compute_auto_risk_shield(
        balance=float(user.get("deriv_balance") or 0.0) if (user and user.get("role") != "owner") else owner_bal,
        risk_pct=float(user.get("risk_pct", 0.5)) if (user and user.get("role") != "owner") else owner_risk,
        risk_mode=str(user.get("risk_mode") or "pct") if (user and user.get("role") != "owner") else owner_mode,
        risk_usd=float(user.get("risk_usd") or 0.0) if (user and user.get("role") != "owner") else owner_usd,
        role=str(user.get("role") or "owner") if user else "owner",
        target_rr=float(user.get("target_rr") or 2.0) if (user and user.get("role") != "owner") else owner_rr,
    )
    scaled_risk = asdict(
        replace(
            cfg.risk,
            risk_per_trade_pct=active_user_shield["effective_risk_pct"],
            daily_loss_lock_pct=active_user_shield["daily_loss_lock_pct"],
            max_drawdown_kill_pct=active_user_shield["max_drawdown_kill_pct"],
            max_total_open_trades=active_user_shield["max_open_trades"],
        )
    )
    # Check active user's guardian(s) for daily loss lock & kill-switch status
    if is_owner:
        active_gs = [g for g in (_LIVE_GUARDIANS.get("owner"), _LIVE_GUARDIANS.get("owner:real")) if g is not None]
    else:
        uid = str((user or {}).get("id", ""))
        active_gs = [g for g in (_LIVE_GUARDIANS.get(f"friend:{uid}"), _LIVE_GUARDIANS.get(f"practice:{uid}")) if g is not None]
    max_daily_loss = max((round(g.current_daily_loss_pct, 2) for g in active_gs), default=0.0)
    max_dd = max((round(g.current_drawdown_pct, 2) for g in active_gs), default=0.0)
    any_daily_locked = any(g.daily_locked for g in active_gs)
    any_dd_killed = any(g.max_dd_killed for g in active_gs)

    return {
        "emergency_stop": STATE.emergency_stop,
        "execution_mode": STATE.execution_mode,
        "trading_account_mode": STATE.trading_account_mode,
        "owner_risk_pct": owner_risk,
        "profit_lock_active": True,
        "risk_config": scaled_risk,
        "risk_shield": active_user_shield,
        "live_risk": {
            "daily_loss_pct": max_daily_loss,
            "drawdown_pct": max_dd,
            "daily_locked": any_daily_locked,
            "max_dd_killed": any_dd_killed,
        },
        "news_shield": {
            "active": True,
            "window_minutes": 30,
            "upcoming_high_impact": NEWS_SHIELD.get_upcoming_summary(limit=5),
        },
        "pending_signal": STATE.pending_signal,
        "open_signup": AUTH_STORE.is_open_signup(),
        "deriv_signup_url": AUTH_STORE.get_deriv_signup_url(),
        "pro_offer": AUTH_STORE.get_pro_offer(),
        "members": AUTH_STORE.list_users(role="friend") if is_owner else [],
        "invite_codes": AUTH_STORE.list_invites(limit=20) if is_owner else [],
        "current_user": user,
    }


@app.post("/api/me/risk/reset-kill-switch")
def reset_my_kill_switch(request: Request) -> dict[str, Any]:
    """Reset a triggered Max Drawdown Kill-Switch so the signed-in user can resume trading."""
    user = _require_user(request)
    uid = str(user.get("id", ""))
    cleared: list[str] = []
    if user.get("role") == "owner":
        for k in ("owner", "owner:real"):
            if _LIVE_GUARDIANS.pop(k, None) is not None:
                cleared.append(k)
    else:
        for k in (f"friend:{uid}", f"practice:{uid}"):
            if _LIVE_GUARDIANS.pop(k, None) is not None:
                cleared.append(k)
    return {
        "ok": True,
        "cleared": cleared,
        "message": "Kill-Switch reset. Peak balance recalibrated and trading resumed.",
    }


class ProtectionStyleRequest(BaseModel):
    default: str | None = Field(default=None, description="strict | balanced | patient")
    overrides: dict[str, str] | None = Field(default=None, description="Map of symbol -> strict|balanced|patient|default")


@app.get("/api/owner/protection-style")
def get_owner_protection_style(request: Request) -> dict[str, Any]:
    """Return Owner's global Protection Style, per-market overrides, and Trade DNA per-market suggestions."""
    _require_owner(request)
    cfg = _get_protection_style_config()
    post_exit = LEARNER.dna_recorder.compute_post_exit_summary()
    by_sym = post_exit.get("by_symbol") or {}
    markets = []
    for sym in LIVE_SYMBOL_PROFILES.keys():
        pe = by_sym.get(sym) or {}
        markets.append(
            {
                "symbol": sym,
                "name": friendly_symbol(sym),
                "effective_style": _protection_style_for_symbol(sym),
                "override": cfg["overrides"].get(sym),
                "good_saves": int(pe.get("good_saves", 0) or 0),
                "closed_too_early": int(pe.get("closed_too_early", 0) or 0),
                "suggested_style": pe.get("suggested_style"),
                "suggestion_reason": str(pe.get("reason") or ""),
            }
        )
    return {
        "default": cfg["default"],
        "overrides": cfg["overrides"],
        "markets": markets,
        "global_recommendation": post_exit.get("recommendation", ""),
    }


@app.post("/api/owner/protection-style")
def set_owner_protection_style(req: ProtectionStyleRequest, request: Request) -> dict[str, Any]:
    """Persist Owner's global Protection Style (strict/balanced/patient) and per-market overrides."""
    _require_owner(request)
    cur = _get_protection_style_config()
    new_default = cur["default"]
    if req.default is not None:
        d = str(req.default).strip().lower()
        if d not in VALID_PROTECTION_STYLES:
            raise HTTPException(status_code=400, detail="Protection style must be strict, balanced, or patient.")
        new_default = d
    new_overrides = dict(cur["overrides"])
    if req.overrides is not None:
        for sym_k, st_v in req.overrides.items():
            sym_clean = str(sym_k).strip()
            sv = str(st_v or "").strip().lower()
            if not sym_clean:
                continue
            if sv in ("", "default", "auto", "none"):
                new_overrides.pop(sym_clean, None)
            elif sv in VALID_PROTECTION_STYLES:
                new_overrides[sym_clean] = sv
            else:
                raise HTTPException(status_code=400, detail=f"Invalid style '{st_v}' for {sym_clean}.")
    saved = _save_protection_style_config(new_default, new_overrides)
    return {"ok": True, **saved}


@app.post("/api/trading/account-mode")
async def switch_trading_account_mode(req: TradingAccountModeRequest, request: Request) -> dict[str, Any]:
    """Gated Owner switch between Practice (Demo) and Real Money Deriv account."""
    _require_owner(request)
    want = req.mode.lower()
    if want == "real" and not req.confirm_real:
        raise HTTPException(
            status_code=400,
            detail="Explicit confirmation (confirm_real=true) is required to enable Real Money trading.",
        )
    client = _get_owner_deriv_client()
    try:
        acc = await asyncio.to_thread(client.get_active_account, want, want == "real")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not verify {want.upper()} Deriv account: {exc}") from exc

    STATE.trading_account_mode = want
    try:
        AUTH_STORE.set_setting("owner_trading_account_mode", want)
    except Exception as exc:
        logger.warning("Could not persist owner_trading_account_mode=%s: %s", want, exc)
    # Keep EXECUTOR dedicated to Demo Lab and REAL_EXECUTOR dedicated to Real Money (True Dual-Run!)
    if want == "real":
        await REAL_EXECUTOR.close()
        REAL_EXECUTOR.client = client
        REAL_EXECUTOR.set_account_mode("real", allow_real=True)
        _LIVE_GUARDIANS.pop("owner:real", None)
        _DERIV_REAL_ACC_CACHE["ts"] = 0.0
        _DERIV_REAL_TRADES_CACHE["ts"] = 0.0
    else:
        await EXECUTOR.close()
        EXECUTOR.client = client
        EXECUTOR.set_account_mode("demo", allow_real=False)
        _LIVE_GUARDIANS.pop("owner", None)
        _DERIV_ACC_CACHE["ts"] = 0.0
        _DERIV_TRADES_CACHE["ts"] = 0.0
    return {"trading_account_mode": STATE.trading_account_mode, "account": acc}


@app.post("/api/risk/emergency-stop")
def toggle_emergency_stop(req: EmergencyToggleRequest, request: Request) -> dict[str, Any]:
    _require_owner(request)
    STATE.emergency_stop = req.active
    return {"emergency_stop": STATE.emergency_stop}


@app.post("/api/mode")
def set_mode(req: ModeSwitchRequest, request: Request) -> dict[str, Any]:
    _require_owner(request)
    STATE.execution_mode = req.mode
    return {"execution_mode": STATE.execution_mode}


def _is_symbol_in_live_cold_streak(
    symbol: str,
    now_ep: int | None = None,
    cooldown_sec: int = 6 * 3600,
) -> tuple[bool, str | None]:
    """Cool down any symbol for 6h after 3 consecutive closed live losses so bleeding markets pause automatically."""
    recs = [
        r for r in LEARNER.dna_recorder.records.values()
        if r.get("closed")
        and str(r.get("symbol", "")) == symbol
        and str(r.get("trade_mode", "day")).lower() != "scalp"
    ]
    if len(recs) < 3:
        return (False, None)
    recs.sort(key=lambda r: float(r.get("closed_epoch") or r.get("closed_at") or r.get("entry_epoch") or 0.0))
    last3 = recs[-3:]
    if not all(float(r.get("pnl_usd", 0.0) or 0.0) <= 0.0 for r in last3):
        return (False, None)
    last_ep = int(float(last3[-1].get("closed_epoch") or last3[-1].get("closed_at") or last3[-1].get("entry_epoch") or 0.0))
    now_v = int(now_ep if now_ep is not None else time.time())
    if last_ep > 0 and (now_v - last_ep) < cooldown_sec:
        rem_min = max(1, int((cooldown_sec - (now_v - last_ep)) // 60))
        return (True, f"LIVE_COLD_STREAK_COOLDOWN (3 consecutive losses · resumes in {rem_min // 60}h {rem_min % 60}m)")
    return (False, None)


def _is_symbol_paused(symbol: str) -> tuple[bool, str | None]:
    """Return (paused, reason) with smart AutoLearner auto-reactivation (Option A).

    - Markets paused by baseline 6m backtest (e.g. EURJPY/GBPJPY) stay hidden & non-trading
      until a fresh 6-hour AI Learner cycle proves a profitable strategy clearing strict gates
      (active=True, OOS PF >= 1.25, OOS trades >= 8, OOS WR >= 42%).
    - Any market auto-paused by AI Learner stays hidden & non-trading until AI Learner promotes it again.
    """
    prof = LEARNER.profiles.get(symbol)
    cfg_entry = LIVE_SYMBOL_PROFILES.get(symbol, {})
    if cfg_entry.get("auto_trade_paused"):
        since_ep = int(cfg_entry.get("paused_since_epoch") or 0)
        if prof is not None and prof.get("active") is True:
            upd_ep = int(prof.get("updated_epoch") or 0)
            oos_pf = float(prof.get("oos_pf") or 0.0)
            oos_trades = int(prof.get("oos_trades") or 0)
            oos_wr = float(prof.get("oos_wr") or 0.0)
            if upd_ep > since_ep and oos_pf >= 1.25 and oos_trades >= 8 and oos_wr >= 42.0:
                return (False, None)
        return (True, "Paused by 6m backtest (re-tested every 6h)")
    if prof is not None and not prof.get("active", True):
        return (True, "Auto-paused by AI Learner (re-tested every 6h)")
    return (False, None)


def _is_pro_real_only_user(user: dict[str, Any] | None) -> bool:
    """Return True when a signed-in Pro user is connected on a Real Money account.

    Pro Real-Money accounts only trade & view proven Real-Money A-List markets (Quotes & Charts).
    Owner accounts always retain full visibility across all active markets (Demo + Real).
    """
    if user is None:
        return False
    if user.get("role") == "owner":
        return False
    return bool(user.get("is_pro")) and str(user.get("account_mode", "demo")).strip().lower() == "real"


@app.get("/api/bootstrap")
async def get_fast_bootstrap(
    request: Request,
    symbol: str = "cryBTCUSD",
    timeframe: str = "M15",
    view_mode: str | None = None,
    limit: int = 60,
) -> dict[str, Any]:
    """Single-round-trip instant startup snapshot (<20ms from warm RAM caches; gzip-compressed).

    Replaces 7 sequential HTTP calls on Web & Android launch with ONE warm payload containing:
    auth/state, account summary, open+closed trades, all scanner quotes, active chart candles,
    pending signals, and (for Owner) Scalp Lab status.
    """
    user = _get_current_user(request)
    has_owner = AUTH_STORE.has_owner()
    if user is None and has_owner:
        return {"authenticated": False, "has_owner": True}

    is_owner = (user is None) or (user.get("role") == "owner")
    eff_mode = (view_mode or STATE.trading_account_mode or "demo").lower()
    if eff_mode not in ("demo", "real"):
        eff_mode = "demo"

    # 1. Warm Account + Trades (0ms from RAM cache when available; avoids blocking startup on Deriv RPC)
    account_data: dict[str, Any] = {"connected": False}
    open_trades: list[dict[str, Any]] = []
    closed_trades: list[dict[str, Any]] = []

    if is_owner:
        acc_cache = _DERIV_REAL_ACC_CACHE if eff_mode == "real" else _DERIV_ACC_CACHE
        tr_cache = _DERIV_REAL_TRADES_CACHE if eff_mode == "real" else _DERIV_TRADES_CACHE
        if acc_cache.get("data") is not None:
            account_data = dict(acc_cache["data"])
        else:
            account_data = dict(get_deriv_demo_account(refresh=False, view_mode=eff_mode))

        bal_for_trail = float(account_data.get("balance") or (10.0 if eff_mode == "real" else 1000.0))
        sym_tw = (LEARNER.dna_tweaks or {}).get("symbol_tweaks", {})
        if tr_cache.get("data") is not None:
            raw_open = tr_cache["data"].get("open_trades", []) or []
            raw_closed = (tr_cache["data"].get("closed_trades", []) or [])[: max(20, min(200, int(limit)))]
            open_trades = _enrich_open_trades_with_trailing(raw_open, balance=bal_for_trail)
            closed_trades = LEARNER.dna_recorder.enrich_closed_trades(raw_closed, sym_tw)
        else:
            tr_data = await get_deriv_demo_trades(refresh=False, view_mode=eff_mode, limit=max(20, min(100, int(limit))))
            open_trades = tr_data.get("open_trades", []) or []
            closed_trades = tr_data.get("closed_trades", []) or []
    else:
        try:
            account_data = get_my_deriv_account(request=request, refresh=False, view_mode=eff_mode)
        except Exception:
            account_data = {"connected": False}
        try:
            tr_data = await get_my_deriv_trades(request=request, refresh=False, view_mode=eff_mode, limit=max(20, min(100, int(limit))))
            open_trades = tr_data.get("open_trades", []) or []
            closed_trades = tr_data.get("closed_trades", []) or []
        except Exception:
            pass

    # 2. All Scanner Quotes (0ms RAM)
    live_snap = get_live_scanner_status(request=request, symbol=symbol)
    scanners_map = live_snap.get("scanners", {})

    # 3. Chart Candles for last active symbol/timeframe (0ms from DerivStreamHub RAM)
    candles_out: list[dict[str, Any]] = []
    if STREAM_HUB is not None:
        try:
            candles_out = STREAM_HUB.get_candles(symbol, timeframe.upper(), limit=180)
        except Exception:
            candles_out = []

    # 4. Pending Signals
    uid = user["id"] if user else "owner"
    pending_out = [
        dict(s) for s in (_USER_PENDING_SIGNALS.get(uid) or [])
    ]

    # 5. Owner Scalp Lab snapshot (0ms RAM)
    scalp_out: dict[str, Any] | None = None
    if is_owner:
        try:
            scalp_out = get_scalp_status(request)
        except Exception:
            scalp_out = None

    return {
        "authenticated": True,
        "has_owner": has_owner,
        "user": user,
        "emergency_stop": STATE.emergency_stop,
        "execution_mode": STATE.execution_mode,
        "trading_account_mode": STATE.trading_account_mode,
        "view_mode": eff_mode,
        "account": account_data,
        "open_trades": open_trades,
        "closed_trades": closed_trades,
        "scanners": scanners_map,
        "candles": candles_out,
        "pending_signals": pending_out,
        "scalp_status": scalp_out,
    }


@app.get("/api/live/status")
def get_live_scanner_status(request: Request, symbol: str = "R_25") -> dict[str, Any]:
    sc = SCANNERS.get(symbol) or next(iter(SCANNERS.values()), None)
    user = _get_current_user(request)
    is_owner_req = (not AUTH_STORE.has_owner()) or (user is not None and user.get("role") == "owner")
    pro_real_only = _is_pro_real_only_user(user)
    all_status: dict[str, Any] = {}
    active_syms: list[str] = []
    for sym, s in SCANNERS.items():
        paused_flag, pause_reason = _is_symbol_paused(sym)
        real_ok, _ = is_real_money_approved(sym)
        if pro_real_only and not real_ok:
            paused_flag = True
            pause_reason = "Real Money A-List only (Demo Proving Ground)"
        entry = asdict(s.status)
        entry["paused"] = paused_flag
        entry["pause_reason"] = pause_reason
        entry["real_money_approved"] = real_ok
        if not is_owner_req:
            entry["strategy"] = "ai_engine"
            entry["secondary_strategy"] = None
            entry["active_m15_pools"] = 0
        all_status[sym] = entry
        if not paused_flag:
            active_syms.append(sym)
    if pro_real_only and sc is not None and sc.symbol not in active_syms and active_syms:
        sc = SCANNERS.get(active_syms[0]) or sc
    if sc is None:
        return {
            "running": False,
            "warmed_up": False,
            "a_list_only": pro_real_only,
            "scanners": all_status,
            "live_trades": [],
        }
    cur_paused, cur_reason = _is_symbol_paused(sc.symbol)
    cur_real_ok, _ = is_real_money_approved(sc.symbol)
    if pro_real_only and not cur_real_ok:
        cur_paused = True
        cur_reason = "Real Money A-List only (Demo Proving Ground)"
    cur_entry = asdict(sc.status)
    if not is_owner_req:
        cur_entry["strategy"] = "ai_engine"
        cur_entry["secondary_strategy"] = None
        cur_entry["active_m15_pools"] = 0
    return {
        **cur_entry,
        "paused": cur_paused,
        "pause_reason": cur_reason,
        "real_money_approved": cur_real_ok,
        "a_list_only": pro_real_only,
        "active_symbols": active_syms,
        "scanners": all_status,
        "telegram_enabled": NOTIFIER.enabled,
        "live_trades": EXECUTOR.read_recent_logs(limit=15) if is_owner_req else [],
    }


@app.get("/api/live/analysis")
def get_live_analysis(request: Request, symbol: str = "R_25") -> dict[str, Any]:
    sc = SCANNERS.get(symbol) or next(iter(SCANNERS.values()), None)
    if sc is None:
        return {"warmed_up": False, "liquidity_pools": [], "analysis_log": []}
    snap = sc.get_analysis_snapshot()
    user = _get_current_user(request)
    is_owner_req = (not AUTH_STORE.has_owner()) or (user is not None and user.get("role") == "owner")
    if is_owner_req:
        merged_logs: list[dict[str, Any]] = []
        for sym, s in SCANNERS.items():
            for ev in s.analysis_log[:10]:
                merged_logs.append({**ev, "symbol": sym})
        merged_logs.sort(key=lambda x: x.get("time", ""), reverse=True)
        snap["analysis_log"] = merged_logs[:25]
    else:
        # Owner-only secret-sauce lock: hide proprietary strategy names, H4 zones, Trendlines, Est. SL/TP, and live indicators
        snap["strategy"] = "ai_engine"
        snap["secondary_strategy"] = None
        snap["liquidity_pools"] = []
        snap["trendlines"] = []
        snap["pending_sweep"] = None
        snap["indicators"] = None
        snap["m5_atr"] = None
        snap["h1_bias"] = "NEUTRAL"
        snap["h4_bias"] = "NEUTRAL"
        snap["analysis_log"] = []
    return snap


@app.post("/api/signal/action")
async def act_on_signal(req: SignalActionRequest, request: Request) -> dict[str, Any]:
    _require_owner(request)
    if STATE.pending_signal is None:
        raise HTTPException(status_code=404, detail="NO_ACTIVE_SIGNAL")
    if req.action == "APPROVE":
        if STATE.emergency_stop:
            raise HTTPException(status_code=409, detail="EMERGENCY_STOP_ACTIVE")
        sig = STATE.pending_signal
        sc = SCANNERS.get(str(sig["symbol"]))
        cur_px = sc.status.last_price if sc is not None else None
        ok_win, win_err = validate_pending_approval(sig, cur_px)
        if not ok_win:
            STATE.pending_signal["status"] = f"EXPIRED ({win_err})"
            raise HTTPException(status_code=409, detail=win_err)
        now_utc_hour = datetime.now(tz=timezone.utc).hour
        blocked, block_reason = LEARNER.should_block_signal(
            sig["symbol"], sig["direction"], now_utc_hour
        )
        if blocked:
            STATE.pending_signal["status"] = f"BLOCKED ({block_reason})"
            raise HTTPException(status_code=409, detail=block_reason)
        try:
            live_book = await EXECUTOR.get_demo_trades(limit=25, portfolio_ttl=30.0, profit_table_ttl=60.0)
            open_trades = live_book.get("open_trades", [])
            owner_risk_pct, owner_risk_mode, owner_risk_usd, owner_target_rr = _get_owner_risk_prefs()
            allow_real = STATE.trading_account_mode == "real"
            demo = _get_owner_deriv_client().get_active_account(
                account_mode=STATE.trading_account_mode, allow_real=allow_real
            )
            demo_bal = float(demo.get("balance", 0.0))
            owner_shield = compute_auto_risk_shield(
                balance=demo_bal,
                risk_pct=owner_risk_pct,
                risk_mode=owner_risk_mode,
                risk_usd=owner_risk_usd,
                role="owner",
                target_rr=owner_target_rr,
            )
            allowed, risk_reason, _ = _check_live_risk_guardian(
                "owner",
                demo_bal,
                open_trades,
                sig["symbol"],
                risk_pct=owner_risk_pct,
                risk_mode=owner_risk_mode,
                risk_usd=owner_risk_usd,
                role="owner",
            )
            if not allowed:
                STATE.pending_signal["status"] = f"BLOCKED ({risk_reason})"
                raise HTTPException(status_code=409, detail=risk_reason)

            risk_mult = LEARNER.risk_multiplier_for(sig["symbol"])
            risk_usd = round(max(1.0, owner_shield["risk_per_trade_usd"] * risk_mult), 2)
            tp_usd = round(risk_usd * float(owner_shield["target_rr"]), 2)
            eff_mult = select_multiplier_for_sl(
                str(sig["symbol"]),
                entry_price=float(sig.get("entry") or 0.0) or None,
                stop_loss=float(sig.get("stop_loss") or 0.0) or None,
            )
            rec = await EXECUTOR.execute_demo_trade(
                symbol=sig["symbol"],
                direction=sig["direction"],
                stake_usd=risk_usd,
                stop_loss_usd=risk_usd,
                take_profit_usd=tp_usd,
                multiplier=eff_mult,
            )
            STATE.pending_signal["status"] = f"DEMO EXECUTED (#{rec.get('contract_id')})"
            _DERIV_ACC_CACHE["ts"] = 0.0
            _DERIV_TRADES_CACHE["ts"] = 0.0
            return {"pending_signal": STATE.pending_signal, "execution": rec}
        except HTTPException:
            raise
        except Exception as exc:
            STATE.pending_signal["status"] = f"DEMO_ERROR: {exc}"
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    elif req.action == "VETO":
        STATE.pending_signal["status"] = "VETOED"
    else:
        STATE.pending_signal = None
    return {"pending_signal": STATE.pending_signal}


@app.post("/api/invites/generate")
def generate_invite(request: Request = None) -> dict[str, Any]:
    owner = _require_owner(request)
    entry = AUTH_STORE.create_invite(created_by=owner["id"] if owner else None)
    return {"invite": entry, "invite_codes": AUTH_STORE.list_invites(limit=10)}


@app.post("/api/vault/members/{member_id}/toggle")
def toggle_vault_member(member_id: str, request: Request) -> dict[str, Any]:
    _require_owner(request)
    member = AUTH_STORE.get_user_by_id(member_id)
    if member is None:
        raise HTTPException(status_code=404, detail="Member not found")
    updated = AUTH_STORE.update_user_settings(member_id, active=not bool(member["active"]))
    return {"member": updated}


def _build_plain_english_playbook(attribution: dict[str, Any], profiles: dict[str, Any], cfg) -> dict[str, Any]:
    """Generate a jargon-free, full-sentence summary of the bot's active rules & lessons learned."""
    core_rules = [
        "Step 1 — Check the Big Picture (1-Hour Trend): The bot first checks whether the market has been moving Up or Down over the last several hours. It only trades in the same direction as the main trend.",
        "Step 2 — Watch Key Floor & Ceiling Zones (15-Minute Chart): The bot marks recent price floors and ceilings where buyers or sellers previously reacted. It waits for price to briefly poke past one of those zones and snap back inside (a fake breakout).",
        "Step 3 — Confirm Strong Momentum (5-Minute Chart): After the snap-back, the bot waits for a strong, decisive 5-minute candle moving in the trend direction to prove real buyers or sellers stepped in.",
        "Step 4 — Confidence Score Check: Every opportunity is scored from 0% to 100% based on trend alignment, zone strength, and candle momentum. Weak setups are automatically skipped.",
        f"Step 5 — Automatic Safety Protection (Always Locked): Every trade risks at most {cfg.risk.risk_per_trade_pct}% of your balance, always includes an automatic Safety Stop and Profit Target on Deriv, allows at most 1 open trade per market, pauses for the day at -{cfg.risk.daily_loss_lock_pct}% loss, and shuts down completely at -{cfg.risk.max_drawdown_kill_pct}% total drop.",
    ]

    market_rules: list[dict[str, str]] = []
    for sym, p in profiles.items():
        strat = p.get("strategy", "")
        status_sentence = (
            "ACTIVE — approved for live Demo auto-trading"
            if p.get("active")
            else "PAUSED — held back automatically until unseen test results improve"
        )
        tp_mult = p.get("tp2_r", 2.0)
        if strat == "mt5_trendline":
            tl_mode = str(p.get("mode", "BOTH")).upper()
            mode_desc = (
                "breaks past an automated M15 diagonal trendline"
                if tl_mode == "BREAKOUT"
                else (
                    "bounces off an automated M15 diagonal trendline"
                    if tl_mode == "BOUNCE"
                    else "bounces off or breaks an automated M15 diagonal trendline"
                )
            )
            plain_rule = (
                f"MT5 Automated Trendlines ({tl_mode}): draws rising Support & falling Resistance trendlines on M15, "
                f"enters when price {mode_desc}, and targets {tp_mult}R. "
                f"In unseen test data ({p.get('oos_trades', 0)} trades), this rule won {p.get('oos_wr', 0)}% of trades "
                f"(Profit Score {p.get('oos_pf', 0)})."
            )
        elif strat == "mt5_mean_reversion":
            plain_rule = (
                f"MT5 Bollinger + RSI Mean Reversion: waits for calm sideways regimes (H4 ADX <= {int(p.get('max_h4_adx', 25))}), "
                f"fades Bollinger Band extremes when RSI hits {int(p.get('rsi_oversold', 30))}/{int(p.get('rsi_overbought', 70))}, "
                f"and targets {tp_mult}R. In unseen test data ({p.get('oos_trades', 0)} trades), this rule won {p.get('oos_wr', 0)}% of trades "
                f"(Profit Score {p.get('oos_pf', 0)})."
            )
        elif strat == "mt5_squeeze_macd":
            plain_rule = (
                f"MT5 Volatility Squeeze + MACD: waits for Bollinger Bands to coil tightly inside Keltner Channels "
                f"({int(p.get('min_squeeze_bars', 3))}+ bars) and fires with MACD momentum, targeting {tp_mult}R. "
                f"In unseen test data ({p.get('oos_trades', 0)} trades), this rule won {p.get('oos_wr', 0)}% of trades "
                f"(Profit Score {p.get('oos_pf', 0)})."
            )
        elif strat == "forex_trend_pullback":
            entry_sentence = f"waits for a {p.get('entry_tf', 'H1')} pullback to the 20 EMA inside the 4-hour trend"
            adx_note = f" (ADX >= {int(p['min_h4_adx'])})" if float(p.get("min_h4_adx", 0)) > 0 else ""
            plain_rule = (
                f"MT5 Trend Pullback{adx_note}: {entry_sentence}, and targets {tp_mult}R. "
                f"In unseen test data ({p.get('oos_trades', 0)} trades), this rule won {p.get('oos_wr', 0)}% of trades "
                f"(Profit Score {p.get('oos_pf', 0)})."
            )
        elif strat == "forex_asian_breakout" or (not strat and is_forex_symbol(sym)):
            entry_sentence = (
                "waits for a pullback retest of the broken Asian High/Low before entering"
                if p.get("entry_mode") == "LIMIT_RETEST"
                else "enters on the 15-minute breakout close outside the compressed Asian range"
            )
            be_note = (
                f" Takes 60% partial profit at {p.get('tp1_r', 0.85)}R and moves SL to breakeven."
                if p.get("partial_be")
                else ""
            )
            plain_rule = (
                f"Trades London/NY Asian Range Compression Breakouts (max {p.get('max_asian_range_atr', 0.75)}x Daily ATR), "
                f"{entry_sentence}, and targets {tp_mult}R.{be_note} "
                f"In unseen test data, this rule won {p.get('oos_wr', 0)}% of trades "
                f"(Profit Score {p.get('oos_pf', 0)})."
            )
        else:
            entry_sentence = (
                "waits for a brief 50% price pullback before entering (to get a better price and tighter safety stop)"
                if p.get("entry_mode") == "LIMIT_RETRACE"
                else "enters immediately when the 5-minute confirmation candle closes (because fast moves on this market rarely pull back deeply)"
            )
            plain_rule = (
                f"L.S.F. Smart Money: only takes trades with at least {p.get('min_confluence_score', 80)}% confidence, "
                f"{entry_sentence}, and aims to make {tp_mult}x the amount risked. "
                f"In unseen test data, this rule won {p.get('oos_wr', 0)}% of trades "
                f"(making ${p.get('oos_pf', 0)} for every $1 lost)."
            )
        eff_paused, eff_pause_reason = _is_symbol_paused(sym)
        eff_status = "PAUSED" if eff_paused else "ACTIVE"
        eff_sentence = (
            f"PAUSED — {eff_pause_reason or 'held back automatically until test results improve'}"
            if eff_paused
            else "ACTIVE — approved for live Demo auto-trading"
        )
        market_rules.append(
            {
                "symbol": sym,
                "status": eff_status,
                "headline": f"{sym}: {eff_sentence}",
                "plain_rule": plain_rule,
            }
        )

    dna_lessons = list((LEARNER.dna_tweaks or {}).get("dna_lessons", []))
    lessons: list[str] = [f"Self-Tweaked Rule: {dl}" for dl in dna_lessons[:4]]
    for w in attribution.get("whats_working", [])[:3]:
        lessons.append(
            f"Keep doing: {w['pattern']} won {w['win_rate']}% across {w['trades']} trades "
            f"(net ${w['net_pnl']:+.2f})."
        )
    for f in attribution.get("whats_failing", [])[:3]:
        lessons.append(
            f"Avoid / tighten: {f['pattern']} only won {f['win_rate']}% across {f['trades']} trades "
            f"(net ${f['net_pnl']:+.2f}) — the bot raises its confidence filter or pauses weak setups here."
        )
    if not lessons:
        lessons.append(
            "The bot has verified its starting rules across 6 months of Deriv history and will keep refining them every 6 hours as new live Demo trades close."
        )

    return {
        "core_rules": core_rules,
        "market_rules": market_rules,
        "lessons_learned": lessons,
    }


def _is_scalp_contract(cid: Any, trade_obj: dict[str, Any] | None = None) -> bool:
    """Return True if a contract belongs to isolated Scalp Lab (never counted in Day-Trading stats)."""
    if trade_obj and str(trade_obj.get("trade_mode", "")).lower() == "scalp":
        return True
    clean = str(cid or "").strip().removesuffix(".0")
    if clean.isdigit() and (int(clean) in SCALP_CONTRACT_IDS or int(clean) in REAL_SCALP_CONTRACT_IDS):
        return True
    rec = LEARNER.dna_recorder.records.get(clean) if clean else None
    if rec and str(rec.get("trade_mode", "day")).lower() == "scalp":
        return True
    return False


def is_scalp_real_money_ready(symbol: str) -> tuple[bool, str]:
    """Isolated Scalp A-List Proving Ground Gate (display-only; Real-Money scalping remains locked OFF).

    Stricter than Day Trading's 4-5 trade rule to prevent short-term scalp variance from false promotions:
      - Promotion (20+ closed Demo scalps, rolling last 30): PF >= 1.30, net > 0, last 2 not both losses.
      - Fast Auto-Demotion (rolling last 15): 3 consecutive losses OR (15+ scalps with PF < 1.05 or net <= 0).
    """
    is_paused, pause_reason = SCALP_LEARNER.is_symbol_paused(symbol)
    if is_paused:
        return (False, f"AUTO_PAUSED ({pause_reason})")

    recs = [
        r
        for r in LEARNER.dna_recorder.records.values()
        if r.get("closed")
        and str(r.get("symbol", "")) == symbol
        and str(r.get("trade_mode", "day")).lower() == "scalp"
        and str(r.get("strategy", "")) != "fundamental_news_scalp"
    ]
    recs.sort(key=lambda r: float(r.get("closed_epoch") or r.get("entry_epoch") or 0.0))
    if not recs:
        return (False, "WAITING (0/20 Demo scalps · needs 20+ @ PF>=1.30)")

    recent30 = recs[-30:]
    recent15 = recs[-15:]
    n30 = len(recent30)
    pnls30 = [float(r.get("pnl_usd", 0.0) or 0.0) for r in recent30]
    wins30 = sum(1 for p in pnls30 if p > 0.0)
    gw30 = sum(p for p in pnls30 if p > 0.0)
    gl30 = sum(abs(p) for p in pnls30 if p < 0.0)
    net30 = sum(pnls30)
    wr30 = wins30 / n30
    pf30 = (gw30 / gl30) if gl30 > 0.0 else (9.99 if gw30 > 0.0 else 0.0)

    pnls15 = [float(r.get("pnl_usd", 0.0) or 0.0) for r in recent15]
    last3_losses = len(pnls15) >= 3 and all(p <= 0.0 for p in pnls15[-3:])
    last2_losses = len(pnls15) >= 2 and all(p <= 0.0 for p in pnls15[-2:])

    if last3_losses:
        return (False, f"SCALP_COOLDOWN (3 consecutive losses · {wins30}W/{n30 - wins30}L)")

    if len(pnls15) >= 15:
        gw15 = sum(p for p in pnls15 if p > 0.0)
        gl15 = sum(abs(p) for p in pnls15 if p < 0.0)
        pf15 = (gw15 / gl15) if gl15 > 0.0 else (9.99 if gw15 > 0.0 else 0.0)
        net15 = sum(pnls15)
        if pf15 < 1.05 or net15 <= 0.0:
            return (False, f"DEMO_ONLY (rolling 15: PF {pf15:.2f}, ${net15:+.2f} < 1.05)")

    if n30 >= 20 and pf30 >= 1.30 and net30 > 0.0 and not last2_losses:
        return (
            True,
            f"SCALP A-LIST READY ({wins30}W/{n30 - wins30}L, {wr30 * 100:.0f}% WR, PF {pf30:.2f}, +${net30:.2f})",
        )

    return (
        False,
        f"PROVING ({n30}/20 scalps · {wins30}W/{n30 - wins30}L · PF {pf30:.2f} · needs 20+ @ PF>=1.30)",
    )


def _build_scalp_leaderboard() -> list[dict[str, Any]]:
    """Build Owner-only isolated Scalp Lab leaderboard (100% separate from Day Trading)."""
    stats: dict[str, dict[str, Any]] = {}
    seen_cids: set[str] = set()

    def _add_scalp(cid: str, sym: str, pnl: float) -> None:
        clean_cid = str(cid or "").strip().removesuffix(".0")
        if not sym or (clean_cid and clean_cid in seen_cids):
            return
        if clean_cid:
            seen_cids.add(clean_cid)
        row = stats.setdefault(sym, {"wins": 0, "losses": 0, "gross_win": 0.0, "gross_loss": 0.0, "net_pnl": 0.0})
        p = float(pnl)
        row["net_pnl"] += p
        if p > 0.0:
            row["wins"] += 1
            row["gross_win"] += p
        else:
            row["losses"] += 1
            row["gross_loss"] += abs(p)

    # 1. Authoritative Scalp DNA records
    for cid, rec in LEARNER.dna_recorder.records.items():
        if rec.get("closed") and str(rec.get("trade_mode", "day")).lower() == "scalp":
            _add_scalp(str(cid), str(rec.get("symbol") or ""), float(rec.get("pnl_usd") or 0.0))

    # 2. Deriv cache fallback for any closed scalp contract not yet finalized in DNA
    cached_book = _DERIV_TRADES_CACHE.get("data") or {}
    for ct in cached_book.get("closed_trades", []) or []:
        cid_s = str(ct.get("contract_id") or "")
        if _is_scalp_contract(cid_s, ct):
            sym = str(ct.get("symbol") or "")
            if not sym:
                dna_r = LEARNER.dna_recorder.records.get(cid_s.removesuffix(".0")) or {}
                sym = str(dna_r.get("symbol") or "")
            _add_scalp(cid_s, sym, float(ct.get("profit", 0.0) or 0.0))

    all_scalp_syms = list(STATE.scalp_symbols)
    for fs in FUNDAMENTAL_SCALP_SYMBOLS:
        if fs not in all_scalp_syms:
            all_scalp_syms.append(fs)
    for s in stats.keys():
        if s not in all_scalp_syms:
            all_scalp_syms.append(s)

    board: list[dict[str, Any]] = []
    for sym in all_scalp_syms:
        st = stats.get(sym, {"wins": 0, "losses": 0, "gross_win": 0.0, "gross_loss": 0.0, "net_pnl": 0.0})
        w = int(st["wins"])
        l = int(st["losses"])
        tot = w + l
        wr = round((w / tot) * 100.0, 1) if tot > 0 else 0.0
        net = round(float(st["net_pnl"]), 2)
        gw = float(st["gross_win"])
        gl = float(st["gross_loss"])
        pf = round((gw / gl) if gl > 0.0 else (9.99 if gw > 0.0 else 0.0), 2)
        paused, pause_reason = SCALP_LEARNER.is_symbol_paused(sym)
        alist_ready, alist_reason = is_scalp_real_money_ready(sym)
        if paused:
            tier = "AUTO_PAUSED"
            tier_reason = pause_reason or "Auto-paused by ScalpAutoLearner"
        elif alist_ready:
            tier = "SCALP_A_LIST"
            tier_reason = alist_reason
        elif alist_reason.startswith("SCALP_COOLDOWN"):
            tier = "SCALP_COOLDOWN"
            tier_reason = alist_reason
        elif tot > 0:
            tier = "SCALP_TESTING"
            tier_reason = alist_reason
        else:
            tier = "WAITING"
            tier_reason = alist_reason
        board.append(
            {
                "symbol": sym,
                "name": friendly_symbol(sym),
                "wins": w,
                "losses": l,
                "total": tot,
                "win_rate_pct": wr,
                "profit_factor": pf,
                "net_pnl_usd": net,
                "scalp_alist_ready": alist_ready,
                "tier": tier,
                "tier_reason": tier_reason,
                "paused": paused,
            }
        )
    board.sort(key=lambda r: (r["scalp_alist_ready"], r["total"] > 0, r["net_pnl_usd"], r["win_rate_pct"]), reverse=True)
    return board


def _build_market_leaderboard() -> list[dict[str, Any]]:
    """Build Owner-only live DAY-TRADING market win-rate & profit leaderboard (100% excludes Scalp Lab)."""
    stats: dict[str, dict[str, Any]] = {}
    seen_cids: set[str] = set()
    seen_sigs: set[tuple[str, float, int]] = set()

    def _norm_sym(raw_sym: str, shortcode: str = "") -> str:
        s = str(raw_sym or "").strip()
        if s in LIVE_SYMBOL_PROFILES:
            return s
        sc = str(shortcode or "").upper()
        parts = sc.split("_")
        if len(parts) >= 3 and parts[1] == "R":
            cand = f"R_{parts[2]}"
            if cand in LIVE_SYMBOL_PROFILES:
                return cand
        if len(parts) >= 2:
            resolved = resolve_telegram_symbol(parts[1])
            if resolved:
                return resolved
        return resolve_telegram_symbol(s) or s

    def _add_trade(cid: str, sym: str, pnl: float, sell_ep: int = 0) -> None:
        if not sym:
            return
        if _is_scalp_contract(cid):
            return
        clean_cid = str(cid or "").strip().removesuffix(".0")
        pnl_r = round(float(pnl), 2)
        sig_key = (sym, pnl_r, int(sell_ep or 0) // 60)
        if clean_cid and clean_cid in seen_cids:
            return
        if sell_ep and sig_key in seen_sigs:
            return
        if clean_cid:
            seen_cids.add(clean_cid)
        if sell_ep:
            seen_sigs.add(sig_key)
        row = stats.setdefault(sym, {"wins": 0, "losses": 0, "net_pnl": 0.0, "last_trade_epoch": 0})
        row["net_pnl"] += float(pnl)
        if sell_ep and int(sell_ep) > int(row["last_trade_epoch"]):
            row["last_trade_epoch"] = int(sell_ep)
        if float(pnl) >= 0.0:
            row["wins"] += 1
        else:
            row["losses"] += 1

    # 1. Live Deriv closed trades cache (Day Trading only — excludes Scalp Lab contracts)
    cached_book = _DERIV_TRADES_CACHE.get("data") or {}
    for ct in cached_book.get("closed_trades", []) or []:
        cid_s = str(ct.get("contract_id") or "")
        if _is_scalp_contract(cid_s, ct):
            continue
        sym = _norm_sym(str(ct.get("symbol") or ""), str(ct.get("shortcode") or ""))
        _add_trade(
            cid_s,
            sym,
            float(ct.get("profit", 0.0) or 0.0),
            int(ct.get("sell_time") or ct.get("purchase_time") or 0),
        )

    # 2. Trade DNA persisted closed trades (Day Trading only — excludes `trade_mode == "scalp"`)
    for cid, rec in LEARNER.dna_recorder.records.items():
        if rec.get("closed") and str(rec.get("trade_mode", "day")).lower() != "scalp":
            sym = _norm_sym(str(rec.get("symbol") or ""))
            _add_trade(
                str(cid),
                sym,
                float(rec.get("pnl_usd", 0.0) or 0.0),
                int(rec.get("closed_epoch") or rec.get("entry_epoch") or 0),
            )

    # 3. Persisted synced live trade history (Day Trading only)
    if not seen_cids:
        for tr in collect_trade_history():
            cid_s = str(tr.get("contract_id") or "")
            if _is_scalp_contract(cid_s, tr):
                continue
            sym = _norm_sym(str(tr.get("symbol") or ""), str(tr.get("shortcode") or ""))
            _add_trade(
                cid_s,
                sym,
                float(tr.get("pnl", tr.get("profit", 0.0)) or 0.0),
                int(tr.get("exit_epoch") or tr.get("sell_time") or 0),
            )

    leaderboard: list[dict[str, Any]] = []
    all_syms = set(LIVE_SYMBOL_PROFILES.keys()) | set(stats.keys())
    for sym in all_syms:
        st = stats.get(sym, {"wins": 0, "losses": 0, "net_pnl": 0.0, "last_trade_epoch": 0})
        w = int(st["wins"])
        l = int(st["losses"])
        tot = w + l
        wr = round((w / tot) * 100.0, 1) if tot > 0 else 0.0
        net = round(float(st["net_pnl"]), 2)
        last_ep = int(st.get("last_trade_epoch") or 0)
        paused, _ = _is_symbol_paused(sym)
        if paused:
            tier, tier_reason = "PAUSED", "Paused (auto-retested every 6h)"
        else:
            real_ok, r_reason = is_real_money_approved(sym)
            tier = "REAL A-LIST" if real_ok else "DEMO LAB"
            tier_reason = r_reason
        leaderboard.append(
            {
                "symbol": sym,
                "name": friendly_symbol(sym),
                "wins": w,
                "losses": l,
                "total": tot,
                "win_rate_pct": wr,
                "net_pnl_usd": net,
                "last_trade_epoch": last_ep,
                "tier": tier,
                "tier_reason": tier_reason,
            }
        )
    # Sort: markets with trades first (by net profit descending), then active untraded markets
    leaderboard.sort(key=lambda r: (0 if r["total"] > 0 else 1, -r["net_pnl_usd"], -r["win_rate_pct"], r["symbol"]))
    return leaderboard


@app.get("/api/learning/report")
def get_learning_report(request: Request) -> dict[str, Any]:
    _require_owner(request)
    cfg = load_config(PROJECT_ROOT / "config" / "default_strategy.yaml")
    trades = collect_trade_history()
    attribution = analyze_trades(trades)
    live_dna = LEARNER.dna_recorder.compute_dna_tweaks()
    LEARNER.dna_tweaks = live_dna
    return {
        "enabled": LEARNER.enabled,
        "running": LEARNER.running,
        "progress_pct": LEARNER.progress_pct,
        "progress_message": LEARNER.progress_message,
        "current_symbol": LEARNER.current_symbol,
        "last_run_utc": LEARNER.last_run_utc,
        "attribution": attribution,
        "live_guardrails": LEARNER.live_guardrails,
        "dna_tweaks": live_dna,
        "profiles": LEARNER.profiles,
        "market_leaderboard": _build_market_leaderboard(),
        "playbook": _build_plain_english_playbook(attribution, LEARNER.profiles, cfg),
        "history": LEARNER.history[:20],
    }


@app.post("/api/learning/run")
async def run_learning_now(request: Request, refresh_candles: bool = True) -> dict[str, Any]:
    _require_owner(request)
    return _launch_background_learning(refresh_candles=refresh_candles)


@app.get("/api/reports")
def list_reports(request: Request) -> dict[str, Any]:
    _require_user(request)
    if not REPORTS_DIR.exists():
        return {"reports": []}
    items: list[dict[str, Any]] = []
    for d in sorted(REPORTS_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        m_file = d / "metrics.json"
        if not d.is_dir() or not m_file.exists():
            continue
        try:
            metrics = json.loads(m_file.read_text(encoding="utf-8"))
            items.append({"run_id": d.name, "metrics": metrics})
        except Exception:
            continue
    return {"reports": items}


@app.get("/api/reports/{run_id}/trades")
def get_report_trades(run_id: str, request: Request) -> dict[str, Any]:
    _require_user(request)
    if not run_id or "/" in run_id or "\\" in run_id or ".." in run_id:
        raise HTTPException(status_code=400, detail="Invalid report ID")
    trades_file = (REPORTS_DIR / run_id / "trades.csv").resolve()
    if not trades_file.is_relative_to(REPORTS_DIR.resolve()):
        raise HTTPException(status_code=400, detail="Invalid report path")
    if not trades_file.exists():
        raise HTTPException(status_code=404, detail=f"Report '{run_id}' not found")
    rows: list[dict[str, str]] = []
    with trades_file.open("r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            rows.append(row)
    return {"run_id": run_id, "trades": rows}


async def _load_or_fetch_m5(symbol: str, months: int, cfg) -> Any:
    """Load cached M5 candles from `/app/data/cache/`, or auto-fetch from Deriv on demand."""
    c_dir = PROJECT_ROOT / DEFAULT_CACHE_DIR
    try:
        return load_candles(symbol, "M5", c_dir)
    except FileNotFoundError:
        fetcher = DerivCandleFetcher(config=cfg.deriv)
        df = await fetcher.fetch_candles(symbol=symbol, timeframe="M5", months=months)
        if df.empty:
            raise HTTPException(
                status_code=502,
                detail=f"Deriv returned no M5 candles for {symbol}. Try again in a moment.",
            )
        save_candles(df, symbol, "M5", c_dir)
        return df


@app.get("/api/candles/{symbol}")
async def get_recent_candles(
    symbol: str,
    limit: int = 120,
    timeframe: str = "M5",
    before: int | None = None,
) -> dict[str, Any]:
    tf = timeframe.upper()
    gran_map = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600, "H4": 14400, "D1": 86400}
    gran = gran_map.get(tf, 300)

    # Lazy-load older candles from the 6-month permanent SQLite archive when user scrolls left
    if before is not None and tf in ("M5", "M15", "H1", "H4", "D1"):
        page_limit = max(20, min(limit, 1000))
        older_bars, has_more = CANDLE_ARCHIVE.get_bars_before(symbol, tf, before_epoch=before, limit=page_limit)
        out_bars = [
            {
                "epoch": int(b["time"]),
                "time": int(b["time"]),
                "open": float(b["open"]),
                "high": float(b["high"]),
                "low": float(b["low"]),
                "close": float(b["close"]),
            }
            for b in older_bars
        ]
        return {
            "symbol": symbol,
            "timeframe": tf,
            "live": True,
            "has_more": has_more,
            "candles": out_bars,
        }

    capped = max(20, min(limit, 400))

    # Prefer live ticking in-memory M5 bars from the active scanner for M5 (instant, never stale!)
    sc = SCANNERS.get(symbol)
    if tf == "M5" and sc is not None and sc.status.warmed_up:
        live_bars = sc.get_recent_m5_dicts(limit=capped)
        if len(live_bars) >= 20:
            return {
                "symbol": symbol,
                "timeframe": "M5",
                "live": True,
                "candles": live_bars,
            }

    # For M5/M15/H1/H4/D1, serve directly from the shared StreamHub + 6-month archive if populated
    if STREAM_HUB is not None and tf in ("M5", "M15", "H1", "H4", "D1"):
        hub_bars = STREAM_HUB.get_chart_history(symbol, tf, limit=capped)
        if len(hub_bars) >= 20:
            return {
                "symbol": symbol,
                "timeframe": tf,
                "live": True,
                "candles": [
                    {
                        "epoch": int(b["time"]),
                        "time": int(b["time"]),
                        "open": float(b["open"]),
                        "high": float(b["high"]),
                        "low": float(b["low"]),
                        "close": float(b["close"]),
                    }
                    for b in hub_bars[-capped:]
                ],
            }

    # For non-M5 timeframes (or warming up), fetch live candles directly from Deriv WS in 1 fast call
    cfg = load_config(PROJECT_ROOT / "config" / "default_strategy.yaml")
    try:
        async with websockets.connect(cfg.deriv.ws_url, open_timeout=10, ping_interval=20) as ws:
            await ws.send(
                json.dumps(
                    {
                        "ticks_history": symbol,
                        "style": "candles",
                        "granularity": gran,
                        "count": capped,
                        "end": "latest",
                    }
                )
            )
            raw = await asyncio.wait_for(ws.recv(), timeout=12.0)
            data = json.loads(raw)
            if "candles" in data and data["candles"]:
                bars = [
                    {
                        "epoch": int(c["epoch"]),
                        "open": float(c["open"]),
                        "high": float(c["high"]),
                        "low": float(c["low"]),
                        "close": float(c["close"]),
                    }
                    for c in data["candles"]
                ]
                return {
                    "symbol": symbol,
                    "timeframe": tf,
                    "live": True,
                    "candles": bars[-capped:],
                }
    except Exception:
        pass

    try:
        df = await _load_or_fetch_m5(symbol, months=1, cfg=cfg)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if tf in ("M15", "H1", "H4", "D1"):
        df = resample_m5_to_htf(df, tf)
    tail = df.tail(capped)
    return {
        "symbol": symbol,
        "timeframe": tf,
        "live": False,
        "candles": tail[["epoch", "open", "high", "low", "close"]].to_dict(orient="records"),
    }


def _build_simulator_for_request(req: BacktestRunRequest, cfg) -> tuple[BacktestSimulator, str]:
    """Build a `BacktestSimulator` for any of the 6 inbuilt MT5/LSF strategies (or `auto`)."""
    overrides = LIVE_SYMBOL_PROFILES.get(req.symbol, {})
    req_strat = (req.strategy or "auto").strip().lower()
    if req_strat == "auto":
        learned_strat = LEARNER.profiles.get(req.symbol, {}).get("strategy")
        strat = str(learned_strat or overrides.get("strategy", "lsf"))
    else:
        strat = req_strat

    if strat == "mt5_trendline":
        tl_cfg, tm_cfg = LEARNER.build_mt5_trendline_config(req.symbol, overrides)
        tl_cfg = replace(tl_cfg, use_h1_trend_filter=req.use_h1_ema_filter)
        if not req.use_session_filter:
            tl_cfg = replace(tl_cfg, killzone_start_utc=0, killzone_end_utc=24)
        tm_cfg = replace(tm_cfg, tp2_r=req.tp2_r, tp1_r=min(1.5, req.tp2_r * 0.5))
        sim = BacktestSimulator(
            replace(cfg, trade_management=tm_cfg),
            symbol=req.symbol,
            initial_balance=req.balance,
            strategy="mt5_trendline",
            mt5_trendline_config=tl_cfg,
        )
        return sim, f"tl_{tl_cfg.mode.lower()}"

    if strat == "mt5_mean_reversion":
        mr_cfg, tm_cfg = LEARNER.build_mt5_mean_reversion_config(req.symbol, overrides)
        if not req.use_session_filter:
            mr_cfg = replace(mr_cfg, killzone_start_utc=0, killzone_end_utc=24)
        tm_cfg = replace(tm_cfg, tp2_r=req.tp2_r, tp1_r=min(1.5, req.tp2_r * 0.5))
        sim = BacktestSimulator(
            replace(cfg, trade_management=tm_cfg),
            symbol=req.symbol,
            initial_balance=req.balance,
            strategy="mt5_mean_reversion",
            mt5_mean_rev_config=mr_cfg,
        )
        return sim, "mt5_bbrsi"

    if strat == "mt5_squeeze_macd":
        sq_cfg, tm_cfg = LEARNER.build_mt5_squeeze_config(req.symbol, overrides)
        sq_cfg = replace(sq_cfg, use_h1_trend_filter=req.use_h1_ema_filter)
        if not req.use_session_filter:
            sq_cfg = replace(sq_cfg, killzone_start_utc=0, killzone_end_utc=24)
        tm_cfg = replace(tm_cfg, tp2_r=req.tp2_r, tp1_r=min(1.5, req.tp2_r * 0.5))
        sim = BacktestSimulator(
            replace(cfg, trade_management=tm_cfg),
            symbol=req.symbol,
            initial_balance=req.balance,
            strategy="mt5_squeeze_macd",
            mt5_squeeze_config=sq_cfg,
        )
        return sim, "mt5_squeeze"

    if strat == "mt5_supertrend":
        st_cfg, tm_cfg = LEARNER.build_mt5_supertrend_config(req.symbol, overrides)
        if not req.use_session_filter:
            st_cfg = replace(st_cfg, killzone_start_utc=0, killzone_end_utc=24)
        tm_cfg = replace(tm_cfg, tp2_r=req.tp2_r, tp1_r=min(1.5, req.tp2_r * 0.5))
        sim = BacktestSimulator(
            replace(cfg, trade_management=tm_cfg),
            symbol=req.symbol,
            initial_balance=req.balance,
            strategy="mt5_supertrend",
            mt5_supertrend_config=st_cfg,
        )
        return sim, "mt5_supertrend"

    if strat == "mt5_donchian_breakout":
        sec_p = overrides.get("secondary_params") or {}
        dc_cfg = MT5DonchianBreakoutConfig(
            period=int(sec_p.get("period", 20)),
            sl_atr_mult=float(sec_p.get("sl_atr_mult", 1.5)),
            tp_r=float(req.tp2_r),
        )
        tm_cfg = replace(cfg.trade_management, tp2_r=req.tp2_r, tp1_r=min(1.5, req.tp2_r * 0.5))
        dc_engine = MT5DonchianBreakoutEngine(symbol=req.symbol, config=dc_cfg, tm_config=tm_cfg)
        sim = BacktestSimulator(
            replace(cfg, trade_management=tm_cfg),
            symbol=req.symbol,
            initial_balance=req.balance,
            strategy="mt5_donchian_breakout",
            custom_engine=dc_engine,
        )
        return sim, f"mt5_donchian_{dc_cfg.period}"

    if strat == "h4_breakout_retest":
        br_cfg, tm_cfg = LEARNER.build_h4_breakout_retest_config(req.symbol, overrides)
        br_cfg = replace(br_cfg, use_h4_trend_filter=req.use_h1_ema_filter)
        if not req.use_session_filter:
            br_cfg = replace(br_cfg, killzone_start_utc=0, killzone_end_utc=24)
        tm_cfg = replace(tm_cfg, tp2_r=req.tp2_r, tp1_r=min(1.5, req.tp2_r * 0.5))
        sim = BacktestSimulator(
            replace(cfg, trade_management=tm_cfg),
            symbol=req.symbol,
            initial_balance=req.balance,
            strategy="h4_breakout_retest",
            h4_breakout_retest_config=br_cfg,
        )
        return sim, f"h4_br_{br_cfg.retest_tf.lower()}"

    if strat == "forex_trend_pullback":
        tp_cfg, tm_cfg = LEARNER.build_trend_pullback_config(req.symbol, overrides)
        if not req.use_session_filter:
            tp_cfg = replace(tp_cfg, killzone_start_utc=0, killzone_end_utc=24)
        tm_cfg = replace(tm_cfg, tp2_r=req.tp2_r, tp1_r=min(1.5, req.tp2_r * 0.5))
        sim = BacktestSimulator(
            replace(cfg, trade_management=tm_cfg),
            symbol=req.symbol,
            initial_balance=req.balance,
            strategy="forex_trend_pullback",
            fx_trend_config=tp_cfg,
        )
        return sim, f"trend_{tp_cfg.entry_tf.lower()}"

    if strat == "forex_asian_breakout":
        fx_cfg, tm_cfg = LEARNER.build_fx_breakout_config(req.symbol, overrides)
        mapped_mode = "LIMIT_RETEST" if req.entry_mode == "LIMIT_RETRACE" else req.entry_mode
        if mapped_mode in ("MARKET", "LIMIT_RETEST"):
            fx_cfg = replace(fx_cfg, entry_mode=mapped_mode)
        fx_cfg = replace(fx_cfg, use_h4_trend_filter=req.use_h1_ema_filter)
        tm_cfg = replace(tm_cfg, tp2_r=req.tp2_r, tp1_r=min(1.5, req.tp2_r * 0.5))
        sim = BacktestSimulator(
            replace(cfg, trade_management=tm_cfg),
            symbol=req.symbol,
            initial_balance=req.balance,
            strategy="forex_asian_breakout",
            fx_breakout_config=fx_cfg,
        )
        return sim, f"fx_{fx_cfg.entry_mode.lower()}"

    new_lsf = replace(
        cfg.lsf,
        entry_mode=req.entry_mode,
        use_h1_ema_filter=req.use_h1_ema_filter,
        use_session_filter=req.use_session_filter,
        min_confluence_score=req.min_confluence_score,
    )
    new_tm = replace(cfg.trade_management, tp2_r=req.tp2_r, tp1_r=min(1.5, req.tp2_r * 0.5))
    run_cfg = replace(cfg, lsf=new_lsf, trade_management=new_tm)
    return BacktestSimulator(run_cfg, symbol=req.symbol, initial_balance=req.balance), f"lsf_{req.entry_mode.lower()}"


@app.post("/api/backtest/run")
async def run_backtest_api(req: BacktestRunRequest, request: Request) -> dict[str, Any]:
    _require_owner(request)
    cfg = load_config(PROJECT_ROOT / "config" / "default_strategy.yaml")
    if req.symbol not in cfg.symbols:
        raise HTTPException(status_code=400, detail=f"Unsupported symbol: {req.symbol}")
    try:
        m5_df = await _load_or_fetch_m5(req.symbol, months=req.months, cfg=cfg)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch Deriv history: {exc}") from exc

    def _run_sim() -> dict[str, Any]:
        max_ep = int(m5_df["epoch"].max())
        min_ep = max_ep - int(req.months * 30 * 86400)
        sliced = m5_df[m5_df["epoch"] >= min_ep].reset_index(drop=True)
        m15_df = resample_m5_to_htf(sliced, "M15")
        h1_df = resample_m5_to_htf(sliced, "H1")

        sim, tag = _build_simulator_for_request(req, cfg)

        result = sim.run(
            m5_candles=dataframe_to_candles(sliced, "M5"),
            m15_candles=dataframe_to_candles(m15_df, "M15"),
            h1_candles=dataframe_to_candles(h1_df, "H1"),
        )
        label = f"{req.symbol}_{tag}_{datetime.now(tz=timezone.utc).strftime('%H%M%S')}"
        run_dir, _ = generate_report(result, output_dir=REPORTS_DIR, run_label=label)
        metrics = json.loads((run_dir / "metrics.json").read_text(encoding="utf-8"))
        return {"run_id": run_dir.name, "metrics": metrics}

    return await asyncio.to_thread(_run_sim)


@app.post("/api/backtest/stream")
async def stream_backtest_api(req: BacktestRunRequest, request: Request) -> StreamingResponse:
    """Stream real-time fetch + bar-by-bar backtest progress as Server-Sent Events (SSE)."""
    _require_owner(request)
    cfg = load_config(PROJECT_ROOT / "config" / "default_strategy.yaml")
    if req.symbol not in cfg.symbols:
        raise HTTPException(status_code=400, detail=f"Unsupported symbol: {req.symbol}")

    sym_name = cfg.symbols[req.symbol].name

    async def event_gen():
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def _push(payload: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, payload)

        async def _worker() -> None:
            try:
                c_dir = PROJECT_ROOT / DEFAULT_CACHE_DIR
                try:
                    await queue.put(
                        {
                            "type": "status",
                            "stage": "loading",
                            "pct": 5,
                            "message": f"Loading saved 6-month price history for {sym_name}...",
                        }
                    )
                    m5_df = load_candles(req.symbol, "M5", c_dir)
                except FileNotFoundError:
                    await queue.put(
                        {
                            "type": "status",
                            "stage": "fetching",
                            "pct": 3,
                            "message": f"Downloading 6 months of {sym_name} prices from Deriv (saved for instant future runs)...",
                        }
                    )
                    est_total = max(10000, int(req.months * 7000))

                    def _fetch_cb(batch_num: int, total_loaded: int) -> None:
                        pct = min(38.0, 5.0 + (total_loaded / est_total) * 33.0)
                        _push(
                            {
                                "type": "status",
                                "stage": "fetching",
                                "pct": round(pct, 1),
                                "message": f"Downloading {sym_name} prices from Deriv — {total_loaded:,} price bars loaded (batch {batch_num})...",
                            }
                        )

                    fetcher = DerivCandleFetcher(config=cfg.deriv)
                    m5_df = await fetcher.fetch_candles(
                        symbol=req.symbol,
                        timeframe="M5",
                        months=req.months,
                        progress_cb=_fetch_cb,
                    )
                    if m5_df.empty:
                        await queue.put({"type": "error", "message": f"No price history returned for {sym_name}."})
                        return
                    save_candles(m5_df, req.symbol, "M5", c_dir)

                await queue.put(
                    {
                        "type": "status",
                        "stage": "preparing",
                        "pct": 40,
                        "message": f"Preparing {len(m5_df):,} price bars for {sym_name} simulation...",
                    }
                )

                def _run_sim_with_progress() -> dict[str, Any]:
                    max_ep = int(m5_df["epoch"].max())
                    min_ep = max_ep - int(req.months * 30 * 86400)
                    sliced = m5_df[m5_df["epoch"] >= min_ep].reset_index(drop=True)
                    m15_df = resample_m5_to_htf(sliced, "M15")
                    h1_df = resample_m5_to_htf(sliced, "H1")

                    sim, tag = _build_simulator_for_request(req, cfg)

                    def _sim_cb(ev: dict[str, Any]) -> None:
                        scaled_pct = round(40.0 + (float(ev["pct"]) * 0.58), 1)
                        _push({**ev, "type": "progress", "pct": scaled_pct, "symbol_name": sym_name})

                    result = sim.run(
                        m5_candles=dataframe_to_candles(sliced, "M5"),
                        m15_candles=dataframe_to_candles(m15_df, "M15"),
                        h1_candles=dataframe_to_candles(h1_df, "H1"),
                        progress_cb=_sim_cb,
                    )
                    label = f"{req.symbol}_{tag}_{datetime.now(tz=timezone.utc).strftime('%H%M%S')}"
                    run_dir, _ = generate_report(result, output_dir=REPORTS_DIR, run_label=label)
                    metrics = json.loads((run_dir / "metrics.json").read_text(encoding="utf-8"))
                    return {"run_id": run_dir.name, "metrics": metrics}

                done_payload = await asyncio.to_thread(_run_sim_with_progress)
                await queue.put({"type": "complete", "pct": 100, **done_payload})
            except Exception as exc:
                await queue.put({"type": "error", "message": str(exc)})
            finally:
                await queue.put(None)

        worker_task = asyncio.create_task(_worker())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield f"data: {json.dumps(item)}\n\n"
        finally:
            if not worker_task.done():
                worker_task.cancel()

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


GRANULARITY_MAP: dict[str, int] = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
}


_WS_IP_COUNTS: dict[str, int] = {}
_WS_MAX_PER_IP = 15


def _ws_client_ip(ws: WebSocket) -> str:
    xff = ws.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[0].strip()
    return (ws.client.host if ws.client else "unknown") or "unknown"


def _ws_acquire_ip(ip: str) -> bool:
    cur = _WS_IP_COUNTS.get(ip, 0)
    if cur >= _WS_MAX_PER_IP:
        return False
    _WS_IP_COUNTS[ip] = cur + 1
    return True


def _ws_release_ip(ip: str) -> None:
    cur = _WS_IP_COUNTS.get(ip, 0)
    if cur <= 1:
        _WS_IP_COUNTS.pop(ip, None)
    else:
        _WS_IP_COUNTS[ip] = cur - 1


@app.websocket("/ws/quotes")
async def live_quotes_stream(websocket: WebSocket) -> None:
    """Push 1-second live Bid/Ask prices for all active markets directly from DerivStreamHub RAM."""
    ip = _ws_client_ip(websocket)
    if not _ws_acquire_ip(ip):
        await websocket.close(code=1008, reason="Too many concurrent connections")
        return
    await websocket.accept()
    last_sent: dict[str, float] = {}
    try:
        while True:
            prices: dict[str, float] = {}
            for sym, sc in list(SCANNERS.items()):
                px = STREAM_HUB.get_live_price(sym) if STREAM_HUB is not None else sc.status.last_price
                if px is not None:
                    fpx = float(px)
                    if last_sent.get(sym) != fpx:
                        prices[sym] = fpx
                        last_sent[sym] = fpx
            if prices:
                await websocket.send_json({"type": "quotes", "prices": prices})
            await asyncio.sleep(1.0)
    except WebSocketDisconnect:
        return
    except Exception:
        return
    finally:
        _ws_release_ip(ip)


@app.websocket("/ws/live/{symbol}")
async def live_candle_stream(websocket: WebSocket, symbol: str, timeframe: str = "M5") -> None:
    """Relay real-time Deriv historical + live ticking OHLC candles to the browser.

    For M5/M15/H1/H4/D1 on any active market, serves directly from the shared in-memory
    `DerivStreamHub` (zero extra Deriv WebSockets -> zero HTTP 429s, instant load!).
    Falls back to a direct Deriv WS only for M1 or unlisted symbols.
    """
    ip = _ws_client_ip(websocket)
    if not _ws_acquire_ip(ip):
        await websocket.close(code=1008, reason="Too many concurrent connections")
        return
    await websocket.accept()
    tf_up = timeframe.upper()

    if STREAM_HUB is not None and tf_up in ("M5", "M15", "H1", "H4", "D1") and symbol in SCANNERS:
        q, entry = STREAM_HUB.subscribe_chart(symbol, tf_up)
        try:
            hist = STREAM_HUB.get_chart_history(symbol, tf_up)
            if hist:
                await websocket.send_json(
                    {
                        "type": "history",
                        "symbol": symbol,
                        "timeframe": tf_up,
                        "candles": hist,
                    }
                )

            async def _pump_hub() -> None:
                while True:
                    msg = await q.get()
                    await websocket.send_json(msg)

            async def _watch_hub_client() -> None:
                try:
                    while True:
                        await websocket.receive_text()
                except WebSocketDisconnect:
                    return

            pump_task = asyncio.create_task(_pump_hub())
            watch_task = asyncio.create_task(_watch_hub_client())
            _, pending = await asyncio.wait(
                {pump_task, watch_task}, return_when=asyncio.FIRST_COMPLETED
            )
            for t in pending:
                t.cancel()
                try:
                    await t
                except BaseException:
                    pass
        except WebSocketDisconnect:
            return
        except Exception as exc:
            try:
                await websocket.send_json({"type": "error", "message": str(exc)})
            except Exception:
                pass
        finally:
            STREAM_HUB.unsubscribe_chart(symbol, entry)
            _ws_release_ip(ip)
        return

    granularity = GRANULARITY_MAP.get(tf_up, 300)
    candle_count = 365 if granularity >= 86400 else (720 if granularity >= 14400 else 2000)
    cfg = load_config(PROJECT_ROOT / "config" / "default_strategy.yaml")
    deriv_url = cfg.deriv.ws_url

    try:
        async with websockets.connect(deriv_url, ping_interval=20, ping_timeout=20) as upstream:
            sub_req = {
                "ticks_history": symbol,
                "style": "candles",
                "granularity": granularity,
                "count": candle_count,
                "end": "latest",
                "subscribe": 1,
            }
            await upstream.send(json.dumps(sub_req))

            async def _pump_upstream() -> None:
                async for raw in upstream:
                    data = json.loads(raw)
                    if data.get("msg_type") == "ping" or "pong" in data:
                        continue
                    if "error" in data:
                        await websocket.send_json(
                            {"type": "error", "message": data["error"].get("message", "Deriv error")}
                        )
                        return

                    if "candles" in data:
                        candles = [
                            {
                                "time": int(c["epoch"]),
                                "open": float(c["open"]),
                                "high": float(c["high"]),
                                "low": float(c["low"]),
                                "close": float(c["close"]),
                            }
                            for c in data["candles"]
                        ]
                        await websocket.send_json(
                            {
                                "type": "history",
                                "symbol": symbol,
                                "timeframe": timeframe.upper(),
                                "candles": candles,
                            }
                        )
                    elif "ohlc" in data:
                        o = data["ohlc"]
                        await websocket.send_json(
                            {
                                "type": "ohlc",
                                "symbol": symbol,
                                "timeframe": timeframe.upper(),
                                "candle": {
                                    "time": int(o["open_time"]),
                                    "open": float(o["open"]),
                                    "high": float(o["high"]),
                                    "low": float(o["low"]),
                                    "close": float(o["close"]),
                                },
                                "tick_epoch": int(o.get("epoch", o["open_time"])),
                            }
                        )

            async def _keepalive_upstream() -> None:
                while True:
                    await asyncio.sleep(20.0)
                    await upstream.send(json.dumps({"ping": 1}))

            async def _watch_client() -> None:
                while True:
                    await websocket.receive_text()

            pump_task = asyncio.create_task(_pump_upstream())
            ping_task = asyncio.create_task(_keepalive_upstream())
            watch_task = asyncio.create_task(_watch_client())
            _, pending = await asyncio.wait(
                {pump_task, ping_task, watch_task}, return_when=asyncio.FIRST_COMPLETED
            )
            for t in pending:
                t.cancel()
                try:
                    await t
                except BaseException:
                    pass
    except WebSocketDisconnect:
        return
    except Exception as exc:
        try:
            await websocket.send_json({"type": "error", "message": str(exc)})
        except Exception:
            pass
    finally:
        _ws_release_ip(ip)


if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


@app.get("/favicon.ico", include_in_schema=False)
def serve_favicon() -> FileResponse:
    ico = WEB_DIR / "favicon.ico"
    if ico.exists():
        return FileResponse(ico, media_type="image/x-icon")
    icon = WEB_DIR / "favicon.svg"
    if not icon.exists():
        raise HTTPException(status_code=404, detail="Favicon not found")
    return FileResponse(icon, media_type="image/svg+xml")


@app.get("/chart-embed")
def serve_chart_embed() -> FileResponse:
    embed = WEB_DIR / "chart-embed.html"
    if not embed.exists():
        raise HTTPException(status_code=404, detail="Chart embed not built yet")
    return FileResponse(embed)


@app.get("/")
def serve_index() -> FileResponse:
    index = WEB_DIR / "index.html"
    if not index.exists():
        raise HTTPException(status_code=404, detail="Web UI not built yet")
    return FileResponse(index, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})
