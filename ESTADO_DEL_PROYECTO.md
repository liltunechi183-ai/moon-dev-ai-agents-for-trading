# 🐋 Estado del proyecto — Whale Shadow Bot (dónde nos quedamos)

**Última actualización:** 30 nov 2026 · Rama: `claude/sharp-wozniak-0ku9af`

## Qué está hecho y funcionando
- Bot `src/bots/whale_shadow/whale_shadow.py` reconstruido del video de Moon Dev
  (fases HUNT → ARM → RIDE → salida).
- Lee ballenas de BTC en **Hyperliquid** (datos públicos, gratis: escaneo del leaderboard,
  no hace falta la API de pago de Moon Dev).
- Opera en **Coinbase** (EE. UU.), spot, solo largos, $10 por operación.
- **Modo papel** activo (`WHALE_SHADOW_DRY_RUN=true`): no usa dinero real.
- **Avisos ntfy** al celular: arranque, ballena fijada, entrada, salida, errores. ✅ Probado.
- `check_setup.py` dio ✅ en Hyperliquid, leaderboard y Coinbase en la Mac del usuario.

## Cómo retomar después de apagar la Mac
```bash
cd ~/whale-bot
```
```bash
./start_whale_bot.sh
```

## Archivos solo locales (NO están en GitHub, haz copia si quieres)
- `~/whale-bot/.env` → `WHALE_SHADOW_EXCHANGE=coinbase`, `WHALE_SHADOW_DRY_RUN=true`, `NTFY_TOPIC=...`
- `~/whale-bot/src/bots/whale_shadow/whale_shadow_log.csv` → historial de operaciones de papel

## Próximos pasos pendientes
1. Dejarlo 1–2 semanas en papel y revisar el CSV.
2. Si nunca fija ballena en un día: agregar `WHALE_SCAN_TOP_N=500` y `NEAR_LIQ_MAX_PCT=40` al `.env`.
3. Solo si los resultados son buenos: claves de Coinbase (permiso Trade, sin retiro) y
   `WHALE_SHADOW_DRY_RUN=false` (paso 7 de `src/bots/whale_shadow/README.md`).

## Para una nueva sesión con Claude
Di: *"Lee ESTADO_DEL_PROYECTO.md en la rama claude/sharp-wozniak-0ku9af y seguimos."*
