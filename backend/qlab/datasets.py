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



def normalize_pair(pair: str) -> str:
    """把各种写法统一成永续：OKB/USDT、OKB-USDT、OKB-USDT-SWAP → OKB/USDT:USDT。

    用户手输时经常只写 OKB/USDT，落到现货目录，回测（读 futures）就看不到这个币。
    默认按永续处理，避免同一个币出现两份互不相认的数据。
    """
    p = (pair or "").strip().upper().replace("-", "/")
    p = p.replace("/SWAP", "")
    if p.endswith(":USDT"):
        return p
    if p.count("/") == 1:
        return f"{p}:USDT"
    return pair



def stem_of(pair: str) -> str:
    return pair.replace("/", "_").replace(":", "_")


def target_path(data_dir: Path, pair: str, bar: str = "5m") -> Path:
    """永续：data/futures/BTC_USDT_USDT-5m-futures.feather（freqtrade 直接可读）
    现货：data/BTC_USDT-5m.feather"""
    pair = normalize_pair(pair)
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
                "start": start.tz_convert("Asia/Shanghai").strftime("%Y-%m-%d %H:%M"),
                "end": end.tz_convert("Asia/Shanghai").strftime("%Y-%m-%d %H:%M"),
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

    # 中间的断档也要补（比如某段时间没抓到）；统一换成毫秒，别依赖 pandas 的 datetime 分辨率
    stamps = [int(ts.timestamp() * 1000) for ts in existing["date"]]
    for prev, cur in zip(stamps, stamps[1:]):
        if cur - prev > 2 * step_ms:
            a, b = prev + step_ms, min(cur, end_ms)
            if start_ms <= a < b:
                gaps.append((a, b))
    gaps.sort()
    return [(a, b) for a, b in gaps if a < b]


# ---------- 抓取 ----------
def _fetch(inst: str, bar: str, start_ms: int, end_ms: int, proxy: str,
           tmp_path: Path, progress=None, workers: int | None = None) -> int:
    """从 end_ms 向 start_ms 回溯翻页，边抓边写临时 parquet。

    区间切成 3000 根的块，多线程并发抓（OKX 限速 20 次/2 秒，8 线程足够安全），
    内存里最多留 2 万行就落一版盘。
    """
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import httpx
    import pyarrow as pa
    import pyarrow.parquet as pq

    step = BAR_MS.get(bar, 300_000)
    workers = workers or int(os.environ.get("QLAB_DL_WORKERS", "4"))
    block = 3000 * step
    slices: list[tuple[int, int]] = []
    a = start_ms
    while a < end_ms:
        slices.append((a, min(a + block, end_ms)))
        a += block
    slices.reverse()                       # 近端先抓，进度看得见

    lock = threading.Lock()
    state = {"pending": [], "total": 0, "kept": 0, "reported": 0}
    writer_box: list = [None]

    def flush_locked() -> None:
        pending = state["pending"]
        if not pending:
            return
        df = pd.DataFrame(pending, columns=["ts", "open", "high", "low", "close", "volume",
                                           "volCcy", "volCcyQuote", "confirm"])
        df["ts"] = df["ts"].astype("int64")
        for c in ("open", "high", "low", "close", "volume"):
            df[c] = df[c].astype(float)
        df["date"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
        table = pa.Table.from_pandas(df[COLUMNS], preserve_index=False)
        if writer_box[0] is None:
            writer_box[0] = pq.ParquetWriter(tmp_path, table.schema)
        writer_box[0].write_table(table)
        state["total"] += len(df)
        state["pending"] = []
        state["reported"] = state["kept"]
        if progress:
            progress(state["kept"])

    def work(span: tuple[int, int]) -> None:
        s_a, s_b = span
        cap = int((s_b - s_a) // (300 * step)) + 4
        box = {}

        def client(verify: bool):
            c = box.get(verify)
            if c is None:
                c = httpx.Client(timeout=25, proxy=proxy or None, verify=verify,
                                 headers={"User-Agent": "qlab/0.3"})
                box[verify] = c
            return c

        cursor = s_b
        empty = 0
        tries = 0
        pages = 0
        try:
            while pages < cap:
                data = None
                for verify in (True, False):
                    # 代理偶发返回错证书/断连：先断开重试，再退到不校验证书的通道
                    for _ in range(3 if verify else 6):
                        try:
                            r = client(verify).get(
                                "https://www.okx.com/api/v5/market/history-candles",
                                params={"instId": inst, "bar": bar, "after": cursor, "limit": 300})
                            data = r.json().get("data") or []
                            break
                        except Exception:
                            tries += 1
                            time.sleep(0.6)
                    if data is not None:
                        break
                if data is None:
                    break                        # 两个通道都拿不到，留待下次补
                tries = 0
                pages += 1
                if not data:
                    # 这里原来是每次退 300 根（25 小时），遇到晚上市的币（TRUMP、HYPE 这些）
                    # 要从请求起点一路空退两年，一轮几百次请求，看起来就是卡死。
                    # 改成一次退 30 天，连空 4 次就直接判定为「这段交易所没有数据」。
                    empty += 1
                    if empty >= 4:
                        break
                    cursor -= 8640 * step
                    continue
                empty = 0
                stamps = [int(x[0]) for x in data]
                rows = [x for x in data if s_a <= int(x[0]) < s_b]
                oldest = min(stamps)
                with lock:
                    state["pending"].extend(rows)
                    state["kept"] += len(rows)
                    if len(state["pending"]) >= 5_000:
                        flush_locked()
                    elif progress and state["kept"] - state["reported"] >= 400:
                        state["reported"] = state["kept"]
                        progress(state["kept"])
                if oldest <= s_a or oldest >= cursor:
                    break
                cursor = oldest
        finally:
            for c in box.values():
                c.close()

    failed: list[tuple[int, int]] = []

    def work_track(span: tuple[int, int]) -> None:
        before = state["kept"]
        work(span)
        if state["kept"] == before:
            failed.append(span)

    try:
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(slices) or 1))) as pool:
            list(pool.map(work_track, slices))
        if failed:                       # 代理抖一下不该直接放弃，失败的分片再跑一轮
            retry = list(failed)
            failed.clear()
            for span in retry:
                time.sleep(1.0)
                work(span)
    finally:
        with lock:
            flush_locked()
        if writer_box[0] is not None:
            writer_box[0].close()
    return state["kept"]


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
            if (old is not None and len(old)
                    and old["date"].iloc[-1] >= base["date"].iloc[-1]
                    and old["date"].iloc[0] <= base["date"].iloc[0]):
                continue              # 起点和终点都覆盖了才算没落后
        res = (base.set_index("date").resample(tf)
               .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
               .dropna().reset_index())
        _write_atomic(res, dst)
        rebuilt.append(dst.name)
    return rebuilt



def _has_before(inst: str, bar: str, ts_ms: int, proxy: str) -> bool:
    """交易所在这根之前还有没有数据：拿一页 300 根试试。空页说明是上市起点。"""
    import httpx
    for verify in (True, False):
        try:
            with httpx.Client(timeout=20, proxy=proxy or None, verify=verify,
                              headers={"User-Agent": "qlab/0.3"}) as c:
                r = c.get("https://www.okx.com/api/v5/market/history-candles",
                          params={"instId": inst, "bar": bar, "after": ts_ms, "limit": 300})
                return bool(r.json().get("data"))
        except Exception:
            continue
    return True          # 探不出来就别乱截，按完整区间抓

def download(pair: str, data_dir: Path, start_ms: int, end_ms: int, bar: str = "5m",
             proxy: str = "", workers: int | None = None, progress=None,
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

    # 头缺口收敛：本地最早一根之前的区间（币还没上市）不必真从请求起点扫，
    # 往前探一个月足够确认「交易所没有更早的数据」，否则晚上市的币要空扫几百个切片。
    if existing is not None and len(existing):
        first_ts = int(existing["date"].iloc[0].timestamp() * 1000)
        head_cut = first_ts - 8640 * step          # 30 天
        if any(a < head_cut for a, _ in gaps):
            if _has_before(inst, bar, first_ts, proxy):
                # 本地文件起点之前交易所还有数据（比如以前只下了 2025 年起），整段都要补
                pass
            else:
                # 探到空页：这是上市起点，只往前探 30 天足够，别空扫几百个切片
                gaps = [(max(a, head_cut), b) if a < head_cut else (a, b) for a, b in gaps]

    parts: list[Path] = []
    fetched = 0
    empty_gaps: list[tuple[int, int]] = []
    try:
        for gi, (a, b) in enumerate(gaps):
            tmp_i = target.with_name(target.name + f".part{gi}.fetch")
            got = _fetch(inst, bar, a, b, proxy, tmp_i, progress=progress, workers=workers)
            fetched += got
            if got:
                parts.append(tmp_i)
            else:
                if tmp_i.exists():
                    tmp_i.unlink()
                empty_gaps.append((a, b))
        if fetched == 0:
            return {**base, "added": 0, "rows": base["before_rows"], "skipped": True,
                    "start": _fmt(existing["date"].iloc[0].timestamp() * 1000) if existing is not None and len(existing) else None,
                    "end": _fmt(existing["date"].iloc[-1].timestamp() * 1000) if existing is not None and len(existing) else None,
                    "gaps": [[_fmt(a), _fmt(b)] for a, b in gaps],
                    "note": "交易所这段区间没有行情（该币上市晚于请求起点，或代理抖动），本地数据保持不变"}

        fresh_parts = []
        for pth in parts:
            df = pd.read_parquet(pth)
            df["date"] = pd.to_datetime(df["date"], utc=True)
            fresh_parts.append(df)
        fresh = pd.concat(fresh_parts, ignore_index=True) if fresh_parts else pd.DataFrame(columns=COLUMNS)
        if fresh.empty:
            return {**base, "added": 0, "rows": base["before_rows"], "skipped": True,
                    "note": "取到的数据为空，本地保持不变"}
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
        grew = int(len(merged) - len(existing)) if existing is not None and len(existing) else int(len(merged))
        note = None
        if empty_gaps:
            note = "部分区间交易所没有数据：" + "、".join(f"{_fmt(a)}~{_fmt(b)}" for a, b in empty_gaps)
        if grew == 0:
            note = "取到的 K 线与本地重复，文件没有变化（区间其实已覆盖）"
        return {
            **base, "added": max(0, grew), "fetched": int(fetched), "rows": int(len(merged)), "note": note,
            "start": _fmt(merged["date"].iloc[0].timestamp() * 1000),
            "end": _fmt(merged["date"].iloc[-1].timestamp() * 1000),
            "gaps": [[_fmt(a), _fmt(b)] for a, b in gaps],
            "rebuilt": rebuilt,
        }
    finally:
        for pth in parts:
            try:
                pth.unlink()
            except OSError:
                pass


def _fmt(ms: float) -> str:
    return pd.to_datetime(int(ms), unit="ms", utc=True).strftime("%Y-%m-%d %H:%M")
