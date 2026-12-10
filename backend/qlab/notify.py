"""成交推送守护：每秒读一次 freqtrade 的成交，新开仓/新平仓立刻落事件并排队等推送。

为什么要单独一个进程：
- 网页的成交事件是靠前端每 5 秒轮询 /api/status 顺带写盘的，没人开着页面就不写；
- 微信侧没有主动通道（桥只能由 agent 调用），所以这里只负责把事件在 1 秒内发现并落到
  runtime/push_queue.jsonl，由定时任务取走发微信，发送时延取决于唤醒间隔。

事件同时写进 runtime/bot_events.jsonl（和网页共用一份流水），按 trade_id+状态去重。
"""
from __future__ import annotations

import base64
import json
import logging
import os
import time
import urllib.request
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent / "runtime"
EVENTS = RUNTIME / "bot_events.jsonl"
QUEUE = RUNTIME / "push_queue.jsonl"
STATE = RUNTIME / "notify_state.json"
HEART = RUNTIME / "notify_heartbeat"
API = os.environ.get("QLAB_FT_API", "http://127.0.0.1:8099")
USER = os.environ.get("QLAB_FT_USER", "qlab")
PASSWORD = os.environ.get("QLAB_FT_PASSWORD", "qlab-bot-local")
POLL = float(os.environ.get("QLAB_NOTIFY_POLL", "2"))

log = logging.getLogger("qlab.notify")
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

_AUTH = base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()


def api(path: str) -> list | dict | None:
    req = urllib.request.Request(f"{API}{path}", headers={"Authorization": f"Basic {_AUTH}"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.load(r)


def fmt_ts(value) -> str:
    if not value:
        return ""
    return str(value)[:19].replace("T", " ")


class Notifier:
    def __init__(self) -> None:
        self.seen: dict[str, str] = {}
        self.ready = False          # 首次同步期间不推送，避免把历史订单全推一遍
        self.pushed = 0
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(STATE.read_text())
            self.seen = data.get("seen", {})
            self.ready = True       # 有过状态文件说明已经初始化过
        except Exception:
            self.seen = {}
            self.ready = False

    def _save(self) -> None:
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"seen": self.seen, "pushed": self.pushed}, ensure_ascii=False))
        tmp.replace(STATE)

    def _write(self, ev: dict) -> None:
        line = json.dumps(ev, ensure_ascii=False)
        RUNTIME.mkdir(parents=True, exist_ok=True)
        with EVENTS.open("a") as fh:
            fh.write(line + "\n")
        with QUEUE.open("a") as fh:
            fh.write(line + "\n")

    def poll(self) -> None:
        # /trades 只返回已平仓的单子，持仓要从 /status 拿，两个都要看
        opened = api("/api/v1/status") or []
        closed = api("/api/v1/trades?limit=200")
        trades = []
        if isinstance(opened, list):
            trades += [dict(t, is_open=True) for t in opened]
        if isinstance(closed, dict):
            trades += closed.get("trades", [])
        for t in trades:
            tid = str(t.get("trade_id"))
            if not tid:
                continue
            state = "open" if t.get("is_open") else "close"
            if self.seen.get(tid) == state:
                continue
            opening = state == "open"
            ev = {
                "ts": fmt_ts(t.get("open_date") if opening else t.get("close_date")),
                "type": "open" if opening else "close",
                "state": state,
                "trade_id": tid,
                "pair": t.get("pair"),
                "price": t.get("open_rate") if opening else t.get("close_rate"),
                "amount": t.get("amount"),
                "stake": t.get("stake_amount"),
                "leverage": t.get("leverage"),
                "profit_abs": None if opening else round(float(t.get("profit_abs") or 0), 4),
                "profit_pct": None if opening else round(float(t.get("profit_ratio") or 0) * 100, 2),
                "reason": t.get("enter_tag") if opening else t.get("exit_reason"),
                "side": "short" if str(t.get("is_short")) in ("True", "true", "1") else "long",
                "detected": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            self.seen[tid] = state
            if self.ready:
                self._write(ev)
                self.pushed += 1
                log.info("新%s %s %s @ %s", "开仓" if opening else "平仓", ev["pair"],
                         ev["side"], ev["price"])
        if not self.ready:
            self.ready = True
            log.info("首次同步完成，已记录 %d 笔历史成交（不推送）", len(self.seen))
        self._save()

    def run(self) -> None:
        log.info("成交推送守护启动，轮询间隔 %.1f 秒", POLL)
        fails = 0
        while True:
            try:
                self.poll()
                HEART.write_text(str(int(time.time())))
                fails = 0
            except Exception as exc:                     # noqa: BLE001 - 机器人没起来不该退出
                fails = min(fails + 1, 5)
                log.warning("轮询失败：%s", exc)
            # 连续失败就退避：机器人没起来或接口卡住时，别每秒去敲一遍把连接池压死
            time.sleep(min(POLL * (2 ** fails), 30) if fails else POLL)


if __name__ == "__main__":
    Notifier().run()
