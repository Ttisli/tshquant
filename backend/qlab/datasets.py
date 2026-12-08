"""本地行情数据集：扫描、摘要、从 OKX 下载。"""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd

from .data import COLUMNS


def scan(data_dir: Path) -> list[dict]:
    out = []
    for path in sorted(list(data_dir.glob("*.feather")) + list(data_dir.glob("*.parquet"))
                       + list(data_dir.glob("futures/*.feather")) + list(data_dir.glob("futures/*.parquet"))):
        try:
            df = pd.read_feather(path) if path.suffix == ".feather" else pd.read_parquet(path)
            if "date" not in df.columns:
                continue
            start = pd.to_datetime(df["date"].iloc[0], utc=True)
            end = pd.to_datetime(df["date"].iloc[-1], utc=True)
            out.append({
                "name": path.name,
                "path": str(path.relative_to(data_dir.parent)),
                "rows": int(len(df)),
                "start": start.strftime("%Y-%m-%d %H:%M"),
                "end": end.strftime("%Y-%m-%d %H:%M"),
                "size_mb": round(path.stat().st_size / 1024 / 1024, 2),
                "pair": _guess_pair(path.name),
            })
        except Exception:
            continue
    return out


def _guess_pair(name: str) -> str:
    base = name.rsplit(".", 1)[0]
    parts = base.split("-")
    return parts[0]


def to_okx_inst(pair: str) -> str:
    """BTC/USDT:USDT -> BTC-USDT-SWAP ; BTC/USDT -> BTC-USDT"""
    if pair.endswith(":USDT"):
        return pair.replace("/", "-").replace(":USDT", "-SWAP")
    return pair.replace("/", "-")


def download(pair: str, data_dir: Path, start_ms: int, end_ms: int, bar: str = "5m",
             proxy: str = "", max_pages: int = 400, batch_days: int = 30,
             progress=None) -> dict:
    """分批从 OKX 抓取并流式写盘（parquet），内存占用与总区间无关。

    每批 batch_days 天，抓到一批就落一版文件，避免把整段历史堆在内存里。
    """
    import httpx
    import pyarrow as pa
    import pyarrow.parquet as pq

    inst = to_okx_inst(pair)
    step = {"5m": 300_000, "15m": 900_000, "1h": 3_600_000}.get(bar, 300_000)
    out_dir = data_dir / ("futures" if pair.endswith(":USDT") else "")
    out_dir.mkdir(parents=True, exist_ok=True)
    name = pair.replace("/", "_").replace(":", "_") + f"-{bar}"
    target = out_dir / f"{name}.parquet"

    rows: list[list] = []
    total = 0
    writer = None
    since = start_ms
    client = httpx.Client(timeout=25, proxy=proxy or None,
                          headers={"User-Agent": "qlab/0.2"})
    pages = 0
    batch_end = min(start_ms + batch_days * 86_400_000, end_ms)

    def flush():
        nonlocal rows, writer, total
        if not rows:
            return
        df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume",
                                         "volCcy", "volCcyQuote", "confirm"])
        df["ts"] = df["ts"].astype("int64")
        for c in ("open", "high", "low", "close", "volume"):
            df[c] = df[c].astype(float)
        df["date"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
        table = pa.Table.from_pandas(df[COLUMNS], preserve_index=False)
        if writer is None:
            writer = pq.ParquetWriter(target, table.schema)
        writer.write_table(table)
        total += len(df)
        rows = []
        if progress:
            progress(total)

    while since < end_ms and pages < max_pages:
        try:
            r = client.get("https://www.okx.com/api/v5/market/history-candles",
                           params={"instId": inst, "bar": bar, "after": since, "limit": 300})
            data = r.json().get("data") or []
        except Exception:
            time.sleep(1)
            pages += 1
            continue
        pages += 1
        if not data:
            since += 300 * step
            continue
        rows.extend(data)
        last = int(data[-1][0])
        since = last + step
        if len(rows) >= 20_000 or since >= batch_end:
            flush()
            batch_end = min(batch_end + batch_days * 86_400_000, end_ms)
        time.sleep(0.05)
    flush()
    if writer is not None:
        writer.close()
    if total == 0:
        return {"pair": pair, "rows": 0, "error": "没有取到数据"}
    return {"pair": pair, "rows": int(total), "file": str(target.relative_to(data_dir.parent))}
