# Sistema RBI para Algo Trading

**RBI = Research, Backtest, Incubate** (investigar, probar con datos históricos, incubar)

Para automatizar tu trading primero investigas estrategias, después las pruebas con un backtest para ver si funcionaron en el pasado. Si funcionaron no hay garantía, pero es mucho más probable que funcionen en el futuro. Por último las incubas en un bot con tamaño mínimo y escalas despacio.

```
 RESEARCH  ──►  BACKTEST  ──►  INCUBATE
 ideas_backlog   backtesting.py   bot $10 en Solana (Jupiter)
      ▲              │ no pasa          │ revisar cada 12h
      └──────────────┘                  ▼ si va bien, escalar despacio
```

**Exchange:** por defecto opera en **Solana con Jupiter** (disponible en EE.UU.). Sirve para los tokens que ves en pump.fun y Fomo: compras y vendes esos mismos tokens desde tu propia wallet. HyperLiquid sigue como opción (`--exchange hyperliquid`), pero no está disponible en EE.UU. No uses VPN para entrar.

---

## Paso a paso en tu Mac (primera vez)

Abre la app **Terminal** y pega un comando a la vez.

**1. Descarga el código y entra a la rama del sistema RBI**
```bash
git clone https://github.com/liltunechi183-ai/moon-dev-ai-agents-for-trading.git
cd moon-dev-ai-agents-for-trading
git checkout claude/festive-pasteur-veg07m
```

**2. Crea un entorno de Python e instala todo**
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```
Cada vez que abras una Terminal nueva: `cd moon-dev-ai-agents-for-trading` y luego `source venv/bin/activate`.

**3. Prueba que todo funciona, sin claves y sin dinero (datos de prueba)**
```bash
python -m src.rbi.backtest.run_backtest --synthetic
python -m src.rbi.incubate.bot --cycles 300
```

**4. Backtest con datos reales, gratis.** Los datos vienen de **GeckoTerminal**: no necesitas cuenta, clave ni tarjeta. Copia el "mint" / contract address del token en pump.fun, Dexscreener o GeckoTerminal:
```bash
python -m src.rbi.backtest.run_backtest --token 9BB6NFEcjBCtnNLFko2FqVQBq8HHM13kCyYcdQbgpump
```
El plan gratis de GeckoTerminal da hasta 180 días de historia y unas 30 consultas por minuto. Si se pasa del límite, el programa espera solo y reintenta.

**5. Bot simulado con precios reales** (no gasta dinero):
```bash
python -m src.rbi.incubate.bot --token <MINT> --strategy <la que pasó el backtest>
```

**6. Para dinero real: crea tu archivo `.env`.** Copia la plantilla y ábrela para editarla:
```bash
cp ".env example" .env
open -e .env
```
| Variable | ¿Para qué? | ¿Dónde se consigue? | ¿Obligatoria? |
|---|---|---|---|
| `SOLANA_PRIVATE_KEY` | firmar las compras y ventas | Phantom/Solflare → crea una wallet **nueva** → exportar clave privada | solo para `--live` |
| `ANTHROPIC_KEY` | filtro de IA (`--ai`) | console.anthropic.com | solo para `--ai` |
| `RPC_ENDPOINT` | conexión a Solana más rápida | Helius / QuickNode | opcional |
| `JUPITER_API_KEY` | más límite de uso en Jupiter | portal.jup.ag (gratis) | opcional |
| `BIRDEYE_API_KEY` | datos de Birdeye en vez de GeckoTerminal | birdeye.so (de pago) | **no hace falta** |

> **Seguridad:** usa una wallet **solo para el bot**, con poco dinero (por ejemplo $20 en USDC y ~$2 en SOL para las comisiones). **Nunca compartas tu `.env` ni tu clave privada con nadie, ni conmigo.** El archivo `.env` ya está en `.gitignore`, así que no se sube a GitHub.

**7. Dinero real, con tamaño mínimo** (solo cuando los pasos 4 y 5 se vean bien):
```bash
python -m src.rbi.incubate.bot --live --token <MINT> --strategy <la que pasó>
```
Revisa `src/rbi/incubate/bot_log.csv` a las pocas horas, y después cada 12 horas. Para detenerlo: `Ctrl + C`.

---

## Escáner de tokens — encuentra qué token y qué estrategia funcionan
En vez de probar tokens uno por uno, el escáner:
1. Toma los tokens del momento en GeckoTerminal (trending o los de más volumen).
2. Los pasa por el filtro anti-rug.
3. Les hace backtest con todas las estrategias.
4. Te da un ranking y el comando exacto para incubar las combinaciones que pasan.

```bash
python -m src.rbi.scan                         # 10 tokens trending (~30 s por token)
python -m src.rbi.scan --top 20 --source volume
python -m src.rbi.scan --tokens MINT1 MINT2    # tu propia lista
```
> **Cuidado con la suerte:** el escáner prueba muchas combinaciones (10 tokens × 10 estrategias × 3 timeframes = 300 pruebas). Algunas van a "pasar" por pura casualidad. Por eso lo que pasa se **incuba con $10**, no se le pone dinero de verdad todavía.

## Copy trading — copiar otra wallet de Solana
**Paso 1: analiza la wallet antes de copiarla.** Revisa sus trades reales (solo los que ella firmó) y estima si gana dinero:
```bash
python -m src.rbi.copytrade.analyze <WALLET> --limit 3000
```
**Paso 2: cópiala en modo simulado** (precios reales, sin dinero):
```bash
python -m src.rbi.copytrade.copy_bot <WALLET>
```
**Paso 3: solo si el simulado va bien durante días, usa dinero real:** `--live` (necesita `SOLANA_PRIVATE_KEY` y USDC en la wallet).

Qué hace el bot de copia:
- Copia las compras con un tamaño fijo (`COPY_USD = 10`) y las ventas en la misma proporción (si el líder vende 50%, vende 50%).
- Pasa cada compra por el filtro anti-rug.
- Limita las posiciones (máximo 3), la pérdida diaria ($10) y tiene un stop loss propio (-30%).
- No copia trades con más de 5 minutos de retraso, ni los trades viejos de antes de arrancar.
- Configuración al inicio de `src/rbi/copytrade/copy_bot.py`. Registro en `copytrade/copy_log.csv`.

> **Riesgos del copy trading:** siempre compras **después** que el líder, a peor precio. Si el líder es un insider o el creador del token, puede estar vendiéndote a ti. El RPC público revisa la wallet cada 20 segundos; para ir más rápido usa un `RPC_ENDPOINT` gratis de Helius.

## Notificaciones al celular (ntfy)
1. Instala la app **ntfy** en tu celular y suscríbete a un tema con un nombre difícil de adivinar (el nombre funciona como contraseña).
2. Pon ese nombre en tu `.env`: `NTFY_TOPIC=tu-tema-secreto`
3. Prueba: `python -m src.rbi.notify`

Qué te avisa:
- **Copy bot:** cada vez que la wallet líder **compra o vende**, con el token, el monto, un link a Dexscreener y qué hizo el bot (copió o rechazó y por qué). También los stop loss.
- **Bot de incubación:** cuando compra, vende, toca stop loss / take profit / trailing stop, llega al límite de pérdida diaria, o hay un error. Los `no_signal` de cada minuto no se notifican, para no hacer spam.

### Vigilante de wallet (solo avisos, sin copiar)
Te manda a un tema de ntfy **propio** cada compra y venta de una wallet, con el monto, la liquidez del pool, un link a Dexscreener y un botón para ver la transacción en Solscan. No copia nada ni usa dinero.
```bash
python -m src.rbi.copytrade.watch <WALLET> --topic <tema-solo-para-esta-wallet>
python -m src.rbi.copytrade.watch <WALLET> --topic <tema> --last 3   # manda también sus 3 últimos trades, como prueba
```
Si lo detienes y lo vuelves a arrancar, te avisa de los trades que pasaron mientras estaba apagado (marcados como "atrasado").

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
Prueba cada estrategia en **varios timeframes** con `backtesting.py`:
- **Solana** (`--token`): datos gratis de GeckoTerminal (o Birdeye si pones su clave). Timeframes 5m / 15m / 1h. Comisión por defecto de 0.5% por lado, porque fees y slippage en memecoins son altos.
- **HyperLiquid** (`--coin`): datos públicos. Timeframes 15m / 1h / 4h.

Una estrategia pasa si cumple `PASS_RULES` (retorno > 0, Sharpe ≥ 0.5, drawdown ≥ -25%, ≥ 10 trades) en al menos 2 de 3 timeframes.

```bash
python -m src.rbi.backtest.run_backtest --token <MINT>
python -m src.rbi.backtest.run_backtest --token <MINT> --strategy donchian --optimize --plot
python -m src.rbi.backtest.run_backtest --synthetic      # probar sin internet
```

### Estrategias incluidas
| clave | idea | de dónde sale |
|---|---|---|
| `sma_cross` | cruce de medias | libros trend following |
| `rsi_mr` | reversión con RSI | papers de mean reversion |
| `bb_breakout` | ruptura de Bollinger | videos / podcasts |
| `funding_fade` | funding extremo negativo → long | podcast (**solo HyperLiquid**: en Solana no hay funding, así que se excluye solo) |
| `ai_agent_rules` | reglas del AI Trading Agent (MA20/MA40, RSI, volumen) | `src/agents/trading_agent.py` |
| `sd_zones` | zonas de oferta/demanda | `nice_funcs.supply_demand_zones()` |
| `donchian` | breakout de N velas con stop ATR | `breakout_entry` de `bot.py` |
| `macd_trend` | MACD a favor de la EMA 200 | análisis técnico clásico |
| `volume_breakout` | explosión de volumen + rompe el máximo reciente, con trailing stop | memecoins |
| `trend_pullback` | en tendencia alcista, compra el "dip" cuando el RSI rebota, con trailing stop | memecoins |
| `vwap_reclaim` | el precio recupera el VWAP con volumen, con trailing stop | memecoins |

**Trailing stop:** un stop loss que sube con el precio y nunca baja. Si el token sube a $2 y el trailing es de 12%, el stop queda en $1.76: aseguras ganancia sin vender antes de tiempo. Lo usan las 3 estrategias de memecoins, tanto en el backtest como en el bot.

**Stop loss, take profit y trailing salen de cada estrategia**, igual en el backtest y en el bot. Para cambiarlos usa `STRATEGY_PARAMS` en `bot.py`.

Cada estrategia define sus reglas **una sola vez** (`signals_xxx` en `strategies.py`). El backtest y el bot usan la misma función, así que lo que pruebas es lo que corre en vivo.

Para añadir una idea nueva: escribe `signals_xxx(df, p)`, crea la clase con `_make(...)` y agrégala a `STRATEGIES` (y a `OPT_GRIDS` si quieres optimizarla).

## 3. Incubate — `incubate/`
Bot con tamaño mínimo ($10). Checklist:

- [x] Controles de riesgo (pérdida diaria máxima, tamaño máximo, cierre de emergencia)
- [x] **Filtro anti-rug en Solana**: no compra si la liquidez del pool real es menor a $50k, si casi no tiene volumen, si el creador puede congelar el token o crear más, si está marcado como honeypot, o si los 10 mayores holders tienen más del 50%. La liquidez se mide en el pool con más volumen, porque GeckoTerminal lista pools falsos con liquidez inflada. El filtro reduce el riesgo, pero no es una garantía.
- [x] Estrategia del backtest (mismas reglas, vía `live_signal`)
- [x] Entrada limit o market (`ENTRY_TYPE`; en Solana/Jupiter siempre es market, con slippage máximo de 3%)
- [x] Revisa la posición y solo entra si no hay ninguna (`get_position()`)
- [x] Cancela todas las órdenes antes de abrir (`cancel_all_orders()`)
- [x] Ajuste de decimales en size y price, todo float (`round_size()` / `round_price()`)
- [x] `open_order_deluxe()` con stop loss y take profit. En Solana no existen órdenes SL en el exchange: el bot guarda el SL/TP en `sol_state.json` y vende él mismo cuando el precio los toca
- [x] Loop `while True` con `schedule` cada minuto
- [x] `DEBUG = False` antes de lanzar
- [x] Lanzar con $10
- [ ] Revisar a las pocas horas, luego cada 12 horas (`incubate/bot_log.csv`)

```bash
python -m src.rbi.incubate.bot --cycles 300               # simulación rápida
python -m src.rbi.incubate.bot --token <MINT>             # simulado en tiempo real (Solana)
python -m src.rbi.incubate.bot --live --token <MINT>      # dinero real (Solana / Jupiter)
python -m src.rbi.incubate.bot --exchange hyperliquid     # HyperLiquid (no disponible en EE.UU.)
```

**Importante para memecoins:**
- Solo compras (no hay shorts en spot).
- El bot paga con **USDC**, así que necesita USDC en la wallet, más un poco de SOL para las comisiones de red.
- Si el bot está apagado, el SL/TP no se ejecuta. Déjalo corriendo, o vende a mano.
- Los tokens de pump.fun que todavía no se graduaron pueden no tener ruta en Jupiter. En ese caso el bot registra el error y no compra.

### Conexión con el AI Trading Agent
El bot puede pedir confirmación al agente IA del repo (mismo `TRADING_PROMPT`, ahora en `src/agents/prompts.py`) antes de cada entrada:

```bash
python -m src.rbi.incubate.bot --token <MINT> --strategy macd_trend --ai
```
- Solo entra si la estrategia dice BUY **y** el agente dice BUY con confianza ≥ `AI_MIN_CONFIDENCE` (60%).
- Cada decisión se guarda en `incubate/ai_decisions.csv`.
- Para saber si la IA ayuda de verdad:
```bash
python -m src.rbi.incubate.ai_report --hours 24
```
  Compara el retorno 24h después de las señales que la IA aprobó vs. las que rechazó. Si las rechazadas rinden igual o mejor, apaga el filtro.
- Requiere `ANTHROPIC_KEY` en `.env`. Modelo por defecto `claude-haiku-5-5` (cámbialo con `RBI_AI_MODEL`).

> No es consejo financiero. Las memecoins pueden caer a cero. Empieza siempre en simulación y con poco dinero.
