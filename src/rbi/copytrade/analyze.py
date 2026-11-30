"""
Analiza una wallet ANTES de copiarla: ¿gana dinero de verdad?

Revisa sus ultimas transacciones, se queda solo con las que ella misma firmo (sus trades),
y calcula por token: cuanto compro, cuanto vendio, ganancia realizada y lo que aun tiene.

Uso:
    python -m src.rbi.copytrade.analyze 9SbpRzApy9ruStXLPXNsAqEHKrF3jPKLxSEyQ9monnsB
    python -m src.rbi.copytrade.analyze <WALLET> --limit 3000     # mas historia (mas lento)

Con el RPC publico de Solana tarda ~1 minuto por cada 150 transacciones. Con un RPC gratis
de Helius en .env (RPC_ENDPOINT) es mucho mas rapido.
"""
import argparse
import datetime as dt
import time
from collections import defaultdict

import pandas as pd

from src.rbi.copytrade.swaps import Rpc, base_to_usd, parse_swap

RESULTS = __import__("pathlib").Path(__file__).parent / "results"


def fetch_trades(wallet, limit, rpc=None, progress=True):
    rpc = rpc or Rpc()
    sigs, before = [], None
    while len(sigs) < limit:
        batch = rpc.signatures(wallet, limit=min(1000, limit - len(sigs)), before=before)
        if not batch:
            break
        sigs += [s for s in batch if not s.get("err")]
        before = batch[-1]["signature"]
        if len(batch) < 1000:
            break
    trades, t0 = [], time.time()
    for n, s in enumerate(sigs, 1):
        sw = parse_swap(rpc.transaction(s["signature"]), wallet)
        if sw:
            sw["usd"] = base_to_usd(sw["base_mint"], sw["base_amount"])
            trades.append(sw)
        if progress and n % 100 == 0:
            print(f"  {n}/{len(sigs)} transacciones revisadas, {len(trades)} trades encontrados "
                  f"({time.time() - t0:.0f}s)")
    return sigs, trades


def summarize(trades, price_fn=None):
    """Tabla por token: compras, ventas, ganancia realizada y valor de lo que queda."""
    if price_fn is None:
        from src.rbi.incubate.sol_funcs import sol_price
        price_fn = sol_price
    pos = defaultdict(lambda: {"buys": 0, "sells": 0, "usd_in": 0.0, "usd_out": 0.0,
                               "tok_in": 0.0, "tok_out": 0.0})
    for t in sorted(trades, key=lambda t: t["time"] or 0):
        p = pos[t["mint"]]
        if t["side"] == "buy":
            p["buys"] += 1; p["usd_in"] += t["usd"]; p["tok_in"] += t["token_amount"]
        else:
            p["sells"] += 1; p["usd_out"] += t["usd"]; p["tok_out"] += t["token_amount"]
    rows = []
    for mint, p in pos.items():
        held = max(p["tok_in"] - p["tok_out"], 0.0)
        try:
            px = price_fn(mint) if held > 0 else 0.0
        except Exception:
            px = 0.0
        avg_cost = p["usd_in"] / p["tok_in"] if p["tok_in"] else None
        # ganancia realizada: ventas menos el costo promedio de lo vendido (solo si vimos la compra)
        realized = p["usd_out"] - (p["tok_out"] * avg_cost) if avg_cost else None
        rows.append({"mint": mint, "compras": p["buys"], "ventas": p["sells"],
                     "usd_compras": round(p["usd_in"], 2), "usd_ventas": round(p["usd_out"], 2),
                     "ganancia_realizada": None if realized is None else round(realized, 2),
                     "valor_actual": round(held * px, 2),
                     "pnl_total": None if avg_cost is None else round(p["usd_out"] + held * px - p["usd_in"], 2)})
    return pd.DataFrame(rows).sort_values("usd_compras", ascending=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wallet")
    ap.add_argument("--limit", type=int, default=1000, help="cuantas transacciones revisar")
    args = ap.parse_args()
    from dotenv import load_dotenv
    load_dotenv()

    print(f"Analizando {args.wallet} (ultimas {args.limit} transacciones)...")
    sigs, trades = fetch_trades(args.wallet, args.limit)
    if not sigs:
        print("La wallet no tiene transacciones.")
        return
    t_first = min(s["blockTime"] for s in sigs if s.get("blockTime"))
    t_last = max(s["blockTime"] for s in sigs if s.get("blockTime"))
    days = max((t_last - t_first) / 86400, 1 / 24)
    print(f"\nPeriodo: {dt.datetime.fromtimestamp(t_first, dt.UTC):%Y-%m-%d} a "
          f"{dt.datetime.fromtimestamp(t_last, dt.UTC):%Y-%m-%d} ({days:.1f} dias)")
    print(f"Transacciones: {len(sigs)} | trades firmados por la wallet: {len(trades)} "
          f"({len(trades) / days:.1f} por dia)")
    if not trades:
        print("No encontre compras/ventas firmadas por esta wallet en ese periodo.")
        return

    df = summarize(trades)
    RESULTS.mkdir(exist_ok=True)
    pd.DataFrame(trades).to_csv(RESULTS / f"trades_{args.wallet[:8]}.csv", index=False)
    df.to_csv(RESULTS / f"resumen_{args.wallet[:8]}.csv", index=False)
    pd.set_option("display.width", 200)
    show = df.copy(); show["mint"] = show["mint"].str[:10] + "..."
    print("\n" + show.head(20).to_string(index=False))

    known = df.dropna(subset=["pnl_total"])
    buys = sum(t["usd"] for t in trades if t["side"] == "buy")
    print(f"\nCompro ${buys:,.0f} en {df['compras'].sum()} compras de {len(df)} tokens")
    if not known.empty:
        tot = known["pnl_total"].sum()
        winners = (known["pnl_total"] > 0).sum()
        print(f"PnL estimado (tokens donde vimos la compra): ${tot:,.0f} "
              f"| tokens ganadores: {winners}/{len(known)}")
    print("\nOJO: es una estimacion. Solo cubre el periodo revisado; si la wallet compro antes,"
          "\nesas compras no aparecen. Revisa mas historia con --limit 3000 antes de decidir.")
    print(f"Detalle: {RESULTS}/trades_{args.wallet[:8]}.csv")


if __name__ == "__main__":
    main()
