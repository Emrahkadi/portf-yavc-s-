# -*- coding: utf-8 -*-
"""
2026-12-21: Diger botlardan alinan ozellikler.

- ROI tablosu: zamanla kuculen kar hedefi
- Stop sonrasi yon sogumasi
- Maker (post-only) giris + borsada duran hedef emri
- Egitim risk ayarlarini da secer (stop %, soguma, tutma) + tutarlilik kontrolu
- Panelden backtest, coin tarayici
"""
import json
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from bot.futures import FuturesExchange
from bot.grid_engine import GridEngine, parse_roi_table
from bot.history_trainer import HistoryTrainer
from bot.scanner import CoinScanner

from test_training import _FakeClient


def _engine(lower=1454.0, upper=1498.0, levels=5):
    eng = GridEngine()
    eng.spot_mode = False
    eng.fee_rate = 0.0005
    with patch('bot.grid_engine.log'):
        eng.setup(lower, upper, levels)
    return eng


class TestRoiTable(unittest.TestCase):

    def test_parse(self):
        self.assertEqual(parse_roi_table('8:0.35, 0:1,4:0.6,bad,16:0'),
                         [(0.0, 1.0), (4.0, 0.6), (8.0, 0.35), (16.0, 0.0)])
        self.assertEqual(parse_roi_table(''), [])

    def test_target_shrinks_with_time(self):
        eng = _engine()
        eng.roi_stages = parse_roi_table('0:1,4:0.5,16:0')
        lv = eng.levels[3]                  # sell
        with patch('bot.grid_engine.log'):
            eng.open_position(lv, 1490.0)
        now = time.time()
        lv.position['opened_ts'] = now
        full, st0 = eng.roi_target(lv, now=now)
        half, st1 = eng.roi_target(lv, now=now + 5 * 3600)
        floor, st2 = eng.roi_target(lv, now=now + 20 * 3600)
        self.assertEqual((st0, st1, st2), (0, 1, 2))
        self.assertLess(full, half)          # short: hedef girisin altinda, zamanla yaklasir
        self.assertLess(half, floor)
        # en dusuk hedef bile komisyonu karsilar
        self.assertLessEqual(floor, 1490.0 * (1 - (0.0005 * 2 + 0.0005)) + 1e-9)
        self.assertEqual(lv.position['tp_eff'], floor)

    def test_stop_override(self):
        eng = _engine()
        lv = eng.levels[1]                  # buy
        eng.stop_loss_pct = 1.0
        with patch('bot.grid_engine.log'):
            eng.open_position(lv, 1460.0)
        eng._ensure_targets(lv)
        tight = lv.position['stop']
        eng2 = _engine()
        lv2 = eng2.levels[1]
        eng2.stop_loss_pct = 4.0
        with patch('bot.grid_engine.log'):
            eng2.open_position(lv2, 1460.0)
        eng2._ensure_targets(lv2)
        self.assertGreater(tight, lv2.position['stop'])
        self.assertLess(tight, 1460.0)


def _fx():
    fx = FuturesExchange.__new__(FuturesExchange)
    fx.symbol = 'ETH/USDT:USDT'
    fx.watch_mode = False
    fx.exchange = MagicMock()
    fx.exchange.price_to_precision.side_effect = lambda s, p: '{0:.2f}'.format(p)
    return fx


class TestMakerAndTpOrders(unittest.TestCase):

    def test_maker_entry_filled(self):
        fx = _fx()
        fx.exchange.fetch_order_book.return_value = {'bids': [[1480.1, 1]], 'asks': [[1480.2, 1]]}
        fx.create_order = MagicMock(return_value={'id': '1', 'status': 'open', 'filled': 0})
        fx.exchange.fetch_order.return_value = {'status': 'closed', 'filled': 0.02, 'average': 1480.1,
                                                'amount': 0.02}
        with patch('bot.futures.log'), patch('bot.futures.time.sleep'):
            order, mode = fx.maker_entry('buy', 0.02, 1480.15, timeout=5, poll=0)
        self.assertEqual(mode, 'maker')
        args, kw = fx.create_order.call_args
        self.assertEqual(args[3], 1480.1)              # en iyi alis fiyati
        self.assertEqual(args[4], 'limit')
        self.assertEqual(args[5], {'timeInForce': 'GTX'})

    def test_maker_entry_falls_back_to_market(self):
        fx = _fx()
        fx.exchange.fetch_order_book.return_value = {'bids': [[1480.1, 1]], 'asks': [[1480.2, 1]]}
        calls = []

        def create(sym, side, amount, price, typ, params=None):
            calls.append(typ)
            if typ == 'limit':
                return {'id': '1', 'status': 'open', 'filled': 0}
            return {'id': '2', 'status': 'closed', 'filled': amount, 'price': price}
        fx.create_order = create
        fx.exchange.fetch_order.side_effect = [
            {'status': 'open', 'filled': 0}, {'status': 'canceled', 'filled': 0}]
        fx.exchange.cancel_order.return_value = {}
        with patch('bot.futures.log'), patch('bot.futures.time.sleep'), \
                patch('bot.futures.time.time', side_effect=[0, 0, 100, 100, 100]):
            order, mode = fx.maker_entry('sell', 0.02, 1480.15, timeout=5, poll=0)
        self.assertEqual(mode, 'market')
        self.assertEqual(calls, ['limit', 'market'])

    def test_place_tp_is_reduce_only_post_only(self):
        fx = _fx()
        fx.create_order = MagicMock(return_value={'id': '77', 'status': 'open'})
        with patch('bot.futures.log'):
            oid = fx.place_tp_order('buy', 0.017, 1466.153)
        self.assertEqual(oid, '77')
        params = fx.create_order.call_args[0][5]
        self.assertTrue(params['reduceOnly'])
        self.assertEqual(params['timeInForce'], 'GTX')

    def test_place_tp_rejected_returns_none(self):
        fx = _fx()
        fx.create_order = MagicMock(return_value={'id': '77', 'status': 'expired'})
        with patch('bot.futures.log'):
            self.assertIsNone(fx.place_tp_order('buy', 0.017, 1466.0))

    def test_cancel_tp_orders_skips_stops(self):
        fx = _fx()
        fx.exchange.fetch_open_orders.return_value = [
            {'id': 'a', 'type': 'limit', 'reduceOnly': True},
            {'id': 'b', 'type': 'limit', 'reduceOnly': False},
            {'id': 'c', 'type': 'stop_market', 'reduceOnly': True},
            {'id': 'd', 'type': None, 'reduceOnly': None, 'info': {'type': 'LIMIT', 'reduceOnly': 'true'}},
        ]
        fx.exchange.cancel_order.return_value = {}
        self.assertEqual(fx.cancel_tp_orders(), 2)
        ids = [c[0][0] for c in fx.exchange.cancel_order.call_args_list]
        self.assertEqual(ids, ['a', 'd'])

    def test_unknown_order_is_canceled(self):
        fx = _fx()
        fx.exchange.fetch_order.side_effect = Exception('binance {"code":-2013,"msg":"Order does not exist."}')
        with patch('bot.futures.log'):
            self.assertEqual(fx.order_state('9')['status'], 'canceled')


def _bot():
    from run_bot import TradingBot
    bot = TradingBot.__new__(TradingBot)
    bot.trading_symbol = 'ETH/USDT:USDT'
    bot.db = None
    bot.trained_params = None
    bot._side_block = None
    return bot


class TestPartialSync(unittest.TestCase):

    def _pm(self):
        from bot.position_manager import PositionManager
        with patch('bot.position_manager.Config') as C:
            C.PARTIAL_CLOSE_ENABLED = True
            C.OCO_ENABLED = False
            C.PARTIAL_CLOSE_LEVELS = '1.0:0.4'
            pm = PositionManager(db=None)
        return pm

    def test_stale_record_does_not_trigger_partial(self):
        # 22.12 olayi: L2'de eski 1477.26 short kaydi dururken 1462.59
        # short'u L2'ye geri yuklendi -> %1 karda sanilip kismen kapatildi
        pm = self._pm()
        pm.on_position_open(2, 1477.26, 0.017, side='sell')
        pm.sync_level(2, 1462.59, 0.017, 'sell')
        self.assertAlmostEqual(pm.positions[2]['entry_price'], 1462.59)
        self.assertEqual(pm.check_partial_take_profit(2, 1462.0), [])

    def test_record_moves_with_renumbered_level(self):
        pm = self._pm()
        pm.on_position_open(3, 1462.59, 0.017, side='sell')
        pm.positions[3]['tp_hit'] = [0]
        pm.positions[3]['remaining'] = 0.011
        pm.sync_level(1, 1462.59, 0.011, 'sell')
        self.assertNotIn(3, pm.positions)
        self.assertEqual(pm.positions[1]['tp_hit'], [0])
        self.assertAlmostEqual(pm.positions[1]['remaining'], 0.011)

    def test_prune_drops_closed_levels(self):
        pm = self._pm()
        pm.on_position_open(0, 1500.0, 0.017, side='sell')
        pm.on_position_open(2, 1462.59, 0.017, side='sell')
        self.assertEqual(pm.prune([2]), 1)
        self.assertEqual(list(pm.positions), [2])


class TestOrderbookBlock(unittest.TestCase):

    def _cfg(self, C, block):
        C.ORDERBOOK_ENABLED = True
        C.ORDERBOOK_BLOCK_ENTRIES = block
        C.ORDERBOOK_BLOCK_STRENGTH = 0.5

    def test_off_by_default_never_blocks(self):
        bot = _bot()
        bot.last_orderbook = {'signal': 'SELL', 'strength': 0.9}
        with patch('run_bot.Config') as C:
            self._cfg(C, False)
            self.assertIsNone(bot._orderbook_blocks('buy'))

    def test_symmetric_when_enabled(self):
        bot = _bot()
        with patch('run_bot.Config') as C:
            self._cfg(C, True)
            bot.last_orderbook = {'signal': 'SELL', 'strength': 0.9}
            self.assertEqual(bot._orderbook_blocks('buy'), 'SATIS')
            self.assertIsNone(bot._orderbook_blocks('sell'))
            bot.last_orderbook = {'signal': 'BUY', 'strength': 0.9}
            self.assertEqual(bot._orderbook_blocks('sell'), 'ALIS')
            self.assertIsNone(bot._orderbook_blocks('buy'))
            bot.last_orderbook = {'signal': 'BUY', 'strength': 0.3}
            self.assertIsNone(bot._orderbook_blocks('sell'))


class TestSideCooldownAndTrainedParams(unittest.TestCase):

    def test_stop_loss_blocks_side(self):
        bot = _bot()
        with patch('run_bot.log'), patch('run_bot.Config') as C:
            C.STOP_COOLDOWN_MINUTES = 120
            bot._register_stop_cooldown('sell', 'GRID_STOP', -0.4)
            self.assertTrue(bot._side_blocked('sell'))
            self.assertFalse(bot._side_blocked('buy'))
        self.assertAlmostEqual(bot._side_block_status()['sell'], 120, delta=1)

    def test_no_block_for_profit_or_non_stop(self):
        bot = _bot()
        with patch('run_bot.log'):
            bot._register_stop_cooldown('sell', 'GRID_STOP', 0.2)
            bot._register_stop_cooldown('buy', 'MAX_HOLD', -0.3)
        self.assertEqual(bot._side_block_status(), {})

    def test_trained_cooldown_overrides_env(self):
        bot = _bot()
        bot.trained_params = {'range_pct': 3.0, 'levels': 5, 'cooldown_min': 360.0}
        with patch('run_bot.log'):
            bot._register_stop_cooldown('buy', 'STOP', -1.0)
        self.assertAlmostEqual(bot._side_block_status()['buy'], 360, delta=1)

    def test_params_from_choice(self):
        from run_bot import TradingBot
        p = TradingBot._params_from_choice({'range_pct': 3, 'levels': 5, 'stop_pct': 1, 'cooldown_min': 360,
                                            'max_hold_h': 12, 'net_pct': 4})
        self.assertEqual(p, {'range_pct': 3.0, 'levels': 5, 'stop_pct': 1.0, 'cooldown_min': 360.0,
                             'max_hold_h': 12.0})
        bot = _bot()
        bot.trained_params = p
        self.assertEqual(bot._trained('max_hold_h', 24), 12.0)
        self.assertEqual(bot._trained('missing', 7), 7)


class _Lv:
    def __init__(self, side, pos):
        self.side = side
        self.position = pos
        self.index = 2


class TestExchangeTpLifecycle(unittest.TestCase):

    def _bot(self, lv, state):
        bot = _bot()
        bot._is_live_futures = lambda: True
        bot._tp_synced = True
        bot._last_tp_check = 0
        bot.grid_engine = MagicMock()
        bot.grid_engine.get_open_levels.return_value = [lv]
        bot.grid_engine.roi_target.return_value = (1466.15, 0)
        bot.exchange = MagicMock()
        bot.exchange.order_state.return_value = state
        bot._execute_grid_close = MagicMock()
        return bot

    def test_filled_tp_closes_without_new_order(self):
        lv = _Lv('sell', {'price': 1477.26, 'amount': 0.017, 'tp_order_id': '5', 'tp_order_stage': 0})
        bot = self._bot(lv, {'status': 'closed', 'average': 1466.15, 'filled': 0.017})
        with patch('run_bot.log'):
            bot._maintain_tp_orders(1470.0)
        args, kw = bot._execute_grid_close.call_args
        self.assertEqual(kw['reason'], 'TP_EXCHANGE')
        self.assertEqual(kw['prefilled'], {'price': 1466.15})
        bot.exchange.place_tp_order.assert_not_called()

    def test_places_missing_tp(self):
        lv = _Lv('sell', {'price': 1477.26, 'amount': 0.017})
        bot = self._bot(lv, None)
        bot.exchange.place_tp_order.return_value = '9'
        with patch('run_bot.log'):
            bot._maintain_tp_orders(1475.0)
        bot.exchange.place_tp_order.assert_called_once_with('buy', 0.017, 1466.15)
        self.assertEqual(lv.position['tp_order_id'], '9')

    def test_skip_when_price_past_target(self):
        lv = _Lv('sell', {'price': 1477.26, 'amount': 0.017})
        bot = self._bot(lv, None)
        with patch('run_bot.log'):
            bot._maintain_tp_orders(1465.0)
        bot.exchange.place_tp_order.assert_not_called()


class TestTrainerRiskSearch(unittest.TestCase):

    def test_report_has_risk_and_halves(self):
        tr = HistoryTrainer('ETH/USDT:USDT', futures=True, fee_rate=0.0005, client=_FakeClient())
        tr.RANGE_CANDIDATES = [3.0, 5.0]
        tr.LEVEL_CANDIDATES = [5]
        tr.STOP_CANDIDATES = [1.0, 4.0]
        tr.COOLDOWN_CANDIDATES = [0.0]
        tr.HOLD_CANDIDATES = [24.0]
        tr.MAXPOS_CANDIDATES = [2]
        tr.TREND_PAUSE_CANDIDATES = [0.0]
        with patch('bot.history_trainer.log'):
            rep, _ = tr.run({'range_pct': 3.0, 'levels': 5, 'stop_pct': 4.0, 'cooldown_min': 120,
                             'max_hold_h': 24})
        self.assertTrue(rep['ok'])
        for key in ('stop_pct', 'cooldown_min', 'max_hold_h', 'first_half', 'second_half'):
            self.assertIn(key, rep['chosen'])
            self.assertIn(key, rep['baseline'])
        self.assertEqual(rep['baseline']['cooldown_min'], 120.0)
        if rep['apply']:
            ch = rep['chosen']
            self.assertTrue((ch['first_half'] > 0 and ch['second_half'] > 0) or
                            (ch['first_half'] >= rep['baseline']['first_half'] and
                             ch['second_half'] >= rep['baseline']['second_half']))
        json.dumps(rep)

    def test_tighter_stop_stops_more(self):
        client = _FakeClient(days=4, seed_trend=-0.15)
        tr = HistoryTrainer('ETH/USDT:USDT', futures=True, fee_rate=0.0005, client=client)
        tr.use_trend_filter = False
        candles = client.rows
        ctx = tr._build_ctx(candles)
        tight = tr.simulate(candles, 400, len(candles), 3.0, 5, ctx,
                            risk={'stop_pct': 0.3, 'cooldown_min': 0, 'max_hold_h': 0})
        wide = tr.simulate(candles, 400, len(candles), 3.0, 5, ctx,
                           risk={'stop_pct': 15.0, 'cooldown_min': 0, 'max_hold_h': 0})
        n_t = sum(1 for c in tight['closes'] if c[2] == 'STOP')
        n_w = sum(1 for c in wide['closes'] if c[2] == 'STOP')
        self.assertGreater(n_t, n_w)

    def test_backtest(self):
        tr = HistoryTrainer('ETH/USDT:USDT', futures=True, fee_rate=0.0002, client=_FakeClient(days=8))
        res = tr.backtest(5, {'range_pct': 3, 'levels': 5, 'stop_pct': 2, 'cooldown_min': 0,
                              'max_hold_h': 12})
        self.assertTrue(res['ok'], res.get('error'))
        self.assertEqual(res['params']['levels'], 5)
        self.assertEqual(res['summary']['trades'], len(res['equity']))
        if res['equity']:
            self.assertAlmostEqual(res['equity'][-1][1], res['summary']['net_pct'], delta=0.01)
        json.dumps(res)

    def test_backtest_clamps_and_reports_errors(self):
        class Boom:
            def fetch_ohlcv(self, *a, **k):
                raise RuntimeError('network down')
        tr = HistoryTrainer('ETH/USDT:USDT', futures=True, client=Boom())
        res = tr.backtest(999, {'levels': 50})
        self.assertFalse(res['ok'])
        self.assertEqual(res['days'], 30)
        self.assertEqual(res['params']['levels'], 12)
        self.assertIn('network', res['error'])


class TestScanner(unittest.TestCase):

    def test_ranging_beats_trending(self):
        import math
        rang = [[i, 0, 100 + 2 * math.sin(i / 3) + 0.8, 100 + 2 * math.sin(i / 3) - 0.8,
                 100 + 2 * math.sin(i / 3), 1] for i in range(72)]
        trend = [[i, 0, 100 + i * 0.5 + 0.8, 100 + i * 0.5 - 0.8, 100 + i * 0.5, 1] for i in range(72)]
        mr, mt = CoinScanner.metrics(rang), CoinScanner.metrics(trend)
        self.assertLess(mr['er'], 0.3)
        self.assertGreater(mt['er'], 0.9)
        self.assertGreater(CoinScanner.score(mr, 5e8), CoinScanner.score(mt, 5e8))
        self.assertIsNone(CoinScanner.metrics(rang[:5]))

    def test_scan_with_fake_client(self):
        import math

        class Client:
            def fetch_tickers(self):
                return {
                    'ETH/USDT:USDT': {'quoteVolume': 9e9, 'last': 1500, 'percentage': 1},
                    'CHOP/USDT:USDT': {'quoteVolume': 5e8, 'last': 10, 'percentage': 0},
                    'TINY/USDT:USDT': {'quoteVolume': 1e5, 'last': 1, 'percentage': 0},
                    'ETH/USDT': {'quoteVolume': 9e9, 'last': 1500, 'percentage': 1},
                }

            def fetch_ohlcv(self, sym, tf, since=None, limit=None):
                if sym.startswith('CHOP'):
                    return [[i, 0, 10 + 0.3 * math.sin(i / 2) + 0.1, 10 + 0.3 * math.sin(i / 2) - 0.1,
                             10 + 0.3 * math.sin(i / 2), 1] for i in range(73)]
                return [[i, 0, 1400 + i * 3 + 2, 1400 + i * 3 - 2, 1400 + i * 3, 1] for i in range(73)]
        with patch('bot.scanner.log'):
            res = CoinScanner(futures=True, client=Client()).scan(current_symbol='ETH/USDT:USDT')
        self.assertTrue(res['ok'])
        self.assertEqual(res['scanned'], 2)                  # dusuk hacim + spot elendi
        self.assertEqual(res['coins'][0]['symbol'], 'CHOP/USDT:USDT')
        self.assertEqual(res['current']['rank'], 2)
        json.dumps(res)


class TestBacktestRequestFile(unittest.TestCase):

    def test_flag_file_starts_worker(self):
        bot = _bot()
        d = tempfile.mkdtemp()
        bot._control_cmd_file = lambda: os.path.join(d, 'bot_cmd.json')
        bot._bt_thread = None
        with open(os.path.join(d, '.backtest'), 'w', encoding='utf-8') as f:
            json.dump({'days': 3, 'levels': 5}, f)
        seen = []
        bot._backtest_worker = lambda req: seen.append(req)
        bot._maybe_start_backtest()
        bot._bt_thread.join(2)
        self.assertEqual(seen, [{'days': 3, 'levels': 5}])
        self.assertFalse(os.path.exists(os.path.join(d, '.backtest')))


class TestRegimeGuard(unittest.TestCase):

    def test_efficiency(self):
        from bot import regime
        self.assertAlmostEqual(regime.efficiency([1, 2, 3, 4]), 1.0)
        self.assertAlmostEqual(regime.efficiency([1, 2, 1, 2, 1]), 0.0)

    def test_trend_and_shock(self):
        from bot import regime
        up = [100 + i * 0.2 for i in range(20)]                 # duz %3.8 yukari
        g = regime.check(up, up[-1] + 0.2, lookback=16, er_min=0.5, move_min=1.5, shock_pct=0)
        self.assertTrue(g['trend'])
        chop = [100 + (1 if i % 2 else -1) for i in range(20)]
        g = regime.check(chop, 100, lookback=16, er_min=0.5, move_min=1.5, shock_pct=0)
        self.assertFalse(g['trend'])
        g = regime.check([100, 100], 102.0, er_min=0, shock_pct=1.5)
        self.assertTrue(g['shock'])
        self.assertFalse(regime.check([100, 100], 100.5, er_min=0, shock_pct=1.5)['shock'])

    def test_sim_trend_pause_reduces_opens(self):
        client = _FakeClient(days=4, seed_trend=-0.15)
        tr = HistoryTrainer('ETH/USDT:USDT', futures=True, fee_rate=0.0005, client=client)
        tr.use_trend_filter = False
        tr.shock_pct = 0
        tr.trend_pause_move = 0.3
        candles = client.rows
        ctx = tr._build_ctx(candles)
        off = tr.simulate(candles, 400, len(candles), 3.0, 5, ctx, risk={'trend_pause_er': 0})
        on = tr.simulate(candles, 400, len(candles), 3.0, 5, ctx, risk={'trend_pause_er': 0.3})
        self.assertGreater(on['pauses']['trend'], 0)
        self.assertEqual(off['pauses']['trend'], 0)
        self.assertLessEqual(len(on['closes']), len(off['closes']))

    def test_sim_max_positions(self):
        client = _FakeClient(days=4, seed_trend=-0.15)
        tr = HistoryTrainer('ETH/USDT:USDT', futures=True, fee_rate=0.0005, client=client)
        candles = client.rows
        ctx = tr._build_ctx(candles)
        one = tr.simulate(candles, 400, len(candles), 3.0, 6, ctx, risk={'max_positions': 1})
        three = tr.simulate(candles, 400, len(candles), 3.0, 6, ctx, risk={'max_positions': 3})
        self.assertLessEqual(len(one['closes']), len(three['closes']))

    def test_bot_regime_blocks_on_shock(self):
        bot = _bot()
        bot.exchange = MagicMock()
        rows = [[i, 0, 0, 0, 1500.0, 0] for i in range(21)]
        bot.exchange.get_ohlcv.return_value = rows
        with patch('run_bot.log'), patch('run_bot.Config') as C:
            C.TREND_PAUSE_ER = 0.0
            C.SHOCK_PCT = 1.5
            C.SHOCK_PAUSE_MINUTES = 30
            C.TREND_PAUSE_LOOKBACK = 16
            C.TREND_PAUSE_MOVE_PCT = 1.5
            self.assertFalse(bot._regime_blocks(1501.0))
            self.assertTrue(bot._regime_blocks(1530.0))         # %2 sicrama
            self.assertTrue(bot._regime_blocks(1501.0))         # 30 dk bekleme devam
        self.assertEqual(bot._regime_status()['paused'], 'shock')


class TestSimVsLiveAndSummary(unittest.TestCase):

    def test_recent_check_and_record(self):
        tr = HistoryTrainer('ETH/USDT:USDT', futures=True, fee_rate=0.0005, client=_FakeClient())
        tr.RANGE_CANDIDATES = [3.0]
        tr.LEVEL_CANDIDATES = [5]
        tr.STOP_CANDIDATES = [4.0]
        tr.COOLDOWN_CANDIDATES = [0.0]
        tr.HOLD_CANDIDATES = [24.0]
        tr.MAXPOS_CANDIDATES = [2]
        tr.TREND_PAUSE_CANDIDATES = [0.0]
        with patch('bot.history_trainer.log'):
            rep, _ = tr.run({'range_pct': 3.0, 'levels': 5})
        self.assertTrue(rep['ok'])
        bot = _bot()
        bot.sim_live = []
        bot.db = MagicMock()
        bot.db.closed_bot_trades_between.return_value = [
            {'ts': 1, 'side': 'sell', 'price': 1500.0, 'amount': 0.02, 'profit': 0.06, 'reason': 'TP'},
            {'ts': 2, 'side': 'buy', 'price': 1500.0, 'amount': 0.02, 'profit': -0.15, 'reason': 'GRID_STOP'}]
        with patch('run_bot.log'):
            e = bot._record_sim_vs_live(tr, {'range_pct': 3.0, 'levels': 5})
        self.assertEqual(e['live_trades'], 2)
        self.assertAlmostEqual(e['live_net'], 0.2 - 0.5, places=3)
        self.assertEqual(e['live_stops'], 1)
        self.assertIn('sim_net', e)
        st = bot._sim_live_status()
        self.assertEqual(st['total']['windows'], 1)
        bot.db.set_model_state.assert_called()

    def test_daily_summary_once(self):
        bot = _bot()
        store = {}
        bot.db = MagicMock()
        bot.db.get_sync_state.side_effect = lambda k, d=None: store.get(k, d)
        bot.db.set_sync_state.side_effect = lambda k, v: store.__setitem__(k, v)
        bot.db.closed_bot_trades_between.return_value = []
        bot.training_report = {}
        bot.scan_report = {'coins': [{'symbol': 'SOL/USDT:USDT', 'score': 61.2}]}
        bot.sim_live = []
        sent = []
        notifier = MagicMock()
        notifier.send.side_effect = lambda m: sent.append(m)
        with patch('run_bot.get_notifier', return_value=notifier), patch('run_bot.log'), \
                patch('run_bot.Config') as C:
            C.DAILY_SUMMARY_HOUR_UTC = 0
            bot._maybe_daily_summary()
            bot._summary_sent_for = None            # yeni surec gibi
            bot._maybe_daily_summary()
        self.assertEqual(len(sent), 1)
        self.assertIn('SOL', sent[0])
        self.assertIn('Günlük Özet', sent[0])

    def test_db_closed_between(self):
        from bot.database import Database
        d = tempfile.mkdtemp()
        db = Database(os.path.join(d, 't.sqlite'))
        db.add_bot_trade({'symbol': 'ETH/USDT:USDT', 'side': 'sell', 'price': 1500, 'amount': 0.02,
                          'closed': True, 'profit': 0.1, 'reason': 'TP'})
        db.add_bot_trade({'symbol': 'ETH/USDT:USDT', 'side': 'sell', 'price': 1500, 'amount': 0.02,
                          'closed': False, 'profit': 0})
        now = int(time.time() * 1000)
        rows = db.closed_bot_trades_between('ETH/USDT:USDT', now - 60000, now + 60000)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['reason'], 'TP')
        self.assertEqual(db.closed_bot_trades_between('ETH/USDT:USDT', now + 60000, now + 120000), [])


if __name__ == '__main__':
    unittest.main()
