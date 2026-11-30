# 🐋 Moon Dev's Whale Shadow Bot — Guía paso a paso

El bot **lee** a las ballenas de BTC en Hyperliquid (datos públicos de la blockchain)
y copia su **lado**, entrando tarde (tras un retroceso) y saliendo antes que ellas.

Puede **operar** en dos lugares:

| `WHALE_SHADOW_EXCHANGE` | Dónde opera | ¿Para EE. UU.? | Largos / cortos |
|---|---|---|---|
| `coinbase` | Coinbase Advanced, BTC spot | ✅ Sí | Solo largos (spot no permite cortos) |
| `hyperliquid` | Hyperliquid perps | ❌ No (sus términos excluyen a residentes de EE. UU.) | Ambos |

> En EE. UU. usa `coinbase`. No uses VPN para entrar a Hyperliquid: viola sus términos
> y pueden congelar tus fondos.

---

## Paso 1 — Instalar Python

- **Mac:** descarga Python 3.11+ de https://www.python.org/downloads/ e instálalo.
- **Windows:** igual, y en el instalador marca **"Add Python to PATH"**.

Comprueba en la Terminal (Mac) o PowerShell (Windows):

```bash
python3 --version
```

(En Windows usa `python` en vez de `python3` en todos los comandos.)

## Paso 2 — Descargar el código

```bash
git clone https://github.com/liltunechi183-ai/moon-dev-ai-agents-for-trading.git
```

```bash
cd moon-dev-ai-agents-for-trading
```

```bash
git checkout claude/sharp-wozniak-0ku9af
```

## Paso 3 — Crear un entorno e instalar dependencias

Mac:

```bash
python3 -m venv venv
```

```bash
source venv/bin/activate
```

Windows:

```bash
python -m venv venv
```

```bash
venv\Scripts\activate
```

Luego (en los dos):

```bash
pip install requests python-dotenv colorama eth-account hyperliquid-python-sdk coinbase-advanced-py
```

## Paso 4 — Crear el archivo `.env`

En la carpeta principal del proyecto crea un archivo llamado `.env` con:

```
WHALE_SHADOW_EXCHANGE=coinbase
WHALE_SHADOW_DRY_RUN=true
```

## Paso 5 — Revisar las conexiones

```bash
python3 src/bots/whale_shadow/check_setup.py
```

Necesitas ✅ en **Hyperliquid public data** (para ver a las ballenas) y en
**Coinbase public prices**. Si los dos salen bien, sigue.

## Paso 6 — Correr en modo papel (sin dinero real)

```bash
python3 src/bots/whale_shadow/whale_shadow.py
```

Verás mensajes como `🔍 no BTC position over $30.0M`, `🐋 WHALE LOCKED`, `🎯 armed`,
`🚀 ENTERING LONG`, `🚪 EXIT`. Para detenerlo: `Ctrl + C`.

Cada decisión queda en `src/bots/whale_shadow/whale_shadow_log.csv` (se abre con Excel).
Déjalo varios días así y revisa si las operaciones de papel habrían ganado.

## Paso 7 — (Opcional) Operar en vivo con Coinbase

1. Entra a https://portal.cdp.coinbase.com/ → **API Keys** → crea una clave con permiso
   **Trade** (no le des permiso de **Transfer**/retiro).
2. Agrega al `.env`:

   ```
   COINBASE_API_KEY=organizations/xxx/apiKeys/xxx
   COINBASE_API_SECRET=-----BEGIN EC PRIVATE KEY-----\nxxxx\n-----END EC PRIVATE KEY-----\n
   ```

3. Vuelve a correr `check_setup.py` y confirma `✅ Coinbase API keys`.
4. Cambia `WHALE_SHADOW_DRY_RUN=false` y corre el bot.

En Coinbase el bot compra **$10** de BTC por operación (`POSITION_SIZE_USD`), sin
apalancamiento, y solo vende lo que él mismo compró (lo anota en
`src/bots/coinbase/coinbase_position.json`). Nunca toca el BTC que ya tenías.

---

## Variables de `.env`

| Variable | Para qué |
|---|---|
| `WHALE_SHADOW_EXCHANGE` | `coinbase` o `hyperliquid` |
| `WHALE_SHADOW_DRY_RUN` | `true` = papel (por defecto), `false` = en vivo |
| `COINBASE_API_KEY`, `COINBASE_API_SECRET` | Claves de Coinbase (solo en vivo) |
| `HYPER_LIQUID_KEY` | Clave de wallet de Hyperliquid (solo fuera de EE. UU.) |
| `MOONDEV_API_KEY`, `MOONDEV_API_URL` | Opcional: API de pago de Moon Dev |
| `WHALE_SCAN_TOP_N` (200), `NEAR_LIQ_MAX_PCT` (20) | Escaneo gratis de ballenas si no tienes API de Moon Dev |

## Archivos

- `whale_shadow.py`: el bot (config, estado, las tres fases y el loop)
- `check_setup.py`: revisa conexiones y claves
- `feed_check.py`: compara qué fuente de fills está más fresca
- `../coinbase/nice_funcs.py`: ejecución en Coinbase (EE. UU.)
- `../hyperliquid/nice_funcs.py`: ejecución en Hyperliquid
- `../../api.py`: cliente `MoonDevAPI` con alternativa gratuita
