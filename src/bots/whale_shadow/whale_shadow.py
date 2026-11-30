'''
🌙 Moon Dev's Whale Shadow Bot 🐋
Built with love by Moon Dev 🌙 ✨

THE THESIS
----------
Whales move the market. When somebody is allowed to carry a BTC
position over $30 million on Hyperliquid, we assume the market is
going their way. We get on their side, then we try to get OUT
before they get out, because their exit moves the market too.

So this bot is a copy bot with a twist: we copy the SIDE, but we
never copy the timing. We enter LATE (after a retracement) and we
exit EARLY (the second they start buying back).

THE FOUR STEPS
--------------
1. HUNT  - scan the Moon Dev API for BTC positions near
           liquidation. Lock onto any position worth more than $30M.
2. ARM   - do NOT enter while the whale is still filling. Wait for
           the whale to go quiet, then wait for price to RETRACE
           back against them. That retracement is our entry.
3. RIDE  - hold in the same direction as the whale.
4. EXIT  - first of: whale starts closing (EMERGENCY EXIT), take
           profit, stop loss, whale gets too close to liquidation,
           or max hold time.

THE FEEDS
---------
- Positions near liquidation : Moon Dev API (api.get_positions_all)
                               or the free Hyperliquid leaderboard scan
                               when MOONDEV_API_KEY is not set.
- The whale's real-time size : Hyperliquid clearinghouseState
- The whale's fills          : FILLS_SOURCE ('hyperliquid' or 'moondev')

DRY_RUN = True ships on, so it prints every trade and sends none.
'''

import io
import os
import sys
import csv
import time
import traceback
from datetime import datetime, timezone

import requests
import colorama
from colorama import Fore, Style
from dotenv import load_dotenv
import eth_account
from eth_account.signers.local import LocalAccount

# project root so we can import the Moon Dev API and nice funcs 🌙
sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), '..', '..')))
from api import MoonDevAPI

colorama.init(autoreset=True)
load_dotenv()

# ---- where we TRADE (the whale is always READ from Hyperliquid) ----
# 'hyperliquid' = trade perps on Hyperliquid (not available to US persons)
# 'coinbase'    = trade BTC spot on Coinbase Advanced (US-friendly,
#                 long only: we only shadow LONG whales)
EXCHANGE = os.getenv('WHALE_SHADOW_EXCHANGE', 'hyperliquid').lower()
if EXCHANGE == 'coinbase':
    from bots.coinbase import nice_funcs as n
else:
    from bots.hyperliquid import nice_funcs as n
CAN_SHORT = getattr(n, 'CAN_SHORT', True)


# ===================== MOON DEV CONFIG 🌙 =====================
# ---- safety ----
# 🧯 TRUE = paper mode, prints only. Flip to False to trade live.
DRY_RUN = os.getenv('WHALE_SHADOW_DRY_RUN', 'true').lower() != 'false'

# ---- what we hunt ----
SYMBOL = 'BTC'               # the coin we shadow (whale must be in it)
# $30M. If they let you get this big, we ride with you 🐋
WHALE_MIN_VALUE = 30_000_000
WHALE_MIN_LEVERAGE = 0       # floor on their leverage (0 = ignore)

# ---- our size ----
POSITION_SIZE_USD = 10       # margin. Moon Dev rule: always start at $10
LEVERAGE = 3                 # 3x on $10 margin = $30 notional

# ---- THE RETRACEMENT (the whole entry) ----
# 'pullback'    = wait for price to bounce back RETRACE_PCT off the
#                 best price the whale has seen
# 'entry_touch' = wait for price to come all the way back to the
#                 whale's own average entry
# 'either'      = whichever one happens first   <-- default
RETRACE_MODE = 'either'
RETRACE_PCT = 0.5               # % bounce back against the whale
ENTRY_TOUCH_BUFFER_PCT = 0.10
MAX_ADVERSE_VS_WHALE_PCT = 1.5  # no catching knives
WHALE_QUIET_MINUTES = 10        # look-back for "still filling?"
WHALE_QUIET_ADD_PCT = 0.5       # net adds above this = still filling
ARM_TIMEOUT_HOURS = 12          # no retrace in 12h, drop the whale

# ---- exits ----
TAKE_PROFIT_PCT = 1.5     # % PRICE move in our favor -> take profit
STOP_LOSS_PCT = -1.5      # % PRICE move against us -> stop out
MAX_HOLD_HOURS = 8        # hard time stop
# 🚨 EMERGENCY EXIT: whale reduces this % of their size -> we're gone
WHALE_CLOSE_TRIGGER_PCT = 1.0
# if their liq gets this close, bail (their liq = flow against us)
WHALE_MIN_LIQ_DISTANCE_PCT = 1.0
COOLDOWN_MINUTES = 30     # after an exit, ignore that whale this long

# ---- loop ----
LOOP_SECONDS = 10         # how often we check everything
ENTRY_FILL_WAIT_SECONDS = 5

# ---- where the whale's fills come from ----
# 'hyperliquid' = read fills straight off the exchange (~12 sec)
# 'moondev'     = read fills from the Moon Dev API
# Run feed_check.py in this folder to see which one is fresh today.
FILLS_SOURCE = 'hyperliquid'
FILLS_LIMIT = 2000        # fills per check (only used by 'moondev')

LOG_CSV = os.path.join(os.path.dirname(__file__),
                       'whale_shadow_log.csv')
HL_INFO_URL = 'https://api.hyperliquid.xyz/info'
HYPER_LIQUID_KEY = os.getenv('HYPER_LIQUID_KEY')

# ---- 📱 phone alerts via ntfy (https://ntfy.sh) ----
# put NTFY_TOPIC=your-secret-topic in .env, subscribe to it in the ntfy app
NTFY_TOPIC = os.getenv('NTFY_TOPIC', '').strip()
NTFY_SERVER = os.getenv('NTFY_SERVER', 'https://ntfy.sh').rstrip('/')
NTFY_EVENTS = {'LOCK': ('🐋 Whale locked', 'default'),
               'ENTER': ('🚀 Entered', 'high'),
               'EXIT': ('🚪 Exited', 'high'),
               'ERROR': ('❌ Bot error', 'default')}
_last_error_alert = [0.0]


api = MoonDevAPI()
def make_account():
    """Signer for the exchange we trade on (None in paper mode)"""
    if EXCHANGE == 'coinbase':
        if os.getenv('COINBASE_API_KEY') and os.getenv('COINBASE_API_SECRET'):
            return n.make_client()
        return None
    if HYPER_LIQUID_KEY:
        return eth_account.Account.from_key(HYPER_LIQUID_KEY)
    return None


account = make_account()

# everything the bot remembers between loops - Moon Dev 🌙
STATE = {
    'phase': 'HUNT',            # HUNT -> ARM -> RIDE
    'whale': None,              # dict: address, is_long, entry_px,
                                # size, value, liq_px
    'locked_at': None,          # when we locked onto this whale
    'fav_extreme': None,        # best price the whale has seen since we
                                # locked (their high water mark)
    'our_entry_px': None,
    'our_is_long': None,
    'entered_at': None,
    'whale_size_at_entry': None,
    'cooldown': {},             # address -> unix ts we can look again
}


def now_ms():
    """Current unix time in ms - Moon Dev 🌙"""
    return int(time.time() * 1000)


# ===================== little helpers 🌙 =====================
def fmt_money(v):
    """$120.0M / $450k style - Moon Dev 🌙"""
    v = abs(float(v))
    if v >= 1_000_000:
        return f'${v/1_000_000:.1f}M'
    if v >= 1_000:
        return f'${v/1_000:.0f}k'
    return f'${v:.0f}'


def stamp():
    """Timestamp for the log lines - Moon Dev 🌙"""
    return datetime.now().strftime('%H:%M:%S')


def say(msg, color=Fore.CYAN):
    """One print style for the whole bot - Moon Dev 🌙"""
    print(f'{color}[{stamp()}] {msg}{Style.RESET_ALL}')


def log_event(event, **fields):
    """Append every decision to the CSV so Moon Dev can audit the
    bot later 🌙"""
    row = {'time': datetime.now(timezone.utc).isoformat(),
           'event': event}
    row.update(fields)
    write_header = not os.path.exists(LOG_CSV)
    with open(LOG_CSV, 'a', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['time', 'event', 'address',
                                          'side', 'price',
                                          'whale_entry',
                                          'whale_value', 'detail'])
        if write_header:
            w.writeheader()
        w.writerow({k: row.get(k, '') for k in w.fieldnames})
    notify(event, fields)


def notify(event, fields):
    """Push LOCK / ENTER / EXIT / ERROR to your phone through ntfy 📱"""
    if not NTFY_TOPIC or event not in NTFY_EVENTS:
        return
    title, priority = NTFY_EVENTS[event]
    mode = 'PAPER' if DRY_RUN else 'LIVE'
    parts = [f"{fields.get('side', '')} {SYMBOL}".strip()]
    if fields.get('price'):
        parts.append(f"@ ${float(fields['price']):,.0f}")
    if fields.get('whale_value'):
        parts.append(f"| whale {fmt_money(fields['whale_value'])}")
    body = ' '.join(parts)
    if fields.get('detail'):
        body += f"\n{fields['detail']}"
    try:
        requests.post(f'{NTFY_SERVER}/{NTFY_TOPIC}', data=body.encode('utf-8'),
                      headers={'Title': f'{title} ({mode})'.encode('utf-8'),
                               'Priority': priority, 'Tags': 'whale'},
                      timeout=10)
    except Exception as e:
        print(f'{Fore.YELLOW}⚠️ ntfy alert failed: {e}')


def quiet(fn, *args, **kwargs):
    """Run a nice_funcs call without its wall of prints - Moon Dev 🌙"""
    buf, old = io.StringIO(), sys.stdout
    sys.stdout = buf
    try:
        return fn(*args, **kwargs)
    finally:
        sys.stdout = old


def mid_price():
    """Live mid price straight off the Hyperliquid book - Moon Dev 🌙"""
    ask, bid, _ = n.ask_bid(SYMBOL)
    return (ask + bid) / 2


# ===================== the whale 🐋 =====================
def find_whale():
    """Scan the Moon Dev API for a BTC position over $30M near
    liquidation 🌙

    Returns the BIGGEST qualifying position, or None. The Moon Dev
    API only publishes positions that are near liquidation, which
    is exactly the pool we want: big AND exposed.
    """
    data = quiet(api.get_positions_all)
    book = (data.get('symbols') or {}).get(SYMBOL) or {}

    candidates = []
    for side, rows in (('long', book.get('longs', [])),
                       ('short', book.get('shorts', []))):
        if side == 'short' and not CAN_SHORT:
            continue  # spot can't short, so we only shadow long whales
        for p in rows:
            value = abs(float(p.get('value', 0)))
            if value < WHALE_MIN_VALUE:
                continue
            if WHALE_MIN_LEVERAGE and (
                    float(p.get('leverage', 0)) < WHALE_MIN_LEVERAGE):
                continue
            addr = p.get('address')
            if STATE['cooldown'].get(addr, 0) > time.time():
                continue
            candidates.append({
                'address': addr,
                'is_long': side == 'long',
                'entry_px': float(p.get('entry_price', 0)),
                'liq_px': float(p.get('liq_price', 0)),
                'value': value,
                'size': abs(float(p.get('size', 0))),
                'distance_pct': float(p.get('distance_pct', 0)),
                'leverage': float(p.get('leverage', 0)),
            })

    if not candidates:
        return None
    candidates.sort(key=lambda c: c['value'], reverse=True)
    return candidates[0]


def whale_live_state(address):
    """Whale's REAL TIME position from Hyperliquid, not the cached
    scanner 🌙

    Returns None if they are flat. This is the source of truth for
    their size.
    """
    r = requests.post(HL_INFO_URL, timeout=15,
                      json={'type': 'clearinghouseState',
                            'user': address})
    r.raise_for_status()
    for ap in r.json().get('assetPositions', []):
        pos = ap['position']
        if pos['coin'] != SYMBOL:
            continue
        szi = float(pos['szi'])
        if szi == 0:
            return None
        liq = pos.get('liquidationPx')
        return {
            'is_long': szi > 0,
            'size': abs(szi),
            'entry_px': float(pos['entryPx']),
            'value': abs(float(pos['positionValue'])),
            'liq_px': float(liq) if liq else 0.0,
            'pnl': float(pos.get('unrealizedPnl', 0)),
        }
    return None


def fetch_fills(address):
    """Pull the whale's raw fills from whichever feed FILLS_SOURCE
    points at 🌙

    Both feeds hand back the same fields we care about (coin, side,
    sz, time), so the flow math below does not care which one it
    got.
    """
    if FILLS_SOURCE == 'moondev':
        return quiet(api.get_user_fills, address,
                     limit=FILLS_LIMIT)['fills']
    r = requests.post(HL_INFO_URL, timeout=15,
                      json={'type': 'userFills', 'user': address})
    r.raise_for_status()
    return r.json()


def whale_flow(address, whale_is_long, since_ms):
    """How much the whale ADDED and how much they CLOSED since
    `since_ms` 🌙

    The exit lives or dies on this being FRESH. A fill REDUCES a
    short when they buy, and reduces a long when they sell.
    Everything else is them adding.
    - Moon Dev
    """
    added_sz, closed_sz = 0.0, 0.0
    last_add_ms, last_close_ms = 0, 0
    for f in fetch_fills(address):
        if f.get('coin') != SYMBOL or f.get('time', 0) < since_ms:
            continue
        sz = abs(float(f.get('sz', 0)))
        is_buy = f.get('side') == 'B'
        reducing = ((is_buy and not whale_is_long)
                    or ((not is_buy) and whale_is_long))
        if reducing:
            closed_sz += sz
            last_close_ms = max(last_close_ms, f['time'])
        else:
            added_sz += sz
            last_add_ms = max(last_add_ms, f['time'])

    # NET is what matters. Moon Dev checked a live 40x whale: they
    # closed 5.07% of their size in 10 minutes and their position
    # did not shrink at all. They churn both ways. Gross buy-backs
    # are noise, NET buy-backs are them leaving. 🌙
    return {'added_sz': added_sz, 'closed_sz': closed_sz,
            'net_close_sz': closed_sz - added_sz,
            'last_add_ms': last_add_ms, 'last_close_ms': last_close_ms}


# ===================== the retracement 📉📈 =====================
def update_extreme(price, whale_is_long):
    """Track the best price the whale has seen since we locked on 🌙

    Whale long  -> their high water mark is the HIGH.
    Whale short -> their high water mark is the LOW.
    The retracement is measured back off this point.
    """
    ext = STATE['fav_extreme']
    if ext is None:
        STATE['fav_extreme'] = price
        return price
    STATE['fav_extreme'] = (max(ext, price) if whale_is_long
                            else min(ext, price))
    return STATE['fav_extreme']


def retrace_check(price, whale):
    """Has price pulled back enough against the whale for us to
    enter? 🌙

    Returns (ready: bool, reason: str, pullback_pct: float)
    """
    ext = STATE['fav_extreme']
    is_long = whale['is_long']
    entry = whale['entry_px']

    # how far price has snapped back AGAINST the whale off their
    # best print
    if is_long:
        pullback_pct = (ext - price) / ext * 100
        touched_entry = price <= entry * (1 + ENTRY_TOUCH_BUFFER_PCT / 100)
        too_adverse = price < entry * (1 - MAX_ADVERSE_VS_WHALE_PCT / 100)
    else:
        pullback_pct = (price - ext) / ext * 100
        touched_entry = price >= entry * (1 - ENTRY_TOUCH_BUFFER_PCT / 100)
        too_adverse = price > entry * (1 + MAX_ADVERSE_VS_WHALE_PCT / 100)

    if too_adverse:
        return False, (f'price is {MAX_ADVERSE_VS_WHALE_PCT}%+ past their '
                       f'entry, that is a knife not a trade'), pullback_pct

    hit_pullback = pullback_pct >= RETRACE_PCT
    if RETRACE_MODE == 'pullback':
        ok, why = hit_pullback, (f'pullback {pullback_pct:.2f}% '
                                 f'>= {RETRACE_PCT}%')
    elif RETRACE_MODE == 'entry_touch':
        ok, why = touched_entry, 'price came back to their avg entry'
    else:  # either
        ok = hit_pullback or touched_entry
        why = (f'pullback {pullback_pct:.2f}%' if hit_pullback
               else 'price came back to their avg entry')

    return ok, (why if ok else
                f'waiting, pullback only {pullback_pct:.2f}%'), pullback_pct


# ===================== our trading 🤖 =====================
def our_position():
    """Our own BTC position: (in_pos, size, entry_px, is_long)"""
    _, in_pos, size, _, entry_px, _, is_long = quiet(
        n.get_position, SYMBOL, account)
    return in_pos, size, entry_px, is_long


def enter_trade(is_long, price, whale):
    """Enter in the SAME direction as the whale - Moon Dev 🌙"""
    side = 'LONG' if is_long else 'SHORT'
    say(f"🚀 ENTERING {side} @ ${price:,.0f} shadowing "
        f"{whale['address'][:10]} ({fmt_money(whale['value'])})",
        Fore.GREEN if is_long else Fore.RED)
    log_event('ENTER', address=whale['address'], side=side,
              price=price, whale_entry=whale['entry_px'],
              whale_value=whale['value'], detail='shadow entry')

    if DRY_RUN:
        say('🧯 DRY_RUN is on, no real order sent. '
            'Paper entry recorded.', Fore.YELLOW)
        STATE.update({'our_entry_px': price, 'our_is_long': is_long,
                      'entered_at': time.time()})
        return True

    quiet(n.cancel_all_orders, account)
    lev, size = quiet(n.adjust_leverage_usd_size, SYMBOL,
                      POSITION_SIZE_USD, LEVERAGE, account)
    ask, bid, _ = n.ask_bid(SYMBOL)
    # cross the spread so we actually get on the whale's side, we
    # already waited for our price
    quiet(n.limit_order, SYMBOL, is_long, size,
          ask if is_long else bid, False, account)
    time.sleep(ENTRY_FILL_WAIT_SECONDS)

    in_pos, _, entry_px, _ = our_position()
    if not in_pos:
        say('⚠️ entry not filled yet, will re-check next loop',
            Fore.YELLOW)
        quiet(n.cancel_all_orders, account)
        return False

    STATE.update({'our_entry_px': entry_px, 'our_is_long': is_long,
                  'entered_at': time.time()})
    say(f'✅ filled at ${entry_px:,.2f} 🌙', Fore.GREEN)
    return True


def exit_trade(reason, price, whale):
    """One way out. Close, log, cool the whale down, back to HUNT 🌙"""
    entry = STATE['our_entry_px'] or price
    move = (price - entry) / entry * 100
    pnl_pct = move if STATE['our_is_long'] else -move
    side = 'LONG' if STATE['our_is_long'] else 'SHORT'

    say(f'🚪 EXIT {side} @ ${price:,.0f} | {pnl_pct:+.2f}% | {reason}',
        Fore.GREEN if pnl_pct >= 0 else Fore.RED)
    log_event('EXIT', address=whale['address'] if whale else '',
              side=side, price=price,
              whale_entry=whale['entry_px'] if whale else '',
              whale_value=whale['value'] if whale else '',
              detail=f'{reason} | pnl {pnl_pct:+.2f}%')

    if DRY_RUN:
        say('🧯 DRY_RUN is on, no real close sent.', Fore.YELLOW)
    else:
        quiet(n.cancel_all_orders, account)
        quiet(n.kill_switch_mkt, SYMBOL, account)

    if whale:
        STATE['cooldown'][whale['address']] = (
            time.time() + COOLDOWN_MINUTES * 60)
    STATE.update({'phase': 'HUNT', 'whale': None, 'locked_at': None,
                  'fav_extreme': None, 'our_entry_px': None,
                  'our_is_long': None, 'entered_at': None,
                  'whale_size_at_entry': None})


# ===================== the three phases =====================
def phase_hunt():
    """Look for a BTC position over $30M near liquidation 🐋"""
    whale = find_whale()
    if not whale:
        say(f'🔍 no {SYMBOL} position over '
            f'{fmt_money(WHALE_MIN_VALUE)} right now, keep hunting')
        return

    STATE.update({'whale': whale, 'locked_at': time.time(),
                  'fav_extreme': None, 'phase': 'ARM'})
    side = 'LONG' if whale['is_long'] else 'SHORT'
    say(f"🐋 WHALE LOCKED: {fmt_money(whale['value'])} {side} "
        f"@ ${whale['entry_px']:,.0f} "
        f"| liq ${whale['liq_px']:,.0f} "
        f"({whale['distance_pct']:.2f}% away) "
        f"| {whale['leverage']:.0f}x | {whale['address'][:10]}",
        Fore.YELLOW)
    log_event('LOCK', address=whale['address'], side=side,
              price=whale['entry_px'], whale_entry=whale['entry_px'],
              whale_value=whale['value'],
              detail=f"dist_to_liq {whale['distance_pct']}%")


def _drop_whale(msg):
    say(msg, Fore.YELLOW)
    STATE.update({'phase': 'HUNT', 'whale': None, 'fav_extreme': None})


def phase_arm(price):
    """Wait for the whale to stop filling, then wait for the
    retracement 🌙"""
    whale = STATE['whale']
    live = whale_live_state(whale['address'])

    if not live or live['value'] < WHALE_MIN_VALUE:
        return _drop_whale('🫥 whale shrunk under our size floor or went '
                           'flat, back to hunting')
    if live['is_long'] != whale['is_long']:
        return _drop_whale('🔄 whale flipped sides, back to hunting')

    # refresh their live numbers, their avg entry moves as they add
    whale.update({'entry_px': live['entry_px'], 'size': live['size'],
                  'value': live['value'], 'liq_px': live['liq_px']})

    if (time.time() - STATE['locked_at']) / 3600 > ARM_TIMEOUT_HOURS:
        return _drop_whale(f'⏰ {ARM_TIMEOUT_HOURS}h and no retrace, '
                           f'dropping this whale')

    ext = update_extreme(price, whale['is_long'])

    # 1) they must be DONE filling. Entering while they fill is the
    #    mistake.
    flow = whale_flow(whale['address'], whale['is_long'],
                      now_ms() - WHALE_QUIET_MINUTES * 60 * 1000)
    net_close_pct = flow['net_close_sz'] / max(live['size'],
                                                1e-9) * 100
    if -net_close_pct >= WHALE_QUIET_ADD_PCT:
        say(f'⏳ whale is still filling (net +{-net_close_pct:.2f}% '
            f'of size in {WHALE_QUIET_MINUTES}m), that is NOT our '
            f'entry', Fore.YELLOW)
        return

    # 2) if they are already unloading, we never get in
    if net_close_pct >= WHALE_CLOSE_TRIGGER_PCT:
        say(f'🚨 whale is already unloading '
            f'(net -{net_close_pct:.2f}%), skipping this one',
            Fore.RED)
        STATE['cooldown'][whale['address']] = (
            time.time() + COOLDOWN_MINUTES * 60)
        STATE.update({'phase': 'HUNT', 'whale': None,
                      'fav_extreme': None})
        return

    # 3) their liquidation must be far enough away, their liq is
    #    flow against US
    liq_dist = (abs(live['liq_px'] - price) / price * 100
                if live['liq_px'] else 999)
    if liq_dist < WHALE_MIN_LIQ_DISTANCE_PCT:
        say(f'⚠️ whale liq only {liq_dist:.2f}% away, too hot to '
            f'join', Fore.RED)
        return

    # 4) THE RETRACEMENT
    ready, why, pullback = retrace_check(price, whale)
    side = 'LONG' if whale['is_long'] else 'SHORT'
    say(f"🎯 armed on {fmt_money(live['value'])} {side} "
        f"| px ${price:,.0f} | their best ${ext:,.0f} "
        f"| their entry ${whale['entry_px']:,.0f} "
        f"| liq {liq_dist:.2f}% | {why}")

    if ready:
        if enter_trade(whale['is_long'], price, whale):
            STATE['whale_size_at_entry'] = live['size']
            STATE['phase'] = 'RIDE'


def phase_ride(price):
    """We're in. Watch the whale every single loop and leave before
    they do 🌙"""
    whale = STATE['whale']
    entry = STATE['our_entry_px']
    is_long = STATE['our_is_long']

    move = (price - entry) / entry * 100
    pnl_pct = move if is_long else -move
    held_h = (time.time() - STATE['entered_at']) / 3600

    live = whale_live_state(whale['address'])

    # ---- 🚨 EMERGENCY EXIT: the whale is buying back ----
    if live is None:
        exit_trade('EMERGENCY: whale is FLAT, they got all the way '
                   'out', price, whale)
        return
    if live['is_long'] != is_long:
        exit_trade('EMERGENCY: whale flipped to the other side',
                   price, whale)
        return

    size_at_entry = STATE['whale_size_at_entry'] or live['size']
    shrunk_pct = (size_at_entry - live['size']) / size_at_entry * 100
    flow = whale_flow(whale['address'], is_long,
                      int(STATE['entered_at'] * 1000))
    net_close_pct = flow['net_close_sz'] / max(size_at_entry,
                                                1e-9) * 100

    if (shrunk_pct >= WHALE_CLOSE_TRIGGER_PCT
            or net_close_pct >= WHALE_CLOSE_TRIGGER_PCT):
        exit_trade(f'EMERGENCY: whale started closing '
                   f'(size -{shrunk_pct:.2f}%, '
                   f'net buy-back {net_close_pct:.2f}%, '
                   f'gross {flow["closed_sz"]:.2f} {SYMBOL})',
                   price, whale)
        return

    # ---- their liq getting close = forced flow against us ----
    liq_dist = (abs(live['liq_px'] - price) / price * 100
                if live['liq_px'] else 999)
    if liq_dist < WHALE_MIN_LIQ_DISTANCE_PCT:
        exit_trade(f'whale liq only {liq_dist:.2f}% away, getting '
                   f'out of the way', price, whale)
        return

    # ---- our own exits ----
    if pnl_pct >= TAKE_PROFIT_PCT:
        exit_trade(f'TAKE PROFIT hit ({pnl_pct:+.2f}%)', price, whale)
        return
    if pnl_pct <= STOP_LOSS_PCT:
        exit_trade(f'STOP LOSS hit ({pnl_pct:+.2f}%)', price, whale)
        return
    if held_h >= MAX_HOLD_HOURS:
        exit_trade(f'max hold {MAX_HOLD_HOURS}h reached '
                   f'({pnl_pct:+.2f}%)', price, whale)
        return

    say(f"💸 riding {'LONG' if is_long else 'SHORT'} "
        f"| px ${price:,.0f} | us {pnl_pct:+.2f}% "
        f"| whale {fmt_money(live['value'])} "
        f"(size -{shrunk_pct:.2f}%, "
        f"net buy-back {net_close_pct:.2f}% "
        f"of {WHALE_CLOSE_TRIGGER_PCT}%) "
        f"| liq {liq_dist:.2f}% | held {held_h:.1f}h",
        Fore.GREEN if pnl_pct >= 0 else Fore.RED)


# ===================== startup + loop =====================
def startup_checks():
    """Print the setup and make sure we are not walking into an
    open position 🌙"""
    print(Fore.MAGENTA + '=' * 60)
    mode = (f'{Fore.RED}🔴 LIVE TRADING' if not DRY_RUN
            else f'{Fore.YELLOW}🧯 DRY RUN (paper, no orders)')
    print(f'🌙 Moon Dev Whale Shadow Bot | mode: {mode}')
    print(f'{Fore.CYAN}🐋 whale floor: {fmt_money(WHALE_MIN_VALUE)} '
          f'on {SYMBOL}')
    print(f'{Fore.CYAN}📉 retrace: mode={RETRACE_MODE} '
          f'pullback={RETRACE_PCT}% '
          f'entry_touch_buffer={ENTRY_TOUCH_BUFFER_PCT}% '
          f'max_adverse={MAX_ADVERSE_VS_WHALE_PCT}%')
    print(f'{Fore.CYAN}🚪 exits: TP {TAKE_PROFIT_PCT}% | '
          f'SL {STOP_LOSS_PCT}% | max hold {MAX_HOLD_HOURS}h')
    print(f'{Fore.CYAN}🚨 whale closes {WHALE_CLOSE_TRIGGER_PCT}% '
          f'-> we are out')
    if CAN_SHORT:
        print(f'{Fore.CYAN}💰 size: ${POSITION_SIZE_USD} margin '
              f'x {LEVERAGE} = ${POSITION_SIZE_USD * LEVERAGE} notional')
    else:
        print(f'{Fore.CYAN}💰 size: ${POSITION_SIZE_USD} of spot {SYMBOL} '
              f'(no leverage on spot)')
    print(f'{Fore.CYAN}🏦 trading on: {EXCHANGE}'
          f"{'' if CAN_SHORT else ' (spot, long whales only)'}")
    print(f'{Fore.CYAN}📱 ntfy alerts: '
          f"{NTFY_SERVER + '/' + NTFY_TOPIC if NTFY_TOPIC else 'off (set NTFY_TOPIC in .env)'}")
    print(f'{Fore.CYAN}📡 positions feed: '
          f"{'Moon Dev API' if api.use_moondev else 'free Hyperliquid scan'}"
          f' | fills feed: {FILLS_SOURCE}')
    print(Fore.MAGENTA + '=' * 60 + Style.RESET_ALL)

    if not DRY_RUN:
        if account is None:
            need = ('COINBASE_API_KEY / COINBASE_API_SECRET'
                    if EXCHANGE == 'coinbase' else 'HYPER_LIQUID_KEY')
            print(f'{Fore.RED}❌ Moon Dev: no {need} in .env, '
                  f'cannot trade live')
            sys.exit(1)
        in_pos, size, entry_px, _ = our_position()
        if in_pos:
            print(f'{Fore.RED}❌ Moon Dev: you already have a '
                  f'{SYMBOL} position ({size} @ {entry_px}). Close it '
                  f'first, this bot manages one trade at a time.')
            sys.exit(1)


def loop_once():
    """One pass of the state machine - Moon Dev 🌙"""
    price = mid_price()
    if STATE['phase'] == 'HUNT':
        phase_hunt()
    elif STATE['phase'] == 'ARM':
        phase_arm(price)
    elif STATE['phase'] == 'RIDE':
        phase_ride(price)


def main():
    startup_checks()
    say("🌙 Moon Dev's Whale Shadow Bot is live. "
        'Hunting whales... 🐋')
    if NTFY_TOPIC:
        try:
            requests.post(f'{NTFY_SERVER}/{NTFY_TOPIC}', timeout=10,
                          data='Whale Shadow Bot started, hunting whales'.encode())
        except Exception as e:
            print(f'{Fore.YELLOW}⚠️ ntfy alert failed: {e}')
    while True:
        try:
            loop_once()
        except KeyboardInterrupt:
            say('👋 stopped by Moon Dev. Careful out there.',
                Fore.YELLOW)
            break
        except Exception as e:
            print(f'{Fore.RED}❌ Moon Dev error: {e}')
            if time.time() - _last_error_alert[0] > 1800:  # max 1 per 30 min
                _last_error_alert[0] = time.time()
                notify('ERROR', {'detail': str(e)[:300]})
            print(f'{Fore.RED}{traceback.format_exc()}')
        try:
            time.sleep(LOOP_SECONDS)
        except KeyboardInterrupt:
            say('👋 stopped by Moon Dev. Careful out there.',
                Fore.YELLOW)
            break


if __name__ == '__main__':
    main()
