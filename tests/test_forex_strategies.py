from __future__ import annotations

from src.backtest.simulator import BacktestSimulator
from src.config import load_config
from src.engine.forex_strategies import (
    ForexAsianBreakoutConfig,
    ForexAsianBreakoutEngine,
    ForexTrendPullbackConfig,
    ForexTrendPullbackEngine,
    H4CandleAggregator,
    IncrementalADX,
)
from src.models import Candle


def _make_h1_series(start_epoch: int, count: int, step: float = 0.0010) -> list[Candle]:
    candles: list[Candle] = []
    px = 1.1000
    for i in range(count):
        ep = start_epoch + i * 3600
        o = px
        c = px + step
        h = max(o, c) + abs(step) * 0.4
        l = min(o, c) - abs(step) * 0.2
        candles.append(Candle(epoch=ep, open=o, high=h, low=l, close=c, timeframe="H1", close_epoch=ep + 3600))
        px = c
    return candles


def test_h4_aggregator_zero_lookahead_boundaries() -> None:
    agg = H4CandleAggregator()
    # Start at 00:00 UTC (multiple of 14400)
    h1s = _make_h1_series(1_700_006_400, 8, step=0.0005)
    emitted: list[Candle] = []
    for idx, c in enumerate(h1s):
        out = agg.update(c)
        if idx in (3, 7):
            assert len(out) == 1
            emitted.extend(out)
        else:
            assert out == []

    assert len(emitted) == 2
    assert emitted[0].open == h1s[0].open
    assert emitted[0].close == h1s[3].close
    assert emitted[0].high == max(x.high for x in h1s[:4])
    assert emitted[0].low == min(x.low for x in h1s[:4])
    assert emitted[0].close_epoch == h1s[3].close_epoch


def test_incremental_adx_rises_in_clean_trend() -> None:
    adx = IncrementalADX(period=14)
    vals: list[float] = []
    for c in _make_h1_series(1_700_006_400, 60, step=0.0012):
        v = adx.update(c)
        if v is not None:
            assert 0.0 <= v <= 100.0
            vals.append(v)
    assert vals
    assert vals[-1] > 40.0


def test_forex_strategies_zero_lookahead_prefix_invariance() -> None:
    """Truncating future bars must not alter signals emitted before the cutoff."""
    from src.data.storage import dataframe_to_candles, load_candles, resample_m5_to_htf

    cfg = load_config()
    df = load_candles("frxEURUSD", "M5").iloc[:8000].copy()
    cut = 5000
    cut_epoch = int(df.iloc[cut - 1]["close_epoch"])

    full_m5 = dataframe_to_candles(df, "M5")
    full_m15 = dataframe_to_candles(resample_m5_to_htf(df, "M15"), "M15")
    full_h1 = dataframe_to_candles(resample_m5_to_htf(df, "H1"), "H1")

    pref_df = df.iloc[:cut].copy()
    pref_m5 = dataframe_to_candles(pref_df, "M5")
    pref_m15 = dataframe_to_candles(resample_m5_to_htf(pref_df, "M15"), "M15")
    pref_h1 = dataframe_to_candles(resample_m5_to_htf(pref_df, "H1"), "H1")

    for strat, kwargs in [
        ("forex_trend_pullback", {"fx_trend_config": ForexTrendPullbackConfig(entry_tf="H1", min_h4_adx=20.0)}),
        ("forex_asian_breakout", {"fx_breakout_config": ForexAsianBreakoutConfig(entry_mode="MARKET", use_h4_trend_filter=False, max_asian_range_atr=0.75)}),
        ("forex_asian_breakout", {"fx_breakout_config": ForexAsianBreakoutConfig(entry_mode="LIMIT_RETEST", use_h4_trend_filter=False, max_asian_range_atr=0.75)}),
    ]:
        res_full = BacktestSimulator(cfg, "frxEURUSD", strategy=strat, **kwargs).run(full_m5, full_m15, full_h1)
        res_pref = BacktestSimulator(cfg, "frxEURUSD", strategy=strat, **kwargs).run(pref_m5, pref_m15, pref_h1)

        full_entries = [
            (t.entry_epoch, t.direction, round(t.entry_price, 6))
            for t in res_full.trades
            if t.entry_epoch <= cut_epoch
        ]
        pref_entries = [
            (t.entry_epoch, t.direction, round(t.entry_price, 6))
            for t in res_pref.trades
        ]
        assert full_entries == pref_entries
