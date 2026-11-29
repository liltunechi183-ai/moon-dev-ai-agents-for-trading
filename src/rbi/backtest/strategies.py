"""
Estrategias para backtesting.py.

Cada estrategia del backlog de research se convierte en una clase aqui.
Las mismas reglas (signal()) se reutilizan en el bot de incubacion, asi lo que
pruebas en el backtest es exactamente lo que corre en vivo.
"""
import numpy as np
import pandas as pd
from backtesting import Strategy
from backtesting.lib import crossover


def sma(values, n):
    return pd.Series(values).rolling(n).mean().to_numpy()


def rsi(values, n=14):
    s = pd.Series(values)
    delta = s.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return (100 - 100 / (1 + up / down)).to_numpy()


def bbands_upper(values, n=20, k=2.0):
    s = pd.Series(values)
    return (s.rolling(n).mean() + k * s.rolling(n).std()).to_numpy()


class SmaCross(Strategy):
    """Idea #1: cruce de medias. Long cuando la rapida cruza encima de la lenta."""
    fast = 10
    slow = 30
    sl_pct = 0.03   # stop loss 3%
    tp_pct = 0.06   # take profit 6%

    def init(self):
        self.ma_fast = self.I(sma, self.data.Close, self.fast)
        self.ma_slow = self.I(sma, self.data.Close, self.slow)

    def next(self):
        price = self.data.Close[-1]
        if not self.position and crossover(self.ma_fast, self.ma_slow):
            self.buy(sl=price * (1 - self.sl_pct), tp=price * (1 + self.tp_pct))
        elif self.position and crossover(self.ma_slow, self.ma_fast):
            self.position.close()


class RsiMeanReversion(Strategy):
    """Idea #2: compra sobreventa (RSI bajo), vende cuando RSI vuelve arriba."""
    period = 14
    oversold = 30
    exit_level = 55
    sl_pct = 0.04

    def init(self):
        self.rsi = self.I(rsi, self.data.Close, self.period)

    def next(self):
        price = self.data.Close[-1]
        if not self.position and self.rsi[-1] < self.oversold:
            self.buy(sl=price * (1 - self.sl_pct))
        elif self.position and self.rsi[-1] > self.exit_level:
            self.position.close()


class BollingerBreakout(Strategy):
    """Idea #3: cierre encima de la banda superior = entrada; sale bajo la media."""
    n = 20
    k = 2.0
    sl_pct = 0.03

    def init(self):
        self.upper = self.I(bbands_upper, self.data.Close, self.n, self.k)
        self.mid = self.I(sma, self.data.Close, self.n)

    def next(self):
        price = self.data.Close[-1]
        if not self.position and price > self.upper[-1]:
            self.buy(sl=price * (1 - self.sl_pct))
        elif self.position and price < self.mid[-1]:
            self.position.close()


STRATEGIES = {
    "sma_cross": SmaCross,
    "rsi_mr": RsiMeanReversion,
    "bb_breakout": BollingerBreakout,
}


# ---- Señal en vivo (la usa el bot de incubacion) ----
def live_signal(name, close: pd.Series, params=None):
    """Devuelve 'buy', 'sell' o None usando las MISMAS reglas que el backtest."""
    cls = STRATEGIES[name]
    p = {k: getattr(cls, k) for k in dir(cls) if not k.startswith("_")
         and isinstance(getattr(cls, k), (int, float))}
    p.update(params or {})
    c = close.to_numpy()

    if name == "sma_cross":
        f, s = sma(c, p["fast"]), sma(c, p["slow"])
        if f[-2] <= s[-2] and f[-1] > s[-1]:
            return "buy"
        if f[-2] >= s[-2] and f[-1] < s[-1]:
            return "sell"
    elif name == "rsi_mr":
        r = rsi(c, int(p["period"]))
        if r[-1] < p["oversold"]:
            return "buy"
        if r[-1] > p["exit_level"]:
            return "sell"
    elif name == "bb_breakout":
        up, mid = bbands_upper(c, int(p["n"]), p["k"]), sma(c, int(p["n"]))
        if c[-1] > up[-1]:
            return "buy"
        if c[-1] < mid[-1]:
            return "sell"
    return None
