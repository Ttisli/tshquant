"""信号对齐自检：把同一时段回测的开仓点和实盘事件按 5m 对齐，列出差异与原因。

用途：回答「回测开了、实盘没开」到底卡在哪一条。逐根给出五个条件的判定：
形态存在 / 形态有效 / 穿越颈线 / 未破对侧颈线 / EMA200 同侧。
五条全过却没开，就归到配置差异（币池、预热窗口、代码版本）。

读本地 feather 做判定，所以只在有本地数据的时间段内有效。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

DATA_ROOT = Path("/root/quant/freqtrade/user_data/data/okx/futures")
RUNTIME = Path(__file__).resolve().parent.parent / "runtime"
BAR_MS = 300_000


def _feather(pair: str) -> Path | None:
    base = pair.split(":")[0].replace("/", "_") + "_USDT"
    for cand in (f"{base}-5m-futures.feather", f"{base}-5m-futures.feather"):
        p = DATA_ROOT / cand
        if p.exists():
            return p
    return None


def _load_5m(pair: str) -> pd.DataFrame | None:
    path = _feather(pair)
    if not path:
        return None
    df = pd.read_feather(path)
    return df.set_index("date").sort_index()


def _pivots(df: pd.DataFrame, left: int = 4, right: int = 4):
    ph = df["high"].shift(right)
    ph = ph[(ph.shift(left) < ph) & (ph.shift(-right) < ph)]
    pl = df["low"].shift(right)
    pl = pl[(pl.shift(left) > pl) & (pl.shift(-right) > pl)]
    return ph, pl


def _detect_1h(df: pd.DataFrame, threshold: int = 10) -> pd.DataFrame:
    """与策略完全一致的头肩检测：先多头后空头，空头会在同一区间清掉多头标志。"""
    # 必须用位置索引：枢轴判断是按下标做的，DatetimeIndex 会让 i in pl.index 永远为假
    out = df.reset_index(drop=True).copy()
    out["bull"] = 0
    out["bear"] = 0
    out["neck"] = np.nan
    ph, pl = _pivots(out)
    for i in range(len(out)):
        if i < 4 or i > len(out) - 5:
            continue
        if i in pl.index and i - 1 in pl.index and i + 1 in pl.index and pl[i] < pl[i - 1] and pl[i] < pl[i + 1]:
            neck = (out["high"].iat[i - 4] + out["high"].iat[i + 4]) / 2
            for j in range(threshold + 1):
                if i + j >= len(out):
                    break
                out.iat[i + j, out.columns.get_loc("bear")] = 0
                out.iat[i + j, out.columns.get_loc("bull")] = 1
                out.iat[i + j, out.columns.get_loc("neck")] = neck
        if i in ph.index and i - 1 in ph.index and i + 1 in ph.index and ph[i] > ph[i - 1] and ph[i] > ph[i + 1]:
            neck = (out["low"].iat[i - 4] + out["low"].iat[i + 4]) / 2
            for j in range(threshold + 1):
                if i + j >= len(out) or out["bear"].iat[i + j] == 1:
                    break
                out.iat[i + j, out.columns.get_loc("bull")] = 0
                out.iat[i + j, out.columns.get_loc("bear")] = 1
                out.iat[i + j, out.columns.get_loc("neck")] = neck
    return out


def _atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """用和策略一样的 TA-Lib ATR（Wilder 平滑），否则颈线带宽会差一点，穿越判定跟着翻。"""
    try:
        import talib.abstract as ta
        return ta.ATR(df, timeperiod=period)
    except Exception:                              # 没装 talib 就退回简单版
        high, low, close = df["high"], df["low"], df["close"].shift(1)
        tr = pd.concat([high - low, (high - close).abs(), (low - close).abs()], axis=1).max(axis=1)
        return tr.rolling(period).mean()


def _conditions(pair: str, bar_ms: int) -> dict | None:
    """给出这一根 5m 的逐条条件判定（口径与策略一致：1h 只用已收盘的那根）。"""
    d5 = _load_5m(pair)
    if d5 is None or d5.empty:
        return None
    cut = pd.Timestamp(bar_ms, unit="ms", tz="UTC")
    if cut > d5.index[-1]:
        return None
    t5 = d5.loc[:cut]
    if len(t5) < 210:                      # EMA200 至少要有 210 根才稳定
        return None

    h1 = pd.DataFrame({
        "high": d5["high"].resample("1h").max(),
        "low": d5["low"].resample("1h").min(),
        "close": d5["close"].resample("1h").last(),
    }).dropna()
    dates = h1.index
    h1 = _detect_1h(h1)
    h1.index = dates
    h1["atr"] = _atr(h1)

    def view_at(ts):
        """ts 时刻能看到的 1h 数据：去掉还没收盘的那根。"""
        v = h1.loc[:ts]
        if len(v) and v.index[-1] >= pd.Timestamp(ts).floor("1h"):
            v = v.iloc[:-1]
        return v.tail(300)          # 与策略的 startup_candle_count 对齐，窗口外的枢轴不算

    def band(r):
        n = float(r["neck"])
        a = float(r["atr"]) if not pd.isna(r["atr"]) else 0.0
        return n, n + a, n - a

    cur = view_at(cut)
    pre = view_at(cut - pd.Timedelta(minutes=5))
    if cur.empty:
        return None
    row, prow = cur.iloc[-1], pre.iloc[-1] if not pre.empty else cur.iloc[-1]
    neck, up, lo = band(row)
    _, p_up, p_lo = band(prow)
    atr = up - neck

    close = float(t5["close"].iloc[-1])
    prev = float(t5["close"].iloc[-2])
    ema = float(t5["close"].ewm(span=200, adjust=False).mean().iloc[-1])
    bull, bear = int(row["bull"]), int(row["bear"])
    valid = bool(neck > 0 and up > 0 and lo > 0
                 and up < close * 3 and atr < close * 0.5)

    out = {"pair": pair, "time": cut.strftime("%m-%d %H:%M"),
           "close": round(close, 6), "ema": round(ema, 6),
           "bear": bear, "bull": bull, "valid": valid,
           "neck": round(neck, 6), "up": round(up, 6), "low": round(lo, 6)}
    if bear:
        out["side"] = "short"
        out["cross"] = bool(p_up > 0 and prev >= p_up and close < up)
        out["hold_other"] = bool(close > lo)
        out["ema_ok"] = bool(close < ema)
    elif bull:
        out["side"] = "long"
        out["cross"] = bool(p_lo > 0 and prev <= p_lo and close > lo)
        out["hold_other"] = bool(close < up)
        out["ema_ok"] = bool(close > ema)
    else:
        out["side"] = "-"
        out["cross"] = out["hold_other"] = out["ema_ok"] = False
    out["all_ok"] = bool(out["side"] != "-" and valid and out["cross"]
                         and out["hold_other"] and out["ema_ok"])
    return out


def _live_entries() -> dict[tuple[str, int], dict]:
    """实盘成交里记为开仓的，按 (币, 5m 桶) 建索引。"""
    out: dict[tuple[str, int], dict] = {}
    db = RUNTIME / "bot_trades.sqlite"
    if db.exists():
        try:
            con = sqlite3.connect(db)
            for pair, od, side in con.execute(
                    "select pair, open_date, is_short from trades"):
                try:
                    ts = int(pd.Timestamp(od, tz="UTC").timestamp() * 1000)
                except Exception:
                    continue
                out[(pair, ts // BAR_MS * BAR_MS)] = {"side": "short" if side else "long",
                                                      "live": True, "date": od}
        except Exception:
            pass
    return out


def run(start: str, end: str, pairs: list[str], *, backtest_trades: list[dict] | None = None) -> dict:
    """对齐回测与实盘的开仓点。backtest_trades 传入回测结果里的 trades。"""
    live = _live_entries()
    bt: dict[tuple[str, int], dict] = {}
    for t in backtest_trades or []:
        ts = int(t.get("entry_ts") or 0)
        bt[(t.get("pair"), ts // BAR_MS * BAR_MS)] = t

    rows = []
    only_bt = only_live = both = 0
    for key in sorted(set(bt) | set(live), key=lambda k: (k[1], k[0] or "")):
        pair, bar = key
        t = bt.get(key)
        l = live.get(key)
        item = {"pair": pair, "bar": datetime.fromtimestamp(bar / 1000, tz=timezone(timedelta(hours=8)))
                .strftime("%m-%d %H:%M"), "backtest": bool(t), "live": bool(l),
                "side": (t or l or {}).get("side")}
        if t and l:
            both += 1
        elif t and not l:
            only_bt += 1
            # freqtrade 是在信号那根的下一根开盘成交，所以条件要对着前一根看
            cond = _conditions(pair, bar - BAR_MS)
            if cond is None or not (cond["cross"] or cond["all_ok"]):
                alt = _conditions(pair, bar)
                if alt and (alt["all_ok"] or (alt["cross"] and not (cond or {}).get("cross"))):
                    cond = alt
            item["detail"] = cond
            if cond and cond["all_ok"]:
                item["reason"] = "条件全过但实盘没开：币池/预热窗口/代码版本差异"
            elif cond:
                fails = []
                if cond["side"] == "-":
                    fails.append("该根没有形态")
                else:
                    if not cond["valid"]:
                        fails.append("形态判无效")
                    if not cond["cross"]:
                        fails.append("没有穿越颈线")
                    if not cond["hold_other"]:
                        fails.append("已破对侧颈线")
                    if not cond["ema_ok"]:
                        fails.append("EMA200 在错误一侧")
                item["reason"] = "、".join(fails) or "条件不全"
            else:
                item["reason"] = "本地没有这段数据"
        else:
            only_live += 1
            item["reason"] = "实盘开了但回测没有：多半是该币不在回测币池，或实盘手动/强制开仓"
        rows.append(item)

    return {"range": f"{start} ~ {end}", "pairs": len(pairs),
            "backtest_only": only_bt, "live_only": only_live, "both": both,
            "rows": rows[-80:]}
