"""
¿El filtro de IA ayuda o estorba?

Lee incubate/ai_decisions.csv y compara que paso con el precio N horas despues de:
  - señales que la IA APROBO (el bot entro)
  - señales que la IA RECHAZO (el bot no entro)
Si las rechazadas rinden igual o mejor que las aprobadas, el agente no esta aportando: apagalo.

Uso:
    python -m src.rbi.incubate.ai_report --hours 24
"""
import argparse

from dotenv import load_dotenv

import pandas as pd

from src.rbi.agents_bridge import load_decisions
from src.rbi.data import ohlcv


def forward_returns(dec, hours, price_source=None):
    out = []
    for coin, g in dec.groupby("coin"):
        if price_source:
            prices = price_source(coin)
        elif len(coin) > 20:   # mint de Solana
            prices = ohlcv.fetch_birdeye(coin, "1h", days=60)
        else:
            prices = ohlcv.fetch_hyperliquid(coin, "1h", days=60)
        close = prices["Close"]
        close.index = close.index.tz_localize(None) if close.index.tz else close.index
        for _, r in g.iterrows():
            t0 = r["time"].tz_localize(None) if r["time"].tzinfo else r["time"]
            later = close[close.index >= t0 + pd.Timedelta(hours=hours)]
            if later.empty:
                continue  # aun no pasaron N horas
            out.append({**r, "fwd_ret_pct": (later.iloc[0] / r["price"] - 1) * 100})
    return pd.DataFrame(out)


def main():
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=24)
    args = ap.parse_args()
    dec = load_decisions()
    dec = dec[dec["signal"] == "buy"] if not dec.empty else dec
    if dec.empty:
        print("Todavia no hay decisiones de IA. Corre el bot con AI_CONFIRM = True.")
        return
    res = forward_returns(dec, args.hours)
    if res.empty:
        print(f"Hay {len(dec)} decisiones pero ninguna tiene {args.hours}h de antiguedad todavia.")
        return
    summary = res.groupby("taken")["fwd_ret_pct"].agg(["count", "mean", "median"]).round(3)
    summary.index = summary.index.map({True: "IA aprobo (entro)", False: "IA rechazo"})
    print(f"Retorno {args.hours}h despues de cada señal BUY:\n{summary}")
    if len(summary) == 2:
        diff = summary["mean"].iloc[list(summary.index).index("IA aprobo (entro)")] - \
               summary["mean"].iloc[list(summary.index).index("IA rechazo")]
        verdict = "la IA AYUDA" if diff > 0 else "la IA NO ayuda -> considera AI_CONFIRM = False"
        print(f"\nDiferencia aprobadas - rechazadas: {diff:+.3f}%  => {verdict}")
        if res.shape[0] < 30:
            print("(menos de 30 señales: muestra pequeña, no saques conclusiones todavia)")


if __name__ == "__main__":
    main()
