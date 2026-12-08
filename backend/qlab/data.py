"""行情数据层：优先本地 parquet/feather，缺失时回落到 OKX REST。"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Iterable

import pandas as pd

COLUMNS = ["date", "open", "high", "low", "close", "volume"]


def _file_candidates(data_dir: Path, pair: str) -> Iterable[Path]:
    stem = pair.replace("/", "_").replace(":", "_")
    for suffix in (".parquet", ".feather"):
        yield data_dir / f"{stem}-5m{suffix}"
        yield data_dir / "futures" / f"{stem}-5m{suffix}"


def load_local(pair: str, data_dir: Path) -> pd.DataFrame | None:
    for path in _file_candidates(data_dir, pair):
        if path.exists():
            df = pd.read_feather(path) if path.suffix == ".feather" else pd.read_parquet(path)
            df = df[COLUMNS].copy()
            df["date"] = pd.to_datetime(df["date"], utc=True)
            return df.sort_values("date").reset_index(drop=True)
    return None


def resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    out = (
        df.set_index("date")
        .resample(rule)
        .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        .dropna()
        .reset_index()
    )
    return out


def slice_range(df: pd.DataFrame, start: str | None, end: str | None) -> pd.DataFrame:
    if start:
        df = df[df["date"] >= pd.Timestamp(start, tz="UTC")]
    if end:
        df = df[df["date"] <= pd.Timestamp(end, tz="UTC")]
    return df.reset_index(drop=True)


def month_key(ts_ms: int) -> str:
    return time.strftime("%Y-%m", time.gmtime(ts_ms / 1000))
