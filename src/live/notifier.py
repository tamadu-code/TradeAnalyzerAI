from __future__ import annotations

import json
import logging
import os
import threading
import urllib.request
from typing import Any

from src.data.deriv_account import load_dotenv

logger = logging.getLogger(__name__)

FRIENDLY_SYMBOL_NAMES: dict[str, str] = {
    "R_10": "Volatility 10",
    "R_25": "Volatility 25",
    "R_50": "Volatility 50",
    "R_75": "Volatility 75",
    "R_100": "Volatility 100",
    "frxEURUSD": "EUR/USD",
    "frxGBPUSD": "GBP/USD",
    "frxUSDJPY": "USD/JPY",
    "frxGBPJPY": "GBP/JPY",
    "frxEURJPY": "EUR/JPY",
    "frxXAUUSD": "Gold (XAU/USD)",
    "cryBTCUSD": "Bitcoin (BTC/USD)",
    "cryETHUSD": "Ethereum (ETH/USD)",
}


def friendly_symbol(symbol: str) -> str:
    return FRIENDLY_SYMBOL_NAMES.get(symbol, symbol)


def friendly_direction(direction: str) -> str:
    d = str(direction or "").upper()
    if d in ("LONG", "MULTUP", "BUY"):
        return "BUY (Up)"
    if d in ("SHORT", "MULTDOWN", "SELL"):
        return "SELL (Down)"
    return d


class AlertNotifier:
    """Zero-dependency Telegram Bot API client (supports 1-Tap deep-link, webhooks & inline approvals)."""

    def __init__(self) -> None:
        env = load_dotenv()
        self.bot_token = (os.environ.get("TELEGRAM_BOT_TOKEN") or env.get("TELEGRAM_BOT_TOKEN", "")).strip()
        self.chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or env.get("TELEGRAM_CHAT_ID", "")).strip()
        self.bot_username = (
            os.environ.get("TELEGRAM_BOT_USERNAME") or env.get("TELEGRAM_BOT_USERNAME", "")
        ).strip().lstrip("@")
        self.webhook_secret = (
            os.environ.get("TELEGRAM_WEBHOOK_SECRET") or env.get("TELEGRAM_WEBHOOK_SECRET", "")
        ).strip()
        self.public_app_url = (
            os.environ.get("PUBLIC_APP_URL") or env.get("PUBLIC_APP_URL", "")
        ).strip().rstrip("/")

    @property
    def bot_configured(self) -> bool:
        return bool(self.bot_token)

    @property
    def enabled(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    def _api_post(self, method: str, payload: dict[str, Any], timeout: int = 10) -> dict[str, Any] | None:
        if not self.bot_token:
            return None
        url = f"https://api.telegram.org/bot{self.bot_token}/{method}"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, method="POST", headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
        except Exception as exc:
            logger.warning("Telegram API %s failed: %s", method, exc)
            return None

    def get_bot_username(self) -> str:
        if self.bot_username:
            return self.bot_username
        if not self.bot_token:
            return ""
        res = self._api_post("getMe", {})
        if res and res.get("ok") and isinstance(res.get("result"), dict):
            uname = str(res["result"].get("username", "")).strip().lstrip("@")
            if uname:
                self.bot_username = uname
        return self.bot_username

    def set_webhook(self, webhook_url: str, secret_token: str | None = None) -> dict[str, Any] | None:
        payload: dict[str, Any] = {
            "url": webhook_url,
            "allowed_updates": ["message", "callback_query"],
        }
        sec = secret_token if secret_token is not None else self.webhook_secret
        if sec:
            payload["secret_token"] = sec
        return self._api_post("setWebhook", payload)

    @staticmethod
    def build_approval_markup(signal_id: str) -> dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {"text": "✅ Approve & Place", "callback_data": f"sig:APPROVE:{signal_id}"},
                    {"text": "⏭ Skip", "callback_data": f"sig:SKIP:{signal_id}"},
                ]
            ]
        }

    def send(self, text: str, reply_markup: dict[str, Any] | None = None) -> bool:
        if not self.enabled:
            return False
        return self.send_to(self.chat_id, text, reply_markup=reply_markup)

    def send_to(self, chat_id: str, text: str, reply_markup: dict[str, Any] | None = None) -> bool:
        if not self.bot_token or not chat_id:
            return False
        payload: dict[str, Any] = {
            "chat_id": str(chat_id),
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        res = self._api_post("sendMessage", payload)
        return bool(res and res.get("ok"))

    def send_to_bg(self, chat_id: str, text: str, reply_markup: dict[str, Any] | None = None) -> None:
        """Fire-and-forget Telegram alert on a daemon thread so async trading loops never block."""
        if not self.bot_token or not chat_id:
            return
        threading.Thread(
            target=self.send_to,
            args=(str(chat_id), text, reply_markup),
            daemon=True,
        ).start()

    def answer_callback_query(
        self, callback_query_id: str, text: str = "", show_alert: bool = False
    ) -> bool:
        if not self.bot_token or not callback_query_id:
            return False
        res = self._api_post(
            "answerCallbackQuery",
            {
                "callback_query_id": callback_query_id,
                "text": text[:190],
                "show_alert": show_alert,
            },
        )
        return bool(res and res.get("ok"))

    def edit_message_text(
        self,
        chat_id: str,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        if not self.bot_token or not chat_id or not message_id:
            return False
        payload: dict[str, Any] = {
            "chat_id": str(chat_id),
            "message_id": int(message_id),
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        res = self._api_post("editMessageText", payload)
        return bool(res and res.get("ok"))
