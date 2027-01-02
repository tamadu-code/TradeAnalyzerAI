from __future__ import annotations

import asyncio
from collections import deque
import json
import logging
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

WAT = timezone(timedelta(hours=1))

import pandas as pd
import websockets

from src.config import AppConfig
from src.data.storage import dataframe_to_candles, resample_m5_to_htf
from src.engine.forex_strategies import (
    ForexAsianBreakoutConfig,
    ForexAsianBreakoutEngine,
    ForexTrendPullbackConfig,
    ForexTrendPullbackEngine,
)
from src.engine.lsf_engine import LSFEngine
from src.engine.mt5_strategies import (
    IncrementalBollinger,
    IncrementalMACD,
    IncrementalRSI,
    IncrementalSuperTrend,
    MT5H4BreakoutRetestConfig,
    MT5H4BreakoutRetestEngine,
    MT5MeanReversionConfig,
    MT5MeanReversionEngine,
    MT5SqueezeMACDConfig,
    MT5SqueezeMACDEngine,
    MT5SuperTrendConfig,
    MT5SuperTrendEngine,
    MT5TrendlineConfig,
    MT5TrendlineEngine,
    MultiStrategyEnsembleEngine,
)
from src.engine.forex_strategies import H4CandleAggregator, IncrementalADX
from src.engine.indicators import IncrementalATR, IncrementalEMA
from src.engine.news_scalping import FUNDAMENTAL_SCALP_SYMBOLS, FundamentalNewsScalpEngine
from src.engine.scalping import ScalpConfig, ScalpSignalEngine
from src.models import Candle, Direction, TradeSignal

logger = logging.getLogger(__name__)


@dataclass
class LiveScannerStatus:
    symbol: str
    strategy: str = "lsf"
    secondary_strategy: str | None = None
    setup_timeframe: str = "M15"
    setup_timeframe_label: str = "M15"
    running: bool = False
    warmed_up: bool = False
    h1_bias: str = "NEUTRAL"
    h4_bias: str = "NEUTRAL"
    h1_ema_trend: str = "NEUTRAL"
    h4_adx: float | None = None
    m15_rsi: float | None = None
    active_m15_pools: int = 0
    last_price: float | None = None
    last_m5_epoch: int | None = None
    m5_bars_closed: int = 0
    signals_detected: int = 0
    last_heartbeat_utc: str | None = None
    last_error: str | None = None
    recent_signals: list[dict[str, Any]] = field(default_factory=list)


class LiveLSFScanner:
    """24/7 async background scanner feeding closed M5/M15/H1 Deriv candles into LSF or FX engines."""

    def __init__(
        self,
        config: AppConfig,
        symbol: str = "R_10",
        on_signal: Callable[[TradeSignal], Any] | None = None,
        strategy: str = "lsf",
        fx_breakout_config: ForexAsianBreakoutConfig | None = None,
        fx_trend_config: ForexTrendPullbackConfig | None = None,
        mt5_trendline_config: MT5TrendlineConfig | None = None,
        mt5_mean_rev_config: MT5MeanReversionConfig | None = None,
        mt5_squeeze_config: MT5SqueezeMACDConfig | None = None,
        mt5_supertrend_config: MT5SuperTrendConfig | None = None,
        h4_breakout_retest_config: MT5H4BreakoutRetestConfig | None = None,
        secondary_strategy: str | None = None,
        secondary_engine: Any = None,
        on_scalp_signal: Callable[[TradeSignal], Any] | None = None,
        scalp_config: ScalpConfig | None = None,
        news_events_provider: Callable[[str, int], list[dict[str, Any]]] | None = None,
    ) -> None:
        self.config = config
        self.symbol = symbol
        self.strategy = strategy
        self.secondary_strategy = secondary_strategy if secondary_engine is not None else None
        self.symbol_cfg = config.get_symbol(symbol)
        self.on_signal = on_signal
        self.on_scalp_signal = on_scalp_signal
        self.news_events_provider = news_events_provider
        self._scalp_engine = ScalpSignalEngine(
            symbol=symbol,
            spread=self.symbol_cfg.spread,
            config=scalp_config,
        )
        self._news_scalp_engine: FundamentalNewsScalpEngine | None = (
            FundamentalNewsScalpEngine(symbol=symbol)
            if symbol in FUNDAMENTAL_SCALP_SYMBOLS
            else None
        )

        if strategy == "forex_asian_breakout":
            self.engine: Any = ForexAsianBreakoutEngine(
                symbol=symbol,
                config=fx_breakout_config,
                tm_config=config.trade_management,
            )
        elif strategy == "forex_trend_pullback":
            self.engine = ForexTrendPullbackEngine(
                symbol=symbol,
                config=fx_trend_config,
                tm_config=config.trade_management,
            )
        elif strategy == "mt5_trendline":
            self.engine = MT5TrendlineEngine(
                symbol=symbol,
                config=mt5_trendline_config,
                tm_config=config.trade_management,
            )
        elif strategy == "mt5_mean_reversion":
            self.engine = MT5MeanReversionEngine(
                symbol=symbol,
                config=mt5_mean_rev_config,
                tm_config=config.trade_management,
            )
        elif strategy == "mt5_squeeze_macd":
            self.engine = MT5SqueezeMACDEngine(
                symbol=symbol,
                config=mt5_squeeze_config,
                tm_config=config.trade_management,
            )
        elif strategy == "mt5_supertrend":
            self.engine = MT5SuperTrendEngine(
                symbol=symbol,
                config=mt5_supertrend_config,
                tm_config=config.trade_management,
            )
        elif strategy == "h4_breakout_retest":
            self.engine = MT5H4BreakoutRetestEngine(
                symbol=symbol,
                config=h4_breakout_retest_config,
                tm_config=config.trade_management,
            )
        else:
            self.engine = LSFEngine(
                symbol=symbol,
                lsf_config=config.lsf,
                tm_config=config.trade_management,
                session_start_utc=self.symbol_cfg.session_start_utc,
                session_end_utc=self.symbol_cfg.session_end_utc,
            )
        if secondary_engine is not None and secondary_strategy:
            primary_eng = self.engine
            self.engine = MultiStrategyEnsembleEngine([(strategy, primary_eng), (secondary_strategy, secondary_engine)])
            tl_source = primary_eng if isinstance(primary_eng, MT5TrendlineEngine) else (
                secondary_engine if isinstance(secondary_engine, MT5TrendlineEngine) else MT5TrendlineEngine(symbol=symbol)
            )
            self._tl_overlay = tl_source
        else:
            # Lightweight causal trendline & universal H4/H1/ADX/RSI tracker across ALL strategies
            self._tl_overlay = (
                self.engine
                if isinstance(self.engine, MT5TrendlineEngine)
                else MT5TrendlineEngine(symbol=symbol)
            )
        self._ctx_h1_fast = IncrementalEMA(20)
        self._ctx_h1_slow = IncrementalEMA(50)
        self._ctx_h1_close: float | None = None
        self._ctx_h4_agg = H4CandleAggregator()
        self._ctx_h4_fast = IncrementalEMA(20)
        self._ctx_h4_slow = IncrementalEMA(50)
        self._ctx_h4_adx = IncrementalADX(14)
        self._ctx_h4_close: float | None = None
        self._ctx_m15_rsi = IncrementalRSI(14)
        self._ctx_m15_atr = IncrementalATR(14)
        self._ctx_m15_ema20 = IncrementalEMA(20)
        self._ctx_m15_ema50 = IncrementalEMA(50)
        self._ctx_m15_ema200 = IncrementalEMA(200)
        self._ctx_m15_st = IncrementalSuperTrend(10, 3.0)
        self._ctx_m15_bb = IncrementalBollinger(20, 2.0)
        self._ctx_m15_macd = IncrementalMACD(12, 26, 9)
        self._ctx_m15_close: float | None = None
        self._recent_m5: deque[Candle] = deque(maxlen=300)

        setup_tf, setup_tf_label = self._compute_setup_timeframe()
        self.status = LiveScannerStatus(
            symbol=symbol,
            strategy=strategy,
            secondary_strategy=self.secondary_strategy,
            setup_timeframe=setup_tf,
            setup_timeframe_label=setup_tf_label,
        )
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

        self._m15_bucket: list[Candle] = []
        self._h1_bucket: list[Candle] = []
        self._current_forming: Candle | None = None
        self._pending_limit_signal: TradeSignal | None = None
        self._pending_limit_bars_left: int = 0
        self.analysis_log: list[dict[str, Any]] = []

    def _compute_setup_timeframe(self) -> tuple[str, str]:
        """Return (primary_chart_tf, display_label) matching the exact candle TF this scanner evaluates for entries."""
        def _tf_for(eng: Any) -> str:
            if isinstance(eng, MT5H4BreakoutRetestEngine):
                return str(eng.cfg.retest_tf or "M15").upper()
            if isinstance(eng, ForexTrendPullbackEngine):
                return str(eng.cfg.entry_tf or "H1").upper()
            if isinstance(eng, LSFEngine):
                return "M5"
            return "M15"

        if isinstance(self.engine, MultiStrategyEnsembleEngine):
            tfs: list[str] = []
            for _, sub in self.engine.members:
                t = _tf_for(sub)
                if t not in tfs:
                    tfs.append(t)
            if not tfs:
                return ("M15", "M15")
            if len(tfs) == 1:
                return (tfs[0], tfs[0])
            primary = "M15" if "M15" in tfs else tfs[0]
            ordered = [primary] + [t for t in tfs if t != primary]
            return (primary, " + ".join(ordered))

        tf = _tf_for(self.engine)
        return (tf, tf)

    def _log_event(self, stage: str, message: str, epoch: int | None = None) -> None:
        ts = (
            datetime.fromtimestamp(epoch, tz=WAT).strftime("%I:%M:%S %p WAT")
            if epoch
            else datetime.now(tz=WAT).strftime("%I:%M:%S %p WAT")
        )
        self.analysis_log.insert(0, {"time": ts, "stage": stage, "message": message})
        self.analysis_log = self.analysis_log[:30]

    def _trendlines_payload(self) -> list[dict[str, Any]]:
        """Return live projected Support & Resistance trendline segments for MT5 Chart overlays."""
        tl = self._tl_overlay
        cur_idx = max(0, tl._m15_idx - 1)
        cur_ep = self.status.last_m5_epoch or 0
        out: list[dict[str, Any]] = []
        for line in (tl.support_line, tl.resistance_line):
            if line is None:
                continue
            end_ep = cur_ep if cur_ep > line.p2.epoch else line.p2.epoch
            end_px = line.value_at(cur_idx) if cur_idx >= line.p2.index else line.p2.price
            out.append({
                "kind": line.kind,
                "p1_epoch": line.p1.epoch,
                "p1_price": round(line.p1.price, 5),
                "p2_epoch": line.p2.epoch,
                "p2_price": round(line.p2.price, 5),
                "end_epoch": end_ep,
                "end_price": round(end_px, 5),
            })
        return out

    def _ctx_h1_dir(self) -> str:
        f, s, c = self._ctx_h1_fast.value, self._ctx_h1_slow.value, self._ctx_h1_close
        if f is None or s is None or c is None:
            return "NEUTRAL"
        if f > s and c > s:
            return "LONG"
        if f < s and c < s:
            return "SHORT"
        return "NEUTRAL"

    def _ctx_h4_dir(self) -> str:
        f, s, c = self._ctx_h4_fast.value, self._ctx_h4_slow.value, self._ctx_h4_close
        if f is None or s is None or c is None:
            return "NEUTRAL"
        if f > s and c > s:
            return "LONG"
        if f < s and c < s:
            return "SHORT"
        return "NEUTRAL"

    def apply_scalp_strength_overrides(
        self,
        *,
        min_adx_strong: float = 28.0,
        min_scalp_score: int = 70,
    ) -> None:
        """Hot-apply isolated ScalpAutoLearner Strength Gate overrides (never touches Day Trading)."""
        from dataclasses import replace as _dc_replace

        cur = self._scalp_engine.strength.cfg
        self._scalp_engine.strength.cfg = _dc_replace(
            cur,
            min_adx_strong=float(min_adx_strong),
            min_scalp_score=int(min_scalp_score),
        )

    def get_strength_snapshot(self) -> dict[str, Any]:
        """Return the latest deterministic Instrument Strength Engine snapshot for this symbol."""
        return self._scalp_engine.last_strength.to_dict()

    def get_indicator_summary(self) -> dict[str, Any]:
        """Compute live FreeChart multi-indicator readings (EMA 20/50/200, SuperTrend, BB, RSI, MACD)."""
        px = self.status.last_price if self.status.last_price is not None else self._ctx_m15_close
        e20 = self._ctx_m15_ema20.value
        e50 = self._ctx_m15_ema50.value
        e200 = self._ctx_m15_ema200.value
        st_dir = self._ctx_m15_st.direction
        rsi = self._ctx_m15_rsi.value
        macd_h = self._ctx_m15_macd.hist
        adx = self._ctx_h4_adx.value

        bull = 0
        bear = 0
        checks = 0
        signals: list[str] = []

        if e20 is not None and e50 is not None:
            checks += 1
            if e20 > e50:
                bull += 1
                signals.append("EMA20>50 UP")
            else:
                bear += 1
                signals.append("EMA20<50 DOWN")
        if px is not None and e200 is not None:
            checks += 1
            if px > e200:
                bull += 1
                signals.append("Above EMA200")
            else:
                bear += 1
                signals.append("Below EMA200")
        if st_dir in (1, -1):
            checks += 1
            if st_dir == 1:
                bull += 1
                signals.append("SuperTrend UP")
            else:
                bear += 1
                signals.append("SuperTrend DOWN")
        if macd_h is not None:
            checks += 1
            if macd_h > 0:
                bull += 1
                signals.append("MACD Bullish")
            elif macd_h < 0:
                bear += 1
                signals.append("MACD Bearish")
        if rsi is not None:
            checks += 1
            if rsi >= 55.0:
                bull += 1
                signals.append(f"RSI {rsi:.0f} Bull")
            elif rsi <= 45.0:
                bear += 1
                signals.append(f"RSI {rsi:.0f} Bear")
            else:
                signals.append(f"RSI {rsi:.0f} Neutral")

        if checks == 0:
            verdict = "LOADING"
        elif bull >= 4:
            verdict = "STRONG BUY"
        elif bear >= 4:
            verdict = "STRONG SELL"
        elif bull > bear:
            verdict = "BUY"
        elif bear > bull:
            verdict = "SELL"
        else:
            verdict = "NEUTRAL"

        return {
            "verdict": verdict,
            "bull_votes": bull,
            "bear_votes": bear,
            "total_votes": checks,
            "ema20": round(e20, 5) if e20 is not None else None,
            "ema50": round(e50, 5) if e50 is not None else None,
            "ema200": round(e200, 5) if e200 is not None else None,
            "supertrend": "UP" if st_dir == 1 else ("DOWN" if st_dir == -1 else "NEUTRAL"),
            "macd_hist": round(macd_h, 6) if macd_h is not None else None,
            "rsi": round(rsi, 2) if rsi is not None else None,
            "adx": round(adx, 2) if adx is not None else None,
            "bb_upper": round(self._ctx_m15_bb.upper, 5) if self._ctx_m15_bb.upper is not None else None,
            "bb_lower": round(self._ctx_m15_bb.lower, 5) if self._ctx_m15_bb.lower is not None else None,
            "signals": signals,
        }

    def evaluate_indicator_confluence(
        self,
        direction: str,
        *,
        ignore_mean_reversion_bypass: bool = False,
        allow_h4_neutral: bool = False,
        rsi_overbought: float = 70.0,
        rsi_oversold: float = 30.0,
    ) -> dict[str, Any]:
        """Evaluate live chart indicators & strict 4H+1H alignment before executing a trade."""
        ind = self.get_indicator_summary()
        dir_u = direction.upper()
        total = int(ind["total_votes"])
        agree = int(ind["bull_votes"] if dir_u == "LONG" else ind["bear_votes"])
        oppose = int(ind["bear_votes"] if dir_u == "LONG" else ind["bull_votes"])
        score_pct = int(round((agree / total) * 100)) if total > 0 else 50
        rsi = ind.get("rsi")

        # Mean-reversion intentionally buys oversold / sells overbought -> skip trend/RSI gates
        # for Day-Trading mean-reversion only (never bypassed for trend-following Scalping),
        # while STILL guarding against extreme 65%+ rejection/exhaustion wicks right against entry.
        if self.strategy == "mt5_mean_reversion" and not ignore_mean_reversion_bypass:
            if self._recent_m5:
                last_c = self._recent_m5[-1]
                c_rng = float(last_c.high) - float(last_c.low)
                if c_rng > 0.0:
                    upper_wick_pct = (float(last_c.high) - max(float(last_c.open), float(last_c.close))) / c_rng
                    lower_wick_pct = (min(float(last_c.open), float(last_c.close)) - float(last_c.low)) / c_rng
                    if dir_u == "LONG" and upper_wick_pct >= 0.65:
                        return {
                            "allow_trade": False,
                            "score_pct": score_pct,
                            "agree_count": agree,
                            "total_checks": total,
                            "verdict": ind["verdict"],
                            "block_reason": f"EXHAUSTION_UPPER_WICK ({upper_wick_pct * 100:.0f}% rejection wick)",
                            "details": ind["signals"],
                        }
                    if dir_u == "SHORT" and lower_wick_pct >= 0.65:
                        return {
                            "allow_trade": False,
                            "score_pct": score_pct,
                            "agree_count": agree,
                            "total_checks": total,
                            "verdict": ind["verdict"],
                            "block_reason": f"EXHAUSTION_LOWER_WICK ({lower_wick_pct * 100:.0f}% rejection wick)",
                            "details": ind["signals"],
                        }
            return {
                "allow_trade": True,
                "score_pct": score_pct,
                "agree_count": agree,
                "total_checks": total,
                "verdict": ind["verdict"],
                "block_reason": None,
                "details": ind["signals"],
            }

        # 0. Strict Big-Picture 4H + 1H Alignment Gate (symmetric for BOTH LONG and SHORT):
        # Never trade against H4 or H1. Day Trading (allow_h4_neutral=False) requires BOTH H4 & H1
        # aligned; Hybrid Scalping (allow_h4_neutral=True) allows H4=NEUTRAL while requiring H1 aligned.
        h4_dir = self._ctx_h4_dir()
        h1_dir = self._ctx_h1_dir()
        if dir_u == "LONG":
            if h4_dir == "SHORT" or h1_dir == "SHORT":
                return {
                    "allow_trade": False,
                    "score_pct": score_pct,
                    "agree_count": agree,
                    "total_checks": total,
                    "verdict": ind["verdict"],
                    "block_reason": f"LONG_HTF_CONFLICT (H4={h4_dir}, H1={h1_dir})",
                    "details": ind["signals"],
                }
            htf_missing = (h1_dir != "LONG") if allow_h4_neutral else (h4_dir != "LONG" or h1_dir != "LONG")
            if htf_missing:
                req_txt = "H1=LONG required, H4 not opposing" if allow_h4_neutral else "both H4 & H1 required"
                return {
                    "allow_trade": False,
                    "score_pct": score_pct,
                    "agree_count": agree,
                    "total_checks": total,
                    "verdict": ind["verdict"],
                    "block_reason": f"LONG_NEEDS_HTF_BULLISH ({req_txt}: H4={h4_dir}, H1={h1_dir})",
                    "details": ind["signals"],
                }
        elif dir_u == "SHORT":
            if h4_dir == "LONG" or h1_dir == "LONG":
                return {
                    "allow_trade": False,
                    "score_pct": score_pct,
                    "agree_count": agree,
                    "total_checks": total,
                    "verdict": ind["verdict"],
                    "block_reason": f"SHORT_HTF_CONFLICT (H4={h4_dir}, H1={h1_dir})",
                    "details": ind["signals"],
                }
            htf_missing = (h1_dir != "SHORT") if allow_h4_neutral else (h4_dir != "SHORT" or h1_dir != "SHORT")
            if htf_missing:
                req_txt = "H1=SHORT required, H4 not opposing" if allow_h4_neutral else "both H4 & H1 required"
                return {
                    "allow_trade": False,
                    "score_pct": score_pct,
                    "agree_count": agree,
                    "total_checks": total,
                    "verdict": ind["verdict"],
                    "block_reason": f"SHORT_NEEDS_HTF_BEARISH ({req_txt}: H4={h4_dir}, H1={h1_dir})",
                    "details": ind["signals"],
                }

        # 1. Overextension Guard (never chase stretched tops/bottoms — prevents bottom-wick SELLs & top-wick BUYs)
        if rsi is not None:
            if dir_u == "LONG" and float(rsi) >= float(rsi_overbought):
                return {
                    "allow_trade": False,
                    "score_pct": score_pct,
                    "agree_count": agree,
                    "total_checks": total,
                    "verdict": ind["verdict"],
                    "block_reason": f"OVEREXTENSION_RSI_OVERBOUGHT (RSI {float(rsi):.1f} >= {float(rsi_overbought):.0f})",
                    "details": ind["signals"],
                }
            if dir_u == "SHORT" and float(rsi) <= float(rsi_oversold):
                return {
                    "allow_trade": False,
                    "score_pct": score_pct,
                    "agree_count": agree,
                    "total_checks": total,
                    "verdict": ind["verdict"],
                    "block_reason": f"OVEREXTENSION_RSI_OVERSOLD (RSI {float(rsi):.1f} <= {float(rsi_oversold):.0f})",
                    "details": ind["signals"],
                }

        ema20_val = self._ctx_m15_ema20.value
        atr15_val = self._ctx_m15_atr.value
        px_val = self._ctx_m15_close if self._ctx_m15_close is not None else self.status.last_price
        if ema20_val is not None and atr15_val is not None and atr15_val > 0.0 and px_val is not None:
            stretch_atr = (float(px_val) - float(ema20_val)) / float(atr15_val)
            if dir_u == "LONG" and stretch_atr >= 2.0:
                return {
                    "allow_trade": False,
                    "score_pct": score_pct,
                    "agree_count": agree,
                    "total_checks": total,
                    "verdict": ind["verdict"],
                    "block_reason": f"OVEREXTENSION_EMA20_HIGH (+{stretch_atr:.2f} ATR above EMA20)",
                    "details": ind["signals"],
                }
            if dir_u == "SHORT" and stretch_atr <= -2.0:
                return {
                    "allow_trade": False,
                    "score_pct": score_pct,
                    "agree_count": agree,
                    "total_checks": total,
                    "verdict": ind["verdict"],
                    "block_reason": f"OVEREXTENSION_EMA20_LOW ({stretch_atr:.2f} ATR below EMA20)",
                    "details": ind["signals"],
                }

        # 1b. Exhaustion Wick Check on most recent closed candle (skip shooting-star BUYs / hammer SELLs)
        if self._recent_m5:
            last_c = self._recent_m5[-1]
            c_rng = float(last_c.high) - float(last_c.low)
            if c_rng > 0.0:
                upper_wick_pct = (float(last_c.high) - max(float(last_c.open), float(last_c.close))) / c_rng
                lower_wick_pct = (min(float(last_c.open), float(last_c.close)) - float(last_c.low)) / c_rng
                if dir_u == "LONG" and upper_wick_pct >= 0.65:
                    return {
                        "allow_trade": False,
                        "score_pct": score_pct,
                        "agree_count": agree,
                        "total_checks": total,
                        "verdict": ind["verdict"],
                        "block_reason": f"EXHAUSTION_UPPER_WICK ({upper_wick_pct * 100:.0f}% rejection wick)",
                        "details": ind["signals"],
                    }
                if dir_u == "SHORT" and lower_wick_pct >= 0.65:
                    return {
                        "allow_trade": False,
                        "score_pct": score_pct,
                        "agree_count": agree,
                        "total_checks": total,
                        "verdict": ind["verdict"],
                        "block_reason": f"EXHAUSTION_LOWER_WICK ({lower_wick_pct * 100:.0f}% rejection wick)",
                        "details": ind["signals"],
                    }

        # 2. Hard counter-indicator & majority-agreement filter:
        # Block whenever 3+ indicators oppose, fewer than 3 of 4+ indicators agree, or verdict is not aligned
        if total >= 4 and oppose >= 3:
            return {
                "allow_trade": False,
                "score_pct": score_pct,
                "agree_count": agree,
                "total_checks": total,
                "verdict": ind["verdict"],
                "block_reason": f"INDICATOR_CONFLUENCE_OPPOSED ({oppose}/{total} opposed · {ind['verdict']})",
                "details": ind["signals"],
            }
        if (total >= 4 and agree < 3) or (total > 0 and agree <= oppose):
            return {
                "allow_trade": False,
                "score_pct": score_pct,
                "agree_count": agree,
                "total_checks": total,
                "verdict": ind["verdict"],
                "block_reason": f"INDICATOR_CONFLUENCE_WEAK ({agree}/{total} agree · {ind['verdict']})",
                "details": ind["signals"],
            }

        return {
            "allow_trade": True,
            "score_pct": score_pct,
            "agree_count": agree,
            "total_checks": total,
            "verdict": ind["verdict"],
            "block_reason": None,
            "details": ind["signals"],
        }

    def get_market_dna_context(self) -> dict[str, Any]:
        """Return live market fingerprint (H4/H1 bias, ADX, RSI, ATR, indicators) for Trade DNA & Chart HUD."""
        h1_b = self._ctx_h1_dir()
        h4_b = self._ctx_h4_dir()
        ind = self.get_indicator_summary()
        return {
            "symbol": self.symbol,
            "strategy": self.strategy,
            "h1_bias": h1_b,
            "h4_bias": h4_b,
            "h4_h1_aligned": (h1_b != "NEUTRAL" and h1_b == h4_b),
            "adx": round(self._ctx_h4_adx.value, 2) if self._ctx_h4_adx.value is not None else None,
            "rsi": round(self._ctx_m15_rsi.value, 2) if self._ctx_m15_rsi.value is not None else None,
            "atr": round(self._ctx_m15_atr.value, 5) if self._ctx_m15_atr.value is not None else None,
            "indicator_verdict": ind["verdict"],
            "indicator_bull": ind["bull_votes"],
            "indicator_bear": ind["bear_votes"],
        }

    def get_recent_m5_dicts(self, limit: int = 200) -> list[dict[str, Any]]:
        """Return live in-memory recent M5 candles (including currently forming live bar)."""
        bars = list(self._recent_m5)
        if self._current_forming is not None:
            if not bars or bars[-1].epoch != self._current_forming.epoch:
                bars.append(self._current_forming)
            else:
                bars[-1] = self._current_forming
        tail = bars[-max(20, min(limit, 300)):]
        return [
            {
                "epoch": c.epoch,
                "open": c.open,
                "high": c.high,
                "low": c.low,
                "close": c.close,
            }
            for c in tail
        ]

    def get_analysis_snapshot(self) -> dict[str, Any]:
        """Return full internal engine state for live chart overlays and step-by-step trace."""
        tl_lines = self._trendlines_payload()
        dna_ctx = self.get_market_dna_context()
        ind_summary = self.get_indicator_summary()
        if isinstance(self.engine, (MT5TrendlineEngine, MT5MeanReversionEngine, MT5SqueezeMACDEngine, MT5SuperTrendEngine, MT5H4BreakoutRetestEngine, MultiStrategyEnsembleEngine)):
            pools: list[dict[str, Any]] = []
            for ln in tl_lines:
                pools.append({
                    "kind": "SSL" if ln["kind"] == "SUPPORT" else "BSL",
                    "label": "Support Trendline" if ln["kind"] == "SUPPORT" else "Resistance Trendline",
                    "price": ln["end_price"],
                    "touches": 2,
                    "epoch": ln["end_epoch"],
                })
            engines_to_inspect = (
                [e for _, e in self.engine.members]
                if isinstance(self.engine, MultiStrategyEnsembleEngine)
                else [self.engine]
            )
            for eng in engines_to_inspect:
                if isinstance(eng, MT5MeanReversionEngine) and eng._bb.mid is not None:
                    pools.append({"kind": "BB_UP", "label": "BB Upper", "price": round(eng._bb.upper or 0.0, 5), "touches": 1, "epoch": self.status.last_m5_epoch or 0})
                    pools.append({"kind": "BB_LO", "label": "BB Lower", "price": round(eng._bb.lower or 0.0, 5), "touches": 1, "epoch": self.status.last_m5_epoch or 0})
                if isinstance(eng, MT5SuperTrendEngine) and eng._st.value is not None:
                    pools.append({"kind": "ST", "label": "SuperTrend", "price": round(eng._st.value, 5), "touches": 1, "epoch": self.status.last_m5_epoch or 0})
                if isinstance(eng, MT5H4BreakoutRetestEngine):
                    for z in eng.zones[-6:]:
                        pools.append({
                            "kind": "BSL" if z.kind == "RESISTANCE" else "SSL",
                            "label": f"H4 {z.kind.title()} ({z.touches}x)",
                            "price": round(z.price, 5),
                            "touches": z.touches,
                            "epoch": self.status.last_m5_epoch or 0,
                        })
            bias = (
                self.engine.active_trend.value
                if isinstance(self.engine, (MT5TrendlineEngine, MT5SqueezeMACDEngine, MT5SuperTrendEngine, MT5H4BreakoutRetestEngine, MultiStrategyEnsembleEngine))
                else dna_ctx["h1_bias"]
            )
            atr_val = (
                self._ctx_m15_atr.value
                if isinstance(self.engine, MultiStrategyEnsembleEngine)
                else (
                    self.engine._m15_atr.value
                    if isinstance(self.engine, (MT5TrendlineEngine, MT5H4BreakoutRetestEngine))
                    else self.engine._atr.value
                )
            )
            return {
                "symbol": self.symbol,
                "strategy": self.strategy,
                "secondary_strategy": self.secondary_strategy,
                "setup_timeframe": self.status.setup_timeframe,
                "setup_timeframe_label": self.status.setup_timeframe_label,
                "warmed_up": self.status.warmed_up,
                "h1_bias": dna_ctx["h1_bias"] if dna_ctx["h1_bias"] != "NEUTRAL" else bias,
                "h4_bias": dna_ctx["h4_bias"],
                "h4_adx": dna_ctx["adx"],
                "m15_rsi": dna_ctx["rsi"],
                "indicators": ind_summary,
                "h1_ema_fast": None,
                "h1_ema_slow": None,
                "h1_ema_trend": bias,
                "h1_swing_high": None,
                "h1_swing_low": None,
                "m5_bos_high": None,
                "m5_bos_low": None,
                "m5_atr": round(atr_val, 5) if atr_val else dna_ctx["atr"],
                "liquidity_pools": pools,
                "trendlines": tl_lines,
                "pending_sweep": None,
                "analysis_log": self.analysis_log[:20],
            }

        if isinstance(self.engine, ForexTrendPullbackEngine):
            pools: list[dict[str, Any]] = []
            if self.engine._entry_ema.value is not None:
                pools.append({
                    "kind": "EMA",
                    "label": f"{self.engine.cfg.entry_tf} EMA({self.engine.cfg.entry_ema_period})",
                    "price": round(self.engine._entry_ema.value, 5),
                    "touches": 1,
                    "epoch": self.status.last_m5_epoch or 0,
                })
            return {
                "symbol": self.symbol,
                "strategy": self.strategy,
                "setup_timeframe": self.status.setup_timeframe,
                "setup_timeframe_label": self.status.setup_timeframe_label,
                "warmed_up": self.status.warmed_up,
                "h1_bias": self.engine.h4_trend.value,
                "h4_bias": dna_ctx["h4_bias"],
                "h4_adx": dna_ctx["adx"],
                "m15_rsi": dna_ctx["rsi"],
                "indicators": ind_summary,
                "h1_ema_fast": round(self.engine._h4_ema_fast.value, 5) if self.engine._h4_ema_fast.value else None,
                "h1_ema_slow": round(self.engine._h4_ema_slow.value, 5) if self.engine._h4_ema_slow.value else None,
                "h1_ema_trend": self.engine.h4_trend.value,
                "h1_swing_high": None,
                "h1_swing_low": None,
                "m5_bos_high": None,
                "m5_bos_low": None,
                "m5_atr": round(self.engine._entry_atr.value, 5) if self.engine._entry_atr.value else None,
                "liquidity_pools": pools,
                "trendlines": tl_lines,
                "pending_sweep": None,
                "analysis_log": self.analysis_log[:20],
            }

        if isinstance(self.engine, ForexAsianBreakoutEngine):
            pools: list[dict[str, Any]] = []
            if self.engine._asian_high is not None:
                pools.append({"kind": "BSL", "label": "Asian High", "price": round(self.engine._asian_high, 5), "touches": 1, "epoch": self.engine._day_epoch})
            if self.engine._asian_low is not None:
                pools.append({"kind": "SSL", "label": "Asian Low", "price": round(self.engine._asian_low, 5), "touches": 1, "epoch": self.engine._day_epoch})
            pending_dict = (
                {
                    "pool_kind": "LIMIT_RETEST",
                    "pool_price": round(self._pending_limit_signal.entry_price, 5),
                    "sweep_extreme": round(self._pending_limit_signal.stop_loss, 5),
                    "direction": self._pending_limit_signal.direction.value,
                    "bars_elapsed": self.engine.cfg.limit_expiry_m5_bars - self._pending_limit_bars_left,
                    "bars_max": self.engine.cfg.limit_expiry_m5_bars,
                }
                if self._pending_limit_signal is not None
                else None
            )
            return {
                "symbol": self.symbol,
                "strategy": self.strategy,
                "setup_timeframe": self.status.setup_timeframe,
                "setup_timeframe_label": self.status.setup_timeframe_label,
                "warmed_up": self.status.warmed_up,
                "h1_bias": self.engine.h4_bias.value,
                "h4_bias": dna_ctx["h4_bias"],
                "h4_adx": dna_ctx["adx"],
                "m15_rsi": dna_ctx["rsi"],
                "indicators": ind_summary,
                "h1_ema_fast": round(self.engine._h4_ema_fast.value, 5) if self.engine._h4_ema_fast.value else None,
                "h1_ema_slow": round(self.engine._h4_ema_slow.value, 5) if self.engine._h4_ema_slow.value else None,
                "h1_ema_trend": self.engine.h4_bias.value,
                "h1_swing_high": round(self.engine._asian_high, 5) if self.engine._asian_high else None,
                "h1_swing_low": round(self.engine._asian_low, 5) if self.engine._asian_low else None,
                "m5_bos_high": None,
                "m5_bos_low": None,
                "m5_atr": round(self.engine._m15_atr.value, 5) if self.engine._m15_atr.value else None,
                "liquidity_pools": pools,
                "trendlines": tl_lines,
                "pending_sweep": pending_dict,
                "analysis_log": self.analysis_log[:20],
            }

        pools = [
            {
                "kind": p.kind.value,
                "label": ("EQH" if p.kind.value == "BSL" else "EQL") if p.is_equal_level else p.kind.value,
                "price": round(p.price, 5),
                "touches": p.touches,
                "epoch": p.created_epoch,
            }
            for p in self.engine.m15_liquidity.pools[-8:]
            if not p.swept
        ]
        pending = self.engine._pending_sweep
        pending_dict = (
            {
                "pool_kind": pending.pool_kind.value,
                "pool_price": round(pending.pool_price, 5),
                "sweep_extreme": round(pending.sweep_extreme, 5),
                "direction": pending.direction.value,
                "bars_elapsed": self.engine._bars_since_sweep,
                "bars_max": self.config.lsf.sweep_validity_m5_bars,
            }
            if pending is not None
            else None
        )
        h1_sh = self.engine.h1_structure.last_swing_high
        h1_sl = self.engine.h1_structure.last_swing_low
        m5_sh = self.engine.m5_structure.last_swing_high
        m5_sl = self.engine.m5_structure.last_swing_low

        return {
            "symbol": self.symbol,
            "strategy": self.strategy,
            "setup_timeframe": self.status.setup_timeframe,
            "setup_timeframe_label": self.status.setup_timeframe_label,
            "warmed_up": self.status.warmed_up,
            "h1_bias": self.engine.h1_bias.value,
            "h4_bias": dna_ctx["h4_bias"],
            "h4_adx": dna_ctx["adx"],
            "m15_rsi": dna_ctx["rsi"],
            "indicators": ind_summary,
            "h1_ema_fast": round(self.engine.h1_ema_fast.value, 5) if self.engine.h1_ema_fast.value else None,
            "h1_ema_slow": round(self.engine.h1_ema_slow.value, 5) if self.engine.h1_ema_slow.value else None,
            "h1_ema_trend": self.engine.h1_ema_trend.value,
            "h1_swing_high": round(h1_sh.price, 5) if h1_sh else None,
            "h1_swing_low": round(h1_sl.price, 5) if h1_sl else None,
            "m5_bos_high": round(m5_sh.price, 5) if m5_sh else None,
            "m5_bos_low": round(m5_sl.price, 5) if m5_sl else None,
            "m5_atr": round(self.engine.m5_atr.value, 5) if self.engine.m5_atr.value else None,
            "liquidity_pools": pools,
            "trendlines": tl_lines,
            "pending_sweep": pending_dict,
            "analysis_log": self.analysis_log[:20],
        }

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop(), name=f"lsf-scanner-{self.symbol}")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self.status.running = False

    def warmup_from_candles(
        self,
        raw_candles: list[dict[str, Any]],
        h1_raw_candles: list[dict[str, Any]] | None = None,
    ) -> None:
        """Warm up H4, H1, M15, and M5 state from historical Deriv candles (excluding forming bar).

        When `h1_raw_candles` (e.g. 300-400 H1 bars = 75-100 H4 bars) is provided, all closed H1 bars
        older than the M5 window are replayed first so H4 EMA(50) & ADX(14) are 100% live immediately
        after startup (bypassing Deriv's 2,000-bar cap on M5 `ticks_history`).
        """
        if len(raw_candles) < 20:
            return
        # Exclude the very last candle because it may still be forming
        closed_raw = raw_candles[:-1]
        m5_df = pd.DataFrame(
            [
                {
                    "epoch": int(c["epoch"]),
                    "open": float(c["open"]),
                    "high": float(c["high"]),
                    "low": float(c["low"]),
                    "close": float(c["close"]),
                    "close_epoch": int(c["epoch"]) + 300,
                }
                for c in closed_raw
            ]
        ).sort_values("epoch").reset_index(drop=True)

        m15_df = resample_m5_to_htf(m5_df, "M15")
        h1_df = resample_m5_to_htf(m5_df, "H1")

        m5_list = dataframe_to_candles(m5_df, "M5")
        m15_list = dataframe_to_candles(m15_df, "M15")
        h1_list = dataframe_to_candles(h1_df, "H1")

        # Pre-seed H1/H4 indicators & strategies from deeper H1 history strictly before the M5 window
        first_h1_ep = int(h1_list[0].epoch) if h1_list else int(m5_list[0].epoch)
        if h1_raw_candles and len(h1_raw_candles) >= 2:
            pre_h1_sorted = sorted(h1_raw_candles[:-1], key=lambda c: int(c["epoch"]))
            for hc in pre_h1_sorted:
                ep = int(hc["epoch"])
                if ep >= first_h1_ep:
                    break
                h1_c = Candle(
                    epoch=ep,
                    open=float(hc["open"]),
                    high=float(hc["high"]),
                    low=float(hc["low"]),
                    close=float(hc["close"]),
                    timeframe="H1",
                    close_epoch=ep + 3600,
                )
                self.engine.on_h1_close(h1_c)
                if self._tl_overlay is not self.engine:
                    self._tl_overlay.on_h1_close(h1_c)
                self._ctx_h1_fast.update(h1_c.close)
                self._ctx_h1_slow.update(h1_c.close)
                self._ctx_h1_close = h1_c.close
                self._scalp_engine.on_h1_candle(h1_c)
                for h4_c in self._ctx_h4_agg.update(h1_c):
                    self._ctx_h4_fast.update(h4_c.close)
                    self._ctx_h4_slow.update(h4_c.close)
                    self._ctx_h4_adx.update(h4_c)
                    self._ctx_h4_close = h4_c.close

        m15_i = 0
        h1_i = 0
        for bar in m5_list:
            self._recent_m5.append(bar)
            ce = bar.close_epoch or (bar.epoch + 300)
            while h1_i < len(h1_list) and (h1_list[h1_i].close_epoch or 0) <= ce:
                h1_c = h1_list[h1_i]
                self.engine.on_h1_close(h1_c)
                if self._tl_overlay is not self.engine:
                    self._tl_overlay.on_h1_close(h1_c)
                self._ctx_h1_fast.update(h1_c.close)
                self._ctx_h1_slow.update(h1_c.close)
                self._ctx_h1_close = h1_c.close
                self._scalp_engine.on_h1_candle(h1_c)
                for h4_c in self._ctx_h4_agg.update(h1_c):
                    self._ctx_h4_fast.update(h4_c.close)
                    self._ctx_h4_slow.update(h4_c.close)
                    self._ctx_h4_adx.update(h4_c)
                    self._ctx_h4_close = h4_c.close
                h1_i += 1
            while m15_i < len(m15_list) and (m15_list[m15_i].close_epoch or 0) <= ce:
                m15_c = m15_list[m15_i]
                self.engine.on_m15_close(m15_c)
                if self._tl_overlay is not self.engine:
                    self._tl_overlay.on_m15_close(m15_c)
                self._ctx_m15_rsi.update(m15_c.close)
                self._ctx_m15_atr.update(m15_c)
                self._ctx_m15_ema20.update(m15_c.close)
                self._ctx_m15_ema50.update(m15_c.close)
                self._ctx_m15_ema200.update(m15_c.close)
                self._ctx_m15_st.update(m15_c)
                self._ctx_m15_bb.update(m15_c.close)
                self._ctx_m15_macd.update(m15_c.close)
                self._ctx_m15_close = m15_c.close
                self._scalp_engine.on_m15_candle(m15_c)
                m15_i += 1
            # Warm up indicators/swings without firing historical trades
            self.engine.on_m5_close(bar)
            self._scalp_engine.on_m5_candle(bar)
            if self._news_scalp_engine is not None:
                self._news_scalp_engine.on_m5_candle(bar, None)

        last = raw_candles[-1]
        self._current_forming = Candle(
            epoch=int(last["epoch"]),
            open=float(last["open"]),
            high=float(last["high"]),
            low=float(last["low"]),
            close=float(last["close"]),
            timeframe="M5",
            close_epoch=int(last["epoch"]) + 300,
        )
        self.status.warmed_up = True
        self.status.last_price = self._current_forming.close
        self.status.last_m5_epoch = m5_list[-1].epoch
        self._sync_telemetry()
        bias_txt = "Going Up" if self.status.h1_bias == "LONG" else ("Going Down" if self.status.h1_bias == "SHORT" else "Sideways")
        self._log_event(
            "READY",
            f"Loaded recent price history · 1-Hour Trend: {bias_txt} · Watching {self.status.active_m15_pools} key price zones",
            epoch=m5_list[-1].close_epoch,
        )

    def process_ohlc_tick(self, ohlc: dict[str, Any]) -> TradeSignal | None:
        """Process a live Deriv `ohlc` tick; trigger L.S.F. evaluation strictly on bar close."""
        open_time = int(ohlc["open_time"])
        tick_bar = Candle(
            epoch=open_time,
            open=float(ohlc["open"]),
            high=float(ohlc["high"]),
            low=float(ohlc["low"]),
            close=float(ohlc["close"]),
            timeframe="M5",
            close_epoch=open_time + 300,
        )
        self.status.last_price = tick_bar.close
        self.status.last_heartbeat_utc = datetime.now(tz=timezone.utc).isoformat()

        if self._current_forming is None:
            self._current_forming = tick_bar
            return None

        # Same M5 bar still forming -> update forming OHLC and check pending LIMIT_RETEST touch
        if open_time == self._current_forming.epoch:
            self._current_forming = tick_bar
            if self._pending_limit_signal is not None:
                triggered = self._check_pending_limit_touch(tick_bar.close, tick_bar.close_epoch or (open_time + 300))
                if triggered is not None:
                    return triggered
            return None

        # New M5 open_time arrived -> previous bar is now 100% CLOSED!
        closed_m5 = self._current_forming
        self._current_forming = tick_bar
        return self._on_closed_m5(closed_m5)

    def _check_pending_limit_touch(self, price: float, epoch: int) -> TradeSignal | None:
        sig = self._pending_limit_signal
        if sig is None:
            return None
        spread = self.symbol_cfg.spread
        touched = (
            (price + spread) <= sig.entry_price
            if sig.direction == Direction.LONG
            else price >= sig.entry_price
        )
        if not touched:
            return None
        self._pending_limit_signal = None
        self._pending_limit_bars_left = 0
        self._emit_signal(sig, epoch)
        return sig

    def _emit_signal(self, sig: TradeSignal, epoch: int) -> None:
        self.status.signals_detected += 1
        act = "BUY (Price Up)" if sig.direction.value == "LONG" else "SELL (Price Down)"
        self._log_event("TRADE FOUND", f"High-confidence {act} setup at {sig.entry_price:.5f} (Score {sig.confluence_score}/100)", epoch=epoch)
        sig_dict = {
            "symbol": sig.symbol,
            "direction": sig.direction.value,
            "entry": sig.entry_price,
            "stop_loss": sig.stop_loss,
            "tp1": sig.tp1,
            "tp2": sig.tp2,
            "score": sig.confluence_score,
            "reason": sig.reason,
            "timestamp": sig.timestamp,
        }
        self.status.recent_signals.insert(0, sig_dict)
        self.status.recent_signals = self.status.recent_signals[:10]
        if self.on_signal is not None:
            self.on_signal(sig)

    def _on_closed_m5(self, closed_m5: Candle) -> TradeSignal | None:
        self._recent_m5.append(closed_m5)
        self.status.m5_bars_closed += 1
        self.status.last_m5_epoch = closed_m5.epoch
        ce = closed_m5.close_epoch or (closed_m5.epoch + 300)

        # Check pending LIMIT_RETEST bar expiry/fill on closed M5 bar
        if self._pending_limit_signal is not None:
            sig_p = self._pending_limit_signal
            spread = self.symbol_cfg.spread
            touched = (
                (closed_m5.low + spread) <= sig_p.entry_price
                if sig_p.direction == Direction.LONG
                else closed_m5.high >= sig_p.entry_price
            )
            if touched:
                self._pending_limit_signal = None
                self._pending_limit_bars_left = 0
                self._emit_signal(sig_p, ce)
                return sig_p
            self._pending_limit_bars_left -= 1
            if self._pending_limit_bars_left <= 0:
                self._pending_limit_signal = None
                self._log_event("EXPIRED", "Breakout retest limit expired without pullback fill", epoch=ce)

        # Aggregate closed M15 and H1 bars cleanly on exact UTC boundaries
        self._m15_bucket.append(closed_m5)
        if ce % 900 == 0:
            m15_bar = self._aggregate(self._m15_bucket, "M15", 900)
            self._m15_bucket.clear()
            sweeps = self.engine.on_m15_close(m15_bar)
            if self._tl_overlay is not self.engine:
                self._tl_overlay.on_m15_close(m15_bar)
            self._ctx_m15_rsi.update(m15_bar.close)
            self._ctx_m15_atr.update(m15_bar)
            self._ctx_m15_ema20.update(m15_bar.close)
            self._ctx_m15_ema50.update(m15_bar.close)
            self._ctx_m15_ema200.update(m15_bar.close)
            self._ctx_m15_st.update(m15_bar)
            self._ctx_m15_bb.update(m15_bar.close)
            self._ctx_m15_macd.update(m15_bar.close)
            self._ctx_m15_close = m15_bar.close
            self._scalp_engine.on_m15_candle(m15_bar)
            for sw in sweeps:
                move_txt = "dipped below a key floor and bounced back" if sw.direction.value == "LONG" else "spiked above a key ceiling and dropped back"
                watch_txt = "BUY (Up)" if sw.direction.value == "LONG" else "SELL (Down)"
                self._log_event(
                    "OPPORTUNITY",
                    f"Price {move_txt} near {sw.pool_price:.3f} — watching for a {watch_txt} confirmation",
                    epoch=ce,
                )

        self._h1_bucket.append(closed_m5)
        if ce % 3600 == 0:
            h1_bar = self._aggregate(self._h1_bucket, "H1", 3600)
            self._h1_bucket.clear()
            if self._tl_overlay is not self.engine:
                self._tl_overlay.on_h1_close(h1_bar)
            self._ctx_h1_fast.update(h1_bar.close)
            self._ctx_h1_slow.update(h1_bar.close)
            self._ctx_h1_close = h1_bar.close
            self._scalp_engine.on_h1_candle(h1_bar)
            for h4_c in self._ctx_h4_agg.update(h1_bar):
                self._ctx_h4_fast.update(h4_c.close)
                self._ctx_h4_slow.update(h4_c.close)
                self._ctx_h4_adx.update(h4_c)
                self._ctx_h4_close = h4_c.close
            if isinstance(self.engine, ForexAsianBreakoutEngine):
                prev_bias = self.engine.h4_bias
                tf_lbl = "4-Hour"
            elif isinstance(self.engine, ForexTrendPullbackEngine):
                prev_bias = self.engine.h4_trend
                tf_lbl = "4-Hour"
            elif isinstance(self.engine, (MT5TrendlineEngine, MT5SqueezeMACDEngine, MT5SuperTrendEngine)):
                prev_bias = self.engine.active_trend
                tf_lbl = "4-Hour" if self.engine.cfg.trend_tf.upper() == "H4" else "1-Hour"
            elif isinstance(self.engine, MT5H4BreakoutRetestEngine):
                prev_bias = self.engine.h4_trend
                tf_lbl = "4-Hour"
            elif isinstance(self.engine, MultiStrategyEnsembleEngine):
                prev_bias = self.engine.active_trend
                tf_lbl = "4-Hour"
            elif isinstance(self.engine, MT5MeanReversionEngine):
                prev_bias = Direction.NEUTRAL
                tf_lbl = "4-Hour"
            else:
                prev_bias = self.engine.h1_bias
                tf_lbl = "1-Hour"
            new_bias = self.engine.on_h1_close(h1_bar)
            if new_bias != prev_bias:
                new_txt = "Going Up" if new_bias.value == "LONG" else ("Going Down" if new_bias.value == "SHORT" else "Sideways")
                self._log_event(
                    "TREND SHIFT",
                    f"{tf_lbl} market direction changed to: {new_txt}",
                    epoch=ce,
                )

        sig = self.engine.on_m5_close(closed_m5)
        # Isolated Scalping evaluation (never alters Day-Trading engine or signal flow)
        try:
            scalp_sig = self._scalp_engine.on_m5_candle(closed_m5)
            if scalp_sig is not None and self.on_scalp_signal is not None:
                self.on_scalp_signal(scalp_sig)
        except Exception as scalp_exc:
            logger.debug("Scalp evaluation error on %s: %s", self.symbol, scalp_exc)
        # Isolated Fundamental FX Post-News Scalp evaluation (+10m..+90m after high-impact release)
        if self._news_scalp_engine is not None:
            try:
                post_events = (
                    self.news_events_provider(self.symbol, ce)
                    if self.news_events_provider is not None
                    else None
                )
                news_sig = self._news_scalp_engine.on_m5_candle(closed_m5, post_events)
                if news_sig is not None and self.on_scalp_signal is not None:
                    self.on_scalp_signal(news_sig)
            except Exception as n_exc:
                logger.debug("Fundamental news scalp error on %s: %s", self.symbol, n_exc)
        self._sync_telemetry()
        bias_txt = "Going Up" if self.status.h1_bias == "LONG" else ("Going Down" if self.status.h1_bias == "SHORT" else "Sideways")
        has_pending = (
            self._pending_limit_signal is not None
            if isinstance(self.engine, (ForexAsianBreakoutEngine, MultiStrategyEnsembleEngine))
            else (
                self.engine._pending_signal is not None
                if isinstance(
                    self.engine,
                    (ForexTrendPullbackEngine, MT5TrendlineEngine, MT5MeanReversionEngine, MT5SqueezeMACDEngine, MT5SuperTrendEngine, MT5H4BreakoutRetestEngine),
                )
                else bool(self.engine._pending_sweep)
            )
        )
        self._log_event(
            "CHECKING",
            f"Checked 5-min price ({closed_m5.close:.5f}) · Trend: {bias_txt} · Watching {self.status.active_m15_pools} key zones"
            + (" · Retest limit armed!" if has_pending else " · Waiting for a clean setup"),
            epoch=ce,
        )

        if sig is not None:
            if sig.order_type == "LIMIT" and sig.limit_expiry_bars > 0:
                self._pending_limit_signal = sig
                self._pending_limit_bars_left = sig.limit_expiry_bars
                self._log_event(
                    "LIMIT ARMED",
                    f"Waiting up to {sig.limit_expiry_bars * 5}m for pullback retest at {sig.entry_price:.5f}",
                    epoch=ce,
                )
                return None
            self._emit_signal(sig, ce)
        return sig

    def _aggregate(self, bars: list[Candle], tf: str, step: int) -> Candle:
        bucket_start = (bars[0].epoch // step) * step
        return Candle(
            epoch=bucket_start,
            open=bars[0].open,
            high=max(b.high for b in bars),
            low=min(b.low for b in bars),
            close=bars[-1].close,
            timeframe=tf,
            close_epoch=bucket_start + step,
        )

    def _sync_telemetry(self) -> None:
        self.status.h4_bias = self._ctx_h4_dir()
        self.status.h4_adx = round(self._ctx_h4_adx.value, 2) if self._ctx_h4_adx.value is not None else None
        self.status.m15_rsi = round(self._ctx_m15_rsi.value, 2) if self._ctx_m15_rsi.value is not None else None
        if isinstance(self.engine, (MT5TrendlineEngine, MT5SqueezeMACDEngine, MT5SuperTrendEngine)):
            self.status.h1_bias = self.engine.active_trend.value
            self.status.h1_ema_trend = self.engine.active_trend.value
            self.status.active_m15_pools = int(self._tl_overlay.support_line is not None) + int(self._tl_overlay.resistance_line is not None)
            return
        if isinstance(self.engine, MT5H4BreakoutRetestEngine):
            self.status.h1_bias = self.engine.h4_trend.value
            self.status.h1_ema_trend = self.engine.h4_trend.value
            self.status.active_m15_pools = len(self.engine.zones)
            return
        if isinstance(self.engine, MultiStrategyEnsembleEngine):
            self.status.h1_bias = self.engine.active_trend.value
            self.status.h1_ema_trend = self.engine.active_trend.value
            self.status.active_m15_pools = max(
                2,
                int(self._tl_overlay.support_line is not None) + int(self._tl_overlay.resistance_line is not None),
            )
            return
        if isinstance(self.engine, MT5MeanReversionEngine):
            self.status.h1_bias = "NEUTRAL"
            self.status.h1_ema_trend = "NEUTRAL"
            self.status.active_m15_pools = 2 if self.engine._bb.mid is not None else 0
            return
        if isinstance(self.engine, ForexTrendPullbackEngine):
            self.status.h1_bias = self.engine.h4_trend.value
            self.status.h1_ema_trend = self.engine.h4_trend.value
            self.status.active_m15_pools = 1 if self.engine._entry_ema.value is not None else 0
            return
        if isinstance(self.engine, ForexAsianBreakoutEngine):
            self.status.h1_bias = self.engine.h4_bias.value
            self.status.h1_ema_trend = self.engine.h4_bias.value
            self.status.active_m15_pools = int(self.engine._asian_high is not None) + int(self.engine._asian_low is not None)
            return
        self.status.h1_bias = self.engine.h1_bias.value
        self.status.h1_ema_trend = self.engine.h1_ema_trend.value
        self.status.active_m15_pools = len(self.engine.m15_liquidity.pools)

    def catchup_from_candles(self, raw_candles: list[dict[str, Any]]) -> int:
        """Replay any closed M5 bars missed during a brief reconnect gap without emitting stale signals."""
        if not raw_candles or len(raw_candles) < 2:
            return 0
        last_ep = int(self.status.last_m5_epoch or 0)
        closed_raw = sorted(raw_candles[:-1], key=lambda c: int(c["epoch"]))
        replayed = 0
        for c in closed_raw:
            ep = int(c["epoch"])
            if ep <= last_ep:
                continue
            bar = Candle(
                epoch=ep,
                open=float(c["open"]),
                high=float(c["high"]),
                low=float(c["low"]),
                close=float(c["close"]),
                timeframe="M5",
                close_epoch=ep + 300,
            )
            self._recent_m5.append(bar)
            self.status.last_m5_epoch = ep
            ce = bar.close_epoch or (ep + 300)
            self._m15_bucket.append(bar)
            if ce % 900 == 0:
                m15_bar = self._aggregate(self._m15_bucket, "M15", 900)
                self._m15_bucket.clear()
                self.engine.on_m15_close(m15_bar)
                if self._tl_overlay is not self.engine:
                    self._tl_overlay.on_m15_close(m15_bar)
                self._ctx_m15_rsi.update(m15_bar.close)
                self._ctx_m15_atr.update(m15_bar)
                self._ctx_m15_ema20.update(m15_bar.close)
                self._ctx_m15_ema50.update(m15_bar.close)
                self._ctx_m15_ema200.update(m15_bar.close)
                self._ctx_m15_st.update(m15_bar)
                self._ctx_m15_bb.update(m15_bar.close)
                self._ctx_m15_macd.update(m15_bar.close)
                self._ctx_m15_close = m15_bar.close
            self._h1_bucket.append(bar)
            if ce % 3600 == 0:
                h1_bar = self._aggregate(self._h1_bucket, "H1", 3600)
                self._h1_bucket.clear()
                self.engine.on_h1_close(h1_bar)
                if self._tl_overlay is not self.engine:
                    self._tl_overlay.on_h1_close(h1_bar)
                self._ctx_h1_fast.update(h1_bar.close)
                self._ctx_h1_slow.update(h1_bar.close)
                self._ctx_h1_close = h1_bar.close
                for h4_c in self._ctx_h4_agg.update(h1_bar):
                    self._ctx_h4_fast.update(h4_c.close)
                    self._ctx_h4_slow.update(h4_c.close)
                    self._ctx_h4_adx.update(h4_c)
                    self._ctx_h4_close = h4_c.close
            self.engine.on_m5_close(bar)
            replayed += 1

        last = raw_candles[-1]
        self._current_forming = Candle(
            epoch=int(last["epoch"]),
            open=float(last["open"]),
            high=float(last["high"]),
            low=float(last["low"]),
            close=float(last["close"]),
            timeframe="M5",
            close_epoch=int(last["epoch"]) + 300,
        )
        self.status.last_price = self._current_forming.close
        if replayed:
            self._sync_telemetry()
        return replayed

    async def _run_loop(self) -> None:
        self.status.running = True
        url = self.config.deriv.ws_url
        warmup_count = (
            5000
            if (
                self.secondary_strategy is not None
                or self.strategy in ("forex_asian_breakout", "forex_trend_pullback", "mt5_mean_reversion", "h4_breakout_retest")
            )
            else 800
        )
        # Stagger initial connections slightly so all 13 scanners never stampede Deriv at once
        await asyncio.sleep(random.uniform(0.15, 1.8))
        backoff_sec = 5.0

        while not self._stop_event.is_set():
            ping_task: asyncio.Task[None] | None = None
            try:
                async with websockets.connect(url, ping_interval=20, ping_timeout=20) as ws:
                    # On initial cold start, fetch ~400 H1 bars (~75-100 H4 bars) FIRST so H4 EMA(50) & ADX(14) wake up immediately
                    h1_seed: list[dict[str, Any]] | None = None
                    if not self.status.warmed_up:
                        try:
                            await ws.send(
                                json.dumps(
                                    {
                                        "ticks_history": self.symbol,
                                        "style": "candles",
                                        "granularity": 3600,
                                        "count": 400,
                                        "end": "latest",
                                        "req_id": 1001,
                                    }
                                )
                            )
                            raw_h1 = await asyncio.wait_for(ws.recv(), timeout=15.0)
                            h1_msg = json.loads(raw_h1)
                            if isinstance(h1_msg.get("candles"), list):
                                h1_seed = h1_msg["candles"]
                        except Exception as h1_exc:
                            logger.warning("LiveLSFScanner (%s) H1 seed skipped: %s", self.symbol, h1_exc)

                    req_count = 20 if self.status.warmed_up else warmup_count
                    await ws.send(
                        json.dumps(
                            {
                                "ticks_history": self.symbol,
                                "style": "candles",
                                "granularity": 300,
                                "count": req_count,
                                "end": "latest",
                                "subscribe": 1,
                                "req_id": 1002,
                            }
                        )
                    )
                    self.status.last_error = None
                    backoff_sec = 5.0

                    async def _app_ping() -> None:
                        while not self._stop_event.is_set():
                            await asyncio.sleep(20.0)
                            await ws.send(json.dumps({"ping": 1}))

                    ping_task = asyncio.create_task(_app_ping())
                    async for raw in ws:
                        if self._stop_event.is_set():
                            break
                        data = json.loads(raw)
                        if data.get("msg_type") == "ping" or "pong" in data:
                            continue
                        if "error" in data:
                            self.status.last_error = data["error"].get("message", "Deriv error")
                            break
                        if "candles" in data:
                            if not self.status.warmed_up:
                                self.warmup_from_candles(data["candles"], h1_raw_candles=h1_seed)
                            else:
                                self.catchup_from_candles(data["candles"])
                        elif "ohlc" in data:
                            self.process_ohlc_tick(data["ohlc"])
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.status.last_error = str(exc)
                logger.warning("LiveLSFScanner (%s) reconnecting in %.0fs: %s", self.symbol, backoff_sec, exc)
                await asyncio.sleep(backoff_sec + random.uniform(0.2, 1.2))
                backoff_sec = min(30.0, backoff_sec * 1.5)
            finally:
                if ping_task is not None:
                    ping_task.cancel()
                    try:
                        await ping_task
                    except BaseException:
                        pass
        self.status.running = False
