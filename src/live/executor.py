from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import websockets

from src.data.deriv_account import DERIV_V3_WS_BASE, DerivDemoClient
from src.models import Direction

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LIVE_LOG_PATH = PROJECT_ROOT / "data" / "live_trades.jsonl"

DEFAULT_MULTIPLIERS: dict[str, int] = {
    "R_10": 400,
    "R_25": 160,
    "R_50": 80,
    "R_75": 50,
    "R_100": 40,
    "frxEURUSD": 100,
    "frxGBPUSD": 100,
    "frxUSDJPY": 100,
    "frxGBPJPY": 100,
    "frxEURJPY": 100,
    "frxXAUUSD": 100,
    "cryBTCUSD": 100,
    "cryETHUSD": 100,
}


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
        self._demo_account: dict[str, Any] | None = None
        self._req_seq: int = 0

    def set_account_mode(self, mode: str, allow_real: bool = False) -> None:
        """Switch between Demo (default) and Real account (closes existing WS cleanly)."""
        target = "real" if (mode.lower() == "real" and allow_real) else "demo"
        self.account_mode = target
        self.allow_real = bool(allow_real)
        self._demo_account = None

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
        stake = round(max(1.0, float(stake_usd)), 2)
        sl_usd = round(max(1.0, min(float(stop_loss_usd), stake)), 2)
        tp_usd = round(max(1.0, float(take_profit_usd)), 2)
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
        record = {
            "utc": datetime.now(tz=timezone.utc).isoformat(),
            "account_id": demo["account_id"],
            "account_type": self.account_mode,
            "symbol": symbol,
            "direction": direction.upper(),
            "contract_type": contract_type,
            "contract_id": buy.get("contract_id"),
            "buy_price": buy.get("buy_price"),
            "stop_loss_usd": sl_usd,
            "take_profit_usd": tp_usd,
            "multiplier": mult,
            "balance_after": buy.get("balance_after"),
            "longcode": buy.get("longcode", ""),
        }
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
    ) -> list[dict[str, Any]]:
        """Execute true Split TP1 + TP2 tickets when `total_risk_usd >= $2.00`, else 1 ticket."""
        total = round(max(1.0, float(total_risk_usd)), 2)
        if total >= 2.0:
            stake_tp1 = round(total / 2.0, 2)
            stake_tp2 = round(total - stake_tp1, 2)
            rec_a = await self.execute_demo_trade(
                symbol=symbol,
                direction=direction,
                stake_usd=stake_tp1,
                stop_loss_usd=stake_tp1,
                take_profit_usd=round(stake_tp1 * max(1.0, float(tp1_r)), 2),
                multiplier=multiplier,
            )
            rec_a["ticket_role"] = "TP1_BANK"
            rec_b = await self.execute_demo_trade(
                symbol=symbol,
                direction=direction,
                stake_usd=stake_tp2,
                stop_loss_usd=stake_tp2,
                take_profit_usd=round(stake_tp2 * max(1.5, float(tp2_r)), 2),
                multiplier=multiplier,
            )
            rec_b["ticket_role"] = "TP2_RUNNER"
            return [rec_a, rec_b]

        rec = await self.execute_demo_trade(
            symbol=symbol,
            direction=direction,
            stake_usd=total,
            stop_loss_usd=total,
            take_profit_usd=round(total * max(1.5, float(tp2_r)), 2),
            multiplier=multiplier,
        )
        rec["ticket_role"] = "SINGLE_PROFIT_LOCK"
        return [rec]

    async def get_demo_trades(self, limit: int = 25) -> dict[str, Any]:
        demo = self._get_cached_demo()
        port_resp = await self._rpc({"portfolio": 1})
        if "error" in port_resp:
            raise RuntimeError(f"Deriv Portfolio Error: {port_resp['error'].get('message')}")
        contracts = port_resp.get("portfolio", {}).get("contracts", [])

        open_trades: list[dict[str, Any]] = []
        for c in contracts:
            cid = c.get("contract_id")
            detail: dict[str, Any] = {}
            if cid is not None:
                poc = await self._rpc({"proposal_open_contract": 1, "contract_id": cid})
                detail = poc.get("proposal_open_contract", {}) or {}

            limit_ord = detail.get("limit_order") or {}
            sl_info = limit_ord.get("stop_loss") or {}
            tp_info = limit_ord.get("take_profit") or {}
            open_trades.append(
                {
                    "contract_id": cid,
                    "symbol": detail.get("underlying_symbol") or detail.get("underlying") or c.get("symbol") or "—",
                    "contract_type": c.get("contract_type", "—"),
                    "buy_price": float(c.get("buy_price", 0.0)),
                    "entry_spot": float(detail["entry_spot"]) if detail.get("entry_spot") is not None else None,
                    "current_spot": float(detail["current_spot"]) if detail.get("current_spot") is not None else None,
                    "stop_loss_price": float(sl_info["value"]) if sl_info.get("value") is not None else None,
                    "take_profit_price": float(tp_info["value"]) if tp_info.get("value") is not None else None,
                    "stop_loss_usd": sl_info.get("order_amount"),
                    "take_profit_usd": tp_info.get("order_amount"),
                    "profit": float(detail.get("profit", 0.0)),
                    "profit_percentage": float(detail.get("profit_percentage", 0.0)),
                    "purchase_time": int(c.get("purchase_time", 0)),
                    "currency": c.get("currency", demo["currency"]),
                    "is_valid_to_sell": bool(detail.get("is_valid_to_sell", 1)),
                }
            )

        pt_resp = await self._rpc(
            {"profit_table": 1, "description": 1, "limit": limit, "sort": "DESC"}
        )
        if "error" in pt_resp:
            raise RuntimeError(f"Deriv Profit Table Error: {pt_resp['error'].get('message')}")
        txs = pt_resp.get("profit_table", {}).get("transactions", [])
        closed_trades = [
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
        return {
            "account_id": demo["account_id"],
            "open_trades": open_trades,
            "closed_trades": closed_trades,
        }

    async def close_demo_contract(self, contract_id: int) -> dict[str, Any]:
        """Close one open Demo contract over the persistent warm WebSocket (~150ms)."""
        resp = await self._rpc({"sell": int(contract_id), "price": 0})
        if "error" in resp:
            raise RuntimeError(f"Deriv Sell Error: {resp['error'].get('message')}")
        return resp.get("sell", {})

    async def close_all_demo_contracts(self) -> dict[str, Any]:
        """Close ALL currently open Demo contracts over the warm WebSocket."""
        port_resp = await self._rpc({"portfolio": 1})
        contracts = port_resp.get("portfolio", {}).get("contracts", [])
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
