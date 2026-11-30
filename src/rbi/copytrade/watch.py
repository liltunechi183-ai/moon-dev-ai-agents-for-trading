"""
Vigilante de wallet: te manda a ntfy CADA compra y venta que haga una wallet de Solana.
No copia nada y no usa dinero: solo avisa. Usa su propio tema de ntfy (separado de los bots).

Uso:
    python -m src.rbi.copytrade.watch <WALLET> --topic <TU_TEMA_NUEVO>
    python -m src.rbi.copytrade.watch <WALLET> --topic <TEMA> --last 3   # manda tambien sus 3 ultimos trades (prueba)

Para detenerlo: Ctrl + C. Si lo vuelves a arrancar, sigue desde donde se quedo y te avisa
de los trades que se perdio mientras estaba apagado.
"""
import argparse
import datetime as dt
import json
import time
from pathlib import Path

import requests

from src.rbi.copytrade.swaps import SOL_MINT, USDC_MINT, Rpc, base_to_usd, parse_swap

DIR = Path(__file__).parent
BASE_NAMES = {SOL_MINT: "SOL", USDC_MINT: "USDC", "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT"}
_names = {}


def token_info(mint):
    """(simbolo, liquidez_usd) del token, o valores por defecto si no se puede averiguar."""
    if mint not in _names:
        sym, liq = mint[:6], None
        try:
            from src.rbi.data.solana_data import best_pool, gt_token
            a = gt_token(mint)
            sym = a.get("symbol") or a.get("name") or sym
            liq = best_pool(mint)[2]
        except Exception:
            pass
        _names[mint] = (sym, liq)
    return _names[mint]


def send(server, topic, title, message, click=None, actions=None, priority=4, tags=None):
    body = {"topic": topic, "title": title, "message": message, "priority": priority}
    if click:
        body["click"] = click
    if actions:
        body["actions"] = actions
    if tags:
        body["tags"] = tags
    try:
        return requests.post(server, json=body, timeout=10).status_code < 300
    except requests.RequestException:
        return False


def notify_trade(server, topic, wallet, t, late=False):
    sym, liq = token_info(t["mint"])
    usd = base_to_usd(t["base_mint"], t["base_amount"])
    buy = t["side"] == "buy"
    when = dt.datetime.fromtimestamp(t["time"]).strftime("%H:%M:%S") if t.get("time") else "?"
    base = BASE_NAMES.get(t["base_mint"], "?")
    lines = [f"Wallet {wallet[:4]}...{wallet[-4:]} {'COMPRÓ' if buy else 'VENDIÓ'} {t['token_amount']:,.0f} {sym}",
             f"por {t['base_amount']:,.4g} {base} (~${usd:,.0f}) a las {when}"]
    if liq:
        lines.append(f"Liquidez del pool: ${liq:,.0f}" + ("  ⚠️ muy baja" if liq < 50_000 else ""))
    else:
        lines.append("Liquidez del pool: no disponible ⚠️ (pool muy nuevo o sin datos)")
    if late:
        lines.append("(atrasado: pasó mientras el vigilante estaba apagado)")
    lines.append(f"Token: {t['mint']}")
    ok = send(server, topic, f"{'🟢 COMPRA' if buy else '🔴 VENTA'} {sym} ${usd:,.0f}", "\n".join(lines),
              click=f"https://dexscreener.com/solana/{t['mint']}",
              actions=[{"action": "view", "label": "Ver transacción",
                        "url": f"https://solscan.io/tx/{t['sig']}"}],
              tags=["chart_with_upwards_trend" if buy else "chart_with_downwards_trend"])
    print(f"{dt.datetime.now():%H:%M:%S} | {'COMPRA' if buy else 'VENTA'} {sym} ${usd:,.0f} | "
          f"{'notificado' if ok else 'NO se pudo notificar'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wallet")
    ap.add_argument("--topic", required=True, help="tema de ntfy SOLO para esta wallet")
    ap.add_argument("--server", default="https://ntfy.sh")
    ap.add_argument("--interval", type=int, default=20, help="segundos entre revisiones")
    ap.add_argument("--last", type=int, default=0, help="al arrancar, manda tambien sus N ultimos trades")
    args = ap.parse_args()
    from dotenv import load_dotenv
    load_dotenv()

    state_file = DIR / f"watch_state_{args.wallet[:8]}.json"
    last_sig = json.loads(state_file.read_text()).get("last_sig") if state_file.exists() else None
    rpc = Rpc()
    w = args.wallet

    started = send(args.server, args.topic, "👀 Vigilando wallet",
                   f"Te aviso cada compra y venta de {w[:4]}...{w[-4:]}", priority=3, tags=["eyes"],
                   click=f"https://solscan.io/account/{w}")
    print(f"Vigilando {w} -> ntfy tema '{args.topic}' "
          f"({'notificación de prueba enviada ✅' if started else '⚠️ NO se pudo enviar a ntfy, revisa internet'})")

    if args.last:                                   # prueba: mandar sus ultimos N trades
        found = []
        for s in rpc.signatures(w, limit=200):
            t = parse_swap(rpc.transaction(s["signature"]), w)
            if t:
                found.append(t)
                if len(found) >= args.last:
                    break
        for t in reversed(found):
            notify_trade(args.server, args.topic, w, t, late=True)

    if last_sig is None:                            # primera vez: empezar desde ahora
        latest = rpc.signatures(w, limit=1)
        last_sig = latest[0]["signature"] if latest else None
        state_file.write_text(json.dumps({"last_sig": last_sig}))

    print(f"Revisando cada {args.interval}s. Para detener: Ctrl + C")
    while True:
        try:
            new = rpc.signatures(w, limit=100, until=last_sig) if last_sig else rpc.signatures(w, limit=1)
            if new:
                for s in reversed(new):             # de la mas vieja a la mas nueva
                    if s.get("err"):
                        continue
                    t = parse_swap(rpc.transaction(s["signature"]), w)
                    if t:
                        late = bool(t.get("time")) and time.time() - t["time"] > 600
                        notify_trade(args.server, args.topic, w, t, late=late)
                last_sig = new[0]["signature"]
                state_file.write_text(json.dumps({"last_sig": last_sig}))
            time.sleep(args.interval)
        except KeyboardInterrupt:
            print("Vigilante detenido.")
            break
        except Exception as e:
            print(f"{dt.datetime.now():%H:%M:%S} | error (sigo intentando): {e}")
            time.sleep(args.interval)


if __name__ == "__main__":
    main()
