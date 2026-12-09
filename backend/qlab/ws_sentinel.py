"""OKX WebSocket 哨兵：5m / 1H K 线秒级落盘、断线补洞、收盘延迟统计。

为什么单独起一个进程：
- freqtrade 是 REST 轮询，18 个币顺序拉，收盘后 6 秒（中位）到 14 秒才拿到数据；
  WS 同一个收盘边界 0.4 到 1 秒就推到了，这部分延迟就这么省下来。
- 哨兵只负责「知道得早」和「记得全」，不碰下单：成交仍然由 freqtrade 按同一套策略算。

落盘：runtime/ws_data/<PAIR>_<bar>.jsonl，一行一根，断线重连后自动用 REST 补齐中间的洞。
状态：runtime/ws_state.json，网页和排查都读这个文件。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import statistics
import time
from pathlib import Path

import urllib.request

WS_URL = "wss://ws.okx.com:8443/ws/v5/business"
GATEWAY = os.environ.get("QLAB_OKX_GATEWAY", "http://127.0.0.1:8123")
PROXY = os.environ.get("QLAB_OKX_PROXY", "http://127.0.0.1:10808")
RUNTIME = Path(__file__).resolve().parent.parent / "runtime"
DATA = RUNTIME / "ws_data"
STATE = RUNTIME / "ws_state.json"
HEART = RUNTIME / "ws_heartbeat"
CONFIG = Path(os.environ.get("QLAB_WS_CONFIG") or (RUNTIME / "bot_config.json"))

BAR_MS = {"5m": 300_000, "1H": 3_600_000}
LAG_WINDOW = 120            # 统计用最近多少个收盘边界

log = logging.getLogger("qlab.ws")
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")


def load_pairs() -> list[str]:
    """和机器人同源：直接读 bot_config.json 的白名单，跟 freqtrade 用同一批合约。"""
    env = os.environ.get("QLAB_WS_PAIRS", "").strip()
    if env:
        raw = [p.strip() for p in env.split(",") if p.strip()]
    else:
        try:
            conf = json.loads(CONFIG.read_text())
            raw = conf["exchange"]["pair_whitelist"]
        except Exception:
            return []
    out: list[str] = []
    for p in raw:
        if p.endswith("/USDT:USDT"):
            out.append(p.replace("/USDT:USDT", "-USDT-SWAP"))
        elif p.endswith("-USDT-SWAP"):
            out.append(p)
        else:
            log.warning("跳过非 USDT 永续合约：%s", p)
    return out


def _get(path: str, tries: int = 3) -> dict:
    last: Exception | None = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(f"{GATEWAY}{path}", timeout=15) as r:
                return json.load(r)
        except Exception as exc:                   # noqa: BLE001
            last = exc
            time.sleep(0.4 * (i + 1))
    raise last if last else RuntimeError("empty")


def fetch_recent(inst: str, bar: str, limit: int = 300) -> list[list]:
    """最近 limit 根（升序）。网关会做缓存和重试。"""
    try:
        d = _get(f"/api/v5/market/candles?instId={inst}&bar={bar}&limit={limit}")
        return sorted(d.get("data") or [], key=lambda r: int(r[0]))
    except Exception as exc:                       # noqa: BLE001 - 网络抖动不该打挂哨兵
        log.warning("REST 补洞失败 %s %s: %s", inst, bar, exc)
        return []


def fetch_history(inst: str, bar: str, until_ts: int, stop_ts: int, max_pages: int = 20) -> list[list]:
    """向更早翻页，直到覆盖 stop_ts 或者翻不动为止。"""
    out: list[list] = []
    cursor = until_ts
    for _ in range(max_pages):
        try:
            d = _get(f"/api/v5/market/history-candles?instId={inst}&bar={bar}&limit=100&after={cursor}")
        except Exception as exc:                   # noqa: BLE001
            log.warning("history-candles 失败 %s: %s", inst, exc)
            break
        rows = d.get("data") or []
        if not rows:
            break
        rows.sort(key=lambda r: int(r[0]))
        out = rows + out
        oldest = int(rows[0][0])
        if oldest <= stop_ts:
            break
        cursor = oldest
    return out


class PairState:
    def __init__(self, inst: str, bar: str) -> None:
        self.inst = inst
        self.bar = bar
        self.path = DATA / f"{inst}_{bar}.jsonl"
        self.last_ts = 0
        self.seen_boundary: dict[int, float] = {}   # 边界时间戳 -> 首次到达的 wall clock
        self.lags: list[float] = []
        self.backfilled = 0
        self.count = 0
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        last = 0
        try:
            with self.path.open() as fh:
                for line in fh:
                    try:
                        ts = int(json.loads(line)["ts"])
                    except Exception:
                        continue
                    last = max(last, ts)
                    self.count += 1
        except Exception:
            return
        self.last_ts = last

    def append(self, rows: list[list], src: str) -> None:
        DATA.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as fh:
            for r in rows:
                ts = int(r[0])
                if ts <= self.last_ts:
                    continue
                fh.write(json.dumps({"ts": ts, "o": r[1], "h": r[2], "l": r[3],
                                     "c": r[4], "v": r[5], "src": src}) + "\n")
                self.last_ts = ts
                self.count += 1

    def note_boundary(self, ts: int) -> float | None:
        """新边界第一次出现时记下到达延迟（相对 K 线收盘时刻）。"""
        now = time.time()
        if ts in self.seen_boundary:
            return None
        self.seen_boundary[ts] = now
        lag = now - ts / 1000.0
        if len(self.seen_boundary) > 500:
            cutoff = ts - 400 * BAR_MS[self.bar]
            self.seen_boundary = {k: v for k, v in self.seen_boundary.items() if k >= cutoff}
        return lag

    def record_lag(self, lag: float) -> None:
        self.lags.append(round(lag, 3))
        if len(self.lags) > LAG_WINDOW:
            self.lags = self.lags[-LAG_WINDOW:]

    def stats(self) -> dict:
        lag = sorted(self.lags[-LAG_WINDOW:])
        return {
            "last_ts": self.last_ts,
            "bars": self.count,
            "lag_ms_median": round(statistics.median(lag) * 1000) if lag else None,
            "lag_ms_p90": round(lag[int(len(lag) * 0.9)] * 1000) if len(lag) > 3 else None,
            "lag_ms_max": round(lag[-1] * 1000) if lag else None,
            "lags": self.lags[-20:],
            "backfilled": self.backfilled,
        }


class Sentinel:
    def __init__(self, pairs: list[str]) -> None:
        self.pairs = pairs
        self.states = {(inst, bar): PairState(inst, bar) for inst in pairs for bar in BAR_MS}
        self.connected = False
        self.ws = None
        self.reconnects = 0
        self.started = time.time()
        self.last_msg = 0.0
        self.messages = 0
        self.boundary: dict[int, list[float]] = {}   # 收盘边界 -> 各币到达延迟（秒）
        self.connected_at = 0.0                      # 连上的时刻，用来剔除刚连上补发的旧帧
        self.history: list[dict] = self._load_history()   # 已收齐的边界，给网页画走势

    @staticmethod
    def _load_history() -> list[dict]:
        """重启不丢柱状图：从上次的状态文件里接着画。"""
        try:
            return json.loads(STATE.read_text()).get("history") or []
        except Exception:
            return []

    # ---------- 落盘与补洞 ----------
    def handle(self, arg: dict, row: list) -> None:
        inst = arg.get("instId")
        bar = {"candle5m": "5m", "candle1H": "1H"}.get(arg.get("channel", ""))
        if not inst or not bar:
            return
        st = self.states.get((inst, bar))
        if st is None:
            return
        ts = int(row[0])
        self.last_msg = time.time()
        self.messages += 1

        if bar == "5m":
            lag = st.note_boundary(ts)
            # 刚连上时交易所会补发当前这根，它的“滞后”是连接时刻决定的，不是行情延迟，不能算进去
            fresh = ts >= self.connected_at * 1000
            if lag is not None and lag < 60 and fresh:
                st.record_lag(lag)
                self.boundary.setdefault(ts, []).append(lag)
                self._finalize_boundaries(ts)

        # 只有确认过的 K 线才落盘（OKX 第 9 位是 confirm 标记）
        if len(row) > 8 and str(row[8]) == "1":
            st.append([row], "ws")

    def _finalize_boundaries(self, newest_ts: int) -> None:
        """某个边界收齐（或已经过了 3 秒没等到的就不等了）就把统计写进历史。"""
        now_ms = int(time.time() * 1000)
        need = max(3, int(len(self.pairs) * 0.8))
        for ts in sorted(self.boundary):
            lags_now = self.boundary[ts]
            ready = (ts < newest_ts) or (now_ms - ts >= 3000 and len(lags_now) >= need)
            if not ready:
                continue
            lags = sorted(self.boundary.pop(ts))
            if not lags:
                continue
            self.history.append({
                "ts": ts,
                "n": len(lags),
                "median_ms": round(statistics.median(lags) * 1000),
                "max_ms": round(lags[-1] * 1000),
            })
        self.history = self.history[-60:]

    def backfill(self, st: PairState) -> None:
        """断线或空档之后把中间的 K 线补齐；首次启动不补历史（parquet 里已有）。"""
        if not st.last_ts:
            return
        now_ms = int(time.time() * 1000)
        bar = BAR_MS[st.bar]
        # 最近一根“本该已经收盘”的 K 线：只有它没落盘才算真空档，
        # 否则每根还没收盘就判成缺，重连时会一次性打出几十个请求把交易所惹毛（会 403）
        expected_last = (now_ms // bar - 3) * bar
        if st.last_ts >= expected_last:
            return
        rows = fetch_recent(st.inst, st.bar, 300)
        rows = [r for r in rows if int(r[0]) > st.last_ts]
        if not rows:
            return
        # 停机超过 25 小时的话最近 300 根接不上，继续往前翻页把老的那段补上
        if int(rows[0][0]) - st.last_ts > BAR_MS[st.bar] * 1.5:
            older = fetch_history(st.inst, st.bar, until_ts=int(rows[0][0]) - BAR_MS[st.bar],
                                  stop_ts=st.last_ts)
            rows = [r for r in older if int(r[0]) > st.last_ts] + rows
        st.append(rows, "rest")
        st.backfilled += len(rows)
        log.info("补洞 %s %s：%d 根", st.inst, st.bar, len(rows))

    def backfill_all(self) -> None:
        """连上之后把缺的部分补一遍；失败不影响收包，连续失败就停手，别把交易所打急。"""
        fails = 0
        for st in self.states.values():
            try:
                self.backfill(st)
                fails = 0
            except Exception as exc:               # noqa: BLE001
                fails += 1
                log.warning("补洞异常 %s %s: %s", st.inst, st.bar, exc)
                if fails >= 3:
                    log.warning("连续失败 3 次，停止本轮补洞")
                    return
            time.sleep(0.3)

    def write_state(self) -> None:
        payload = {
            "connected": self.connected,
            "uptime_s": round(time.time() - self.started),
            "reconnects": self.reconnects,
            "messages": self.messages,
            "last_msg_age_s": round(time.time() - self.last_msg, 1) if self.last_msg else None,
            "pairs": {inst: self.states[(inst, "5m")].stats() for inst in self.pairs},
            "history": self.history[-30:],
            "bar_ms": BAR_MS["5m"],
            "server_ms": int(time.time() * 1000),
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1))
        tmp.replace(STATE)
        HEART.write_text(str(int(time.time())))

    # ---------- 主循环 ----------
    async def run(self) -> None:
        import websockets

        args = [{"channel": f"candle{bar}", "instId": inst}
                for inst in self.pairs for bar in ("5m", "1H")]
        delay = 1.0
        while True:
            try:
                async with websockets.connect(WS_URL, proxy=PROXY, max_size=None,
                                              open_timeout=25, ping_interval=30,
                                              ping_timeout=90) as ws:
                    await ws.send(json.dumps({"op": "subscribe", "args": args}))
                    self.ws = ws
                    self.connected = True
                    self.connected_at = time.time()
                    delay = 1.0
                    log.info("WS 已连接，%d 个频道", len(args))
                    # 补洞放到后台，别挡住收包（挡住会被交易所判成 ping 超时踢掉）
                    asyncio.create_task(asyncio.to_thread(self.backfill_all))
                    pinger = asyncio.create_task(self._keepalive(ws))
                    self.write_state()
                    while True:
                        raw = await asyncio.wait_for(ws.recv(), timeout=120)
                        if isinstance(raw, str) and not raw.lstrip().startswith("{"):
                            continue          # OKX 对 ping 会回一个纯文本 pong，不是 JSON
                        try:
                            msg = json.loads(raw)
                        except Exception:
                            continue
                        if "data" not in msg:
                            if msg.get("event") == "error":
                                log.warning("WS 返回错误：%s", msg)
                            continue
                        for row in msg["data"]:
                            self.handle(msg["arg"], row)
            except asyncio.CancelledError:
                raise
            except Exception as exc:               # noqa: BLE001
                self.connected = False
                self.reconnects += 1
                log.warning("WS 断开：%s，%.0f 秒后重连", exc, delay)
                self.write_state()
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)

    async def _keepalive(self, ws) -> None:
        """OKX 要求客户端每 30 秒内发一次应用层 ping，不发就断（日志里那些
        “no close frame received or sent” 就是这么来的）。"""
        try:
            while True:
                await asyncio.sleep(20)
                await ws.send("ping")
        except Exception:
            return

    async def sync_pairs(self) -> None:
        """机器人换了币池就跟着换频道，别让哨兵和 freqtrade 跑两套。"""
        if not self.ws or not self.connected:
            return
        want = load_pairs()
        if not want or set(want) == set(self.pairs):
            return
        add = [p for p in want if p not in self.pairs]
        rem = [p for p in self.pairs if p not in want]
        try:
            if rem:
                await self.ws.send(json.dumps({"op": "unsubscribe", "args": [
                    {"channel": f"candle{b}", "instId": p} for p in rem for b in BAR_MS]}))
            if add:
                await self.ws.send(json.dumps({"op": "subscribe", "args": [
                    {"channel": f"candle{b}", "instId": p} for p in add for b in BAR_MS]}))
        except Exception as exc:                   # noqa: BLE001
            log.warning("换订阅失败：%s", exc)
            return
        for p in rem:
            self.states.pop((p, "5m"), None)
            self.states.pop((p, "1H"), None)
        for p in add:
            self.states[(p, "5m")] = PairState(p, "5m")
            self.states[(p, "1H")] = PairState(p, "1H")
        log.info("币池同步：+%d -%d，现在 %d 个", len(add), len(rem), len(want))
        self.pairs = want

    async def ticker(self) -> None:
        """每 5 秒刷一次状态文件；每 30 秒对一次币池，网页不用等收盘。"""
        n = 0
        while True:
            await asyncio.sleep(5)
            n += 1
            try:
                self._finalize_boundaries(0)
                self.write_state()
                if n % 6 == 0:
                    await self.sync_pairs()
            except Exception as exc:               # noqa: BLE001
                log.warning("状态刷新失败：%s", exc)


def single_instance() -> bool:
    """同一时间只允许一个哨兵写盘，否则同一个收盘会被写两遍。"""
    import fcntl
    RUNTIME.mkdir(parents=True, exist_ok=True)
    global _LOCK_FH
    _LOCK_FH = (RUNTIME / "ws.lock").open("w")
    try:
        fcntl.flock(_LOCK_FH, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _LOCK_FH.write(str(os.getpid()))
        _LOCK_FH.flush()
        return True
    except BlockingIOError:
        return False


_LOCK_FH = None


async def main() -> None:
    if not single_instance():
        log.error("已经有哨兵在跑（runtime/ws.lock 被占），本实例退出")
        return
    pairs = load_pairs()
    if not pairs:
        log.error("没有可订阅的币种，检查 runtime/bot_config.json 或 QLAB_WS_PAIRS")
        return
    log.info("哨兵启动，%d 个币，%d 个频道", len(pairs), len(pairs) * 2)
    s = Sentinel(pairs)
    await asyncio.gather(s.run(), s.ticker())


if __name__ == "__main__":
    asyncio.run(main())
