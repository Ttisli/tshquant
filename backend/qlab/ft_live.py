"""交易机器人：把 freqtrade `trade` 当子进程跑起来，策略在网页上选。

- 用的就是回测那套策略类（FP_W3L5 或用户自己上传的），指标、止损、移动止盈全部一致，
  不会出现「回测一套、实盘另一套」。
- OKX 模拟盘：ccxt 头里带 x-simulated-trading，走本地代理。
- 状态、持仓、收益从 freqtrade 自己的 REST api_server 读，成交明细读它的 sqlite。
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import sys
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

FREQTRADE_BIN = os.environ.get("QLAB_FREQTRADE_BIN", "/usr/local/bin/freqtrade")
DATA_ROOT = Path(os.environ.get("QLAB_FT_DATA", "/root/quant/freqtrade/user_data/data/okx"))
PROXY = os.environ.get("QLAB_OKX_PROXY", "http://127.0.0.1:10808")
CONFIG_FALLBACK = Path("/root/quant/freqtrade/config_fut10_live.json")   # 老链路里的 OKX 模拟盘密钥

RUNTIME = Path(__file__).resolve().parent.parent / "runtime"
BACKEND_DIR = Path(__file__).resolve().parent.parent
GATEWAY = f"http://127.0.0.1:{os.environ.get('QLAB_OKX_GATEWAY_PORT', '8123')}"
BOT_UNIT = os.environ.get("QLAB_BOT_UNIT", "qlab-bot")   # 独立 systemd 单元，重启网页不牵连机器人
CONFIG_PATH = RUNTIME / "bot_config.json"
DB_PATH = RUNTIME / "bot_trades.sqlite"
LOG_PATH = RUNTIME / "bot.log"
EVENTS_PATH = RUNTIME / "bot_events.jsonl"      # 开仓/平仓流水，永久追加，不会被日志轮询冲掉
STOP_FLAG = RUNTIME / "bot_stopped.flag"        # 用户手动停止过：网页重启不再自动接管
DESIRED = RUNTIME / "bot_desired.json"          # 期望状态：running / stopped，供守护脚本判断
API_PORT = 8099
API_USER = "qlab"
API_PASSWORD = "qlab-bot-local"

log = logging.getLogger("qlab.bot")



def _systemd_available() -> bool:
    """能不能用 systemd-run 起独立单元：有 systemd-run 且 systemd 真的在跑。"""
    import shutil
    return bool(shutil.which("systemd-run")) and Path("/run/systemd/system").exists()


def _unit_pid() -> int | None:
    try:
        out = subprocess.run(["systemctl", "show", BOT_UNIT, "-p", "MainPID", "--value"],
                             capture_output=True, text=True, timeout=3).stdout.strip()
        return int(out) if out.isdigit() and int(out) > 0 else None
    except Exception:
        return None


def _unit_active() -> bool:
    try:
        r = subprocess.run(["systemctl", "is-active", BOT_UNIT],
                           capture_output=True, text=True, timeout=3)
        return r.stdout.strip() == "active"
    except Exception:
        return False


def ensure_gateway() -> bool:
    """确保本地网关在跑（限流+重试+缓存），没跑就拉起来。返回是否可用。"""
    import urllib.request

    def healthy() -> bool:
        try:
            with urllib.request.urlopen(f"{GATEWAY}/healthz", timeout=2) as r:
                return r.status == 200
        except Exception:
            return False

    if healthy():
        return True
    try:
        subprocess.Popen([sys.executable, "-m", "qlab.okx_gateway"], cwd=str(BACKEND_DIR),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except Exception:
        return False
    for _ in range(20):                 # 最多等 6 秒
        time.sleep(0.3)
        if healthy():
            log.info("OKX 本地网关已就绪 %s", GATEWAY)
            return True
    return False


def available_pairs(demo: bool = True) -> set[str]:
    """查交易所当前能交易的永续合约，返回形如 BTC/USDT:USDT 的集合。"""
    import httpx

    headers = {"x-simulated-trading": "1"} if demo else {}
    for verify in (True, False):
        for attempt in range(3):
            try:
                with httpx.Client(timeout=20, proxy=PROXY or None, verify=verify,
                                  trust_env=False) as c:
                    r = c.get("https://www.okx.com/api/v5/public/instruments",
                              params={"instType": "SWAP"}, headers=headers)
                    data = r.json().get("data") or []
                out = set()
                for item in data:
                    inst = item.get("instId", "")
                    parts = inst.split("-")
                    if len(parts) == 3 and parts[1] == "USDT":
                        out.add(f"{parts[0]}/USDT:USDT")
                if out:
                    return out
            except Exception:
                time.sleep(0.4)
    return set()


def filter_pairs(pairs: list[str], demo: bool = True) -> tuple[list[str], list[str]]:
    """把交易所根本没有的合约剔掉，避免启动时刷一堆 Removing it from whitelist。"""
    live = available_pairs(demo)
    if not live:
        return pairs, []
    kept = [p for p in pairs if p in live]
    dropped = [p for p in pairs if p not in live]
    return kept or pairs, dropped


def _ccxt_conf() -> dict:
    conf: dict = {"timeout": 60000, "enableRateLimit": True,
                  "wsProxy": PROXY or None,
                  # demo 交易的密钥不能读 /asset/currencies，关掉这个一次性的币种表请求
                  "has": {"fetchCurrencies": False},
                  "options": {"fetchMarkets": {"types": ["spot", "swap"]}}}
    if GATEWAY_OK[0]:
        # 所有 OKX 请求先走本地网关：并发排队、抖动重试、行情短缓存
        conf["urls"] = {"api": {"rest": GATEWAY}}
    if PROXY:
        conf["httpsProxy"] = PROXY
    return conf


def load_keys(runtime_snapshot: dict | None = None) -> tuple[str, str, str]:
    """优先用网页里配置的 OKX 密钥，没有就沿用老 freqtrade 配置里的模拟盘密钥。"""
    snap = runtime_snapshot or {}
    key = str(snap.get("okx_api_key") or "").strip()
    secret = str(snap.get("okx_api_secret") or "").strip()
    pwd = str(snap.get("okx_api_passphrase") or "").strip()
    if any(v.startswith("******") for v in (key, secret, pwd)):   # 打码值不能用
        key = secret = pwd = ""
    if key and secret and pwd:
        return key, secret, pwd
    try:
        old = json.loads(CONFIG_FALLBACK.read_text())
        ex = old.get("exchange", {})
        if ex.get("key"):
            return ex["key"], ex["secret"], ex.get("password", "")
    except Exception:
        pass
    return "", "", ""


def inherited_keys() -> dict:
    """网页里还没填密钥时，机器人实际用的是老 freqtrade 配置里的模拟盘密钥。

    这种情况设置页原本一片空白，看着像没配。这里把那份密钥的掩码回给前端，
    让人知道「已经在用哪一把」，同时不改动任何真实值。
    """
    try:
        old = json.loads(CONFIG_FALLBACK.read_text())
        ex = old.get("exchange") or {}
        out = {}
        if ex.get("key"):
            out["okx_api_key"] = str(ex["key"])
        if ex.get("secret"):
            out["okx_api_secret"] = str(ex["secret"])
        if ex.get("password"):
            out["okx_api_passphrase"] = str(ex["password"])
        return out
    except Exception:
        return {}


def write_config(*, pairs: list[str], stake: float, max_open: int, dry_run: bool,
                 keys: tuple[str, str, str], timeframe: str = "5m",
                 stake_mode: str = "fixed", stake_pct: float = 10.0,
                 stoploss: float = 0.05, trailing: bool = True,
                 trailing_start: float = 0.04, trailing_gap: float = 0.03,
                 tp0: float = 0.04, tp30: float = 0.02, tp60: float = 0.01) -> Path:
    """把网页上的风控参数写进 freqtrade 配置。

    freqtrade 里同名的配置项会盖掉策略属性，所以网页填的就是实际执行的：
    止损百分比、移动止盈开关与两档阈值，以及「止损单挂到交易所」。
    """
    key, secret, pwd = keys
    conf = {
        "max_open_trades": max_open,
        "stake_currency": "USDT",
        # 固定金额就写数字；按本金百分比就走 unlimited + 可交易比例，
        # 这样每次都用当时余额算仓位，赚了会自动放大、亏了自动缩小
        "stake_amount": "unlimited" if stake_mode == "percent" else stake,
        "tradable_balance_ratio": (
            min(0.99, max(0.01, stake_pct / 100 * max_open)) if stake_mode == "percent" else 0.99),
        "fiat_display_currency": "",   # 空着就不去连 coingecko（本机出网只有代理，会卡住）
        "dry_run": dry_run,
        "dry_run_wallet": 1000,
        "cancel_open_orders_on_exit": False,
        "trading_mode": "futures",
        "margin_mode": "isolated",
        "unfilledtimeout": {"entry": 10, "exit": 10, "unit": "minutes"},
        "entry_pricing": {"price_side": "other", "use_order_book": False},
        "exit_pricing": {"price_side": "other", "use_order_book": False},
        "exchange": {
            "name": "okx",
            "key": key,
            "secret": secret,
            "password": pwd,
            "ccxt_config": {**_ccxt_conf(), "headers": {"x-simulated-trading": "1"}} if not dry_run
            else _ccxt_conf(),
            "ccxt_async_config": {**_ccxt_conf(), "headers": {"x-simulated-trading": "1"}} if not dry_run
            else _ccxt_conf(),
            "enable_ws": False,       # 代理环境下 WS 直连会卡死在 SYN-SENT，只用 REST
            "pair_whitelist": pairs,
            "pair_blacklist": [],
        },
        "pairlists": [{"method": "StaticPairList"}],
        "telegram": {"enabled": False, "token": "", "chat_id": ""},
        "api_server": {
            "enabled": True,
            "listen_ip_address": "127.0.0.1",
            "listen_port": API_PORT,
            "verbosity": "error",
            "enable_openapi": False,
            "jwt_secret_key": "qlab-bot-jwt-secret-key-32-chars-xx",
            "ws_token": "qlab-bot-ws-token-32-chars-xxxxxx",
            "CORS_origins": [],
            "username": API_USER,
            "password": API_PASSWORD,
        },
        # ---- 风控：与网页一致，且止损单真正挂在交易所侧，进程挂了也保护 ----
        "stoploss": -abs(stoploss),
        # 止盈三档，和策略里的 minimal_roi 同结构：分钟数 → 需要的收益
        "minimal_roi": {"0": abs(tp0), "30": abs(tp30), "60": abs(tp60)},
        "trailing_stop": bool(trailing),
        "trailing_stop_positive": abs(trailing_gap),
        "trailing_stop_positive_offset": abs(trailing_start),
        "trailing_only_offset_is_reached": True,
        "order_types": {
            "entry": "market",
            "exit": "market",
            "stoploss": "market",
            "stoploss_on_exchange": True,
            # OKX 用 slTriggerPxType；last 与回测口径一致（回测按 K 线高低点触发）
            "stoploss_price_type": "last",
        },
        "stoploss_on_exchange_interval": 60,
        "stoploss_on_exchange_limit_ratio": 0.99,
        "bot_name": "qlab-bot",
        "initial_state": "running",
        "force_entry_enable": FORCE_ENTRY[0],
        "internals": {"process_throttle_secs": 2},   # 2 秒一跳：收盘后尽快抓新 K 线（拉取仍按 5m 缓存门控）
    }
    RUNTIME.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(conf, ensure_ascii=False, indent=1))
    return CONFIG_PATH


GATEWAY_OK = [False]
FORCE_ENTRY = [False]      # 只在联调时打开，用来现场验证挂单/止损


class BotManager:
    """单实例的 freqtrade 子进程管理器。"""

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.pid: int | None = None
        self.info: dict = {}
        self.lock = threading.Lock()
        self._token: str | None = None
        self._token_at: float = 0.0
        self._known: dict[str, dict] = {}       # trade_id -> 已记录的状态
        self._load_known()
        self._backfill_from_db()
        self._adopt()

    def _backfill_from_db(self) -> None:
        """把库里已有的历史成交补进流水，第一次启用时也能看到过去开平仓。"""
        if not DB_PATH.exists():
            return
        try:
            con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
            rows = con.execute(
                "select id, pair, is_open, open_date, close_date, open_rate, close_rate, amount, "
                "stake_amount, leverage, close_profit_abs, close_profit, exit_reason, enter_tag "
                "from trades order by id").fetchall()
            con.close()
        except Exception:
            return
        for r in rows:
            tid = str(r[0])
            if tid in self._known:
                continue
            if r[2]:
                self._append_event({"ts": self._fmt_ts(r[3]), "type": "open", "state": "open",
                                    "trade_id": tid, "pair": r[1], "price": r[5], "amount": r[7],
                                    "stake": r[8], "leverage": r[9], "profit_abs": None,
                                    "profit_pct": None, "reason": r[13], "backfilled": True})
            else:
                self._append_event({"ts": self._fmt_ts(r[4]), "type": "close", "state": "close",
                                    "trade_id": tid, "pair": r[1], "price": r[6], "amount": r[7],
                                    "stake": r[8], "leverage": r[9],
                                    "profit_abs": round(float(r[10] or 0), 4),
                                    "profit_pct": round(float(r[11] or 0) * 100, 2),
                                    "reason": r[12], "backfilled": True})

    # ---------- 交易流水（永久） ----------
    def _load_known(self) -> None:
        try:
            for line in EVENTS_PATH.read_text(errors="replace").splitlines():
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                tid = ev.get("trade_id")
                if tid is not None:
                    self._known[str(tid)] = ev
        except FileNotFoundError:
            pass

    def _append_event(self, ev: dict) -> None:
        try:
            RUNTIME.mkdir(parents=True, exist_ok=True)
            with EVENTS_PATH.open("a") as fh:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
            if ev.get("trade_id") is not None:
                self._known[str(ev["trade_id"])] = ev
        except Exception:
            pass

    def _fmt_ts(self, value) -> str:
        if not value:
            return ""
        return str(value)[:19].replace("T", " ")

    def sync_events(self) -> None:
        """从 freqtrade 拉成交，新开仓/新平仓各记一条，写进 jsonl 永久保存。

        推送守护（qlab.notify）也在往同一个文件写，所以这里先按磁盘重新同步一次已见记录，
        否则两边会各写一条同样的成交。
        """
        self._load_known()
        data = self._api("/api/v1/trades?limit=500")
        if not data:
            return
        for t in data:
            tid = str(t.get("trade_id"))
            if not tid:
                continue
            opening = bool(t.get("is_open"))
            state = "open" if opening else "close"
            prev = self._known.get(tid)
            if prev is not None and prev.get("state") == state:
                continue
            if prev is None and not opening:
                # 机器人启动前就平掉的老单，只补一条平仓记录
                pass
            ev = {
                "ts": self._fmt_ts(t.get("open_date")) if state == "open" else self._fmt_ts(t.get("close_date")),
                "type": "open" if state == "open" else "close",
                "state": state,
                "trade_id": tid,
                "pair": t.get("pair"),
                "price": t.get("open_rate") if state == "open" else t.get("close_rate"),
                "amount": t.get("amount"),
                "stake": t.get("stake_amount"),
                "leverage": t.get("leverage"),
                "profit_abs": None if state == "open" else round(float(t.get("profit_abs") or 0), 4),
                "profit_pct": None if state == "open" else round(float(t.get("profit_ratio") or 0) * 100, 2),
                "reason": t.get("enter_tag") if state == "open" else t.get("exit_reason"),
            }
            self._append_event(ev)

    def events(self, limit: int = 300) -> list[dict]:
        if not EVENTS_PATH.exists():
            return []
        try:
            lines = EVENTS_PATH.read_text(errors="replace").splitlines()
        except Exception:
            return []
        out = []
        for line in lines[-limit:]:
            try:
                out.append(json.loads(line))
            except Exception:
                continue
        out.reverse()
        return out

    def _adopt(self) -> None:
        """网页服务重启后，把还在跑的 freqtrade 子进程接管回来。

        用户点过停止（有 STOP_FLAG）就不接管，避免「点了停止又被拉起来」。
        """
        if STOP_FLAG.exists():
            log.info("检测到手动停止标记，跳过接管")
            return
        try:
            for entry in Path("/proc").iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    cmd = (entry / "cmdline").read_bytes().decode(errors="replace")
                except Exception:
                    continue
                if ("freqtrade" not in cmd and "qlab.ft_runner" not in cmd) or str(CONFIG_PATH) not in cmd:
                    continue
                parts = cmd.split("\x00")
                strat = parts[parts.index("--strategy") + 1] if "--strategy" in parts else ""
                pairs, stake, max_open, dry = [], 150.0, 10, False
                risk, force_on = {}, False
                try:
                    conf = json.loads(CONFIG_PATH.read_text())
                    pairs = conf["exchange"]["pair_whitelist"]
                    stake = float(conf["stake_amount"])
                    max_open = int(conf["max_open_trades"])
                    dry = bool(conf["dry_run"])
                except Exception:
                    pass
                try:
                    # 接管时把实际生效的风控参数一并还原，页面显示的和进程里跑的是同一份
                    conf = json.loads(CONFIG_PATH.read_text())
                    risk = {"stoploss": abs(float(conf.get("stoploss", 0.05))),
                            "trailing": bool(conf.get("trailing_stop", True)),
                            "trailing_start": abs(float(conf.get("trailing_stop_positive_offset", 0.04))),
                            "trailing_gap": abs(float(conf.get("trailing_stop_positive", 0.03)))}
                    force_on = bool(conf.get("force_entry_enable", False))
                except Exception:
                    pass
                self.pid = int(entry.name)
                self.info = {"strategy": strat, "pairs": pairs, "stake": stake,
                             "max_open": max_open, "dry_run": dry, "adopted": True,
                             "mode": "dry_run" if dry else "okx_demo",
                             "risk": risk, "force_entry": force_on}
                log.info("接管已在运行的机器人 pid=%s 策略=%s", self.pid, strat)
                return
        except Exception:
            pass

    # ---------- 生命周期 ----------
    def start(self, *, strategy: str, strategy_path: Path, pairs: list[str], stake: float,
              max_open: int, dry_run: bool, keys: tuple[str, str, str],
              stake_mode: str = "fixed", stake_pct: float = 10.0,
              stoploss: float = 0.05, trailing: bool = True,
              trailing_start: float = 0.04, trailing_gap: float = 0.03,
              tp0: float = 0.04, tp30: float = 0.02, tp60: float = 0.01,
              force_entry: bool = False) -> dict:
        with self.lock:
            if self.proc and self.proc.poll() is None:
                raise RuntimeError("机器人已经在跑了，先停止")
            strategy_path = Path(strategy_path)
            if not (strategy_path / f"{strategy}.py").exists():
                raise FileNotFoundError(f"策略文件不存在：{strategy_path / (strategy + '.py')}")
            GATEWAY_OK[0] = ensure_gateway()
            pairs, dropped = filter_pairs(pairs, demo=not dry_run)
            if dropped:
                log.info("启动前剔除 %s 个交易所没有的合约：%s", len(dropped), ", ".join(dropped))
            if not GATEWAY_OK[0]:
                log.warning("本地网关没起来，退回直连 OKX（并发高时可能报 ExchangeNotAvailable）")
            FORCE_ENTRY[0] = bool(force_entry)
            risk = {"stoploss": abs(stoploss), "trailing": bool(trailing),
                    "trailing_start": abs(trailing_start), "trailing_gap": abs(trailing_gap),
                    "tp0": abs(tp0), "tp30": abs(tp30), "tp60": abs(tp60)}
            cfg = write_config(pairs=pairs, stake=stake, max_open=max_open,
                               dry_run=dry_run, keys=keys,
                               stake_mode=stake_mode, stake_pct=stake_pct, **risk)
            DB_PATH.parent.mkdir(parents=True, exist_ok=True)
            userdir = DATA_ROOT.parent.parent   # .../user_data
            # 走 qlab.ft_runner：命令行与 freqtrade 完全一致，只额外压掉杠杆档位的噪音日志
            cmd = [sys.executable, "-m", "qlab.ft_runner", "trade", "--config", str(cfg),
                   "--userdir", str(userdir),
                   "--strategy", strategy, "--strategy-path", str(strategy_path),
                   "--db-url", f"sqlite:///{DB_PATH}",
                   "--datadir", str(DATA_ROOT), "--logfile", str(LOG_PATH)]
            env = {**os.environ, "PYTHONUNBUFFERED": "1",
                   "PYTHONPATH": os.pathsep.join(filter(None, [str(BACKEND_DIR), os.environ.get("PYTHONPATH")]))}
            if PROXY:                     # 兜底：freqtrade 里有些直连 requests（如汇率）也走代理
                env.setdefault("HTTP_PROXY", PROXY)
                env.setdefault("HTTPS_PROXY", PROXY)
            # 不截断日志：freqtrade 用追加方式写，保留历史才能翻页
            if _systemd_available():
                # 交给 systemd-run 起一个独立单元：网页服务怎么重启都不影响它
                outlog = RUNTIME / "bot_stdout.log"
                launch = ["systemd-run", f"--unit={BOT_UNIT}", "--collect",
                          "--property=Restart=no",
                          f"--property=StandardOutput=append:{outlog}",
                          f"--property=StandardError=append:{outlog}",
                          f"--working-directory={BACKEND_DIR}"]
                launch.append(f"--setenv=PYTHONPATH={BACKEND_DIR}")
                for key in ("PATH", "HTTP_PROXY", "HTTPS_PROXY", "PYTHONUNBUFFERED"):
                    if env.get(key):
                        launch.append(f"--setenv={key}={env[key]}")
                subprocess.run(launch + cmd, check=True, capture_output=True, timeout=20)
                self.proc = None
                for _ in range(20):
                    self.pid = _unit_pid()
                    if self.pid:
                        break
                    time.sleep(0.2)
                log.info("机器人以独立单元 %s 启动 pid=%s（重启网页不影响）", BOT_UNIT, self.pid)
            else:
                out = open(RUNTIME / "bot_stdout.log", "ab", buffering=0)
                self.proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, env=env,
                                             start_new_session=True)
                self.pid = self.proc.pid
            self._token = None
            if STOP_FLAG.exists():        # 用户重新启动：撤销停止标记，允许后续接管
                STOP_FLAG.unlink()
            DESIRED.write_text(json.dumps({"state": "running", "strategy": strategy,
                                           "pairs": pairs, "stake": stake,
                                           "stake_mode": stake_mode, "stake_pct": stake_pct,
                                           "max_open": max_open, "dry_run": dry_run,
                                           "risk": risk},
                                          ensure_ascii=False, indent=1))
            self.info = {"strategy": strategy, "strategy_path": str(strategy_path),
                         "stake_mode": stake_mode, "stake_pct": stake_pct,
                         "pairs": pairs, "stake": stake, "max_open": max_open,
                         "dry_run": dry_run, "started": time.time(), "pid": self.pid,
                         "risk": risk, "force_entry": FORCE_ENTRY[0],
                         "dropped": dropped,
                         "config": str(cfg), "mode": "dry_run" if dry_run else "okx_demo"}
            log.info("机器人启动 %s（%s，%s 个币，每笔 %sU）pid=%s", strategy,
                     self.info["mode"], len(pairs), stake, self.pid)
            return self.info

    def _stop_unit(self) -> bool:
        """停 systemd 单元；不是单元起的就返回 False 走 pid 路径。"""
        if not _unit_active():
            return False
        try:
            subprocess.run(["systemctl", "stop", BOT_UNIT], capture_output=True, timeout=30)
            for _ in range(40):
                if not _unit_active():
                    break
                time.sleep(0.5)
            self.proc = None
            self.pid = None
            return True
        except Exception as exc:                      # noqa: BLE001
            log.warning("停止单元 %s 失败：%s", BOT_UNIT, exc)
            return False

    def stop(self) -> dict:
        with self.lock:
            if self._stop_unit():
                STOP_FLAG.parent.mkdir(parents=True, exist_ok=True)
                STOP_FLAG.write_text(time.strftime("%Y-%m-%d %H:%M:%S"))
                DESIRED.write_text(json.dumps({"state": "stopped"}, ensure_ascii=False))
                log.info("机器人已停止（系统单元 %s）", BOT_UNIT)
                return {"stopped": True, "unit": BOT_UNIT}
            if not self.running():
                self.proc = None
                self.pid = None
                STOP_FLAG.parent.mkdir(parents=True, exist_ok=True)
                STOP_FLAG.write_text(time.strftime("%Y-%m-%d %H:%M:%S"))
                DESIRED.write_text(json.dumps({"state": "stopped"}, ensure_ascii=False))
                return {"stopped": False, "reason": "没在跑"}
            if self.proc is None:
                import signal
                pid = self.pid
                os.kill(pid, signal.SIGTERM)
                for _ in range(50):
                    if not Path(f"/proc/{pid}").exists():
                        break
                    time.sleep(0.5)
                self.pid = None
                STOP_FLAG.parent.mkdir(parents=True, exist_ok=True)
                STOP_FLAG.write_text(time.strftime("%Y-%m-%d %H:%M:%S"))
                # 接管来的进程也要写期望状态，否则守护脚本会以为是意外退出，两分钟内又拉起来
                DESIRED.write_text(json.dumps({"state": "stopped"}, ensure_ascii=False))
                log.info("机器人已停止 pid=%s（接管进程）", pid)
                return {"stopped": True, "pid": pid}
            pid = self.proc.pid
            STOP_FLAG.parent.mkdir(parents=True, exist_ok=True)
            STOP_FLAG.write_text(time.strftime("%Y-%m-%d %H:%M:%S"))
            DESIRED.write_text(json.dumps({"state": "stopped"}, ensure_ascii=False))
            self.proc.terminate()
            try:
                self.proc.wait(timeout=25)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None
            log.info("机器人已停止 pid=%s", pid)
            return {"stopped": True, "pid": pid}

    def running(self) -> bool:
        if _unit_active():
            pid = _unit_pid()
            if pid:
                self.pid = pid
                self.proc = None
            return True
        if self.proc is not None:
            return self.proc.poll() is None
        if self.pid:
            if Path(f"/proc/{self.pid}").exists():
                return True
            self.pid = None                      # 进程已经没了，别拿旧 pid 卡住判断
        return self._probe_alive()

    def _probe_alive(self) -> bool:
        """进程不是自己启的也认：直接探 8099 的 REST 接口。"""
        import urllib.request
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{API_PORT}/api/v1/ping", timeout=1.5) as r:
                return r.status == 200
        except Exception:
            return False

    # ---------- 状态 ----------
    def _api(self, path: str, method: str = "GET", body: dict | None = None) -> dict | None:
        import httpx

        token = self._token
        if not token or time.time() - self._token_at > 1500:
            try:
                auth = base64.b64encode(f"{API_USER}:{API_PASSWORD}".encode()).decode()
                r = httpx.post(f"http://127.0.0.1:{API_PORT}/api/v1/token/login",
                               headers={"Authorization": f"Basic {auth}"}, timeout=8)
                token = r.json().get("access_token")
                self._token, self._token_at = token, time.time()
            except Exception:
                return None
        try:
            r = httpx.request(method, f"http://127.0.0.1:{API_PORT}{path}",
                              headers={"Authorization": f"Bearer {token}"},
                              json=body, timeout=10)
            if r.status_code == 401:
                self._token = None
                return None
            return r.json()
        except Exception:
            return None

    def open_trades(self) -> list[dict]:
        data = self._api("/api/v1/status")
        if not data:
            return []
        out = []
        for t in data:
            out.append({
                "pair": t.get("pair"), "amount": t.get("amount"),
                "open_rate": t.get("open_rate"), "current_rate": t.get("current_rate"),
                "profit_abs": round(float(t.get("profit_abs") or 0), 3),
                "profit_pct": round(float(t.get("profit_pct") or 0) * 100, 2),
                "open_date": t.get("open_date"), "stake": t.get("stake_amount"),
                "leverage": t.get("leverage"), "is_short": t.get("is_short"),
            })
        return out

    def profit(self) -> dict:
        data = self._api("/api/v1/profit")
        if not data:
            return {}
        return {
            "closed_trades": data.get("closed_trade_count"),
            "profit_closed_abs": round(float(data.get("profit_closed_coin") or 0), 2),
            "profit_closed_pct": round(float(data.get("profit_closed_percent") or 0), 2),
            "profit_all_abs": round(float(data.get("profit_all_coin") or 0), 2),
            "profit_all_pct": round(float(data.get("profit_all_percent") or 0), 2),
            "winrate": round(float(data.get("winrate") or 0) * 100, 1),
        }

    @staticmethod
    def gateway_ok() -> bool:
        """本地网关是否在跑（限流+重试层）。"""
        import urllib.request
        try:
            with urllib.request.urlopen(f"{GATEWAY}/healthz", timeout=1.5) as r:
                return r.status == 200
        except Exception:
            return False

    def whitelist(self) -> list[str]:
        """运行中实际生效的币种（模拟盘会把不支持的币剔掉）。"""
        data = self._api("/api/v1/whitelist")
        return list((data or {}).get("whitelist") or [])

    def balance(self) -> dict:
        data = self._api("/api/v1/balance")
        if not data:
            return {}
        total = float(data.get("total") or 0)
        stake = str(data.get("stake") or "USDT")
        free = 0.0
        for cur in data.get("currencies") or []:
            if cur.get("currency") == stake:
                free = float(cur.get("free") or 0)
                break
        return {"balance": round(total, 2), "available": round(free, 2),
                "stake": stake, "symbol": data.get("symbol"),
                "starting_capital": round(float(data.get("starting_capital") or 0), 2)}

    def closed_trades(self, limit: int = 30) -> list[dict]:
        if not DB_PATH.exists():
            return []
        try:
            con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
            rows = con.execute(
                "select pair, open_date, close_date, open_rate, close_rate, stake_amount, "
                "close_profit, close_profit_abs, exit_reason, leverage from trades "
                "where is_open=0 order by close_date desc limit ?", (limit,)).fetchall()
            con.close()
        except Exception:
            return []
        return [{"pair": r[0], "open_date": r[1], "close_date": r[2], "open_rate": r[3],
                 "close_rate": r[4], "stake": r[5], "profit_pct": round(float(r[6] or 0) * 100, 2),
                 "profit_abs": round(float(r[7] or 0), 3), "exit_reason": r[8], "leverage": r[9]}
                for r in rows]

    def log_page(self, page: int = 0, size: int = 200) -> dict:
        """按页读日志：page=0 是最新一页，往回翻 page 递增。"""
        if not LOG_PATH.exists():
            return {"lines": [], "total": 0, "page": 0, "size": size, "pages": 0}
        try:
            all_lines = LOG_PATH.read_text(errors="replace").splitlines()
        except Exception:
            return {"lines": [], "total": 0, "page": 0, "size": size, "pages": 0}
        total = len(all_lines)
        pages = max(1, (total + size - 1) // size)
        page = max(0, min(page, pages - 1))
        end = total - page * size
        start = max(0, end - size)
        chunk = all_lines[start:end] if end > 0 else []
        return {"lines": [self._clean(l) for l in chunk], "total": total,
                "page": page, "size": size, "pages": pages}

    def events_page(self, page: int = 0, size: int = 10) -> dict:
        rows = self.events(limit=10_000)          # 已按时间倒序
        total = len(rows)
        pages = max(1, (total + size - 1) // size)
        page = max(0, min(page, pages - 1))
        return {"items": rows[page * size:(page + 1) * size], "total": total,
                "page": page, "size": size, "pages": pages}

    @staticmethod
    def _clean(line: str) -> str:
        return re.sub(r"^\S+ - \S+ - \d+ - [\w.]+ - ", "", line)[:300]

    def log_tail(self, lines: int = 60) -> list[str]:
        if not LOG_PATH.exists():
            return []
        try:
            text = LOG_PATH.read_text(errors="replace").splitlines()
        except Exception:
            return []
        out = []
        for line in text[-lines:]:
            line = re.sub(r"^\S+ - \S+ - \d+ - [\w.]+ - ", "", line)
            out.append(line[:300])
        return out

    def _info_from_config(self) -> dict:
        try:
            conf = json.loads(CONFIG_PATH.read_text())
            return {"strategy": conf.get("bot_name") and self.info.get("strategy"),
                    "pairs": conf["exchange"]["pair_whitelist"],
                    "stake": float(conf["stake_amount"]),
                    "max_open": int(conf["max_open_trades"]),
                    "dry_run": bool(conf["dry_run"]),
                    "mode": "dry_run" if conf["dry_run"] else "okx_demo",
                    "adopted": True}
        except Exception:
            return {}

    def snapshot(self) -> dict:
        alive = self.running()
        if alive and not self.info:
            self.info = self._info_from_config()
            try:
                cfg = json.loads(CONFIG_PATH.read_text())
                self.info["strategy"] = self.info.get("strategy") or cfg.get("bot_name")
            except Exception:
                pass
        if alive:
            try:
                self.sync_events()
            except Exception:
                pass
        snap = {
            "running": alive,
            "info": self.info,
            "pid": self.pid,
            "whitelist": self.whitelist() if alive else [],
            "open_trades": self.open_trades() if alive else [],
            "profit": self.profit() if alive else {},
            "balance": self.balance() if alive else {},
            "closed": self.closed_trades(),
            "gateway": self.gateway_ok(),
            "events": self.events(300),
            "log": self.log_tail(200),
        }
        if not alive and self.info:
            snap["info"] = {**self.info, "stopped": True}
        return snap
