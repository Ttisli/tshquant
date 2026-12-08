"""向量化回测：固定保证金 + 杠杆 + 止损 + 移动止盈 + 手续费。"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .config import Settings
from .models import ClosedTrade
from .strategy import build_features, entry_signal, exit_signal


@dataclass
class BacktestResult:
    trades: list[ClosedTrade]
    equity_curve: pd.DataFrame
    final_equity: float
    peak_equity: float
    max_drawdown: float
    win_rate: float
    profit_factor: float

    def summary(self) -> dict:
        return {
            "trades": len(self.trades),
            "final_equity": round(self.final_equity, 2),
            "net_pct": round((self.final_equity / self.equity_curve["equity"].iloc[0] - 1) * 100, 2),
            "max_drawdown_pct": round(self.max_drawdown * 100, 2),
            "win_rate": round(self.win_rate * 100, 2),
            "profit_factor": round(self.profit_factor, 3),
        }


def run_backtest(df: pd.DataFrame, settings: Settings) -> BacktestResult:
    feat = build_features(df, settings)
    entries = entry_signal(feat)
    exits = exit_signal(feat)

    equity = settings.equity_usdt
    peak = equity
    max_dd = 0.0
    open_pos = None
    trades: list[ClosedTrade] = []
    curve = []

    for i in range(1, len(feat)):
        row = feat.iloc[i]
        ts = int(row["date"].timestamp() * 1000)
        price = float(row["close"])

        if open_pos is not None:
            open_pos["peak"] = max(open_pos["peak"], price)
            if price >= open_pos["entry"] * (1 + settings.trailing_start):
                open_pos["trail"] = True
            stop = open_pos["entry"] * (1 - settings.stoploss)
            if open_pos["trail"]:
                stop = max(stop, open_pos["peak"] * (1 - settings.trailing_gap))
            hit_stop = price <= stop
            hit_exit = bool(exits.iloc[i])
            if hit_stop or hit_exit:
                qty = open_pos["qty"]
                pnl = (price - open_pos["entry"]) * qty
                fee = (price + open_pos["entry"]) * qty * settings.fee_rate
                equity += pnl - fee
                trades.append(
                    ClosedTrade(
                        pair=settings.pair if hasattr(settings, "pair") else "PAIR",
                        side="long",
                        entry_ts=open_pos["ts"],
                        exit_ts=ts,
                        entry_price=open_pos["entry"],
                        exit_price=price,
                        qty=qty,
                        pnl=pnl - fee,
                        reason="stop" if hit_stop else "signal",
                        fee=fee,
                    )
                )
                open_pos = None

        if open_pos is None and bool(entries.iloc[i]):
            notional = settings.margin_per_trade * settings.leverage
            qty = notional / price
            fee = notional * settings.fee_rate
            equity -= fee
            open_pos = {"ts": ts, "entry": price, "qty": qty, "peak": price, "trail": False}

        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak if peak else 0)
        curve.append({"date": row["date"], "equity": equity})

    wins = [t for t in trades if t.pnl > 0]
    gross_win = sum(t.pnl for t in wins)
    gross_loss = -sum(t.pnl for t in trades if t.pnl <= 0)
    pf = gross_win / gross_loss if gross_loss else float("inf")
    return BacktestResult(
        trades=trades,
        equity_curve=pd.DataFrame(curve),
        final_equity=equity,
        peak_equity=peak,
        max_drawdown=max_dd,
        win_rate=len(wins) / len(trades) if trades else 0.0,
        profit_factor=pf,
    )
