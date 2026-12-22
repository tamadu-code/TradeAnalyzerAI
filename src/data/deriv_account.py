from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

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


class DerivDemoClient:
    """Server-side Deriv REST client strictly locked to Demo accounts for Stage 2 safety."""

    def __init__(self, env: dict[str, str] | None = None) -> None:
        cfg = env if env is not None else load_dotenv()
        self.api_base = cfg.get("DERIV_API_BASE", "https://api.derivws.com/trading/v1/options").rstrip("/")
        self.pat = cfg.get("DERIV_PAT", "")
        self.app_id = cfg.get("DERIV_APP_ID", "")
        self.mode = cfg.get("DERIV_ACCOUNT_MODE", "demo").lower()

    @property
    def is_configured(self) -> bool:
        return bool(self.pat and self.app_id)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.pat}",
            "Deriv-App-ID": self.app_id,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "TradeAnalyzerAI/0.2",
        }

    def get_accounts(self) -> list[dict[str, Any]]:
        if not self.is_configured:
            raise RuntimeError("DERIV_PAT or DERIV_APP_ID missing in .env")
        req = urllib.request.Request(f"{self.api_base}/accounts", headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                return list(payload.get("data", []))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Deriv HTTP {exc.code}: {detail}") from exc

    def get_demo_account(self) -> dict[str, Any]:
        """Return ONLY the active Demo account (hard safety lock prevents Real execution)."""
        accounts = self.get_accounts()
        for acc in accounts:
            if str(acc.get("account_type", "")).lower() == "demo":
                return {
                    "connected": True,
                    "account_id": acc["account_id"],
                    "balance": float(acc.get("balance", 0.0)),
                    "currency": acc.get("currency", "USD"),
                    "status": acc.get("status", "active"),
                    "account_type": "demo",
                    "demo_lock_enforced": True,
                }
        raise RuntimeError("No active Deriv Demo account found.")

    def create_demo_ws_otp(self, demo_account_id: str) -> dict[str, Any]:
        """Generate a single-use 120s OTP WebSocket URL strictly for a verified Demo account."""
        demo = self.get_demo_account()
        if demo["account_id"] != demo_account_id:
            raise PermissionError("STAGE_2_DEMO_LOCK: Only the verified Demo account is permitted.")
        req = urllib.request.Request(
            f"{self.api_base}/accounts/{demo_account_id}/otp",
            method="POST",
            data=b"{}",
            headers=self._headers(),
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
