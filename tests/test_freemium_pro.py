from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import HTTPException

from src.auth.store import AuthStore
import src.api.server as srv


def test_freemium_free_vs_pro_lifecycle_and_offer(tmp_path: Path, monkeypatch) -> None:
    store = AuthStore(sqlite_path=tmp_path / "pro.db", database_url="")
    owner = store.create_user(email="owner@app.test", name="Owner", password="Password123!", role="owner")
    friend = store.create_user(email="friend@app.test", name="Friend", password="Password123!", role="friend")

    assert owner["is_pro"] is True
    assert owner["pro_label"] == "Owner"
    assert friend["is_pro"] is False
    assert friend["plan"] == "free"
    assert friend["pro_label"] == "Free"

    monkeypatch.setattr(srv, "AUTH_STORE", store)

    # Free friend must be blocked from Pro-only actions
    with pytest.raises(HTTPException) as exc:
        srv._require_pro(friend, "connecting your Deriv account")
    assert exc.value.status_code == 403

    # Owner grants 30-day Pro -> unlocks immediately with 30d countdown
    p30 = store.set_user_plan(friend["id"], plan="pro", days=30)
    assert p30 is not None
    assert p30["is_pro"] is True
    assert p30["pro_days_left"] == 30
    assert "30d left" in p30["pro_label"]
    srv._require_pro(p30, "connecting your Deriv account")  # no error

    # Owner grants +30d again -> stacks to ~60d
    p60 = store.set_user_plan(friend["id"], plan="pro", days=30)
    assert p60 is not None and p60["pro_days_left"] == 60

    # Owner grants Lifetime Pro -> no expiry
    life = store.set_user_plan(friend["id"], plan="pro", days=None)
    assert life is not None
    assert life["is_pro"] is True
    assert life["pro_expires_at"] is None
    assert life["pro_label"] == "Pro · Lifetime"

    # Owner sets back to Free
    back_free = store.set_user_plan(friend["id"], plan="free")
    assert back_free is not None
    assert back_free["is_pro"] is False
    assert back_free["pro_label"] == "Free"

    # Editable Pro Offer
    offer = store.set_pro_offer(
        price_label="$15 / month (₦25,000)",
        payment_info="Pay via bank transfer and send email on WhatsApp.",
        payment_url="https://paystack.com/pay/tradeanalyzer-pro",
    )
    assert offer["price_label"] == "$15 / month (₦25,000)"
    assert offer["payment_url"] == "https://paystack.com/pay/tradeanalyzer-pro"
