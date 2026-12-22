from __future__ import annotations

from pathlib import Path

from src.auth.store import AuthStore, CryptoBox


def test_crypto_box_encryption_password_and_session() -> None:
    box = CryptoBox()
    secret = "pat_super_secret_deriv_token_12345"
    enc = box.encrypt(secret)
    assert enc is not None and enc != secret
    assert box.decrypt(enc) == secret

    pw_hash = box.hash_password("StrongPass123!")
    assert pw_hash != "StrongPass123!"
    assert box.verify_password("StrongPass123!", pw_hash) is True
    assert box.verify_password("WrongPass", pw_hash) is False

    tok = box.create_session_token("user-42", "owner")
    payload = box.verify_session_token(tok)
    assert payload is not None
    assert payload["uid"] == "user-42"
    assert payload["role"] == "owner"
    # Tampered signature rejected
    assert box.verify_session_token(tok[:-4] + "0000") is None


def test_auth_store_owner_invite_friend_and_isolation(tmp_path: Path) -> None:
    store = AuthStore(database_url="", sqlite_path=tmp_path / "test.db")
    assert store.has_owner() is False

    owner = store.create_user(
        email="owner@example.com",
        name="Tamadu",
        password="OwnerPassword123",
        role="owner",
        risk_pct=1.0,
    )
    assert store.has_owner() is True
    assert owner["role"] == "owner"
    assert store.authenticate("owner@example.com", "OwnerPassword123") is not None
    assert store.authenticate("owner@example.com", "badpass") is None

    inv = store.create_invite(created_by=owner["id"])
    assert store.get_valid_invite(inv["code"]) is not None

    friend = store.create_user(
        email="chidi@example.com",
        name="Chidi",
        password="FriendPassword123",
        role="friend",
        risk_pct=5.0,  # Should be strictly clamped to 1.0% max!
        account_mode="demo",
        deriv_pat="pat_friend_token_99999",
        deriv_app_id="APP12345",
        deriv_account_id="VRTC99999",
        deriv_balance=10000.0,
    )
    store.mark_invite_used(inv["code"], friend["id"], friend["name"])
    assert store.get_valid_invite(inv["code"]) is None
    assert friend["risk_pct"] == 1.0
    assert friend["broker_connected"] is True
    assert "deriv_pat_enc" not in friend

    active_friends = store.list_active_friends_with_creds()
    assert len(active_friends) == 1
    assert active_friends[0]["_deriv_pat"] == "pat_friend_token_99999"

    # Pause friend -> excluded from active auto-trade fan-out
    paused = store.update_user_settings(friend["id"], active=False, risk_pct=0.25)
    assert paused is not None
    assert paused["active"] is False
    assert paused["risk_pct"] == 0.25
    assert store.list_active_friends_with_creds() == []
