from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.models import Candle

DEFAULT_CACHE_DIR = Path("data/cache")

TIMEFRAME_SECONDS: dict[str, int] = {
    "M5": 300,
    "M15": 900,
    "H1": 3600,
}


def cache_path(symbol: str, timeframe: str = "M5", cache_dir: Path = DEFAULT_CACHE_DIR) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{symbol}_{timeframe}.csv"


def save_candles(
    df: pd.DataFrame,
    symbol: str,
    timeframe: str = "M5",
    cache_dir: Path = DEFAULT_CACHE_DIR,
) -> Path:
    path = cache_path(symbol, timeframe, cache_dir)
    out = df.copy()
    if "close_epoch" not in out.columns:
        step = TIMEFRAME_SECONDS[timeframe]
        out["close_epoch"] = out["epoch"] + step
    out = out[["epoch", "open", "high", "low", "close", "close_epoch"]]
    out = out.drop_duplicates(subset=["epoch"]).sort_values("epoch").reset_index(drop=True)
    out.to_csv(path, index=False)
    return path


def load_candles(
    symbol: str,
    timeframe: str = "M5",
    cache_dir: Path = DEFAULT_CACHE_DIR,
) -> pd.DataFrame:
    path = cache_path(symbol, timeframe, cache_dir)
    if not path.exists():
        raise FileNotFoundError(
            f"Cached candle file not found: {path}. Run `fetch` first."
        )
    df = pd.read_csv(path)
    df["epoch"] = df["epoch"].astype(int)
    if "close_epoch" not in df.columns:
        df["close_epoch"] = df["epoch"] + TIMEFRAME_SECONDS[timeframe]
    else:
        df["close_epoch"] = df["close_epoch"].astype(int)
    for col in ("open", "high", "low", "close"):
        df[col] = df[col].astype(float)
    return df.sort_values("epoch").reset_index(drop=True)


def resample_m5_to_htf(m5_df: pd.DataFrame, target_tf: str) -> pd.DataFrame:
    """Deterministically resample M5 candles into M15 or H1 candles with exact `close_epoch`.

    Each resampled candle's `epoch` is aligned to UTC bucket start (floor to 900s or 3600s),
    and its `close_epoch` is `epoch + bucket_seconds`.
    A higher-timeframe candle is ONLY exposed to the backtest engine once the current M5 bar's
    `close_epoch >= htf.close_epoch`, guaranteeing zero lookahead leakage.
    """
    if target_tf not in ("M15", "H1"):
        raise ValueError(f"target_tf must be 'M15' or 'H1', got '{target_tf}'")

    if m5_df.empty:
        return pd.DataFrame(
            columns=["epoch", "open", "high", "low", "close", "close_epoch"]
        )

    bucket_sec = TIMEFRAME_SECONDS[target_tf]
    work = m5_df.sort_values("epoch").copy()
    work["bucket"] = (work["epoch"] // bucket_sec) * bucket_sec

    grouped = (
        work.groupby("bucket", sort=True)
        .agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
        )
        .reset_index()
        .rename(columns={"bucket": "epoch"})
    )
    grouped["epoch"] = grouped["epoch"].astype(int)
    grouped["close_epoch"] = grouped["epoch"] + bucket_sec
    return grouped[["epoch", "open", "high", "low", "close", "close_epoch"]]


def dataframe_to_candles(df: pd.DataFrame, timeframe: str) -> list[Candle]:
    """Convert an OHLC DataFrame into a list of immutable `Candle` objects."""
    step = TIMEFRAME_SECONDS.get(timeframe, 300)
    epochs = df["epoch"].to_numpy()
    opens = df["open"].to_numpy()
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    closes = df["close"].to_numpy()
    close_epochs = (
        df["close_epoch"].to_numpy()
        if "close_epoch" in df.columns
        else epochs + step
    )
    return [
        Candle(
            epoch=int(ep),
            open=float(o),
            high=float(h),
            low=float(lo),
            close=float(c),
            timeframe=timeframe,
            close_epoch=int(ce),
        )
        for ep, o, h, lo, c, ce in zip(epochs, opens, highs, lows, closes, close_epochs)
    ]
