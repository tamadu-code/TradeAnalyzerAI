from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import websockets

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_dotenv(env_path: Path | None = None) -> dict[str, str]:
    """Read local `.env` key=value pairs without requiring extra packages."""
    path = env_path or (PROJECT_ROOT / ".env")
    values: dict[str, str] = {}
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    # OS environment overrides .env
    for key in (
        "DERIV_WS_URL",
        "DERIV_API_BASE",
        "DERIV_PAT",
        "DERIV_APP_ID",
        "DERIV_ACCOUNT_MODE",
        "DERIV_OAUTH_APP_ID",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
    ):
        if key in os.environ and os.environ[key]:
            values[key] = os.environ[key]
    return values


OAUTH_TOKEN_PREFIX = "oauth:"
OAUTH2_TOKEN_PREFIX = "oauth2:"
DERIV_V3_WS_BASE = "wss://ws.derivws.com/websockets/v3"
DERIV_OAUTH2_AUTH_URL = "https://auth.deriv.com/oauth2/auth"
DERIV_OAUTH2_TOKEN_URL = "https://auth.deriv.com/oauth2/token"


def is_pkce_client_id(app_id: str) -> bool:
    """Return True for new Deriv Developer Portal alphanumeric OAuth 2.0 client_ids (PKCE flow)."""
    aid = (app_id or "").strip()
    return bool(aid) and not aid.isdigit()


def is_oauth2_bearer_token(token: str) -> bool:
    """Return True if `token` is a new Deriv OAuth 2.0 Bearer access token (uses v1 REST + OTP WS)."""
    return (token or "").strip().startswith(OAUTH2_TOKEN_PREFIX)


def is_oauth_token(token: str) -> bool:
    """Return True if `token` is a legacy Deriv WS v3 OAuth/API token (uses `ws.derivws.com/websockets/v3`)."""
    t = (token or "").strip()
    if not t:
        return False
    if t.startswith(OAUTH2_TOKEN_PREFIX) or t.startswith("pat_"):
        return False
    return True


def strip_oauth_prefix(token: str) -> str:
    t = (token or "").strip()
    if t.startswith(OAUTH2_TOKEN_PREFIX):
        return t[len(OAUTH2_TOKEN_PREFIX):].strip()
    if t.startswith(OAUTH_TOKEN_PREFIX):
        return t[len(OAUTH_TOKEN_PREFIX):].strip()
    return t


def generate_pkce_pair() -> tuple[str, str]:
    """Generate a RFC 7636 PKCE `(code_verifier, code_challenge)` pair using S256."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def exchange_deriv_oauth2_code(
    code: str,
    client_id: str,
    redirect_uri: str,
    code_verifier: str,
) -> dict[str, Any]:
    """Exchange an authorization `code` + PKCE `code_verifier` at `https://auth.deriv.com/oauth2/token`."""
    form = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "client_id": client_id.strip(),
            "code": code.strip(),
            "redirect_uri": redirect_uri.strip(),
            "code_verifier": code_verifier.strip(),
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        DERIV_OAUTH2_TOKEN_URL,
        data=form,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "TradeAnalyzerAI/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            if not payload.get("access_token"):
                raise RuntimeError(f"Deriv token endpoint did not return access_token: {payload}")
            return payload
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Deriv OAuth token exchange HTTP {exc.code}: {detail}") from exc


async def verify_deriv_oauth_token_async(token: str, app_id: str) -> dict[str, Any]:
    """Verify a Deriv OAuth / WS v3 token via `authorize` RPC and return normalized account info."""
    raw_token = strip_oauth_prefix(token)
    aid = (app_id or "1089").strip() or "1089"
    ws_url = f"{DERIV_V3_WS_BASE}?app_id={aid}"
    async with websockets.connect(ws_url, open_timeout=15, ping_interval=20, ping_timeout=20) as ws:
        await ws.send(json.dumps({"authorize": raw_token}))
        raw = await asyncio.wait_for(ws.recv(), timeout=15.0)
        resp = json.loads(raw)
        if "error" in resp:
            raise RuntimeError(resp["error"].get("message", "Deriv OAuth authorization failed"))
        auth = resp.get("authorize") or {}
        loginid = str(auth.get("loginid", "")).strip()
        if not loginid:
            raise RuntimeError("Deriv OAuth authorize response did not include an account ID.")
        is_virtual = bool(auth.get("is_virtual")) or loginid.upper().startswith("VRT")
        return {
            "connected": True,
            "account_id": loginid,
            "balance": float(auth.get("balance", 0.0)),
            "currency": str(auth.get("currency", "USD")).upper(),
            "status": "active",
            "account_type": "demo" if is_virtual else "real",
            "auth_kind": "oauth",
            "email": auth.get("email"),
            "fullname": auth.get("fullname"),
            "demo_lock_enforced": True,
        }


def verify_deriv_oauth_token(token: str, app_id: str) -> dict[str, Any]:
    """Synchronous wrapper for `verify_deriv_oauth_token_async` (safe inside worker threads)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(verify_deriv_oauth_token_async(token, app_id))
    # Called inside a running event loop -> offload to a dedicated thread
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, verify_deriv_oauth_token_async(token, app_id)).result(timeout=20)


class DerivDemoClient:
    """Server-side Deriv client supporting both v1 Options REST PATs and 1-Click OAuth WS v3 tokens."""

    def __init__(self, env: dict[str, str] | None = None) -> None:
        cfg = env if env is not None else load_dotenv()
        self.api_base = cfg.get("DERIV_API_BASE", "https://api.derivws.com/trading/v1/options").rstrip("/")
        self.pat = cfg.get("DERIV_PAT", "")
        self.app_id = cfg.get("DERIV_APP_ID", "") or cfg.get("DERIV_OAUTH_APP_ID", "") or "1089"
        self.mode = cfg.get("DERIV_ACCOUNT_MODE", "demo").lower()

    @property
    def is_oauth2_bearer(self) -> bool:
        return is_oauth2_bearer_token(self.pat)

    @property
    def is_oauth(self) -> bool:
        return is_oauth_token(self.pat)

    @property
    def raw_oauth_token(self) -> str:
        return strip_oauth_prefix(self.pat)

    @property
    def is_configured(self) -> bool:
        return bool(self.pat and (self.is_oauth2_bearer or self.app_id))

    def _headers(self) -> dict[str, str]:
        bearer = self.raw_oauth_token if self.is_oauth2_bearer else self.pat
        headers = {
            "Authorization": f"Bearer {bearer}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "TradeAnalyzerAI/0.2",
        }
        if not self.is_oauth2_bearer and self.app_id:
            headers["Deriv-App-ID"] = self.app_id
        return headers

    def get_accounts(self) -> list[dict[str, Any]]:
        if not self.is_configured:
            raise RuntimeError("DERIV_PAT or DERIV_APP_ID missing in .env")
        if self.is_oauth:
            return [verify_deriv_oauth_token(self.pat, self.app_id)]
        req = urllib.request.Request(f"{self.api_base}/accounts", headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                return list(payload.get("data", []))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Deriv HTTP {exc.code}: {detail}") from exc

    def get_active_account(self, account_mode: str = "demo", allow_real: bool = False) -> dict[str, Any]:
        """Return the requested Demo or Real account (Real requires explicit `allow_real=True`)."""
        want = (account_mode or "demo").lower()
        if want == "real" and not allow_real:
            raise PermissionError("STAGE_2_DEMO_LOCK: Explicitly enable Real Money mode before using Real accounts.")
        accounts = self.get_accounts()
        for acc in accounts:
            atype = str(acc.get("account_type", "")).lower()
            is_match = (atype in ("real", "live")) if want == "real" else (atype == "demo")
            if is_match:
                return {
                    "connected": True,
                    "account_id": acc["account_id"],
                    "balance": float(acc.get("balance", 0.0)),
                    "currency": acc.get("currency", "USD"),
                    "status": acc.get("status", "active"),
                    "account_type": "real" if want == "real" else "demo",
                    "auth_kind": acc.get("auth_kind", "pat"),
                    "demo_lock_enforced": want != "real",
                }
        raise RuntimeError(f"No active Deriv {want.upper()} account found on this login.")

    def get_demo_account(self) -> dict[str, Any]:
        """Return ONLY the active Demo account (hard safety lock prevents Real execution)."""
        return self.get_active_account(account_mode="demo", allow_real=False)

    def create_ws_otp(self, account_id: str, account_mode: str = "demo", allow_real: bool = False) -> dict[str, Any]:
        """Generate a single-use 120s OTP WebSocket URL for the verified Demo or Real account."""
        acc = self.get_active_account(account_mode=account_mode, allow_real=allow_real)
        if acc["account_id"] != account_id:
            raise PermissionError("ACCOUNT_MISMATCH: Refusing OTP for unverified account ID.")
        req = urllib.request.Request(
            f"{self.api_base}/accounts/{account_id}/otp",
            method="POST",
            data=b"{}",
            headers=self._headers(),
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def create_demo_ws_otp(self, demo_account_id: str) -> dict[str, Any]:
        """Generate a single-use 120s OTP WebSocket URL strictly for a verified Demo account."""
        return self.create_ws_otp(demo_account_id, account_mode="demo", allow_real=False)
