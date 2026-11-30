# 🐋 Moon Dev's Whale Shadow Bot

Copia el **lado** de una ballena de BTC en Hyperliquid (posición > $30M cerca de liquidación),
pero nunca su **timing**: entra tarde (tras un retroceso) y sale antes (en cuanto la ballena empieza a cerrar).

Fases: `HUNT` → `ARM` → `RIDE` → salida.

## Instalar

```bash
pip install -r requirements.txt
```

## Correr (modo papel, por defecto)

```bash
python src/bots/whale_shadow/whale_shadow.py
```

`DRY_RUN` viene encendido: imprime cada operación y no envía ninguna orden.
Cada decisión queda en `src/bots/whale_shadow/whale_shadow_log.csv`.

## Variables de `.env`

| Variable | Para qué |
|---|---|
| `HYPER_LIQUID_KEY` | Clave privada de la wallet de Hyperliquid (solo para operar en vivo) |
| `WHALE_SHADOW_DRY_RUN=false` | Activa el modo en vivo |
| `MOONDEV_API_KEY`, `MOONDEV_API_URL` | Opcional: usar la API de Moon Dev para posiciones cerca de liquidación |
| `WHALE_SCAN_TOP_N` (200), `NEAR_LIQ_MAX_PCT` (20) | Escaneo gratuito alternativo (leaderboard de Hyperliquid) si no hay API key |

## Archivos

- `whale_shadow.py` — el bot (config, estado, las tres fases, loop)
- `feed_check.py` — compara qué feed de fills está más fresco hoy
- `../hyperliquid/nice_funcs.py` — los seis helpers: `ask_bid`, `limit_order`, `get_position`,
  `cancel_all_orders`, `adjust_leverage_usd_size`, `kill_switch_mkt`
- `../../api.py` — cliente `MoonDevAPI` con alternativa gratuita
