"""
Lectura de la actividad de una wallet de Solana: que compro y que vendio.

Solo cuenta las transacciones FIRMADAS por la wallet (sus trades de verdad). Muchas wallets
aparecen en miles de transacciones de otros (airdrops, polvo, bots) que no son suyas.

Una transaccion es:
  - BUY  si la wallet gasto SOL/USDC/USDT y recibio un token
  - SELL si la wallet entrego un token y recibio SOL/USDC/USDT
  - None si es otra cosa (transferencia, swap entre monedas base, etc.)
"""
import os
import time

import requests

SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT_MINT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
BASE_MINTS = {SOL_MINT, USDC_MINT, USDT_MINT}
MIN_TRADE_USD = 1.0           # ignora movimientos menores (polvo, rent de cuentas)


class Rpc:
    """Cliente minimo de Solana RPC con reintentos para el limite del RPC publico."""

    def __init__(self, url=None, min_interval=0.35):
        from src.rbi.incubate.sol_funcs import env
        self.url = url or env("RPC_ENDPOINT") or "https://api.mainnet-beta.solana.com"
        self.min_interval = min_interval if "mainnet-beta" in self.url else 0.05
        self._last = 0.0

    def call(self, method, params, retries=6):
        for attempt in range(retries):
            wait = self.min_interval - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            try:
                r = requests.post(self.url, json={"jsonrpc": "2.0", "id": 1, "method": method,
                                                  "params": params}, timeout=30).json()
            except requests.RequestException:
                time.sleep(2 * (attempt + 1))
                continue
            err = r.get("error")
            if err and err.get("code") in (429, -32429):
                time.sleep(3 * (attempt + 1))
                continue
            if err:
                raise RuntimeError(f"RPC {method}: {err}")
            return r["result"]
        raise RuntimeError(f"RPC {method}: demasiados reintentos (limite del RPC publico). "
                           "Pon un RPC_ENDPOINT gratis de Helius en .env para ir mas rapido.")

    def signatures(self, address, limit=1000, before=None, until=None):
        p = {"limit": limit}
        if before:
            p["before"] = before
        if until:
            p["until"] = until
        return self.call("getSignaturesForAddress", [address, p])

    max_tx_version = 1      # Solana ya tiene transacciones "version 1"; se sube solo si aparece otra

    def transaction(self, sig):
        import re
        for _ in range(3):
            try:
                return self.call("getTransaction", [sig, {"encoding": "jsonParsed",
                                                          "maxSupportedTransactionVersion": self.max_tx_version}])
            except RuntimeError as e:
                m = re.search(r"version \((\d+)\) is not supported", str(e))
                if not m:
                    raise
                self.max_tx_version = int(m.group(1))
        raise RuntimeError(f"no pude leer la transaccion {sig}")


def parse_swap(tx, wallet):
    """Devuelve dict(side, mint, token_amount, base_mint, base_amount, time, sig) o None."""
    if not tx or tx.get("meta") is None or tx["meta"].get("err"):
        return None
    keys = tx["transaction"]["message"]["accountKeys"]
    pubkeys = [k["pubkey"] for k in keys]
    if wallet not in pubkeys or not keys[pubkeys.index(wallet)]["signer"]:
        return None                                    # no la firmo la wallet: no es su trade
    meta = tx["meta"]
    i = pubkeys.index(wallet)

    def balances(field):
        out = {}
        for b in meta.get(field, []):
            if b.get("owner") == wallet:
                out[b["mint"]] = out.get(b["mint"], 0.0) + float(b["uiTokenAmount"]["uiAmount"] or 0)
        return out

    pre, post = balances("preTokenBalances"), balances("postTokenBalances")
    deltas = {m: post.get(m, 0.0) - pre.get(m, 0.0) for m in set(pre) | set(post)}
    # SOL nativo (sumando de vuelta la comision si la pago la wallet) + wSOL
    fee = meta.get("fee", 0) if i == 0 else 0
    native = (meta["postBalances"][i] - meta["preBalances"][i] + fee) / 1e9
    deltas[SOL_MINT] = deltas.get(SOL_MINT, 0.0) + native

    tokens = {m: d for m, d in deltas.items() if m not in BASE_MINTS and abs(d) > 0}
    bases = {m: d for m, d in deltas.items() if m in BASE_MINTS and abs(d) > 1e-9}
    if len(tokens) != 1 or not bases:
        return None
    mint, amount = next(iter(tokens.items()))
    # la moneda base principal: la de mayor movimiento en sentido contrario al token
    base_mint, base_amt = max(bases.items(), key=lambda kv: abs(kv[1]) * (100 if kv[0] == SOL_MINT else 1))  # SOL ~$100, solo para comparar
    if amount > 0 and base_amt < 0:
        side = "buy"
    elif amount < 0 and base_amt > 0:
        side = "sell"
    else:
        return None
    return {"side": side, "mint": mint, "token_amount": abs(amount), "base_mint": base_mint,
            "base_amount": abs(base_amt), "time": tx.get("blockTime"),
            "sig": tx["transaction"]["signatures"][0],
            "pre_token": pre.get(mint, 0.0)}


_sol_px = [0.0, 0.0]


def base_to_usd(base_mint, amount):
    if base_mint in (USDC_MINT, USDT_MINT):
        return amount
    if time.time() - _sol_px[1] > 60:
        from src.rbi.data.solana_data import gt_price
        _sol_px[:] = [gt_price(SOL_MINT), time.time()]
    return amount * _sol_px[0]
