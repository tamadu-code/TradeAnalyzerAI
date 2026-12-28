from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

RETENTION_DAYS = 180
RETENTION_SECONDS = RETENTION_DAYS * 86400

GRANULARITY_SECONDS: dict[str, int] = {
    "M5": 300,
    "M15": 900,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
}


def resample_ohlc_bars(bars: list[dict[str, Any]], step: int) -> list[dict[str, Any]]:
    """Aggregate ascending OHLC bars (`{time, open, high, low, close}`) into `step`-second buckets."""
    if not bars:
        return []
    out: list[dict[str, Any]] = []
    cur_bucket: int | None = None
    cur_bar: dict[str, Any] | None = None
    for b in bars:
        t = int(b["time"])
        bkt = (t // step) * step
        if cur_bucket != bkt:
            if cur_bar is not None:
                out.append(cur_bar)
            cur_bucket = bkt
            cur_bar = {
                "time": bkt,
                "open": float(b["open"]),
                "high": float(b["high"]),
                "low": float(b["low"]),
                "close": float(b["close"]),
            }
        else:
            assert cur_bar is not None
            cur_bar["high"] = max(cur_bar["high"], float(b["high"]))
            cur_bar["low"] = min(cur_bar["low"], float(b["low"]))
            cur_bar["close"] = float(b["close"])
    if cur_bar is not None:
        out.append(cur_bar)
    return out


class CandleArchive:
    """Thread-safe SQLite rolling 6-month candlestick archive (`M5` + `H1`).

    Persists closed candles on disk (ideally on a Railway Volume mounted at `/app/data`)
    so restarts, deploys, weekends, and market holidays never wipe out chart history or
    higher-timeframe/M15 indicator state.
    """

    def __init__(self, db_path: str | Path, retention_days: int = RETENTION_DAYS) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.retention_days = max(7, int(retention_days))
        self.retention_seconds = self.retention_days * 86400
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=15.0)
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA temp_store=MEMORY;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS candles_m5 (
                    symbol TEXT NOT NULL,
                    epoch INTEGER NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    PRIMARY KEY (symbol, epoch)
                ) WITHOUT ROWID
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS candles_h1 (
                    symbol TEXT NOT NULL,
                    epoch INTEGER NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    PRIMARY KEY (symbol, epoch)
                ) WITHOUT ROWID
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    @staticmethod
    def _table_for(tf: str) -> str:
        t = tf.upper()
        if t == "M5":
            return "candles_m5"
        if t == "H1":
            return "candles_h1"
        raise ValueError(f"CandleArchive only stores M5 and H1 base tables, got '{tf}'")

    def upsert_candles(self, symbol: str, timeframe: str, candles: list[dict[str, Any]]) -> int:
        """Upsert raw or chart-format candles (`epoch` or `time` key) into the archive."""
        if not symbol or not candles:
            return 0
        table = self._table_for(timeframe)
        rows: list[tuple[str, int, float, float, float, float]] = []
        for c in candles:
            ep = c.get("epoch") if c.get("epoch") is not None else c.get("time")
            if ep is None:
                continue
            rows.append(
                (
                    symbol,
                    int(ep),
                    float(c["open"]),
                    float(c["high"]),
                    float(c["low"]),
                    float(c["close"]),
                )
            )
        if not rows:
            return 0
        with self._lock:
            self._conn.executemany(
                f"""
                INSERT INTO {table} (symbol, epoch, open, high, low, close)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, epoch) DO UPDATE SET
                    open=excluded.open,
                    high=excluded.high,
                    low=excluded.low,
                    close=excluded.close
                """,
                rows,
            )
            self._conn.commit()
        return len(rows)

    def prune_older_than(self, cutoff_epoch: int | None = None) -> tuple[int, int]:
        """Remove candles older than the retention window (default: 180 days)."""
        cutoff = int(cutoff_epoch) if cutoff_epoch is not None else int(time.time()) - self.retention_seconds
        with self._lock:
            c1 = self._conn.execute("DELETE FROM candles_m5 WHERE epoch < ?", (cutoff,))
            c2 = self._conn.execute("DELETE FROM candles_h1 WHERE epoch < ?", (cutoff,))
            self._conn.commit()
            return (int(c1.rowcount or 0), int(c2.rowcount or 0))

    def get_bounds(self, symbol: str, timeframe: str) -> tuple[int | None, int | None, int]:
        """Return `(oldest_epoch, newest_epoch, row_count)` for a stored base timeframe."""
        table = self._table_for(timeframe)
        with self._lock:
            row = self._conn.execute(
                f"SELECT MIN(epoch), MAX(epoch), COUNT(*) FROM {table} WHERE symbol = ?",
                (symbol,),
            ).fetchone()
        if not row or not row[2]:
            return (None, None, 0)
        return (int(row[0]), int(row[1]), int(row[2]))

    def get_recent(
        self,
        symbol: str,
        timeframe: str,
        limit: int = 2500,
        as_epoch_key: bool = False,
    ) -> list[dict[str, Any]]:
        """Return the latest `limit` bars from a stored base table (`M5` or `H1`) in ascending order."""
        table = self._table_for(timeframe)
        lim = max(1, int(limit))
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT epoch, open, high, low, close
                FROM {table}
                WHERE symbol = ?
                ORDER BY epoch DESC
                LIMIT ?
                """,
                (symbol, lim),
            ).fetchall()
        rows.reverse()
        k = "epoch" if as_epoch_key else "time"
        return [
            {k: int(r[0]), "open": float(r[1]), "high": float(r[2]), "low": float(r[3]), "close": float(r[4])}
            for r in rows
        ]

    def get_bars_before(
        self,
        symbol: str,
        timeframe: str,
        before_epoch: int,
        limit: int = 500,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Fetch up to `limit` resampled bars strictly older than `before_epoch`, ascending.

        Returns `(bars, has_more)` for lazy-loading older chart history as the user scrolls left.
        """
        tf = timeframe.upper()
        step = GRANULARITY_SECONDS.get(tf, 300)
        lim = max(1, min(int(limit), 2000))
        cutoff = int(before_epoch)

        if step >= 3600:
            base_table = "candles_h1"
            base_step = 3600
        else:
            base_table = "candles_m5"
            base_step = 300

        mult = max(1, step // base_step)
        # Align cutoff down to the start of the target bucket so we never split a partial bucket
        aligned_before = (cutoff // step) * step
        raw_limit = (lim + 2) * mult

        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT epoch, open, high, low, close
                FROM {base_table}
                WHERE symbol = ? AND epoch < ?
                ORDER BY epoch DESC
                LIMIT ?
                """,
                (symbol, aligned_before, raw_limit),
            ).fetchall()

        if not rows:
            return ([], False)

        has_more = len(rows) >= raw_limit
        rows.reverse()
        base_bars = [
            {"time": int(r[0]), "open": float(r[1]), "high": float(r[2]), "low": float(r[3]), "close": float(r[4])}
            for r in rows
        ]
        resampled = resample_ohlc_bars(base_bars, step) if step > base_step else base_bars
        # Strictly older than aligned_before
        resampled = [b for b in resampled if int(b["time"]) < aligned_before]
        if len(resampled) > lim:
            has_more = True
            resampled = resampled[-lim:]
        return (resampled, has_more)

    def get_full_htf_bars(
        self,
        symbol: str,
        timeframe: str,
        live_m5: list[dict[str, Any]] | None = None,
        limit: int = 4500,
    ) -> list[dict[str, Any]]:
        """Build up to 6 months of H1/H4/D1 bars by combining archived H1 + live M5 bars."""
        tf = timeframe.upper()
        step = GRANULARITY_SECONDS.get(tf, 3600)
        h1_bars = self.get_recent(symbol, "H1", limit=4500, as_epoch_key=False)
        m5 = live_m5 or []
        if m5:
            m5_h1 = resample_ohlc_bars(m5, 3600)
            by_t = {int(b["time"]): b for b in h1_bars}
            for b in m5_h1:
                by_t[int(b["time"])] = b
            merged_h1 = [by_t[t] for t in sorted(by_t.keys())]
        else:
            merged_h1 = h1_bars
        bars = resample_ohlc_bars(merged_h1, step) if step > 3600 else merged_h1
        return bars[-limit:]
