from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Callable

import pandas as pd
import websockets

from src.config import DerivConfig

logger = logging.getLogger(__name__)

GRANULARITY_SECONDS: dict[str, int] = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
}


class DerivAPIError(RuntimeError):
    """Raised when Deriv WebSocket returns an API error."""


class DerivCandleFetcher:
    """Async historical OHLC candle fetcher for the Deriv Official WebSocket API.

    Uses `ticks_history` with `style="candles"` and backward pagination
    (`end = oldest_epoch - 1`) to retrieve multi-month datasets cleanly.
    """

    def __init__(self, config: DerivConfig | None = None) -> None:
        self.config = config or DerivConfig()

    @property
    def endpoint(self) -> str:
        if self.config.app_id is not None and "app_id=" not in self.config.ws_url:
            sep = "&" if "?" in self.config.ws_url else "?"
            return f"{self.config.ws_url}{sep}app_id={self.config.app_id}"
        return self.config.ws_url

    async def fetch_candles(
        self,
        symbol: str,
        timeframe: str = "M5",
        start_epoch: int | None = None,
        end_epoch: int | None = None,
        months: int = 6,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> pd.DataFrame:
        """Fetch historical OHLC candles for `symbol` and return an ascending DataFrame.

        Columns: `epoch`, `open`, `high`, `low`, `close`, `close_epoch`.
        """
        if timeframe not in GRANULARITY_SECONDS:
            raise ValueError(
                f"Unsupported timeframe '{timeframe}'. Valid: {sorted(GRANULARITY_SECONDS)}"
            )

        granularity = GRANULARITY_SECONDS[timeframe]
        now_epoch = int(time.time())
        target_end = end_epoch if end_epoch is not None else now_epoch
        # Align to the last fully closed candle boundary
        target_end = (target_end // granularity) * granularity - 1
        target_start = (
            start_epoch
            if start_epoch is not None
            else target_end - int(months * 30 * 86400)
        )

        all_candles: dict[int, dict[str, float | int]] = {}
        cursor_end: int | str = target_end
        batch_num = 0

        async with websockets.connect(
            self.endpoint,
            ping_interval=20,
            ping_timeout=20,
            max_size=10 * 1024 * 1024,
        ) as ws:
            while True:
                batch_num += 1
                candles = await self._request_batch(
                    ws=ws,
                    symbol=symbol,
                    granularity=granularity,
                    end_epoch=cursor_end,
                    count=self.config.request_count,
                )

                if not candles:
                    break

                new_count = 0
                oldest_epoch = None
                for c in candles:
                    ep = int(c["epoch"])
                    if oldest_epoch is None or ep < oldest_epoch:
                        oldest_epoch = ep
                    if ep < target_start or ep > target_end:
                        continue
                    if ep not in all_candles:
                        all_candles[ep] = {
                            "epoch": ep,
                            "open": float(c["open"]),
                            "high": float(c["high"]),
                            "low": float(c["low"]),
                            "close": float(c["close"]),
                            "close_epoch": ep + granularity,
                        }
                        new_count += 1

                if progress_cb is not None:
                    progress_cb(batch_num, len(all_candles))

                if oldest_epoch is None or oldest_epoch <= target_start:
                    break

                next_end = oldest_epoch - 1
                if isinstance(cursor_end, int) and next_end >= cursor_end:
                    break
                if new_count == 0 and oldest_epoch <= target_start:
                    break

                cursor_end = next_end
                await asyncio.sleep(self.config.request_delay_sec)

        if not all_candles:
            return pd.DataFrame(
                columns=["epoch", "open", "high", "low", "close", "close_epoch"]
            )

        df = pd.DataFrame(all_candles.values())
        df = df.sort_values("epoch").reset_index(drop=True)
        # Drop any candle whose close_epoch is in the future (unclosed live bar)
        df = df[df["close_epoch"] <= now_epoch].reset_index(drop=True)
        return df

    async def _request_batch(
        self,
        ws: websockets.ClientConnection,
        symbol: str,
        granularity: int,
        end_epoch: int | str,
        count: int,
    ) -> list[dict]:
        payload = {
            "ticks_history": symbol,
            "adjust_start_time": 1,
            "count": count,
            "end": str(end_epoch),
            "granularity": granularity,
            "style": "candles",
        }

        for attempt in range(1, self.config.max_retries + 1):
            try:
                await ws.send(json.dumps(payload))
                raw_msg = await asyncio.wait_for(ws.recv(), timeout=30.0)
                data = json.loads(raw_msg)
                if "error" in data:
                    err = data["error"]
                    code = err.get("code", "Unknown")
                    msg = err.get("message", str(err))
                    # Rate-limit or transient server errors -> backoff & retry
                    if code in {"RateLimit", "WrongResponse", "MarketIsClosed"} and attempt < self.config.max_retries:
                        wait = min(5.0 * attempt, 30.0)
                        logger.warning("Deriv API %s (%s). Retrying in %.1fs...", code, msg, wait)
                        await asyncio.sleep(wait)
                        continue
                    raise DerivAPIError(f"Deriv API error [{code}]: {msg}")

                return data.get("candles", [])
            except (asyncio.TimeoutError, websockets.ConnectionClosed) as exc:
                if attempt >= self.config.max_retries:
                    raise DerivAPIError(f"Failed after {attempt} attempts: {exc}") from exc
                wait = min(2.0 ** attempt, 15.0)
                logger.warning("WebSocket issue (%s). Retrying in %.1fs...", exc, wait)
                await asyncio.sleep(wait)
        return []


def fetch_candles_sync(
    symbol: str,
    timeframe: str = "M5",
    months: int = 6,
    config: DerivConfig | None = None,
    progress_cb: Callable[[int, int], None] | None = None,
) -> pd.DataFrame:
    """Synchronous convenience wrapper around `DerivCandleFetcher.fetch_candles`."""
    fetcher = DerivCandleFetcher(config=config)
    return asyncio.run(
        fetcher.fetch_candles(
            symbol=symbol,
            timeframe=timeframe,
            months=months,
            progress_cb=progress_cb,
        )
    )
