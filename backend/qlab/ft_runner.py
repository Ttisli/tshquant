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

import logging
import sys

NOISE = "Could not convert leverage tiers"


class _DropTierNoise(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:      # noqa: A003
        try:
            return NOISE not in record.getMessage()
        except Exception:                                    # 拿不到消息就别拦
            return True


def _install() -> None:
    drop = _DropTierNoise()
    # 消息从 freqtrade.exchange.okx 这个 logger 出来，沿途每一层都挂上，防止哪天换了出处
    for name in ("freqtrade.exchange.okx", "freqtrade.exchange", "freqtrade"):
        logging.getLogger(name).addFilter(drop)


def main() -> int:
    _install()
    from freqtrade.main import main as ft_main
    return ft_main()            # click 命令，自己读 sys.argv


if __name__ == "__main__":
    sys.exit(main())
