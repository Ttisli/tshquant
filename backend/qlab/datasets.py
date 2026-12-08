"""本地行情数据集：扫描、摘要、从 OKX 增量补齐 K线（不覆盖已有数据）。"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pandas as pd

from .data import COLUMNS

BAR_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
    "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "6h": 21_600_000, "1d": 86_400_000,
}


# ---------- 路径规则 ----------
def is_swap(pair: str) -> bool:
    return ":" in pair


def stem_of(pair: str) -> str:
    return pair.replace("/", "_").replace(":", "_")


def target_path(data_dir: Path, pair: str, bar: str = "5m") -> Path:
    """永续：data/futures/BTC_USDT_USDT-5m-futures.feather（freqtrade 直接可读）
    现货：data/BTC_USDT-5m.feather"""
    stem = stem_of(pair)
    if is_swap(pair):
        return Path(data_dir) / "futures" / f"{stem}-{bar}-futures.feather"
    return Path(data_dir) / f"{stem}-{bar}.feather"


def _legacy_paths(data_dir: Path, pair: str, bar: str) -> list[Path]:
    """历史版本下载器留下的文件名，合并时一并读进来，避免旧数据丢掉。"""
    stem = stem_of(pair)
    out: list[Path] = []
    for base in (f"{stem}-{bar}-futures", f"{stem}-{bar}"):
        for sub in ("futures", ""):
            for ext in (".feather", ".parquet"):
                out.append((Path(data_dir) / sub / f"{base}{ext}") if sub
                           else (Path(data_dir) / f"{base}{ext}"))
    return out


def _read(path: Path) -> pd.DataFrame | None:
    try:
        df = pd.read_feather(path) if path.suffix == ".feather" else pd.read_parquet(path)
    except Exception:
        return None
    if "date" not in df.columns:
        return None
    df = df[COLUMNS].copy()
    df["date"] = pd.to_datetime(df["date"], utc=True)
    return df


# ---------- 扫描 ----------
def scan(data_dir: Path) -> list[dict]:
    data_dir = Path(data_dir)
    out = []
    seen: set[Path] = set()
    for path in sorted(list(data_dir.glob("*.feather")) + list(data_dir.glob("*.parquet"))
                       + list(data_dir.glob("futures/*.feather"))
                       + list(data_dir.glob("futures/*.parquet"))):
        real = path.resolve()
        if real in seen:
            continue
        seen.add(real)
        try:
            df = pd.read_feather(path, columns=["date"]) if path.suffix == ".feather" \
                else pd.read_parquet(path, columns=["date"])
            if not len(df):
                continue
            start = pd.to_datetime(df["date"].iloc[0], utc=True)
            end = pd.to_datetime(df["date"].iloc[-1], utc=True)
            out.append({
                "name": path.name,
                "path": str(path.relative_to(data_dir.parent)) if data_dir.parent in path.parents
                        else str(path),
                "dir": str(path.parent.relative_to(data_dir)) or ".",
                "rows": int(len(df)),
                "start": start.strftime("%Y-%m-%d %H:%M"),
                "end": end.strftime("%Y-%m-%d %H:%M"),
                "start_ms": int(start.timestamp() * 1000),
                "end_ms": int(end.timestamp() * 1000),
                "size_mb": round(path.stat().st_size / 1024 / 1024, 2),
                "pair": _guess_pair(path.name),
            })
        except Exception:
            continue
    out.sort(key=lambda d: (d["pair"], d["name"]))
    return out


def _guess_pair(name: str) -> str:
    base = name.rsplit(".", 1)[0]
    return base.split("-")[0]


def to_okx_inst(pair: str) -> str:
    """BTC/USDT:USDT -> BTC-USDT-SWAP ; BTC/USDT -> BTC-USDT"""
    if pair.endswith(":USDT"):
        return pair.replace("/", "-").replace(":USDT", "-SWAP")
    return pair.replace("/", "-")


# ---------- 已有数据 & 缺口 ----------
def load_existing(data_dir: Path, pair: str, bar: str = "5m") -> tuple[pd.DataFrame | None, list[Path]]:
    """读入该交易对现有全部 K线（含历史文件名的旧文件），按时间去重升序。"""
    target = target_path(data_dir, pair, bar)
    paths = [target] + [p for p in _legacy_paths(data_dir, pair, bar) if p != target]
    frames, used = [], []
    for p in paths:
        if not p.exists():
            continue
        df = _read(p)
        if df is None or not len(df):
            continue
        frames.append(df)
        used.append(p)
    if not frames:
        return None, []
    df = pd.concat(frames, ignore_index=True)
    df = df.drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
    return df, used


def find_gaps(existing: pd.DataFrame | None, start_ms: int, end_ms: int, step_ms: int) -> list[tuple[int, int]]:
    """请求区间里现有数据没覆盖的部分。"""
    if existing is None or not len(existing):
        return [(start_ms, end_ms)]
    lo = int(existing["date"].iloc[0].timestamp() * 1000)
    hi = int(existing["date"].iloc[-1].timestamp() * 1000)
    gaps: list[tuple[int, int]] = []
    if start_ms < lo:
        gaps.append((start_ms, min(lo, end_ms)))
    if end_ms > hi + step_ms:
        gaps.append((max(hi + step_ms, start_ms), end_ms))
    return [(a, b) for a, b in gaps if a < b]


# ---------- 抓取 ----------
def _fetch(inst: str, bar: str, start_ms: int, end_ms: int, proxy: str,
           tmp_path: Path, max_pages: int = 20000, progress=None) -> int:
    """从 end_ms 向 start_ms 回溯翻页，边抓边写临时 parquet，返回抓到的根数。"""
    import httpx
    import pyarrow as pa
    import pyarrow.parquet as pq

    step = BAR_MS.get(bar, 300_000)
    client = httpx.Client(timeout=25, proxy=proxy or None,
                          headers={"User-Agent": "qlab/0.3"})
    writer = None
    total = 0
    pending: list[list] = []
    cursor = end_ms
    pages = 0
    empty = 0

    def flush() -> None:
        nonlocal writer, total, pending
        if not pending:
            return
        df = pd.DataFrame(pending, columns=["ts", "open", "high", "low", "close", "volume",
                                           "volCcy", "volCcyQuote", "confirm"])
        df["ts"] = df["ts"].astype("int64")
        for c in ("open", "high", "low", "close", "volume"):
            df[c] = df[c].astype(float)
        df["date"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
        table = pa.Table.from_pandas(df[COLUMNS], preserve_index=False)
        if writer is None:
            writer = pq.ParquetWriter(tmp_path, table.schema)
        writer.write_table(table)
        total += len(df)
        pending = []
        if progress:
            progress(total)

    try:
        while pages < max_pages:
            try:
                r = client.get("https://www.okx.com/api/v5/market/history-candles",
                               params={"instId": inst, "bar": bar, "after": cursor, "limit": 300})
                data = r.json().get("data") or []
            except Exception:
                time.sleep(1.0)
                pages += 1
                continue
            pages += 1
            if not data:
                empty += 1
                if empty >= 3:            # OKX 到历史尽头了
                    break
                cursor -= 300 * step
                continue
            empty = 0
            stamps = [int(x[0]) for x in data]
            pending.extend([x for x in data if start_ms <= int(x[0]) < end_ms])
            oldest = min(stamps)
            if oldest <= start_ms:
                break
            cursor = oldest
            if len(pending) >= 20_000:
                flush()
            time.sleep(0.04)
    finally:
        flush()
        if writer is not None:
            writer.close()
        client.close()
    return total


def _write_atomic(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    df[COLUMNS].to_feather(tmp) if path.suffix == ".feather" else df[COLUMNS].to_parquet(tmp)
    os.replace(tmp, path)


def rebuild_derived(data_dir: Path, pair: str, from_bar: str = "5m",
                    targets: tuple[str, ...] = ("1h", "1d")) -> list[str]:
    """5m 更新后，把 1h/1d 这类派生周期重算一遍（仅在落后时）。返回重算的文件名。"""
    src = target_path(data_dir, pair, from_bar)
    if not src.exists():
        return []
    base = _read(src)
    if base is None or not len(base):
        return []
    rebuilt = []
    for tf in targets:
        dst = target_path(data_dir, pair, tf)
        if dst.exists():
            old = _read(dst)
            if old is not None and len(old) and old["date"].iloc[-1] >= base["date"].iloc[-1]:
                continue
        res = (base.set_index("date").resample(tf)
               .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
               .dropna().reset_index())
        _write_atomic(res, dst)
        rebuilt.append(dst.name)
    return rebuilt


def download(pair: str, data_dir: Path, start_ms: int, end_ms: int, bar: str = "5m",
             proxy: str = "", max_pages: int = 20000, progress=None,
             derived: bool = True) -> dict:
    """增量补齐：只抓请求区间里还缺的部分，并进原文件（按时间去重），绝不覆盖已有 K线。"""
    data_dir = Path(data_dir)
    inst = to_okx_inst(pair)
    step = BAR_MS.get(bar, 300_000)
    target = target_path(data_dir, pair, bar)
    existing, used = load_existing(data_dir, pair, bar)
    gaps = find_gaps(existing, start_ms, end_ms, step)
    base = {
        "pair": pair, "bar": bar, "file": str(target),
        "requested": [_fmt(start_ms), _fmt(end_ms)],
        "before_rows": int(len(existing)) if existing is not None else 0,
    }
    if not gaps:
        return {**base, "added": 0, "rows": base["before_rows"], "skipped": True,
                "start": _fmt(existing["date"].iloc[0].timestamp() * 1000),
                "end": _fmt(existing["date"].iloc[-1].timestamp() * 1000),
                "note": "该区间本地已有数据，无需下载"}

    tmp = target.with_suffix(target.suffix + ".fetch")
    fetched = 0
    try:
        for a, b in gaps:
            fetched += _fetch(inst, bar, a, b, proxy, tmp, max_pages=max_pages, progress=progress)
        if fetched == 0:
            return {**base, "added": 0, "rows": base["before_rows"], "error": "OKX 没有返回数据"}

        fresh = pd.read_parquet(tmp)
        fresh["date"] = pd.to_datetime(fresh["date"], utc=True)
        frames = [fresh] + ([existing] if existing is not None and len(existing) else [])
        merged = (pd.concat(frames, ignore_index=True)
                  .drop_duplicates("date", keep="last")
                  .sort_values("date").reset_index(drop=True))
        _write_atomic(merged, target)
        for p in used:                       # 旧文件名的数据已经并进来了，删掉免得重复统计
            if p != target:
                try:
                    p.unlink()
                except OSError:
                    pass
        rebuilt = rebuild_derived(data_dir, pair, bar) if derived and bar == "5m" else []
        return {
            **base, "added": int(fetched), "rows": int(len(merged)),
            "start": _fmt(merged["date"].iloc[0].timestamp() * 1000),
            "end": _fmt(merged["date"].iloc[-1].timestamp() * 1000),
            "gaps": [[_fmt(a), _fmt(b)] for a, b in gaps],
            "rebuilt": rebuilt,
        }
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _fmt(ms: float) -> str:
    return pd.to_datetime(int(ms), unit="ms", utc=True).strftime("%Y-%m-%d %H:%M")
