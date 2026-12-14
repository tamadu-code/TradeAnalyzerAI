from __future__ import annotations

from src.api.server import STATE, generate_invite, get_state


def test_invite_generation_and_no_secret_leak() -> None:
    res = generate_invite()
    code = res["invite"]["code"]
    assert code.startswith("LSF-INV-")

    st = get_state()
    assert "member_secrets" not in st
    assert any(c["code"] == code for c in st["invite_codes"])

    # Clean up test code from local vault
    STATE.invite_codes = [c for c in STATE.invite_codes if c["code"] != code]
    STATE.save_vault()
