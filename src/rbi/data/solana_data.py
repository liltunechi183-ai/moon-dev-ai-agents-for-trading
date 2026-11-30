"""
Datos GRATIS de tokens de Solana via GeckoTerminal (sin API key, sin tarjeta).

- velas OHLCV (ultimos 180 dias en el plan gratis)
- precio y liquidez
- seguridad: % de los top 10 holders, mint/freeze authority, honeypot

Limite gratis: ~30 llamadas por minuto. Este modulo espera solo entre llamadas y
reintenta automaticamente si GeckoTerminal responde "rate limit" (429).
Si pones BIRDEYE_API_KEY en .env, sol_funcs usa Birdeye en su lugar.
"""
import time

import pandas as pd
import requests

GT_URL = "https://api.geckoterminal.com/api/v2"
MAX_DAYS = 179                  # el plan gratis solo da 180 dias de historia
_MIN_INTERVAL = 3.0             # segundos entre llamadas (~20/min, deja margen al limite gratis)
_TF = {"1m": ("minute", 1), "5m": ("minute", 5), "15m": ("minute", 15),
       "1h": ("hour", 1), "4h": ("hour", 4), "1d": ("day", 1)}
_TF_SEC = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
_last_call = [0.0]
_pool_cache = {}


def gt_get(path, params=None, retries=8):
    for attempt in range(retries):
        wait = _MIN_INTERVAL - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        r = requests.get(f"{GT_URL}{path}", params=params, timeout=20,
                         headers={"accept": "application/json"})
        if r.status_code == 429:                       # rate limit: esperar y reintentar
            time.sleep(min(15 * (attempt + 1), 60))   # espera cada vez mas (max 1 minuto)
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"GeckoTerminal {r.status_code}: {r.text[:200]}")
        return r.json()
    raise RuntimeError("GeckoTerminal: rate limit, intenta de nuevo en un minuto")


def best_pool(mint):
    """(pool_address, 'base'|'quote', liquidez_usd, volumen_24h_usd) del pool mas operado.

    Se elige por VOLUMEN de 24h, no por liquidez: GeckoTerminal lista pools falsos con
    liquidez inflada (ej. "$1,000 millones") que casi no tienen trades."""
    if mint in _pool_cache:
        return _pool_cache[mint]
    pools = gt_get(f"/networks/solana/tokens/{mint}/pools").get("data", [])
    if not pools:
        raise RuntimeError(f"GeckoTerminal no encontro pools para {mint}")
    vol = lambda x: float((x["attributes"].get("volume_usd") or {}).get("h24") or 0)
    p = max(pools, key=vol)
    a = p["attributes"]
    side = "base" if p["relationships"]["base_token"]["data"]["id"] == f"solana_{mint}" else "quote"
    _pool_cache[mint] = (a["address"], side, float(a.get("reserve_in_usd") or 0), vol(p))
    return _pool_cache[mint]


def gt_ohlcv(mint, timeframe="1h", start_s=None, end_s=None, bars=None):
    """Velas OHLCV en USD. Pagina hacia atras de 1000 en 1000."""
    unit, agg = _TF[timeframe]
    end_s = end_s or int(time.time())
    start_s = start_s or end_s - (bars or 200) * _TF_SEC[timeframe]
    start_s = max(start_s, int(time.time()) - MAX_DAYS * 86400)
    pool, side, _, _ = best_pool(mint)
    rows, before = [], end_s
    while before > start_s:
        params = {"aggregate": agg, "limit": 1000, "currency": "usd", "token": side,
                  "before_timestamp": before}
        lst = gt_get(f"/networks/solana/pools/{pool}/ohlcv/{unit}", params)["data"]["attributes"]["ohlcv_list"]
        if not lst:
            break
        rows.extend(lst)
        oldest = min(r[0] for r in lst)
        if oldest >= before or len(lst) < 1000:
            break
        before = oldest
    df = pd.DataFrame(rows, columns=["t", "Open", "High", "Low", "Close", "Volume"]).drop_duplicates("t")
    df = df[(df["t"] >= start_s) & (df["t"] <= end_s)]
    df.index = pd.to_datetime(df["t"], unit="s")
    return df[["Open", "High", "Low", "Close", "Volume"]].astype(float).sort_index()


def gt_token(mint):
    return gt_get(f"/networks/solana/tokens/{mint}")["data"]["attributes"]


def gt_price(mint):
    return float(gt_token(mint)["price_usd"])


def gt_safety(mint, min_liquidity, max_top10_pct):
    """(ok, motivo) usando los datos de seguridad gratis de GeckoTerminal."""
    try:
        # liquidez del pool que realmente se opera (no el total, que se puede inflar con pools falsos)
        _, _, liq, vol24 = best_pool(mint)
        if liq < min_liquidity:
            return False, f"liquidez ${liq:,.0f} < ${min_liquidity:,}"
        if vol24 < min_liquidity / 5:
            return False, f"volumen 24h ${vol24:,.0f} muy bajo"
        info = gt_get(f"/networks/solana/tokens/{mint}/info")["data"]["attributes"]
        if str(info.get("freeze_authority")).lower() not in ("no", "none", "false"):
            return False, "el creador puede congelar el token (freeze authority)"
        if str(info.get("mint_authority")).lower() not in ("no", "none", "false"):
            return False, "el creador puede crear mas tokens (mint authority)"
        if str(info.get("is_honeypot")).lower() == "yes":
            return False, "marcado como honeypot (no se puede vender)"
        top10 = float(((info.get("holders") or {}).get("distribution_percentage") or {}).get("top_10") or 0)
        if top10 > max_top10_pct:
            return False, f"top 10 holders tienen {top10:.0f}% (> {max_top10_pct}%)"
        return True, f"ok (liquidez ${liq:,.0f}, volumen 24h ${vol24:,.0f}, top10 {top10:.0f}%)"
    except Exception as e:
        return False, f"no se pudo verificar: {e!r}"   # si no se puede verificar, no comprar
