from __future__ import annotations

from src.live.news_shield import EconomicNewsShield


def test_news_shield_blocks_forex_gold_crypto_and_ignores_synthetics() -> None:
    shield = EconomicNewsShield(window_before_min=30, window_after_min=30)
    now = 1_800_000_000
    shield.set_events_for_test(
        [
            {"currency": "USD", "title": "US Core CPI m/m", "epoch": now + 10 * 60, "impact": "High"},
            {"currency": "GBP", "title": "UK Retail Sales", "epoch": now + 15 * 60, "impact": "High"},
        ]
    )

    # Forex & Gold affected by USD CPI in 10 minutes -> blocked
    ok_eu, reason_eu = shield.check_symbol("frxEURUSD", now_epoch=now)
    assert not ok_eu and reason_eu and "NEWS_SHIELD" in reason_eu
    ok_xau, reason_xau = shield.check_symbol("frxXAUUSD", now_epoch=now)
    assert not ok_xau and reason_xau and "USD" in reason_xau

    # Crypto affected by US CPI macro event -> blocked
    ok_btc, reason_btc = shield.check_symbol("cryBTCUSD", now_epoch=now)
    assert not ok_btc and reason_btc and "CPI" in reason_btc

    # Deriv Synthetic Indices -> NEVER blocked by economic news
    for synth in ("R_25", "R_50", "R_75", "1HZ100V", "JD50"):
        ok_s, reason_s = shield.check_symbol(synth, now_epoch=now)
        assert ok_s and reason_s is None

    # Outside ±30m window -> allowed
    ok_after, _ = shield.check_symbol("frxEURUSD", now_epoch=now + 45 * 60)
    assert ok_after

    # Non-macro USD event should block Forex/Gold but NOT Crypto
    shield.set_events_for_test(
        [{"currency": "USD", "title": "Building Permits", "epoch": now + 5 * 60, "impact": "High"}]
    )
    assert not shield.check_symbol("frxEURUSD", now_epoch=now)[0]
    assert shield.check_symbol("cryBTCUSD", now_epoch=now)[0]
