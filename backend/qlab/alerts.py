"""QuantLab 告警：把「机器人挂了 / 网关被拦 / 零信号」这类事推到钉钉。

为什么不用网页：网页要有人开着才看得见。这里做成独立服务（qlab-alert），
每 60 秒体检一次，问题出现就推一条；每 5 分钟把信号计算的结果也推一条，
这样不用盯着屏幕也知道这一刻有没有触发。

推送走本机已登录的 dws CLI（钉钉开放平台），不额外存任何 token。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("qlab.alert")

RUNTIME = Path(__file__).resolve().parent.parent / "runtime"
DESIRED = RUNTIME / "bot_desired.json"
BOT_CONFIG = RUNTIME / "bot_config.json"
WS_STATE = RUNTIME / "ws_state.json"
STATE = RUNTIME / "alert_state.json"
GATEWAY_LOG = Path("/root/quant/qlab_gateway.log")

CONFIG_FILE = RUNTIME / "config.json"
DWS = os.environ.get("QLAB_DWS_BIN") or shutil.which("dws") or \
    "/root/.nvm/versions/node/v24.23.0/bin/dws"
ALERT_TO = os.environ.get("QLAB_ALERT_TO", "刘立伟")
BOT_CODE = os.environ.get("QLAB_ALERT_ROBOT_CODE", "dinglhpmtzc8i8ocwc3n")
ALERT_USER_ID = os.environ.get("QLAB_ALERT_USER_ID", "275163176921191116")
CARD_GROUP = os.environ.get("QLAB_ALERT_CARD_GROUP", "cidnZKhl3E7xsygsHnAhfKZZQ==")
CARD_SURFACE = "qlab-live"
CARD_FILE = Path(__file__).resolve().parent / "templates" / "live_card.json"
DIGEST_MIN = int(os.environ.get("QLAB_ALERT_DIGEST_MIN", "5"))
ZERO_HOURS = float(os.environ.get("QLAB_ALERT_ZERO_HOURS", "24"))
TEXT_DIGEST = os.environ.get("QLAB_ALERT_TEXT_DIGEST", "0") == "1"
ENABLED = True
LAST_ERROR = ""


def reload_config() -> None:
    """网页「设置」里改的告警参数，这里每轮重新读一次，改完不用重启服务。"""
    global ALERT_TO, BOT_CODE, ALERT_USER_ID, CARD_GROUP, DIGEST_MIN, ZERO_HOURS, TEXT_DIGEST, ENABLED
    conf = _load(CONFIG_FILE, {}) or {}
    if not conf:
        return
    ENABLED = bool(conf.get("alert_enabled", True))
    ALERT_TO = str(conf.get("alert_to") or ALERT_TO)
    ALERT_USER_ID = str(conf.get("alert_user_id") or ALERT_USER_ID)
    BOT_CODE = str(conf.get("alert_robot_code") or BOT_CODE)
    CARD_GROUP = str(conf.get("alert_card_group") or CARD_GROUP)
    try:
        DIGEST_MIN = int(conf.get("alert_digest_min", DIGEST_MIN))
    except (TypeError, ValueError):
        pass
    try:
        ZERO_HOURS = float(conf.get("alert_zero_hours", ZERO_HOURS))
    except (TypeError, ValueError):
        pass
    TEXT_DIGEST = bool(conf.get("alert_text_digest", TEXT_DIGEST))


# 主循环走得快一点，才能逮到「收盘后 45 秒」那个窗口；体检本身按 60 秒做
CHECK_SECS = int(os.environ.get("QLAB_ALERT_CHECK_SECS", "15"))
REST = os.environ.get("QLAB_BOT_REST", "http://127.0.0.1:8099")
REST_AUTH = os.environ.get("QLAB_BOT_AUTH", "qlab:qlab-bot-local")

# 同一类告警的静默期（秒）：别刷屏，但也别一直沉默
COOLDOWN = {
    "bot_down": 15 * 60,
    "gateway_blocked": 30 * 60,
    "ws_stale": 30 * 60,
    "rest_down": 20 * 60,
    "bot_fetch": 20 * 60,
    "zero_signal": 12 * 3600,
    "signal": 0,
}


def _load(path: Path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def _state() -> dict:
    return _load(STATE, {})


def _save_state(st: dict) -> None:
    try:
        STATE.write_text(json.dumps(st, ensure_ascii=False))
    except Exception:
        pass


def _run_dws(args: list[str]) -> bool:
    # dws 要读 ~/.dws 的凭据；从 systemd 或网页进程调起来时 HOME 可能没设
    global LAST_ERROR
    env = {**os.environ,
           "HOME": os.environ.get("HOME") or "/root",
           # dws 是 node 脚本，PATH 里必须有 node 的目录，否则 /usr/bin/env node 找不到
           "PATH": ":".join(filter(None, [
               os.environ.get("PATH", ""),
               str(Path(DWS).parent),
               "/root/.nvm/versions/node/v24.23.0/bin",
               "/usr/local/bin", "/usr/bin", "/bin"]))}
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=60, env=env)
    except Exception as exc:                     # noqa: BLE001
        LAST_ERROR = f"{type(exc).__name__}: {exc}"
        log.warning("钉钉推送异常：%s", LAST_ERROR)
        return False
    out = ((proc.stdout or "") + " " + (proc.stderr or "")).replace("\n", " ")
    ok = '"success": true' in out or '"ok": true' in out
    if not ok:
        LAST_ERROR = f"rc={proc.returncode} {out[:300]}"
        log.warning("钉钉推送失败：%s", LAST_ERROR)
    return ok


def push(text: str) -> bool:
    """发一条钉钉消息。优先用应用机器人（独立身份），机器人不可用再退回我自己发。"""
    if BOT_CODE and ALERT_USER_ID:
        if _run_dws([DWS, "chat", "+messages-send", "--as", "bot", "--robot-code", BOT_CODE,
                     "--users", ALERT_USER_ID, "--text", text, "--yes", "--format", "json"]):
            return True
    return _run_dws([DWS, "chat", "+dm", "--to", ALERT_TO, "--content", text,
                     "--yes", "--format", "json"])


def _rest(path: str):
    import base64
    token = base64.b64encode(REST_AUTH.encode()).decode()
    req = urllib.request.Request(REST + path, headers={"Authorization": "Basic " + token})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def _pairs() -> list[str]:
    conf = _load(BOT_CONFIG, {})
    return (conf.get("exchange") or {}).get("pair_whitelist") or []


def signal_snapshot() -> dict:
    """当前这一刻的信号面貌：形态、有效、穿越、触发、持仓。"""
    pairs = _pairs()
    stat = {"ts": time.time(), "pairs": len(pairs), "bear": 0, "bull": 0, "valid": 0,
            "cross_up": 0, "cross_dn": 0, "fired": [], "under_up": 0, "ema_down": 0}
    for pair in pairs:
        try:
            # 指标要足够长的历史才算得出来（EMA200、枢轴都需要），给 400 根
            d = _rest(f"/api/v1/pair_candles?pair={pair}&timeframe=5m&limit=400")
        except Exception:
            continue
        cols = d.get("columns") or []
        rows = d.get("data") or []
        if len(rows) < 2:
            continue
        idx = {c: i for i, c in enumerate(cols)}
        cur, prev = rows[-1], rows[-2]
        g = lambda r, n: r[idx[n]] if n in idx and idx[n] < len(r) else None   # noqa: E731
        num = lambda v: float(v) if v not in (None, "") else None            # noqa: E731
        bear = int(g(cur, "bearish_hs_1h") or 0)
        bull = int(g(cur, "bullish_hs_1h") or 0)
        valid = int(g(cur, "pattern_valid") or 0)
        close, up, lo = num(g(cur, "close")), num(g(cur, "neckline_upper_1h")), num(g(cur, "neckline_lower_1h"))
        ema = num(g(cur, "ema200"))
        prev_up, prev_lo = num(g(prev, "neckline_upper_1h")), num(g(prev, "neckline_lower_1h"))
        prev_close = num(g(prev, "close"))
        stat["bear"] += bear
        stat["bull"] += bull
        stat["valid"] += 1 if (bear or bull) and valid else 0
        if bear and valid and close and up:
            if close < up:
                stat["under_up"] += 1
            if ema and close < ema:
                stat["ema_down"] += 1
        if bear and valid and up and prev_up and prev_close and close:
            if prev_close > prev_up and close <= up:
                stat["cross_dn"] += 1
        if bull and valid and lo and prev_lo and prev_close and close:
            if prev_close < prev_lo and close >= lo:
                stat["cross_up"] += 1
        if int(g(cur, "enter_long") or 0) or int(g(cur, "enter_short") or 0):
            side = "多" if int(g(cur, "enter_long") or 0) else "空"
            stat["fired"].append(f"{pair.split('/')[0]}{side}")
    return stat


def _open_count() -> int | None:
    try:
        return len(_rest("/api/v1/status") or [])
    except Exception:
        return None


def digest_text(s: dict) -> str:
    ts = datetime.fromtimestamp(s["ts"]).strftime("%H:%M")
    pos = _open_count()
    lines = [f"**{ts} 5m 收盘** · {s['pairs']} 个币"]
    lines.append(f"形态 顶 {s['bear']} / 底 {s['bull']}，有效 {s['valid']}")
    if s["fired"]:
        lines.append("**触发：" + "、".join(s["fired"]) + "**")
    else:
        lines.append(f"触发 无 · 已破上颈线 {s['under_up']} · EMA200 下方 {s['ema_down']}")
    if s["cross_dn"] or s["cross_up"]:
        lines.append(f"本根穿越 下破 {s['cross_dn']} / 上破 {s['cross_up']}")
    if pos is not None:
        lines.append(f"持仓 {pos} 笔")
    return "\n".join(lines)


def _card_create() -> str:
    """发一张新的实时面板卡，返回 bizId。"""
    try:
        msgs = json.loads(CARD_FILE.read_text())
        content = json.dumps([json.dumps(m, ensure_ascii=False) for m in msgs], ensure_ascii=False)
        proc = subprocess.run(
            [DWS, "chat", "message", "send-a2ui-card", "--conversation-id", CARD_GROUP,
             "--content", content, "--summary", "QuantLab 实时信号面板", "--yes", "--format", "json"],
            capture_output=True, text=True, timeout=90)
        out = (proc.stdout or "").strip()
        data = json.loads(out) if out.startswith("{") else {}
        biz = ((data.get("result") or {}).get("bizId")) if data else None
        if biz:
            log.info("实时面板已创建 bizId=%s", biz)
            return str(biz)
        log.warning("建卡失败：%s", out[:200].replace("\n", " "))
    except Exception as exc:                      # noqa: BLE001
        log.warning("建卡异常：%s", exc)
    return ""


def _card_update(biz: str, data: dict) -> bool:
    msg = {"version": "v1.0", "updateDataModel": {"surfaceId": CARD_SURFACE, "path": "/", "value": data}}
    content = json.dumps([json.dumps(msg, ensure_ascii=False)], ensure_ascii=False)
    # 卡片创建后是「生成中」，必须收尾一次才会渲染；之后每帧都带 FINISH 保持一致
    return _run_dws([DWS, "chat", "message", "update-a2ui-card", "--biz-id", biz,
                     "--content", content, "--flow-status", "FINISH", "--yes", "--format", "json"])


def card_upsert(st: dict, data: dict) -> None:
    biz = str(st.get("card_biz_id") or "")
    if biz and _card_update(biz, data):
        return
    biz = _card_create()
    if not biz:
        return
    st["card_biz_id"] = biz
    _card_update(biz, data)


def _bot_unit_active() -> bool:
    try:
        out = subprocess.run(["systemctl", "show", "qlab-bot", "-p", "ActiveState", "--value"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
        return out == "active"
    except Exception:
        return False


def _bot_fetch_failures(window_sec: int = 300) -> int:
    """最近 N 秒机器人日志里行情拉取失败的次数（RequestTimeout / ExchangeNotAvailable）。"""
    path = RUNTIME / "bot.log"
    if not path.exists():
        return 0
    cutoff = datetime.now() - timedelta(seconds=window_sec)
    n = 0
    try:
        with path.open(errors="ignore") as fh:
            for line in fh.readlines()[-4000:]:
                if "RequestTimeout" not in line and "ExchangeNotAvailable" not in line:
                    continue
                try:
                    stamp = datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    continue
                if stamp >= cutoff:
                    n += 1
    except Exception:
        return 0
    return n


def _gateway_blocks(window_sec: int = 300) -> int:
    """最近 N 秒网关被 Cloudflare / 上游挡掉的次数。"""
    if not GATEWAY_LOG.exists():
        return 0
    cutoff = datetime.now() - timedelta(seconds=window_sec)
    n = 0
    try:
        with GATEWAY_LOG.open(errors="ignore") as fh:
            for line in fh.readlines()[-4000:]:
                if "上游失败" not in line and " 401 " not in line and " 403 " not in line:
                    continue
                try:
                    stamp = datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    continue
                if stamp >= cutoff:
                    n += 1
    except Exception:
        return 0
    return n


def _streak(st: dict, kind: str, ok: bool) -> int:
    """连续成立次数：偶发抖动不该叫醒人，连续两轮才算真的。"""
    sk = st.setdefault("streak", {})
    sk[kind] = 0 if ok else int(sk.get(kind, 0)) + 1
    return sk[kind]


def health_checks(st: dict) -> list[tuple[str, str]]:
    """每一轮体检：返回要推的告警。每类要求连续两轮不健康才推，抖动不叫醒人。"""
    out: list[tuple[str, str]] = []
    now = time.time()
    desired = _load(DESIRED, {}).get("state")

    bot_ok = not (desired == "running") or _bot_unit_active()
    if _streak(st, "bot_down", bot_ok) >= 2:
        out.append(("bot_down", "⚠️ 机器人没在跑\n期望状态是运行，但 qlab-bot 单元不在；守护一分钟内会重拉，超过两分钟还没起来就要看一眼"))

    stalls = _bot_fetch_failures()
    if _streak(st, "bot_fetch", stalls < 5) >= 2:
        out.append(("bot_fetch", f"⚠️ 机器人行情拉取失败 {stalls} 次（5 分钟内）\n"
                                 f"这种时候会漏掉 5m 收盘那根的判定，可能少开仓；先看代理和网关"))

    blocks = _gateway_blocks()
    if _streak(st, "gateway_blocked", blocks < 10) >= 2:
        out.append(("gateway_blocked", f"⚠️ 网关被挡 {blocks} 次（5 分钟内）\n多半是代理出口 IP 被 OKX 前面的 Cloudflare 拦；换节点会自愈，持续十分钟以上我来换出口"))

    ws = _load(WS_STATE, {})
    age = now - Path(WS_STATE).stat().st_mtime if Path(WS_STATE).exists() else 1e9
    ws_ok = age <= 300 and bool(ws.get("connected"))
    if _streak(st, "ws_stale", ws_ok) >= 2:
        out.append(("ws_stale", f"⚠️ 行情哨兵异常\n状态文件 {int(age)} 秒没更新，connected={ws.get('connected')}，可能是 WebSocket 掉线且没重连"))

    reach_ok, err = True, ""
    try:
        _rest("/api/v1/status")
    except Exception as exc:                      # noqa: BLE001
        reach_ok, err = False, type(exc).__name__
    if _streak(st, "rest_down", reach_ok) >= 2:
        out.append(("rest_down", f"⚠️ 机器人接口不可达\n{err}，下单和持仓都读不到，先看 qlab-bot 是否活着"))

    last_signal = float(st.get("last_signal", 0) or 0)
    if last_signal and now - last_signal > ZERO_HOURS * 3600:
        hours = int((now - last_signal) / 3600)
        out.append(("zero_signal", f"ℹ️ 已经 {hours} 小时没有触发信号\n策略条件没变，是行情没给到；想更灵敏可以改参数，但今天验证过放松会亏，别急着动"))

    return out


def _gateway_alive() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8123/healthz", timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def _ws_line() -> str:
    ws = _load(WS_STATE, {})
    if not ws:
        return "哨兵 无状态文件"
    age = time.time() - Path(WS_STATE).stat().st_mtime if Path(WS_STATE).exists() else 1e9
    hist = ws.get("history") or []
    last = hist[-1] if hist else {}
    ts = datetime.fromtimestamp(last.get("ts", 0) / 1000).strftime("%H:%M") if last.get("ts") else "-"
    state = "在线" if ws.get("connected") else "断线"
    if age > 300:
        state += f"（状态 {int(age)}s 未更新）"
    if last:
        return (f"哨兵 {state} · {ts} 批 {last.get('n', 0)}/18 · "
                f"中位 {last.get('median_ms', 0)}ms · 重连 {ws.get('reconnects', 0)} 次")
    return f"哨兵 {state}"


def _bot_line() -> str:
    d = _load(DESIRED, {})
    desired = d.get("state", "")
    alive = _bot_unit_active()
    strat = str(d.get("strategy") or "")
    pos = _open_count()
    if alive:
        return f"机器人 运行中{(' · ' + strat) if strat else ''} · 持仓 {pos if pos is not None else '?'} 笔"
    if desired == "running":
        return "机器人 **未在运行**（期望运行，守护会被拉起）"
    return "机器人 已停止"


def _gateway_line() -> str:
    blocks = _gateway_blocks(300)
    alive = _gateway_alive()
    if not alive:
        return "网关 **不可达**"
    if blocks >= 10:
        return f"网关 被挡 {blocks} 次（5 分钟内，多为出口 IP 被 Cloudflare 拦）"
    return f"网关 正常 · 5 分钟被挡 {blocks} 次"


def _last_signal_text(st: dict) -> str:
    ts = float(st.get("last_signal", 0) or 0)
    if not ts:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


def _fmt_price(v: float) -> str:
    if v >= 1000:
        return f"{v:,.2f}"
    if v >= 1:
        return f"{v:.4f}".rstrip("0").rstrip(".")
    if v >= 0.01:
        return f"{v:.5f}".rstrip("0").rstrip(".")
    return f"{v:.8f}".rstrip("0").rstrip(".")


def _pattern_rows() -> list[dict]:
    """每个有形态的币：算清离触发还差多少（价格与百分比都给出）。"""
    rows: list[dict] = []
    for pair in _pairs():
        try:
            d = _rest(f"/api/v1/pair_candles?pair={pair}&timeframe=5m&limit=400")
        except Exception:
            continue
        cols = d.get("columns") or []
        data = d.get("data") or []
        if not data:
            continue
        idx = {c: i for i, c in enumerate(cols)}
        cur, prev = data[-1], data[-2]

        def g(r, n):
            v = r[idx[n]] if n in idx and idx[n] < len(r) else None
            return float(v) if v not in (None, "") else None

        bear, bull, valid = g(cur, "bearish_hs_1h"), g(cur, "bullish_hs_1h"), g(cur, "pattern_valid")
        if not (bear or bull) or not valid:
            continue
        close, ema = g(cur, "close"), g(cur, "ema200")
        up, lo = g(cur, "neckline_upper_1h"), g(cur, "neckline_lower_1h")
        if not close or not ema or not up or not lo:
            continue
        p_close, p_up, p_lo = g(prev, "close"), g(prev, "neckline_upper_1h"), g(prev, "neckline_lower_1h")
        side = "short" if bear else "long"

        if side == "short":
            # 空头：要跌破上沿（穿越）+ 收盘在均线下方 + 不能破下沿
            ema_gap = close - ema                 # >0 表示还需要往下走这么多
            ema_pct = ema_gap / close * 100
            if close >= up:
                cross_gap, need_side = close - up, "跌破上沿"
            else:
                cross_gap, need_side = up - close, "先回到上沿上方再跌破"
            room = close - lo                     # 距下沿还有多少缓冲
            scored = max(0.0, ema_pct) + cross_gap / close * 100
        else:
            ema_gap = ema - close                 # >0 表示还需要往上走
            ema_pct = ema_gap / close * 100
            if close <= lo:
                cross_gap, need_side = lo - close, "上破下沿"
            else:
                cross_gap, need_side = close - lo, "先回到下沿下方再上破"
            room = up - close
            scored = max(0.0, ema_pct) + cross_gap / close * 100

        rows.append({
            "pair": pair.split("/")[0], "side": side, "close": close,
            "ema_gap": ema_gap, "ema_pct": ema_pct,
            "cross_gap": cross_gap, "need": need_side, "room": room,
            "up": up, "lo": lo, "score": scored,
        })
    rows.sort(key=lambda r: r["score"])
    return rows


def _pattern_detail(limit: int = 3) -> list[str]:
    """最近的三条：写清差多少价格、差多少百分比、卡在哪一步。"""
    rows = _pattern_rows()
    out = []
    for r in rows[:limit]:
        tag = "空" if r["side"] == "short" else "多"
        already_ok = r["ema_gap"] <= 0 if r["side"] == "short" else r["ema_gap"] <= 0
        if r["side"] == "short":
            ema_txt = (f"需再跌 {_fmt_price(r['ema_gap'])}（{r['ema_pct']:.2f}%）到均线下方"
                       if not already_ok else
                       f"已在均线下方 {_fmt_price(-r['ema_gap'])}（{-r['ema_pct']:.2f}%）")
        else:
            ema_txt = (f"需再涨 {_fmt_price(r['ema_gap'])}（{r['ema_pct']:.2f}%）到均线上方"
                       if not already_ok else
                       f"已在均线上方 {_fmt_price(-r['ema_gap'])}（{-r['ema_pct']:.2f}%）")
        head = f"**{r['pair']}** {tag} 收 {_fmt_price(r['close'])} · {ema_txt}"
        detail = (f"　{r['need']} {_fmt_price(r['cross_gap'])}"
                  f"（{r['cross_gap'] / r['close'] * 100:.2f}%），"
                  f"距对侧颈线还有 {_fmt_price(abs(r['room']))}（{abs(r['room']) / r['close'] * 100:.2f}%）")
        out.append(head + "\n" + detail)
    if len(rows) > limit:
        rest = rows[limit:]
        nearest = rest[0]
        out.append(f"_另有 {len(rest)} 个形态，最近的是 {nearest['pair']}，"
                   f"还差 {nearest['score']:.2f}%_")
    return out


def _health_round(st: dict) -> None:
    for kind, text in health_checks(st):
        last = float((st.get("sent") or {}).get(kind, 0) or 0)
        if time.time() - last < COOLDOWN.get(kind, 600):
            continue
        if push(text):
            st.setdefault("sent", {})[kind] = time.time()
            log.info("已推送告警 %s", kind)


def _digest_round(st: dict) -> None:
    now = time.time()
    slot = int(now // (DIGEST_MIN * 60))
    if slot <= st["last_digest_slot"]:
        return
    if (now % (DIGEST_MIN * 60)) < 45:       # 收盘后留 45 秒给交易所确认
        return

    snap = signal_snapshot()
    if snap["fired"]:
        st["last_signal"] = snap["ts"]

    ts = datetime.fromtimestamp(snap["ts"], timezone(timedelta(hours=8))).strftime("%H:%M")
    pos = _open_count()

    lines = [
        f"**{ts} · {snap['pairs']} 个币 · 5m 收盘**",
        "",
        _bot_line(),
        _gateway_line(),
        _ws_line(),
        "",
        f"**信号** 顶 {snap['bear']} / 底 {snap['bull']} · 有效 {snap['valid']}",
        f"已破上颈线 {snap['under_up']} · EMA200 下方 {snap['ema_down']} · 持仓 {pos if pos is not None else '?'} 笔",
    ]
    if snap["fired"]:
        lines.append(f"**触发 {'、'.join(snap['fired'])}**")
    else:
        lines.append(f"触发 无 · 上次触发 {_last_signal_text(st)}")
    if snap["cross_dn"] or snap["cross_up"]:
        lines.append(f"本根穿越 下破 {snap['cross_dn']} / 上破 {snap['cross_up']}")
    detail = _pattern_detail()
    if detail:
        rows = _pattern_rows()
        if rows:
            near = rows[0]
            lines.append("")
            lines.append(f"**离触发最近：{near['pair']}（{'空' if near['side']=='short' else '多'}）"
                         f" 还差 {near['score']:.2f}%**")
        lines.append("**形态明细（差多少到触发）**")
        lines.extend(detail)
    else:
        lines.append("")
        lines.append("_当前没有形态，等 1 小时图出新枢轴_")

    card_upsert(st, {"title": "QuantLab · 实时信号", "body": "\n".join(lines),
                     "foot": f"最后更新 {ts} · 每 5 分钟原地刷新"})

    if TEXT_DIGEST:
        push(digest_text(snap))
    st["last_digest_slot"] = slot
    log.info("面板刷新 slot=%s 触发=%s", slot, snap["fired"])


def run() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    reload_config()
    log.info("告警服务启动：开关 %s，推送对象 %s，摘要 %s 分钟", ENABLED, ALERT_TO, DIGEST_MIN)
    st = _state()
    st.setdefault("last_signal", 0)
    st.setdefault("last_digest_slot", 0)
    st.setdefault("sent", {})
    next_health = 0.0
    while True:
        try:
            reload_config()
            if not ENABLED:
                time.sleep(CHECK_SECS)
                continue
            if time.time() >= next_health:
                next_health = time.time() + 60
                _health_round(st)
            if DIGEST_MIN > 0:
                _digest_round(st)
            _save_state(st)
        except Exception:                              # noqa: BLE001
            log.exception("告警循环出错")
        time.sleep(CHECK_SECS)


if __name__ == "__main__":
    run()
