"""日志缓冲：内存环形队列 + 文件，供 Web 实时查看。"""
from __future__ import annotations

import logging
from collections import deque
from datetime import datetime, timezone


class RingBufferHandler(logging.Handler):
    def __init__(self, size: int = 800):
        super().__init__()
        self.buffer: deque[dict] = deque(maxlen=size)
        self._seq = 0

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._seq += 1
            self.buffer.append({
                "seq": self._seq,
                "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
            })
        except Exception:
            pass


ring = RingBufferHandler()


def setup_logging(level: int = logging.INFO) -> None:
    """幂等：重复调用不会重复挂 handler（否则每条日志会被记录多次）。"""
    root = logging.getLogger()
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    if not any(isinstance(h, RingBufferHandler) for h in root.handlers):
        ring.setFormatter(fmt)
        root.addHandler(ring)
    if not any(type(h) is logging.StreamHandler for h in root.handlers):
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)
