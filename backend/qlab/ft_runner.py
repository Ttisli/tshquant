"""freqtrade 启动包装：原样转发命令行，只压掉一条纯噪音日志。

freqtrade 每小时刷新一次 markets，对白名单之外的三百多个合约逐个尝试转换杠杆档位，
失败就刷一行 `Could not convert leverage tiers for XXX, skipping`。这些合约我们从来
不下单，白名单那 18 个每次都能取到档位，所以这类 warning 纯噪音，能占到 bot.log 的
六成以上，翻日志时把真正的问题埋了。这里在 freqtrade 初始化日志系统之前挂一个 filter，
只丢这一句，别的照旧。

用法与 freqtrade 命令一致：
    python3 -m qlab.ft_runner trade --config ... --strategy ...
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

NOISE = "Could not convert leverage tiers"


def _whitelist() -> set[str]:
    """从命令行里的 --config 读白名单：白名单内的合约档位出问题要留着，别一起压掉。"""
    argv = sys.argv[1:]
    path = ""
    for i, arg in enumerate(argv):
        if arg == "--config" and i + 1 < len(argv):
            path = argv[i + 1]
        elif arg.startswith("--config="):
            path = arg.split("=", 1)[1]
    if not path:
        return set()
    try:
        conf = json.loads(Path(path).read_text())
        return set(conf["exchange"]["pair_whitelist"])
    except Exception:
        return set()


class _DropTierNoise(logging.Filter):
    def __init__(self, keep: set[str]) -> None:
        super().__init__()
        self.keep = keep

    def filter(self, record: logging.LogRecord) -> bool:      # noqa: A003
        try:
            msg = record.getMessage()
        except Exception:
            return True
        if NOISE not in msg:
            return True
        return any(pair in msg for pair in self.keep)          # 白名单的留着，其余丢掉


def _install() -> None:
    drop = _DropTierNoise(_whitelist())
    # 消息从 freqtrade.exchange.okx 这个 logger 出来，沿途每一层都挂上，防止哪天换了出处
    for name in ("freqtrade.exchange.okx", "freqtrade.exchange", "freqtrade"):
        logging.getLogger(name).addFilter(drop)


def main() -> int:
    _install()
    from freqtrade.main import main as ft_main
    return ft_main()            # click 命令，自己读 sys.argv


if __name__ == "__main__":
    sys.exit(main())
