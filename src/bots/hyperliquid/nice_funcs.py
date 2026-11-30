"""
🌙 Moon Dev's Hyperliquid nice_funcs
The six helpers the Whale Shadow Bot borrows (see the appendix slides):

    ask_bid()                  best bid and ask off the L2 book
    limit_order()              places it, rounds size to the symbol
    get_position()             our size, entry and pnl
    cancel_all_orders()        always called before we act
    adjust_leverage_usd_size() $10 margin and 3x, into a BTC size
    kill_switch_mkt()          loops until the position is actually flat

Uses the official hyperliquid-python-sdk for signing.
"""

import json
import time

import requests
from hyperliquid.exchange import Exchange
from hyperliquid.info import Info
from hyperliquid.utils import constants

INFO_URL = 'https://api.hyperliquid.xyz/info'

_SZ_DECIMALS_CACHE = {}


def _info():
    return Info(constants.MAINNET_API_URL, skip_ws=True)


def ask_bid(symbol):
    """Best ask and bid straight off the Hyperliquid L2 book - Moon Dev 🌙

    Returns (ask, bid, l2_levels)
    """
    headers = {'Content-Type': 'application/json'}
    data = {'type': 'l2Book', 'coin': symbol}
    response = requests.post(INFO_URL, headers=headers, data=json.dumps(data), timeout=15)
    response.raise_for_status()
    l2_data = response.json()['levels']

    # levels[0] = bids, levels[1] = asks
    bid = float(l2_data[0][0]['px'])
    ask = float(l2_data[1][0]['px'])
    return ask, bid, l2_data


def get_sz_px_decimals(symbol):
    """Size decimals (from meta) and price decimals (from the live ask)"""
    if symbol not in _SZ_DECIMALS_CACHE:
        r = requests.post(INFO_URL, json={'type': 'meta'}, timeout=15)
        r.raise_for_status()
        sz_dec = 0
        for asset in r.json()['universe']:
            if asset['name'] == symbol:
                sz_dec = int(asset['szDecimals'])
                break
        _SZ_DECIMALS_CACHE[symbol] = sz_dec
    sz_decimals = _SZ_DECIMALS_CACHE[symbol]
    ask, _, _ = ask_bid(symbol)
    s = f'{ask}'
    px_decimals = len(s.split('.')[1]) if '.' in s else 0
    return sz_decimals, px_decimals


def _round_px(symbol, px):
    """Hyperliquid perps: max 5 significant figures and max (6 - szDecimals) decimals"""
    sz_decimals = _SZ_DECIMALS_CACHE.get(symbol, 0)
    px = float(f'{px:.5g}')
    return round(px, max(0, 6 - sz_decimals))


def limit_order(coin, is_buy, sz, limit_px, reduce_only, account):
    """Place a GTC limit order, size rounded to the symbol - Moon Dev 🌙"""
    exchange = Exchange(account, constants.MAINNET_API_URL)

    rounding = get_sz_px_decimals(coin)[0]
    sz = round(sz, rounding)
    limit_px = _round_px(coin, limit_px)
    print(f'🌙 Moon Dev placing order:')
    print(f'Symbol: {coin}')
    print(f"Side: {'BUY' if is_buy else 'SELL'}")
    print(f'Size: {sz}')
    print(f'Price: ${limit_px}')
    print(f'Reduce Only: {reduce_only}')

    order_result = exchange.order(coin, is_buy, sz, limit_px,
                                  {'limit': {'tif': 'Gtc'}},
                                  reduce_only=reduce_only)
    print(f'Raw order result type: {type(order_result)}: {order_result}')

    if isinstance(order_result, dict) and 'response' in order_result:
        try:
            print(f"✅ Order placed with status: "
                  f"{order_result['response']['data']['statuses'][0]}")
        except (KeyError, IndexError, TypeError):
            print(f'✅ Order placed (raw response)')
    else:
        print(f'✅ Order placed (raw response)')
    return order_result


def get_position(symbol, account):
    """Our position for one coin - Moon Dev 🌙

    Returns (positions, in_pos, size, pos_sym, entry_px, pnl_perc, long)
    long is True / False / None (flat)
    """
    info = _info()
    user_state = info.user_state(account.address)
    positions = []
    in_pos, size, pos_sym, entry_px, pnl_perc, long = False, 0, None, 0, 0, None

    for position in user_state.get('assetPositions', []):
        p = position['position']
        if p['coin'] == symbol and float(p['szi']) != 0:
            positions.append(p)
            in_pos = True
            size = float(p['szi'])
            pos_sym = p['coin']
            entry_px = float(p['entryPx'])
            pnl_perc = float(p['returnOnEquity']) * 100
            print(f'🌙 {pos_sym} size {size} entry {entry_px} pnl {pnl_perc:.2f}%')
            break

    if size > 0:
        long = True
    elif size < 0:
        long = False

    return positions, in_pos, size, pos_sym, entry_px, pnl_perc, long


def cancel_all_orders(account):
    """Cancel every open order on the account - Moon Dev 🌙"""
    exchange = Exchange(account, constants.MAINNET_API_URL)
    open_orders = _info().open_orders(account.address)
    print(f'🌙 cancelling {len(open_orders)} open orders')
    for o in open_orders:
        exchange.cancel(o['coin'], o['oid'])


def adjust_leverage_usd_size(symbol, usd_size, leverage, account):
    """Set leverage and turn $ margin into a coin size - Moon Dev 🌙

    $10 margin at 3x = $30 notional -> size in coin units.
    Returns (leverage, size)
    """
    exchange = Exchange(account, constants.MAINNET_API_URL)
    print(f'🌙 leverage: {leverage}')
    print(exchange.update_leverage(leverage, symbol))

    ask, bid, _ = ask_bid(symbol)
    price = (ask + bid) / 2
    user_state = _info().user_state(account.address)
    acct_value = float(user_state['marginSummary']['accountValue'])
    print(f'🌙 account value: ${acct_value:,.2f}')

    notional = usd_size * leverage
    size = notional / price
    rounding = get_sz_px_decimals(symbol)[0]
    size = round(size, rounding)
    print(f'🌙 size for ${usd_size} at {leverage}x: {size} {symbol}')
    return leverage, size


def kill_switch_mkt(symbol, account):
    """Market-close the position, loop until actually flat - Moon Dev 🌙

    Crosses the spread aggressively (fifth level of the book) so it fills.
    """
    positions, in_pos, pos_size, pos_sym, entry_px, pnl_perc, long = \
        get_position(symbol, account)

    while in_pos:
        cancel_all_orders(account)
        ask, bid, l2_data = ask_bid(symbol)
        pos_size = abs(pos_size)
        try:
            fifth_bid = float(l2_data[0][4]['px'])
            fifth_ask = float(l2_data[1][4]['px'])
        except (IndexError, KeyError):
            fifth_bid, fifth_ask = bid * 0.999, ask * 1.001

        if long:
            limit_order(pos_sym, False, pos_size, fifth_bid, True, account)
            print('🌙 kill switch - SELL to close')
        else:
            limit_order(pos_sym, True, pos_size, fifth_ask, True, account)
            print('🌙 kill switch - BUY to close')
        time.sleep(5)

        positions, in_pos, pos_size, pos_sym, entry_px, pnl_perc, long = \
            get_position(symbol, account)

    print('🌙 position fully closed')
