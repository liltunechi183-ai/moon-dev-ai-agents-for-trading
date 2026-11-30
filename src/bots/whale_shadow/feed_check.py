"""
🌙 Moon Dev's feed check
Which fills feed is fresher today? Compares the newest fill each feed
returns for a whale address, so you can set FILLS_SOURCE in whale_shadow.py.

    python src/bots/whale_shadow/feed_check.py 0xWHALE_ADDRESS
"""
import os
import sys
import time

import requests
from dotenv import load_dotenv

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))
from api import MoonDevAPI

load_dotenv()
HL_INFO_URL = 'https://api.hyperliquid.xyz/info'


def newest(fills):
    return max((f.get('time', 0) for f in fills), default=0)


def main():
    if len(sys.argv) < 2:
        print('usage: python feed_check.py 0xADDRESS')
        sys.exit(1)
    address = sys.argv[1]
    now = time.time() * 1000

    t0 = time.time()
    r = requests.post(HL_INFO_URL, json={'type': 'userFills', 'user': address}, timeout=15)
    r.raise_for_status()
    hl = r.json()
    print(f"🌊 hyperliquid: {len(hl)} fills | newest {(now - newest(hl)) / 1000:,.0f}s ago "
          f"| took {time.time() - t0:.2f}s")

    api = MoonDevAPI()
    if not api.use_moondev:
        print('🌙 moondev: no MOONDEV_API_KEY / MOONDEV_API_URL in .env, skipping')
        return
    t0 = time.time()
    md = api.get_user_fills(address, limit=2000)['fills']
    print(f"🌙 moondev: {len(md)} fills | newest {(now - newest(md)) / 1000:,.0f}s ago "
          f"| took {time.time() - t0:.2f}s")
    print('✅ fresher feed:', 'moondev' if newest(md) > newest(hl) else 'hyperliquid')


if __name__ == '__main__':
    main()
