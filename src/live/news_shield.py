from __future__ import annotations

import json
import logging
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Official ForexFactory weekly JSON calendars (this week + next week, primary + CDN mirror; free, no API key)
FF_CALENDAR_URLS: tuple[str, ...] = (
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://cdn-nfs.faireconomy.media/ff_calendar_thisweek.json",
)
FF_NEXTWEEK_URLS: tuple[str, ...] = (
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
    "https://cdn-nfs.faireconomy.media/ff_calendar_nextweek.json",
)
FF_CALENDAR_URL = FF_CALENDAR_URLS[0]
_DEFAULT_CACHE_PATH = Path(os.environ.get("DATA_DIR") or (Path(__file__).resolve().parents[2] / "data")) / "ff_calendar_cache.json"

# US macro keywords that also move BTC/ETH sharply (in addition to Forex & Gold)
CRYPTO_MACRO_KEYWORDS = (
    "cpi",
    "fomc",
    "federal",
    "fed ",
    "powell",
    "non-farm",
    "nfp",
    "interest rate",
    "pce",
    "gdp",
    "unemployment",
)


def _currencies_for_symbol(symbol: str) -> tuple[set[str], bool]:
    """Return `(currencies_to_watch, macro_keywords_only)` for a Deriv symbol.

    - Deriv Synthetic Indices (`R_*`, `1HZ*`, `JD*`) return `(set(), False)` -> never blocked by news.
    - Forex (`frxEURUSD`) watches both currencies (`EUR`, `USD`) for all High-impact news.
    - Gold (`frxXAUUSD`) watches `USD` for all High-impact news.
    - Crypto (`cryBTCUSD`, `cryETHUSD`) watches `USD` for major US macro events (CPI/Fed/NFP/PCE).
    """
    s = str(symbol or "").strip()
    if s.startswith("frx") and len(s) >= 9:
        base = s[3:6].upper()
        quote = s[6:9].upper()
        if base == "XAU":
            return ({"USD"}, False)
        return ({base, quote}, False)
    if s.startswith("cry"):
        return ({"USD"}, True)
    return (set(), False)


class EconomicNewsShield:
    """Zero-cost High-Impact Fundamental News Shield (Forex, Gold, and US-macro Crypto)."""

    def __init__(
        self,
        window_before_min: int = 30,
        window_after_min: int = 30,
        refresh_interval_sec: float = 3 * 3600.0,
    ) -> None:
        self.window_before_sec = max(5, int(window_before_min)) * 60
        self.window_after_sec = max(5, int(window_after_min)) * 60
        self.refresh_interval_sec = refresh_interval_sec
        self._cache_path = _DEFAULT_CACHE_PATH
        self._events: list[dict[str, Any]] = []      # High-impact only (drives News Shield & Post-News Scalp)
        self._all_events: list[dict[str, Any]] = []  # Low, Medium & High (for full calendar display)
        self._last_fetch_ts: float = 0.0
        self._last_error: str | None = None
        self._load_disk_cache()

    def _load_disk_cache(self) -> None:
        try:
            if not self._cache_path.exists():
                return
            raw = json.loads(self._cache_path.read_text(encoding="utf-8"))
            if isinstance(raw, list) and raw:
                self._ingest_raw_calendar(raw)
        except Exception:
            pass

    def _save_disk_cache(self, raw: list[Any]) -> None:
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            self._cache_path.write_text(json.dumps(raw), encoding="utf-8")
        except Exception:
            pass

    def _ingest_raw_calendar(self, raw: list[Any]) -> None:
        parsed_high: list[dict[str, Any]] = []
        parsed_all: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            impact_raw = str(item.get("impact") or "").strip().lower()
            if impact_raw not in ("high", "medium", "low"):
                continue
            impact_norm = impact_raw.capitalize()
            date_str = str(item.get("date") or "").strip()
            if not date_str:
                continue
            try:
                dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
                ep = int(dt.astimezone(timezone.utc).timestamp())
            except Exception:
                continue
            ev_obj = {
                "title": str(item.get("title") or "Economic Event").strip(),
                "currency": str(item.get("country") or "").strip().upper(),
                "epoch": ep,
                "impact": impact_norm,
                "forecast": str(item.get("forecast") or "").strip(),
                "previous": str(item.get("previous") or "").strip(),
                "actual": str(item.get("actual") or "").strip(),
            }
            parsed_all.append(ev_obj)
            if impact_raw == "high":
                parsed_high.append(ev_obj)
        parsed_high.sort(key=lambda e: int(e["epoch"]))
        parsed_all.sort(key=lambda e: int(e["epoch"]))
        self._events = parsed_high
        self._all_events = parsed_all

    def set_events_for_test(self, events: list[dict[str, Any]]) -> None:
        """Inject normalized events directly (used by unit tests)."""
        self._all_events = list(events)
        self._events = [
            e for e in events if str(e.get("impact") or "High").strip().lower() == "high"
        ]
        self._last_fetch_ts = time.time()

    def _fetch_first_ok(self, urls: tuple[str, ...]) -> tuple[list[Any] | None, Exception | None]:
        last_exc: Exception | None = None
        for url in urls:
            try:
                req = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                        "Accept": "application/json,text/plain,*/*",
                    },
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
                if isinstance(raw, list):
                    return raw, None
            except Exception as exc:
                last_exc = exc
                continue
        return None, last_exc

    def refresh_if_stale(self, force: bool = False) -> None:
        now = time.time()
        if not force and self._last_fetch_ts > 0 and (now - self._last_fetch_ts) < self.refresh_interval_sec:
            return
        this_raw, err1 = self._fetch_first_ok(FF_CALENDAR_URLS)
        next_raw, err2 = self._fetch_first_ok(FF_NEXTWEEK_URLS)
        combined: list[Any] = []
        seen_keys: set[tuple[str, str, str]] = set()
        for batch in (this_raw or [], next_raw or []):
            for item in batch:
                if not isinstance(item, dict):
                    continue
                key = (
                    str(item.get("title") or "").strip(),
                    str(item.get("country") or "").strip().upper(),
                    str(item.get("date") or "").strip(),
                )
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                combined.append(item)
        if combined:
            self._ingest_raw_calendar(combined)
            self._save_disk_cache(combined)
            self._last_fetch_ts = now
            self._last_error = None
            logger.info(
                "EconomicNewsShield loaded %d total events (%d High-impact) across this+next week.",
                len(self._all_events),
                len(self._events),
            )
            return
        # Fail open & retry in 2 minutes instead of locking out for 3 hours on transient 429/network error
        self._last_fetch_ts = now - self.refresh_interval_sec + 120.0
        last_exc = err1 or err2
        self._last_error = str(last_exc) if last_exc else "Empty calendar response"
        logger.warning("EconomicNewsShield refresh failed (retrying in 2m): %s", self._last_error)

    def check_symbol(self, symbol: str, now_epoch: int | None = None) -> tuple[bool, str | None]:
        """Return `(allowed, block_reason)` for placing a new entry on `symbol`."""
        currencies, macro_only = _currencies_for_symbol(symbol)
        if not currencies or not self._events:
            return (True, None)

        now_ep = int(now_epoch if now_epoch is not None else time.time())
        for ev in self._events:
            if ev.get("currency") not in currencies:
                continue
            title = str(ev.get("title") or "High-Impact News")
            if macro_only:
                t_low = title.lower()
                if not any(kw in t_low for kw in CRYPTO_MACRO_KEYWORDS):
                    continue
            ev_ep = int(ev["epoch"])
            if (ev_ep - self.window_before_sec) <= now_ep <= (ev_ep + self.window_after_sec):
                delta_min = round((ev_ep - now_ep) / 60.0)
                when_txt = f"in {delta_min}m" if delta_min > 0 else (f"{abs(delta_min)}m ago" if delta_min < 0 else "NOW")
                return (False, f"NEWS_SHIELD ({ev['currency']} {title} {when_txt})")
        return (True, None)

    def get_post_news_events(
        self,
        symbol: str,
        now_epoch: int | None = None,
        min_after_min: int = 10,
        max_after_min: int = 90,
    ) -> list[dict[str, Any]]:
        """Return high-impact events for `symbol` currently inside the post-news continuation window."""
        currencies, _ = _currencies_for_symbol(symbol)
        if not currencies or not self._events:
            return []
        now_ep = int(now_epoch if now_epoch is not None else time.time())
        min_sec = max(1, int(min_after_min)) * 60
        max_sec = max(min_sec + 60, int(max_after_min) * 60)
        matches: list[dict[str, Any]] = []
        for ev in self._events:
            if ev.get("currency") not in currencies:
                continue
            ev_ep = int(ev["epoch"])
            elapsed = now_ep - ev_ep
            if min_sec <= elapsed <= max_sec:
                matches.append({**ev, "elapsed_min": round(elapsed / 60.0, 1)})
        matches.sort(key=lambda e: int(e["epoch"]), reverse=True)
        return matches

    def get_calendar_summary(
        self,
        now_epoch: int | None = None,
        limit: int = 30,
        include_impacts: tuple[str, ...] = ("High", "Medium", "Low"),
    ) -> list[dict[str, Any]]:
        """Return upcoming & recent (-90m) Low/Medium/High economic events for calendar display."""
        now_ep = int(now_epoch if now_epoch is not None else time.time())
        cutoff_past = now_ep - max(self.window_after_sec, 90 * 60)
        allowed = {imp.lower() for imp in include_impacts}
        source = self._all_events if self._all_events else self._events
        out: list[dict[str, Any]] = []
        for ev in source:
            imp = str(ev.get("impact") or "High").capitalize()
            if imp.lower() not in allowed:
                continue
            ep = int(ev["epoch"])
            if ep >= cutoff_past:
                elapsed_min = round((now_ep - ep) / 60.0, 1)
                is_high = imp == "High"
                out.append(
                    {
                        "currency": ev["currency"],
                        "title": ev["title"],
                        "impact": imp,
                        "epoch": ep,
                        "forecast": ev.get("forecast", ""),
                        "previous": ev.get("previous", ""),
                        "actual": ev.get("actual", ""),
                        "elapsed_min": elapsed_min,
                        "active_now": is_high and (ep - self.window_before_sec) <= now_ep <= (ep + self.window_after_sec),
                        "post_news_window": is_high and (10.0 <= elapsed_min <= 90.0),
                    }
                )
                if len(out) >= limit:
                    break
        return out

    def get_upcoming_summary(self, now_epoch: int | None = None, limit: int = 5) -> list[dict[str, Any]]:
        return self.get_calendar_summary(now_epoch=now_epoch, limit=limit, include_impacts=("High",))
