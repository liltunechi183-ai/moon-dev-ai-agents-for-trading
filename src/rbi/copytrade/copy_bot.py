"""
Copy trading: copia las compras y ventas de otra wallet de Solana, con tamaño fijo y limites.

- Cada POLL_SECONDS revisa si la wallet "lider" firmo trades nuevos.
- Si COMPRA un token: lo compra tambien (COPY_USD dolares) si pasa el filtro anti-rug.
- Si VENDE: vende la misma proporcion (si el lider vende 50%, vende 50% de lo copiado).
- Stop loss propio: si una posicion copiada cae STOP_LOSS_PCT, la vende aunque el lider no.
- Solo copia trades NUEVOS (desde que arrancas el bot), y no copia trades con mucho retraso.

Uso:
    python -m src.rbi.copytrade.copy_bot <WALLET_LIDER>              # simulado (sin dinero)
    python -m src.rbi.copytrade.copy_bot <WALLET_LIDER> --live       # dinero real (Jupiter)

ANTES de copiar a alguien, analizalo:
    python -m src.rbi.copytrade.analyze <WALLET_LIDER>
"""
import argparse
import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from src.rbi import notify as ntfy
from src.rbi.copytrade.swaps import BASE_MINTS, USDC_MINT, Rpc, base_to_usd, parse_swap

# ===================== CONFIG =====================
COPY_USD = 10                  # dolares por cada trade copiado (empieza chico)
MAX_OPEN_POSITIONS = 3         # maximo de tokens copiados a la vez
MAX_DAILY_LOSS_USD = 10        # si pierdes esto en el dia, deja de abrir posiciones
MIN_LEADER_USD = 20            # ignora trades del lider menores a esto (pruebas, polvo)
MAX_DELAY_SEC = 300            # no copia un trade si ya pasaron mas de 5 minutos
STOP_LOSS_PCT = 0.30           # vende si la posicion copiada cae 30%
POLL_SECONDS = 20              # cada cuanto revisa la wallet
CHECK_SAFETY = True            # filtro anti-rug antes de copiar una compra
# ==================================================

DIR = Path(__file__).parent
LOG_FILE = DIR / "copy_log.csv"
STATE_FILE = DIR / "copy_state.json"


def log(event, detail=""):
    t = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(f"{t} | {event} | {detail}")
    new = not LOG_FILE.exists()
    with open(LOG_FILE, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "event", "detail"])
        w.writerow([t, event, detail])


# que significa cada resultado de Copier.handle(), para la notificacion
RESULT_TEXT = {
    "bought": "✅ COPIADO: el bot compró ${usd}",
    "sold": "✅ COPIADO: el bot vendió su parte",
    "unsafe": "⛔ NO copiado: no pasó el filtro anti-rug ({why})",
    "skip_small": "⏭️ NO copiado: trade muy pequeño",
    "skip_late": "⏭️ NO copiado: llegó tarde (más de 5 min)",
    "skip_have": "⏭️ Ya teníamos este token copiado",
    "skip_max_pos": "⏭️ NO copiado: ya hay el máximo de posiciones abiertas",
    "risk_block": "🛑 NO copiado: se alcanzó la pérdida máxima del día",
    "skip_not_copied": "ℹ️ No teníamos este token (no se había copiado la compra)",
    "skip_base": "ℹ️ Movimiento entre SOL/USDC, no es un trade",
}


# ------------------------- ejecutores -------------------------
class PaperCopy:
    """Simulado: usa precios reales de GeckoTerminal, no mueve dinero."""
    live = False

    def __init__(self, price_fn=None):
        from src.rbi.incubate.sol_funcs import sol_price
        self.price = price_fn or sol_price
        self.realized = 0.0

    def buy(self, mint, usd):
        px = self.price(mint)
        return {"tokens": usd / px, "entry_px": px, "usd": usd}

    def sell(self, mint, pos, frac):
        px = self.price(mint)
        tokens = pos["tokens"] * frac
        pnl = tokens * (px - pos["entry_px"])
        self.realized += pnl
        return tokens, px, pnl


class LiveCopy:
    """Dinero real via Jupiter (usa la wallet de SOLANA_PRIVATE_KEY, paga con USDC)."""
    live = True

    def __init__(self):
        from src.rbi.incubate.sol_funcs import SolanaJupiter, sol_price
        self.ex = SolanaJupiter()
        self.price = sol_price
        self.realized = 0.0

    def buy(self, mint, usd):
        px = self.price(mint)
        before, _, _ = self.ex.token_balance(mint)
        self.ex.swap(USDC_MINT, mint, int(usd * 1e6))
        after, _, _ = self.ex.token_balance(mint)
        return {"tokens": max(after - before, usd / px), "entry_px": px, "usd": usd}

    def sell(self, mint, pos, frac):
        px = self.price(mint)
        _, raw, _ = self.ex.token_balance(mint)
        amount = raw if frac >= 0.999 else int(raw * frac)
        if amount > 0:
            self.ex.swap(mint, USDC_MINT, amount)
        tokens = pos["tokens"] * frac
        pnl = tokens * (px - pos["entry_px"])
        self.realized += pnl
        return tokens, px, pnl


# ------------------------- logica de copia -------------------------
class Copier:
    def __init__(self, leader, executor, safety_fn=None, now_fn=time.time):
        self.leader = leader
        self.ex = executor
        self.now = now_fn
        if safety_fn is None and CHECK_SAFETY:
            from src.rbi.incubate.sol_funcs import token_safety
            safety_fn = token_safety
        self.safety = safety_fn
        st = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
        same = st.get("leader") == leader and st.get("live") == executor.live
        self.positions = st.get("positions", {}) if same else {}
        self.last_sig = st.get("last_sig") if same else None
        self.day, self.day_pnl = datetime.now(timezone.utc).date().isoformat(), 0.0
        self.last_reason, self.last_pnl = "", 0.0

    def save(self):
        STATE_FILE.write_text(json.dumps({"leader": self.leader, "live": self.ex.live,
                                          "last_sig": self.last_sig,
                                          "positions": self.positions}, indent=2))

    def _track_pnl(self, pnl):
        today = datetime.now(timezone.utc).date().isoformat()
        if today != self.day:
            self.day, self.day_pnl = today, 0.0
        self.day_pnl += pnl

    def handle(self, trade):
        """Procesa un trade del lider (dict de parse_swap). Devuelve lo que hizo."""
        mint, side = trade["mint"], trade["side"]
        usd = trade.get("usd") or base_to_usd(trade["base_mint"], trade["base_amount"])
        if mint in BASE_MINTS:
            return "skip_base"
        if trade.get("time") and self.now() - trade["time"] > MAX_DELAY_SEC:
            log("skip_late", f"{side} {mint[:8]} hace {self.now() - trade['time']:.0f}s")
            return "skip_late"

        if side == "buy":
            if mint in self.positions:
                return "skip_have"
            if usd < MIN_LEADER_USD:
                return "skip_small"
            if len(self.positions) >= MAX_OPEN_POSITIONS:
                log("skip_max_pos", f"{mint[:8]} (ya hay {len(self.positions)} posiciones)")
                return "skip_max_pos"
            if self.day_pnl <= -MAX_DAILY_LOSS_USD:
                log("risk_block", f"perdida del dia ${self.day_pnl:.2f}")
                return "risk_block"
            if self.safety:
                ok, why = self.safety(mint)
                if not ok:
                    log("unsafe_token", f"{mint[:8]}: {why}")
                    self.last_reason = why
                    return "unsafe"
            pos = self.ex.buy(mint, COPY_USD)
            pos["time"] = self.now()
            self.positions[mint] = pos
            self.save()
            log("copy_buy", f"{mint} ${COPY_USD} @ {pos['entry_px']:.6g} (lider compro ${usd:,.0f})")
            return "bought"

        if mint not in self.positions:
            return "skip_not_copied"
        pre = trade.get("pre_token") or 0
        frac = 1.0 if pre <= 0 else min(trade["token_amount"] / pre, 1.0)
        frac = 1.0 if frac >= 0.9 else frac
        return self._sell(mint, frac, f"lider vendio {frac:.0%}")

    def _sell(self, mint, frac, reason):
        pos = self.positions[mint]
        tokens, px, pnl = self.ex.sell(mint, pos, frac)
        self._track_pnl(pnl)
        self.last_pnl = pnl
        if frac >= 0.999:
            self.positions.pop(mint)
        else:
            pos["tokens"] -= tokens
            pos["usd"] *= (1 - frac)
        self.save()
        log("copy_sell", f"{mint} {frac:.0%} @ {px:.6g} pnl ${pnl:+.2f} ({reason})")
        return "sold"

    def notify_trade(self, trade, result):
        """Notificacion al celular por cada trade del lider, con lo que hizo el bot."""
        if result == "skip_base":
            return
        mint, buy = trade["mint"], trade["side"] == "buy"
        name = ntfy.token_name(mint)
        mode = "" if self.ex.live else " (simulado)"
        what = RESULT_TEXT.get(result, result).format(usd=COPY_USD, why=self.last_reason)
        if result == "sold":
            what += f", PnL ${self.last_pnl:+.2f}"
        msg = (f"La wallet {'COMPRÓ' if buy else 'VENDIÓ'} ${trade['usd']:,.0f} de {name}\n"
               f"Bot{mode}: {what}\nMint: {mint}")
        ntfy.notify(f"{'🟢 COMPRA' if buy else '🔴 VENTA'} {name} ${trade['usd']:,.0f}", msg,
                    priority=4 if result in ("bought", "sold") else 3,
                    tags=["chart_with_upwards_trend" if buy else "chart_with_downwards_trend"],
                    click=ntfy.token_link(mint))

    def check_stops(self):
        for mint, pos in list(self.positions.items()):
            try:
                px = self.ex.price(mint)
            except Exception:
                continue
            if px <= pos["entry_px"] * (1 - STOP_LOSS_PCT):
                self._sell(mint, 1.0, f"stop loss {STOP_LOSS_PCT:.0%}")
                name = ntfy.token_name(mint)
                ntfy.notify(f"🛑 Stop loss {name}", f"La posición copiada cayó {STOP_LOSS_PCT:.0%}. "
                            f"El bot vendió. PnL ${self.last_pnl:+.2f}",
                            priority=4, tags=["stop_sign"], click=ntfy.token_link(mint))

    def poll(self, rpc):
        if self.last_sig is None:                  # primer arranque: no copiar lo viejo
            latest = rpc.signatures(self.leader, limit=1)
            self.last_sig = latest[0]["signature"] if latest else None
            self.save()
            log("start", f"siguiendo {self.leader} desde su ultima transaccion")
            return
        new = rpc.signatures(self.leader, limit=100, until=self.last_sig)
        if not new:
            return
        self.last_sig = new[0]["signature"]
        for s in reversed(new):                     # de la mas vieja a la mas nueva
            if s.get("err"):
                continue
            trade = parse_swap(rpc.transaction(s["signature"]), self.leader)
            if trade:
                trade["usd"] = base_to_usd(trade["base_mint"], trade["base_amount"])
                log("leader_trade", f"{trade['side']} {trade['mint'][:8]} ${trade['usd']:,.0f}")
                self.last_reason, self.last_pnl = "", 0.0
                result = self.handle(trade)
                self.notify_trade(trade, result)
        self.save()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("leader", help="wallet a copiar")
    ap.add_argument("--live", action="store_true", help="dinero real (requiere SOLANA_PRIVATE_KEY)")
    args = ap.parse_args()
    from dotenv import load_dotenv
    load_dotenv()

    copier = Copier(args.leader, LiveCopy() if args.live else PaperCopy())
    rpc = Rpc()
    log("mode", f"{'LIVE' if args.live else 'SIMULADO'} | ${COPY_USD} por trade | max {MAX_OPEN_POSITIONS} posiciones")
    if ntfy.enabled():
        ntfy.notify("👀 Copy bot encendido", f"Siguiendo la wallet {args.leader[:6]}...{args.leader[-4:]}"
                    f" ({'DINERO REAL' if args.live else 'simulado'})", tags=["eyes"])
        log("ntfy", "notificaciones activadas")
    else:
        log("ntfy", "sin notificaciones (pon NTFY_TOPIC en .env para recibirlas en el celular)")
    while True:
        try:
            copier.poll(rpc)
            copier.check_stops()
            time.sleep(POLL_SECONDS)
        except KeyboardInterrupt:
            log("stop", f"posiciones abiertas: {list(copier.positions)} | pnl realizado ${copier.ex.realized:+.2f}")
            break
        except Exception as e:
            log("error", repr(e))
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
