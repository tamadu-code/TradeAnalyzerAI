from __future__ import annotations

import io
import logging
from typing import Any

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle

from src.live.notifier import friendly_direction, friendly_symbol

logger = logging.getLogger(__name__)

FRIENDLY_STRATEGIES: dict[str, str] = {
    "mt5_trendline": "MT5 Trendlines",
    "mt5_mean_reversion": "MT5 BB + RSI",
    "mt5_squeeze_macd": "MT5 Squeeze + MACD",
    "mt5_supertrend": "SuperTrend",
    "mt5_donchian_breakout": "Donchian Breakout",
    "h4_breakout_retest": "H4 Breakout & Retest",
    "forex_trend_pullback": "Trend Pullback",
    "forex_asian_breakout": "Asian Breakout",
    "lsf": "L.S.F. Smart Money",
}


def _dec_for(symbol: str) -> int:
    s = str(symbol or "")
    if s.endswith("JPY"):
        return 3
    if s == "R_50":
        return 4
    if s == "frxXAUUSD" or s.startswith("cry") or s in ("R_100", "R_75", "1HZ100V", "1HZ75V", "1HZ50V", "1HZ25V", "JD50"):
        return 2
    if s.startswith("frx"):
        return 5
    return 3


def _calc_ema(values: np.ndarray, period: int) -> np.ndarray:
    n = len(values)
    out = np.full(n, np.nan, dtype=float)
    if n < period:
        return out
    k = 2.0 / (period + 1.0)
    ema = float(np.mean(values[:period]))
    out[period - 1] = ema
    for i in range(period, n):
        ema = float(values[i]) * k + ema * (1.0 - k)
        out[i] = ema
    return out


def _calc_bollinger(closes: np.ndarray, period: int = 20, mult: float = 2.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(closes)
    mid = np.full(n, np.nan, dtype=float)
    up = np.full(n, np.nan, dtype=float)
    lo = np.full(n, np.nan, dtype=float)
    if n < period:
        return up, mid, lo
    for i in range(period - 1, n):
        w = closes[i - period + 1 : i + 1]
        m = float(np.mean(w))
        sd = float(np.std(w))
        mid[i] = m
        up[i] = m + mult * sd
        lo[i] = m - mult * sd
    return up, mid, lo


def _calc_supertrend(
    highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int = 10, mult: float = 3.0
) -> tuple[np.ndarray, np.ndarray]:
    n = len(closes)
    line = np.full(n, np.nan, dtype=float)
    dirs = np.zeros(n, dtype=int)
    if n <= period + 1:
        return line, dirs

    tr = np.zeros(n, dtype=float)
    tr[0] = highs[0] - lows[0]
    for i in range(1, n):
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))

    atr = float(np.mean(tr[:period]))
    final_u = 0.0
    final_l = 0.0
    d = 1
    for i in range(period, n):
        atr = (atr * (period - 1) + tr[i]) / period
        hl2 = 0.5 * (highs[i] + lows[i])
        bu = hl2 + mult * atr
        bl = hl2 - mult * atr
        if i == period:
            final_u, final_l = bu, bl
            d = 1 if closes[i] >= hl2 else -1
        else:
            prev_c = closes[i - 1]
            final_u = bu if (bu < final_u or prev_c > final_u) else final_u
            final_l = bl if (bl > final_l or prev_c < final_l) else final_l
            if d == 1 and closes[i] < final_l:
                d = -1
            elif d == -1 and closes[i] > final_u:
                d = 1
        dirs[i] = d
        line[i] = final_l if d == 1 else final_u
    return line, dirs


def _calc_rsi(closes: np.ndarray, period: int = 14) -> np.ndarray:
    n = len(closes)
    out = np.full(n, np.nan, dtype=float)
    if n <= period:
        return out
    diffs = np.diff(closes)
    gains = np.where(diffs > 0, diffs, 0.0)
    losses = np.where(diffs < 0, -diffs, 0.0)
    ag = float(np.mean(gains[:period]))
    al = float(np.mean(losses[:period]))
    out[period] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(period + 1, n):
        ag = (ag * (period - 1) + float(gains[i - 1])) / period
        al = (al * (period - 1) + float(losses[i - 1])) / period
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    return out


def _calc_macd(closes: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    ema12 = _calc_ema(closes, 12)
    ema26 = _calc_ema(closes, 26)
    macd = ema12 - ema26
    n = len(closes)
    sig = np.full(n, np.nan, dtype=float)
    valid_idx = np.where(~np.isnan(macd))[0]
    if len(valid_idx) >= 9:
        start = valid_idx[0]
        s_vals = _calc_ema(macd[start:], 9)
        sig[start:] = s_vals
    hist = macd - sig
    return macd, sig, hist


def _strategy_flags(primary: str | None, secondary: str | None = None) -> dict[str, bool]:
    flags = {"tl": False, "ema": False, "bb": False, "st": False, "rsi": False, "macd": False, "zones": False}

    def _apply(strat: str | None, is_primary: bool) -> None:
        s = str(strat or "").strip().lower()
        if s == "mt5_trendline":
            flags["tl"] = True
            flags["ema"] = True
        elif s == "mt5_mean_reversion":
            flags["bb"] = True
            if is_primary or not flags["macd"]:
                flags["rsi"] = True
        elif s == "mt5_squeeze_macd":
            flags["bb"] = True
            flags["ema"] = True
            if is_primary or not flags["rsi"]:
                flags["macd"] = True
                if is_primary:
                    flags["rsi"] = False
        elif s == "mt5_supertrend":
            flags["st"] = True
            flags["ema"] = True
        elif s == "h4_breakout_retest":
            flags["zones"] = True
            flags["ema"] = True
            flags["st"] = True
        elif s == "forex_trend_pullback":
            flags["ema"] = True
            flags["st"] = True
        elif s in ("forex_asian_breakout", "lsf"):
            flags["zones"] = True
            flags["ema"] = True

    _apply(primary, True)
    if secondary and str(secondary) != str(primary):
        _apply(secondary, False)
    if not any(flags.values()):
        flags["tl"] = True
        flags["ema"] = True
    return flags


def render_chart_snapshot(
    symbol: str,
    candles: list[dict[str, Any]],
    analysis: dict[str, Any] | None = None,
    direction: str | None = None,
    entry: float | None = None,
    stop_loss: float | None = None,
    take_profit: float | None = None,
    target_rr: float | None = None,
    timeframe: str = "M5",
    visible_bars: int = 65,
    show_strategy: bool = False,
) -> bytes | None:
    """Render a crisp dark-mode MT5 candlestick chart snapshot PNG in memory (~250ms, thread-safe)."""
    try:
        if not candles or len(candles) < 12:
            return None

        epochs = np.array([int(c.get("epoch", c.get("time", 0))) for c in candles], dtype=np.int64)
        opens = np.array([float(c["open"]) for c in candles], dtype=float)
        highs = np.array([float(c["high"]) for c in candles], dtype=float)
        lows = np.array([float(c["low"]) for c in candles], dtype=float)
        closes = np.array([float(c["close"]) for c in candles], dtype=float)

        an = analysis or {}
        strat = str(an.get("strategy") or "lsf")
        sec_strat = an.get("secondary_strategy")
        flags = _strategy_flags(strat, sec_strat)

        # Compute full-history indicators before slicing the last `visible_bars`
        ema20 = _calc_ema(closes, 20) if flags["ema"] else None
        ema50 = _calc_ema(closes, 50) if flags["ema"] else None
        ema200 = _calc_ema(closes, 200) if flags["ema"] else None
        bb_up, bb_mid, bb_lo = _calc_bollinger(closes, 20, 2.0) if flags["bb"] else (None, None, None)
        st_line, st_dir = _calc_supertrend(highs, lows, closes, 10, 3.0) if flags["st"] else (None, None)
        rsi_vals = _calc_rsi(closes, 14) if flags["rsi"] else None
        macd_l, macd_s, macd_h = _calc_macd(closes) if flags["macd"] else (None, None, None)

        n_total = len(closes)
        start = max(0, n_total - max(25, int(visible_bars)))
        vis_n = n_total - start
        xs = np.arange(vis_n, dtype=float)
        v_ep = epochs[start:]
        v_o, v_h, v_l, v_c = opens[start:], highs[start:], lows[start:], closes[start:]

        show_osc = bool(flags["rsi"] or flags["macd"])
        bg = "#0B0E11"
        surf = "#131722"
        grid_col = "#1E2534"
        txt_col = "#E6EDF3"
        mut_col = "#848E9C"
        green = "#26A69A"
        red = "#F23645"
        blue = "#2979FF"
        amber = "#F59E0B"
        purple = "#A855F7"

        fig = Figure(figsize=(9.6, 5.8 if show_osc else 5.1), dpi=115, facecolor=bg)
        FigureCanvasAgg(fig)
        if show_osc:
            gs = fig.add_gridspec(2, 1, height_ratios=[3.6, 1.25], hspace=0.08, left=0.03, right=0.88, top=0.87, bottom=0.06)
            ax = fig.add_subplot(gs[0])
            ax_osc = fig.add_subplot(gs[1], sharex=ax)
        else:
            gs = fig.add_gridspec(1, 1, left=0.03, right=0.88, top=0.87, bottom=0.07)
            ax = fig.add_subplot(gs[0])
            ax_osc = None

        for a in (ax, ax_osc):
            if a is None:
                continue
            a.set_facecolor(bg)
            a.yaxis.tick_right()
            a.tick_params(colors=mut_col, labelsize=8.5, length=0)
            a.grid(True, color=grid_col, linestyle=":", linewidth=0.75, alpha=0.85)
            for sp in a.spines.values():
                sp.set_color("#232A38")
                sp.set_linewidth(0.8)

        # 1. Candlesticks
        for i in range(vis_n):
            up = v_c[i] >= v_o[i]
            col = green if up else red
            ax.plot([xs[i], xs[i]], [v_l[i], v_h[i]], color=col, linewidth=1.0, zorder=3)
            body_lo = min(v_o[i], v_c[i])
            body_h = max(abs(v_c[i] - v_o[i]), (float(np.max(v_h) - np.min(v_l)) * 0.0025))
            ax.add_patch(
                Rectangle((xs[i] - 0.34, body_lo), 0.68, body_h, facecolor=col, edgecolor=col, linewidth=0.5, zorder=4)
            )

        # 2. Overlays
        if ema20 is not None:
            ax.plot(xs, ema20[start:], color=blue, linewidth=1.15, alpha=0.92, label="EMA 20", zorder=5)
        if ema50 is not None:
            ax.plot(xs, ema50[start:], color=amber, linewidth=1.15, alpha=0.92, label="EMA 50", zorder=5)
        if ema200 is not None and not np.all(np.isnan(ema200[start:])):
            ax.plot(xs, ema200[start:], color=purple, linewidth=1.15, alpha=0.85, label="EMA 200", zorder=5)
        if bb_up is not None and bb_lo is not None and bb_mid is not None:
            ax.plot(xs, bb_up[start:], color=blue, linewidth=0.95, linestyle="--", alpha=0.65, zorder=4)
            ax.plot(xs, bb_mid[start:], color=mut_col, linewidth=0.85, linestyle="--", alpha=0.55, zorder=4)
            ax.plot(xs, bb_lo[start:], color=blue, linewidth=0.95, linestyle="--", alpha=0.65, zorder=4)
            ax.fill_between(xs, bb_lo[start:], bb_up[start:], color=blue, alpha=0.05, zorder=2)
        if st_line is not None and st_dir is not None:
            v_st = st_line[start:]
            v_sd = st_dir[start:]
            for i in range(1, vis_n):
                if not np.isnan(v_st[i - 1]) and not np.isnan(v_st[i]) and v_sd[i] == v_sd[i - 1] and v_sd[i] != 0:
                    ax.plot(
                        [xs[i - 1], xs[i]],
                        [v_st[i - 1], v_st[i]],
                        color=green if v_sd[i] == 1 else red,
                        linewidth=1.8,
                        zorder=5,
                    )

        # Automated Trendlines (snapped to visible window)
        if flags["tl"] and an.get("trendlines"):
            for tl in an["trendlines"]:
                try:
                    t1 = int(tl["p1_epoch"])
                    te = int(tl["end_epoch"])
                    if te < int(v_ep[0]) or t1 > int(v_ep[-1]):
                        continue
                    i1 = int(np.argmin(np.abs(v_ep - t1)))
                    ie = int(np.argmin(np.abs(v_ep - te)))
                    if ie > i1:
                        col = green if str(tl.get("kind", "")).upper() == "SUPPORT" else red
                        ax.plot([i1, ie], [float(tl["p1_price"]), float(tl["end_price"])], color=col, linewidth=1.9, zorder=6)
                except Exception:
                    continue

        # Key Price Zones
        if flags["zones"] and an.get("liquidity_pools"):
            lo_vis, hi_vis = float(np.min(v_l)), float(np.max(v_h))
            span = max(hi_vis - lo_vis, 1e-6)
            for pool in an["liquidity_pools"][:6]:
                try:
                    p = float(pool["price"])
                    if lo_vis - span * 0.25 <= p <= hi_vis + span * 0.25:
                        ax.axhline(p, color=amber, linewidth=0.9, linestyle="--", alpha=0.65, zorder=2)
                except Exception:
                    continue

        # 3. Current Price + Trade Levels (Entry / SL / TP)
        dec = _dec_for(symbol)
        last_px = float(v_c[-1])
        ax.axhline(last_px, color=mut_col, linewidth=0.75, linestyle=":", alpha=0.7, zorder=2)

        def _draw_level(price: float | None, label: str, col: str) -> None:
            if price is None or not np.isfinite(price) or price <= 0:
                return
            ax.axhline(price, color=col, linewidth=1.35, linestyle="--", alpha=0.92, zorder=7)
            ax.text(
                vis_n + 0.4,
                price,
                f" {label} {price:.{dec}f}",
                color="#FFFFFF",
                fontsize=7.8,
                fontweight="bold",
                va="center",
                ha="left",
                bbox={"facecolor": col, "edgecolor": "none", "boxstyle": "round,pad=0.22"},
                zorder=9,
                clip_on=False,
            )

        _draw_level(entry, "ENTRY", blue)
        _draw_level(stop_loss, "SL", red)
        tp_lbl = f"TP 1:{target_rr:g}" if target_rr else "TP"
        _draw_level(take_profit, tp_lbl, green)

        # Smart Y-limits that frame candles cleanly while including nearby Entry/SL/TP
        y_pts = [float(np.min(v_l)), float(np.max(v_h))]
        for lvl in (entry, stop_loss, take_profit):
            if lvl is not None and np.isfinite(lvl) and lvl > 0:
                y_pts.append(float(lvl))
        y_lo, y_hi = min(y_pts), max(y_pts)
        pad = max((y_hi - y_lo) * 0.10, abs(last_px) * 0.0002)
        ax.set_ylim(y_lo - pad, y_hi + pad)
        ax.set_xlim(-1.0, vis_n + 1.5)
        ax.set_xticks([])

        # 4. Oscillator sub-pane (RSI or MACD)
        if ax_osc is not None:
            if flags["rsi"] and rsi_vals is not None:
                ax_osc.plot(xs, rsi_vals[start:], color=purple, linewidth=1.4, zorder=4)
                ax_osc.axhline(70, color=red, linewidth=0.8, linestyle="--", alpha=0.55)
                ax_osc.axhline(30, color=green, linewidth=0.8, linestyle="--", alpha=0.55)
                ax_osc.set_ylim(10, 90)
                ax_osc.text(0.01, 0.80, "RSI (14)", transform=ax_osc.transAxes, color=purple, fontsize=8, fontweight="bold")
            elif flags["macd"] and macd_h is not None and macd_l is not None and macd_s is not None:
                vh = macd_h[start:]
                bar_cols = [green if (not np.isnan(v) and v >= 0) else red for v in vh]
                ax_osc.bar(xs, np.nan_to_num(vh, nan=0.0), width=0.65, color=bar_cols, alpha=0.68, zorder=3)
                ax_osc.plot(xs, macd_l[start:], color=blue, linewidth=1.1, zorder=4)
                ax_osc.plot(xs, macd_s[start:], color=amber, linewidth=1.1, zorder=4)
                ax_osc.axhline(0, color=mut_col, linewidth=0.6, alpha=0.5)
                ax_osc.text(0.01, 0.80, "MACD (12, 26, 9)", transform=ax_osc.transAxes, color=blue, fontsize=8, fontweight="bold")
            ax_osc.set_xticks([])

        # 5. Top MT5 Header Banner
        sym_name = friendly_symbol(symbol)
        strat_lbl = FRIENDLY_STRATEGIES.get(strat, strat)
        if sec_strat and sec_strat != strat:
            strat_lbl = f"{strat_lbl} + {FRIENDLY_STRATEGIES.get(str(sec_strat), str(sec_strat))}"
        h4_b = str(an.get("h4_bias") or "NEUTRAL").upper()
        h1_b = str(an.get("h1_bias") or "NEUTRAL").upper()
        h4_txt = "UP" if h4_b == "LONG" else ("DOWN" if h4_b == "SHORT" else "FLAT")
        h1_txt = "UP" if h1_b == "LONG" else ("DOWN" if h1_b == "SHORT" else "FLAT")
        ind = an.get("indicators") or {}
        ind_verdict = str(ind.get("verdict") or "NEUTRAL")
        ind_votes = (
            f"{ind.get('bull_votes', 0)}/{ind.get('total_votes', 5)}"
            if "BUY" in ind_verdict
            else (f"{ind.get('bear_votes', 0)}/{ind.get('total_votes', 5)}" if "SELL" in ind_verdict else "")
        )
        dir_prefix = f"{friendly_direction(direction)} · " if direction else ""
        fig.text(
            0.03,
            0.945,
            f"{dir_prefix}{sym_name} · {timeframe}   ({last_px:.{dec}f})",
            color=txt_col,
            fontsize=12.5,
            fontweight="bold",
        )
        strat_banner = f"Strategy: {strat_lbl}" if show_strategy else "Engine: TradeAnalyzerAI Engine"
        fig.text(
            0.03,
            0.902,
            f"{strat_banner}   |   4H: {h4_txt} · 1H: {h1_txt}   |   Indicators: {ind_verdict} {ind_votes}".strip(),
            color=mut_col,
            fontsize=9.2,
            fontweight="semibold",
        )
        fig.text(
            0.97,
            0.945,
            "TradeAnalyzerAI",
            color=blue,
            fontsize=10.0,
            fontweight="bold",
            ha="right",
        )

        buf = io.BytesIO()
        fig.savefig(buf, format="png", facecolor=bg, dpi=115)
        return buf.getvalue()
    except Exception as exc:
        logger.warning("Chart snapshot render failed for %s: %s", symbol, exc)
        return None
