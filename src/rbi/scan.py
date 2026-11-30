"""
Escaner de tokens de Solana: encuentra automaticamente QUE token y QUE estrategia funcionan.

1. Toma los tokens del momento en GeckoTerminal (trending y/o los de mas volumen)
2. Los pasa por el filtro anti-rug (liquidez, volumen, mint/freeze authority, honeypot, top 10)
3. Le hace backtest a cada token que pasa, con todas las estrategias de Solana
4. Te muestra un ranking: las combinaciones token + estrategia que pasaron el backtest

Uso:
    python -m src.rbi.scan                      # 10 tokens trending
    python -m src.rbi.scan --top 20 --source volume
    python -m src.rbi.scan --source both --strategy trend_pullback
    python -m src.rbi.scan --tokens MINT1 MINT2  # tu propia lista

Con el limite gratis de GeckoTerminal tarda ~30 segundos por token.
"""
import argparse
import time
import warnings

import pandas as pd

from src.rbi.backtest.run_backtest import RESULTS_DIR, TIMEFRAMES_SOL, run_one, stats_row
from src.rbi.backtest.strategies import SOLANA_STRATEGIES
from src.rbi.data import ohlcv
from src.rbi.data.solana_data import gt_get
from src.rbi.incubate.sol_funcs import MAX_TOP10_HOLDER_PCT, MIN_LIQUIDITY_USD, token_safety

warnings.filterwarnings("ignore")

# no son memecoins: monedas base y stablecoins
SKIP = {
    "So11111111111111111111111111111111111111112",   # SOL
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
}
MIN_TIMEFRAMES_PASS = 2


def discover(source="trending", top=10):
    """Lista de (mint, nombre) de los tokens del momento, sin repetir y sin SOL/stablecoins."""
    paths = {"trending": ["/networks/solana/trending_pools"],
             "volume": ["/networks/solana/pools?sort=h24_volume_usd_desc"],
             "both": ["/networks/solana/trending_pools", "/networks/solana/pools?sort=h24_volume_usd_desc"]}[source]
    found = {}
    for path in paths:
        for page in (1, 2, 3):
            sep = "&" if "?" in path else "?"
            for p in gt_get(f"{path}{sep}page={page}").get("data", []):
                names = p["attributes"]["name"].split(" / ")
                for i, side in enumerate(("base_token", "quote_token")):
                    mint = p["relationships"][side]["data"]["id"].split("_", 1)[1]
                    if mint not in SKIP:
                        found.setdefault(mint, names[min(i, len(names) - 1)])
                        break
                if len(found) >= top:
                    return list(found.items())
    return list(found.items())


def backtest_token(mint, strategies, commission):
    rows = []
    for tf, days in TIMEFRAMES_SOL.items():
        data = ohlcv.fetch_solana(mint, tf, days)
        if len(data) < 100:
            continue
        for name in strategies:
            _, s = run_one(name, data, 100_000, commission, optimize=False)
            rows.append(stats_row(name, tf, data, s))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", choices=["trending", "volume", "both"], default="trending")
    ap.add_argument("--top", type=int, default=10, help="cuantos tokens revisar")
    ap.add_argument("--tokens", nargs="+", help="lista propia de mints (ignora --source)")
    ap.add_argument("--strategy", choices=SOLANA_STRATEGIES, help="por defecto: todas")
    ap.add_argument("--commission", type=float, default=0.005, help="costo por lado (fees + slippage)")
    args = ap.parse_args()

    strategies = [args.strategy] if args.strategy else SOLANA_STRATEGIES
    tokens = [(m, m[:6]) for m in args.tokens] if args.tokens else discover(args.source, args.top)
    print(f"Revisando {len(tokens)} tokens con {len(strategies)} estrategias "
          f"(filtro: liquidez >= ${MIN_LIQUIDITY_USD:,}, top10 <= {MAX_TOP10_HOLDER_PCT}%)\n")

    all_rows, t0 = [], time.time()
    for i, (mint, name) in enumerate(tokens, 1):
        safe, why = token_safety(mint)
        if not safe:
            print(f"[{i}/{len(tokens)}] {name:<14} RECHAZADO: {why}")
            continue
        rows = None
        for attempt in range(2):
            try:
                rows = backtest_token(mint, strategies, args.commission)
                break
            except Exception as e:
                if attempt == 0 and "rate limit" in str(e):
                    print(f"[{i}/{len(tokens)}] {name:<14} limite de GeckoTerminal: espero 60s y reintento...")
                    time.sleep(60)
                    continue
                print(f"[{i}/{len(tokens)}] {name:<14} error bajando datos: {e}")
        if rows is None:
            continue
        if not rows:
            print(f"[{i}/{len(tokens)}] {name:<14} muy nuevo (menos de 100 velas): se salta")
            continue
        for r in rows:
            r.update(token=name, mint=mint)
        all_rows.extend(rows)
        best = max(rows, key=lambda r: r["return_pct"])
        print(f"[{i}/{len(tokens)}] {name:<14} ok | mejor: {best['strategy']} {best['timeframe']} "
              f"{best['return_pct']:+.1f}% ({best['trades']} trades) | buy&hold {best['buy_hold_pct']:+.1f}%")

    if not all_rows:
        print("\nNingun token paso el filtro anti-rug o tuvo suficientes datos.")
        return
    df = pd.DataFrame(all_rows)
    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"scan_{time.strftime('%Y%m%d_%H%M')}.csv"
    df.to_csv(out, index=False)

    g = (df.groupby(["token", "mint", "strategy"])
           .agg(pasa=("pass", "sum"), timeframes=("pass", "size"), ret_prom=("return_pct", "mean"),
                trades=("trades", "sum"), buy_hold=("buy_hold_pct", "mean"))
           .reset_index().sort_values(["pasa", "ret_prom"], ascending=False))
    pd.set_option("display.width", 200)
    pd.set_option("display.float_format", "{:.2f}".format)
    winners = g[g["pasa"] >= MIN_TIMEFRAMES_PASS]
    print(f"\n=== Ranking (top 15 de {len(g)} combinaciones token + estrategia) ===")
    print(g.drop(columns="mint").head(15).to_string(index=False))
    print(f"\nDetalle completo en {out}  ({time.time() - t0:.0f}s)")

    if winners.empty:
        print(f"\nNinguna combinacion paso en >= {MIN_TIMEFRAMES_PASS} timeframes. No incubes nada todavia:"
              "\nprueba otra vez mas tarde, con --source volume, o con mas tokens (--top 20).")
    else:
        print(f"\n=== PASAN (>= {MIN_TIMEFRAMES_PASS} timeframes) -> candidatas para incubar con $10 ===")
        for _, r in winners.iterrows():
            print(f"  {r['token']}: {r['strategy']}\n"
                  f"    python -m src.rbi.incubate.bot --token {r['mint']} --strategy {r['strategy']}")


if __name__ == "__main__":
    main()
