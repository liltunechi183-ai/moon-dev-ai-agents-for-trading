"""
Datos OHLCV para el backtest.

- fetch_hyperliquid(): velas reales de la API publica de HyperLiquid (no necesita API key)
- load_csv(): cargar un CSV propio (columnas: datetime, open, high, low, close, volume)
- synthetic(): datos falsos para probar el codigo sin internet
"""
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

HL_INFO_URL = "https://api.hyperliquid.xyz/info"
CACHE_DIR = Path(__file__).parent / "cache"

_TF_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000,
          "4h": 14_400_000, "1d": 86_400_000}


def _to_bt_format(df):
    """backtesting.py necesita columnas Open/High/Low/Close/Volume con indice datetime."""
    df = df.rename(columns=str.capitalize)
    return df[["Open", "High", "Low", "Close", "Volume"]].astype(float).sort_index()


def fetch_hyperliquid(coin="BTC", timeframe="1h", days=60, use_cache=True):
    CACHE_DIR.mkdir(exist_ok=True)
    cache = CACHE_DIR / f"{coin}_{timeframe}_{days}d.csv"
    if use_cache and cache.exists() and time.time() - cache.stat().st_mtime < 3600:
        return load_csv(cache)

    end = int(time.time() * 1000)
    start = end - days * 86_400_000
    rows = []
    # HyperLiquid devuelve hasta ~5000 velas por llamada; paginamos hacia adelante
    while start < end:
        body = {"type": "candleSnapshot",
                "req": {"coin": coin, "interval": timeframe, "startTime": start, "endTime": end}}
        r = requests.post(HL_INFO_URL, json=body, timeout=15)
        r.raise_for_status()
        batch = r.json()
        if not batch:
            break
        rows.extend(batch)
        start = batch[-1]["t"] + _TF_MS[timeframe]
        if len(batch) < 5000:
            break

    df = pd.DataFrame(rows)
    df["datetime"] = pd.to_datetime(df["t"], unit="ms")
    df = df.set_index("datetime").rename(columns={"o": "open", "h": "high", "l": "low",
                                                   "c": "close", "v": "volume"})
    df = _to_bt_format(df[~df.index.duplicated()])
    df.to_csv(cache)
    return df


def load_csv(path):
    df = pd.read_csv(path, index_col=0, parse_dates=True)
    return _to_bt_format(df)


def synthetic(n=3000, timeframe="1h", seed=42):
    rng = np.random.default_rng(seed)
    # random walk con regimenes de tendencia para que las estrategias tengan algo que hacer
    drift = np.repeat(rng.normal(0, 0.002, n // 200 + 1), 200)[:n]
    rets = drift + rng.normal(0, 0.01, n)
    close = 30_000 * np.exp(np.cumsum(rets))
    open_ = np.r_[close[0], close[:-1]]
    spread = np.abs(rng.normal(0, 0.004, n)) * close
    idx = pd.date_range("2024-01-01", periods=n, freq=pd.Timedelta(milliseconds=_TF_MS[timeframe]))
    return pd.DataFrame({"Open": open_, "High": np.maximum(open_, close) + spread,
                         "Low": np.minimum(open_, close) - spread, "Close": close,
                         "Volume": rng.uniform(100, 1000, n)}, index=idx)
