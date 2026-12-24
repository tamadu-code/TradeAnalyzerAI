from __future__ import annotations

from pathlib import Path

from src.auth.store import AuthStore
import src.api.server as srv


def test_open_signup_toggle_and_deriv_signup_url(tmp_path: Path) -> None:
    store = AuthStore(sqlite_path=tmp_path / "auth.db", database_url="")
    assert store.is_open_signup() is False
    assert "deriv.com" in store.get_deriv_signup_url()

    assert store.set_open_signup(True) is True
    assert store.is_open_signup() is True

    custom_url = "https://track.deriv.com/_partner123/"
    assert store.set_deriv_signup_url(custom_url) == custom_url
    assert store.get_deriv_signup_url() == custom_url

    assert store.set_open_signup(False) is False
    assert store.is_open_signup() is False


def test_practice_wallet_lifecycle_open_trailing_lock_and_close(tmp_path: Path, monkeypatch) -> None:
    store = AuthStore(sqlite_path=tmp_path / "auth.db", database_url="")
    user = store.create_user(
        email="newbie@example.com",
        name="New Trader",
        password="password123",
        role="friend",
        risk_pct=0.5,
    )
    uid = user["id"]

    # Unconnected friend should appear in active practice friends and start with $10,000
    practice_friends = store.list_active_practice_friends()
    assert any(u["id"] == uid for u in practice_friends)
    w0 = store.get_practice_wallet(uid)
    assert w0["balance"] == 10000.0
    assert w0["open_trades"] == []

    monkeypatch.setattr(srv, "AUTH_STORE", store)
    live_px = {"R_75": 100.0}
    monkeypatch.setattr(srv, "_practice_live_price", lambda sym, fb: live_px.get(sym, fb))

    # Open a LONG trade: entry 100, SL 90 (sl_dist=10), risk $50, target 1:2 (TP 120)
    tr = srv._practice_open_trade(
        user_id=uid,
        symbol="R_75",
        direction="LONG",
        entry_price=100.0,
        stop_loss=90.0,
        risk_usd=50.0,
        target_rr=2.0,
    )
    assert tr is not None
    cid = tr["contract_id"]
    assert tr["take_profit_price"] == 120.0

    # Price rallies to +1.50R (115.0) -> Late Break-Even+ Lock (+0.05R) should engage!
    live_px["R_75"] = 115.0
    book = srv._practice_mark_and_protect_wallet(uid, default_rr=2.0)
    assert len(book["open_trades"]) == 1
    ot = book["open_trades"][0]
    assert ot["trailing_active"] is True
    assert ot["trailing_floor_r"] == 0.05
    assert ot["profit"] == 75.0

    # Manual close at +1.50R should realize +$75.00 profit into $10,075.00 balance
    res = srv._practice_close_trade(uid, cid)
    assert res["contract_id"] == cid
    assert res["sold_for"] == 125.0
    assert res["profit"] == 75.0

    w_after = store.get_practice_wallet(uid)
    assert w_after["balance"] == 10075.0
    assert w_after["open_trades"] == []
    assert len(w_after["closed_trades"]) == 1
    assert w_after["closed_trades"][0]["profit"] == 75.0
