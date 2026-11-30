"""
🌙 Moon Dev's Coinbase nice_funcs (US-friendly executor)

Same six helpers as bots/hyperliquid/nice_funcs.py, same signatures, so the
Whale Shadow Bot can READ whales on Hyperliquid (public blockchain data) and
TRADE on Coinbase Advanced Trade, which is available to US residents.

    ask_bid()                  best bid / ask off the Coinbase book (public, no key)
    limit_order()              marketable order, size rounded to the product
    get_position()             the position THIS bot opened (tracked in a JSON file)
    cancel_all_orders()        cancel open orders on the product
    adjust_leverage_usd_size() $ amount -> BTC size (spot = no leverage)
    kill_switch_mkt()          market sell what the bot bought, loop until flat

SPOT ONLY: you can buy BTC and sell it back, you cannot short. The bot only
shadows LONG whales when EXCHANGE = 'coinbase' (CAN_SHORT = False).

The bot never touches BTC you already held: it only sells what it bought,
which it records in coinbase_position.json.

Keys: create a Coinbase Developer Platform (CDP) API key with "trade"
permission and put COINBASE_API_KEY / COINBASE_API_SECRET in .env.
"""

import json
import os
import time
import uuid

import requests

CAN_SHORT = False
PRODUCT_SUFFIX = os.getenv('COINBASE_QUOTE', 'USD')
PUBLIC_URL = 'https://api.coinbase.com/api/v3/brokerage/market'
POSITION_FILE = os.path.join(os.path.dirname(__file__), 'coinbase_position.json')
BASE_DECIMALS = 8  # BTC-USD base increment is 0.00000001


def product_id(coin):
    return f'{coin}-{PRODUCT_SUFFIX}'


def make_client():
    """Authenticated Coinbase REST client from .env keys"""
    from coinbase.rest import RESTClient
    key = os.getenv('COINBASE_API_KEY')
    secret = os.getenv('COINBASE_API_SECRET')
    if not key or not secret:
        raise RuntimeError('COINBASE_API_KEY / COINBASE_API_SECRET missing in .env')
    # .env files usually store the PEM with literal \n
    return RESTClient(api_key=key, api_secret=secret.replace('\\n', '\n'))


def _d(resp):
    """SDK responses are objects in new versions, dicts in old ones"""
    return resp.to_dict() if hasattr(resp, 'to_dict') else resp


# ------------------------------------------------------------ position file
def _load_pos():
    try:
        with open(POSITION_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_pos(data):
    with open(POSITION_FILE, 'w') as f:
        json.dump(data, f, indent=2)


# ------------------------------------------------------------ the six helpers
def ask_bid(symbol):
    """Best ask and bid off the public Coinbase book (no key needed)

    Returns (ask, bid, l2) where l2 = [bids, asks] like Hyperliquid's levels.
    """
    r = requests.get(f'{PUBLIC_URL}/product_book',
                     params={'product_id': product_id(symbol), 'limit': 5}, timeout=15)
    r.raise_for_status()
    book = r.json()['pricebook']
    bids = [{'px': b['price'], 'sz': b['size']} for b in book['bids']]
    asks = [{'px': a['price'], 'sz': a['size']} for a in book['asks']]
    return float(asks[0]['px']), float(bids[0]['px']), [bids, asks]


def limit_order(coin, is_buy, sz, limit_px, reduce_only, account):
    """Send the order. We already waited for our price, so it goes as a
    market order (fills now). Records the fill in coinbase_position.json."""
    pid = product_id(coin)
    sz = round(abs(sz), BASE_DECIMALS)
    side = 'BUY' if is_buy else 'SELL'
    print(f'🌙 Moon Dev Coinbase {side} {sz} {pid} (ref px ${limit_px:,.2f})')

    if not is_buy:
        held = float(_load_pos().get('size', 0))
        sz = round(min(sz, held), BASE_DECIMALS)
        if sz <= 0:
            print('🌙 nothing of ours to sell')
            return None

    coid = str(uuid.uuid4())
    if is_buy:
        resp = _d(account.market_order_buy(client_order_id=coid, product_id=pid,
                                           base_size=f'{sz:.8f}'))
    else:
        resp = _d(account.market_order_sell(client_order_id=coid, product_id=pid,
                                            base_size=f'{sz:.8f}'))
    print(f'Raw order result: {resp}')
    if not resp.get('success', False):
        print(f"❌ order rejected: {resp.get('error_response') or resp}")
        return resp

    order_id = (resp.get('success_response') or {}).get('order_id') or resp.get('order_id')
    filled, avg_px = 0.0, limit_px
    for _ in range(10):
        order = _d(account.get_order(order_id)).get('order', {})
        filled = float(order.get('filled_size') or 0)
        avg_px = float(order.get('average_filled_price') or limit_px)
        if order.get('status') in ('FILLED', 'CANCELLED', 'EXPIRED', 'FAILED'):
            break
        time.sleep(1)

    pos = _load_pos()
    size, entry = float(pos.get('size', 0)), float(pos.get('entry_px', 0))
    if is_buy:
        new_size = size + filled
        entry = (size * entry + filled * avg_px) / new_size if new_size else 0
        size = new_size
    else:
        size = max(0.0, size - filled)
        if size < 10 ** -BASE_DECIMALS:
            size, entry = 0.0, 0.0
    _save_pos({'coin': coin, 'size': round(size, BASE_DECIMALS), 'entry_px': entry})
    print(f'✅ filled {filled} @ ${avg_px:,.2f} | bot position {size} {coin}')
    return resp


def get_position(symbol, account):
    """The position this bot opened.

    Returns (positions, in_pos, size, pos_sym, entry_px, pnl_perc, long)
    """
    pos = _load_pos()
    size = float(pos.get('size', 0)) if pos.get('coin', symbol) == symbol else 0.0
    if size <= 0:
        return [], False, 0, None, 0, 0, None
    entry = float(pos.get('entry_px', 0))
    ask, bid, _ = ask_bid(symbol)
    pnl = ((bid - entry) / entry * 100) if entry else 0
    return [pos], True, size, symbol, entry, pnl, True


def cancel_all_orders(account):
    """Cancel open orders on the products this bot trades"""
    resp = _d(account.list_orders(order_status=['OPEN']))
    ids = [o['order_id'] for o in resp.get('orders', [])
           if o.get('product_id', '').endswith(f'-{PRODUCT_SUFFIX}')]
    print(f'🌙 cancelling {len(ids)} open orders')
    if ids:
        account.cancel_orders(order_ids=ids)


def adjust_leverage_usd_size(symbol, usd_size, leverage, account):
    """Spot has no leverage: $ amount -> coin size at the current ask.

    Returns (1, size). The leverage argument is ignored on purpose.
    """
    ask, bid, _ = ask_bid(symbol)
    size = round(usd_size / ask, BASE_DECIMALS)
    print(f'🌙 spot size for ${usd_size}: {size} {symbol} (no leverage on spot)')
    return 1, size


def kill_switch_mkt(symbol, account):
    """Sell everything the bot bought, loop until flat"""
    _, in_pos, size, _, _, _, _ = get_position(symbol, account)
    tries = 0
    while in_pos and tries < 5:
        cancel_all_orders(account)
        ask, bid, _ = ask_bid(symbol)
        limit_order(symbol, False, size, bid, True, account)
        time.sleep(2)
        _, in_pos, size, _, _, _, _ = get_position(symbol, account)
        tries += 1
    print('🌙 position fully closed' if not in_pos else '⚠️ could not fully close, check Coinbase')
