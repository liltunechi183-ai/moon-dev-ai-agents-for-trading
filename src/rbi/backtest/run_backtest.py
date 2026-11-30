"""
RBI paso 2: BACKTEST

Prueba cada estrategia con buenos datos en MULTIPLES timeframes usando backtesting.py.
Una estrategia "pasa" solo si es rentable y estable en varios timeframes, no en uno solo.

Uso:
    python -m src.rbi.backtest.run_backtest --token <MINT>        # token de Solana (GeckoTerminal gratis)
    python -m src.rbi.backtest.run_backtest                       # todas, datos HyperLiquid
    python -m src.rbi.backtest.run_backtest --strategy sma_cross --coin ETH
    python -m src.rbi.backtest.run_backtest --synthetic           # sin internet
    python -m src.rbi.backtest.run_backtest --optimize            # busca mejores parametros
"""
import argparse
import warnings
from pathlib import Path

import pandas as pd
from backtesting import Backtest

from src.rbi.backtest.strategies import SOLANA_STRATEGIES, STRATEGIES
from src.rbi.data import ohlcv

warnings.filterwarnings("ignore")
RESULTS_DIR = Path(__file__).parent / "results"

TIMEFRAMES = {"15m": 30, "1h": 120, "4h": 365}   # timeframe -> dias de historia
TIMEFRAMES_SOL = {"5m": 7, "15m": 30, "1h": 90}  # memecoins: viven poco, timeframes mas cortos

# Criterios para pasar a incubacion (ajustalos a tu gusto)
PASS_RULES = {"min_return_pct": 0, "min_sharpe": 0.5, "max_drawdown_pct": -25, "min_trades": 10}

OPT_GRIDS = {
    "sma_cross": dict(fast=range(5, 30, 5), slow=range(20, 100, 10),
                      constraint=lambda p: p.fast < p.slow),
    "rsi_mr": dict(oversold=range(20, 40, 5), exit_level=range(45, 75, 5)),
    "bb_breakout": dict(n=range(10, 40, 5), k=[1.5, 2.0, 2.5]),
    "funding_fade": dict(lookback=[72, 168, 336], z_entry=[1.5, 2.0, 2.5], z_exit=[0.0, 1.0]),
    "ai_agent_rules": dict(vol_mult=[1.0, 1.2, 1.5], rsi_lo=[45, 50, 55], rsi_exit=[70, 75, 80]),
    "sd_zones": dict(window=[24, 48, 96], zone_pct=[0.05, 0.1, 0.2], sl_pct=[0.02, 0.03, 0.05]),
    "donchian": dict(entry_n=[20, 40, 55], exit_n=[10, 20], atr_mult=[1.5, 2.0, 3.0]),
    "macd_trend": dict(fast=[8, 12], slow=[21, 26], trend=[100, 200]),
    "volume_breakout": dict(lookback=[10, 20, 40], vol_mult=[2.0, 3.0, 5.0], trail_pct=[0.08, 0.12, 0.2]),
    "trend_pullback": dict(fast=[5, 9], slow=[21, 34], trail_pct=[0.06, 0.1, 0.15]),
    "vwap_reclaim": dict(window=[24, 48, 96], trail_pct=[0.06, 0.1, 0.15]),
}


def get_data(coin, tf, days, synthetic, token=None):
    if synthetic:
        return ohlcv.synthetic(timeframe=tf, seed=sum(map(ord, tf)))
    if token:
        return ohlcv.fetch_solana(token, tf, days)
    return ohlcv.fetch_hyperliquid(coin, tf, days)


def run_one(name, data, cash, commission, optimize):
    bt = Backtest(data, STRATEGIES[name], cash=cash, commission=commission,
                  exclusive_orders=True, finalize_trades=True)
    if optimize:
        grid = dict(OPT_GRIDS[name])
        constraint = grid.pop("constraint", None)
        stats = bt.optimize(**grid, maximize="Sharpe Ratio", constraint=constraint)
    else:
        stats = bt.run()
    return bt, stats


def passed(row):
    return (row["return_pct"] > PASS_RULES["min_return_pct"]
            and (row["sharpe"] or 0) >= PASS_RULES["min_sharpe"]
            and row["max_dd_pct"] >= PASS_RULES["max_drawdown_pct"]
            and row["trades"] >= PASS_RULES["min_trades"])


def stats_row(name, tf, data, s):
    """Resume las estadisticas de backtesting.py en una fila de la tabla."""
    row = {"strategy": name, "timeframe": tf, "bars": len(data),
           "return_pct": round(s["Return [%]"], 2),
           "buy_hold_pct": round(s["Buy & Hold Return [%]"], 2),
           "sharpe": round(s["Sharpe Ratio"], 2) if pd.notna(s["Sharpe Ratio"]) and abs(s["Sharpe Ratio"]) < 100 else None,
           "max_dd_pct": round(s["Max. Drawdown [%]"], 2),
           "win_rate": round(s["Win Rate [%]"], 1) if pd.notna(s["Win Rate [%]"]) else None,
           "trades": int(s["# Trades"]),
           "params": str(s._strategy)}
    row["pass"] = passed(row)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", choices=list(STRATEGIES), help="por defecto: todas")
    ap.add_argument("--coin", default="BTC", help="HyperLiquid")
    ap.add_argument("--token", help="Solana: mint del token (datos gratis de GeckoTerminal)")
    ap.add_argument("--cash", type=float, default=100_000)
    ap.add_argument("--commission", type=float, default=None,
                    help="por lado. Defecto: 0.00045 HyperLiquid, 0.005 Solana (fees+slippage memecoins)")
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--optimize", action="store_true")
    ap.add_argument("--plot", action="store_true", help="guarda un HTML por prueba")
    args = ap.parse_args()
    if args.commission is None:
        args.commission = 0.005 if args.token else 0.00045
    if args.token:
        from dotenv import load_dotenv
        load_dotenv()
    label = args.token[:8] if args.token else args.coin
    timeframes = TIMEFRAMES_SOL if args.token else TIMEFRAMES

    RESULTS_DIR.mkdir(exist_ok=True)
    names = [args.strategy] if args.strategy else (SOLANA_STRATEGIES if args.token else list(STRATEGIES))
    rows = []
    for name in names:
        for tf, days in timeframes.items():
            try:
                data = get_data(args.coin, tf, days, args.synthetic, args.token)
            except Exception as e:
                raise SystemExit(f"No pude bajar datos ({e}).\n"
                                 "- Solana: revisa la direccion del token y tu internet (GeckoTerminal)\n"
                                 "- Sin internet/keys: usa --synthetic para probar")
            if len(data) < 100:
                print(f"{name} {tf}: solo {len(data)} velas, se salta (token muy nuevo?)")
                continue
            bt, s = run_one(name, data, args.cash, args.commission, args.optimize)
            row = stats_row(name, tf, data, s)
            rows.append(row)
            if args.plot:
                bt.plot(filename=str(RESULTS_DIR / f"{name}_{label}_{tf}.html"), open_browser=False)

    df = pd.DataFrame(rows)
    if df.empty:
        raise SystemExit("No hubo suficientes velas para ninguna prueba. Prueba otro token o --synthetic.")
    out = RESULTS_DIR / f"summary_{label}{'_synthetic' if args.synthetic else ''}.csv"
    df.to_csv(out, index=False)
    pd.set_option("display.width", 200)
    pd.set_option("display.float_format", "{:.2f}".format)
    print(df.drop(columns="params").to_string(index=False))
    print(f"\nResultados guardados en {out}")

    print("\n=== Veredicto (debe pasar en >= 2 de 3 timeframes) ===")
    for name, g in df.groupby("strategy"):
        ok = g["pass"].sum()
        verdict = "PASA -> incubar con tamaño minimo" if ok >= 2 else "NO PASA -> volver a research"
        print(f"{name:<14} {ok}/{len(g)} timeframes  {verdict}")


if __name__ == "__main__":
    main()
