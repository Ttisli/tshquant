"""FastAPI 应用：认证、策略、回测、日志、WebSocket。"""
from __future__ import annotations

import asyncio
import json
import re
import logging
import os
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, field_validator, Field

from .auth import UserStore, current_user
from .config import get_settings
from .data import load_local
from .logs import ring, setup_logging
from .datasets import normalize_pair, BAR_MS, download as download_dataset, find_gaps, load_existing
from .live import fetch_candles as live_candles
from . import ft_backend
from . import ft_live
from .ft_live import BotManager, load_keys as ft_live_load_keys
from .datasets import scan as scan_datasets
from .runtime_config import RuntimeConfig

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
app.state.users = UserStore(settings.db_path.parent / "users.sqlite3", secret="qlab-dev-secret-change-me")
app.state.users.ensure("admin", "123456789")   # 默认账号，可在“策略-账号”里改
app.state.runtime = RuntimeConfig(settings.db_path.parent / "config.json", settings)
app.state.bot = BotManager()          # 交易机器人：freqtrade trade 子进程，策略可切换

# 老 freqtrade 配置里的模拟盘密钥同步进网页配置：前端看到的那份就是后端真正在用的那份
def _adopt_inherited_keys() -> None:
    fields = ("okx_api_key", "okx_api_secret", "okx_api_passphrase")
    if all(str(getattr(settings, k, "") or "").strip() for k in fields):
        return
    inherited = ft_live.inherited_keys()
    if not inherited:
        return
    for key, value in inherited.items():
        setattr(settings, key, value)
    app.state.runtime.save()
    log.info("已把 freqtrade 老配置里的模拟盘密钥同步进网页配置：%s", ", ".join(sorted(inherited)))


_adopt_inherited_keys()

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
    """顶栏状态条：直接反映交易机器人（freqtrade 子进程）。"""
    bot = app.state.bot
    snap = bot.snapshot() if bot.running() else {}
    info = snap.get("info") or {}
    return {
        "running": bot.running(),
        "mode": info.get("mode") or ("okx_demo" if not settings.okx_demo else "okx_demo"),
        "strategy": info.get("strategy"),
        "equity": (snap.get("balance") or {}).get("balance"),
        "available": (snap.get("balance") or {}).get("available"),
        "open_positions": snap.get("open_trades") or [],
        "pairs": info.get("pairs") or [],
        "last_error": None,
        "last_cycle_ts": int(time.time() * 1000),
    }


# ---------- 策略 ----------
@app.get("/api/strategies")
def strategies(user: str = Depends(current_user)) -> dict:
    priv = ft_backend.list_strategies(PRIVATE_STRATEGY_DIR)
    mine = ft_backend.list_strategies(UPLOAD_DIR / user.replace("@", "_"))
    return {"active": (app.state.bot.info or {}).get("strategy"),
            "running": app.state.bot.running(),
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


STRATEGY_TEMPLATE = """# 新建策略：改参数和信号条件即可，回测和实盘用的是同一份代码
from pandas import DataFrame
from freqtrade.strategy import IStrategy, IntParameter, DecimalParameter
import talib.abstract as ta


class {cls}(IStrategy):
    INTERFACE_VERSION = 3
    timeframe = "5m"
    can_short = False

    # 进出场参数（页面上会在策略里直接读取，改这里就等于改策略）
    ema_fast = IntParameter(5, 60, default=20, space="buy")
    ema_slow = IntParameter(50, 400, default=200, space="buy")

    minimal_roi = {{"0": 0.04, "30": 0.02, "60": 0.01}}
    stoploss = -0.05
    trailing_stop = True
    trailing_stop_positive = 0.03
    trailing_stop_positive_offset = 0.04
    trailing_only_offset_is_reached = True
    process_only_new_candles = True
    startup_candle_count = 200

    def leverage(self, pair, current_time, current_rate, proposed_leverage,
                 max_leverage, entry_tag, side, **kwargs) -> float:
        return 5.0

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe["ema_fast"] = ta.EMA(dataframe, timeperiod=self.ema_fast.value)
        dataframe["ema_slow"] = ta.EMA(dataframe, timeperiod=self.ema_slow.value)
        dataframe["rsi"] = ta.RSI(dataframe, timeperiod=14)
        return dataframe

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe.loc[
            (dataframe["ema_fast"] > dataframe["ema_slow"])
            & (dataframe["close"] > dataframe["ema_fast"])
            & (dataframe["rsi"] < 70)
            & (dataframe["volume"] > 0),
            ["enter_long", "enter_tag"],
        ] = (1, "ema_cross")
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe.loc[
            (dataframe["ema_fast"] < dataframe["ema_slow"]) & (dataframe["volume"] > 0),
            ["exit_long", "exit_tag"],
        ] = (1, "ema_down")
        return dataframe
"""


class NewStrategyRequest(BaseModel):
    name: str
    scope: str = "mine"          # mine=我的策略；private=私有目录（仅 admin）
    template: str = "ema"        # ema | blank


@app.post("/api/strategies/new")
def create_strategy(body: NewStrategyRequest, user: str = Depends(current_user)) -> dict:
    """新建策略：生成一个能跑也能实盘的 freqtrade 策略骨架。"""
    name = body.name.strip()
    if not name.isidentifier() or len(name) > 48:
        raise HTTPException(status_code=400, detail="策略名只能字母数字下划线，且不能以数字开头")
    if body.scope == "private" and user != "admin":
        raise HTTPException(status_code=403, detail="私有目录仅管理员可写")
    dst_dir = PRIVATE_STRATEGY_DIR if body.scope == "private" else (UPLOAD_DIR / user.replace("@", "_"))
    dst_dir.mkdir(parents=True, exist_ok=True)
    path = dst_dir / f"{name}.py"
    if path.exists():
        raise HTTPException(status_code=409, detail=f"{name}.py 已存在")
    content = (STRATEGY_TEMPLATE.format(cls=name) if body.template == "ema"
               else STRATEGY_TEMPLATE.format(cls=name)
               .replace("# 新建策略：改参数和信号条件即可，回测和实盘用的是同一份代码",
                        "# 空策略骨架：先写 populate_entry_trend / populate_exit_trend"))
    path.write_text(content)
    log.info("用户 %s 新建策略 %s（scope=%s）", user, name, body.scope)
    return {"ok": True, "file": f"{name}.py", "name": name, "scope": body.scope,
            "dir": str(dst_dir), "content": content}


@app.delete("/api/strategies/{scope}/{name}")
def delete_strategy(scope: str, name: str, user: str = Depends(current_user)) -> dict:
    """删掉一个策略文件。正在实盘跑的、或者被上层策略 import 的不动。"""
    path = _strategy_path(scope, name, user)
    if not path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    cls = path.stem
    bot = app.state.bot
    if bot.running() and (bot.info or {}).get("strategy") == cls:
        raise HTTPException(status_code=409, detail="这个策略正在实盘运行，先停止机器人再删")
    path.unlink()
    cache = path.parent / "__pycache__"
    if cache.is_dir():
        for stale in cache.glob(f"{cls}.*.pyc"):
            try:
                stale.unlink()
            except OSError:
                pass
    log.info("用户 %s 删除策略 %s/%s", user, scope, name)
    return {"ok": True, "deleted": name, "scope": scope}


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


# ---------- 日志 ----------
@app.get("/api/logs")
def logs(limit: int = 200, user: str = Depends(current_user)) -> list[dict]:
    return list(ring.buffer)[-limit:]


# ---------- 回测 ----------
class BacktestRequest(BaseModel):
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
    # 风控：不传就取运行配置，保证回测与实盘是同一份止损/移动止盈
    stoploss: float | None = None
    trailing: bool | None = None
    trailing_start: float | None = None
    trailing_gap: float | None = None
    tp0: float | None = None
    tp30: float | None = None
    tp60: float | None = None
    stake_mode: str = "fixed"      # fixed 固定金额 / percent 按本金百分比
    stake_pct: float = 10.0
    include_funding: bool = False

    @field_validator("stake_mode")
    @classmethod
    def _mode_ok(cls, v: str) -> str:
        if v not in ("fixed", "percent"):
            raise ValueError("stake_mode 只能是 fixed 或 percent")
        return v

    @field_validator("stake_pct")
    @classmethod
    def _pct_ok(cls, v: float) -> float:
        if not (0 < v <= 100):
            raise ValueError("每笔百分比要在 0 到 100 之间")
        return v      # 资金费默认不算：翻页太慢，且本策略几乎不触发结算







# ---------- 配置（桥 / 机器人） ----------
SECRET_FIELDS = ("okx_api_key", "okx_api_secret", "okx_api_passphrase")


def _config_snapshot() -> dict:
    """网页配置快照；网页里没填密钥时，把实际生效那份（老 freqtrade 配置）的掩码也带上。"""
    snap = app.state.runtime.snapshot()
    if not any(snap.get(k) for k in SECRET_FIELDS):
        inherited = ft_live.inherited_keys()
        if inherited:
            for key, value in inherited.items():
                snap[key] = "******" + value[-4:]
                snap[f"{key}_set"] = True
            snap["keys_source"] = "freqtrade"
    return snap


@app.get("/api/config")
def read_config(user: str = Depends(current_user)) -> dict:
    return _config_snapshot()


@app.put("/api/config")
def write_config(body: dict, user: str = Depends(current_user)) -> dict:
    saved = app.state.runtime.update(body)
    log.info("运行配置更新 %s（操作人 %s）", list(saved.keys()), user)
    return _config_snapshot()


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


# ---------- 币池筛选（按流动性/盘口/可用性） ----------
class ScreenRequest(BaseModel):
    limit: int = 20
    min_turnover_usd: float = 10_000_000
    max_spread_bps: float = 5.0
    min_depth_usd: float = 20_000
    demo: bool = True
    require_local: bool = True
    min_local_days: int = 30


def _okx_get(path: str, params: dict | None, demo: bool) -> list[dict]:
    import httpx

    headers = {"x-simulated-trading": "1"} if demo else {}
    proxy = settings.okx_proxy or None
    for verify in (True, False):
        for _ in range(3):
            try:
                with httpx.Client(timeout=25, proxy=proxy, verify=verify, trust_env=False) as c:
                    d = c.get(settings.okx_base_url.rstrip("/") + path, params=params,
                              headers=headers).json()
                if d.get("code") == "0":
                    return d.get("data") or []
            except Exception:
                time.sleep(0.4)
    return []


@app.post("/api/pairs/screen")
def screen_pairs(req: ScreenRequest, user: str = Depends(current_user)) -> dict:
    """按 24h 成交额、价差、盘口深度、交易所可用性、本地数据覆盖筛一版币池。

    行情指标一律取实盘公共接口——模拟盘的盘口是仿真数据，深度价格都失真，
    但「能不能交易」要看模拟盘有没有这个合约，所以可用性用模拟盘合约表判断。
    """
    import concurrent.futures
    import pandas as pd

    limit = max(1, min(req.limit, 60))
    tickers = _okx_get("/api/v5/market/tickers", {"instType": "SWAP"}, False)
    live_inst = {i["instId"]: i for i in _okx_get("/api/v5/public/instruments", {"instType": "SWAP"}, False)}
    demo_inst = {i["instId"] for i in _okx_get("/api/v5/public/instruments", {"instType": "SWAP"}, True)} \
        if req.demo else set(live_inst)
    if not tickers:
        raise HTTPException(status_code=502, detail="拉不到 OKX 行情，检查代理")

    cands = []
    for t in tickers:
        inst = t.get("instId", "")
        if not inst.endswith("-USDT-SWAP"):
            continue
        base = inst.split("-")[0]
        try:
            last = float(t.get("last") or 0)
            turnover = float(t.get("volCcy24h") or 0) * last
        except Exception:
            continue
        cands.append({"pair": f"{base}/USDT:USDT", "inst": inst,
                      "turnover": turnover, "last": last})
    cands.sort(key=lambda x: -x["turnover"])
    cands = cands[:max(limit * 4, 80)]

    def probe(c: dict) -> dict | None:
        inst = c["inst"]
        meta = live_inst.get(inst) or {}
        ct_val = float(meta.get("ctVal") or 1)
        books = _okx_get("/api/v5/market/books", {"instId": inst, "sz": 5}, False)
        if not books:
            return None
        b = books[0]
        try:
            bid = float(b["bids"][0][0]); ask = float(b["asks"][0][0])
            mid = (bid + ask) / 2
            spread = (ask - bid) / mid * 1e4
            depth = sum(float(x[0]) * float(x[1]) * ct_val for x in b["bids"][:5]) + \
                    sum(float(x[0]) * float(x[1]) * ct_val for x in b["asks"][:5])
        except Exception:
            return None

        local_days = None
        if req.require_local:
            path = settings.data_dir / "futures" / (c["pair"].replace("/", "_").replace(":", "_")
                                                    + "-5m-futures.feather")
            if not path.exists():
                local_days = 0
            else:
                try:
                    df = pd.read_feather(path, columns=["date"])
                    local_days = int((pd.to_datetime(df["date"].iloc[-1], utc=True)
                                      - pd.to_datetime(df["date"].iloc[0], utc=True)).days)
                except Exception:
                    local_days = 0

        reasons = []
        if c["turnover"] < req.min_turnover_usd:
            reasons.append("成交额不足")
        if spread > req.max_spread_bps:
            reasons.append("价差过宽")
        if depth < req.min_depth_usd:
            reasons.append("深度不足")
        if req.require_local and (local_days or 0) < req.min_local_days:
            reasons.append("本地数据不足")
        if c["inst"] not in demo_inst:
            reasons.append("模拟盘没有该合约")

        return {"pair": c["pair"], "turnover_usd": round(c["turnover"], 0),
                "spread_bps": round(spread, 2), "depth_usd": round(depth, 0),
                "local_days": local_days, "ok": not reasons, "reasons": reasons}

    screen = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for item in pool.map(probe, cands):
            if item:
                screen.append(item)

    passed = [x for x in screen if x["ok"]][:limit]
    rejected = [x for x in screen if not x["ok"]]
    log.info("币池筛选：候选 %s 通过 %s（limit=%s demo=%s）", len(screen), len(passed), limit, req.demo)
    return {"pairs": [x["pair"] for x in passed], "items": passed,
            "rejected": rejected[:40], "total_candidates": len(screen),
            "params": req.model_dump()}


# ---------- 行情 ----------
@app.get("/api/candles")
def candles(pair: str = "BTC/USDT:USDT", limit: int = 300, source: str = "live",
            bar: str = "5m", user: str = Depends(current_user)) -> dict:
    """source=live 直连 OKX（默认），source=local 读本地数据集；bar 支持 5m/15m/1h/4h/1d。"""
    if source == "live":
        try:
            return live_candles(pair, limit=limit, bar=bar, proxy=settings.okx_proxy)
        except Exception as exc:  # 网络异常时回落到本地，前端能看到 stale 标记
            log.warning("实时行情失败，回落本地：%s", exc)
            local = _local_candles(pair, limit, bar)
            local["source"] = "local-fallback"
            local["warning"] = str(exc)[:120]
            return local
    return _local_candles(pair, limit, bar)


def _local_candles(pair: str, limit: int, bar: str = "5m") -> dict:
    df = load_local(pair, settings.data_dir)
    if df is None:
        raise HTTPException(status_code=404, detail="本地没有该交易对的数据")
    rule = {"5m": None, "15m": "15min", "1h": "1h", "4h": "4h", "1d": "1D"}.get(bar)
    if rule:
        try:
            g = df.set_index("date").resample(rule).agg(
                {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
            df = g.reset_index()
        except Exception:
            pass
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
DL_STATE = Path(__file__).resolve().parent.parent / "runtime" / "download_jobs.json"


def _dl_save() -> None:
    """任务状态写盘：后端重启不该让页面上的进度凭空消失。"""
    try:
        DL_STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = DL_STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(sorted(DL_JOBS.values(), key=lambda j: j.get("created", 0),
                                         reverse=True)[:20], ensure_ascii=False))
        tmp.replace(DL_STATE)
    except Exception:                                  # noqa: BLE001
        pass


def _dl_load() -> None:
    try:
        for job in json.loads(DL_STATE.read_text()):
            if job.get("status") in ("running", "queued"):
                job["status"] = "interrupted"
                job["progress"] = "任务被后端重启打断，重新提交即可续跑（已下载的数据不会丢）"
            DL_JOBS[job["id"]] = job
    except FileNotFoundError:
        pass
    except Exception:                                  # noqa: BLE001
        log.warning("读取补数据任务状态失败", exc_info=True)


_dl_load()


def _run_download(job_id: str, req: DownloadRequest, user: str) -> None:
    import pandas as pd

    job = DL_JOBS[job_id]
    job["status"] = "running"
    s_ms = int(pd.Timestamp(req.start, tz="UTC").timestamp() * 1000)
    e_ms = int(pd.Timestamp(req.end, tz="UTC").timestamp() * 1000)
    step = BAR_MS.get(req.bar, 300_000)
    job["expected_per_pair"] = max(0, (e_ms - s_ms) // step)
    try:
        # 手输的 OKB/USDT 一律按永续处理，别写到现货目录去
        req.pairs = [normalize_pair(p) for p in req.pairs]
        for i, pair in enumerate(req.pairs, 1):
            # 这一对到底要补多少根：先扫本地缺口，界面上的进度才有意义
            try:
                existing, _ = load_existing(settings.data_dir, pair, req.bar)
                gaps_now = find_gaps(existing, s_ms, e_ms, step)
                need = sum((b - a) // step for a, b in gaps_now) if existing is not None else job["expected_per_pair"]
            except Exception:
                need = job["expected_per_pair"]
            job.update({"done_pairs": i - 1, "current": pair, "current_need": int(need),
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
            _dl_save()
        job.update({"status": "done", "finished": time.time(), "progress": ""})
        _dl_save()
        log.info("补数据任务 %s 完成，共新增 %s 根", job_id, job["added"])
    except Exception as exc:  # noqa: BLE001
        job.update({"status": "error", "error": str(exc)[:300], "finished": time.time()})
        _dl_save()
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
        _dl_save()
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
    # 风控：不传就落到运行配置里的值，网页上看到的和实际执行的始终是同一份
    stoploss: float | None = None
    trailing: bool | None = None
    trailing_start: float | None = None
    trailing_gap: float | None = None
    tp0: float | None = None
    tp30: float | None = None
    tp60: float | None = None
    stake_mode: str = "fixed"      # fixed 固定金额 / percent 按本金百分比
    stake_pct: float = 10.0
    force_entry: bool = False


def _bot_strategy_dir(scope: str, user: str) -> Path:
    if scope == "private":
        return PRIVATE_STRATEGY_DIR
    if scope == "mine":
        return UPLOAD_DIR / user.replace("@", "_")
    raise HTTPException(status_code=400, detail="scope 只能是 private 或 mine")


# ---------- 钉钉告警面板 ----------
def _alert_service_state() -> str:
    try:
        out = subprocess.run(["systemctl", "show", "qlab-alert", "-p", "ActiveState", "--value"],
                             capture_output=True, text=True, timeout=8).stdout.strip()
        return out or "unknown"
    except Exception:                                  # noqa: BLE001
        return "unknown"


@app.get("/api/alert")
def alert_status(user: str = Depends(current_user)) -> dict:
    """面板用的告警配置与状态：和设置页读写的是同一份运行配置。"""
    snap = app.state.runtime.snapshot()
    state_path = settings.db_path.parent / "alert_state.json"
    st = {}
    try:
        st = json.loads(state_path.read_text())
    except Exception:                                  # noqa: BLE001
        pass
    return {
        "service": _alert_service_state(),
        "config": {k: snap.get(k) for k in (
            "alert_enabled", "alert_to", "alert_user_id", "alert_robot_code",
            "alert_card_group", "alert_digest_min", "alert_zero_hours", "alert_text_digest")},
        "card_biz_id": st.get("card_biz_id"),
        "last_signal": st.get("last_signal"),
        "last_digest_slot": st.get("last_digest_slot"),
        "sent": st.get("sent") or {},
    }


@app.post("/api/alert/test")
def alert_test(user: str = Depends(current_user)) -> dict:
    """立刻推一条测试消息，验证群/机器人配置是否可用。"""
    import qlab.alerts as alerts
    alerts.reload_config()
    ok = alerts.push("【QuantLab】测试消息：面板通道正常。")
    return {"ok": ok, "to": alerts.ALERT_TO, "group": alerts.CARD_GROUP,
            "error": "" if ok else getattr(alerts, "LAST_ERROR", "")}


@app.post("/api/alert/refresh")
def alert_refresh(user: str = Depends(current_user)) -> dict:
    """立即重建面板卡片（换了群或卡片失效时用）。"""
    import qlab.alerts as alerts
    alerts.reload_config()
    state_path = settings.db_path.parent / "alert_state.json"
    st = {}
    try:
        st = json.loads(state_path.read_text())
    except Exception:                                  # noqa: BLE001
        pass
    st.pop("card_biz_id", None)
    st["last_digest_slot"] = 0
    state_path.write_text(json.dumps(st, ensure_ascii=False))
    log.info("面板卡片已请求重建（操作人 %s）", user)
    return {"ok": True}


@app.get("/api/bot")
def bot_status(user: str = Depends(current_user)) -> dict:
    return app.state.bot.snapshot()


@app.get("/api/bot/ws")
def bot_ws_status(user: str = Depends(current_user)) -> dict:
    """WebSocket 哨兵状态：秒级落盘进度、收盘延迟分位、补洞计数。"""
    path = Path(__file__).resolve().parent.parent / "runtime" / "ws_state.json"
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {"connected": False, "pairs": {}, "updated": None,
                "note": "哨兵还没写过状态（qlab-ws 没启动或刚起来）"}
    except Exception as exc:                        # noqa: BLE001
        return {"connected": False, "pairs": {}, "updated": None, "note": f"读取失败：{exc}"}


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


@app.get("/api/bot/log")
def bot_log(page: int = 0, size: int = 200, user: str = Depends(current_user)) -> dict:
    """机器人日志分页：page=0 最新一页，size 上限 1000。"""
    return app.state.bot.log_page(page=max(0, page), size=max(20, min(size, 1000)))


@app.get("/api/bot/events")
def bot_events(page: int = 0, size: int = 10, user: str = Depends(current_user)) -> dict:
    """交易流水分页（只含开仓/平仓），默认每页 10 条。"""
    return app.state.bot.events_page(page=max(0, page), size=max(5, min(size, 100)))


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
        risk = {
            "stoploss": req.stoploss if req.stoploss is not None else settings.stoploss,
            "trailing": req.trailing if req.trailing is not None else True,
            "trailing_start": (req.trailing_start if req.trailing_start is not None
                               else settings.trailing_start),
            "trailing_gap": (req.trailing_gap if req.trailing_gap is not None
                             else settings.trailing_gap),
            "tp0": req.tp0 if req.tp0 is not None else settings.take_profit_0,
            "tp30": req.tp30 if req.tp30 is not None else settings.take_profit_30,
            "tp60": req.tp60 if req.tp60 is not None else settings.take_profit_60,
        }
        app.state.runtime.update(risk)      # 记住这次用的值，下次打开页面显示的就是它
        info = app.state.bot.start(strategy=req.strategy,
                                   strategy_path=_bot_strategy_dir(req.scope, user),
                                   pairs=pairs, stake=req.stake, max_open=req.max_open,
                                   dry_run=req.dry_run, keys=keys,
                                   stake_mode=req.stake_mode, stake_pct=req.stake_pct,
                                   force_entry=req.force_entry, **risk)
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
JOB_LOCK = threading.Lock()          # 兼容旧代码，实际调度用下面这条队列
QUEUE: list[dict] = []
QUEUE_LOCK = threading.Lock()
WORKER = {"thread": None}


def _ensure_worker() -> None:
    with QUEUE_LOCK:
        t = WORKER.get("thread")
        if t is not None and t.is_alive():
            return
        t = threading.Thread(target=_queue_worker, name="backtest-worker", daemon=True)
        WORKER["thread"] = t
        t.start()


def _queue_worker() -> None:
    """串行执行回测：一次只跑一个，后来的排队，不再直接拒绝。"""
    while True:
        with QUEUE_LOCK:
            if not QUEUE:
                WORKER["thread"] = None
                return
            item = QUEUE.pop(0)
            waiting = len(QUEUE)
        job = JOBS.get(item["id"])
        if not job or job.get("status") == "canceled":
            continue
        for other in JOBS.values():                     # 更新排队位次
            if other.get("status") == "queued":
                other["queue_ahead"] = max(0, (other.get("queue_ahead") or 1) - 1)
        _run_job(item["id"], item["req"], item["user"])

HISTORY_DIR = settings.db_path.parent / "backtest_history"
HISTORY_DIR.mkdir(parents=True, exist_ok=True)
HISTORY_INDEX = HISTORY_DIR / "index.json"


def _history_load() -> list[dict]:
    try:
        return json.loads(HISTORY_INDEX.read_text())
    except Exception:
        return []


def _history_save(items: list[dict]) -> None:
    HISTORY_INDEX.write_text(json.dumps(items[:200], ensure_ascii=False, indent=1))


def _history_add(job: dict, status: str) -> None:
    """回测结束（完成/失败/取消）写一条历史，结果明细单独存 json。"""
    req = job.get("request") or {}
    entry = {
        "id": job["id"],
        "status": status,
        "strategy": req.get("strategy"),
        "scope": req.get("scope"),
        "pairs": req.get("pairs") or ([req.get("pair")] if req.get("pair") else []),
        "start": req.get("start"),
        "end": req.get("end"),
        "wallet": req.get("wallet"),
        "stake": req.get("stake") or req.get("margin_per_trade"),
        "max_open": req.get("max_open"),
        "finished": job.get("finished") or time.time(),
        "summary": (job.get("result") or {}).get("summary"),
        "metrics": (job.get("result") or {}).get("metrics"),
        "error": job.get("error"),
    }
    result = job.get("result")
    if result:
        try:
            (HISTORY_DIR / f"{job['id']}.json").write_text(
                json.dumps(result, ensure_ascii=False))
        except Exception:
            pass
    items = [e for e in _history_load() if e["id"] != job["id"]]
    items.insert(0, entry)
    _history_save(items)


def _run_job(job_id: str, req: BacktestRequest, user: str) -> None:
    job0 = JOBS.get(job_id)
    if not job0 or job0.get("status") == "canceled":
        return
    control = ft_backend.BacktestControl()
    JOBS[job_id].update({"status": "running", "control": control, "paused": False,
                         "started": time.time()})
    try:
        result = _freqtrade_backtest(req, user, control=control,
                                     log_path=Path(JOBS[job_id].get("log_path") or ""),
                                     tag=job_id)
        JOBS[job_id].update({"status": "done", "result": result, "finished": time.time()})
        log.info("回测任务 %s 完成（%s 笔）", job_id, result["summary"]["trades"])
        _history_add(JOBS[job_id], "done")
    except ft_backend.BacktestCanceled:
        JOBS[job_id].update({"status": "canceled", "error": "已取消", "finished": time.time()})
        log.info("回测任务 %s 被取消", job_id)
        _history_add(JOBS[job_id], "canceled")
    except HTTPException as exc:
        JOBS[job_id].update({"status": "error", "error": str(exc.detail), "finished": time.time()})
        _history_add(JOBS[job_id], "error")
    except Exception as exc:  # noqa: BLE001
        JOBS[job_id].update({"status": "error", "error": str(exc)[:300], "finished": time.time()})
        log.exception("回测任务 %s 失败", job_id)
        _history_add(JOBS[job_id], "error")
    finally:
        JOBS[job_id]["control"] = None


@app.post("/api/backtest/jobs")
def create_job(req: BacktestRequest, user: str = Depends(current_user)) -> dict:
    # 先做和 freqtrade 一致的校验，别把英文报错甩给用户
    stake = float(req.stake or req.margin_per_trade or settings.margin_per_trade)
    wallet = float(req.wallet or settings.equity_usdt)
    usable = wallet * 0.99          # freqtrade 的 tradable_balance_ratio
    if stake > usable:
        raise HTTPException(
            status_code=400,
            detail=(f"每笔 {stake:g}U 超过可用本金 {usable:.0f}U"
                    f"（本金 {wallet:g}U 的 99%，剩下的留作手续费和浮亏缓冲）。"
                    f"把每笔调小到 {usable:.0f}U 以下，或者把本金加大"))
    job_id = uuid.uuid4().hex[:12]
    with QUEUE_LOCK:
        ahead = len(QUEUE) + (1 if any(j.get("status") == "running" for j in JOBS.values()) else 0)
        log_file = settings.db_path.parent / "backtest_logs" / f"{job_id}.log"
        JOBS[job_id] = {"id": job_id, "status": "queued", "owner": user, "created": time.time(),
                        "paused": False, "queue_ahead": ahead, "request": req.model_dump(),
                        "log_path": str(log_file)}
        QUEUE.append({"id": job_id, "req": req, "user": user})
    _ensure_worker()
    log.info("回测任务 %s 已提交（%s），前面还有 %s 个", job_id, req.strategy or req.pair, ahead)
    return {"job_id": job_id, "status": "queued", "queue_ahead": ahead}


@app.post("/api/backtest/jobs/{job_id}/pause")
def pause_job(job_id: str, user: str = Depends(current_user)) -> dict:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    ctl = job.get("control")
    ok = bool(ctl and ctl.pause())
    job["paused"] = ok
    log.info("回测任务 %s %s（操作人 %s）", job_id, "已暂停" if ok else "暂停失败", user)
    return {"paused": ok}


@app.post("/api/backtest/jobs/{job_id}/resume")
def resume_job(job_id: str, user: str = Depends(current_user)) -> dict:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    ctl = job.get("control")
    ok = bool(ctl and ctl.resume())
    job["paused"] = not ok and job.get("paused", False)
    log.info("回测任务 %s %s（操作人 %s）", job_id, "已继续" if ok else "继续失败", user)
    return {"paused": not ok and job.get("paused", False)}


@app.post("/api/backtest/jobs/{job_id}/cancel")
def cancel_job(job_id: str, user: str = Depends(current_user)) -> dict:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    ctl = job.get("control")
    if job.get("status") == "queued":
        with QUEUE_LOCK:
            QUEUE[:] = [q for q in QUEUE if q["id"] != job_id]
        job.update({"status": "canceled", "error": "已取消", "finished": time.time()})
        _history_add(job, "canceled")
        log.info("排队中的回测任务 %s 已取消（操作人 %s）", job_id, user)
        return {"canceled": True}
    if ctl:
        ctl.cancel = True
        if ctl.paused:
            ctl.resume()
        ctl.kill()
    else:
        job.update({"status": "canceled", "error": "已取消", "finished": time.time()})
        _history_add(job, "canceled")
    log.info("回测任务 %s 取消（操作人 %s）", job_id, user)
    return {"canceled": True}


def _job_result(job_id: str) -> tuple[dict, dict]:
    """取出任务（内存里优先，其次历史文件），返回 (job, result)。"""
    job = JOBS.get(job_id)
    if job and job.get("result"):
        return job, job["result"]
    path = HISTORY_DIR / f"{job_id}.json"
    if path.exists():
        return job or {}, json.loads(path.read_text())
    raise HTTPException(status_code=404, detail="没有这次回测的结果")


@app.get("/api/backtest/jobs/{job_id}/trades.xlsx")
def export_trades(job_id: str, user: str = Depends(current_user)):
    """把这次回测的每笔成交导出 Excel（时间精确到秒、买卖、盈亏、收益率）。"""
    from fastapi.responses import Response

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    job, result = _job_result(job_id)
    req = (job.get("request") or {})
    stake = float(req.get("stake") or req.get("margin_per_trade") or 150.0)
    trades = result.get("trades") or []

    def ts(value) -> str:
        v = int(value or 0)
        if v <= 0:
            return ""
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v / 1000))

    wb = Workbook()
    ws = wb.active
    ws.title = "交易详情"
    ws.append([f"{result.get('strategy') or req.get('strategy') or ''} 回测成交明细"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([f"区间 {req.get('start') or ''} ~ {req.get('end') or ''}　本金 "
               f"{req.get('wallet') or ''}U　每笔 {stake:g}U　最多持仓 {req.get('max_open') or ''}　"
               f"共 {len(trades)} 笔"])
    ws.append([])
    header = ["开仓时间", "平仓时间", "交易对", "方向", "开仓价", "平仓价",
              "盈亏 U", "盈亏 %", "离场原因"]
    ws.append(header)
    for c in range(1, len(header) + 1):
        cell = ws.cell(ws.max_row, c)
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="EEF3FF")
        cell.alignment = Alignment(horizontal="center")
    for t in trades:
        pnl = float(t.get("pnl") or 0)
        ws.append([
            ts(t.get("entry_ts")), ts(t.get("exit_ts")),
            str(t.get("pair") or "").replace(":USDT", ""),
            "卖" if t.get("side") == "short" else "买",
            float(t.get("entry_price") or 0), float(t.get("exit_price") or 0),
            round(pnl, 2),
            round(pnl / stake * 100, 3) if stake else 0,
            t.get("reason") or "",
        ])
    for i, width in enumerate([20, 20, 12, 8, 12, 12, 10, 10, 16], start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A5"

    import io
    buf = io.BytesIO()
    wb.save(buf)
    name = f"{(result.get('strategy') or 'backtest')}_{job_id}_trades.xlsx"
    return Response(content=buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


class SelfCheckRequest(BaseModel):
    start: str = "2026-12-01"
    end: str = "2026-12-10"
    pairs: list[str] | None = None
    job_id: str | None = None          # 传了就直接用这个回测任务的成交，不重新跑


@app.post("/api/selfcheck")
def selfcheck(req: SelfCheckRequest, user: str = Depends(current_user)) -> dict:
    """信号对齐自检：回测开仓点 vs 实盘开仓点，逐条给出差异原因。"""
    from . import selfcheck as sc

    trades = None
    if req.job_id:
        job = JOBS.get(req.job_id)
        if job and job.get("status") == "done":
            trades = (job.get("result") or {}).get("trades")
        else:                                        # 内存任务被重启清掉了，退回历史文件
            hist = HISTORY_DIR / f"{req.job_id}.json"
            if hist.exists():
                trades = (json.loads(hist.read_text()) or {}).get("trades")
        if trades is None:
            raise HTTPException(status_code=404, detail="这个任务没有可对齐的成交明细")
    if trades is None:
        # 没指定就用最近一次完成的历史回测
        items = _history_load()
        for entry in items:
            if entry.get("status") != "done":
                continue
            hist = HISTORY_DIR / f"{entry['id']}.json"
            if hist.exists():
                trades = (json.loads(hist.read_text()) or {}).get("trades")
                if trades:
                    req.start = entry.get("start") or req.start
                    req.end = entry.get("end") or req.end
                    break
    if trades is None:
        raise HTTPException(status_code=400, detail="先用同一个币池跑一次回测，再来对齐")

    pairs = req.pairs or [t.get("pair") for t in trades]
    pairs = sorted({p for p in pairs if p})
    return sc.run(req.start, req.end, pairs, backtest_trades=trades)


@app.get("/api/backtest/history")
def backtest_history(user: str = Depends(current_user)) -> list[dict]:
    return _history_load()


class HistoryDeleteRequest(BaseModel):
    ids: list[str] = Field(default_factory=list)


@app.post("/api/backtest/history/delete")
def backtest_history_delete(req: HistoryDeleteRequest, user: str = Depends(current_user)) -> dict:
    """删除历史回测记录：明细 json + 索引条目一起删。ids 为空表示清空全部。"""
    entries = _history_load()
    targets = {i for i in req.ids if i}
    keep, removed = [], []
    for e in entries:
        eid = e.get("id")
        if not eid:
            continue
        if (not targets) or (eid in targets):
            path = HISTORY_DIR / f"{eid}.json"
            if path.exists():
                try:
                    path.unlink()
                except Exception:                 # noqa: BLE001
                    pass
            removed.append(eid)
        else:
            keep.append(e)
    _history_save(keep)
    return {"removed": len(removed), "ids": removed, "left": len(keep)}


@app.get("/api/backtest/history/{entry_id}")
def backtest_history_item(entry_id: str, user: str = Depends(current_user),
                          slim: bool = True) -> dict:
    """历史明细。默认 slim：去掉几十 KB 的日志，手机上打开快很多，日志单独取。"""
    if "/" in entry_id or ".." in entry_id:
        raise HTTPException(status_code=400, detail="非法 id")
    path = HISTORY_DIR / f"{entry_id}.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="没有这次回测的明细")
    data = json.loads(path.read_text())
    if slim and isinstance(data, dict):
        data.pop("log", None)
    return data


@app.get("/api/backtest/history/{entry_id}/log")
def backtest_history_log(entry_id: str, user: str = Depends(current_user)) -> dict:
    if "/" in entry_id or ".." in entry_id:
        raise HTTPException(status_code=400, detail="非法 id")
    path = HISTORY_DIR / f"{entry_id}.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="没有这次回测的明细")
    data = json.loads(path.read_text())
    return {"log": (data or {}).get("log") or ""}


@app.get("/api/backtest/jobs/{job_id}/log")
def backtest_job_log(job_id: str, user: str = Depends(current_user), tail: int = 200) -> dict:
    """回测实时日志与进度：直接 tail 进程 stdout，前端边跑边看。"""
    job = JOBS.get(job_id)
    if not job or job["owner"] != user:
        raise HTTPException(status_code=404, detail="任务不存在")
    path = Path(job.get("log_path") or "")
    text = ""
    if path and path.exists():
        try:
            with path.open("rb") as fh:
                fh.seek(0, 2)
                size = fh.tell()
                fh.seek(max(0, size - 200_000))
                text = fh.read().decode("utf-8", errors="replace")
        except Exception:
            text = ""

    # rich 的进度条用 \r 覆盖，取最后一段
    chunks = [c for c in text.replace("\r", "\n").splitlines() if c.strip()]
    progress = None
    for line in reversed(chunks[-400:]):
        m = re.search(r"(\d+)\s*/\s*(\d+)\s+(\d+)%", line)
        if m:
            done, total = int(m.group(1)), int(m.group(2))
            progress = {"done": done, "total": total,
                        "pct": round(done / total * 100, 1) if total else 0.0,
                        "line": line.strip()[-160:]}
            break
    batch = None
    for line in reversed(chunks[-400:]):
        m = re.search(r"分批回测 (\d+)/(\d+)", line)
        if m:
            batch = {"done": int(m.group(1)), "total": int(m.group(2))}
            break
    started = float(job.get("started") or job.get("created") or 0)
    elapsed = int(time.time() - started) if started else 0
    eta = None
    if progress and progress.get("pct") and elapsed:
        pct = progress["pct"] / 100
        if 0 < pct < 1:
            eta = int(elapsed / pct - elapsed)
    return {"job_id": job_id, "status": job.get("status"), "progress": progress,
            "batch": batch, "memory_pct": round(ft_backend.mem_used_pct(), 1),
            "elapsed_s": elapsed, "eta_s": eta, "lines": chunks[-tail:]}


@app.get("/api/backtest/jobs/{job_id}")
def get_job(job_id: str, user: str = Depends(current_user)) -> dict:
    job = JOBS.get(job_id)
    if not job or job["owner"] != user:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {k: v for k, v in job.items() if k != "control"}


@app.get("/api/backtest/jobs")
def list_jobs(user: str = Depends(current_user)) -> list[dict]:
    items = [{k: v for k, v in j.items() if k != "control"}
             for j in JOBS.values() if j["owner"] == user]
    return sorted(items, key=lambda j: j["created"], reverse=True)[:20]


def _freqtrade_backtest(req: BacktestRequest, user: str,
                        control: "ft_backend.BacktestControl | None" = None,
                        log_path: Path | None = None, tag: str = "") -> dict:
    if not req.strategy:
        raise HTTPException(status_code=400, detail="需要指定策略类名")
    strategy_dir = PRIVATE_STRATEGY_DIR if req.scope == "private" else (UPLOAD_DIR / user.replace("@", "_"))
    pairs = req.pairs or [req.pair]
    start = req.start or "2025-01-01"
    end = req.end or "2026-12-07"
    timerange = f"{start.replace('-', '')}-{end.replace('-', '')}"
    log.info("freqtrade 回测 %s %s %s~%s（操作人 %s）", req.strategy, len(pairs), start, end, user)
    try:
        risk = {
            "stoploss": req.stoploss if req.stoploss is not None else settings.stoploss,
            "trailing": req.trailing if req.trailing is not None else True,
            "trailing_start": (req.trailing_start if req.trailing_start is not None
                               else settings.trailing_start),
            "trailing_gap": (req.trailing_gap if req.trailing_gap is not None
                             else settings.trailing_gap),
            "tp0": req.tp0 if req.tp0 is not None else settings.take_profit_0,
            "tp30": req.tp30 if req.tp30 is not None else settings.take_profit_30,
            "tp60": req.tp60 if req.tp60 is not None else settings.take_profit_60,
        }
        result = ft_backend.run_backtest_batched(
            strategy=req.strategy,
            strategy_dir=strategy_dir,
            pairs=pairs,
            risk=risk,
            log_path=log_path, tag=tag,
            include_funding=bool(req.include_funding),
            timerange=timerange,
            stake=req.stake or req.margin_per_trade or settings.margin_per_trade,
            wallet=req.wallet or settings.equity_usdt,
            max_open=req.max_open or settings.max_open_trades,
            control=control,
            stake_mode=req.stake_mode, stake_pct=req.stake_pct,
        )
        # 把这次用的风控与持仓上限一起返回，收益概述里直接展示，不用再猜
        result["run_config"] = {
            "max_open": int(req.max_open or settings.max_open_trades),
            "max_concurrent": result.get("max_concurrent"),
            "stake_mode": req.stake_mode,
            "stake_pct": round(float(req.stake_pct), 2),
            "stoploss_pct": round(float(risk["stoploss"]) * 100, 2),
            "trailing": bool(risk["trailing"]),
            "trailing_start_pct": round(float(risk["trailing_start"]) * 100, 2),
            "trailing_gap_pct": round(float(risk["trailing_gap"]) * 100, 2),
            "tp0_pct": round(float(risk["tp0"]) * 100, 2),
            "tp30_pct": round(float(risk["tp30"]) * 100, 2),
            "tp60_pct": round(float(risk["tp60"]) * 100, 2),
        }
        return result
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ft_backend.BacktestCanceled:
        raise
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
                "status": status(None),   # 顶栏状态条：机器人快照
                "logs": list(ring.buffer)[-40:],
            })
            await asyncio.sleep(3)
    except WebSocketDisconnect:
        return


_dist = Path(__file__).resolve().parents[2] / "web" / "dist"
if _dist.exists():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="web")
