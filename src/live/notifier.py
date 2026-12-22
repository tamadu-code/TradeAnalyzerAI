from __future__ import annotations

import json
import logging
import urllib.request

from src.data.deriv_account import load_dotenv

logger = logging.getLogger(__name__)


class AlertNotifier:
    """Zero-dependency Telegram alert sender (activates when TELEGRAM_* vars exist in .env)."""

    def __init__(self) -> None:
        env = load_dotenv()
        self.bot_token = env.get("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = env.get("TELEGRAM_CHAT_ID", "")

    @property
    def enabled(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    def send(self, text: str) -> bool:
        if not self.enabled:
            return False
        return self.send_to(self.chat_id, text)

    def send_to(self, chat_id: str, text: str) -> bool:
        if not self.bot_token or not chat_id:
            return False
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = json.dumps(
            {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
        ).encode("utf-8")
        req = urllib.request.Request(
            url, data=payload, method="POST", headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status == 200
        except Exception as exc:
            logger.warning("Telegram notification failed: %s", exc)
            return False
