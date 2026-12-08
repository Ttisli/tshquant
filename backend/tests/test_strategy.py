import numpy as np
import pandas as pd

from qlab.config import Settings
from qlab.strategy import build_features, entry_signal, exit_signal


def make_df(n=3000, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2025-01-01", periods=n, freq="5min", tz="UTC")
    close = 100 + np.cumsum(rng.normal(0, 0.3, n))
    df = pd.DataFrame({
        "date": idx,
        "open": close,
        "high": close + 0.4,
        "low": close - 0.4,
        "close": close,
        "volume": 1.0,
    })
    return df


def test_features_columns():
    df = build_features(make_df(), Settings())
    for col in ("ema_trend", "neckline_upper", "neckline_lower", "armed"):
        assert col in df.columns


def test_signals_are_boolean_and_aligned():
    feat = build_features(make_df(), Settings())
    e, x = entry_signal(feat), exit_signal(feat)
    assert e.dtype == bool and x.dtype == bool
    assert len(e) == len(feat) == len(x)
