# Sistema RBI para Algo Trading

**RBI = Research, Backtest, Incubate** (investigar, probar con datos históricos, incubar)

Para automatizar tu trading primero investigas estrategias, después las pruebas con un backtest para ver si funcionaron en el pasado. Si funcionaron no hay garantía, pero es mucho más probable que funcionen en el futuro. Por último las incubas en un bot con tamaño mínimo y escalas despacio.

```
 RESEARCH  ──►  BACKTEST  ──►  INCUBATE
 ideas_backlog   backtesting.py   bot $10 en HyperLiquid
      ▲              │ no pasa          │ revisar cada 12h
      └──────────────┘                  ▼ si va bien, escalar despacio
```

## 1. Research — `research/`
Fuentes: Google Scholar (papers de PhDs sobre estrategias), libros de trading y de traders, podcasts de traders, videos de trading.
Todo va a un **backlog de ideas** para probar:

```bash
python -m src.rbi.research.research list
python -m src.rbi.research.research sources
python -m src.rbi.research.research add "MACD Cross" "Libro X" "Cruce de MACD sobre la señal indica tendencia"
python -m src.rbi.research.research status 5 backtest
```

## 2. Backtest — `backtest/`
Datos OHLCV de HyperLiquid (sin API key) en **varios timeframes** (15m, 1h, 4h) con `backtesting.py`.
Una estrategia pasa si cumple `PASS_RULES` (retorno > 0, Sharpe ≥ 0.5, drawdown ≥ -25%, ≥ 10 trades) en al menos 2 de 3 timeframes.

```bash
python -m src.rbi.backtest.run_backtest                  # todas las estrategias, BTC
python -m src.rbi.backtest.run_backtest --coin ETH --strategy sma_cross --optimize --plot
python -m src.rbi.backtest.run_backtest --synthetic      # probar sin internet
```
Para añadir una idea nueva: crea una clase en `strategies.py`, agrégala a `STRATEGIES` y a `live_signal()`.

## 3. Incubate — `incubate/`
Bot con tamaño mínimo ($10 es el mínimo de HyperLiquid). Checklist:

- [x] Controles de riesgo (pérdida diaria máxima, tamaño máximo, cierre de emergencia)
- [x] Estrategia del backtest (mismas reglas, vía `live_signal`)
- [x] Entrada limit o market (`ENTRY_TYPE`)
- [x] Revisa la posición y solo entra si no hay ninguna (`get_position()`)
- [x] Cancela todas las órdenes antes de abrir (`cancel_all_orders()`)
- [x] Ajuste de decimales en size y price, todo float (`round_size()` / `round_price()`)
- [x] `open_order_deluxe()` para órdenes con stop loss y take profit
- [x] Loop `while True` con `schedule` cada minuto
- [x] `DEBUG = False` antes de lanzar
- [x] Lanzar con $10
- [ ] Revisar a las pocas horas, luego cada 12 horas (`incubate/bot_log.csv`)

```bash
python -m src.rbi.incubate.bot --cycles 300   # simulación rápida (DRY_RUN)
python -m src.rbi.incubate.bot                # DRY_RUN en tiempo real
python -m src.rbi.incubate.bot --testnet      # testnet de HyperLiquid
python -m src.rbi.incubate.bot --live         # dinero real
```

Para `--live` / `--testnet` pon esto en `.env` (nunca lo subas a GitHub):
```
HL_SECRET_KEY=0x...          # clave privada de una API wallet de HyperLiquid
HL_ACCOUNT_ADDRESS=0x...     # dirección de tu cuenta principal
```

> No es consejo financiero. Empieza siempre en DRY_RUN y luego en testnet.
