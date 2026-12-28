"""DCA modunun ana programa (run_bot) baglantisi: dongu, eski pozisyonlar, kapatma, acil durdurma, panel."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import run_bot  # noqa: E402
from run_bot import TradingBot  # noqa: E402
from bot.database import Database  # noqa: E402
from test_dca_mode import Borsa, DB, DIP15, FLAT15, UP4, M15, T0  # noqa: E402
from test_trend_multi import MinEx  # noqa: E402

ETH, BTC, SOL, XRP = ('{0}/USDT:USDT'.format(c) for c in ('ETH', 'BTC', 'SOL', 'XRP'))
APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app')


def saved_trend(sym, side='long', entry=100.0, stop=90.0):
    return {'symbol': sym, 'pos': {'side': side, 'amount': 0.5, 'entry': entry, 'stop': stop, 'opened_ts': 1,
                                   'entry_synced': True}}


class Base(unittest.TestCase):

    def setUp(self):
        for target in ('run_bot.log', 'bot.dca_mode.log', 'bot.dca_broker.log', 'bot.trend_mode.log', 'bot.futures.log'):
            p = patch(target)
            p.start()
            self.addCleanup(p.stop)
        for name, val in (('DCA_ENABLED', True), ('DCA_SYMBOLS', [SOL, XRP]), ('TRADING_STRATEGY', 'trend'),
                          ('TREND_SYMBOLS', [BTC, ETH, SOL])):
            p = patch.object(run_bot.Config, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.notifier = MagicMock()
        p = patch('run_bot.get_notifier', return_value=self.notifier)
        p.start()
        self.addCleanup(p.stop)
        self.state = MagicMock()
        p = patch('run_bot.state', self.state)
        p.start()
        self.addCleanup(p.stop)

        bot = self.bot = TradingBot.__new__(TradingBot)
        bot.mode, bot.watch_mode, bot.paused, bot.running = 'live', False, False, True
        bot.futures = bot.exchange = MinEx()
        bot.futures.exchange = MagicMock()                    # ortak ccxt istemcisi
        bot.trading_symbol = ETH
        bot.db = DB()
        bot.risk = MagicMock()
        bot.risk.circuit_blocked.return_value = False
        bot.metrics = MagicMock()
        bot.grid_engine = MagicMock()
        bot.grid_engine.get_open_levels.return_value = []
        bot.grid_engine.levels = []
        bot._chart_trades_cache = (0.0, [])
        self.now = T0 + 5000

    def with_exchange(self):
        """DcaBot'u sahte borsaya baglar."""
        dca = self.bot._get_dca()
        ex = Borsa([SOL, XRP])
        for c in (SOL, XRP):
            ex.k4[c], ex.k15[c] = UP4, FLAT15
        ex.fx = lambda sym: MinEx()
        dca.br = ex
        return dca, ex

    def open_deals(self, *syms):
        dca, ex = self.with_exchange()
        self.now += M15
        ex.now = self.now
        for s in syms:
            ex.k15[s] = DIP15
        dca.step(ex.equity(), now_ms=self.now)
        for s in syms:
            ex.k15[s] = FLAT15
            self.assertIn(s, dca.deals)
        return dca, ex


class TestSwitch(Base):

    def test_on_by_default_with_the_approved_coins(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith('DCA_')}
        out = subprocess.run([sys.executable, '-c', 'from config import Config as C; import json; print(json.dumps('
                              '[C.DCA_ENABLED, C.DCA_SYMBOLS, C.DCA_RSI_LOW, C.DCA_RSI_HIGH, C.DCA_EXTRA_ORDERS, '
                              'C.DCA_STEP_PCT, C.DCA_TAKE_PROFIT_PCT, C.DCA_DIVISOR, C.DCA_MAX_EXPOSURE, '
                              'C.DCA_STOP_PCT, C.DCA_LEVERAGE]))'], cwd=APP, env=env, capture_output=True, text=True, timeout=60).stdout
        self.assertEqual(json.loads(out.strip().splitlines()[-1]), [
            True, ['{0}/USDT:USDT'.format(c) for c in ('SOL', 'BNB', 'XRP', 'DOGE', 'ADA', 'AVAX', 'ETH')],
            42, 58, 5, 4, 2, 6.0, 3.0, 50, 10])

    def test_only_for_real_futures_account(self):
        self.assertTrue(self.bot._dca_enabled())
        self.bot.watch_mode = True
        self.assertFalse(self.bot._dca_enabled())
        self.bot.watch_mode, self.bot.mode = False, 'paper'
        self.assertIsNone(self.bot._get_dca())
        self.bot.mode = 'live'
        with patch('run_bot.Config', MagicMock()):
            self.assertFalse(self.bot._dca_enabled())         # taklit ayar modu acmaz

    def test_settings_reach_the_bot(self):
        with patch.object(run_bot.Config, 'DCA_TAKE_PROFIT_PCT', 3.0):
            dca = self.bot._get_dca()
        self.assertEqual(dca.status()['rule'], {'rsi_low': 42.0, 'rsi_high': 58.0, 'extra': 5, 'step_pct': 4.0,
                                                'tp_pct': 3.0, 'divisor': 6.0, 'stop_pct': 50.0,
                                                'min_votes': 1})
        self.assertEqual((dca.status()['cap'], dca.status()['leverage'], dca.br.leverage), (3.0, 10, 10))
        self.assertIs(self.bot._get_dca(), dca)

    def test_grid_never_adopts_positions(self):
        self.bot.exchange = MagicMock()
        self.bot.futures = self.bot.exchange
        self.bot._reconcile_open_positions()
        self.bot.exchange.get_positions.assert_not_called()


class TestCycle(Base):

    def test_dca_steps_with_equity(self):
        dca = self.bot._get_dca()
        dca.step = MagicMock()
        self.bot._dca_cycle(1600.0, {'total': 90.0, 'equity': 91.5}, True)
        dca.step.assert_called_once_with(91.5, allow_open=True, busy=[])
        self.assertTrue(self.state.update.call_args[1]['dca']['enabled'])

    def test_circuit_breaker_stops_new_deals(self):
        dca = self.bot._get_dca()
        dca.step = MagicMock()
        self.bot.risk.circuit_blocked.return_value = True
        self.bot._dca_cycle(1600.0, {'total': 90.0}, True)
        dca.step.assert_called_once_with(90.0, allow_open=False, busy=[])

    def test_flat_old_rule_is_never_stepped(self):
        """Eski motor bosken calisirsa DCA'nin pozisyonunu sahiplenirdi."""
        dca = self.bot._get_dca()
        dca.step = MagicMock()
        with patch('run_bot.TrendTrader.step') as st:
            self.bot._dca_cycle(1600.0, {'total': 90.0}, True)
        st.assert_not_called()

    def test_old_positions_are_managed_until_closed(self):
        self.bot.db.ms['trend_position'] = saved_trend(ETH, entry=1600.0, stop=1500.0)
        self.bot.db.ms['trend_position:' + SOL] = saved_trend(SOL)
        self.bot.futures.net = 0.5
        dca = self.bot._get_dca()
        dca.step = MagicMock()
        sol_ex = MinEx()
        sol_ex.net, sol_ex.price = 0.5, 95.0
        with patch.object(dca.br, 'fx', return_value=sol_ex) as fx:
            self.bot._dca_cycle(1590.0, {'total': 90.0}, True)
            self.assertEqual([c[0][0] for c in fx.call_args_list], [BTC, SOL])
            self.assertEqual(dca.step.call_args[1]['busy'], [ETH, SOL])
            self.assertEqual((self.bot.futures.stop, sol_ex.stop), (('sell', 1500.0), ('sell', 90.0)))
            st = self.bot._dca_status()
            self.assertEqual([(o['symbol'], o['stop']) for o in st['old']], [(ETH, 1500.0), (SOL, 90.0)])
            sol_ex.price = 89.0                                # SOL stopu gecti: kapanir ve coin serbest kalir
            self.bot._dca_cycle(1590.0, {'total': 90.0}, True)
        self.assertEqual(sol_ex.net, 0)
        self.assertEqual(dca.step.call_args[1]['busy'], [ETH])
        self.assertEqual(self.bot._get_trend_extras(), [])
        self.assertEqual(self.bot.futures.orders, [])          # ETH acik kaldi, yeni emir yok

    def test_old_rule_opens_nothing_new(self):
        self.bot.db.ms['trend_position'] = saved_trend(ETH)
        dca = self.bot._get_dca()
        dca.step = MagicMock()
        with patch('run_bot.TrendTrader.step') as st:
            self.bot._dca_cycle(1600.0, {'total': 90.0}, True)
        self.assertEqual(st.call_args[1], {'allow_open': False})

    def test_error_in_old_position_does_not_stop_dca(self):
        self.bot.db.ms['trend_position'] = saved_trend(ETH)
        dca = self.bot._get_dca()
        dca.step = MagicMock()
        with patch('run_bot.TrendTrader.step', side_effect=RuntimeError('x')):
            self.bot._dca_cycle(1600.0, {'total': 90.0}, True)
        self.assertEqual(dca.step.call_args[1]['busy'], [ETH])

    def test_pause_cancels_growing_orders(self):
        dca, ex = self.open_deals(SOL)
        self.bot._dca_paused()
        self.assertEqual([o['reduce'] for o in ex.open(SOL)], [True])


class TestClosing(Base):

    def sentinel(self, sym):
        d = tempfile.mkdtemp(prefix='dcaglue-')
        with open(os.path.join(d, '.close_positions'), 'w', encoding='utf-8') as f:
            json.dump({'symbol': sym, 'reason': 'manual'}, f)
        with patch.dict(os.environ, {'BOT_STATE_FILE': os.path.join(d, 'bot_state.json')}), \
                patch.object(TradingBot, '_log_event'):
            self.bot._check_close_sentinel()

    def test_panel_closes_one_coin(self):
        dca, ex = self.open_deals(SOL, XRP)
        self.sentinel(SOL)
        self.assertEqual((list(dca.deals), ex.q[SOL]), ([XRP], 0.0))
        self.assertEqual(self.bot.db.trades[-1]['reason'], 'DCA_ELLE')

    def test_panel_closes_all(self):
        dca, ex = self.open_deals(SOL, XRP)
        self.sentinel('')
        self.assertEqual((dca.deals, ex.q), ({}, {SOL: 0.0, XRP: 0.0}))

    def emergency(self):
        self.bot._close_all_levels = MagicMock(return_value=0)
        self.bot.futures.cancel_all_orders = MagicMock()
        self.bot.futures.flatten_position = MagicMock()
        self.bot.futures.ensure_protective_stop = MagicMock()
        with patch('run_bot.time.sleep'):
            self.bot.emergency_stop()
        return self.notifier.send.call_args[0][0]

    def test_emergency_closes_everything(self):
        dca, ex = self.open_deals(SOL, XRP)
        msg = self.emergency()
        self.assertEqual((dca.deals, ex.q, ex.open(SOL) + ex.open(XRP)), ({}, {SOL: 0.0, XRP: 0.0}, []))
        self.assertIn('2 pozisyon', msg)

    def test_emergency_retries_and_reports_failure(self):
        dca, ex = self.open_deals(SOL)
        ex.fail['market'] = 1
        self.assertIn('1 pozisyon', self.emergency())
        self.assertEqual(ex.q[SOL], 0.0)
        dca, ex = self.open_deals(XRP)
        ex.fail['market'] = 99
        self.assertIn('KAPATILAMAYAN: XRP', self.emergency())


class TestPanelData(Base):

    def test_state_uses_all_coins(self):
        dca, ex = self.open_deals(SOL)
        ex.move(SOL, 101.0)
        ex.now = self.now + 20000
        dca.step(ex.equity(), now_ms=self.now + 20000)
        dca.closed_total, dca.won_total, dca.day_pnl = 10, 9, 1.25
        bot = MagicMock()
        bot._safe_panel = lambda name, fn, default=None: fn() if name in ('dca', 'trend') else {}
        bot._dca_status, bot._trend_status = self.bot._dca_status, self.bot._trend_status
        bot.grid_info = {}
        TradingBot._publish_dashboard_state(bot, 1600.0, {'total': 91.0}, {'profit': 0, 'total_trades': 0}, {'signal': 'HOLD'},
                                            {}, [], [], {})
        p = self.state.update.call_args[1]
        # canli boyut: 91 / 6 = 15,2$ -> 0.15 SOL; 100 -> 101 = +0.15$
        self.assertEqual((p['profit'], p['daily_pnl'], p['total_trades'], p['win_rate']), (0.15, 1.25, 10, 90.0))
        self.assertEqual(p['trend'], {'enabled': False, 'strategy': 'dca'})
        self.assertEqual([c['symbol'] for c in p['dca']['coins']], [SOL, XRP])
        json.dumps(p['dca'])                                   # panele JSON olarak gider

    def test_trade_callback_feeds_panel_and_metrics(self):
        self.open_deals(SOL)
        t = self.state.add_trade.call_args[0][0]
        self.assertEqual((t['reason'], t['symbol'], t['side']), ('DCA_ILK', SOL, 'buy'))
        self.bot.metrics.record_trade.assert_not_called()
        self.bot._get_dca().close_now(SOL)
        self.bot.metrics.record_trade.assert_called_once()

    def test_summary_and_history_cover_all_coins(self):
        d = tempfile.mkdtemp(prefix='dcaglue-')
        self.bot.db = db = Database(os.path.join(d, 't.db'))
        self.addCleanup(db.close)
        for sym, profit in ((SOL, 0.10), (XRP, -0.04), (ETH, 0.5)):
            db.add_bot_trade({'side': 'buy', 'price': 10.0, 'amount': 1, 'profit': profit, 'closed': True,
                              'reason': 'DCA_KAR', 'symbol': sym})
        self.assertEqual(self.bot._live_window(0, 9e15)['live_usdt'], 0.56)
        self.assertEqual(len(db.closed_bot_trades_between(SOL, 0, 9e15)), 1)
        self.assertEqual({t['symbol'] for t in self.bot._chart_trades()}, {SOL, XRP, ETH})
        self.assertEqual({t['symbol'] for t in db.recent_trades()}, {SOL, XRP, ETH})
        self.state.get.return_value = {'balance': 91.2}
        text = self.bot._daily_summary_text()
        self.assertIn('+0.56 USDT', text)
        self.assertIn('DCA', text)

    def test_deal_survives_restart_through_real_database(self):
        d = tempfile.mkdtemp(prefix='dcaglue-')
        self.bot.db = db = Database(os.path.join(d, 't.db'))
        self.addCleanup(db.close)
        dca, ex = self.open_deals(SOL)
        self.bot._dca = None                                   # yeni surec
        new = self.bot._get_dca()
        self.assertIsNot(new, dca)
        self.assertEqual(new.deals[SOL]['qty'], 0.15)
        new.br = ex
        ex.now = self.now + M15
        new.step(ex.equity(), now_ms=self.now + M15)
        self.assertEqual(len([c for c in ex.log if c[0] == 'market']), 1)


class TestFuturesConnection(unittest.TestCase):
    """Acilista futures baglantisi: tek ag hatasi botu bir saat spot modda birakmasin."""

    def connect(self, errors, dca=True, mode='live'):
        bot = TradingBot.__new__(TradingBot)
        bot.mode, bot.watch_mode = mode, False
        made, waits = [], []

        class Fut:
            def connect(self):
                made.append(self)
                if len(made) <= errors:
                    raise OSError('ag hatasi')

            def set_watch_mode(self, on):
                self.watch = on

        with patch('run_bot.FuturesExchange', Fut), patch('run_bot.log'), \
                patch('run_bot.time.sleep', waits.append), patch.object(run_bot.Config, 'DCA_ENABLED', dca):
            try:
                return bot._connect_futures(), len(made), waits
            except RuntimeError as e:
                return e, len(made), waits

    def test_first_try_does_not_wait(self):
        fut, tries, waits = self.connect(0)
        self.assertIs(fut.watch, False)
        self.assertEqual((tries, waits), (1, []))

    def test_temporary_error_is_retried(self):
        fut, tries, waits = self.connect(2)
        self.assertIs(fut.watch, False)
        self.assertEqual((tries, waits), (3, [5, 5]))

    def test_dca_bot_does_not_start_in_spot_mode(self):
        err, tries, _ = self.connect(9)
        self.assertIsInstance(err, RuntimeError)
        self.assertIn('ag hatasi', str(err))
        self.assertEqual(tries, 3)

    def test_other_modes_keep_the_old_fallback(self):
        self.assertEqual(self.connect(9, dca=False)[0], None)
        self.assertEqual(self.connect(9, mode='paper')[0], None)


if __name__ == '__main__':
    unittest.main()
