"""
Solana + Jupiter para el bot de incubacion (misma interfaz que HyperLiquid en hl_funcs.py).

Opera tokens de Solana (incluidos los de pump.fun / los que ves en Fomo) desde TU wallet:
  - Compra/venta: Jupiter Swap API (/swap/v1/quote + /swap/v1/swap), pagando con USDC
  - Precios, velas y seguridad: GeckoTerminal (GRATIS, sin API key). Si pones
    BIRDEYE_API_KEY en .env usa Birdeye en su lugar (de pago).
  - Balances: RPC de Solana
  - Stop loss / take profit: en Solana no existen ordenes SL en el exchange, asi que el bot
    los guarda en sol_state.json y vende el mismo cuando el precio los toca (cada ciclo).
  - Filtro anti-rug antes de comprar: liquidez minima, freeze authority, concentracion top 10.

Variables en .env (en TU computadora, nunca las compartas):
  SOLANA_PRIVATE_KEY=...   clave base58 de una wallet NUEVA solo para el bot, con poco dinero
  BIRDEYE_API_KEY=...      opcional, de pago (birdeye.so). Sin ella usa GeckoTerminal gratis
  RPC_ENDPOINT=...         opcional (Helius, QuickNode...). Por defecto el RPC publico
  JUPITER_API_KEY=...      opcional (gratis en portal.jup.ag). Sin ella usa el endpoint publico limitado
"""
import base64
import json
import os
import time
from pathlib import Path

import pandas as pd
import requests

USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDC_DECIMALS = 6
BIRDEYE_URL = "https://public-api.birdeye.so"
STATE_FILE = Path(__file__).parent / "sol_state.json"
DUST_USD = 1.0                    # menos de $1 en un token = sin posicion

# Filtros anti-rug (ajustalos)
MIN_LIQUIDITY_USD = 50_000
MAX_TOP10_HOLDER_PCT = 50         # si los 10 mayores tienen mas del 50%, no comprar
SLIPPAGE_BPS = 300                # 3% maximo de slippage en memecoins

def env(name):
    """Lee una variable de .env ignorando las de ejemplo ("your_..._here") o vacias."""
    v = (os.getenv(name) or "").strip()
    return None if not v or v.lower().startswith("your_") else v


_BIRDEYE_TF = {"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1H", "4h": "4H", "1d": "1D"}
_TF_SEC = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}


# ------------------------- Birdeye (sin wallet) -------------------------
def birdeye_get(path, params, api_key=None):
    key = api_key or env("BIRDEYE_API_KEY")
    if not key:
        raise RuntimeError("BIRDEYE_API_KEY no esta en .env")
    r = requests.get(f"{BIRDEYE_URL}{path}", params=params, timeout=15,
                     headers={"X-API-KEY": key, "x-chain": "solana", "accept": "application/json"})
    r.raise_for_status()
    body = r.json()
    if not body.get("success", True):
        raise RuntimeError(f"Birdeye error: {body}")
    return body.get("data") or {}


def birdeye_ohlcv(mint, timeframe="1h", start_s=None, end_s=None, bars=None, api_key=None):
    """Velas OHLCV de Birdeye (maximo 1000 por llamada, pagina hacia adelante)."""
    end_s = end_s or int(time.time())
    start_s = start_s or end_s - (bars or 200) * _TF_SEC[timeframe]
    rows, cur = [], start_s
    while cur < end_s:
        chunk_end = min(end_s, cur + 1000 * _TF_SEC[timeframe])
        items = birdeye_get("/defi/ohlcv", {"address": mint, "type": _BIRDEYE_TF[timeframe],
                                            "time_from": cur, "time_to": chunk_end},
                            api_key).get("items", [])
        rows.extend(items)
        cur = chunk_end
    if not rows:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    df = pd.DataFrame(rows).drop_duplicates("unixTime")
    df.index = pd.to_datetime(df["unixTime"], unit="s")
    return df.rename(columns={"o": "Open", "h": "High", "l": "Low", "c": "Close", "v": "Volume"})[
        ["Open", "High", "Low", "Close", "Volume"]].astype(float).sort_index()


def birdeye_price(mint, api_key=None):
    return float(birdeye_get("/defi/price", {"address": mint}, api_key)["value"])


def birdeye_safety(mint, api_key=None):
    """(ok, motivo) con datos de Birdeye."""
    try:
        ov = birdeye_get("/defi/token_overview", {"address": mint}, api_key)
        liq = float(ov.get("liquidity") or 0)
        if liq < MIN_LIQUIDITY_USD:
            return False, f"liquidez ${liq:,.0f} < ${MIN_LIQUIDITY_USD:,}"
        sec = birdeye_get("/defi/token_security", {"address": mint}, api_key)
        if sec.get("freezeable") or sec.get("freezeAuthority"):
            return False, "el creador puede congelar el token (freeze authority)"
        top10 = float(sec.get("top10HolderPercent") or 0) * 100
        if top10 > MAX_TOP10_HOLDER_PCT:
            return False, f"top 10 holders tienen {top10:.0f}% (> {MAX_TOP10_HOLDER_PCT}%)"
        return True, f"ok (liquidez ${liq:,.0f}, top10 {top10:.0f}%)"
    except Exception as e:
        return False, f"no se pudo verificar: {e!r}"  # si no se puede verificar, no comprar


# ------------------------- proveedor de datos -------------------------
def use_birdeye():
    return bool(env("BIRDEYE_API_KEY"))


def sol_ohlcv(mint, timeframe="1h", start_s=None, end_s=None, bars=None):
    if use_birdeye():
        return birdeye_ohlcv(mint, timeframe, start_s, end_s, bars)
    from src.rbi.data.solana_data import gt_ohlcv
    return gt_ohlcv(mint, timeframe, start_s, end_s, bars)


_price_cache = {}


def sol_price(mint, max_age=20):
    """Precio en USD (cacheado 20s para no gastar el limite de llamadas)."""
    hit = _price_cache.get(mint)
    if hit and time.time() - hit[1] < max_age:
        return hit[0]
    if use_birdeye():
        px = birdeye_price(mint)
    else:
        from src.rbi.data.solana_data import gt_price
        px = gt_price(mint)
    _price_cache[mint] = (px, time.time())
    return px


def token_safety(mint):
    """(ok, motivo). Rechaza tokens con poca liquidez, congelables, minteables o muy concentrados."""
    if use_birdeye():
        return birdeye_safety(mint)
    from src.rbi.data.solana_data import gt_safety
    return gt_safety(mint, MIN_LIQUIDITY_USD, MAX_TOP10_HOLDER_PCT)


# ------------------------- exchange -------------------------
class SolanaJupiter:
    def __init__(self, private_key=None, rpc_url=None, jupiter_key=None):
        from solders.keypair import Keypair

        pk = private_key or env("SOLANA_PRIVATE_KEY")
        if not pk:
            raise RuntimeError("SOLANA_PRIVATE_KEY no esta en .env")
        self.keypair = Keypair.from_base58_string(pk.strip())
        self.address = str(self.keypair.pubkey())
        self.rpc_url = rpc_url or env("RPC_ENDPOINT") or "https://api.mainnet-beta.solana.com"
        self.jup_key = jupiter_key or env("JUPITER_API_KEY")
        self.jup_url = "https://api.jup.ag/swap/v1" if self.jup_key else "https://lite-api.jup.ag/swap/v1"
        self.state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
        self._decimals = {USDC_MINT: USDC_DECIMALS}

    # ---------- utilidades ----------
    def _save_state(self):
        STATE_FILE.write_text(json.dumps(self.state, indent=2))

    def _rpc(self, method, params):
        r = requests.post(self.rpc_url, json={"jsonrpc": "2.0", "id": 1, "method": method,
                                              "params": params}, timeout=20)
        r.raise_for_status()
        body = r.json()
        if "error" in body:
            raise RuntimeError(f"RPC {method}: {body['error']}")
        return body["result"]

    def _jup(self, method, path, **kw):
        headers = {"x-api-key": self.jup_key} if self.jup_key else {}
        r = requests.request(method, f"{self.jup_url}{path}", headers=headers, timeout=20, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"Jupiter {path} {r.status_code}: {r.text[:200]}")
        return r.json()

    # ---------- decimales ----------
    def round_size(self, coin, size):
        return float(size)            # en Solana la cantidad exacta se maneja en unidades raw

    def round_price(self, coin, price):
        return float(f"{float(price):.6g}")   # memecoins: precios tipo 0.00001234

    # ---------- datos ----------
    def get_price(self, coin):
        return sol_price(coin)

    def get_ohlcv(self, coin, timeframe="1h", bars=200):
        return sol_ohlcv(coin, timeframe, bars=bars)

    def token_balance(self, mint):
        """(cantidad_ui, cantidad_raw, decimales) del token en la wallet."""
        res = self._rpc("getTokenAccountsByOwner",
                        [self.address, {"mint": mint}, {"encoding": "jsonParsed"}])
        ui, raw, dec = 0.0, 0, self._decimals.get(mint, 0)
        for acc in res.get("value", []):
            amt = acc["account"]["data"]["parsed"]["info"]["tokenAmount"]
            ui += float(amt["uiAmount"] or 0)
            raw += int(amt["amount"])
            dec = int(amt["decimals"])
        self._decimals[mint] = dec
        return ui, raw, dec

    def get_account_value(self):
        usdc, _, _ = self.token_balance(USDC_MINT)
        total = usdc
        for mint in self.state:
            ui, _, _ = self.token_balance(mint)
            if ui:
                total += ui * self.get_price(mint)
        return total

    # ---------- posicion ----------
    def get_position(self, coin):
        ui, _, _ = self.token_balance(coin)
        price = self.get_price(coin)
        if ui * price < DUST_USD:
            if coin in self.state:            # se vendio (o nunca se compro): limpiar
                self.state.pop(coin)
                self._save_state()
            return {"in_pos": False, "size": 0.0, "entry_px": 0.0, "pnl_pct": 0.0, "is_long": None}

        st = self.state.setdefault(coin, {"entry_px": price, "sl": None, "tp": None})
        # SL / TP "virtuales": el bot vende cuando el precio los toca
        if (st.get("sl") and price <= st["sl"]) or (st.get("tp") and price >= st["tp"]):
            kind = "SL" if st.get("sl") and price <= st["sl"] else "TP"
            print(f"{kind} tocado @ {price} -> vendiendo")
            self.close_position(coin)
            return {"in_pos": False, "size": 0.0, "entry_px": 0.0, "pnl_pct": 0.0,
                    "is_long": None, "closed_by": kind}
        return {"in_pos": True, "size": ui, "entry_px": st["entry_px"],
                "pnl_pct": (price / st["entry_px"] - 1) * 100, "is_long": True}

    def cancel_all_orders(self, coin=None):
        return 0   # swaps de Jupiter son inmediatos: no quedan ordenes abiertas

    # ---------- swaps ----------
    def swap(self, input_mint, output_mint, amount_raw, slippage_bps=SLIPPAGE_BPS):
        from solders.transaction import VersionedTransaction

        quote = self._jup("GET", "/quote", params={"inputMint": input_mint, "outputMint": output_mint,
                                                   "amount": int(amount_raw),
                                                   "slippageBps": slippage_bps})
        built = self._jup("POST", "/swap", json={
            "quoteResponse": quote, "userPublicKey": self.address,
            "wrapAndUnwrapSol": True, "dynamicComputeUnitLimit": True,
            "prioritizationFeeLamports": "auto"})
        raw_tx = VersionedTransaction.from_bytes(base64.b64decode(built["swapTransaction"]))
        signed = VersionedTransaction(raw_tx.message, [self.keypair])
        sig = self._rpc("sendTransaction", [base64.b64encode(bytes(signed)).decode(),
                                            {"encoding": "base64", "skipPreflight": True,
                                             "maxRetries": 3}])
        self._confirm(sig)
        return {"signature": sig, "in": quote.get("inAmount"), "out": quote.get("outAmount")}

    def _confirm(self, sig, timeout=60):
        t0 = time.time()
        while time.time() - t0 < timeout:
            st = self._rpc("getSignatureStatuses", [[sig], {"searchTransactionHistory": True}])["value"][0]
            if st and st.get("err"):
                raise RuntimeError(f"transaccion fallo: {st['err']} ({sig})")
            if st and st.get("confirmationStatus") in ("confirmed", "finalized"):
                return True
            time.sleep(2)
        raise RuntimeError(f"transaccion no confirmada en {timeout}s: {sig}")

    def open_order_deluxe(self, coin, is_buy, size, entry_px=None, sl_px=None, tp_px=None):
        """Compra `size` tokens pagando USDC (siempre market en Jupiter) y guarda SL/TP."""
        if not is_buy:
            raise ValueError("En Solana spot solo se puede comprar (no hay shorts)")
        price = self.get_price(coin)
        usd = size * price
        res = self.swap(USDC_MINT, coin, int(usd * 10 ** USDC_DECIMALS))
        self.state[coin] = {"entry_px": price, "sl": sl_px, "tp": tp_px}
        self._save_state()
        return res

    def close_position(self, coin):
        _, raw, _ = self.token_balance(coin)
        res = self.swap(coin, USDC_MINT, raw) if raw > 0 else None
        self.state.pop(coin, None)
        self._save_state()
        return res

    def is_safe(self, coin):
        return token_safety(coin)
