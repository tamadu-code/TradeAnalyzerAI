from __future__ import annotations

from pathlib import Path

from src.auth.store import AuthStore, CryptoBox


def test_protection_style_math_and_persistence(monkeypatch, tmp_path: Path) -> None:
    import src.api.server as srv

    db_path = tmp_path / "prot.db"
    store = AuthStore(database_url="", sqlite_path=db_path, crypto=CryptoBox())
    monkeypatch.setattr(srv, "AUTH_STORE", store)
    srv._PROTECTION_STYLE_CACHE.update({"loaded": False, "default": "balanced", "overrides": {}})

    # Default is strictly balanced
    assert srv._protection_style_for_symbol("R_50") == "balanced"
    assert srv.compute_adaptive_be_arm_r(2.0, 1000.0, "balanced") == 1.15
    assert srv.compute_adaptive_be_arm_r(2.0, 10.0, "balanced") == 0.95

    # Strict locks earlier, Patient gives more room
    assert srv.compute_adaptive_be_arm_r(2.0, 1000.0, "strict") < 1.15
    assert srv.compute_adaptive_be_arm_r(2.0, 1000.0, "patient") > 1.15

    # Time harvester: Strict 7h, Balanced 10h, Patient 14h on $1000
    assert srv.evaluate_time_decay_harvest(7.5 * 3600, 0.18, 0.20, 1000.0, "strict")[0] is True
    assert srv.evaluate_time_decay_harvest(7.5 * 3600, 0.18, 0.20, 1000.0, "balanced")[0] is False
    assert srv.evaluate_time_decay_harvest(10.5 * 3600, 0.18, 0.20, 1000.0, "balanced")[0] is True
    assert srv.evaluate_time_decay_harvest(10.5 * 3600, 0.18, 0.20, 1000.0, "patient")[0] is False
    assert srv.evaluate_time_decay_harvest(14.5 * 3600, 0.18, 0.20, 1000.0, "patient")[0] is True

    # Per-symbol override persists across cache reset (simulating restart)
    srv._save_protection_style_config("balanced", {"R_50": "patient", "1HZ100V": "strict"})
    srv._PROTECTION_STYLE_CACHE["loaded"] = False
    assert srv._protection_style_for_symbol("R_50") == "patient"
    assert srv._protection_style_for_symbol("1HZ100V") == "strict"
    assert srv._protection_style_for_symbol("cryBTCUSD") == "balanced"
