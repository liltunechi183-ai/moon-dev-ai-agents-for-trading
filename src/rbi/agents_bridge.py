"""
Puente entre el sistema RBI y el AI Trading Agent del repo (src/agents/trading_agent.py).

El bot de incubacion genera la señal con reglas probadas en backtest. Si AI_CONFIRM esta
activo, antes de entrar le pregunta al agente (mismo TRADING_PROMPT: MA20/MA40, RSI,
volumen) y solo entra si el agente tambien dice BUY con suficiente confianza.

Cada decision se guarda en incubate/ai_decisions.csv para medir despues si el filtro de
IA realmente mejora los resultados (python -m src.rbi.incubate.ai_report).
"""
import csv
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from src.agents.prompts import TRADING_PROMPT
from src.rbi.backtest.strategies import rsi, sma

AI_MODEL = os.getenv("RBI_AI_MODEL", "claude-haiku-5-5")   # rapido y barato para filtrar señales
DECISIONS_FILE = Path(__file__).parent / "incubate" / "ai_decisions.csv"


def market_summary(coin, df, bars=40):
    """Mismos datos que analiza el agente: precio, MA20, MA40, RSI y volumen."""
    d = df.copy()
    d["MA20"] = sma(d["Close"], 20)
    d["MA40"] = sma(d["Close"], 40)
    d["RSI"] = rsi(d["Close"], 14)
    cols = ["Open", "High", "Low", "Close", "Volume", "MA20", "MA40", "RSI"]
    if "Funding" in d:
        cols.append("Funding")
    return f"Coin: {coin}\n" + d[cols].tail(bars).round(6).to_string()


def parse_response(text):
    """Mismo formato que el agente: 1a linea BUY/SELL/NOTHING, luego razonamiento con confianza."""
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    action = re.sub(r"[^A-Z]", "", lines[0].upper()) if lines else "NOTHING"
    if action not in ("BUY", "SELL", "NOTHING"):
        action = "NOTHING"
    conf = 0
    m = re.search(r"confidence[^0-9]{0,20}(\d{1,3})\s*%", text, re.I)
    if m:
        conf = min(int(m.group(1)), 100)
    return action, conf, "\n".join(lines[1:])


def ask_agent(coin, df, client=None):
    """Devuelve dict(action, confidence, reasoning). Nunca lanza: si falla, NOTHING con 0%."""
    try:
        if client is None:
            import anthropic
            from src.rbi.incubate.sol_funcs import env
            key = env("ANTHROPIC_KEY") or env("ANTHROPIC_API_KEY")
            if not key:
                raise RuntimeError("ANTHROPIC_KEY no esta en .env")
            client = anthropic.Anthropic(api_key=key)
        msg = client.messages.create(
            model=AI_MODEL, max_tokens=600,
            messages=[{"role": "user",
                       "content": f"{TRADING_PROMPT}\n\nMarket Data to Analyze:\n{market_summary(coin, df)}"}])
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        action, conf, reasoning = parse_response(text)
        return {"action": action, "confidence": conf, "reasoning": reasoning}
    except Exception as e:
        return {"action": "NOTHING", "confidence": 0, "reasoning": f"error: {e!r}"}


def record_decision(coin, price, strategy, signal, ai, taken):
    new = not DECISIONS_FILE.exists()
    with open(DECISIONS_FILE, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "coin", "price", "strategy", "signal", "ai_action",
                        "ai_confidence", "taken"])
        w.writerow([datetime.now(timezone.utc).isoformat(timespec="seconds"), coin, price,
                    strategy, signal, ai["action"], ai["confidence"], taken])


def load_decisions():
    if not DECISIONS_FILE.exists():
        return pd.DataFrame()
    return pd.read_csv(DECISIONS_FILE, parse_dates=["time"])
