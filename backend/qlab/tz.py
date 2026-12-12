"""统一时区：对外展示一律北京时间（UTC+8）。

freqtrade 的成交时间、K 线时间都是 UTC，直接丢给前端会被浏览器按本地时区再转一次，
加上我们自己拼的字符串，很容易出现「同一笔交易在两个页面对不上」。
这里只做一件事：把 UTC 时间转成北京时间字符串，输出统一用 +08:00 口径。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

BJ = timezone(timedelta(hours=8), "Asia/Shanghai")


def local(ts: int | float | None) -> str:
    """毫秒或秒时间戳 → 'YYYY-MM-DD HH:MM:SS'（北京时间）。"""
    if ts is None:
        return ""
    v = float(ts)
    if v > 1e11:            # 毫秒
        v /= 1000.0
    return datetime.fromtimestamp(v, BJ).strftime("%Y-%m-%d %H:%M:%S")


def local_min(ts: int | float | None) -> str:
    s = local(ts)
    return s[:16] if s else ""


def from_utc_str(s: str | None) -> str:
    """把 freqtrade 的 UTC 字符串（可带 +00:00）转成北京时间字符串。"""
    if not s:
        return ""
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return str(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BJ).strftime("%Y-%m-%d %H:%M:%S")
