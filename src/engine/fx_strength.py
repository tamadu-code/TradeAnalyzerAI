from __future__ import annotations

from typing import Any

from src.models import Direction

FX_MATRIX_PAIRS: tuple[tuple[str, str, str], ...] = (
    ("frxEURUSD", "EUR", "USD"),
    ("frxGBPUSD", "GBP", "USD"),
    ("frxUSDJPY", "USD", "JPY"),
    ("frxEURJPY", "EUR", "JPY"),
    ("frxGBPJPY", "GBP", "JPY"),
)


def compute_fx_currency_strength(scanners: dict[str, Any]) -> dict[str, Any]:
    """Compute real-time BabyPips MarketMilk-style currency strength scores (0-100) for USD/EUR/GBP/JPY.

    Uses live H4/H1 trend bias & M15 RSI across the 5 active FX cross/major pairs without
    requiring any paid external API.
    """
    scores: dict[str, list[float]] = {"USD": [], "EUR": [], "GBP": [], "JPY": []}
    active_pairs = 0

    for sym, base, quote in FX_MATRIX_PAIRS:
        sc = scanners.get(sym)
        if sc is None or not getattr(sc.status, "warmed_up", False):
            continue
        active_pairs += 1
        h4 = str(getattr(sc.status, "h4_bias", "NEUTRAL") or "NEUTRAL").upper()
        h1 = str(getattr(sc.status, "h1_bias", "NEUTRAL") or "NEUTRAL").upper()
        rsi = getattr(sc.status, "m15_rsi", None)

        # Pair score in [-1.0, +1.0]: positive favors BASE, negative favors QUOTE
        pair_score = 0.0
        if h4 == "LONG":
            pair_score += 0.45
        elif h4 == "SHORT":
            pair_score -= 0.45
        if h1 == "LONG":
            pair_score += 0.35
        elif h1 == "SHORT":
            pair_score -= 0.35
        if rsi is not None:
            pair_score += max(-0.20, min(0.20, (float(rsi) - 50.0) / 100.0))

        scores[base].append(pair_score)
        scores[quote].append(-pair_score)

    currencies: dict[str, int] = {}
    for ccy, vals in scores.items():
        if not vals:
            currencies[ccy] = 50
        else:
            avg = sum(vals) / len(vals)  # in [-1.0, +1.0]
            currencies[ccy] = max(0, min(100, int(round(50.0 + avg * 50.0))))

    ranked = sorted(currencies.items(), key=lambda kv: kv[1], reverse=True)
    return {
        "ready": active_pairs >= 3,
        "active_pairs": active_pairs,
        "currencies": currencies,
        "strongest": ranked[0][0] if ranked else None,
        "weakest": ranked[-1][0] if ranked else None,
        "ranked": [{"currency": c, "score": s} for c, s in ranked],
    }


def check_fx_strength_alignment(
    symbol: str,
    direction: Direction | str,
    strength_snapshot: dict[str, Any],
    *,
    min_spread_pts: int = 8,
) -> tuple[bool, str | None]:
    """Allow FX trade only when Base vs Quote currency strength does not contradict direction.

    - Fail-open if < 3 FX pairs are warmed up or symbol is not a supported FX pair.
    - Blocks choppy or counter-strength trades where the weaker currency is being bought.
    """
    if not strength_snapshot.get("ready"):
        return (True, None)
    s = str(symbol or "").strip()
    if not s.startswith("frx") or len(s) < 9:
        return (True, None)
    base = s[3:6].upper()
    quote = s[6:9].upper()
    ccys = strength_snapshot.get("currencies") or {}
    if base not in ccys or quote not in ccys:
        return (True, None)

    b_sc = int(ccys[base])
    q_sc = int(ccys[quote])
    diff = b_sc - q_sc
    d_up = direction.value if isinstance(direction, Direction) else str(direction).upper()

    if d_up == "LONG" and diff < min_spread_pts:
        return (
            False,
            f"FX_STRENGTH_BLOCK ({base} {b_sc} vs {quote} {q_sc} · need {base} stronger by +{min_spread_pts})",
        )
    if d_up == "SHORT" and (-diff) < min_spread_pts:
        return (
            False,
            f"FX_STRENGTH_BLOCK ({quote} {q_sc} vs {base} {b_sc} · need {quote} stronger by +{min_spread_pts})",
        )
    return (True, None)
