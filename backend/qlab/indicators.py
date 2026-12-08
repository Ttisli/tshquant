"""指标与形态识别：EMA、摆动点、头肩底 + 颈线。"""
from __future__ import annotations

import numpy as np
import pandas as pd


def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def swing_points(df: pd.DataFrame, left: int = 3, right: int = 3) -> tuple[list[int], list[int]]:
    """返回摆动高点/低点的行号。"""
    highs, lows = [], []
    h, l = df["high"].to_numpy(), df["low"].to_numpy()
    for i in range(left, len(df) - right):
        win_h = h[i - left:i + right + 1]
        win_l = l[i - left:i + right + 1]
        if h[i] == win_h.max():
            highs.append(i)
        if l[i] == win_l.min():
            lows.append(i)
    return highs, lows


def head_and_shoulders_bottom(df: pd.DataFrame, lookback: int = 80, tolerance: float = 0.035) -> pd.Series:
    """简化头肩底：左肩-头-右肩三个低点，头最低，两肩近似等高。

    返回与 df 等长的布尔序列，True 表示该根K线确认了形态并给出颈线。
    """
    flag = pd.Series(False, index=df.index)
    lows = df["low"].to_numpy()
    highs = df["high"].to_numpy()
    for i in range(lookback, len(df)):
        window_start = i - lookback
        seg = lows[window_start:i + 1]
        head_idx = int(np.argmin(seg))
        if head_idx < 5 or head_idx > len(seg) - 5:
            continue
        left_arg = int(np.argmin(seg[:head_idx]))
        right_arg = head_idx + 1 + int(np.argmin(seg[head_idx + 1:]))
        left, head, right = seg[left_arg], seg[head_idx], seg[right_arg]
        if not (head < left * 0.98 and head < right * 0.98):
            continue
        if abs(left - right) / head > tolerance:
            continue
        # 颈线取两肩之间最高点
        neck = float(np.max(highs[window_start + left_arg:window_start + right_arg + 1]))
        if highs[i] > neck * 0.995:
            flag.iloc[i] = True
    return flag


def necklines(df: pd.DataFrame, lookback: int = 80) -> pd.DataFrame:
    """给出每根K线的颈线上沿/下沿（用最近一次确认的形态）。"""
    h, l = df["high"].to_numpy(), df["low"].to_numpy()
    upper = np.full(len(df), np.nan)
    lower = np.full(len(df), np.nan)
    last_upper = last_lower = np.nan
    for i in range(len(df)):
        if i >= lookback and not np.isnan(upper[i - 1]):
            last_upper, last_lower = upper[i - 1], lower[i - 1]
        if i >= lookback:
            seg_l = l[i - lookback:i + 1]
            seg_h = h[i - lookback:i + 1]
            head_idx = int(np.argmin(seg_l))
            if 5 < head_idx < len(seg_l) - 5:
                left_arg = int(np.argmin(seg_l[:head_idx]))
                right_arg = head_idx + 1 + int(np.argmin(seg_l[head_idx + 1:]))
                left, head, right = seg_l[left_arg], seg_l[head_idx], seg_l[right_arg]
                if head < left * 0.98 and head < right * 0.98 and abs(left - right) / head <= 0.035:
                    last_upper = float(np.max(seg_h[left_arg:right_arg + 1]))
                    last_lower = float(np.min(seg_h[left_arg:right_arg + 1])) * 0.999
        upper[i], lower[i] = last_upper, last_lower
    out = df.copy()
    out["neckline_upper"] = upper
    out["neckline_lower"] = lower
    return out


def hs_setups(df: pd.DataFrame, lookback: int = 60, shoulder_tol: float = 0.08,
              head_depth: float = 0.01, hold_bars: int = 48) -> pd.DataFrame:
    """识别头肩底并给出颈线区间。

    返回列：neckline_upper（颈线）、neckline_lower（颈线下方缓冲）、armed（形态有效）
    """
    high = df["high"].to_numpy()
    low = df["low"].to_numpy()
    n = len(df)
    upper = np.full(n, np.nan)
    lower = np.full(n, np.nan)
    armed = np.zeros(n, dtype=bool)

    for i in range(lookback, n):
        seg_l = low[i - lookback:i + 1]
        seg_h = high[i - lookback:i + 1]
        head = int(np.argmin(seg_l))
        if head < 5 or head > len(seg_l) - 6:
            continue
        left = int(np.argmin(seg_l[:head]))
        right = head + 1 + int(np.argmin(seg_l[head + 1:]))
        l_val, h_val, r_val = seg_l[left], seg_l[head], seg_l[right]
        if h_val > l_val * (1 - head_depth) or h_val > r_val * (1 - head_depth):
            continue
        if abs(l_val - r_val) / h_val > shoulder_tol:
            continue
        neck = float(np.max(seg_h[left:right + 1]))
        # 形态确认后，颈线在 hold_bars 根内有效
        upper[i] = neck
        lower[i] = neck * 0.995
        armed[i] = True
        for k in range(i + 1, min(i + 1 + hold_bars, n)):
            if upper[k] != upper[k] or np.isnan(upper[k]):
                upper[k], lower[k], armed[k] = neck, neck * 0.995, True
    out = df.copy()
    out["neckline_upper"] = upper
    out["neckline_lower"] = lower
    out["armed"] = armed
    return out
