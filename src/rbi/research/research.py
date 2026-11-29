"""
RBI paso 1: RESEARCH (investigar)

Backlog de ideas de trading para probar despues con backtest.
Fuentes: Google Scholar (papers de PhDs), libros de trading, podcasts de traders, videos.

Uso:
    python -m src.rbi.research.research list
    python -m src.rbi.research.research add "Nombre" "Fuente" "Hipotesis"
    python -m src.rbi.research.research status 3 backtest
    python -m src.rbi.research.research sources
"""
import csv
import sys
from pathlib import Path

BACKLOG = Path(__file__).parent / "ideas_backlog.csv"
FIELDS = ["id", "name", "source", "hypothesis", "status", "notes"]
STATUSES = ["idea", "backtest", "passed", "failed", "incubating", "live"]

RESEARCH_SOURCES = {
    "Google Scholar": "Busca: 'momentum cryptocurrency', 'mean reversion intraday', 'time series momentum'",
    "Libros": "Trend Following (Covel), Market Wizards (Schwager), Algorithmic Trading (Ernest Chan)",
    "Podcasts": "Entrevistas a traders: escucha que edge describen y como lo miden",
    "YouTube": "Videos de trading: anota reglas concretas (entrada, salida, stop), no opiniones",
}


def load():
    if not BACKLOG.exists():
        return []
    with open(BACKLOG, newline="") as f:
        return list(csv.DictReader(f))


def save(rows):
    with open(BACKLOG, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def add(name, source, hypothesis, notes=""):
    rows = load()
    next_id = max((int(r["id"]) for r in rows), default=0) + 1
    rows.append({"id": next_id, "name": name, "source": source,
                 "hypothesis": hypothesis, "status": "idea", "notes": notes})
    save(rows)
    print(f"Idea #{next_id} agregada: {name}")


def set_status(idea_id, status):
    if status not in STATUSES:
        sys.exit(f"Estado invalido. Usa uno de: {STATUSES}")
    rows = load()
    for r in rows:
        if r["id"] == str(idea_id):
            r["status"] = status
            save(rows)
            print(f"Idea #{idea_id} -> {status}")
            return
    sys.exit(f"No existe la idea #{idea_id}")


def show():
    rows = load()
    print(f"{'ID':<4}{'ESTADO':<12}{'NOMBRE':<24}FUENTE")
    for r in rows:
        print(f"{r['id']:<4}{r['status']:<12}{r['name']:<24}{r['source']}")


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "list"
    if cmd == "list":
        show()
    elif cmd == "add" and len(argv) >= 5:
        add(argv[2], argv[3], argv[4], argv[5] if len(argv) > 5 else "")
    elif cmd == "status" and len(argv) == 4:
        set_status(argv[2], argv[3])
    elif cmd == "sources":
        for k, v in RESEARCH_SOURCES.items():
            print(f"- {k}: {v}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv)
