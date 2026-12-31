from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import websockets

from src.data.deriv_account import DERIV_V3_WS_BASE, DerivDemoClient
from src.models import Direction

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LIVE_LOG_PATH = PROJECT_ROOT / "data" / "live_trades.jsonl"

DEFAULT_MULTIPLIERS: dict[str, int] = {
    "R_10": 400,
    "R_25": 160,
    "R_50": 80,
    "R_75": 50,
    "R_100": 40,
    "1HZ25V": 160,
    "1HZ50V": 80,
    "1HZ75V": 50,
    "1HZ100V": 40,
    "JD50": 20,
    "CRASH500": 100,
    "BOOM500": 100,
    "BOOM1000": 100,
    "frxEURUSD": 100,
    "frxGBPUSD": 100,
    "frxUSDJPY": 100,
    "frxGBPJPY": 100,
    "frxEURJPY": 100,
    "frxXAUUSD": 100,
    "cryBTCUSD": 100,
    "cryETHUSD": 100,
}

# Verified Deriv Multiplier tiers capped to keep commission reasonable (<= ~12% of stake)
SUPPORTED_MULTIPLIERS: dict[str, list[int]] = {
    "R_10": [400, 1000, 2000],
    "R_25": [160, 400, 800],
    "R_50": [80, 200, 400],
    "R_75": [50, 100, 200],
    "R_100": [40, 100, 200],
    "1HZ25V": [160, 400, 800],
    "1HZ50V": [80, 200, 400],
    "1HZ75V": [50, 100, 200],
    "1HZ100V": [40, 100, 200],
    "JD50": [20, 40, 60],
    "CRASH500": [100, 150, 200, 300, 400],
    "BOOM500": [100, 150, 200, 300, 400],
    "BOOM1000": [100, 200, 300, 400, 500],
    "frxEURUSD": [100, 200, 300, 500],
    "frxGBPUSD": [100, 200, 300, 500],
    "frxUSDJPY": [100, 200, 300, 500],
    "frxGBPJPY": [100, 200, 300, 500],
    "frxEURJPY": [100, 200, 300, 500],
    "frxXAUUSD": [100, 200, 300, 500],
    "cryBTCUSD": [100, 200, 300],
    "cryETHUSD": [100, 200, 300],
}

# Deriv per-symbol max stake caps (prevents rejection when 2% balance exceeds Deriv's cap)
MAX_STAKE_BY_SYMBOL: dict[str, float] = {
    "JD50": 150.0,
}


def select_multiplier_for_sl(
    symbol: str,
    entry_price: float | None = None,
    stop_loss: float | None = None,
) -> int:
    """Pick the Deriv Multiplier tier whose 100%-stake SL distance best matches the strategy's chart SL.

    On Deriv Multipliers with `stop_loss_usd == stake`, SL price distance is approx `0.94 / multiplier`
    (accounting for ~6% average Multiplier commission). Choosing the highest supported tier `<= ideal * 1.15`
    aligns Deriv's actual SL/TP with the strategy's M5/M15/H1 structure instead of stretching TP 3x-7x too far.
    """
    tiers = SUPPORTED_MULTIPLIERS.get(symbol)
    if not tiers:
        return DEFAULT_MULTIPLIERS.get(symbol, 100)
    if entry_price is None or stop_loss is None:
        return DEFAULT_MULTIPLIERS.get(symbol, tiers[0])
    entry = float(entry_price)
    sl = float(stop_loss)
    if entry <= 0.0:
        return DEFAULT_MULTIPLIERS.get(symbol, tiers[0])
    sl_pct = abs(entry - sl) / entry
    if sl_pct <= 0.0:
        return DEFAULT_MULTIPLIERS.get(symbol, tiers[0])

    ideal = 0.94 / sl_pct
    chosen = tiers[0]
    for m in sorted(tiers):
        if m <= ideal * 1.15:
            chosen = m
    return chosen


class DerivDemoExecutor:
    """Stage 2 Demo-Only Order Executor with a persistent, pre-authenticated Demo WebSocket.

    Keeping a warm Demo WebSocket avoids the ~2s REST+OTP+TLS handshake on every Close/Buy,
    dropping order & close latency to ~150ms. Hard-locked to `account_type == "demo"`.
    """

    def __init__(
        self,
        demo_client: DerivDemoClient | None = None,
        account_mode: str = "demo",
        allow_real: bool = False,
    ) -> None:
        self.client = demo_client or DerivDemoClient()
        self.account_mode = "real" if (account_mode.lower() == "real" and allow_real) else "demo"
        self.allow_real = bool(allow_real)
        self._ws: websockets.ClientConnection | None = None
        self._lock = asyncio.Lock()
        self._trades_lock = asyncio.Lock()
        self._demo_account: dict[str, Any] | None = None
        self._req_seq: int = 0
        self._last_rpc_ts: float = 0.0
        # Rate-limit-safe caches: avoid hammering Deriv's strict `portfolio` / `profit_table` quotas
        self._cached_portfolio_contracts: list[dict[str, Any]] = []
        self._last_portfolio_ts: float = 0.0
        self._portfolio_backoff_until: float = 0.0
        self._cached_closed_trades: list[dict[str, Any]] = []
        self._last_profit_table_ts: float = 0.0
        self._profit_table_backoff_until: float = 0.0

    def seed_open_contracts(self, contracts: list[dict[str, Any]]) -> None:
        """Seed known open contract stubs (e.g., from persisted trade DNA) on startup so
        `proposal_open_contract` can monitor open trades immediately even if `portfolio` is rate-limited."""
        existing = {int(c.get("contract_id", -1)) for c in self._cached_portfolio_contracts if c.get("contract_id") is not None}
        for c in contracts:
            cid = c.get("contract_id")
            if cid is None:
                continue
            try:
                cid_int = int(cid)
            except (TypeError, ValueError):
                continue
            if cid_int in existing:
                continue
            existing.add(cid_int)
            self._cached_portfolio_contracts.append(
                {
                    "contract_id": cid_int,
                    "symbol": str(c.get("symbol") or "—"),
                    "contract_type": str(c.get("contract_type") or "—"),
                    "buy_price": float(c.get("buy_price", 0.0) or 0.0),
                    "purchase_time": int(c.get("purchase_time", 0) or 0),
                    "currency": str(c.get("currency") or "USD"),
                }
            )

    def invalidate_caches(self) -> None:
        """Force fresh portfolio and profit-table sync on next read (respecting rate-limit backoff)."""
        self._last_portfolio_ts = 0.0
        self._last_profit_table_ts = 0.0

    def set_account_mode(self, mode: str, allow_real: bool = False) -> None:
        """Switch between Demo (default) and Real account (closes existing WS cleanly)."""
        target = "real" if (mode.lower() == "real" and allow_real) else "demo"
        self.account_mode = target
        self.allow_real = bool(allow_real)
        self._demo_account = None
        self._cached_portfolio_contracts = []
        self._cached_closed_trades = []
        self._last_portfolio_ts = 0.0
        self._last_profit_table_ts = 0.0
        self._portfolio_backoff_until = 0.0
        self._profit_table_backoff_until = 0.0

    def _extract_ws_url(self, otp_payload: dict[str, Any]) -> str:
        data = otp_payload.get("data", otp_payload)
        if isinstance(data, dict):
            for key in ("ws_url", "url", "websocket_url"):
                if data.get(key):
                    return str(data[key])
            if data.get("otp"):
                segment = "real" if self.account_mode == "real" else "demo"
                return f"wss://api.derivws.com/trading/v1/options/ws/{segment}?otp={data['otp']}"
        raise RuntimeError(f"Unexpected Deriv OTP response format: {otp_payload}")

    def _get_cached_demo(self, force_refresh: bool = False) -> dict[str, Any]:
        if force_refresh or self._demo_account is None:
            acc = self.client.get_active_account(
                account_mode=self.account_mode,
                allow_real=self.allow_real,
            )
            if self.account_mode == "demo" and acc.get("account_type") != "demo":
                raise PermissionError("STAGE_2_DEMO_LOCK: Refusing non-demo execution.")
            self._demo_account = acc
        return self._demo_account

    async def _ensure_ws(self) -> websockets.ClientConnection:
        if self._ws is not None and self._ws.state.name == "OPEN":
            return self._ws
        if self.client.is_oauth:
            aid = (self.client.app_id or "1089").strip() or "1089"
            ws_url = f"{DERIV_V3_WS_BASE}?app_id={aid}"
            ws = await websockets.connect(ws_url, ping_interval=20, ping_timeout=20)
            await ws.send(json.dumps({"authorize": self.client.raw_oauth_token}))
            raw = await asyncio.wait_for(ws.recv(), timeout=15.0)
            resp = json.loads(raw)
            if "error" in resp:
                await ws.close()
                raise RuntimeError(f"Deriv OAuth WS Error: {resp['error'].get('message')}")
            auth = resp.get("authorize") or {}
            loginid = str(auth.get("loginid", ""))
            is_virtual = bool(auth.get("is_virtual")) or loginid.upper().startswith("VRT")
            if self.account_mode == "demo" and not is_virtual:
                await ws.close()
                raise PermissionError("STAGE_2_DEMO_LOCK: Refusing non-demo OAuth execution.")
            if self.account_mode == "real" and not self.allow_real:
                await ws.close()
                raise PermissionError("STAGE_2_DEMO_LOCK: Real execution not explicitly enabled.")
            self._demo_account = {
                "connected": True,
                "account_id": loginid,
                "balance": float(auth.get("balance", 0.0)),
                "currency": str(auth.get("currency", "USD")).upper(),
                "status": "active",
                "account_type": "demo" if is_virtual else "real",
                "auth_kind": "oauth",
                "demo_lock_enforced": is_virtual,
            }
            self._ws = ws
            return self._ws
        acc = self._get_cached_demo()
        otp_resp = await asyncio.to_thread(
            self.client.create_ws_otp,
            acc["account_id"],
            self.account_mode,
            self.allow_real,
        )
        ws_url = self._extract_ws_url(otp_resp)
        self._ws = await websockets.connect(ws_url, ping_interval=20, ping_timeout=20)
        return self._ws

    async def _rpc(self, payload: dict[str, Any], timeout: float = 12.0) -> dict[str, Any]:
        """Send one JSON-RPC request with strict `req_id` matching so responses never mix across calls."""
        async with self._lock:
            for attempt in range(2):
                try:
                    ws = await self._ensure_ws()
                    self._req_seq += 1
                    req_id = self._req_seq
                    wire = {**payload, "req_id": req_id}
                    await ws.send(json.dumps(wire))
                    deadline = asyncio.get_running_loop().time() + timeout
                    while True:
                        remaining = deadline - asyncio.get_running_loop().time()
                        if remaining <= 0:
                            raise TimeoutError(f"Deriv WS RPC timed out waiting for req_id={req_id}")
                        raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                        msg = json.loads(raw)
                        got_id = msg.get("req_id")
                        if got_id is None or int(got_id) == req_id:
                            self._last_rpc_ts = time.time()
                            return msg
                        # Discard stale/out-of-order frame from a prior timed-out request
                except Exception:
                    if self._ws is not None:
                        try:
                            await self._ws.close()
                        except Exception:
                            pass
                        self._ws = None
                    if attempt == 1:
                        raise
            raise RuntimeError("Demo WebSocket RPC failed")

    async def warmup(self) -> None:
        """Pre-open the authenticated Demo WebSocket on server startup so closes are instant."""
        try:
            async with self._lock:
                await self._ensure_ws()
        except Exception:
            pass

    async def keepalive_ping(self, idle_seconds: float = 20.0) -> None:
        """Send Deriv application-level `{"ping": 1}` when idle so the warm trade WS never drops silently."""
        now = time.time()
        if self._ws is None or self._ws.state.name != "OPEN":
            return
        if (now - self._last_rpc_ts) < idle_seconds:
            return
        try:
            await self._rpc({"ping": 1}, timeout=5.0)
        except Exception:
            pass

    async def close(self) -> None:
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None

    async def verify_demo_session(self) -> dict[str, Any]:
        demo = self._get_cached_demo(force_refresh=True)
        pong = await self._rpc({"ping": 1})
        return {
            "verified": True,
            "account_id": demo["account_id"],
            "balance": demo["balance"],
            "ping_response": pong.get("ping", "ok"),
        }

    async def execute_demo_trade(
        self,
        symbol: str,
        direction: str,
        stake_usd: float,
        stop_loss_usd: float,
        take_profit_usd: float,
        multiplier: int | None = None,
    ) -> dict[str, Any]:
        demo = self._get_cached_demo()
        raw_stake = max(1.0, float(stake_usd))
        raw_sl = float(stop_loss_usd)
        raw_tp = float(take_profit_usd)
        max_cap = MAX_STAKE_BY_SYMBOL.get(symbol)
        if max_cap is not None and raw_stake > max_cap:
            ratio = max_cap / raw_stake
            raw_stake = max_cap
            raw_tp = raw_tp * ratio
            raw_sl = raw_sl * ratio
        stake = round(raw_stake, 2)
        sl_cap = round(stake * 0.90, 2) if symbol.upper().startswith("JD") else stake
        sl_floor = 0.50 if symbol.upper().startswith("JD") else 1.0
        sl_usd = round(max(sl_floor, min(raw_sl, sl_cap)), 2)
        tp_usd = round(max(1.0, raw_tp), 2)
        mult = multiplier if multiplier is not None else DEFAULT_MULTIPLIERS.get(symbol, 400)
        contract_type = "MULTUP" if direction.upper() == Direction.LONG.value else "MULTDOWN"

        prop_req: dict[str, Any] = {
            "proposal": 1,
            "amount": stake,
            "basis": "stake",
            "contract_type": contract_type,
            "currency": demo["currency"],
            "multiplier": mult,
            "limit_order": {"stop_loss": sl_usd, "take_profit": tp_usd},
        }
        if self.client.is_oauth:
            prop_req["symbol"] = symbol
        else:
            prop_req["underlying_symbol"] = symbol
        prop_resp = await self._rpc(prop_req)
        if "error" in prop_resp:
            raise RuntimeError(f"Deriv Proposal Error: {prop_resp['error'].get('message')}")

        proposal_id = prop_resp["proposal"]["id"]
        ask_price = prop_resp["proposal"]["ask_price"]

        buy_resp = await self._rpc({"buy": proposal_id, "price": ask_price})
        if "error" in buy_resp:
            raise RuntimeError(f"Deriv Buy Error: {buy_resp['error'].get('message')}")

        buy = buy_resp["buy"]
        cid = buy.get("contract_id")
        record = {
            "utc": datetime.now(tz=timezone.utc).isoformat(),
            "account_id": demo["account_id"],
            "account_type": self.account_mode,
            "symbol": symbol,
            "direction": direction.upper(),
            "contract_type": contract_type,
            "contract_id": cid,
            "buy_price": buy.get("buy_price"),
            "stop_loss_usd": sl_usd,
            "take_profit_usd": tp_usd,
            "multiplier": mult,
            "balance_after": buy.get("balance_after"),
            "longcode": buy.get("longcode", ""),
        }
        # Track the new open contract immediately so the 5s watcher monitors it without needing a `portfolio` call
        if cid is not None:
            cid_int = int(cid)
            if not any(int(c.get("contract_id", -1)) == cid_int for c in self._cached_portfolio_contracts):
                self._cached_portfolio_contracts.append(
                    {
                        "contract_id": cid_int,
                        "symbol": symbol,
                        "contract_type": contract_type,
                        "buy_price": float(buy.get("buy_price", stake)),
                        "purchase_time": int(buy.get("purchase_time") or time.time()),
                        "currency": demo["currency"],
                    }
                )
        self._append_log(record)
        return record

    async def execute_split_trade(
        self,
        symbol: str,
        direction: str,
        total_risk_usd: float,
        tp1_r: float = 1.0,
        tp2_r: float = 2.0,
        multiplier: int | None = None,
        entry_price: float | None = None,
        stop_loss: float | None = None,
    ) -> list[dict[str, Any]]:
        """Execute 1 single position targeting full TP2 with active Stepped Trailing Stop protection.

        Automatically matches Deriv's Multiplier tier to the strategy's chart SL distance when
        `entry_price` & `stop_loss` are provided, so Deriv's actual TP & SL match the real setup.
        """
        total = round(max(1.0, float(total_risk_usd)), 2)
        eff_mult = (
            multiplier
            if multiplier is not None
            else select_multiplier_for_sl(symbol, entry_price=entry_price, stop_loss=stop_loss)
        )
        rec = await self.execute_demo_trade(
            symbol=symbol,
            direction=direction,
            stake_usd=total,
            stop_loss_usd=total,
            take_profit_usd=round(total * max(1.5, float(tp2_r)), 2),
            multiplier=eff_mult,
        )
        rec["ticket_role"] = "SINGLE_TRAILING_STOP"
        return [rec]

    async def get_demo_trades(
        self,
        limit: int = 25,
        *,
        portfolio_ttl: float = 120.0,
        profit_table_ttl: float = 90.0,
        force_portfolio: bool = False,
        force_profit_table: bool = False,
    ) -> dict[str, Any]:
        """Fetch live open P&L and closed history while strictly respecting Deriv's `portfolio` rate limit.

        Uses a single-flight lock (`_trades_lock`) so concurrent callers (web, mobile, 5s watcher, trade
        execution) never fire duplicate `portfolio` calls. `portfolio` is refreshed at most once per TTL
        (minimum 60s, default 120s) while live P&L for known open contracts is refreshed via lightweight
        `proposal_open_contract` calls. Rate-limit responses NEVER abort trade execution.
        """
        async with self._trades_lock:
            demo = self._get_cached_demo()
            now = time.time()

            # 1. Refresh `portfolio` only when stale (or forced) and not in rate-limit backoff
            min_port_ttl = max(60.0, float(portfolio_ttl))
            need_portfolio = (
                force_portfolio
                or self._last_portfolio_ts == 0.0
                or (now - self._last_portfolio_ts) >= min_port_ttl
            )
            if need_portfolio and now >= self._portfolio_backoff_until:
                port_resp = await self._rpc({"portfolio": 1})
                if "error" in port_resp:
                    msg = str(port_resp["error"].get("message", "Unknown portfolio error"))
                    code = str(port_resp["error"].get("code", ""))
                    if "rate limit" in msg.lower() or code == "RateLimit":
                        self._portfolio_backoff_until = now + 90.0
                        logger.warning(
                            "Deriv `portfolio` rate-limited; backing off 90s and continuing with %d cached contract(s).",
                            len(self._cached_portfolio_contracts),
                        )
                    else:
                        raise RuntimeError(f"Deriv Portfolio Error: {msg}")
                else:
                    self._cached_portfolio_contracts = list(port_resp.get("portfolio", {}).get("contracts", []))
                    self._last_portfolio_ts = now

            contracts = list(self._cached_portfolio_contracts)

            # 2. Poll lightweight `proposal_open_contract` for each open contract (fast, real-time P&L)
            open_trades: list[dict[str, Any]] = []
            still_open_stubs: list[dict[str, Any]] = []
            detected_close = False
            for c in contracts:
                cid = c.get("contract_id")
                detail: dict[str, Any] = {}
                if cid is not None:
                    poc = await self._rpc({"proposal_open_contract": 1, "contract_id": int(cid)})
                    if "error" in poc:
                        err_msg = str(poc["error"].get("message", ""))
                        if "rate limit" in err_msg.lower():
                            logger.warning("Deriv `proposal_open_contract` rate-limited for #%s", cid)
                            still_open_stubs.append(c)
                            continue
                        # Non-rate-limit error (e.g. contract no longer exists / already settled) -> drop ghost
                        logger.warning("Deriv `proposal_open_contract` error for #%s: %s", cid, err_msg)
                        detected_close = True
                        continue
                    detail = poc.get("proposal_open_contract", {}) or {}

                # Detect immediately if Deriv closed, expired, or settled the trade via SL/TP since last `portfolio` sync
                status_str = str(detail.get("status", "")).lower()
                if (
                    bool(detail.get("is_sold"))
                    or bool(detail.get("is_expired"))
                    or bool(detail.get("is_settleable"))
                    or int(detail.get("sell_time") or 0) > 0
                    or status_str in ("won", "lost", "sold", "cancelled")
                ):
                    detected_close = True
                    continue

                still_open_stubs.append(c)
                limit_ord = detail.get("limit_order") or {}
                sl_info = limit_ord.get("stop_loss") or {}
                tp_info = limit_ord.get("take_profit") or {}
                open_trades.append(
                    {
                        "contract_id": cid,
                        "symbol": detail.get("underlying_symbol") or detail.get("underlying") or c.get("symbol") or "—",
                        "contract_type": c.get("contract_type") or detail.get("contract_type") or "—",
                        "buy_price": float(c.get("buy_price", detail.get("buy_price", 0.0)) or 0.0),
                        "entry_spot": float(detail["entry_spot"]) if detail.get("entry_spot") is not None else None,
                        "current_spot": float(detail["current_spot"]) if detail.get("current_spot") is not None else None,
                        "stop_loss_price": float(sl_info["value"]) if sl_info.get("value") is not None else None,
                        "take_profit_price": float(tp_info["value"]) if tp_info.get("value") is not None else None,
                        "stop_loss_usd": sl_info.get("order_amount"),
                        "take_profit_usd": tp_info.get("order_amount"),
                        "profit": float(detail.get("profit", 0.0) or 0.0),
                        "profit_percentage": float(detail.get("profit_percentage", 0.0) or 0.0),
                        "purchase_time": int(c.get("purchase_time", detail.get("purchase_time", 0)) or 0),
                        "currency": c.get("currency", demo["currency"]),
                        "is_valid_to_sell": bool(detail.get("is_valid_to_sell", 1)),
                    }
                )

            if detected_close:
                self._cached_portfolio_contracts = still_open_stubs

            # 3. Refresh `profit_table` only when stale, forced, or when a contract just closed
            min_pt_ttl = max(45.0, float(profit_table_ttl))
            need_pt = (
                force_profit_table
                or detected_close
                or self._last_profit_table_ts == 0.0
                or (now - self._last_profit_table_ts) >= min_pt_ttl
            )
            if need_pt and now >= self._profit_table_backoff_until:
                fetch_limit = max(200, min(500, int(limit or 200)))
                pt_resp = await self._rpc(
                    {"profit_table": 1, "description": 1, "limit": fetch_limit, "sort": "DESC"}
                )
                if "error" in pt_resp:
                    msg = str(pt_resp["error"].get("message", "Unknown profit_table error"))
                    code = str(pt_resp["error"].get("code", ""))
                    if "rate limit" in msg.lower() or code == "RateLimit":
                        self._profit_table_backoff_until = now + 90.0
                        logger.warning("Deriv `profit_table` rate-limited; backing off 90s.")
                    elif not self._cached_closed_trades:
                        raise RuntimeError(f"Deriv Profit Table Error: {msg}")
                else:
                    txs = pt_resp.get("profit_table", {}).get("transactions", [])
                    self._cached_closed_trades = [
                        {
                            "contract_id": t.get("contract_id"),
                            "shortcode": t.get("shortcode", "—"),
                            "buy_price": float(t.get("buy_price", 0.0)),
                            "sell_price": float(t.get("sell_price", 0.0)),
                            "profit": round(float(t.get("sell_price", 0.0)) - float(t.get("buy_price", 0.0)), 2),
                            "purchase_time": int(t.get("purchase_time", 0)),
                            "sell_time": int(t.get("sell_time", 0)),
                        }
                        for t in txs
                    ]
                    self._last_profit_table_ts = now

            return {
                "account_id": demo["account_id"],
                "open_trades": open_trades,
                "closed_trades": list(self._cached_closed_trades),
            }

    async def close_demo_contract(self, contract_id: int) -> dict[str, Any]:
        """Close one open Demo contract over the persistent warm WebSocket (~150ms)."""
        cid_int = int(contract_id)
        resp = await self._rpc({"sell": cid_int, "price": 0}, timeout=6.0)
        if "error" in resp:
            raise RuntimeError(f"Deriv Sell Error: {resp['error'].get('message')}")
        self._cached_portfolio_contracts = [
            c for c in self._cached_portfolio_contracts if int(c.get("contract_id", -1)) != cid_int
        ]
        self._last_profit_table_ts = 0.0
        return resp.get("sell", {})

    async def close_all_demo_contracts(self) -> dict[str, Any]:
        """Close ALL currently open Demo contracts over the warm WebSocket."""
        now = time.time()
        contracts = list(self._cached_portfolio_contracts)
        if now >= self._portfolio_backoff_until:
            port_resp = await self._rpc({"portfolio": 1})
            if "error" not in port_resp:
                contracts = list(port_resp.get("portfolio", {}).get("contracts", []))
                self._cached_portfolio_contracts = list(contracts)
                self._last_portfolio_ts = now
        closed: list[dict[str, Any]] = []
        errors: list[str] = []
        for c in contracts:
            cid = c.get("contract_id")
            if cid is None:
                continue
            try:
                res = await self.close_demo_contract(int(cid))
                closed.append({"contract_id": cid, "sold_for": res.get("sold_for")})
            except Exception as exc:
                errors.append(f"#{cid}: {exc}")
        return {"closed_count": len(closed), "closed": closed, "errors": errors}

    def _append_log(self, record: dict[str, Any]) -> None:
        LIVE_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LIVE_LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")

    @staticmethod
    def read_recent_logs(limit: int = 20) -> list[dict[str, Any]]:
        if not LIVE_LOG_PATH.exists():
            return []
        lines = LIVE_LOG_PATH.read_text(encoding="utf-8").splitlines()
        out: list[dict[str, Any]] = []
        for line in reversed(lines[-limit:]):
            try:
                out.append(json.loads(line))
            except Exception:
                continue
        return out
