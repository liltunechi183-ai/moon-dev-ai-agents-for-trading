"""
RBI paso 3: INCUBATE (incubar en un bot con tamaño minimo)

Checklist implementado:
  [x] Controles de riesgo (max perdida diaria, max tamaño, stop loss obligatorio)
  [x] Estrategia del backtest (mismas reglas via live_signal)
  [x] Entrada: limit o market (ENTRY_TYPE)
  [x] Revisar posicion y solo entrar si no hay -> get_position()
  [x] Cancelar todas las ordenes antes de abrir -> cancel_all_orders()
  [x] Ajuste de decimales en size y price (todo float) -> round_size()/round_price()
  [x] open_order_deluxe() para ordenes con SL
  [x] Loop while True con schedule cada minuto
  [x] DEBUG -> volver a normal (DRY_RUN / DEBUG abajo)
  [x] Lanzar con tamaño minimo ($10 es el minimo de HyperLiquid)
  [ ] Revisar a las primeras horas, luego cada 12 horas (eso lo haces tu; el bot loguea en bot_log.csv)
  [x] Opcional: confirmar cada entrada con el AI Trading Agent (AI_CONFIRM)

Uso:
    python -m src.rbi.incubate.bot                 # DRY_RUN (simulado), por defecto
    python -m src.rbi.incubate.bot --live          # dinero real: requiere HL_SECRET_KEY en .env
    python -m src.rbi.incubate.bot --once          # un solo ciclo (para probar)
    python -m src.rbi.incubate.bot --strategy donchian --ai   # otra estrategia + filtro IA
"""
import argparse
import csv
import time
from datetime import datetime, timezone
from pathlib import Path

import schedule

from src.rbi import agents_bridge
from src.rbi.backtest.strategies import STRATEGIES, live_signal
from src.rbi.incubate.hl_funcs import MIN_ORDER_USD, HyperLiquid, PaperExchange

# ===================== CONFIG =====================
COIN = "BTC"
STRATEGY = "sma_cross"          # la que paso el backtest
STRATEGY_PARAMS = {}            # pega aqui los params optimizados del backtest
TIMEFRAME = "1h"
USD_SIZE = 10                   # tamaño minimo ($10 minimo en HyperLiquid). Escala despacio.
ENTRY_TYPE = "limit"            # "limit" o "market"
LIMIT_OFFSET_PCT = 0.0005       # limit un poco por debajo del precio para ser maker
SL_PCT = 0.03                   # stop loss obligatorio
TP_PCT = 0.06                   # take profit (None para desactivar)
RUN_EVERY_SECONDS = 60          # loop cada minuto

# ---- AI Trading Agent (src/agents/trading_agent.py) como filtro ----
AI_CONFIRM = False              # True = antes de entrar, el agente IA tambien debe decir BUY
AI_MIN_CONFIDENCE = 60          # confianza minima (%) del agente para aceptar la entrada

# ---- controles de riesgo ----
MAX_USD_SIZE = 50               # nunca mas que esto aunque cambies USD_SIZE por error
MAX_DAILY_LOSS_USD = 5          # si pierdes esto en el dia, el bot deja de abrir
MAX_LOSS_PCT_PER_POSITION = 5   # cierre de emergencia si la posicion pierde mas de esto
DEBUG = False                   # True = imprime todo. Vuelve a False antes de lanzar
LOG_FILE = Path(__file__).parent / "bot_log.csv"
# ==================================================


def log(event, **kw):
    row = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **kw}
    print(" | ".join(f"{k}={v}" for k, v in row.items()))
    new = not LOG_FILE.exists()
    with open(LOG_FILE, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["time", "event", "detail"])
        if new:
            w.writeheader()
        w.writerow({"time": row["time"], "event": event,
                    "detail": "; ".join(f"{k}={v}" for k, v in kw.items())})


class RiskManager:
    def __init__(self, ex):
        self.ex = ex
        self.day = datetime.now(timezone.utc).date()
        self.start_value = ex.get_account_value()

    def can_open(self):
        today = datetime.now(timezone.utc).date()
        if today != self.day:                     # reset diario
            self.day, self.start_value = today, self.ex.get_account_value()
        loss = self.start_value - self.ex.get_account_value()
        if loss >= MAX_DAILY_LOSS_USD:
            log("risk_block", detail=f"perdida diaria {loss:.2f} >= {MAX_DAILY_LOSS_USD}")
            return False
        return True

    @staticmethod
    def size_usd():
        if USD_SIZE < MIN_ORDER_USD:
            raise ValueError(f"USD_SIZE debe ser >= {MIN_ORDER_USD} (minimo HyperLiquid)")
        return min(USD_SIZE, MAX_USD_SIZE)


def bot_cycle(ex, risk):
    try:
        pos = ex.get_position(COIN)
        df = ex.get_ohlcv(COIN, TIMEFRAME, bars=200)
        signal = live_signal(STRATEGY, df, STRATEGY_PARAMS)
        price = ex.get_price(COIN)
        if DEBUG:
            print(f"[debug] price={price} pos={pos} signal={signal}")

        # --- ya en posicion: manejar salida ---
        if pos["in_pos"]:
            if pos["pnl_pct"] <= -MAX_LOSS_PCT_PER_POSITION:
                ex.close_position(COIN)
                log("emergency_close", detail=f"pnl {pos['pnl_pct']:.2f}%")
            elif signal == "sell" and pos["is_long"]:
                ex.close_position(COIN)
                log("exit_signal", detail=f"pnl {pos['pnl_pct']:.2f}%")
            else:
                log("holding", detail=f"size={pos['size']} pnl={pos['pnl_pct']:.2f}%")
            return

        # --- sin posicion: solo entrar si hay señal y el riesgo lo permite ---
        if signal != "buy":
            log("no_signal", detail=f"price={price:.2f}")
            return
        if not risk.can_open():
            return
        if AI_CONFIRM:
            ai = agents_bridge.ask_agent(COIN, df)
            ok = ai["action"] == "BUY" and ai["confidence"] >= AI_MIN_CONFIDENCE
            agents_bridge.record_decision(COIN, price, STRATEGY, signal, ai, ok)
            if not ok:
                log("ai_veto", detail=f"agente={ai['action']} {ai['confidence']}% "
                                      f"({ai['reasoning'][:80]!r})")
                return
            log("ai_ok", detail=f"agente=BUY {ai['confidence']}%")

        ex.cancel_all_orders(COIN)                       # limpiar antes de abrir
        entry = price * (1 - LIMIT_OFFSET_PCT) if ENTRY_TYPE == "limit" else None
        ref = entry or price
        size = ex.round_size(COIN, risk.size_usd() / ref)
        sl = ex.round_price(COIN, ref * (1 - SL_PCT))
        tp = ex.round_price(COIN, ref * (1 + TP_PCT)) if TP_PCT else None
        entry = ex.round_price(COIN, entry) if entry else None
        ex.open_order_deluxe(COIN, True, size, entry_px=entry, sl_px=sl, tp_px=tp)
        log("open_long", detail=f"size={size} entry={entry or 'market'} sl={sl} tp={tp}")
    except Exception as e:  # el bot nunca debe morir por un error de red
        log("error", detail=repr(e))


def make_paper_feed():
    """En DRY_RUN intenta datos reales de HyperLiquid; si no hay red, usa sinteticos que avanzan."""
    from src.rbi.data import ohlcv
    try:
        ohlcv.fetch_hyperliquid(COIN, TIMEFRAME, days=10, use_cache=False)
        return lambda coin: ohlcv.fetch_hyperliquid(coin, TIMEFRAME, days=10)
    except Exception:
        data = ohlcv.synthetic(n=5000, timeframe=TIMEFRAME)
        state = {"i": 200}

        def feed(coin):
            return data.iloc[: state["i"]]
        feed.advance = lambda: state.__setitem__("i", state["i"] + 1)
        return feed


def main():
    global STRATEGY, COIN, AI_CONFIRM
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="opera con dinero real")
    ap.add_argument("--testnet", action="store_true")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--cycles", type=int, default=0, help="solo DRY_RUN: N ciclos rapidos y salir")
    ap.add_argument("--strategy", choices=list(STRATEGIES), help=f"por defecto: {STRATEGY}")
    ap.add_argument("--coin")
    ap.add_argument("--ai", action="store_true", help="activa AI_CONFIRM")
    args = ap.parse_args()

    STRATEGY = args.strategy or STRATEGY
    COIN = args.coin or COIN
    AI_CONFIRM = AI_CONFIRM or args.ai

    if args.live or args.testnet:
        from dotenv import load_dotenv
        load_dotenv()
        ex = HyperLiquid(testnet=args.testnet)
        log("start", detail=f"LIVE{' TESTNET' if args.testnet else ''} {COIN} {STRATEGY} ${USD_SIZE}")
    else:
        feed = make_paper_feed()
        ex = PaperExchange(feed)
        log("start", detail=f"DRY_RUN {COIN} {STRATEGY} ${USD_SIZE} AI={AI_CONFIRM}")

    risk = RiskManager(ex)

    if args.cycles and isinstance(ex, PaperExchange):
        for _ in range(args.cycles):
            bot_cycle(ex, risk)
            getattr(ex.feed, "advance", lambda: None)()
        print("\n".join(ex.log))
        print(f"Valor final simulado: ${ex.get_account_value():.2f}")
        return

    bot_cycle(ex, risk)
    if args.once:
        return
    schedule.every(RUN_EVERY_SECONDS).seconds.do(bot_cycle, ex, risk)
    while True:
        try:
            schedule.run_pending()
            time.sleep(1)
        except KeyboardInterrupt:
            log("stop", detail="manual")
            break
        except Exception as e:
            log("loop_error", detail=repr(e))
            time.sleep(10)


if __name__ == "__main__":
    main()
