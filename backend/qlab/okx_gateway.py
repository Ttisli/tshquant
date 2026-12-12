"""OKX 本地网关：给 freqtrade 挡一层，把并发请求排成队列并带重试。

freqtrade 启动时会给每个币同时抓 5m 和 1h 两套 K 线，币一多就是几十上百个请求一起打
出去，代理扛不住就断连，日志里全是 ExchangeNotAvailable。这个网关做三件事：

1. 上游并发限流（默认 4 条），请求排队而不是一拥而上；
2. 网络抖动自动重试（先校验证书，连续失败再退到不校验，专治代理偶发错证书）；
3. 公共行情 GET 结果做几秒缓存，同一条 K 线不会被重复抓。

它是透明代理：路径、查询串、请求头、签名原样转发，ccxt 那边只要把 base url 指过来。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

UPSTREAM = "https://www.okx.com"
PROXY = os.environ.get("QLAB_OKX_PROXY", "http://127.0.0.1:10808")
PORT = int(os.environ.get("QLAB_OKX_GATEWAY_PORT", "8123"))
MAX_CONCURRENCY = int(os.environ.get("QLAB_OKX_GATEWAY_CONCURRENCY", "4"))
CACHE_TTL = float(os.environ.get("QLAB_OKX_GATEWAY_TTL", "3"))
RETRIES = int(os.environ.get("QLAB_OKX_GATEWAY_RETRIES", "5"))
# 排队等槽位的最长秒数：K 线收盘时 freqtrade 会一次打 36 个请求，等太短会直接 503
WAIT = float(os.environ.get("QLAB_OKX_GATEWAY_WAIT", "10"))

log = logging.getLogger("qlab.okxgw")
SEM = threading.BoundedSemaphore(MAX_CONCURRENCY)
CACHE: dict[str, tuple[float, int, bytes]] = {}
CACHE_LOCK = threading.Lock()

HOP_HEADERS = {"host", "content-length", "connection", "proxy-connection", "keep-alive",
               "transfer-encoding", "upgrade", "te", "trailer"}


def _cacheable(method: str, path: str) -> bool:
    return method == "GET" and (path.startswith("/api/v5/market/") or path.startswith("/api/v5/public/"))


_CLIENTS: dict[bool, httpx.Client] = {}
_CLIENT_LOCK = threading.Lock()


def _client(verify: bool) -> httpx.Client:
    """复用长连接：每次新建客户端都要重新握一次 TLS，经代理时那是 0.5 到 6 秒的开销。"""
    with _CLIENT_LOCK:
        client = _CLIENTS.get(verify)
        if client is None:
            client = httpx.Client(timeout=12, proxy=PROXY or None, verify=verify, trust_env=False,
                                  follow_redirects=True,
                                  limits=httpx.Limits(max_connections=32, max_keepalive_connections=32,
                                                      keepalive_expiry=20))
            _CLIENTS[verify] = client
        return client


def _reset_clients() -> None:
    """把连接池整批丢掉。

    经代理上网时，隧道被换节点或半路失效，复用的旧连接会回 401 / 407 这种假鉴权失败。
    这时重建连接池，下一个请求换条干净隧道；真实鉴权错误也会因此多试一次，不影响判断。
    """
    with _CLIENT_LOCK:
        for client in _CLIENTS.values():
            try:
                client.close()
            except Exception:
                pass
        _CLIENTS.clear()


def fetch_upstream(method: str, path: str, headers: dict, body: bytes) -> tuple[int, bytes, str]:
    """带限流、重试、证书兜底的转发。返回 (状态码, 响应体, content-type)。"""
    key = path
    if _cacheable(method, path):
        with CACHE_LOCK:
            hit = CACHE.get(key)
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1], hit[2], "application/json"

    last_error = ""
    for attempt in range(RETRIES):
        verify = attempt < RETRIES - 2        # 最后两次退到不校验证书（代理会错签）
        # 排队太久就直接放弃，别让请求堆在上游超时里把线程池吃干
        if not SEM.acquire(timeout=WAIT):
            log.warning("排队超时 %s %s（并发 %s 已满 %.0fs）", method, path, MAX_CONCURRENCY, WAIT)
            return 503, json.dumps({"code": "50000", "msg": "gateway: busy", "data": []}).encode(), \
                "application/json"
        try:
            is_candles = path.startswith("/api/v5/market/candles")
            resp = _client(verify).request(
                method, UPSTREAM + path, headers=headers, content=body,
                timeout=20 if is_candles else None)
            payload = resp.content
            # Cloudflare 拦 IP 时会回 200 + 一整页 HTML，不是 JSON；
            # 放过去 freqtrade 会拿 HTML 当行情解析，报 ExchangeNotAvailable，还把这页写进日志。
            if resp.status_code == 200 and payload and payload.lstrip()[:1] not in (b"{", b"["):
                _reset_clients()                          # 换条隧道重试，别让坏页当数据
                last_error = "upstream html"
                time.sleep(0.3 * (attempt + 1))
                continue
            if resp.status_code == 200 and payload:
                try:
                    code = json.loads(payload).get("code")
                except Exception:
                    code = None
                if code in ("50011", "50001", "50004", "50013"):
                    last_error = f"code={code}"
                    time.sleep(0.4 * (attempt + 1))
                    continue
                if _cacheable(method, path):
                    with CACHE_LOCK:
                        CACHE[key] = (time.time(), resp.status_code, payload)
                return resp.status_code, payload, resp.headers.get("content-type", "application/json")
            if resp.status_code in (401, 403, 407):
                # 隧道中毒会回 401/407，出口 IP 被 Cloudflare 拦（OKX 的 1034）会回 403；
                # 两种都得换连接重试，否则会一直钉在坏节点上
                _reset_clients()
                last_error = f"http {resp.status_code}"
            elif 400 <= resp.status_code < 500 and resp.status_code not in (408, 429):
                # 请求本身的问题（签名、参数、无此合约），重试不会变，直接交回去
                return resp.status_code, payload, resp.headers.get("content-type", "application/json")
            else:
                last_error = f"http {resp.status_code}"
        except Exception as exc:                      # noqa: BLE001
            last_error = f"{type(exc).__name__}: {exc}"
            if path.startswith("/api/v5/market/candles"):
                _reset_clients()                      # 超时多半是隧道半死，换条连接立刻再试
        finally:
            SEM.release()
        time.sleep(0.35 * (attempt + 1))
    log.warning("上游失败 %s %s：%s", method, path, last_error[:160])
    return 502, json.dumps({"code": "50000", "msg": f"gateway: {last_error}"[:180], "data": []}).encode(), \
        "application/json"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _proxy(self) -> None:
        if self.path == "/healthz":
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}
        status, payload, ctype = fetch_upstream(self.command, self.path, headers, body)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = do_POST = do_DELETE = do_PUT = _proxy

    def do_HEAD(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, fmt: str, *args) -> None:      # 别刷屏
        return


def health() -> bool:
    try:
        with httpx.Client(timeout=2, trust_env=False) as c:
            return c.get(f"http://127.0.0.1:{PORT}/healthz").status_code == 200
    except Exception:
        return False


def serve() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    log.info("网关启动 127.0.0.1:%s 上游并发 %s 缓存 %.1fs 重试 %s 次",
             PORT, MAX_CONCURRENCY, CACHE_TTL, RETRIES)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    server.serve_forever()


if __name__ == "__main__":
    serve()
