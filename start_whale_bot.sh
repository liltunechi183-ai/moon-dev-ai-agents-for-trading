#!/bin/bash
# 🌙 Arranca el Whale Shadow Bot con un solo comando (Mac):  ./start_whale_bot.sh
cd "$(dirname "$0")"
[ -d venv ] || python3 -m venv venv
source venv/bin/activate
pip install -q requests python-dotenv colorama eth-account hyperliquid-python-sdk coinbase-advanced-py
git pull -q || true
caffeinate -i python3 src/bots/whale_shadow/whale_shadow.py
