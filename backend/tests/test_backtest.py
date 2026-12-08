import numpy as np
import pandas as pd

from qlab.backtest import run_backtest
from qlab.config import Settings


def trending_df(n=6000):
    idx = pd.date_range("2025-01-01", periods=n, freq="5min", tz="UTC")
    t = np.arange(n)
    close = 100 + 0.002 * t + 3 * np.sin(t / 180.0)
    return pd.DataFrame({
        "date": idx,
        "open": close,
        "high": close * 1.002,
        "low": close * 0.998,
        "close": close,
        "volume": 1.0,
    })


def test_backtest_runs_and_reports():
    res = run_backtest(trending_df(), Settings(equity_usdt=1000, margin_per_trade=100, leverage=5))
    s = res.summary()
    assert s["trades"] >= 0
    assert 0 <= s["max_drawdown_pct"] < 100
    assert res.equity_curve["equity"].iloc[0] > 0
