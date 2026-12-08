"""SQLite 持久化：成交、信号、运行状态。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .models import ClosedTrade, Signal


SCHEMA = """
create table if not exists trades (
  id integer primary key autoincrement,
  pair text, side text, entry_ts integer, exit_ts integer,
  entry_price real, exit_price real, qty real, pnl real, reason text, fee real
);
create table if not exists signals (
  id integer primary key autoincrement,
  ts integer, pair text, side text, price real, reason text
);
create table if not exists equity (
  id integer primary key autoincrement, ts integer, equity real
);
"""


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as con:
            con.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        return con

    def add_trade(self, t: ClosedTrade) -> None:
        with self._conn() as con:
            con.execute(
                "insert into trades(pair,side,entry_ts,exit_ts,entry_price,exit_price,qty,pnl,reason,fee)"
                " values(?,?,?,?,?,?,?,?,?,?)",
                (t.pair, t.side, t.entry_ts, t.exit_ts, t.entry_price, t.exit_price, t.qty, t.pnl, t.reason, t.fee),
            )

    def add_signal(self, s: Signal) -> None:
        with self._conn() as con:
            con.execute(
                "insert into signals(ts,pair,side,price,reason) values(?,?,?,?,?)",
                (s.ts, s.pair, s.side, s.price, s.reason),
            )

    def add_equity(self, ts: int, equity: float) -> None:
        with self._conn() as con:
            con.execute("insert into equity(ts,equity) values(?,?)", (ts, equity))

    def trades(self, limit: int = 200) -> list[dict]:
        with self._conn() as con:
            rows = con.execute("select * from trades order by exit_ts desc limit ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def signals(self, limit: int = 200) -> list[dict]:
        with self._conn() as con:
            rows = con.execute("select * from signals order by ts desc limit ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def equity_curve(self, limit: int = 2000) -> list[dict]:
        with self._conn() as con:
            rows = con.execute("select ts,equity from equity order by ts asc limit ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
