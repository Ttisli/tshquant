"""FastAPI 应用：认证、策略、回测、日志、WebSocket。"""
from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .auth import UserStore, current_user
from .backtest import run_backtest
from .config import get_settings
from .data import load_local, slice_range
from .engine import Engine
from .logs import ring, setup_logging
from .datasets import BAR_MS, download as download_dataset
from .live import fetch_candles as live_candles
from . import ft_backend
from .ft_live import BotManager, load_keys as ft_live_load_keys
from .datasets import scan as scan_datasets
from .runtime_config import RuntimeConfig
from .strategies import params_snapshot

setup_logging()
log = logging.getLogger("qlab.api")

app = FastAPI(title="QuantLab", version="0.2.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

settings = get_settings()
PAIRS = [
    "BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT", "XRP/USDT:USDT", "DOGE/USDT:USDT",
    "ADA/USDT:USDT", "LTC/USDT:USDT", "LINK/USDT:USDT", "SUI/USDT:USDT", "PEPE/USDT:USDT",
    "BNB/USDT:USDT", "TRX/USDT:USDT", "AVAX/USDT:USDT", "NEAR/USDT:USDT", "UNI/USDT:USDT",
]
engine = Engine(settings, PAIRS)
app.state.users = UserStore(settings.db_path.parent / "users.sqlite3", secret="qlab-dev-secret-change-me")
app.state.users.ensure("admin", "123456789")   # 默认账号，可在“策略-账号”里改
app.state.runtime = RuntimeConfig(settings.db_path.parent / "config.json", settings)
app.state.bot = BotManager()          # 交易机器人：freqtrade trade 子进程，策略可切换

# 私有策略目录（不进仓库，也不对外提供源码下载）
PRIVATE_STRATEGY_DIR = Path(os.environ.get("QLAB_PRIVATE_STRATEGIES", "/root/quant/private_strategies"))
UPLOAD_DIR = settings.db_path.parent / "strategies"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


# ---------- 认证 ----------
class Credentials(BaseModel):
    account: str | None = None      # 用户名或邮箱
    email: str | None = None        # 兼容旧字段
    password: str

    @property
    def ident(self) -> str:
        value = (self.account or self.email or "").strip()
        if len(value) < 3:
            raise HTTPException(status_code=400, detail="账号至少 3 位")
        return value


@app.post("/api/auth/register")
def register(body: Credentials) -> dict:
    try:
        user = app.state.users.register(body.ident, body.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    token = app.state.users.login(body.ident, body.password)
    log.info("新用户注册 %s", user["email"])
    return {"token": token, "user": user}


@app.post("/api/auth/login")
def login(body: Credentials) -> dict:
    try:
        token = app.state.users.login(body.ident, body.password)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc))
    log.info("用户登录 %s", body.ident)
    return {"token": token, "user": {"email": body.ident.lower()}}


class PasswordChange(BaseModel):
    old_password: str
    new_password: str


@app.post("/api/auth/password")
def change_password(body: PasswordChange, user: str = Depends(current_user)) -> dict:
    try:
        app.state.users.change_password(user, body.old_password, body.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    log.info("用户 %s 修改了密码", user)
    return {"ok": True}


@app.get("/api/auth/me")
def me(user: str = Depends(current_user)) -> dict:
    return {"email": user}


# ---------- 通用 ----------
@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "mode": settings.mode}


@app.get("/api/status")
def status(user: str = Depends(current_user)) -> dict:
    return engine.snapshot()


@app.post("/api/engine/start")
async def start_engine(user: str = Depends(current_user)) -> dict:
    await engine.start()
    log.info("引擎启动，操作人 %s", user)
    return {"running": True}


@app.post("/api/engine/stop")
async def stop_engine(user: str = Depends(current_user)) -> dict:
    await engine.stop()
    log.info("引擎停止，操作人 %s", user)
    return {"running": False}


@app.get("/api/trades")
def trades(limit: int = 200, user: str = Depends(current_user)) -> list[dict]:
    return engine.store.trades(limit)


@app.get("/api/signals")
def signals(limit: int = 200, user: str = Depends(current_user)) -> list[dict]:
    return engine.store.signals(limit)


@app.get("/api/equity")
def equity(limit: int = 2000, user: str = Depends(current_user)) -> list[dict]:
    return engine.store.equity_curve(limit)


# ---------- 策略 ----------
@app.get("/api/strategies")
def strategies(user: str = Depends(current_user)) -> dict:
    priv = ft_backend.list_strategies(PRIVATE_STRATEGY_DIR)
    mine = ft_backend.list_strategies(UPLOAD_DIR / user.replace("@", "_"))
    return {"active": "hs_breakout", "items": list(params_snapshot(settings).values()),
            "freqtrade": {"private": priv, "mine": mine}}


def _strategy_path(scope: str, name: str, user: str) -> Path:
    if not name.endswith(".py") or "/" in name or ".." in name or len(name) > 64:
        raise HTTPException(status_code=400, detail="非法文件名")
    if scope == "private":
        if user != "admin":
            raise HTTPException(status_code=403, detail="私有策略仅管理员可访问")
        return PRIVATE_STRATEGY_DIR / name
    if scope == "mine":
        return UPLOAD_DIR / user.replace("@", "_") / name
    raise HTTPException(status_code=400, detail="scope 只能是 private 或 mine")


@app.get("/api/strategies/{scope}/{name}/source")
def read_strategy_source(scope: str, name: str, user: str = Depends(current_user)) -> dict:
    path = _strategy_path(scope, name, user)
    if not path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    return {"scope": scope, "name": name, "content": path.read_text(errors="ignore"),
            "editable": True, "bytes": path.stat().st_size}


class SourceBody(BaseModel):
    content: str


@app.put("/api/strategies/{scope}/{name}/source")
def save_strategy_source(scope: str, name: str, body: SourceBody,
                         user: str = Depends(current_user)) -> dict:
    path = _strategy_path(scope, name, user)
    text = body.content
    if len(text.encode()) > 512 * 1024:
        raise HTTPException(status_code=400, detail="文件超过 512KB")
    if "IStrategy" not in text or "class " not in text:
        raise HTTPException(status_code=400, detail="缺少 class X(IStrategy) 定义")
    compile_ok = True
    try:
        compile(text, name, "exec")
    except SyntaxError as exc:
        compile_ok = False
        raise HTTPException(status_code=400, detail=f"语法错误：第 {exc.lineno} 行 {exc.msg}")
    path.write_text(text)
    log.info("用户 %s 修改策略源码 %s/%s（%d 字节）", user, scope, name, len(text.encode()))
    return {"ok": True, "bytes": len(text.encode()), "compiled": compile_ok}


@app.post("/api/strategies/upload")
async def upload_strategy(file: UploadFile = File(...), user: str = Depends(current_user)) -> dict:
    """用户自己写的策略：只落盘到该用户私有目录，不进仓库、不公开。"""
    name = os.path.basename(file.filename or "strategy.py")
    if not name.endswith(".py") or len(name) > 64:
        raise HTTPException(status_code=400, detail="只接受 .py 文件，文件名不超过 64 字符")
    raw = await file.read()
    if len(raw) > 512 * 1024:
        raise HTTPException(status_code=400, detail="文件超过 512KB")
    text = raw.decode("utf-8", "ignore")
    if "class " not in text or "IStrategy" not in text:
        raise HTTPException(status_code=400, detail="不像 freqtrade 策略：缺少 class X(IStrategy)")
    dst_dir = UPLOAD_DIR / user.replace("@", "_")
    dst_dir.mkdir(parents=True, exist_ok=True)
    (dst_dir / name).write_text(text)
    log.info("用户 %s 上传策略 %s（%d 字节）", user, name, len(raw))
    return {"ok": True, "file": name, "dir": str(dst_dir), "bytes": len(raw)}


class ParamUpdate(BaseModel):
    values: dict


@app.put("/api/strategies/{sid}/params")
def update_params(sid: str, body: ParamUpdate, user: str = Depends(current_user)) -> dict:
    snapshot = params_snapshot(settings)
    if sid not in snapshot:
        raise HTTPException(status_code=404, detail="策略不存在")
    for key, value in body.values.items():
        if hasattr(settings, key):
            setattr(settings, key, value)
            setattr(engine.s, key, value)
    log.info("策略参数更新 %s: %s（操作人 %s）", sid, body.values, user)
    return params_snapshot(settings)[sid]


# ---------- 日志 ----------
@app.get("/api/logs")
def logs(limit: int = 200, user: str = Depends(current_user)) -> list[dict]:
    return list(ring.buffer)[-limit:]


# ---------- 回测 ----------
class BacktestRequest(BaseModel):
    engine: str = "freqtrade"        # freqtrade | qlab
    strategy: str | None = None      # freqtrade 策略类名
    scope: str = "private"           # private | mine
    pair: str = "BTC/USDT:USDT"
    pairs: list[str] | None = None
    start: str | None = None
    end: str | None = None
    margin_per_trade: float | None = None
    leverage: float | None = None
    stake: float | None = None
    wallet: float | None = None
    max_open: int | None = None


@app.post("/api/backtest")
def backtest(req: BacktestRequest, user: str = Depends(current_user)) -> dict:
    if req.engine == "freqtrade":
        return _freqtrade_backtest(req, user)
    df = load_local(req.pair, settings.data_dir)
    if df is None:
        raise HTTPException(status_code=404, detail=f"本地没有 {req.pair} 的数据")
    df = slice_range(df, req.start, req.end)
    if len(df) < 500:
        raise HTTPException(status_code=400, detail="数据不足，至少需要 500 根K线")
    s = settings.model_copy(update={
        "margin_per_trade": req.margin_per_trade or settings.margin_per_trade,
        "leverage": req.leverage or settings.leverage,
    })
    log.info("回测 %s %s~%s 保证金%s 杠杆%s（操作人 %s）",
             req.pair, req.start, req.end, s.margin_per_trade, s.leverage, user)
    result = run_backtest(df, s)
    return {
        "summary": result.summary(),
        "equity": [{"date": str(r.date), "equity": round(float(r.equity), 2)}
                   for r in result.equity_curve.itertuples()],
        "trades": [t.to_dict() for t in result.trades[-200:]],
    }




# ---------- 配置（桥 / 机器人） ----------
@app.get("/api/config")
def read_config(user: str = Depends(current_user)) -> dict:
    return app.state.runtime.snapshot()


@app.put("/api/config")
def write_config(body: dict, user: str = Depends(current_user)) -> dict:
    saved = app.state.runtime.update(body)
    engine.apply_settings(settings)
    log.info("运行配置更新 %s（操作人 %s）", list(saved.keys()), user)
    return app.state.runtime.snapshot()


# ---------- 可用币种 ----------
@app.get("/api/pairs")
def pairs_list(user: str = Depends(current_user)) -> dict:
    """列出本地有 5m 数据的永续合约，供回测多选。"""
    roots = [(settings.data_dir / "futures", "swap"), (settings.data_dir, "spot"),
             (ft_backend.DATA_ROOT / "futures", "swap"), (ft_backend.DATA_ROOT, "spot")]
    found: dict[str, dict] = {}
    for root, market in roots:
        if not root.exists():
            continue
        for path in root.glob("*-5m*.feather"):
            stem = path.name.split("-5m")[0]
            parts = stem.split("_")
            if len(parts) >= 3:                      # BTC_USDT_USDT
                pair = f"{parts[0]}/{parts[1]}:{parts[2]}"
            elif len(parts) == 2:                     # BTC_USDT
                pair = f"{parts[0]}/{parts[1]}"
            else:
                continue
            found.setdefault(pair, {"pair": pair, "file": path.name, "market": market,
                                    "size_mb": round(path.stat().st_size / 1024 / 1024, 2)})
    items = sorted(found.values(), key=lambda x: (x["market"], x["pair"]))
    swaps = [i["pair"] for i in items if i["market"] == "swap"]
    return {"items": items, "count": len(items), "swap": swaps, "default": swaps or [i["pair"] for i in items]}


# ---------- 行情 ----------
@app.get("/api/candles")
def candles(pair: str = "BTC/USDT:USDT", limit: int = 300, source: str = "live",
            user: str = Depends(current_user)) -> dict:
    """source=live 直连 OKX（默认），source=local 读本地数据集。"""
    if source == "live":
        try:
            return live_candles(pair, limit=limit, proxy=settings.okx_proxy)
        except Exception as exc:  # 网络异常时回落到本地，前端能看到 stale 标记
            log.warning("实时行情失败，回落本地：%s", exc)
            local = _local_candles(pair, limit)
            local["source"] = "local-fallback"
            local["warning"] = str(exc)[:120]
            return local
    return _local_candles(pair, limit)


def _local_candles(pair: str, limit: int) -> dict:
    df = load_local(pair, settings.data_dir)
    if df is None:
        raise HTTPException(status_code=404, detail="本地没有该交易对的数据")
    tail = df.tail(limit)
    return {
        "pair": pair, "source": "local",
        "bars": [{"t": d.strftime("%m-%d %H:%M"), "o": round(o, 6), "h": round(h, 6),
                  "l": round(l, 6), "c": round(c, 6), "v": round(v, 2)}
                 for d, o, h, l, c, v in zip(tail["date"], tail["open"], tail["high"],
                                              tail["low"], tail["close"], tail["volume"])],
    }


# ---------- 本地K线数据集 ----------
@app.get("/api/datasets")
def datasets(user: str = Depends(current_user)) -> list[dict]:
    return scan_datasets(settings.data_dir)


class DownloadRequest(BaseModel):
    pairs: list[str] = Field(default_factory=list)
    start: str = "2025-01-01"
    end: str = "2026-12-31"
    bar: str = "5m"


DL_JOBS: dict[str, dict] = {}
DL_LOCK = threading.Lock()


def _run_download(job_id: str, req: DownloadRequest, user: str) -> None:
    import pandas as pd

    job = DL_JOBS[job_id]
    job["status"] = "running"
    s_ms = int(pd.Timestamp(req.start, tz="UTC").timestamp() * 1000)
    e_ms = int(pd.Timestamp(req.end, tz="UTC").timestamp() * 1000)
    step = BAR_MS.get(req.bar, 300_000)
    job["expected_per_pair"] = max(0, (e_ms - s_ms) // step)
    try:
        for i, pair in enumerate(req.pairs, 1):
            job.update({"done_pairs": i - 1, "current": pair,
                        "progress": f"{i}/{len(req.pairs)} {pair}"})
            log.info("补数据 %s %s~%s（%s/%s）", pair, req.start, req.end, i, len(req.pairs))

            def cb(n: int, _p=pair) -> None:
                job["current_rows"] = n

            job["current_rows"] = 0
            try:
                res = download_dataset(pair, settings.data_dir, s_ms, e_ms, bar=req.bar,
                                       proxy=settings.okx_proxy, progress=cb)
            except Exception as exc:  # noqa: BLE001
                res = {"pair": pair, "error": str(exc)[:200], "added": 0, "rows": 0}
                log.warning("补数据失败 %s：%s", pair, exc)
            job["results"].append(res)
            job["added"] = int(sum(r.get("added") or 0 for r in job["results"]))
            job.update({"done_pairs": i, "current": None, "current_rows": 0})
        job.update({"status": "done", "finished": time.time(), "progress": ""})
        log.info("补数据任务 %s 完成，共新增 %s 根", job_id, job["added"])
    except Exception as exc:  # noqa: BLE001
        job.update({"status": "error", "error": str(exc)[:300], "finished": time.time()})
        log.exception("补数据任务 %s 失败", job_id)


@app.post("/api/datasets/download")
def dataset_download(req: DownloadRequest, user: str = Depends(current_user)) -> dict:
    if not req.pairs:
        raise HTTPException(status_code=400, detail="至少选一个币种")
    if not DL_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="已有补数据任务在跑，等它结束")
    try:
        job_id = uuid.uuid4().hex[:12]
        DL_JOBS[job_id] = {"id": job_id, "status": "queued", "owner": user,
                           "request": req.model_dump(), "results": [], "added": 0,
                           "total_pairs": len(req.pairs), "done_pairs": 0,
                           "created": time.time(), "progress": ""}
        threading.Thread(target=_run_download, args=(job_id, req, user), daemon=True).start()
        return {"job_id": job_id, "status": "queued", "total_pairs": len(req.pairs)}
    finally:
        DL_LOCK.release()


@app.get("/api/datasets/jobs")
def dataset_jobs(user: str = Depends(current_user), limit: int = 10) -> list[dict]:
    items = sorted(DL_JOBS.values(), key=lambda j: j["created"], reverse=True)
    return [{k: v for k, v in j.items() if k != "results"} | {"result_count": len(j["results"])}
            for j in items[:limit]]


@app.get("/api/datasets/jobs/{job_id}")
def dataset_job(job_id: str, user: str = Depends(current_user)) -> dict:
    job = DL_JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    return job


# ---------- 交易机器人（策略可选，默认 OKX 模拟盘） ----------
class BotStartRequest(BaseModel):
    strategy: str
    scope: str = "private"
    pairs: list[str] = Field(default_factory=list)
    stake: float = 150.0
    max_open: int = 10
    dry_run: bool = False


def _bot_strategy_dir(scope: str, user: str) -> Path:
    if scope == "private":
        return PRIVATE_STRATEGY_DIR
    if scope == "mine":
        return UPLOAD_DIR / user.replace("@", "_")
    raise HTTPException(status_code=400, detail="scope 只能是 private 或 mine")


@app.get("/api/bot")
def bot_status(user: str = Depends(current_user)) -> dict:
    return app.state.bot.snapshot()


@app.get("/api/bot/strategies")
def bot_strategies(user: str = Depends(current_user)) -> dict:
    """可选的策略：私有目录 + 当前用户上传的目录。"""
    items = []
    for scope, path in (("private", PRIVATE_STRATEGY_DIR),
                        ("mine", UPLOAD_DIR / user.replace("@", "_"))):
        for item in ft_backend.list_strategies(path):
            items.append({**item, "scope": scope})
    return {"items": items,
            "current": (app.state.bot.info or {}).get("strategy"),
            "running": app.state.bot.running()}


@app.post("/api/bot/start")
def bot_start(req: BotStartRequest, user: str = Depends(current_user)) -> dict:
    pairs = req.pairs or [p for p in PAIRS]
    keys = ft_live_load_keys({"okx_api_key": settings.okx_api_key,
                              "okx_api_secret": settings.okx_api_secret,
                              "okx_api_passphrase": settings.okx_api_passphrase})
    if not req.dry_run and not all(keys):
        raise HTTPException(status_code=400,
                            detail="OKX 密钥不完整，先在「设置」里填 key/secret/passphrase")
    try:
        info = app.state.bot.start(strategy=req.strategy,
                                   strategy_path=_bot_strategy_dir(req.scope, user),
                                   pairs=pairs, stake=req.stake, max_open=req.max_open,
                                   dry_run=req.dry_run, keys=keys)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    log.info("机器人启动 %s（%s，%s 个币，操作人 %s）", req.strategy,
             "dry_run" if req.dry_run else "okx_demo", len(pairs), user)
    return info


@app.post("/api/bot/stop")
def bot_stop(user: str = Depends(current_user)) -> dict:
    result = app.state.bot.stop()
    log.info("机器人停止（操作人 %s）：%s", user, result)
    return result


# ---------- 异步回测任务（切页面/刷新都不丢） ----------
JOBS: dict[str, dict] = {}
JOB_LOCK = threading.Lock()


def _run_job(job_id: str, req: BacktestRequest, user: str) -> None:
    if not JOB_LOCK.acquire(blocking=False):
        JOBS[job_id].update({"status": "error", "error": "已有回测在跑，请等它结束"})
        return
    JOBS[job_id]["status"] = "running"
    try:
        if req.engine == "freqtrade":
            result = _freqtrade_backtest(req, user)
        else:
            df = load_local(req.pair, settings.data_dir)
            if df is None:
                raise RuntimeError("本地没有该交易对的数据")
            df = slice_range(df, req.start, req.end)
            s = settings.model_copy(update={"margin_per_trade": req.margin_per_trade or settings.margin_per_trade,
                                            "leverage": req.leverage or settings.leverage,
                                            "equity_usdt": req.wallet or settings.equity_usdt})
            res = run_backtest(df, s)
            result = {
                "engine": "qlab",
                "summary": res.summary(),
                "equity": [{"date": str(r.date), "equity": round(float(r.equity), 2)}
                           for r in res.equity_curve.itertuples()],
                "trades": [t.to_dict() for t in res.trades[-200:]],
            }
        JOBS[job_id].update({"status": "done", "result": result, "finished": time.time()})
        log.info("回测任务 %s 完成（%s 笔）", job_id, result["summary"]["trades"])
    except HTTPException as exc:
        JOBS[job_id].update({"status": "error", "error": str(exc.detail), "finished": time.time()})
    except Exception as exc:  # noqa: BLE001
        JOBS[job_id].update({"status": "error", "error": str(exc)[:300], "finished": time.time()})
        log.exception("回测任务 %s 失败", job_id)
    finally:
        JOB_LOCK.release()


@app.post("/api/backtest/jobs")
def create_job(req: BacktestRequest, user: str = Depends(current_user)) -> dict:
    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {"id": job_id, "status": "queued", "owner": user, "created": time.time(),
                    "request": req.model_dump()}
    threading.Thread(target=_run_job, args=(job_id, req, user), daemon=True).start()
    log.info("回测任务 %s 已提交（%s）", job_id, req.strategy or req.pair)
    return {"job_id": job_id, "status": "queued"}


@app.get("/api/backtest/jobs/{job_id}")
def get_job(job_id: str, user: str = Depends(current_user)) -> dict:
    job = JOBS.get(job_id)
    if not job or job["owner"] != user:
        raise HTTPException(status_code=404, detail="任务不存在")
    return job


@app.get("/api/backtest/jobs")
def list_jobs(user: str = Depends(current_user)) -> list[dict]:
    items = [j for j in JOBS.values() if j["owner"] == user]
    return sorted(items, key=lambda j: j["created"], reverse=True)[:20]


def _freqtrade_backtest(req: BacktestRequest, user: str) -> dict:
    if not req.strategy:
        raise HTTPException(status_code=400, detail="需要指定策略类名")
    strategy_dir = PRIVATE_STRATEGY_DIR if req.scope == "private" else (UPLOAD_DIR / user.replace("@", "_"))
    pairs = req.pairs or [req.pair]
    start = req.start or "2025-01-01"
    end = req.end or "2026-12-07"
    timerange = f"{start.replace('-', '')}-{end.replace('-', '')}"
    log.info("freqtrade 回测 %s %s %s~%s（操作人 %s）", req.strategy, len(pairs), start, end, user)
    try:
        return ft_backend.run_backtest_batched(
            strategy=req.strategy,
            strategy_dir=strategy_dir,
            pairs=pairs,
            timerange=timerange,
            stake=req.stake or req.margin_per_trade or settings.margin_per_trade,
            wallet=req.wallet or settings.equity_usdt,
            max_open=req.max_open or settings.max_open_trades,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="回测超时（>15分钟）")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)[:300])


@app.websocket("/ws")
async def ws(socket: WebSocket) -> None:
    await socket.accept()
    token = socket.query_params.get("token", "")
    try:
        app.state.users.verify(token)
    except HTTPException:
        await socket.close(code=4401)
        return
    try:
        while True:
            await socket.send_json({
                "type": "tick",
                "status": engine.snapshot(),
                "logs": list(ring.buffer)[-40:],
            })
            await asyncio.sleep(3)
    except WebSocketDisconnect:
        return


_dist = Path(__file__).resolve().parents[2] / "web" / "dist"
if _dist.exists():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="web")
