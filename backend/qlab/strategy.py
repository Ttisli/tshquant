"""策略：5 分钟进出 + 1 小时头肩底颈线 + EMA200 趋势过滤。"""
from __future__ import annotations

import pandas as pd

from . import indicators
from .config import Settings
from .data import resample


def build_features(df5: pd.DataFrame, settings: Settings) -> pd.DataFrame:
    df = df5.copy()
    df["ema_trend"] = indicators.ema(df["close"], settings.trend_ema)

    df1h = indicators.hs_setups(resample(df5, "1h"), lookback=60)

    merged = pd.merge_asof(
        df.sort_values("date"),
        df1h[["date", "neckline_upper", "neckline_lower", "armed"]].sort_values("date"),
        on="date",
        direction="backward",
    )
    merged["armed"] = merged["armed"].fillna(False).astype(bool)
    return merged


def entry_signal(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    cross_up = (prev_close <= df["neckline_lower"]) & (df["close"] > df["neckline_lower"])
    cond = (
        df["armed"].fillna(False)
        & cross_up.fillna(False)
        & (df["close"] < df["neckline_upper"])
        & (df["close"] > df["ema_trend"])
    )
    return cond.fillna(False)


def exit_signal(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    return ((prev_close <= df["neckline_upper"]) & (df["close"] > df["neckline_upper"])).fillna(False)
