"""
🌙 Moon Dev's setup check - run this FIRST on your computer.

    python src/bots/whale_shadow/check_setup.py

Tells you, one line each, what works from your internet connection:
  1. Hyperliquid public data (needed: this is where we READ the whales)
  2. Hyperliquid leaderboard  (needed if you have no Moon Dev API key)
  3. Coinbase public prices   (needed if WHALE_SHADOW_EXCHANGE=coinbase)
  4. Coinbase API keys        (only needed to trade live)
"""
import os
import sys

import requests
from dotenv import load_dotenv

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))
load_dotenv()


def check(name, fn):
    try:
        print(f'✅ {name}: {fn()}')
        return True
    except Exception as e:
        print(f'❌ {name}: {type(e).__name__}: {str(e)[:150]}')
        return False


def hl_mid():
    r = requests.post('https://api.hyperliquid.xyz/info', json={'type': 'allMids'}, timeout=15)
    r.raise_for_status()
    return f"BTC ${float(r.json()['BTC']):,.0f}"


def hl_leaderboard():
    r = requests.get('https://stats-data.hyperliquid.xyz/Mainnet/leaderboard', timeout=60)
    r.raise_for_status()
    return f"{len(r.json().get('leaderboardRows', []))} accounts"


def cb_book():
    from bots.coinbase import nice_funcs as cb
    ask, bid, _ = cb.ask_bid('BTC')
    return f'BTC-USD bid ${bid:,.2f} / ask ${ask:,.2f}'


def cb_keys():
    from bots.coinbase import nice_funcs as cb
    client = cb.make_client()
    accts = cb._d(client.get_accounts()).get('accounts', [])
    usd = sum(float(a['available_balance']['value']) for a in accts
              if a.get('currency') in ('USD', 'USDC'))
    return f'keys OK, ${usd:,.2f} USD/USDC available'


if __name__ == '__main__':
    print('🌙 Moon Dev setup check\n')
    ok_hl = check('Hyperliquid public data', hl_mid)
    check('Hyperliquid leaderboard', hl_leaderboard)
    ok_cb = check('Coinbase public prices', cb_book)
    if os.getenv('COINBASE_API_KEY'):
        check('Coinbase API keys', cb_keys)
    else:
        print('⏭️  Coinbase API keys: not set (fine for paper mode)')
    print()
    if ok_hl and ok_cb:
        print('🚀 Ready: WHALE_SHADOW_EXCHANGE=coinbase will work in paper mode.')
    elif not ok_hl:
        print('⚠️  Hyperliquid data is not reachable from this connection. '
              'Without it the bot cannot see the whales.')
