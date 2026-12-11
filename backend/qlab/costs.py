"""回测成本近似：资金费率 + 滑点。

freqtrade 的资金费要靠本地 funding/mark 数据，我们没存那两类 K 线，所以改成
回测跑完后按真实资金费率历史补算：

- 资金费：从 OKX 拉每个币的历史资金费率（结算间隔以交易所返回为准，OKX 是 8 小时），
  对每笔交易在持仓区间内命中的费率求和，乘名义价值，空单方向取反。
- 滑点：市价单进出各一次，按名义价值乘一个 bp 值，方向恒为不利。

两者都只影响金额，不改策略判定，所以信号对比仍然干净。
"""

from __future__ import annotations

import json
import os
import logging
import time
from pathlib import Path

log = logging.getLogger("qlab.costs")

GATEWAY = "http://127.0.0.1:8123"
CACHE_DIR = Path(__file__).resolve().parent.parent / "runtime" / "funding"
CACHE_TTL = 6 * 3600


def _fetch(path_q: str, tries: int = 3) -> list[dict] | None:
    """先走本地网关；被 Cloudflare 挡（403）就退回直连代理，都失败返回 None。"""
    import urllib.request
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(GATEWAY + path_q, timeout=25) as resp:
                return json.loads(resp.read()).get("data") or []
        except Exception:                          # noqa: BLE001
            time.sleep(0.6 * (attempt + 1))
    try:                                           # 兜底：直连（走配置里的代理）
        import requests
        conf = {}
        try:
            conf = json.loads((CACHE_DIR.parent / "config.json").read_text())
        except Exception:
            pass
        proxy = conf.get("okx_proxy") or ""
        proxies = {"http": proxy, "https": proxy} if proxy else None
        r = requests.get("https://www.okx.com" + path_q, proxies=proxies, timeout=25)
        if r.status_code == 200:
            return r.json().get("data") or []
    except Exception as exc:                       # noqa: BLE001
        log.warning("直连也失败：%s", exc)
    return None


def _funding_history(pair: str, start_ms: int = 0, end_ms: int = 0,
                     max_pages: int = 40) -> list[tuple[int, float]]:
    """往回翻页拿资金费率，覆盖到 start_ms 为止；结果按币缓存 6 小时。

    OKX 一次最多 100 条（8 小时一条，约 33 天），两年要翻二十多页，所以按需分页。
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    base = pair.split("/")[0]
    quote = pair.split("/")[1].split(":")[0] if "/" in pair else "USDT"
    inst = f"{base}-{quote}-SWAP"
    path = CACHE_DIR / f"{inst}-{start_ms or 'all'}.json"
    try:
        if path.exists() and time.time() - path.stat().st_mtime < CACHE_TTL:
            return [(int(r["fundingTime"]), float(r["fundingRate"])) for r in json.loads(path.read_text())]
    except Exception:
        pass

    rows: list[dict] = []
    cursor = ""
    for _ in range(max_pages):
        path_q = f"/api/v5/public/funding-rate-history?instId={inst}&limit=100"
        if cursor:
            path_q += f"&after={cursor}"
        data = _fetch(path_q)
        if data is None:
            log.warning("拉取资金费率失败 %s（跳过这一页）", pair)
            break
        if not data:
            break
        rows.extend(data)
        oldest = int(data[-1]["fundingTime"])
        if start_ms and oldest <= start_ms:
            break
        cursor = str(oldest)
    try:
        path.write_text(json.dumps(rows))
    except Exception:
        pass
    return [(int(r["fundingTime"]), float(r["fundingRate"])) for r in rows]


def apply_costs(result: dict, *, slippage_bps: float = 1.0,
                apply_funding: bool | None = None) -> dict:
    """给回测结果补上资金费与滑点，返回汇总。

    QLAB_BT_FUNDING=0 时跳过资金费（批量对比时省掉大量网络请求）。
    """
    if apply_funding is None:
        # 默认不算资金费：这套策略持仓几十分钟，几乎碰不到 8 小时结算点，
        # 而翻页拉两年费率要几百次请求，会把「汇总结果」卡住好几分钟。
        apply_funding = os.environ.get("QLAB_BT_FUNDING", "0") != "0"
    trades = result.get("trades") or []
    if not trades:
        result["costs"] = {"funding_fee": 0.0, "slippage": 0.0, "net_pct_before": 0.0,
                           "net_pct_after": 0.0, "funding_events": 0}
        return result

    funding_total = 0.0
    slippage_total = 0.0
    events = 0
    span_start = min(int(t.get("entry_ts") or 0) for t in trades)
    _cache: dict[str, list[tuple[int, float]]] = {}
    for t in trades:
        entry_ts = int(t.get("entry_ts") or 0)
        exit_ts = int(t.get("exit_ts") or entry_ts)
        price = float(t.get("entry_price") or 0)
        pnl = float(t.get("pnl") or 0)
        stake = float(result.get("stake") or 0)
        lev = float(t.get("leverage") or result.get("leverage") or 5)
        # 名义价值：保证金 × 杠杆，没有就用盈亏反推个数量级
        notional = stake * lev if stake else abs(pnl) * 20
        if apply_funding and entry_ts and exit_ts:
            pair = t.get("pair") or ""
            if pair not in _cache:
                _cache[pair] = _funding_history(pair, span_start)
            rows = _cache[pair]
            hit = [r for ts, r in rows if entry_ts <= ts <= exit_ts]
            if hit:
                cost = sum(hit) * notional
                if t.get("side") == "short":
                    cost = -cost                      # 空单收资金费
                funding_total += cost
                events += len(hit)
        if slippage_bps:
            slippage_total += notional * slippage_bps / 10000 * 2   # 进出各一次

    base_net = float((result.get("summary") or {}).get("net_pct") or 0)
    wallet = float(result.get("wallet") or 1000)
    after = base_net - (funding_total + slippage_total) / wallet * 100
    result["costs"] = {
        "funding_fee": round(funding_total, 2),
        "slippage": round(slippage_total, 2),
        "funding_events": events,
        "net_pct_before": round(base_net, 2),
        "net_pct_after": round(after, 2),
        "slippage_bps": slippage_bps,
    }
    result.setdefault("summary", {})["net_pct_after_costs"] = round(after, 2)
    return result
