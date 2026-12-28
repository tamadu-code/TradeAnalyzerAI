from __future__ import annotations

from pathlib import Path

from src.data.candle_archive import CandleArchive
from src.live.deriv_hub import DerivStreamHub


def test_candle_archive_upsert_prune_and_lazy_load(tmp_path: Path) -> None:
    db = tmp_path / "candles_archive.db"
    arc = CandleArchive(db, retention_days=180)
    try:
        # Insert 30 M5 bars (2.5 hours = 10 M15 bars)
        base = 1766001600  # aligned to 900s & 3600s
        bars = [
            {
                "epoch": base + i * 300,
                "open": 1.1000 + i * 0.0001,
                "high": 1.1005 + i * 0.0001,
                "low": 1.0995 + i * 0.0001,
                "close": 1.1002 + i * 0.0001,
            }
            for i in range(30)
        ]
        # Add one expired bar > 180 days before `base`
        old_bar = {
            "epoch": base - 200 * 86400,
            "open": 1.05,
            "high": 1.06,
            "low": 1.04,
            "close": 1.055,
        }
        arc.upsert_candles("frxEURUSD", "M5", [old_bar] + bars)
        oldest, newest, cnt = arc.get_bounds("frxEURUSD", "M5")
        assert cnt == 31
        assert oldest == old_bar["epoch"]
        assert newest == bars[-1]["epoch"]

        # Prune older than base - 180d -> removes the 200d-old bar only
        pruned_m5, _ = arc.prune_older_than(base - 180 * 86400)
        assert pruned_m5 == 1
        oldest2, newest2, cnt2 = arc.get_bounds("frxEURUSD", "M5")
        assert cnt2 == 30
        assert oldest2 == base
        assert newest2 == bars[-1]["epoch"]

        # Lazy-load M15 bars strictly before bar #18 (index 18 = base + 5400s = 6 M15 bars before it)
        before_ep = base + 18 * 300
        m15_older, has_more = arc.get_bars_before("frxEURUSD", "M15", before_epoch=before_ep, limit=4)
        assert len(m15_older) == 4
        assert has_more is True
        assert all(b["time"] < before_ep for b in m15_older)
        assert [b["time"] for b in m15_older] == sorted(b["time"] for b in m15_older)

        # Fetch remaining older M15 bars
        m15_oldest, has_more2 = arc.get_bars_before("frxEURUSD", "M15", before_epoch=m15_older[0]["time"], limit=10)
        assert len(m15_oldest) == 2
        assert has_more2 is False
    finally:
        arc.close()


def test_deriv_stream_hub_merges_and_persists_across_weekend_without_wiping(tmp_path: Path) -> None:
    db = tmp_path / "hub_archive.db"
    arc = CandleArchive(db, retention_days=180)
    try:
        hub = DerivStreamHub("wss://example.invalid", archive=arc)
        # Friday candles (previous week)
        fri_start = 1766700000
        fri_candles = [
            {"epoch": fri_start + i * 300, "open": 1.10, "high": 1.11, "low": 1.09, "close": 1.105}
            for i in range(120)
        ]
        hub._update_m5_buffer("frxEURUSD", fri_candles)

        # Monday candles after a 48h weekend gap (>100 candles arriving must NOT wipe Friday!)
        mon_start = fri_start + 120 * 300 + 48 * 3600
        mon_candles = [
            {"epoch": mon_start + i * 300, "open": 1.11, "high": 1.12, "low": 1.10, "close": 1.115}
            for i in range(110)
        ]
        hub._update_m5_buffer("frxEURUSD", mon_candles)

        hist_m5 = hub.get_chart_history("frxEURUSD", "M5")
        assert len(hist_m5) == 230
        assert hist_m5[0]["time"] == fri_start
        assert hist_m5[-1]["time"] == mon_candles[-1]["epoch"]

        # Closed bars persisted in SQLite survive a fresh hub restart
        _, _, stored_m5 = arc.get_bounds("frxEURUSD", "M5")
        assert stored_m5 >= 228
    finally:
        arc.close()
