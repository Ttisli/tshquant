"""实时引擎：轮询行情 -> 计算信号 -> 下单 -> 记账（异步）。"""
from __future__ import annotations

import asyncio
import logging
import time

import pandas as pd

from .config import Settings
from .data import load_local
from .exchange import ExchangeError, OkxClient, PaperBroker
from .models import ClosedTrade, Position, RunState, Signal
from .storage import Store
from .strategy import build_features, entry_signal, exit_signal

log = logging.getLogger("qlab.engine")


class Engine:
    def __init__(self, settings: Settings, pairs: list[str]):
        self.s = settings
        self.pairs = pairs
        self.store = Store(settings.db_path)
        self.state = RunState(mode=settings.mode, equity=settings.equity_usdt,
                              peak_equity=settings.equity_usdt)
        self.broker = PaperBroker(settings) if settings.mode == "paper" else OkxClient(settings)
        self.task: asyncio.Task | None = None

    # ---------- 对外 ----------
    async def start(self) -> None:
        if self.task and not self.task.done():
            return
        self.state.running = True
        self.task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self.state.running = False
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass

    def apply_settings(self, settings: Settings) -> None:
        """热更新：配置改了就换引擎里的参数，并按需重建 broker。"""
        old_mode = self.s.mode
        self.s = settings
        if old_mode != settings.mode:
            self.broker = PaperBroker(settings) if settings.mode == "paper" else OkxClient(settings)
        self.state.mode = settings.mode

    def snapshot(self) -> dict:
        return {
            "running": self.state.running,
            "mode": self.state.mode,
            "equity": round(self.state.equity, 2),
            "peak_equity": round(self.state.peak_equity, 2),
            "open_positions": [p.__dict__ for p in self.state.open.values()],
            "last_cycle_ts": self.state.last_cycle_ts,
            "last_error": self.state.last_error,
            "pairs": self.pairs,
        }

    # ---------- 内部 ----------
    async def _loop(self) -> None:
        while self.state.running:
            try:
                await self._cycle()
                self.state.last_error = None
            except Exception as exc:  # noqa: BLE001
                self.state.last_error = str(exc)[:200]
                log.exception("cycle failed")
            await asyncio.sleep(self.s.poll_seconds)

    async def _cycle(self) -> None:
        now = int(time.time() * 1000)
        for pair in self.pairs:
            df = load_local(pair, self.s.data_dir)
            if df is None or len(df) < 300:
                continue
            feat = build_features(df.tail(2000), self.s)
            last = feat.iloc[-1]
            price = float(last["close"])
            ts = int(last["date"].timestamp() * 1000)

            pos = self.state.open.get(pair)
            if pos:
                pos.peak_price = max(pos.peak_price, price)
                if price >= pos.entry_price * (1 + self.s.trailing_start):
                    pos.trailing_active = True
                stop = pos.entry_price * (1 - self.s.stoploss)
                if pos.trailing_active:
                    stop = max(stop, pos.peak_price * (1 - self.s.trailing_gap))
                if price <= stop or bool(exit_signal(feat).iloc[-1]):
                    self._close(pair, ts, price, "stop" if price <= stop else "signal")
                continue

            if len(self.state.open) >= self.s.max_open_trades:
                continue
            if bool(entry_signal(feat).iloc[-1]):
                self._open(pair, ts, price)

        self.state.last_cycle_ts = now
        self.store.add_equity(now, self.state.equity)

    def _open(self, pair: str, ts: int, price: float) -> None:
        notional = self.s.margin_per_trade * self.s.leverage
        qty = notional / price
        inst = pair.replace("/", "-") + "-SWAP"
        try:
            self.broker.set_leverage(inst, self.s.leverage)
            self.broker.place_market(inst, "buy", round(qty, 6), price=price)
        except ExchangeError as exc:
            self.state.last_error = f"entry failed {pair}: {exc}"
            return
        self.state.open[pair] = Position(
            pair=pair, side="long", entry_ts=ts, entry_price=price, qty=qty,
            margin=self.s.margin_per_trade, leverage=self.s.leverage,
            stop_price=price * (1 - self.s.stoploss), peak_price=price,
        )
        self.store.add_signal(Signal(ts=ts, pair=pair, side="long", price=price, reason="hs_neckline_breakout"))

    def _close(self, pair: str, ts: int, price: float, reason: str) -> None:
        pos = self.state.open.pop(pair)
        inst = pair.replace("/", "-") + "-SWAP"
        try:
            self.broker.place_market(inst, "sell", round(pos.qty, 6), reduce_only=True, price=price)
        except ExchangeError as exc:
            self.state.last_error = f"exit failed {pair}: {exc}"
            self.state.open[pair] = pos
            return
        pnl = (price - pos.entry_price) * pos.qty
        fee = (price + pos.entry_price) * pos.qty * self.s.fee_rate
        net = pnl - fee
        self.state.equity += net
        self.state.peak_equity = max(self.state.peak_equity, self.state.equity)
        self.store.add_trade(ClosedTrade(pair=pair, side="long", entry_ts=pos.entry_ts, exit_ts=ts,
                                         entry_price=pos.entry_price, exit_price=price, qty=pos.qty,
                                         pnl=net, reason=reason, fee=fee))
        self.store.add_signal(Signal(ts=ts, pair=pair, side="exit", price=price, reason=reason))
