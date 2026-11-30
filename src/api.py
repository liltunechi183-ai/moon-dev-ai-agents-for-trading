"""
🌙 MoonDevAPI client

Two calls the Whale Shadow Bot needs:

    get_positions_all()            -> {'symbols': {'BTC': {'longs': [...], 'shorts': [...]}}}
    get_user_fills(address, limit) -> {'fills': [...]}

If MOONDEV_API_KEY (and MOONDEV_API_URL) are set in .env, calls go to the
Moon Dev API. Without a key, a FREE fallback builds the exact same shape
straight from Hyperliquid: it scans the biggest accounts on the public
leaderboard and keeps positions within NEAR_LIQ_MAX_PCT of liquidation.

Each position row looks like:
    {'address', 'coin', 'entry_price', 'liq_price', 'value', 'size',
     'distance_pct', 'leverage'}
"""

import os
import time
from concurrent.futures import ThreadPoolExecutor

import requests

HL_INFO_URL = 'https://api.hyperliquid.xyz/info'
HL_LEADERBOARD_URL = 'https://stats-data.hyperliquid.xyz/Mainnet/leaderboard'


class MoonDevAPI:
    def __init__(self, api_key=None, base_url=None):
        self.api_key = api_key or os.getenv('MOONDEV_API_KEY')
        self.base_url = (base_url or os.getenv('MOONDEV_API_URL', '')).rstrip('/')
        # free fallback knobs
        self.scan_top_n = int(os.getenv('WHALE_SCAN_TOP_N', '200'))
        self.near_liq_max_pct = float(os.getenv('NEAR_LIQ_MAX_PCT', '20'))
        self.cache_seconds = int(os.getenv('WHALE_SCAN_CACHE_SECONDS', '60'))
        self._cache = (0, None)
        self._leaderboard = (0, [])

    @property
    def use_moondev(self):
        return bool(self.api_key and self.base_url)

    # ------------------------------------------------------------------ public
    def get_positions_all(self):
        if self.use_moondev:
            r = requests.get(f'{self.base_url}/api/positions/all',
                             headers={'X-API-Key': self.api_key}, timeout=30)
            r.raise_for_status()
            return r.json()

        ts, data = self._cache
        if data is not None and time.time() - ts < self.cache_seconds:
            return data
        data = self._scan_hyperliquid()
        self._cache = (time.time(), data)
        return data

    def get_user_fills(self, address, limit=2000):
        if self.use_moondev:
            r = requests.get(f'{self.base_url}/api/fills/{address}',
                             params={'limit': limit},
                             headers={'X-API-Key': self.api_key}, timeout=30)
            r.raise_for_status()
            return r.json()

        r = requests.post(HL_INFO_URL, json={'type': 'userFills', 'user': address},
                          timeout=15)
        r.raise_for_status()
        return {'fills': r.json()[:limit]}

    # ------------------------------------------------------- free fallback
    def _top_addresses(self):
        ts, addrs = self._leaderboard
        if addrs and time.time() - ts < 3600:
            return addrs
        r = requests.get(HL_LEADERBOARD_URL, timeout=60)
        r.raise_for_status()
        rows = r.json().get('leaderboardRows', [])
        rows.sort(key=lambda x: float(x.get('accountValue', 0) or 0), reverse=True)
        addrs = [x['ethAddress'] for x in rows[:self.scan_top_n]]
        self._leaderboard = (time.time(), addrs)
        return addrs

    def _mids(self):
        r = requests.post(HL_INFO_URL, json={'type': 'allMids'}, timeout=15)
        r.raise_for_status()
        return {k: float(v) for k, v in r.json().items()}

    @staticmethod
    def _state(address):
        try:
            r = requests.post(HL_INFO_URL, timeout=15,
                              json={'type': 'clearinghouseState', 'user': address})
            r.raise_for_status()
            return address, r.json()
        except Exception:
            return address, None

    def _scan_hyperliquid(self):
        mids = self._mids()
        symbols = {}
        with ThreadPoolExecutor(max_workers=8) as pool:
            for address, state in pool.map(self._state, self._top_addresses()):
                if not state:
                    continue
                for ap in state.get('assetPositions', []):
                    p = ap['position']
                    szi = float(p['szi'])
                    liq = p.get('liquidationPx')
                    coin = p['coin']
                    mark = mids.get(coin)
                    if szi == 0 or not liq or not mark:
                        continue
                    liq = float(liq)
                    distance_pct = abs(liq - mark) / mark * 100
                    if distance_pct > self.near_liq_max_pct:
                        continue
                    row = {
                        'address': address,
                        'coin': coin,
                        'entry_price': float(p['entryPx']),
                        'liq_price': liq,
                        'value': abs(float(p['positionValue'])),
                        'size': abs(szi),
                        'distance_pct': distance_pct,
                        'leverage': float((p.get('leverage') or {}).get('value', 0)),
                    }
                    book = symbols.setdefault(coin, {'longs': [], 'shorts': []})
                    book['longs' if szi > 0 else 'shorts'].append(row)
        return {'symbols': symbols}
