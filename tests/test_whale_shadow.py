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

