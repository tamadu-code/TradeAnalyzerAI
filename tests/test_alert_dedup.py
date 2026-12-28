from __future__ import annotations

import time
from pathlib import Path

from src.auth.store import AuthStore, CryptoBox
from src.live.notifier import format_wat_timestamp, stamp_alert_text


def test_stamp_alert_text_adds_wat_timestamp_and_sent_badge() -> None:
    stamped = stamp_alert_text("🎉 <b>Trade Won</b>\nResult: +$12.00")
    assert "🕒" in stamped
    assert "WAT · Sent ✓" in stamped
    # Idempotent: calling twice does not duplicate the timestamp
    assert stamp_alert_text(stamped) == stamped


def test_stamp_alert_text_respects_max_len() -> None:
    long_body = "A" * 1200
    stamped = stamp_alert_text(long_body, max_len=1020)
    assert len(stamped) <= 1020
    assert "WAT · Sent ✓" in stamped


def test_format_wat_timestamp() -> None:
    # 2026-01-01 12:00:00 UTC == 2026-01-01 01:00 PM WAT
    ts = format_wat_timestamp(1767268800)
    assert ts == "2026-01-01 01:00 PM WAT"


def test_persistent_sent_alerts_survive_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "auth.db"
    crypto = CryptoBox()

    store1 = AuthStore(database_url="", sqlite_path=db_path, crypto=crypto)
    assert store1.has_alert_been_sent("closed:999111") is False
    # First claim succeeds
    assert store1.mark_alert_sent("closed:999111", kind="closed_trade", chat_id="12345") is True
    # Duplicate claim in same process fails
    assert store1.mark_alert_sent("closed:999111", kind="closed_trade", chat_id="12345") is False
    assert store1.has_alert_been_sent("closed:999111") is True

    # Simulate Railway restart with brand-new AuthStore pointing to same SQLite file
    store2 = AuthStore(database_url="", sqlite_path=db_path, crypto=crypto)
    assert store2.has_alert_been_sent("closed:999111") is True
    assert store2.mark_alert_sent("closed:999111", kind="closed_trade", chat_id="12345") is False
    assert "closed:999111" in store2.list_sent_alert_keys(kind="closed_trade")


def test_empty_first_cycle_does_not_mark_seeded_and_stale_trades_skipped(monkeypatch, tmp_path: Path) -> None:
    import src.api.server as srv

    db_path = tmp_path / "auth_srv.db"
    crypto = CryptoBox()
    test_store = AuthStore(database_url="", sqlite_path=db_path, crypto=crypto)
    monkeypatch.setattr(srv, "AUTH_STORE", test_store)
    monkeypatch.setattr(srv, "_NOTIFIED_CLOSED_CIDS", set())

    sent_msgs: list[str] = []
    monkeypatch.setattr(srv, "_notify_owner", lambda text, **kw: sent_msgs.append(text))
    monkeypatch.setattr(srv, "_get_owner_telegram_chat_id", lambda: "12345")

    # 1. Empty first Deriv response must NOT flip seeded to True
    assert srv._process_owner_closed_trade_alerts([], seeded=False, account_tag="DEMO LAB") is False

    # 2. First non-empty response seeds historical trades silently (0 messages sent)
    now_ep = int(time.time())
    hist = [{"contract_id": 1001, "profit": 10.0, "buy_price": 5.0, "sell_time": now_ep - 3600}]
    assert srv._process_owner_closed_trade_alerts(hist, seeded=False, account_tag="DEMO LAB") is True
    assert len(sent_msgs) == 0
    assert test_store.has_alert_been_sent("closed:1001") is True

    # 3. Stale trade (> 30 min old) appearing later is silently recorded without spamming
    stale = [{"contract_id": 1002, "profit": -5.0, "buy_price": 5.0, "sell_time": now_ep - 3600}]
    srv._process_owner_closed_trade_alerts(stale, seeded=True, account_tag="DEMO LAB")
    assert len(sent_msgs) == 0
    assert test_store.has_alert_been_sent("closed:1002") is True

    # 4. Fresh trade closed 30s ago sends ONCE, never twice (even if RAM cache is wiped like a restart)
    fresh = [{
        "contract_id": 1003,
        "profit": 15.0,
        "buy_price": 10.0,
        "sell_time": now_ep - 30,
        "shortcode": "MULTUP_FRXEURUSD_10.00_100_1798421404_4952102399_0_20.00_N1_0",
    }]
    srv._process_owner_closed_trade_alerts(fresh, seeded=True, account_tag="DEMO LAB")
    assert len(sent_msgs) == 1
    assert "Closed:" in sent_msgs[0]
    assert "DEMO LAB" in sent_msgs[0]
    assert "Market:" in sent_msgs[0]
    assert "EUR/USD" in sent_msgs[0]
    assert "BUY" in sent_msgs[0]

    # Wipe RAM cache to simulate restart -> must STILL NOT resend
    srv._NOTIFIED_CLOSED_CIDS.clear()
    srv._process_owner_closed_trade_alerts(fresh, seeded=True, account_tag="DEMO LAB")
    assert len(sent_msgs) == 1
