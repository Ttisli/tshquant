"""领域模型（纯 dataclass，方便序列化与测试）。"""
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Optional


@dataclass
class Candle:
    ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass
class Signal:
    ts: int
    pair: str
    side: str            # long / exit
    price: float
    reason: str


@dataclass
class Position:
    pair: str
    side: str
    entry_ts: int
    entry_price: float
    qty: float
    margin: float
    leverage: float
    stop_price: float
    peak_price: float = 0.0
    trailing_active: bool = False

    @property
    def notional(self) -> float:
        return self.qty * self.entry_price


@dataclass
class ClosedTrade:
    pair: str
    side: str
    entry_ts: int
    exit_ts: int
    entry_price: float
    exit_price: float
    qty: float
    pnl: float
    reason: str
    fee: float = 0.0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["entry_time"] = datetime.utcfromtimestamp(self.entry_ts / 1000).isoformat()
        d["exit_time"] = datetime.utcfromtimestamp(self.exit_ts / 1000).isoformat()
        return d


@dataclass
class RunState:
    running: bool = False
    mode: str = "paper"
    equity: float = 1000.0
    peak_equity: float = 1000.0
    open: dict = field(default_factory=dict)     # pair -> Position
    last_cycle_ts: int = 0
    last_error: Optional[str] = None
