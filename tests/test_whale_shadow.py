"""Offline simulation of the Whale Shadow Bot state machine (no network)."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
from bots.whale_shadow import whale_shadow as ws

ADDR = '0xwhale000000000000000000000000000000000000'


def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, 'LOG_CSV', str(tmp_path / 'log.csv'))
    monkeypatch.setattr(ws, 'DRY_RUN', True)
    ws.STATE.update({'phase': 'HUNT', 'whale': None, 'locked_at': None, 'fav_extreme': None,
                     'our_entry_px': None, 'our_is_long': None, 'entered_at': None,
                     'whale_size_at_entry': None, 'cooldown': {}})
    book = {'symbols': {'BTC': {'longs': [
        {'address': ADDR, 'entry_price': 100_000, 'liq_price': 90_000, 'value': 50_000_000,
         'size': 500, 'distance_pct': 9.0, 'leverage': 10},
        {'address': '0xsmall', 'entry_price': 100_000, 'liq_price': 95_000, 'value': 5_000_000,
         'size': 50, 'distance_pct': 5.0, 'leverage': 20}], 'shorts': []}}}
    monkeypatch.setattr(ws.api, 'get_positions_all', lambda: book)
    world = {'size': 500.0, 'fills': []}
    monkeypatch.setattr(ws, 'whale_live_state', lambda a: None if world['size'] == 0 else {
        'is_long': True, 'size': world['size'], 'entry_px': 100_000,
        'value': world['size'] * 100_000, 'liq_px': 90_000, 'pnl': 0})
    monkeypatch.setattr(ws, 'fetch_fills', lambda a: world['fills'])
    return world


def test_full_cycle_emergency_exit(tmp_path, monkeypatch):
    world = setup(tmp_path, monkeypatch)
    ws.phase_hunt()
    assert ws.STATE['phase'] == 'ARM' and ws.STATE['whale']['address'] == ADDR

    ws.phase_arm(102_000)                       # sets high water mark, no pullback yet
    assert ws.STATE['phase'] == 'ARM' and ws.STATE['fav_extreme'] == 102_000

    # whale still filling -> no entry even on pullback
    world['fills'] = [{'coin': 'BTC', 'side': 'B', 'sz': '10', 'time': ws.now_ms()}]
    ws.phase_arm(101_000)
    assert ws.STATE['phase'] == 'ARM'

    world['fills'] = []
    ws.phase_arm(101_400)                       # 0.59% off 102k -> enter LONG
    assert ws.STATE['phase'] == 'RIDE' and ws.STATE['our_is_long'] is True

    ws.phase_ride(101_600)
    assert ws.STATE['phase'] == 'RIDE'

    # whale nets out 2% of size -> emergency exit + cooldown
    world['fills'] = [{'coin': 'BTC', 'side': 'A', 'sz': '10', 'time': ws.now_ms() + 1}]
    ws.phase_ride(101_700)
    assert ws.STATE['phase'] == 'HUNT'
    assert ws.STATE['cooldown'][ADDR] > time.time()
    log = open(tmp_path / 'log.csv').read()
    assert 'LOCK' in log and 'ENTER' in log and 'EMERGENCY' in log

    ws.phase_hunt()                             # whale on cooldown, small one below floor
    assert ws.STATE['phase'] == 'HUNT'


def test_take_profit_and_knife(tmp_path, monkeypatch):
    world = setup(tmp_path, monkeypatch)
    ws.phase_hunt()
    ws.phase_arm(98_000)                        # 2% below their entry = knife
    assert ws.STATE['phase'] == 'ARM'
    ws.phase_arm(100_050)                       # touched their entry -> enter
    assert ws.STATE['phase'] == 'RIDE'
    ws.phase_ride(101_700)                      # +1.65% -> take profit
    assert ws.STATE['phase'] == 'HUNT'
    assert 'TAKE PROFIT' in open(tmp_path / 'log.csv').read()



def test_coinbase_executor_tracks_only_its_own_btc(tmp_path, monkeypatch):
    from bots.coinbase import nice_funcs as cb
    monkeypatch.setattr(cb, 'POSITION_FILE', str(tmp_path / 'pos.json'))
    monkeypatch.setattr(cb, 'ask_bid', lambda s: (100_010.0, 100_000.0, [[], []]))

    class FakeClient:
        def __init__(self):
            self.orders = {}

        def _fill(self, side, base_size):
            oid = f'o{len(self.orders)}'
            self.orders[oid] = {'status': 'FILLED', 'filled_size': base_size,
                                'average_filled_price': '100005'}
            return {'success': True, 'success_response': {'order_id': oid}}

        def market_order_buy(self, client_order_id, product_id, base_size):
            assert product_id == 'BTC-USD'
            return self._fill('BUY', base_size)

        def market_order_sell(self, client_order_id, product_id, base_size):
            return self._fill('SELL', base_size)

        def get_order(self, oid):
            return {'order': self.orders[oid]}

        def list_orders(self, order_status):
            return {'orders': []}

    c = FakeClient()
    lev, size = cb.adjust_leverage_usd_size('BTC', 10, 3, c)
    assert lev == 1 and abs(size - 10 / 100_010) < 1e-8
    cb.limit_order('BTC', True, size, 100_010, False, c)
    _, in_pos, sz, _, entry, _, long = cb.get_position('BTC', c)
    assert in_pos and long is True and abs(entry - 100005) < 1e-6 and abs(sz - size) < 1e-8
    cb.limit_order('BTC', False, 5.0, 100_000, True, c)  # never sells more than it bought
    assert float(c.orders['o1']['filled_size']) <= size + 1e-8
    assert cb.get_position('BTC', c)[1] is False


def test_coinbase_mode_skips_short_whales(tmp_path, monkeypatch):
    world = setup(tmp_path, monkeypatch)
    book = ws.api.get_positions_all()
    book['symbols']['BTC']['shorts'] = [dict(book['symbols']['BTC']['longs'][0],
                                             address='0xshort', value=90_000_000)]
    monkeypatch.setattr(ws, 'CAN_SHORT', False)
    assert ws.find_whale()['address'] == ADDR      # the $90M short is ignored
    monkeypatch.setattr(ws, 'CAN_SHORT', True)
    assert ws.find_whale()['address'] == '0xshort'


def test_ntfy_alert_on_enter(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch)
    sent = []
    monkeypatch.setattr(ws, 'NTFY_TOPIC', 'my-topic')
    monkeypatch.setattr(ws.requests, 'post', lambda url, **kw: sent.append((url, kw)))
    ws.log_event('ENTER', side='LONG', price=100_000, whale_value=50_000_000, detail='x')
    ws.log_event('IGNORED_EVENT')
    assert len(sent) == 1 and sent[0][0] == 'https://ntfy.sh/my-topic'
    assert b'LONG BTC @ $100,000' in sent[0][1]['data']
