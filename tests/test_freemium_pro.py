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


def test_early_bird_auto_switch_and_grandfathering(tmp_path: Path) -> None:
    store = AuthStore(sqlite_path=tmp_path / "eb.db", database_url="")
    store.set_pro_offer(
        price_label="$15 / month",
        standard_price_label="$25 / month",
        payment_url="https://pay.test/eb15",
        standard_payment_url="https://pay.test/std25",
        early_bird_limit=2,
    )
    u1 = store.create_user(email="u1@t.app", name="U1", password="Password123!", role="friend")
    u2 = store.create_user(email="u2@t.app", name="U2", password="Password123!", role="friend")
    u3 = store.create_user(email="u3@t.app", name="U3", password="Password123!", role="friend")

    # Initially 2 of 2 spots left -> Early-Bird $15
    o0 = store.get_pro_offer(user=u1)
    assert o0["early_bird_active"] is True
    assert o0["early_bird_remaining"] == 2
    assert o0["price_label"] == "$15 / month"
    assert o0["payment_url"] == "https://pay.test/eb15"

    # Upgrade u1 and u2 -> both locked as early_bird_15
    u1_pro = store.set_user_plan(u1["id"], "pro", days=30)
    u2_pro = store.set_user_plan(u2["id"], "pro", days=30)
    assert u1_pro is not None and u1_pro["price_tier"] == "early_bird_15"
    assert u2_pro is not None and u2_pro["price_tier"] == "early_bird_15"

    # Now spots are 0 -> u3 (new/free user) automatically sees Standard $25 & std25 link!
    o_u3 = store.get_pro_offer(user=u3)
    assert o_u3["early_bird_active"] is False
    assert o_u3["early_bird_remaining"] == 0
    assert o_u3["price_label"] == "$25 / month"
    assert o_u3["payment_url"] == "https://pay.test/std25"

    # Even if u1 lapses to free, u1 is grandfathered forever at $15 & eb15 link!
    u1_free = store.set_user_plan(u1["id"], "free")
    assert u1_free is not None and u1_free["price_tier"] == "early_bird_15"
    o_u1 = store.get_pro_offer(user=u1_free)
    assert o_u1["grandfathered"] is True
    assert o_u1["price_label"] == "$15 / month"
    assert o_u1["payment_url"] == "https://pay.test/eb15"

    # Upgrading u3 after sell-out tags them standard_25
    u3_pro = store.set_user_plan(u3["id"], "pro", days=30)
    assert u3_pro is not None and u3_pro["price_tier"] == "standard_25"
