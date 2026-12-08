"""FastAPI 应用：REST + WebSocket，前端只依赖这几个接口。"""
from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .backtest import run_backtest
from .config import get_settings
from .data import load_local, slice_range
from .engine import Engine

app = FastAPI(title="QuantLab", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

settings = get_settings()
PAIRS = [
    "BTC/USDT:USDT", "ETH/USDT:USDT", "SOL/USDT:USDT", "XRP/USDT:USDT", "DOGE/USDT:USDT",
    "ADA/USDT:USDT", "LTC/USDT:USDT", "LINK/USDT:USDT", "SUI/USDT:USDT", "PEPE/USDT:USDT",
    "BNB/USDT:USDT", "TRX/USDT:USDT", "AVAX/USDT:USDT", "NEAR/USDT:USDT", "UNI/USDT:USDT",
]
engine = Engine(settings, PAIRS)


class BacktestRequest(BaseModel):
    pair: str = "BTC/USDT:USDT"
    start: str | None = None
    end: str | None = None
    margin_per_trade: float | None = None
    leverage: float | None = None


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "mode": settings.mode}


@app.get("/api/status")
def status() -> dict:
    return engine.snapshot()


@app.post("/api/engine/start")
async def start_engine() -> dict:
    await engine.start()
    return {"running": True}


@app.post("/api/engine/stop")
async def stop_engine() -> dict:
    await engine.stop()
    return {"running": False}


@app.get("/api/trades")
def trades(limit: int = 200) -> list[dict]:
    return engine.store.trades(limit)


@app.get("/api/signals")
def signals(limit: int = 200) -> list[dict]:
    return engine.store.signals(limit)


@app.get("/api/equity")
def equity(limit: int = 2000) -> list[dict]:
    return engine.store.equity_curve(limit)


@app.post("/api/backtest")
def backtest(req: BacktestRequest) -> dict:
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
    result = run_backtest(df, s)
    return {
        "summary": result.summary(),
        "equity": [{"date": str(r.date), "equity": round(float(r.equity), 2)}
                   for r in result.equity_curve.itertuples()],
        "trades": [t.to_dict() for t in result.trades[-200:]],
    }


@app.websocket("/ws")
async def ws(socket: WebSocket) -> None:
    await socket.accept()
    try:
        while True:
            await socket.send_json({"type": "status", "data": engine.snapshot()})
            await asyncio.sleep(3)
    except WebSocketDisconnect:
        return


# 可选：直接把前端构建产物挂到根路径
_dist = Path(__file__).resolve().parents[2] / "web" / "dist"
if _dist.exists():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="web")
