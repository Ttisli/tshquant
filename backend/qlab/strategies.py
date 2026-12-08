"""策略注册表：元信息 + 可调参数（前端据此渲染表单）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Param:
    key: str
    label: str
    type: str = "number"     # number | int | bool | select
    default: Any = None
    min: float | None = None
    max: float | None = None
    step: float | None = None
    options: list[str] = field(default_factory=list)


@dataclass
class StrategyMeta:
    id: str
    name: str
    summary: str
    timeframe: str
    side: str
    tags: list[str]
    params: list[Param]


REGISTRY: dict[str, StrategyMeta] = {
    "hs_breakout": StrategyMeta(
        id="hs_breakout",
        name="头肩底颈线突破",
        summary="1小时识别头肩底，5分钟价格上穿颈线且站上EMA200时做多，止损与移动止盈按价格百分比。",
        timeframe="5m",
        side="long",
        tags=["形态", "趋势过滤", "合约"],
        params=[
            Param("trend_ema", "趋势均线周期", "int", 200, 50, 400, 10),
            Param("stoploss", "止损比例", "number", 0.05, 0.01, 0.2, 0.005),
            Param("trailing_start", "移动止盈启动", "number", 0.04, 0.01, 0.2, 0.005),
            Param("trailing_gap", "移动止盈回撤", "number", 0.03, 0.005, 0.15, 0.005),
            Param("leverage", "杠杆", "number", 5, 1, 20, 1),
            Param("margin_per_trade", "每笔保证金", "number", 150, 10, 5000, 10),
            Param("max_open_trades", "最大持仓数", "int", 10, 1, 30, 1),
        ],
    ),
}


def params_snapshot(settings) -> dict[str, dict]:
    out = {}
    for sid, meta in REGISTRY.items():
        out[sid] = {"id": sid, "name": meta.name, "summary": meta.summary,
                    "timeframe": meta.timeframe, "side": meta.side, "tags": meta.tags,
                    "params": [{"key": p.key, "label": p.label, "type": p.type,
                                "value": getattr(settings, p.key, p.default),
                                "min": p.min, "max": p.max, "step": p.step,
                                "options": p.options} for p in meta.params]}
    return out
