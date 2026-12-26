from __future__ import annotations

import asyncio
import json
import logging
import random
from collections import deque
from typing import Any

import websockets

logger = logging.getLogger(__name__)

GRANULARITY_SECONDS: dict[str, int] = {
    "M5": 300,
    "M15": 900,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
}


def _resample_bars(m5_bars: list[dict[str, Any]], step: int) -> list[dict[str, Any]]:
    """Aggregate sorted M5 bars (`{time, open, high, low, close}`) into any >=M5 timeframe."""
    if not m5_bars:
        return []
    if step <= 300:
        return list(m5_bars)
    out: list[dict[str, Any]] = []
    cur_bucket: int | None = None
    cur_bar: dict[str, Any] | None = None
    for b in m5_bars:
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


class DerivStreamHub:
    """Single shared Deriv WebSocket hub for ALL market scanners AND ALL user charts.

    Replaces 13+ separate Deriv WebSocket connections (which triggered `HTTP 429`) with ONE
    persistent connection, fanning out live M5 ticks in-memory to every scanner and every
    connected Web/Android chart client in <1ms.
    """

    def __init__(self, ws_url: str) -> None:
        self.ws_url = ws_url
        self._scanners: dict[str, Any] = {}
        self._m5_bars: dict[str, deque[dict[str, Any]]] = {}
        self._h1_seed: dict[str, list[dict[str, Any]]] = {}
        self._live_prices: dict[str, float] = {}
        # Chart subscribers: symbol -> {id(q): (timeframe, step_sec, asyncio.Queue, current_bar_ref)}
        self._chart_subs: dict[str, dict[int, tuple[str, int, asyncio.Queue[dict[str, Any]], dict[str, Any]]]] = {}
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._ws: Any = None
        self._req_seq = 1000
        self._pending_req_meta: dict[int, tuple[str, str]] = {}  # req_id -> (kind, symbol)
        self._subscribed_symbols: set[str] = set()
        self._connected = False

    @property
    def connected(self) -> bool:
        return self._connected

    def register_scanner(self, scanner: Any) -> None:
        sym = str(scanner.symbol)
        self._scanners[sym] = scanner
        buf = self._m5_bars.setdefault(sym, deque(maxlen=2500))
        scanner.status.running = True
        # If the hub already has buffered M5 candles in RAM (e.g. after a Learning Engine hot-swap),
        # warm up the new scanner instance immediately so it never gets stuck at 4H/1H FLAT.
        if not scanner.status.warmed_up and len(buf) >= 20:
            raw_m5 = [
                {
                    "epoch": int(b["time"]),
                    "open": float(b["open"]),
                    "high": float(b["high"]),
                    "low": float(b["low"]),
                    "close": float(b["close"]),
                }
                for b in list(buf)
            ]
            try:
                scanner.warmup_from_candles(raw_m5, h1_raw_candles=self._h1_seed.get(sym))
            except Exception as exc:
                logger.warning("DerivStreamHub instant warmup failed for %s: %s", sym, exc)
        if self._connected and self._ws is not None and sym not in self._subscribed_symbols:
            asyncio.create_task(self._subscribe_symbol(self._ws, sym, scanner))

    def unregister_scanner(self, symbol: str) -> None:
        self._scanners.pop(symbol, None)

    def get_live_price(self, symbol: str) -> float | None:
        px = self._live_prices.get(symbol)
        if px is not None:
            return px
        sc = self._scanners.get(symbol)
        return float(sc.status.last_price) if (sc is not None and sc.status.last_price is not None) else None

    def get_chart_history(self, symbol: str, timeframe: str = "M15", limit: int = 1000) -> list[dict[str, Any]]:
        tf = timeframe.upper()
        step = GRANULARITY_SECONDS.get(tf, 300)
        m5 = list(self._m5_bars.get(symbol) or [])
        if not m5:
            sc = self._scanners.get(symbol)
            if sc is not None:
                raw = sc.get_recent_m5_dicts(limit=300)
                m5 = [
                    {
                        "time": int(c["epoch"]),
                        "open": float(c["open"]),
                        "high": float(c["high"]),
                        "low": float(c["low"]),
                        "close": float(c["close"]),
                    }
                    for c in raw
                ]
        if step >= 3600 and self._h1_seed.get(symbol):
            # Combine deeper H1 seed bars older than M5 window so H1/H4/D1 charts have rich history
            first_m5_t = int(m5[0]["time"]) if m5 else 10**12
            h1_pre = [
                {
                    "time": int(c["epoch"]),
                    "open": float(c["open"]),
                    "high": float(c["high"]),
                    "low": float(c["low"]),
                    "close": float(c["close"]),
                }
                for c in self._h1_seed[symbol]
                if int(c["epoch"]) < first_m5_t
            ]
            m5_as_h1 = _resample_bars(m5, 3600)
            merged_h1 = h1_pre + m5_as_h1
            bars = _resample_bars(merged_h1, step) if step > 3600 else merged_h1
        else:
            bars = _resample_bars(m5, step)
        return bars[-limit:]

    def subscribe_chart(
        self, symbol: str, timeframe: str = "M15"
    ) -> tuple[asyncio.Queue[dict[str, Any]], Any]:
        tf = timeframe.upper()
        step = GRANULARITY_SECONDS.get(tf, 300)
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        hist = self.get_chart_history(symbol, tf)
        cur_state: dict[str, Any] = {"bar": dict(hist[-1]) if hist else None}
        entry = (tf, step, q, cur_state)
        sub_id = id(q)
        self._chart_subs.setdefault(symbol, {})[sub_id] = entry
        return q, sub_id

    def unsubscribe_chart(self, symbol: str, entry: Any) -> None:
        subs = self._chart_subs.get(symbol)
        if subs:
            subs.pop(entry, None)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop(), name="deriv-shared-stream-hub")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._connected = False
        for sc in self._scanners.values():
            sc.status.running = False

    def _next_req_id(self, kind: str, symbol: str) -> int:
        self._req_seq += 1
        rid = self._req_seq
        self._pending_req_meta[rid] = (kind, symbol)
        if len(self._pending_req_meta) > 500:
            for k in list(self._pending_req_meta.keys())[:200]:
                self._pending_req_meta.pop(k, None)
        return rid

    async def _subscribe_symbol(self, ws: Any, sym: str, scanner: Any) -> None:
        if sym in self._subscribed_symbols:
            return
        self._subscribed_symbols.add(sym)
        # 1. Seed ~400 H1 bars on cold start so H4 EMA(50) & ADX(14) wake up immediately
        if not scanner.status.warmed_up and sym not in self._h1_seed:
            rid_h1 = self._next_req_id("h1_seed", sym)
            await ws.send(
                json.dumps(
                    {
                        "ticks_history": sym,
                        "style": "candles",
                        "granularity": 3600,
                        "count": 400,
                        "end": "latest",
                        "req_id": rid_h1,
                    }
                )
            )
            await asyncio.sleep(0.25)

        # Since we already pre-seed 400 H1 bars (~16.6 days of H1/H4 history), 800 M5 bars (~2.8 days)
        # is fast, lightweight, and never dropped by Deriv WS during 18-market startup bursts.
        req_count = 30 if scanner.status.warmed_up else 800
        rid_m5 = self._next_req_id("m5_sub", sym)
        await ws.send(
            json.dumps(
                {
                    "ticks_history": sym,
                    "style": "candles",
                    "granularity": 300,
                    "count": req_count,
                    "end": "latest",
                    "subscribe": 1,
                    "req_id": rid_m5,
                }
            )
        )

    def _update_m5_buffer(self, sym: str, candles: list[dict[str, Any]]) -> None:
        buf = self._m5_bars.setdefault(sym, deque(maxlen=2500))
        if not buf or len(candles) > 100:
            buf.clear()
            for c in candles:
                buf.append(
                    {
                        "time": int(c["epoch"]),
                        "open": float(c["open"]),
                        "high": float(c["high"]),
                        "low": float(c["low"]),
                        "close": float(c["close"]),
                    }
                )
        else:
            for c in candles:
                t = int(c["epoch"])
                bar = {
                    "time": t,
                    "open": float(c["open"]),
                    "high": float(c["high"]),
                    "low": float(c["low"]),
                    "close": float(c["close"]),
                }
                if not buf or t > buf[-1]["time"]:
                    buf.append(bar)
                elif t == buf[-1]["time"]:
                    buf[-1] = bar
        if buf:
            self._live_prices[sym] = buf[-1]["close"]

    def _fanout_tick(self, sym: str, ohlc: dict[str, Any]) -> None:
        t = int(ohlc.get("open_time") or ohlc.get("epoch") or 0)
        o_px = float(ohlc["open"])
        h_px = float(ohlc["high"])
        l_px = float(ohlc["low"])
        c_px = float(ohlc["close"])
        tick_ep = int(ohlc.get("epoch") or t)
        if t <= 0:
            return
        self._live_prices[sym] = c_px

        # Update shared M5 buffer
        buf = self._m5_bars.setdefault(sym, deque(maxlen=2500))
        m5_bar = {"time": t, "open": o_px, "high": h_px, "low": l_px, "close": c_px}
        if not buf or t > buf[-1]["time"]:
            buf.append(m5_bar)
        elif t == buf[-1]["time"]:
            buf[-1] = m5_bar

        # Push resampled live candle update to every subscribed Chart WebSocket
        subs = self._chart_subs.get(sym)
        if not subs:
            return
        for tf, step, q, cur_state in list(subs.values()):
            bkt = (t // step) * step
            prev = cur_state.get("bar")
            if prev is None or bkt > int(prev["time"]):
                bar_out = {"time": bkt, "open": o_px, "high": h_px, "low": l_px, "close": c_px}
            elif bkt == int(prev["time"]):
                bar_out = {
                    "time": bkt,
                    "open": float(prev["open"]),
                    "high": max(float(prev["high"]), h_px),
                    "low": min(float(prev["low"]), l_px),
                    "close": c_px,
                }
            else:
                continue
            cur_state["bar"] = bar_out
            msg = {"type": "ohlc", "symbol": sym, "timeframe": tf, "candle": bar_out, "tick_epoch": tick_ep}
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(msg)
            except Exception:
                pass

    async def _run_loop(self) -> None:
        backoff_sec = 4.0
        while not self._stop_event.is_set():
            ping_task: asyncio.Task[None] | None = None
            sub_task: asyncio.Task[None] | None = None
            try:
                async with websockets.connect(
                    self.ws_url, ping_interval=20, ping_timeout=20, max_size=16 * 1024 * 1024
                ) as ws:
                    self._ws = ws
                    self._connected = True
                    self._subscribed_symbols.clear()
                    backoff_sec = 4.0
                    logger.info("DerivStreamHub connected (1 shared WS for %d markets)", len(self._scanners))

                    async def _app_ping() -> None:
                        while not self._stop_event.is_set():
                            await asyncio.sleep(20.0)
                            await ws.send(json.dumps({"ping": 1}))

                    async def _subscribe_all() -> None:
                        for sym, sc in list(self._scanners.items()):
                            if self._stop_event.is_set():
                                break
                            sc.status.running = True
                            sc.status.last_error = None
                            try:
                                await self._subscribe_symbol(ws, sym, sc)
                            except Exception as sub_exc:
                                logger.warning("DerivStreamHub subscribe %s error: %s", sym, sub_exc)
                            await asyncio.sleep(0.45)
                        # Self-healing warmup pass: if any open market missed its initial `candles` payload,
                        # request a clean 800-bar history fetch (without re-subscribing) so none stay FLAT.
                        await asyncio.sleep(15.0)
                        for sym, sc in list(self._scanners.items()):
                            if self._stop_event.is_set():
                                break
                            if sc.status.warmed_up or sc.status.last_error:
                                continue
                            try:
                                rid_retry = self._next_req_id("m5_sub", sym)
                                await ws.send(
                                    json.dumps(
                                        {
                                            "ticks_history": sym,
                                            "style": "candles",
                                            "granularity": 300,
                                            "count": 800,
                                            "end": "latest",
                                            "req_id": rid_retry,
                                        }
                                    )
                                )
                                logger.info("DerivStreamHub self-heal warmup requested for %s", sym)
                            except Exception as retry_exc:
                                logger.warning("DerivStreamHub self-heal %s failed: %s", sym, retry_exc)
                            await asyncio.sleep(0.6)

                    ping_task = asyncio.create_task(_app_ping())
                    sub_task = asyncio.create_task(_subscribe_all())

                    async for raw in ws:
                        if self._stop_event.is_set():
                            break
                        data = json.loads(raw)
                        if data.get("msg_type") == "ping" or "pong" in data:
                            continue
                        if "error" in data:
                            err_msg = str((data.get("error") or {}).get("message") or "Deriv error")
                            rid = data.get("req_id")
                            meta = self._pending_req_meta.get(int(rid)) if rid is not None else None
                            if meta:
                                _, err_sym = meta
                                sc = self._scanners.get(err_sym)
                                if sc is not None:
                                    sc.status.last_error = err_msg
                            logger.warning("DerivStreamHub message error (%s): %s", meta, err_msg)
                            continue

                        if "candles" in data:
                            rid = data.get("req_id")
                            meta = self._pending_req_meta.get(int(rid)) if rid is not None else None
                            sym = meta[1] if meta else str((data.get("echo_req") or {}).get("ticks_history") or "")
                            kind = meta[0] if meta else "m5_sub"
                            candles = data.get("candles") or []
                            if kind == "h1_seed":
                                self._h1_seed[sym] = candles
                                continue
                            if sym and candles:
                                self._update_m5_buffer(sym, candles)
                                sc = self._scanners.get(sym)
                                if sc is not None:
                                    if not sc.status.warmed_up:
                                        sc.warmup_from_candles(candles, h1_raw_candles=self._h1_seed.get(sym))
                                    else:
                                        sc.catchup_from_candles(candles)
                                # Refresh any waiting chart clients that connected before initial seed finished
                                for tf, _, q, cur_state in list((self._chart_subs.get(sym) or {}).values()):
                                    if cur_state.get("bar") is None:
                                        hist = self.get_chart_history(sym, tf)
                                        if hist:
                                            cur_state["bar"] = dict(hist[-1])
                                            try:
                                                q.put_nowait({"type": "history", "symbol": sym, "timeframe": tf, "candles": hist})
                                            except Exception:
                                                pass
                        elif "ohlc" in data:
                            ohlc = data["ohlc"]
                            sym = str(ohlc.get("symbol") or "")
                            if not sym:
                                continue
                            self._fanout_tick(sym, ohlc)
                            sc = self._scanners.get(sym)
                            if sc is not None:
                                sc.process_ohlc_tick(ohlc)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._connected = False
                self._ws = None
                logger.warning("DerivStreamHub reconnecting in %.0fs: %s", backoff_sec, exc)
                await asyncio.sleep(backoff_sec + random.uniform(0.2, 1.0))
                backoff_sec = min(30.0, backoff_sec * 1.5)
            finally:
                self._connected = False
                self._ws = None
                for t in (ping_task, sub_task):
                    if t is not None:
                        t.cancel()
                        try:
                            await t
                        except BaseException:
                            pass
