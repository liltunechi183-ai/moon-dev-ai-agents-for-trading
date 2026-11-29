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
### Estrategias incluidas
| clave | idea | de dónde sale |
|---|---|---|
| `sma_cross` | cruce de medias | libros trend following |
| `rsi_mr` | reversión con RSI | papers de mean reversion |
| `bb_breakout` | ruptura de Bollinger | videos / podcasts |
| `funding_fade` | funding extremo negativo → long | podcast (usa funding de HyperLiquid) |
| `ai_agent_rules` | reglas del AI Trading Agent (MA20/MA40, RSI, volumen) | `src/agents/trading_agent.py` |
| `sd_zones` | zonas de oferta/demanda | `nice_funcs.supply_demand_zones()` |
| `donchian` | breakout de N velas con stop ATR | `breakout_entry` de `bot.py` |
| `macd_trend` | MACD a favor de la EMA 200 | análisis técnico clásico |

Cada estrategia define sus reglas **una sola vez** (`signals_xxx` en `strategies.py`). El backtest y el bot usan la misma función, así que lo que pruebas es lo que corre en vivo.

Para añadir una idea nueva: escribe `signals_xxx(df, p)`, crea la clase con `_make(...)` y agrégala a `STRATEGIES` (y a `OPT_GRIDS` si quieres optimizarla).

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

### Conexión con el AI Trading Agent
El bot puede pedir confirmación al agente IA del repo (mismo `TRADING_PROMPT`, ahora en `src/agents/prompts.py`) antes de cada entrada:

```bash
python -m src.rbi.incubate.bot --strategy macd_trend --ai
```
- Solo entra si la estrategia dice BUY **y** el agente dice BUY con confianza ≥ `AI_MIN_CONFIDENCE` (60%).
- Cada decisión se guarda en `incubate/ai_decisions.csv`.
- Para saber si la IA ayuda de verdad:
```bash
python -m src.rbi.incubate.ai_report --hours 24
```
  Compara el retorno 24h después de las señales que la IA aprobó vs. las que rechazó. Si las rechazadas rinden igual o mejor, apaga el filtro.
- Requiere `ANTHROPIC_KEY` en `.env`. Modelo por defecto `claude-haiku-5-5` (cámbialo con `RBI_AI_MODEL`).

Para `--live` / `--testnet` pon esto en `.env` (nunca lo subas a GitHub):
```
HL_SECRET_KEY=0x...          # clave privada de una API wallet de HyperLiquid
HL_ACCOUNT_ADDRESS=0x...     # dirección de tu cuenta principal
```

> No es consejo financiero. Empieza siempre en DRY_RUN y luego en testnet.
