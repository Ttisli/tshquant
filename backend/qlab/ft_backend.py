"""freqtrade 回测后端：把 Web 请求翻译成 `freqtrade backtesting`，解析结果。

设计原则：策略源码永远在私有目录，不进仓库；这里只做编排。
"""
from __future__ import annotations

import json
import signal
import logging
import os
import subprocess
import sys
import threading
import time
import tempfile
import zipfile
from pathlib import Path

from .tz import from_utc_str as _bj

FREQTRADE_BIN = os.environ.get("QLAB_FREQTRADE_BIN", "/usr/local/bin/freqtrade")


class BacktestCanceled(RuntimeError):
    """用户主动取消回测。"""


class BacktestControl:
    """回测任务的控制器：注册子进程，支持暂停/取消。"""

    def __init__(self) -> None:
        self.proc = None
        self.cancel = False
        self.paused = False

    def register(self, proc) -> None:
        self.proc = proc

    def should_cancel(self) -> bool:
        return self.cancel

    def _signal(self, sig) -> bool:
        import signal as _sig
        p = self.proc
        if not p or p.poll() is not None:
            return False
        try:
            os.killpg(os.getpgid(p.pid), sig)
            return True
        except Exception:
            try:
                p.send_signal(sig)
                return True
            except Exception:
                return False

    def pause(self) -> bool:
        self.paused = self._signal(__import__("signal").SIGSTOP)
        return self.paused

    def resume(self) -> bool:
        ok = self._signal(__import__("signal").SIGCONT)
        if ok:
            self.paused = False
        return ok

    def kill(self) -> None:
        self._signal(__import__("signal").SIGKILL)
# 历史K线目录（freqtrade 的 user_data/data/<exchange>）
DATA_ROOT = Path(os.environ.get("QLAB_FT_DATA", "/root/quant/freqtrade/user_data/data/okx"))
PROXY = os.environ.get("QLAB_OKX_PROXY", "http://127.0.0.1:10808")


def _ccxt_conf() -> dict:
    """回测也走本地网关：直连 OKX 在代理被墙时会整个卡死，网关会重试并换节点。"""
    conf: dict = {"timeout": 60000, "enableRateLimit": True,
                  "options": {"fetchMarkets": {"types": ["spot", "swap"]},
                              "adjustForTimeDifference": False}}
    gw = os.environ.get("QLAB_OKX_GATEWAY") or "http://127.0.0.1:8123"
    conf["urls"] = {"api": {"rest": gw}}
    return conf


def _write_config(path: Path, *, pairs: list[str], stake: float, wallet: float,
                  max_open: int, trading_mode: str = "futures",
                  risk: dict | None = None,
                  stake_mode: str = "fixed", stake_pct: float = 10.0) -> None:
    """risk：与实盘同一份风控参数（止损、移动止盈），带了就写进回测配置。"""
    cfg = {
        "max_open_trades": max_open,
        "stake_currency": "USDT",
        "stake_amount": "unlimited" if stake_mode == "percent" else stake,
        "tradable_balance_ratio": (
            min(0.99, max(0.01, stake_pct / 100 * max_open)) if stake_mode == "percent" else 0.99),
        "fiat_display_currency": "USD",
        "dry_run": True,
        "dry_run_wallet": wallet,
        "cancel_open_orders_on_exit": False,
        "trading_mode": trading_mode,
        "margin_mode": "isolated" if trading_mode == "futures" else "",
        "unfilledtimeout": {"entry": 10, "exit": 10, "unit": "minutes"},
        "entry_pricing": {"price_side": "other", "use_order_book": False},
        "exit_pricing": {"price_side": "other", "use_order_book": False},
        "exchange": {
            "name": "okx",
            "key": "",
            "secret": "",
            "password": "",
            # 只加载 spot/swap：OKX 的 option/future 列表又慢又占内存，是超时和 OOM 的主因
            "ccxt_config": _ccxt_conf(),
            "ccxt_async_config": _ccxt_conf(),
            "pair_whitelist": pairs,
            "pair_blacklist": [],
        },
        "pairlists": [{"method": "StaticPairList"}],
        "telegram": {"enabled": False, "token": "", "chat_id": ""},
        "api_server": {"enabled": False, "listen_ip_address": "127.0.0.1", "listen_port": 8089, "jwt_secret_key": "qlab-local-dev-jwt-secret-key-32chars", "ws_token": "qlab-local-dev-ws-token-32-chars-xx", "CORS_origins": [], "username": "", "password": ""},
        **(  # 与实盘同一口径：网页/运行配置里的止损和移动止盈，回测也用这份
            {}
            if not risk else
            {
                "stoploss": -abs(float(risk.get("stoploss", 0.05))),
                "trailing_stop": bool(risk.get("trailing", True)),
                "trailing_stop_positive": abs(float(risk.get("trailing_gap", 0.03))),
                "trailing_stop_positive_offset": abs(float(risk.get("trailing_start", 0.04))),
                "trailing_only_offset_is_reached": True,
                "minimal_roi": {"0": abs(float(risk.get("tp0", 0.04))),
                                "30": abs(float(risk.get("tp30", 0.02))),
                                "60": abs(float(risk.get("tp60", 0.01)))},
            }
        ),
        "bot_name": "qlab",
        "initial_state": "running",
        "internals": {"process_throttle_secs": 5},
    }
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=1))


def ensure_timeframes(pairs: list[str], extra: ("tuple[str, ...]") = ("1h",)) -> list[str]:
    """保证每个币都有策略需要的辅助周期数据；缺的从 5m 重采样补齐。返回补齐的列表。"""
    import pandas as pd

    created = []
    fut_dir = DATA_ROOT / "futures"
    for pair in pairs:
        stem = pair.replace("/", "_").replace(":", "_")
        src = fut_dir / f"{stem}-5m-futures.feather"
        if not src.exists():
            continue
        for tf in extra:
            dst = fut_dir / f"{stem}-{tf}-futures.feather"
            if dst.exists():
                continue
            df = pd.read_feather(src)
            df = df.set_index("date").resample(tf).agg(
                {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
            ).dropna().reset_index()
            df.to_feather(dst)
            created.append(dst.name)
    return created


def _range_ms(timerange: str) -> tuple[int, int]:
    """'20230101-20261209' → (起, 止) 毫秒；取不到就用近两年兜底。"""
    import datetime as _dt
    try:
        a, b = timerange.split("-")[:2]
        start = _dt.datetime.strptime(a[:8], "%Y%m%d")
        end = _dt.datetime.strptime(b[:8], "%Y%m%d")
        return (int(start.replace(tzinfo=_dt.timezone.utc).timestamp() * 1000),
                int(end.replace(tzinfo=_dt.timezone.utc).timestamp() * 1000))
    except Exception:
        now = _dt.datetime.now(_dt.timezone.utc)
        return (int((now - _dt.timedelta(days=730)).timestamp() * 1000), int(now.timestamp() * 1000))



# ---------- 内存保护 ----------
MEM_LIMIT_PCT = float(os.environ.get("QLAB_BT_MEM_LIMIT", "82"))
MEM_RESUME_PCT = float(os.environ.get("QLAB_BT_MEM_RESUME", "74"))


def mem_used_pct() -> float:
    """当前内存占用百分比（不含缓存），用于回测限流。"""
    try:
        info = {}
        for line in open("/proc/meminfo"):
            k, v = line.split(":", 1)
            info[k] = float(v.strip().split()[0])
        total = info.get("MemTotal", 1.0)
        avail = info.get("MemAvailable", 0.0)
        return (total - avail) / total * 100
    except Exception:
        return 0.0



def max_concurrent_trades(trades: list[dict]) -> int:
    """同时持仓的峰值：开仓 +1、平仓 -1 扫一遍时间轴。"""
    events: list[tuple[int, int]] = []
    for t in trades or []:
        a = int(t.get("entry_ts") or 0)
        b = int(t.get("exit_ts") or a)
        events.append((a, 1))
        events.append((b, -1))
    events.sort(key=lambda x: (x[0], x[1]))      # 同一时刻先平后开，避免把替换算成叠加
    cur = peak = 0
    for _, delta in events:
        cur += delta
        peak = max(peak, cur)
    return peak


class _BatchTooHeavy(RuntimeError):
    """单批内存超限，需要拆小重跑。"""


class _MemGuard:
    """盯着子进程内存：到硬顶直接终止，交给调度层换更小批次重跑。

    为什么不用 SIGSTOP：暂停的进程照样占着内存，占用不会降，等于永久卡死。
    """

    HARD = float(os.environ.get("QLAB_BT_MEM_HARD", "90"))

    def __init__(self, proc: subprocess.Popen) -> None:
        self.proc = proc
        self.stop = threading.Event()
        self.peak = 0.0
        self.killed = False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "_MemGuard":
        self.thread.start()
        return self

    def _run(self) -> None:
        while not self.stop.is_set():
            pct = mem_used_pct()
            self.peak = max(self.peak, pct)
            if pct >= self.HARD:
                self.killed = True
                logging.getLogger("qlab.ft").warning(
                    "内存 %.0f%% 超过硬顶 %.0f%%，终止本批回测，换小批次重跑", pct, self.HARD)
                try:
                    self.proc.kill()
                except Exception:
                    pass
                return
            self.stop.wait(2.0)

    def close(self) -> None:
        self.stop.set()


def run_backtest(*, strategy: str, strategy_dir: Path, pairs: list[str], timerange: str,
                 stake: float, wallet: float, max_open: int, timeout: int = 900,
                 control: BacktestControl | None = None, risk: dict | None = None,
                 log_path: Path | None = None, tag: str = "",
                 include_funding: bool = False,
                 stake_mode: str = "fixed", stake_pct: float = 10.0) -> dict:
    strategy_dir = Path(strategy_dir)
    if not (strategy_dir / f"{strategy}.py").exists():
        raise FileNotFoundError(f"策略文件不存在：{strategy_dir / (strategy + '.py')}")

    try:
        built = ensure_timeframes(pairs)
        if built:
            logging.getLogger("qlab.ft").info("自动补齐辅助周期：%s", ", ".join(built))
    except Exception:  # 补齐失败不影响主流程，让 freqtrade 自己报错
        pass

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        cfg_path = tmp_path / "config.json"
        _write_config(cfg_path, pairs=pairs, stake=stake, wallet=wallet, max_open=max_open,
                      risk=risk, stake_mode=stake_mode, stake_pct=stake_pct)
        env = {**os.environ,
               "PYTHONPATH": str(Path(__file__).resolve().parent.parent) +
               (":" + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else "")}
        # 走 qlab.ft_runner：和实盘同一套日志过滤，白名单外的杠杆噪音不再刷屏
        cmd = [
            sys.executable, "-m", "qlab.ft_runner", "backtesting",
            "-c", str(cfg_path),
            "--strategy-path", str(strategy_dir),
            "--strategy", strategy,
            "--timerange", timerange,
            "--datadir", str(DATA_ROOT),
            "--cache", "none",
            "--export", "trades",
            "--userdir", str(tmp_path / "user_data"),
        ]
        Path(tmp_path / "user_data").mkdir(exist_ok=True)
        proc = None
        out_path = Path(log_path) if log_path else (tmp_path / "ft.log")
        last_peak, last_killed = 0.0, False
        if log_path:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text("")            # 每次重跑都从空文件开始，前端好 tail
        for attempt in range(1, 3):
            if control is not None and control.should_cancel():
                raise BacktestCanceled("已取消")
            with out_path.open("w") as fh:
                proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT,
                                        text=True, env=env, start_new_session=True)
                guard = _MemGuard(proc).start()
                if control is not None:
                    control.register(proc)
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    raise
                finally:
                    guard.close()
                    last_peak = guard.peak
                    last_killed = guard.killed
            if control is not None:
                control.register(None)
                if control.should_cancel():
                    raise BacktestCanceled("已取消")
            results = sorted((tmp_path / "user_data" / "backtest_results").glob("*.zip"))
            if results:
                break
            blob = out_path.read_text(errors="replace")
            transient = any(k in blob for k in ("reload_markets", "RequestTimeout",
                                                "TemporaryError", "Connection", "timed out"))
            if transient and attempt < 2:
                logging.getLogger("qlab.ft").warning("市场数据拉取失败，第 %s 次重试", attempt)
                import time as _t
                _t.sleep(3)
                continue
            break
        if last_killed and not results:
            raise _BatchTooHeavy(f"内存超限，本批 {len(pairs)} 个币被杀掉")
        if not results:
            blob = out_path.read_text(errors="replace") if out_path.exists() else ""
            if "reload_markets" in blob or "RequestTimeout" in blob:
                raise RuntimeError("OKX 行情列表拉取超时（已重试2次）。多为代理不稳或交易所限速，稍后再试或检查 okx_proxy 配置")
            tail = blob[-400:]
            raise RuntimeError(f"freqtrade 没产出结果：{tail}")
        with zipfile.ZipFile(results[-1]) as zf:
            payload = json.loads(zf.read([n for n in zf.namelist()
                                          if n.endswith(".json") and "config" not in n][0]))
        strat = payload["strategy"]
        name = list(strat)[0]
        st = strat[name]
        trades = st.get("trades", [])
        curve = _read_wallet_curve(results[-1])
        by_pair_map = _by_pair(trades)
        equity_points = _equity_from_trades(
            [{"pnl": round(float(t.get("profit_abs") or 0), 2),
              "exit_ts": t.get("close_timestamp") or t.get("open_timestamp"),
              "entry_ts": t.get("open_timestamp")} for t in trades], wallet)
        trade_rows = [{"pnl": round(float(t.get("profit_abs") or 0), 2)} for t in trades]
        metrics = quant_metrics(equity_points, trade_rows, wallet, *_range_ms(timerange))
        out = {
            "engine": "freqtrade",
            "strategy": name,
            "pairs_tested": len(pairs),
            "pairs_traded": len(by_pair_map),
            "batch_summaries": [],
            "summary": {
                "batches": 1,
                "trades": st.get("total_trades", 0),
                "final_equity": round(float(st.get("final_balance", wallet)), 2),
                "net_pct": round((float(st.get("final_balance", wallet)) / wallet - 1) * 100, 2),
                "max_drawdown_pct": round(float(st.get("max_drawdown_account", 0)) * 100, 2),
                "win_rate": round(float(st.get("winrate", 0)) * 100, 2),
                "profit_factor": round(float(st.get("profit_factor") or 0), 3),
            },
            "equity": equity_points,
            "trades": sorted(
                [
                    {
                        "pair": t.get("pair"),
                        "side": "short" if t.get("is_short") else "long",
                        "entry_price": t.get("open_rate"), "exit_price": t.get("close_rate"),
                        "pnl": round(float(t.get("profit_abs") or 0), 2),
                        "reason": t.get("exit_reason"),
                        "leverage": t.get("leverage"),
                        "entry_ts": t.get("open_timestamp"), "exit_ts": t.get("close_timestamp"),
                        "entry_date": _bj(t.get("open_date")), "exit_date": _bj(t.get("close_date")),
                    }
                    for t in trades
                ],
                key=lambda x: int(x.get("entry_ts") or x.get("exit_ts") or 0),
            ),
            "max_concurrent": max_concurrent_trades([
                {"entry_ts": t.get("open_timestamp"), "exit_ts": t.get("close_timestamp")}
                for t in trades]),
            "by_pair": by_pair_map,
            "stake": stake,
            "wallet": wallet,
            "leverage": None,
            "metrics": metrics,
            "log": (out_path.read_text(errors="replace") if out_path.exists() else "")[-20000:],
        }
        from . import costs
        out["_peak_mem"] = last_peak
        return costs.apply_costs(out, apply_funding=include_funding)


def run_backtest_batched(*, strategy: str, strategy_dir: Path, pairs: list[str], timerange: str,
                         stake: float, wallet: float, max_open: int, batch_size: int = 6,
                         timeout: int = 900, control: BacktestControl | None = None,
                         risk: dict | None = None,
                         log_path: Path | None = None, tag: str = "",
                         include_funding: bool = False,
                         stake_mode: str = "fixed", stake_pct: float = 10.0) -> dict:
    """分批跑同一策略，再把结果合并，避免一次性加载全部币导致内存打爆。"""
    if len(pairs) <= batch_size:
        return run_backtest(strategy=strategy, strategy_dir=strategy_dir, pairs=pairs,
                            timerange=timerange, stake=stake, wallet=wallet,
                            max_open=max_open, timeout=timeout, control=control, risk=risk,
                            log_path=log_path, tag=tag, include_funding=include_funding,
                            stake_mode=stake_mode, stake_pct=stake_pct)

    log = logging.getLogger("qlab.ft")
    results: list[dict] = []
    pending: list[list[str]] = [pairs[i:i + batch_size] for i in range(0, len(pairs), batch_size)]
    # 先小后大：从 3 个币起步，内存富裕再放大，避免一上来就顶到硬顶
    size = int(os.environ.get("QLAB_BT_BATCH_START", "3"))
    pending = [pairs[i:i + size] for i in range(0, len(pairs), size)]
    baseline = mem_used_pct()

    while pending:
        if control is not None and control.should_cancel():
            raise BacktestCanceled("已取消")
        batch = pending.pop(0)
        # 上一批还没回收干净时稍等，别把两批峰值叠起来
        while mem_used_pct() >= 70:
            time.sleep(2)
        log.info("分批回测：%s 个币（剩余 %s 批）内存 %.0f%%", len(batch), len(pending), mem_used_pct())
        try:
            r = run_backtest(strategy=strategy, strategy_dir=strategy_dir, pairs=batch,
                             timerange=timerange, stake=stake, wallet=wallet,
                             max_open=max_open, timeout=timeout, control=control,
                             risk=risk, log_path=log_path, tag=tag,
                             include_funding=include_funding,
                             stake_mode=stake_mode, stake_pct=stake_pct)
            results.append(r)
            peak = float(r.pop("_peak_mem", 0) or 0)
            grew = peak - baseline
            # 峰值用掉一半以上的余量就维持，富余多再放大到 6
            if grew > 45 and len(batch) > 1:
                new_size = max(1, len(batch) - 1)
            elif grew < 25 and len(batch) < 6:
                new_size = len(batch) + 1
            else:
                new_size = len(batch)
            if new_size != len(batch):
                log.info("内存峰值 %.0f%%（基线 %.0f%%），下一批改为 %s 个币", peak, baseline, new_size)
            # 把剩下的按新尺寸重切
            flat = [p for b in pending for p in b]
            pending = [flat[i:i + new_size] for i in range(0, len(flat), new_size)]
        except _BatchTooHeavy:
            if len(batch) == 1:
                raise RuntimeError("单个币回测也超过内存上限，先检查机器负载")
            half = max(1, len(batch) // 2)
            pending.insert(0, batch[half:])
            pending.insert(0, batch[:half])
            log.warning("本批 %s 个币内存超限，拆成 %s+%s 重跑", len(batch), len(batch[:half]), len(batch[half:]))

    if not results:
        raise RuntimeError("回测没有产出结果")
    # 各批是独立本金跑同一段时间，跨批合并的「同时持仓」会虚高，
    # 所以实际最大持仓取各批峰值的最大值，另外留一个合并值备查。
    batch_peaks = [int(r.get("max_concurrent") or 0) for r in results]
    merged_peak = max_concurrent_trades(
        [t for r in results for t in (r.get("trades") or [])])
    trades = [t for r in results for t in r["trades"]]
    merged_curve = _equity_from_trades(trades, wallet)
    by_pair: dict[str, dict] = {}
    for r in results:
        for pair, stat in (r.get("by_pair") or {}).items():
            agg = by_pair.setdefault(pair, {"pair": pair, "trades": 0, "pnl": 0.0})
            agg["trades"] += stat["trades"]
            agg["pnl"] = round(agg["pnl"] + stat["pnl"], 2)
    pnl = sum(t["pnl"] for t in trades)
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [-t["pnl"] for t in trades if t["pnl"] <= 0]
    dd = max((r["summary"]["max_drawdown_pct"] for r in results), default=0.0)
    pf = (sum(t["pnl"] for t in wins) / sum(losses)) if losses else 0.0
    merged = {
        "engine": "freqtrade",
        "strategy": strat_name(results),
        "summary": {
            "trades": len(trades),
            "final_equity": round(wallet + pnl, 2),
            "net_pct": round(pnl / wallet * 100, 2),
            "max_drawdown_pct": dd,
            "win_rate": round(len(wins) / len(trades) * 100, 2) if trades else 0.0,
            "profit_factor": round(pf, 3),
            "batches": len(results),
            "note": "分批执行后合并；回撤取各批最大值，属保守估计",
        },
        "equity": merged_curve,
        "metrics": quant_metrics(merged_curve, trades, wallet, *_range_ms(timerange)),
        "trades": sorted(trades, key=lambda x: int(x.get("entry_ts") or x.get("exit_ts") or 0)),
        "max_concurrent": max(batch_peaks) if batch_peaks else 0,
        "max_concurrent_merged": merged_peak,
        "by_pair": dict(sorted(by_pair.items(), key=lambda kv: kv[1]["pnl"], reverse=True)),
        "pairs_tested": len(pairs),
        "pairs_traded": len(by_pair),
        "batch_summaries": [r["summary"] for r in results],
        "log": "\n\n".join(
            f"===== 第 {i} 批 ===" + "\n" + (r.get('log') or '').strip()
            for i, r in enumerate(results, 1)
        )[-60000:],
        "stake": stake,
        "wallet": wallet,
    }
    from . import costs
    return costs.apply_costs(merged, apply_funding=include_funding)


def _read_wallet_curve(zip_path: Path) -> list[dict]:
    """freqtrade 把权益曲线存成 <name>_wallet.feather，从结果 zip 里读出来。"""
    import io
    import pandas as pd

    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = [n for n in zf.namelist() if n.endswith("_wallet.feather")]
            if not names:
                return []
            df = pd.read_feather(io.BytesIO(zf.read(names[0])))
    except Exception:
        return []
    if df.empty or "date" not in df.columns:
        return []
    col = "total_quote" if "total_quote" in df.columns else ("balance" if "balance" in df.columns else None)
    if col is None:
        return []
    step = max(1, len(df) // 400)
    out = []
    for row in df.iloc[::step].itertuples():
        out.append({"date": str(getattr(row, "date"))[:19], "equity": round(float(getattr(row, col)), 2)})
    return out



# ---------- 聚宽口径指标 ----------
def _load_benchmark(username_pairs: list[str], start_ms: int, end_ms: int) -> list[tuple[int, float]]:
    """基准：BTC 买入持有。用本地 5m 数据重采样成日线，取收盘价。"""
    try:
        import pandas as pd
        for name in ("BTC_USDT_USDT-5m-futures.feather", "BTC_USDT_USDT-1h-futures.feather"):
            f = DATA_ROOT / "futures" / name
            if not f.exists():
                f = DATA_ROOT / name
            if not f.exists():
                continue
            df = pd.read_feather(f, columns=["date", "close"])
            df = df[(df["date"] >= pd.Timestamp(start_ms, unit="ms", tz="UTC")) &
                    (df["date"] <= pd.Timestamp(end_ms, unit="ms", tz="UTC"))]
            if df.empty:
                continue
            day = df.set_index("date")["close"].resample("1D").last().dropna()
            return [(int(ts.timestamp() * 1000), float(v)) for ts, v in day.items()]
    except Exception:
        log.warning("基准数据读取失败", exc_info=True)
    return []


def _daily_returns(points: list[dict], start_ms: int = 0, end_ms: int = 0) -> dict[str, float]:
    """日收益率：按自然日铺满整个区间，权益前向填充（没有平仓的日子也算一天）。

    不铺满的话，一周只平两三笔就会只算出两三天的收益率，年化、夏普全失真。
    """
    import datetime as _dt
    by_day: dict[str, float] = {}
    for p in points:
        d = p.get("date")
        if d:
            by_day[d[:10]] = float(p["equity"])
    if not by_day:
        return {}
    if start_ms and end_ms:
        cur = _dt.datetime.utcfromtimestamp(start_ms / 1000).date()
        last = _dt.datetime.utcfromtimestamp(end_ms / 1000).date()
        grid = []
        while cur <= last:
            grid.append(cur.strftime("%Y-%m-%d"))
            cur += _dt.timedelta(days=1)
    else:
        grid = sorted(by_day)
    out: dict[str, float] = {}
    last_equity = None
    prev_date = None
    for d in grid:
        val = by_day.get(d, last_equity)
        if val is None:
            continue
        if prev_date is not None and last_equity:
            out[d] = val / last_equity - 1
        last_equity, prev_date = val, d
    return out


def _bench_daily(bench: list[tuple[int, float]]) -> dict[str, float]:
    import datetime as _dt
    by_day: dict[str, float] = {}
    for ts, close in bench:
        by_day[_dt.datetime.utcfromtimestamp(ts / 1000).strftime("%Y-%m-%d")] = close
    days = sorted(by_day)
    return {days[i]: by_day[days[i]] / by_day[days[i - 1]] - 1
            for i in range(1, len(days)) if by_day[days[i - 1]]}


def _stats(vals: list[float]) -> tuple[float, float]:
    if not vals:
        return 0.0, 0.0
    m = sum(vals) / len(vals)
    var = sum((v - m) ** 2 for v in vals) / max(1, len(vals) - 1)
    return m, var ** 0.5


def quant_metrics(points: list[dict], trades: list[dict], wallet: float,
                  start_ms: int, end_ms: int) -> dict:
    """聚宽「收益概述」那一套：年化、超额、alpha/beta、夏普、索提诺、信息比率、波动率等。"""
    import datetime as _dt
    import math

    days = max(1, (end_ms - start_ms) / 86400000)
    ret_daily = _daily_returns(points, start_ms, end_ms)
    bench_rows = _load_benchmark([], start_ms, end_ms)
    bench_daily = _bench_daily(bench_rows)

    bench_ret = 0.0
    if bench_rows:
        first, last = bench_rows[0][1], bench_rows[-1][1]
        bench_ret = (last / first - 1) if first else 0.0

    final_equity = points[-1]["equity"] if points else wallet
    strat_ret = final_equity / wallet - 1 if wallet else 0.0
    ann = (1 + strat_ret) ** (365 / days) - 1 if strat_ret > -1 else -1.0
    bench_ann = (1 + bench_ret) ** (365 / days) - 1 if bench_ret > -1 else -1.0

    common = sorted(set(ret_daily) & set(bench_daily))
    s_r = [ret_daily[d] for d in common]
    b_r = [bench_daily[d] for d in common]
    if len(common) > 2:
        ms, ss = _stats(s_r)
        mb, sb = _stats(b_r)
        cov = sum((s_r[i] - ms) * (b_r[i] - mb) for i in range(len(common))) / (len(common) - 1)
        beta = cov / (sb ** 2) if sb else 0.0
        alpha = (ms - beta * mb) * 365
        excess = [s_r[i] - b_r[i] for i in range(len(common))]
        me, se = _stats(excess)
        info = me / se * math.sqrt(365) if se else 0.0
        sharpe = (ms * 365 - 0.0) / (ss * math.sqrt(365)) if ss else 0.0
        downside = [v for v in s_r if v < 0]
        dstd = (sum(v * v for v in downside) / len(downside)) ** 0.5 if downside else 0.0
        sortino = ms * 365 / (dstd * math.sqrt(365)) if dstd else 0.0
        vol_s, vol_b = ss * math.sqrt(365), sb * math.sqrt(365)
    else:
        beta = alpha = info = sharpe = sortino = vol_s = vol_b = 0.0

    # 最大回撤与区间
    peak, peak_ts, dd, dd_span = wallet, None, 0.0, (None, None)
    best_peak_ts = None
    for p in points:
        eq = float(p["equity"])
        ts = p.get("date")
        if eq >= peak:
            peak, best_peak_ts = eq, ts
        else:
            d = (peak - eq) / peak if peak else 0
            if d > dd:
                dd, dd_span = d, (best_peak_ts, ts)

    win_days = [d for d, r in ret_daily.items() if r > 0]
    daily_win = len(win_days) / len(ret_daily) * 100 if ret_daily else 0.0
    excess_daily = [ret_daily[d] - bench_daily.get(d, 0.0) for d in sorted(ret_daily)]
    avg_excess = sum(excess_daily) / len(excess_daily) * 100 if excess_daily else 0.0

    sample_days = len(ret_daily)
    return {
        "sample_days": sample_days,
        "small_sample": sample_days < 30,
        "annual_return_pct": round(ann * 100, 2),
        "benchmark_return_pct": round(bench_ret * 100, 2),
        "benchmark_annual_pct": round(bench_ann * 100, 2),
        "excess_return_pct": round((strat_ret - bench_ret) * 100, 2),
        "alpha": round(alpha, 3),
        "beta": round(beta, 3),
        "sharpe": round(sharpe, 3),
        "sortino": round(sortino, 3),
        "info_ratio": round(info, 3),
        "volatility_pct": round(vol_s * 100, 2),
        "bench_volatility_pct": round(vol_b * 100, 2),
        "daily_win_pct": round(daily_win, 2),
        "avg_excess_daily_pct": round(avg_excess, 2),
        "max_drawdown_pct": round(dd * 100, 2),
        "max_drawdown_span": [dd_span[0][:10] if dd_span[0] else None,
                              dd_span[1][:10] if dd_span[1] else None],
        "benchmark": [{"date": _dt.datetime.utcfromtimestamp(ts / 1000).strftime("%Y-%m-%dT%H:%M:%S"),
                       "equity": round(wallet * close / bench_rows[0][1], 2)} for ts, close in bench_rows],
    }


def _by_pair(trades: list[dict]) -> dict:
    out: dict[str, dict] = {}
    for t in trades:
        pair = t.get("pair") or "?"
        agg = out.setdefault(pair, {"pair": pair, "trades": 0, "pnl": 0.0})
        agg["trades"] += 1
        agg["pnl"] = round(agg["pnl"] + float(t.get("pnl") or t.get("profit_abs") or 0), 2)
    return out


def _equity_from_trades(trades: list[dict], wallet: float) -> list[dict]:
    """用每笔已实现盈亏累计出净值曲线：起点本金，逐笔叠加。

    比合并各批的 wallet 曲线更可靠——不会因为分批时间轴对不齐而出现假跌。
    """
    pts = [{"date": None, "equity": round(float(wallet), 2)}]
    equity = float(wallet)
    ordered = sorted(
        [t for t in trades if t.get("exit_ts") or t.get("entry_ts")],
        key=lambda t: int(t.get("exit_ts") or t.get("entry_ts") or 0))
    first_ts = None
    for t in ordered:
        ts = int(t.get("exit_ts") or t.get("entry_ts") or 0)
        equity += float(t.get("pnl") or 0)
        date = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts / 1000)) if ts else None
        if first_ts is None:
            first_ts = ts
            pts[0]["date"] = date
        pts.append({"date": date, "equity": round(equity, 2)})
    return pts


def _merge_curves(curves: list[list[dict]], wallet: float) -> list[dict]:
    """把各批权益曲线合成一条：各批的"相对本金增量"按时间对齐后相加。

    之前的写法只把同一时间戳上的点简单相加，某一批在那个时刻没有点就被漏掉，
    曲线会在批次之间来回跳（掉到 0 再跳回来）。现在先按时间轴对齐、前向填充，
    再相加，得到的是真正连续的净值曲线。
    """
    import pandas as pd

    frames = []
    for curve in curves:
        if not curve:
            continue
        pairs_ = {}
        for point in curve:
            date = point.get("date")
            if date is None:
                continue
            try:
                ts = pd.Timestamp(date)
            except Exception:
                continue
            pairs_[ts] = float(point.get("equity", wallet))
        if not pairs_:
            continue
        s = pd.Series(pairs_).sort_index()
        frames.append(s.rename(len(frames)))
    if not frames:
        return []

    df = pd.concat(frames, axis=1).sort_index()
    for col in df.columns:                     # 每批用自己的起点填充空洞，再前向填充
        first_valid = df[col].first_valid_index()
        df[col] = df[col].fillna(wallet if first_valid is None else df[col].loc[first_valid])
        df[col] = df[col].ffill()

    combined = wallet + (df - wallet).sum(axis=1)
    out = [{"date": idx.isoformat(), "equity": round(float(v), 2)} for idx, v in combined.items()]

    if len(out) > 4000:                        # 太长就抽稀，前端画图用
        step = len(out) // 3000 + 1
        out = out[::step] + [out[-1]]
    return out


def _by_pair(trades: list[dict]) -> dict:
    out: dict[str, dict] = {}
    for t in trades:
        pair = t.get("pair") or "?"
        agg = out.setdefault(pair, {"pair": pair, "trades": 0, "pnl": 0.0})
        agg["trades"] += 1
        agg["pnl"] = round(agg["pnl"] + float(t.get("pnl") or t.get("profit_abs") or 0), 2)
    return out


def _equity_from_trades(trades: list[dict], wallet: float) -> list[dict]:
    """用每笔已实现盈亏累计出净值曲线：起点本金，逐笔叠加。

    比合并各批的 wallet 曲线更可靠——不会因为分批时间轴对不齐而出现假跌。
    """
    pts = [{"date": None, "equity": round(float(wallet), 2)}]
    equity = float(wallet)
    ordered = sorted(
        [t for t in trades if t.get("exit_ts") or t.get("entry_ts")],
        key=lambda t: int(t.get("exit_ts") or t.get("entry_ts") or 0))
    first_ts = None
    for t in ordered:
        ts = int(t.get("exit_ts") or t.get("entry_ts") or 0)
        equity += float(t.get("pnl") or 0)
        date = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts / 1000)) if ts else None
        if first_ts is None:
            first_ts = ts
            pts[0]["date"] = date
        pts.append({"date": date, "equity": round(equity, 2)})
    return pts


def _merge_curves(curves: list[list[dict]], wallet: float) -> list[dict]:
    """把各批的权益曲线按时间合并：每批的增量相加，再加回本金。"""
    series: dict[str, float] = {}
    for curve in curves:
        for point in curve:
            date = point.get("date")
            if date is None:
                continue
            series[date] = series.get(date, 0.0) + (float(point.get("equity", wallet)) - wallet)
    if not series:
        return []
    keys = sorted(series.keys())
    return [{"date": k, "equity": round(wallet + series[k], 2)} for k in keys]


def strat_name(results: list[dict]) -> str:
    return results[0].get("strategy", "") if results else ""


def list_strategies(directory: Path) -> list[dict]:
    directory = Path(directory)
    out = []
    if not directory.exists():
        return out
    for path in sorted(directory.glob("*.py")):
        if path.name.startswith("_"):
            continue
        text = path.read_text(errors="ignore")
        class_name = ""
        timeframe = ""
        for line in text.splitlines():
            if line.startswith("class ") and "(IStrategy" in line:
                class_name = line.split()[1].split("(")[0]
            if line.strip().startswith("timeframe") and "'" in line:
                timeframe = line.split("'")[1]
        out.append({
            "file": path.name,
            "class": class_name or path.stem,
            "timeframe": timeframe or "5m",
            "bytes": path.stat().st_size,
            "private": True,
        })
    return out
