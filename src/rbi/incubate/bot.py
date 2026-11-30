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
    python -m src.rbi.incubate.bot                 # DRY_RUN (simulado) en Solana, por defecto
    python -m src.rbi.incubate.bot --token <MINT>  # cualquier token de Solana (pump.fun, etc.)
    python -m src.rbi.incubate.bot --live          # dinero real en Solana via Jupiter
    python -m src.rbi.incubate.bot --exchange hyperliquid --live   # HyperLiquid (no disponible en EE.UU.)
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
from src.rbi.backtest.strategies import STRATEGIES, live_signal, strategy_params
from src.rbi.incubate.hl_funcs import MIN_ORDER_USD, HyperLiquid, PaperExchange

# ===================== CONFIG =====================
EXCHANGE = "solana"             # "solana" (Jupiter, disponible en EE.UU.) o "hyperliquid"
SOL_MINT = "So11111111111111111111111111111111111111112"
COIN = SOL_MINT                 # en Solana: direccion (mint) del token. En HyperLiquid: "BTC", "ETH"...
STRATEGY = "sma_cross"          # la que paso el backtest
STRATEGY_PARAMS = {}            # pega aqui los params optimizados del backtest
TIMEFRAME = "1h"
USD_SIZE = 10                   # tamaño minimo para incubar. Escala despacio.
ENTRY_TYPE = "limit"            # "limit" o "market" (en Solana/Jupiter siempre es market)
LIMIT_OFFSET_PCT = 0.0005       # limit un poco por debajo del precio para ser maker
# Stop loss, take profit y trailing stop salen de la ESTRATEGIA (los mismos del backtest).
# Para cambiarlos usa STRATEGY_PARAMS, ej: {"sl_pct": 0.05, "tp_pct": 0.1, "trail_pct": 0.08}
RUN_EVERY_SECONDS = 60          # loop cada minuto

# ---- AI Trading Agent (src/agents/trading_agent.py) como filtro ----
AI_CONFIRM = False              # True = antes de entrar, el agente IA tambien debe decir BUY
AI_MIN_CONFIDENCE = 60          # confianza minima (%) del agente para aceptar la entrada

# ---- controles de riesgo ----
MAX_USD_SIZE = 50               # nunca mas que esto aunque cambies USD_SIZE por error
MAX_DAILY_LOSS_USD = 5          # si pierdes esto en el dia, el bot deja de abrir
MAX_LOSS_PCT_PER_POSITION = 5   # cierre de emergencia (minimo; si el SL de la estrategia es mas
                                # amplio, se usa 1.5x ese SL para no cerrar antes que el backtest)
DEBUG = False                   # True = imprime todo. Vuelve a False antes de lanzar
LOG_FILE = Path(__file__).parent / "bot_log.csv"
# ==================================================


# eventos que llegan al celular (ntfy). "no_signal" y "holding" no, para no hacer spam.
NOTIFY_EVENTS = {
    "start": ("🤖 Bot encendido", 2, ["robot"]),
    "open_long": ("🟢 Bot COMPRÓ", 4, ["green_circle"]),
    "exit_signal": ("🔴 Bot VENDIÓ (señal)", 4, ["red_circle"]),
    "sl_tp_hit": ("🎯 Stop loss / take profit", 4, ["dart"]),
    "trailing_stop": ("📉 Trailing stop", 4, ["chart_with_downwards_trend"]),
    "emergency_close": ("🚨 Cierre de emergencia", 5, ["rotating_light"]),
    "risk_block": ("🛑 Límite de pérdida diaria", 4, ["stop_sign"]),
    "error": ("⚠️ Error en el bot", 3, ["warning"]),
}


def _notify(event, detail):
    if event not in NOTIFY_EVENTS:
        return
    from src.rbi import notify as ntfy
    if not ntfy.enabled():
        return
    title, prio, tags = NOTIFY_EVENTS[event]
    name = ntfy.token_name(COIN) if EXCHANGE == "solana" else COIN
    mode = "" if getattr(_notify, "live", False) else " (simulado)"
    click = ntfy.token_link(COIN) if EXCHANGE == "solana" else None
    ntfy.notify(f"{title}: {name}{mode}", f"{STRATEGY} | {detail}", priority=prio, tags=tags,
                click=click, dedupe_minutes=30 if event in ("error", "risk_block") else 0)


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
    try:
        _notify(event, "; ".join(str(v) for v in kw.values()))
    except Exception:
        pass   # una notificacion fallida nunca debe detener el bot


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


_high_water = {}   # precio maximo desde la entrada, para el trailing stop


def fmt(price):
    return f"{price:.6g}"           # sirve para BTC (91234.5) y memecoins (0.00001234)


def bot_cycle(ex, risk):
    try:
        pos = ex.get_position(COIN)
        df = ex.get_ohlcv(COIN, TIMEFRAME, bars=200)
        signal = live_signal(STRATEGY, df, STRATEGY_PARAMS)
        price = ex.get_price(COIN)
        if DEBUG:
            print(f"[debug] price={price} pos={pos} signal={signal}")

        # --- ya en posicion: manejar salida ---
        if pos.get("closed_by"):
            log("sl_tp_hit", detail=f"{pos['closed_by']} @ {fmt(price)}")
            return
        if not pos["in_pos"]:
            _high_water.pop(COIN, None)
        if pos["in_pos"]:
            trail = strategy_params(STRATEGY, STRATEGY_PARAMS).get("trail_pct", 0)
            hw = _high_water[COIN] = max(_high_water.get(COIN, pos["entry_px"]), price)
            if trail and price <= hw * (1 - trail):
                ex.close_position(COIN)
                _high_water.pop(COIN, None)
                log("trailing_stop", detail=f"maximo={fmt(hw)} precio={fmt(price)} pnl {pos['pnl_pct']:.2f}%")
                return
            p = strategy_params(STRATEGY, STRATEGY_PARAMS)
            emergency = max(MAX_LOSS_PCT_PER_POSITION, 150 * p.get("sl_pct", 0))
            if pos["pnl_pct"] <= -emergency:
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
            log("no_signal", detail=f"price={fmt(price)}")
            return
        if not risk.can_open():
            return
        if hasattr(ex, "is_safe"):                       # filtro anti-rug (Solana)
            safe, why = ex.is_safe(COIN)
            if not safe:
                log("unsafe_token", detail=why)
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
        use_limit = ENTRY_TYPE == "limit" and EXCHANGE == "hyperliquid"
        entry = price * (1 - LIMIT_OFFSET_PCT) if use_limit else None
        ref = entry or price
        size = ex.round_size(COIN, risk.size_usd() / ref)
        p = strategy_params(STRATEGY, STRATEGY_PARAMS)
        if p.get("use_atr_stop"):
            from src.rbi.backtest.strategies import atr
            sl_raw = ref - p["atr_mult"] * float(atr(df).iloc[-1])
        else:
            sl_raw = ref * (1 - p["sl_pct"])
        sl = ex.round_price(COIN, sl_raw)
        tp = ex.round_price(COIN, ref * (1 + p["tp_pct"])) if p.get("tp_pct") else None
        entry = ex.round_price(COIN, entry) if entry else None
        ex.open_order_deluxe(COIN, True, size, entry_px=entry, sl_px=sl, tp_px=tp)
        log("open_long", detail=f"size={size:.6g} entry={entry or 'market'} sl={sl} tp={tp}")
    except Exception as e:  # el bot nunca debe morir por un error de red
        log("error", detail=repr(e))


def make_paper_feed(synthetic=False):
    """En DRY_RUN intenta datos reales (GeckoTerminal/Birdeye en Solana, HyperLiquid si no);
    si no hay red, o si synthetic=True (simulacion rapida --cycles), usa datos sinteticos
    que avanzan una vela por ciclo."""
    from src.rbi.data import ohlcv
    try:
        if synthetic:
            raise RuntimeError("simulacion rapida (--cycles)")
        if EXCHANGE == "solana":
            from src.rbi.incubate.sol_funcs import sol_ohlcv
            sol_ohlcv(COIN, TIMEFRAME, bars=200)
            return lambda coin: sol_ohlcv(coin, TIMEFRAME, bars=200)
        ohlcv.fetch_hyperliquid(COIN, TIMEFRAME, days=10, use_cache=False)
        return lambda coin: ohlcv.fetch_hyperliquid(coin, TIMEFRAME, days=10)
    except Exception as e:
        print(f"(datos de prueba: {e})")
        data = ohlcv.synthetic(n=5000, timeframe=TIMEFRAME)
        state = {"i": 200}

        def feed(coin):
            return data.iloc[: state["i"]]
        feed.advance = lambda: state.__setitem__("i", state["i"] + 1)
        return feed


def main():
    global STRATEGY, COIN, AI_CONFIRM, EXCHANGE
    ap = argparse.ArgumentParser()
    ap.add_argument("--exchange", choices=["solana", "hyperliquid"], help=f"por defecto: {EXCHANGE}")
    ap.add_argument("--token", help="Solana: mint del token (lo copias de pump.fun, Birdeye o Dexscreener)")
    ap.add_argument("--live", action="store_true", help="opera con dinero real")
    ap.add_argument("--testnet", action="store_true", help="solo HyperLiquid")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--cycles", type=int, default=0, help="solo DRY_RUN: N ciclos rapidos y salir")
    ap.add_argument("--strategy", choices=list(STRATEGIES), help=f"por defecto: {STRATEGY}")
    ap.add_argument("--coin")
    ap.add_argument("--ai", action="store_true", help="activa AI_CONFIRM")
    args = ap.parse_args()

    from dotenv import load_dotenv
    load_dotenv()
    EXCHANGE = "hyperliquid" if args.testnet else (args.exchange or EXCHANGE)
    if EXCHANGE == "hyperliquid" and COIN == SOL_MINT:
        COIN = "BTC"
    STRATEGY = args.strategy or STRATEGY
    COIN = args.token or args.coin or COIN
    AI_CONFIRM = AI_CONFIRM or args.ai

    _notify.live = bool(args.live)
    if args.cycles:
        NOTIFY_EVENTS.clear()     # la simulacion rapida no manda notificaciones
    if args.live and EXCHANGE == "solana":
        from src.rbi.incubate.sol_funcs import SolanaJupiter
        ex = SolanaJupiter()
        log("start", detail=f"LIVE SOLANA wallet={ex.address[:6]}... token={COIN} {STRATEGY} ${USD_SIZE}")
    elif args.live or args.testnet:
        ex = HyperLiquid(testnet=args.testnet)
        log("start", detail=f"LIVE{' TESTNET' if args.testnet else ''} {COIN} {STRATEGY} ${USD_SIZE}")
    else:
        feed = make_paper_feed(synthetic=bool(args.cycles))
        ex = PaperExchange(feed)
        log("start", detail=f"DRY_RUN {EXCHANGE} {COIN} {STRATEGY} ${USD_SIZE} AI={AI_CONFIRM}")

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
