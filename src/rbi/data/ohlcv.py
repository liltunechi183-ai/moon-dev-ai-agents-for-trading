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
    cols = ["Open", "High", "Low", "Close", "Volume"] + (["Funding"] if "Funding" in df else [])
    return df[cols].astype(float).sort_index()


def fetch_funding(coin, start_ms, end_ms):
    """Historial de funding rate (cada hora) de HyperLiquid."""
    rows = []
    while start_ms < end_ms:
        r = requests.post(HL_INFO_URL, json={"type": "fundingHistory", "coin": coin,
                                             "startTime": start_ms, "endTime": end_ms}, timeout=15)
        r.raise_for_status()
        batch = r.json()
        if not batch:
            break
        rows.extend(batch)
        start_ms = batch[-1]["time"] + 1
        if len(batch) < 500:
            break
    f = pd.DataFrame(rows)
    if f.empty:
        return pd.Series(dtype=float, name="Funding")
    return pd.Series(f["fundingRate"].astype(float).values,
                     index=pd.to_datetime(f["time"], unit="ms"), name="Funding")


def add_funding(df, funding):
    """Une el funding a las velas (ultimo valor conocido en cada vela, sin mirar al futuro)."""
    if funding.empty:
        return df
    merged = pd.merge_asof(df.sort_index(), funding.sort_index().to_frame(),
                           left_index=True, right_index=True, direction="backward")
    merged["Funding"] = merged["Funding"].ffill().fillna(0.0)
    return merged


def fetch_hyperliquid(coin="BTC", timeframe="1h", days=60, use_cache=True, funding=True):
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
    if funding:
        try:
            df = add_funding(df, fetch_funding(coin, end - days * 86_400_000, end))
        except requests.RequestException:
            pass  # sin funding la estrategia funding_fade simplemente no opera
    df.to_csv(cache)
    return df


def fetch_solana(mint, timeframe="1h", days=30, use_cache=True):
    """Velas de un token de Solana (pump.fun, etc.). GeckoTerminal gratis por defecto,
    Birdeye si hay BIRDEYE_API_KEY. El plan gratis de GeckoTerminal da max 180 dias."""
    from src.rbi.incubate.sol_funcs import sol_ohlcv
    CACHE_DIR.mkdir(exist_ok=True)
    cache = CACHE_DIR / f"sol_{mint[:8]}_{timeframe}_{days}d.csv"
    if use_cache and cache.exists() and time.time() - cache.stat().st_mtime < 3600:
        return load_csv(cache)
    end = int(time.time())
    df = sol_ohlcv(mint, timeframe, start_s=end - days * 86400, end_s=end)
    df = df[df["Close"] > 0]
    df.to_csv(cache)
    return df


fetch_birdeye = fetch_solana   # nombre anterior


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
    # funding sintetico: reacciona a la tendencia reciente (como en la realidad, los longs pagan en subidas)
    momentum = pd.Series(rets).rolling(24, min_periods=1).sum().to_numpy()
    funding = 0.0001 + 0.002 * momentum + rng.normal(0, 0.00005, n)
    idx = pd.date_range("2024-01-01", periods=n, freq=pd.Timedelta(milliseconds=_TF_MS[timeframe]))
    return pd.DataFrame({"Open": open_, "High": np.maximum(open_, close) + spread,
                         "Low": np.minimum(open_, close) - spread, "Close": close,
                         "Volume": rng.uniform(100, 1000, n), "Funding": funding}, index=idx)
