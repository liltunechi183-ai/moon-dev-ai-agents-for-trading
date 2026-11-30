"""
Estrategias del sistema RBI.

Cada estrategia define sus reglas UNA sola vez en `signals(df, p)`, que devuelve
una serie con +1 (entrar long), -1 (salir) o 0 (nada) por vela.
- El backtest (backtesting.py) usa esa serie vela por vela.
- El bot de incubacion usa la ultima vela de esa misma serie (live_signal).
Asi lo que pruebas en el backtest es exactamente lo que corre en vivo.

Para agregar una idea nueva del backlog:
  1. Escribe una funcion signals_xxx(df, p)
  2. Crea una clase que herede de SignalStrategy con sus parametros
  3. Agregala a STRATEGIES (y a OPT_GRIDS en run_backtest.py si quieres optimizarla)
"""
import numpy as np
import pandas as pd
from backtesting import Strategy


# ------------------------- indicadores -------------------------
def sma(s, n):
    return s.rolling(n).mean()


def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(s, n=14):
    delta = s.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / down)


def atr(df, n=14):
    prev = df["Close"].shift()
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - prev).abs(),
                    (df["Low"] - prev).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()


def _cross_up(a, b):
    return (a > b) & (a.shift() <= b.shift())


def _out(buy, sell):
    return pd.Series(np.where(buy, 1, np.where(sell, -1, 0)), index=buy.index)


# ------------------------- reglas (una por idea) -------------------------
def signals_sma_cross(df, p):
    """Idea #1: cruce de medias."""
    f, s = sma(df["Close"], p["fast"]), sma(df["Close"], p["slow"])
    return _out(_cross_up(f, s), _cross_up(s, f))


def signals_rsi_mr(df, p):
    """Idea #2: compra sobreventa, vende al recuperar."""
    r = rsi(df["Close"], p["period"])
    return _out(r < p["oversold"], r > p["exit_level"])


def signals_bb_breakout(df, p):
    """Idea #3: cierre encima de la banda superior de Bollinger."""
    c = df["Close"]
    mid = sma(c, p["n"])
    upper = mid + p["k"] * c.rolling(p["n"]).std()
    return _out(c > upper, c < mid)


def signals_funding_fade(df, p):
    """Idea #4: funding muy negativo = shorts amontonados -> long hasta que se normalice.
    Necesita la columna 'Funding' (la agrega ohlcv.fetch_hyperliquid)."""
    if "Funding" not in df:
        return pd.Series(0, index=df.index)
    f = df["Funding"]
    z = (f - f.rolling(p["lookback"]).mean()) / f.rolling(p["lookback"]).std()
    trend_ok = df["Close"] > sma(df["Close"], p["trend"])  # no comprar en caida libre
    return _out((z < -p["z_entry"]) & trend_ok, z > p["z_exit"])


def signals_ai_agent_rules(df, p):
    """Idea #5: las reglas que el AI Trading Agent (src/agents/trading_agent.py) le pide
    analizar a Claude: precio vs MA20/MA40, RSI y volumen. Version determinista para
    poder hacer backtest (no se puede backtestear la IA vela por vela)."""
    c, v = df["Close"], df["Volume"]
    ma20, ma40, r = sma(c, 20), sma(c, 40), rsi(c, 14)
    vol_up = v > p["vol_mult"] * sma(v, 20)
    buy = (c > ma20) & (ma20 > ma40) & r.between(p["rsi_lo"], p["rsi_hi"]) & vol_up
    sell = (c < ma40) | (r > p["rsi_exit"])
    return _out(buy, sell)


def signals_sd_zones(df, p):
    """Idea #6: zonas de oferta/demanda (como supply_demand_zones() en nice_funcs).
    Compra al tocar la zona de demanda (minimo de N velas), vende en la de oferta."""
    lo = df["Low"].shift(2).rolling(p["window"]).min()       # excluye las 2 ultimas, igual que nice_funcs
    hi = df["High"].shift(2).rolling(p["window"]).max()
    band = (hi - lo) * p["zone_pct"]
    c = df["Close"]
    return _out(c <= lo + band, c >= hi - band)


def signals_donchian(df, p):
    """Idea #7: breakout dinamico (breakout_entry de bot.py pero sin precio fijo):
    compra al romper el maximo de N velas, sale al perder el minimo de N/2."""
    hi = df["High"].shift().rolling(p["entry_n"]).max()
    lo = df["Low"].shift().rolling(p["exit_n"]).min()
    return _out(df["Close"] > hi, df["Close"] < lo)


def signals_macd_trend(df, p):
    """Idea #8: MACD cruza su señal, solo a favor de la tendencia (EMA 200)."""
    c = df["Close"]
    macd = ema(c, p["fast"]) - ema(c, p["slow"])
    sig = ema(macd, p["signal"])
    trend = c > ema(c, p["trend"])
    return _out(_cross_up(macd, sig) & trend, _cross_up(sig, macd))


# ---------- estrategias para memecoins (se mueven distinto que BTC) ----------
def signals_volume_breakout(df, p):
    """Idea #9: explosion de volumen + rompe el maximo reciente = entra la ola de compradores.
    Sale si pierde la EMA rapida (el trailing stop protege la ganancia)."""
    c, v = df["Close"], df["Volume"]
    hi = df["High"].shift().rolling(p["lookback"]).max()
    vol_spike = v > p["vol_mult"] * v.shift().rolling(p["vol_window"]).mean()
    return _out((c > hi) & vol_spike, c < ema(c, p["ema_exit"]))


def signals_trend_pullback(df, p):
    """Idea #10: en tendencia alcista (EMA rapida > lenta), compra cuando el RSI baja y
    vuelve a subir (compra el "dip"). Sale cuando se rompe la tendencia."""
    c = df["Close"]
    fast, slow, r = ema(c, p["fast"]), ema(c, p["slow"]), rsi(c, 14)
    uptrend = fast > slow
    dip_bounce = (r > p["rsi_bounce"]) & (r.shift().rolling(3).min() < p["rsi_dip"])
    return _out(uptrend & dip_bounce, _cross_up(slow, fast))


def signals_vwap_reclaim(df, p):
    """Idea #11: el precio recupera el VWAP (precio promedio pesado por volumen) con volumen.
    El VWAP es el "precio justo" que usan muchos traders de memecoins."""
    c, v = df["Close"], df["Volume"]
    typical = (df["High"] + df["Low"] + c) / 3
    vwap = (typical * v).rolling(p["window"]).sum() / v.rolling(p["window"]).sum()
    vol_ok = v > v.rolling(p["window"]).mean()
    return _out(_cross_up(c, vwap) & vol_ok, c < vwap * (1 - p["exit_buffer"]))


# ------------------------- motor comun -------------------------
class SignalStrategy(Strategy):
    rules = None          # funcion signals_xxx
    sl_pct = 0.03         # stop loss
    tp_pct = 0.0          # take profit (0 = sin TP)
    use_atr_stop = False  # si True, SL = atr_mult * ATR
    atr_mult = 2.0
    trail_pct = 0.0       # trailing stop: el SL sube con el precio (0 = desactivado)

    @classmethod
    def params(cls):
        # bool es subclase de int, asi que use_atr_stop tambien entra
        return {k: getattr(cls, k) for k in dir(cls)
                if not k.startswith("_") and isinstance(getattr(cls, k), (int, float))}

    def init(self):
        p = {k: getattr(self, k) for k in self.params()}
        df = self.data.df
        self.sig = self.I(lambda: type(self).rules(df, p).to_numpy(), name="signal", plot=False)
        self.atr = self.I(lambda: atr(df).to_numpy(), name="ATR", plot=False)

    def next(self):
        price = self.data.Close[-1]
        if not self.position and self.sig[-1] == 1:
            if self.use_atr_stop and not np.isnan(self.atr[-1]):
                sl = price - self.atr_mult * self.atr[-1]
            else:
                sl = price * (1 - self.sl_pct)
            tp = price * (1 + self.tp_pct) if self.tp_pct else None
            self.buy(sl=sl, tp=tp)
        elif self.position and self.sig[-1] == -1:
            self.position.close()
        elif self.position and self.trail_pct:
            # trailing stop: sube el SL a (maximo desde la entrada) * (1 - trail_pct), nunca lo baja
            for t in self.trades:
                high = self.data.High[-(len(self.data) - t.entry_bar):].max()
                new_sl = high * (1 - self.trail_pct)
                if t.sl is None or new_sl > t.sl:
                    t.sl = new_sl


def _make(name, rules, **params):
    return type(name, (SignalStrategy,), {"rules": staticmethod(rules), **params})


SmaCross = _make("SmaCross", signals_sma_cross, fast=10, slow=30, tp_pct=0.06)
RsiMeanReversion = _make("RsiMeanReversion", signals_rsi_mr, period=14, oversold=30,
                         exit_level=55, sl_pct=0.04)
BollingerBreakout = _make("BollingerBreakout", signals_bb_breakout, n=20, k=2.0)
FundingFade = _make("FundingFade", signals_funding_fade, lookback=168, z_entry=2.0,
                    z_exit=0.0, trend=50, sl_pct=0.04)
AiAgentRules = _make("AiAgentRules", signals_ai_agent_rules, vol_mult=1.2, rsi_lo=50,
                     rsi_hi=70, rsi_exit=75, tp_pct=0.06)
SupplyDemandZones = _make("SupplyDemandZones", signals_sd_zones, window=48, zone_pct=0.1,
                          sl_pct=0.03)
Donchian = _make("Donchian", signals_donchian, entry_n=20, exit_n=10, use_atr_stop=True,
                 atr_mult=2.0)
MacdTrend = _make("MacdTrend", signals_macd_trend, fast=12, slow=26, signal=9, trend=200)
VolumeBreakout = _make("VolumeBreakout", signals_volume_breakout, lookback=20, vol_mult=3.0,
                       vol_window=20, ema_exit=9, sl_pct=0.08, trail_pct=0.12)
TrendPullback = _make("TrendPullback", signals_trend_pullback, fast=9, slow=21, rsi_dip=40,
                      rsi_bounce=45, sl_pct=0.08, trail_pct=0.10)
VwapReclaim = _make("VwapReclaim", signals_vwap_reclaim, window=48, exit_buffer=0.02,
                    sl_pct=0.06, trail_pct=0.10)

STRATEGIES = {
    "sma_cross": SmaCross,
    "rsi_mr": RsiMeanReversion,
    "bb_breakout": BollingerBreakout,
    "funding_fade": FundingFade,
    "ai_agent_rules": AiAgentRules,
    "sd_zones": SupplyDemandZones,
    "donchian": Donchian,
    "macd_trend": MacdTrend,
    # memecoins (con trailing stop)
    "volume_breakout": VolumeBreakout,
    "trend_pullback": TrendPullback,
    "vwap_reclaim": VwapReclaim,
}

# funding_fade necesita funding rates, que solo existen en perpetuos (HyperLiquid)
SOLANA_STRATEGIES = [k for k in STRATEGIES if k != "funding_fade"]


# ------------------------- señal en vivo -------------------------
def strategy_params(name, overrides=None):
    p = STRATEGIES[name].params()
    p.update(overrides or {})
    return p


def live_signal(name, df, params=None):
    """'buy', 'sell' o None para la ultima vela, con las MISMAS reglas del backtest.
    df: DataFrame OHLCV (columnas Open/High/Low/Close/Volume[, Funding])."""
    if isinstance(df, pd.Series):  # compatibilidad: solo cierres
        df = pd.DataFrame({"Open": df, "High": df, "Low": df, "Close": df, "Volume": 0})
    s = STRATEGIES[name].rules(df, strategy_params(name, params))
    return {1: "buy", -1: "sell"}.get(int(s.iloc[-1]), None)
