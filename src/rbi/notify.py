"""
Notificaciones al celular con ntfy (https://ntfy.sh).

Configuracion en tu .env:
    NTFY_TOPIC=nombre-de-tu-tema          # el mismo que te suscribiste en la app de ntfy
    NTFY_SERVER=https://ntfy.sh           # opcional, si usas tu propio servidor

OJO: en ntfy.sh el nombre del tema funciona como contraseña: cualquiera que lo sepa puede
leer tus notificaciones. Usa un nombre dificil de adivinar.

Prueba:
    python -m src.rbi.notify "hola desde el bot"
"""
import sys
import time

import requests

_recent = {}          # evita mandar la misma notificacion repetida (spam)


def _cfg():
    from src.rbi.incubate.sol_funcs import env
    return env("NTFY_TOPIC"), (env("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")


def enabled():
    return bool(_cfg()[0])


def notify(title, message, priority=3, tags=None, click=None, dedupe_minutes=0):
    """Manda una notificacion. Nunca lanza error: si falla, el bot sigue funcionando.

    priority: 1 (minima) .. 3 (normal) .. 5 (urgente, suena aunque el celular este en silencio)
    tags: emojis de ntfy, ej. ["green_circle"], ["red_circle"], ["warning"]
    """
    topic, server = _cfg()
    if not topic:
        return False
    if dedupe_minutes:
        key = (title, message)
        if time.time() - _recent.get(key, 0) < dedupe_minutes * 60:
            return False
        _recent[key] = time.time()
    body = {"topic": topic, "title": title, "message": message, "priority": priority}
    if tags:
        body["tags"] = tags
    if click:
        body["click"] = click
    try:
        # publicar en JSON permite acentos y emojis (los headers HTTP no)
        r = requests.post(server, json=body, timeout=10)
        return r.status_code < 300
    except requests.RequestException:
        return False


def token_link(mint):
    return f"https://dexscreener.com/solana/{mint}"


_names = {}


def token_name(mint):
    """Simbolo del token (ej. WOJAK) o el inicio del mint si no se puede averiguar."""
    if mint not in _names:
        try:
            from src.rbi.data.solana_data import gt_token
            a = gt_token(mint)
            _names[mint] = a.get("symbol") or a.get("name") or mint[:6]
        except Exception:
            _names[mint] = mint[:6]
    return _names[mint]


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    if not enabled():
        sys.exit("Falta NTFY_TOPIC en tu archivo .env")
    msg = " ".join(sys.argv[1:]) or "Prueba del bot RBI: las notificaciones funcionan ✅"
    ok = notify("Bot RBI 🤖", msg, tags=["robot"])
    print("Notificacion enviada ✅ revisa tu celular" if ok else "No se pudo enviar (revisa NTFY_TOPIC e internet)")
