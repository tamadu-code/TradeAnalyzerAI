from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.engine.forex_strategies import IncrementalADX
from src.engine.indicators import IncrementalATR, IncrementalEMA
from src.engine.mt5_strategies import IncrementalBollinger, IncrementalRSI
from src.models import Candle, Direction


@dataclass(frozen=True, slots=True)
class StrengthConfig:
    """Configuration for the deterministic Instrument Strength Engine."""

    min_adx_strong: float = 28.0
    min_adx_building: float = 20.0
    max_adx_exhausted: float = 55.0
    min_atr_expansion: float = 0.70
    max_atr_spike: float = 2.80
    max_spread_to_m5_atr_pct: float = 30.0
    min_scalp_score: int = 70


@dataclass(frozen=True, slots=True)
class InstrumentStrengthSnapshot:
    """Point-in-time strength & regime evaluation for a single trading instrument."""

    symbol: str
    score: int
    regime: str  # STRONG_TREND, BUILDING, CHOPPY, SQUEEZE, HIGH_SPIKE_RISK, WARMING_UP
    direction: Direction
    h1_bias: str
    m15_adx: float | None
    m15_rsi: float | None
    m5_rsi: float | None
    m5_atr: float | None
    atr_expansion_ratio: float | None
    spread_to_atr_pct: float | None
    scalp_ready: bool
    reason: str
    components: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "score": self.score,
            "regime": self.regime,
            "direction": self.direction.value,
            "h1_bias": self.h1_bias,
            "m15_adx": round(self.m15_adx, 1) if self.m15_adx is not None else None,
            "m15_rsi": round(self.m15_rsi, 1) if self.m15_rsi is not None else None,
            "m5_rsi": round(self.m5_rsi, 1) if self.m5_rsi is not None else None,
            "m5_atr": round(self.m5_atr, 5) if self.m5_atr is not None else None,
            "atr_expansion_ratio": (
                round(self.atr_expansion_ratio, 2) if self.atr_expansion_ratio is not None else None
            ),
            "spread_to_atr_pct": (
                round(self.spread_to_atr_pct, 1) if self.spread_to_atr_pct is not None else None
            ),
            "scalp_ready": self.scalp_ready,
            "reason": self.reason,
        }


def _classify_asset_family(symbol: str) -> str:
    up = symbol.upper()
    if up.startswith(("BOOM", "CRASH")):
        return "boom_crash"
    if up.startswith("JD"):
        return "jump"
    if up.startswith(("1HZ", "R_")):
        return "volatility"
    if up.startswith("CRY"):
        return "crypto"
    if up.startswith("FRX"):
        return "forex"
    return "other"


class InstrumentStrengthEvaluator:
    """Zero-lookahead incremental strength & market-regime meter per symbol.

    Combines H1 directional bias, M15 trend strength (ADX 14 + EMA 20/50 + RSI 14 +
    ATR expansion + Bollinger width), and M5 cost/momentum metrics into a 0-100 score
    and an explicit `scalp_ready` gate. Completely isolated from day-trading engines.
    """

    def __init__(
        self,
        symbol: str,
        spread: float = 0.0,
        config: StrengthConfig | None = None,
    ) -> None:
        self.symbol = symbol
        self.asset_family = _classify_asset_family(symbol)
        self.spread = max(0.0, float(spread))
        self.cfg = config or StrengthConfig()

        # H1 trend bias
        self._h1_ema20 = IncrementalEMA(20)
        self._h1_ema50 = IncrementalEMA(50)
        self._h1_close: float | None = None

        # M15 strength & volatility
        self._m15_adx = IncrementalADX(14)
        self._m15_ema20 = IncrementalEMA(20)
        self._m15_ema50 = IncrementalEMA(50)
        self._m15_rsi = IncrementalRSI(14)
        self._m15_atr = IncrementalATR(14)
        self._m15_atr_baseline = IncrementalEMA(20)
        self._m15_bb = IncrementalBollinger(20, 2.0)
        self._m15_close: float | None = None

        # M5 micro-momentum & spread-cost gauge
        self._m5_ema9 = IncrementalEMA(9)
        self._m5_ema21 = IncrementalEMA(21)
        self._m5_rsi = IncrementalRSI(14)
        self._m5_atr = IncrementalATR(14)
        self._m5_close: float | None = None

        self._last_snapshot = InstrumentStrengthSnapshot(
            symbol=symbol,
            score=0,
            regime="WARMING_UP",
            direction=Direction.NEUTRAL,
            h1_bias="NEUTRAL",
            m15_adx=None,
            m15_rsi=None,
            m5_rsi=None,
            m5_atr=None,
            atr_expansion_ratio=None,
            spread_to_atr_pct=None,
            scalp_ready=False,
            reason="Warming up H1/M15/M5 indicators",
        )

    @property
    def snapshot(self) -> InstrumentStrengthSnapshot:
        return self._last_snapshot

    @property
    def m5_ema9(self) -> float | None:
        return self._m5_ema9.value

    @property
    def m5_ema21(self) -> float | None:
        return self._m5_ema21.value

    @property
    def m5_rsi(self) -> float | None:
        return self._m5_rsi.value

    @property
    def m5_atr(self) -> float | None:
        return self._m5_atr.value

    def on_h1_candle(self, candle: Candle) -> None:
        self._h1_ema20.update(candle.close)
        self._h1_ema50.update(candle.close)
        self._h1_close = candle.close

    def on_m15_candle(self, candle: Candle) -> None:
        self._m15_adx.update(candle)
        self._m15_ema20.update(candle.close)
        self._m15_ema50.update(candle.close)
        self._m15_rsi.update(candle.close)
        atr = self._m15_atr.update(candle)
        if atr is not None:
            self._m15_atr_baseline.update(atr)
        self._m15_bb.update(candle.close)
        self._m15_close = candle.close
        self._recompute()

    def on_m5_candle(self, candle: Candle) -> InstrumentStrengthSnapshot:
        self._m5_ema9.update(candle.close)
        self._m5_ema21.update(candle.close)
        self._m5_rsi.update(candle.close)
        self._m5_atr.update(candle)
        self._m5_close = candle.close
        return self._recompute()

    def _h1_direction(self) -> Direction:
        f, s, c = self._h1_ema20.value, self._h1_ema50.value, self._h1_close
        if f is None or s is None or c is None:
            return Direction.NEUTRAL
        if f > s and c > s:
            return Direction.LONG
        if f < s and c < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    def _m15_direction(self) -> Direction:
        f, s, c = self._m15_ema20.value, self._m15_ema50.value, self._m15_close
        if f is None or s is None or c is None:
            return Direction.NEUTRAL
        if f > s and c > s:
            return Direction.LONG
        if f < s and c < s:
            return Direction.SHORT
        return Direction.NEUTRAL

    def _recompute(self) -> InstrumentStrengthSnapshot:
        adx = self._m15_adx.value
        m15_rsi = self._m15_rsi.value
        m15_atr = self._m15_atr.value
        m15_atr_base = self._m15_atr_baseline.value
        m5_rsi = self._m5_rsi.value
        m5_atr = self._m5_atr.value
        h1_dir = self._h1_direction()
        m15_dir = self._m15_direction()

        if adx is None or m15_atr is None or m5_atr is None or m15_rsi is None:
            self._last_snapshot = InstrumentStrengthSnapshot(
                symbol=self.symbol,
                score=0,
                regime="WARMING_UP",
                direction=Direction.NEUTRAL,
                h1_bias=h1_dir.value,
                m15_adx=adx,
                m15_rsi=m15_rsi,
                m5_rsi=m5_rsi,
                m5_atr=m5_atr,
                atr_expansion_ratio=None,
                spread_to_atr_pct=None,
                scalp_ready=False,
                reason="Warming up M15/M5 strength indicators",
            )
            return self._last_snapshot

        atr_exp = (m15_atr / m15_atr_base) if (m15_atr_base and m15_atr_base > 0.0) else 1.0
        spread_pct = ((self.spread / m5_atr) * 100.0) if m5_atr > 0.0 else 999.0

        # Score breakdown (0-100):
        # 1. ADX trend strength (0-35 pts)
        if adx >= self.cfg.min_adx_strong:
            adx_pts = min(35, int(25 + (adx - self.cfg.min_adx_strong) * 0.6))
        elif adx >= self.cfg.min_adx_building:
            adx_pts = int(15 + (adx - self.cfg.min_adx_building) * 2.0)
        else:
            adx_pts = max(0, int(adx * 0.7))

        # 2. Multi-timeframe directional alignment (0-30 pts)
        if h1_dir != Direction.NEUTRAL and h1_dir == m15_dir:
            align_pts = 30
            direction = h1_dir
        elif m15_dir != Direction.NEUTRAL and h1_dir == Direction.NEUTRAL:
            align_pts = 18
            direction = m15_dir
        elif h1_dir != Direction.NEUTRAL and m15_dir == Direction.NEUTRAL:
            align_pts = 10
            direction = h1_dir
        else:
            align_pts = 0
            direction = Direction.NEUTRAL

        # 3. Momentum clarity via M15 RSI (0-20 pts)
        mom_pts = 0
        if direction == Direction.LONG:
            if 52.0 <= m15_rsi <= 72.0:
                mom_pts = 20
            elif 46.0 <= m15_rsi < 52.0 or 72.0 < m15_rsi <= 78.0:
                mom_pts = 12
        elif direction == Direction.SHORT:
            if 28.0 <= m15_rsi <= 48.0:
                mom_pts = 20
            elif 48.0 < m15_rsi <= 54.0 or 22.0 <= m15_rsi < 28.0:
                mom_pts = 12

        # 4. Volatility health & spread efficiency (0-15 pts)
        vol_pts = 0
        if self.cfg.min_atr_expansion <= atr_exp <= self.cfg.max_atr_spike:
            vol_pts += 9
        elif atr_exp > self.cfg.max_atr_spike:
            vol_pts += 2
        if spread_pct <= self.cfg.max_spread_to_m5_atr_pct:
            vol_pts += 6

        score = max(0, min(100, adx_pts + align_pts + mom_pts + vol_pts))

        # Regime classification
        if self.asset_family in ("boom_crash", "jump") and atr_exp >= 1.9:
            regime = "HIGH_SPIKE_RISK"
            reason = f"Spike volatility elevated ({atr_exp:.2f}x ATR)"
        elif atr_exp > self.cfg.max_atr_spike:
            regime = "HIGH_SPIKE_RISK"
            reason = f"Abnormal volatility spike ({atr_exp:.2f}x ATR)"
        elif atr_exp < self.cfg.min_atr_expansion:
            regime = "SQUEEZE"
            reason = f"Volatility compressed ({atr_exp:.2f}x ATR)"
        elif adx < self.cfg.min_adx_building or direction == Direction.NEUTRAL:
            regime = "CHOPPY"
            reason = (
                f"Sideways chop (ADX {adx:.1f} < {self.cfg.min_adx_building:.0f})"
                if adx < self.cfg.min_adx_building
                else "H1/M15 trends conflicting"
            )
        elif adx >= self.cfg.min_adx_strong and score >= self.cfg.min_scalp_score:
            regime = "STRONG_TREND"
            reason = f"Strong {direction.value} trend (ADX {adx:.1f}, Score {score})"
        else:
            regime = "BUILDING"
            reason = f"Moderate {direction.value} trend (ADX {adx:.1f}, Score {score})"

        scalp_ready = (
            regime == "STRONG_TREND"
            and direction != Direction.NEUTRAL
            and h1_dir == m15_dir
            and score >= self.cfg.min_scalp_score
            and adx >= self.cfg.min_adx_strong
            and adx <= self.cfg.max_adx_exhausted
            and spread_pct <= self.cfg.max_spread_to_m5_atr_pct
            and self.asset_family not in ("boom_crash", "jump")
        )
        if not scalp_ready and regime == "STRONG_TREND":
            if h1_dir != m15_dir:
                reason = "H1 & M15 bias not aligned"
            elif spread_pct > self.cfg.max_spread_to_m5_atr_pct:
                reason = f"Spread too wide ({spread_pct:.1f}% of M5 ATR)"
            elif adx > self.cfg.max_adx_exhausted:
                reason = f"Trend overextended (ADX {adx:.1f})"
            elif self.asset_family in ("boom_crash", "jump"):
                reason = "Spike/Jump index excluded from scalping"

        self._last_snapshot = InstrumentStrengthSnapshot(
            symbol=self.symbol,
            score=score,
            regime=regime,
            direction=direction,
            h1_bias=h1_dir.value,
            m15_adx=adx,
            m15_rsi=m15_rsi,
            m5_rsi=m5_rsi,
            m5_atr=m5_atr,
            atr_expansion_ratio=atr_exp,
            spread_to_atr_pct=spread_pct,
            scalp_ready=scalp_ready,
            reason=reason,
            components={
                "adx_pts": adx_pts,
                "align_pts": align_pts,
                "mom_pts": mom_pts,
                "vol_pts": vol_pts,
            },
        )
        return self._last_snapshot
