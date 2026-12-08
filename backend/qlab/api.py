"""FastAPI 应用：认证、策略、回测、日志、WebSocket。"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .auth import UserStore, current_user
from .backtest import run_backtest
from .config import get_settings
from .data import load_local, slice_range
from .engine import Engine
from .logs import ring, setup_logging
from .datasets import download as download_dataset
from .live import fetch_candles as live_candles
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
    return {"active": "hs_breakout", "items": list(params_snapshot(settings).values())}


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
    pair: str = "BTC/USDT:USDT"
    start: str | None = None
    end: str | None = None
    margin_per_trade: float | None = None
    leverage: float | None = None


@app.post("/api/backtest")
def backtest(req: BacktestRequest, user: str = Depends(current_user)) -> dict:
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


@app.post("/api/datasets/download")
def dataset_download(pair: str, start: str = "2025-01-01", end: str = "2026-12-07",
                     user: str = Depends(current_user)) -> dict:
    import pandas as pd

    s_ms = int(pd.Timestamp(start, tz="UTC").timestamp() * 1000)
    e_ms = int(pd.Timestamp(end, tz="UTC").timestamp() * 1000)
    log.info("开始下载 %s %s~%s（操作人 %s）", pair, start, end, user)
    result = download_dataset(pair, settings.data_dir, s_ms, e_ms, proxy=settings.okx_proxy)
    log.info("下载完成 %s", result)
    return result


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
