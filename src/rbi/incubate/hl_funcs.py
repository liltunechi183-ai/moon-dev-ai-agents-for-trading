"""
Funciones de HyperLiquid para el bot de incubacion (estilo "nice_funcs").

  get_position()            -> posicion actual (size, entry, pnl)
  cancel_all_orders()       -> cancela todo antes de abrir
  round_size()/round_price()-> ajuste de decimales (todo float)
  limit_order()/market_order()
  open_order_deluxe()       -> entrada + stop loss (+ take profit) en una sola llamada
  get_ohlcv()               -> velas para calcular la señal

PaperExchange simula todo para DRY_RUN (sin dinero real).
"""
import os
import time

import pandas as pd

MIN_ORDER_USD = 10  # minimo de HyperLiquid


class HyperLiquid:
    def __init__(self, secret_key=None, account_address=None, testnet=False):
        from eth_account import Account
        from hyperliquid.exchange import Exchange
        from hyperliquid.info import Info
        from hyperliquid.utils import constants

        url = constants.TESTNET_API_URL if testnet else constants.MAINNET_API_URL
        secret_key = secret_key or os.environ["HL_SECRET_KEY"]
        wallet = Account.from_key(secret_key)
        self.address = account_address or os.getenv("HL_ACCOUNT_ADDRESS") or wallet.address
        self.info = Info(url, skip_ws=True)
        self.exchange = Exchange(wallet, url, account_address=self.address)
        self._sz_decimals = {a["name"]: a["szDecimals"] for a in self.info.meta()["universe"]}

    # ---------- decimales ----------
    def round_size(self, coin, size):
        return round(float(size), self._sz_decimals[coin])

    def round_price(self, coin, price):
        # Perps: max 5 cifras significativas y max (6 - szDecimals) decimales
        price = float(f"{float(price):.5g}")
        return round(price, max(0, 6 - self._sz_decimals[coin]))

    # ---------- datos ----------
    def get_price(self, coin):
        return float(self.info.all_mids()[coin])

    def get_ohlcv(self, coin, timeframe="1h", bars=200):
        tf_ms = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}[timeframe] * 1000
        end = int(time.time() * 1000)
        candles = self.info.candles_snapshot(coin, timeframe, end - bars * tf_ms, end)
        df = pd.DataFrame(candles)
        df.index = pd.to_datetime(df["t"], unit="ms")
        df = df.rename(columns={"o": "Open", "h": "High", "l": "Low", "c": "Close", "v": "Volume"})[
            ["Open", "High", "Low", "Close", "Volume"]].astype(float)
        try:  # funding para la estrategia funding_fade
            from src.rbi.data.ohlcv import add_funding
            f = pd.DataFrame(self.info.funding_history(coin, end - bars * tf_ms - 30 * 86_400_000, end))
            if not f.empty:
                fs = pd.Series(f["fundingRate"].astype(float).values,
                               index=pd.to_datetime(f["time"], unit="ms"), name="Funding")
                df = add_funding(df, fs)
        except Exception:
            pass
        return df

    def get_account_value(self):
        return float(self.info.user_state(self.address)["marginSummary"]["accountValue"])

    # ---------- posicion y ordenes ----------
    def get_position(self, coin):
        """Devuelve dict(in_pos, size, entry_px, pnl_pct, is_long)."""
        for p in self.info.user_state(self.address)["assetPositions"]:
            pos = p["position"]
            if pos["coin"] == coin and float(pos["szi"]) != 0:
                size = float(pos["szi"])
                return {"in_pos": True, "size": size, "entry_px": float(pos["entryPx"]),
                        "pnl_pct": float(pos["returnOnEquity"]) * 100, "is_long": size > 0}
        return {"in_pos": False, "size": 0.0, "entry_px": 0.0, "pnl_pct": 0.0, "is_long": None}

    def cancel_all_orders(self, coin=None):
        orders = self.info.open_orders(self.address)
        for o in orders:
            if coin is None or o["coin"] == coin:
                self.exchange.cancel(o["coin"], o["oid"])
        return len(orders)

    def limit_order(self, coin, is_buy, size, price, reduce_only=False):
        return self.exchange.order(coin, is_buy, self.round_size(coin, size),
                                   self.round_price(coin, price), {"limit": {"tif": "Gtc"}}, reduce_only)

    def market_order(self, coin, is_buy, size, slippage=0.01):
        return self.exchange.market_open(coin, is_buy, self.round_size(coin, size), None, slippage)

    def close_position(self, coin):
        return self.exchange.market_close(coin)

    def _trigger(self, coin, is_buy, size, trigger_px, kind):
        px = self.round_price(coin, trigger_px)
        return self.exchange.order(coin, is_buy, self.round_size(coin, size), px,
                                   {"trigger": {"triggerPx": px, "isMarket": True, "tpsl": kind}},
                                   reduce_only=True)

    def open_order_deluxe(self, coin, is_buy, size, entry_px=None, sl_px=None, tp_px=None):
        """Entrada (limit si das entry_px, si no market) + SL y TP como ordenes trigger reduce-only."""
        res = {"entry": self.limit_order(coin, is_buy, size, entry_px) if entry_px
               else self.market_order(coin, is_buy, size)}
        if sl_px:
            res["sl"] = self._trigger(coin, not is_buy, size, sl_px, "sl")
        if tp_px:
            res["tp"] = self._trigger(coin, not is_buy, size, tp_px, "tp")
        return res


class PaperExchange:
    """Simulador para DRY_RUN: misma interfaz, sin dinero real. Usa un feed de precios."""

    def __init__(self, price_feed, start_balance=100.0):
        self.feed = price_feed      # callable(coin) -> DataFrame OHLCV
        self.balance = start_balance
        self.pos = {}
        self.orders = []
        self.log = []

    def round_size(self, coin, size):
        return round(float(size), 5)

    def round_price(self, coin, price):
        return float(f"{float(price):.5g}")

    def get_ohlcv(self, coin, timeframe="1h", bars=200):
        return self.feed(coin)

    def get_price(self, coin):
        return float(self.feed(coin)["Close"].iloc[-1])

    def get_account_value(self):
        v = self.balance
        for coin, p in self.pos.items():
            v += p["size"] * (self.get_price(coin) - p["entry_px"])
        return v

    def _check_triggers(self, coin):
        px = self.get_price(coin)
        for o in list(self.orders):
            if o["coin"] != coin or coin not in self.pos:
                continue
            hit = (o["kind"] == "sl" and px <= o["px"]) or (o["kind"] == "tp" and px >= o["px"])
            if hit:
                self.log.append(f"{o['kind'].upper()} ejecutado @ {px:.6g}")
                self.close_position(coin)

    def get_position(self, coin):
        self._check_triggers(coin)
        p = self.pos.get(coin)
        if not p:
            return {"in_pos": False, "size": 0.0, "entry_px": 0.0, "pnl_pct": 0.0, "is_long": None}
        pnl = (self.get_price(coin) / p["entry_px"] - 1) * 100 * (1 if p["size"] > 0 else -1)
        return {"in_pos": True, "size": p["size"], "entry_px": p["entry_px"],
                "pnl_pct": pnl, "is_long": p["size"] > 0}

    def cancel_all_orders(self, coin=None):
        n = len(self.orders)
        self.orders = [o for o in self.orders if coin and o["coin"] != coin]
        return n

    def open_order_deluxe(self, coin, is_buy, size, entry_px=None, sl_px=None, tp_px=None):
        px = entry_px or self.get_price(coin)
        self.pos[coin] = {"size": size if is_buy else -size, "entry_px": px}
        if sl_px:
            self.orders.append({"coin": coin, "kind": "sl", "px": sl_px})
        if tp_px:
            self.orders.append({"coin": coin, "kind": "tp", "px": tp_px})
        self.log.append(f"{'BUY' if is_buy else 'SELL'} {size} {coin} @ {px:.6g} SL={sl_px} TP={tp_px}")
        return {"status": "paper"}

    def close_position(self, coin):
        p = self.pos.pop(coin, None)
        if p:
            self.balance += p["size"] * (self.get_price(coin) - p["entry_px"])
            self.log.append(f"CLOSE {coin} @ {self.get_price(coin):.6g}")
        self.cancel_all_orders(coin)
