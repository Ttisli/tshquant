"""日志缓冲：内存环形队列 + 文件，供 Web 实时查看。"""
from __future__ import annotations

import logging
from collections import deque
from datetime import datetime, timezone


class RingBufferHandler(logging.Handler):
    def __init__(self, size: int = 800):
        super().__init__()
        self.buffer: deque[dict] = deque(maxlen=size)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.buffer.append({
                "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
            })
        except Exception:
            pass


ring = RingBufferHandler()


def setup_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.addHandler(sh)
    ring.setFormatter(fmt)
    root.addHandler(ring)
