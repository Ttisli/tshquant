"""freqtrade 回测后端：把 Web 请求翻译成 `freqtrade backtesting`，解析结果。

设计原则：策略源码永远在私有目录，不进仓库；这里只做编排。
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path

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
    conf: dict = {"timeout": 60000, "enableRateLimit": True,
                  "options": {"fetchMarkets": {"types": ["spot", "swap"]},
                              "adjustForTimeDifference": False}}
    if PROXY:
        conf["httpsProxy"] = PROXY
    return conf


def _write_config(path: Path, *, pairs: list[str], stake: float, wallet: float,
                  max_open: int, trading_mode: str = "futures") -> None:
    cfg = {
        "max_open_trades": max_open,
        "stake_currency": "USDT",
        "stake_amount": stake,
        "tradable_balance_ratio": 0.99,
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


def run_backtest(*, strategy: str, strategy_dir: Path, pairs: list[str], timerange: str,
                 stake: float, wallet: float, max_open: int, timeout: int = 900,
                 control: BacktestControl | None = None) -> dict:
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
        _write_config(cfg_path, pairs=pairs, stake=stake, wallet=wallet, max_open=max_open)
        env = {**os.environ, "HTTPS_PROXY": os.environ.get("HTTPS_PROXY", "http://127.0.0.1:10808"),
               "HTTP_PROXY": os.environ.get("HTTP_PROXY", "http://127.0.0.1:10808")}
        cmd = [
            FREQTRADE_BIN, "backtesting",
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
        out_path = tmp_path / "ft.log"
        for attempt in range(1, 3):
            if control is not None and control.should_cancel():
                raise BacktestCanceled("已取消")
            with out_path.open("w") as fh:
                proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT,
                                        text=True, env=env, start_new_session=True)
                if control is not None:
                    control.register(proc)
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    raise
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
        return {
            "engine": "freqtrade",
            "strategy": name,
            "summary": {
                "trades": st.get("total_trades", 0),
                "final_equity": round(float(st.get("final_balance", wallet)), 2),
                "net_pct": round((float(st.get("final_balance", wallet)) / wallet - 1) * 100, 2),
                "max_drawdown_pct": round(float(st.get("max_drawdown_account", 0)) * 100, 2),
                "win_rate": round(float(st.get("winrate", 0)) * 100, 2),
                "profit_factor": round(float(st.get("profit_factor") or 0), 3),
            },
            "equity": curve,
            "trades": [
                {
                    "pair": t.get("pair"),
                    "side": "short" if t.get("is_short") else "long",
                    "entry_price": t.get("open_rate"), "exit_price": t.get("close_rate"),
                    "pnl": round(float(t.get("profit_abs") or 0), 2),
                    "reason": t.get("exit_reason"),
                    "entry_ts": t.get("open_timestamp"), "exit_ts": t.get("close_timestamp"),
                    "entry_date": t.get("open_date"), "exit_date": t.get("close_date"),
                }
                for t in trades
            ],
            "by_pair": _by_pair(trades),
            "log": (out_path.read_text(errors="replace") if out_path.exists() else "")[-20000:],
        }


def run_backtest_batched(*, strategy: str, strategy_dir: Path, pairs: list[str], timerange: str,
                         stake: float, wallet: float, max_open: int, batch_size: int = 6,
                         timeout: int = 900, control: BacktestControl | None = None) -> dict:
    """分批跑同一策略，再把结果合并，避免一次性加载全部币导致内存打爆。"""
    if len(pairs) <= batch_size:
        return run_backtest(strategy=strategy, strategy_dir=strategy_dir, pairs=pairs,
                            timerange=timerange, stake=stake, wallet=wallet,
                            max_open=max_open, timeout=timeout, control=control)

    batches = [pairs[i:i + batch_size] for i in range(0, len(pairs), batch_size)]
    log = logging.getLogger("qlab.ft")
    results = []
    for idx, batch in enumerate(batches, 1):
        log.info("分批回测 %s/%s：%s 个币", idx, len(batches), len(batch))
        if control is not None and control.should_cancel():
            raise BacktestCanceled("已取消")
        results.append(run_backtest(strategy=strategy, strategy_dir=strategy_dir, pairs=batch,
                                    timerange=timerange, stake=stake, wallet=wallet,
                                    max_open=max_open, timeout=timeout, control=control))
    trades = [t for r in results for t in r["trades"]]
    merged_curve = _merge_curves([r.get("equity") or [] for r in results], wallet)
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
    return {
        "engine": "freqtrade",
        "strategy": strat_name(results),
        "summary": {
            "trades": len(trades),
            "final_equity": round(wallet + pnl, 2),
            "net_pct": round(pnl / wallet * 100, 2),
            "max_drawdown_pct": dd,
            "win_rate": round(len(wins) / len(trades) * 100, 2) if trades else 0.0,
            "profit_factor": round(pf, 3),
            "batches": len(batches),
            "note": "分批执行后合并；回撤取各批最大值，属保守估计",
        },
        "equity": merged_curve,
        "trades": trades,
        "by_pair": dict(sorted(by_pair.items(), key=lambda kv: kv[1]["pnl"], reverse=True)),
        "pairs_tested": len(pairs),
        "pairs_traded": len(by_pair),
        "batch_summaries": [r["summary"] for r in results],
        "log": "\n\n".join(
            f"===== 第 {i} 批（{len(b)} 个币）=====\n{(r.get('log') or '').strip()}"
            for i, (b, r) in enumerate(zip(batches, results), 1)
        )[-60000:],
    }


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


def _by_pair(trades: list[dict]) -> dict:
    out: dict[str, dict] = {}
    for t in trades:
        pair = t.get("pair") or "?"
        agg = out.setdefault(pair, {"pair": pair, "trades": 0, "pnl": 0.0})
        agg["trades"] += 1
        agg["pnl"] = round(agg["pnl"] + float(t.get("pnl") or t.get("profit_abs") or 0), 2)
    return out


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
