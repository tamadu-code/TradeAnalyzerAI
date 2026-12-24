from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi import HTTPException, Response
from starlette.requests import Request

from src.auth.store import AuthStore
import src.api.server as srv


def _fake_request(
    path: str = "/api/test",
    headers: dict[str, str] | None = None,
    client_host: str = "203.0.113.55",
) -> Request:
    raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "method": "GET",
        "scheme": "https",
        "path": path,
        "query_string": b"",
        "headers": raw_headers,
        "client": (client_host, 12345),
    }
    return Request(scope)


def _setup_owner_store(tmp_path: Path, monkeypatch) -> AuthStore:
    store = AuthStore(sqlite_path=tmp_path / "sec_auth.db", database_url="")
    store.create_user(
        email="owner@test.app",
        name="Owner",
        password="StrongPassword123!",
        role="owner",
        risk_pct=1.0,
    )
    monkeypatch.setattr(srv, "AUTH_STORE", store)
    srv._AUTH_RATE_BUCKETS.clear()
    return store


def test_unauthenticated_endpoints_blocked_and_redacted(tmp_path: Path, monkeypatch) -> None:
    _setup_owner_store(tmp_path, monkeypatch)
    req = _fake_request()

    with pytest.raises(HTTPException) as exc1:
        srv.get_deriv_demo_account_endpoint(request=req)
    assert exc1.value.status_code == 401

    with pytest.raises(HTTPException) as exc2:
        asyncio.run(srv.get_deriv_demo_trades_endpoint(request=req))
    assert exc2.value.status_code == 401

    # Per-user "my account" endpoints must also reject logged-out callers
    with pytest.raises(HTTPException) as exc_me1:
        srv.get_my_deriv_account(request=req)
    assert exc_me1.value.status_code == 401

    with pytest.raises(HTTPException) as exc_me2:
        asyncio.run(srv.get_my_deriv_trades(request=req))
    assert exc_me2.value.status_code == 401

    with pytest.raises(HTTPException) as exc3:
        srv.get_trade_diagnosis("12345", request=req)
    assert exc3.value.status_code == 401

    with pytest.raises(HTTPException) as exc4:
        srv.list_reports(request=req)
    assert exc4.value.status_code == 401

    with pytest.raises(HTTPException) as exc5:
        srv.get_report_trades("demo_run", request=req)
    assert exc5.value.status_code == 401

    # /api/state hides private risk/signal details when logged out
    st = srv.get_state(request=req)
    assert st["current_user"] is None
    assert "owner_risk_pct" not in st
    assert "live_risk" not in st
    assert "pending_signal" not in st
    assert st["members"] == []
    assert st["invite_codes"] == []

    # /api/live/status does not leak live_trades to unauthenticated callers
    ls = srv.get_live_scanner_status(request=req, symbol="cryBTCUSD")
    assert ls["live_trades"] == []


def test_signed_in_owner_my_account_does_not_hit_auth_guard(tmp_path: Path, monkeypatch) -> None:
    """Regression: /api/me/deriv/account for a signed-in owner must reach the internal fetch (no 401)."""
    store = _setup_owner_store(tmp_path, monkeypatch)
    owner = store.authenticate("owner@test.app", "StrongPassword123!")
    assert owner is not None
    monkeypatch.setattr(srv, "_get_current_user", lambda _r: owner)
    monkeypatch.setattr(
        srv,
        "get_deriv_demo_account",
        lambda refresh=False: {"connected": True, "account_id": "VRTC123", "balance": 9000.0},
    )
    acc = srv.get_my_deriv_account(request=_fake_request())
    assert acc["connected"] is True
    assert acc["account_id"] == "VRTC123"
    assert "risk_shield" in acc


def test_login_bruteforce_rate_limit_blocks_after_6_failures(tmp_path: Path, monkeypatch) -> None:
    _setup_owner_store(tmp_path, monkeypatch)
    req = _fake_request("/api/auth/login", headers={"x-forwarded-for": "203.0.113.55"})

    for i in range(6):
        with pytest.raises(HTTPException) as exc:
            srv.auth_login(
                srv.LoginRequest(email="owner@test.app", password=f"wrong-pass-{i}"),
                request=req,
                response=Response(),
            )
        assert exc.value.status_code == 401

    # 7th attempt must be blocked with HTTP 429 even with correct password
    with pytest.raises(HTTPException) as exc_blk:
        srv.auth_login(
            srv.LoginRequest(email="owner@test.app", password="StrongPassword123!"),
            request=req,
            response=Response(),
        )
    assert exc_blk.value.status_code == 429


def test_security_headers_and_strict_cors_origins() -> None:
    origins = srv._build_allowed_cors_origins()
    assert "*" not in origins
    assert "https://trade-analyzer-ai-production.up.railway.app" in origins

    req = _fake_request("/api/health", headers={"x-forwarded-proto": "https"})

    async def _dummy_next(_r):
        return Response(content="ok", status_code=200)

    resp = asyncio.run(srv._security_headers_middleware(req, _dummy_next))
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert "max-age=31536000" in (resp.headers.get("Strict-Transport-Security") or "")
