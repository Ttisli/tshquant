"""实时行情：直连 OKX 公共 K 线接口（无需鉴权）。"""
from __future__ import annotations

import time
from typing import Any

import httpx

BASE = "https://www.okx.com"
_cache: dict[str, tuple[float, list[dict]]] = {}


def to_inst(pair: str) -> str:
    if pair.endswith(":USDT"):
        return pair.replace("/", "-").replace(":USDT", "-SWAP")
    return pair.replace("/", "-")


OKX_BAR = {"1m": "1m", "3m": "3m", "5m": "5m", "15m": "15m", "30m": "30m",
           "1h": "1H", "2h": "2H", "4h": "4H", "6h": "6H", "12h": "12H", "1d": "1D"}


def fetch_candles(pair: str, limit: int = 240, bar: str = "5m", proxy: str = "", ttl: float = 2.0) -> dict:
    """返回 {pair, bars, source, ts}；失败抛异常由调用方兜底。"""
    inst = to_inst(pair)
    bar = OKX_BAR.get(bar, bar)
    key = f"{inst}:{bar}:{limit}"
    now = time.time()
    hit = _cache.get(key)
    if hit and now - hit[0] < ttl:
        return {"pair": pair, "bars": hit[1], "source": "okx-live", "cached": True, "ts": int(hit[0])}

    rows: list = []
    with httpx.Client(timeout=12, proxy=proxy or None, headers={"User-Agent": "qlab/0.2"}) as client:
        first = min(limit, 300)
        r = client.get(f"{BASE}/api/v5/market/candles",
                       params={"instId": inst, "bar": bar, "limit": str(first)})
        data: Any = r.json()
        if data.get("code") != "0":
            raise RuntimeError(f"{data.get('code')}: {data.get('msg')}")
        rows = data.get("data") or []
        # 不够就往回翻：history-candles 每页 100 根，最多翻到 limit
        cursor = rows[-1][0] if rows else None
        while cursor and len(rows) < limit:
            try:
                h = client.get(f"{BASE}/api/v5/market/history-candles",
                               params={"instId": inst, "bar": bar, "after": cursor, "limit": "100"})
                hj = h.json()
                more = hj.get("data") or []
            except Exception:
                break
            if not more:
                break
            rows.extend(more)
            cursor = more[-1][0]
            if len(more) < 100:
                break
    bars = []
    for row in reversed(rows):  # OKX 返回倒序，转正序
        ts, o, h, l, c, v = row[0], row[1], row[2], row[3], row[4], row[5]
        bars.append({
            "t": time.strftime("%m-%d %H:%M", time.localtime(int(ts) / 1000)),
            "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": float(v),
            "ts": int(ts),
        })
    _cache[key] = (now, bars)
    return {"pair": pair, "bars": bars, "source": "okx-live", "cached": False, "ts": int(now)}
