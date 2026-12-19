# -*- coding: utf-8 -*-
"""
Strateji / ogrenme / risk duzeltmelerinin testleri.
"""
import os
import sys
import time
import unittest
from unittest.mock import patch

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, 'app'))
sys.path.insert(0, os.path.join(_ROOT, 'tests'))

from config import Config  # noqa: E402
from bot.trend_filter import TrendFilter  # noqa: E402
from bot.risk_manager import RiskManager  # noqa: E402


class TestTrendFilter(unittest.TestCase):

    def test_downtrend_blocks_longs_only(self):
        tf = TrendFilter(period=20, threshold_pct=0.5)
        tf.seed([100 - i * 0.5 for i in range(60)])
        price = 100 - 59 * 0.5
        self.assertEqual(tf.direction(price), 'down')
        self.assertFalse(tf.allows('buy', price))
        self.assertTrue(tf.allows('sell', price))

    def test_uptrend_blocks_shorts_only(self):
        tf = TrendFilter(period=20, threshold_pct=0.5)
        tf.seed([100 + i * 0.5 for i in range(60)])
        price = 100 + 59 * 0.5
        self.assertFalse(tf.allows('sell', price))
        self.assertTrue(tf.allows('buy', price))

    def test_not_ready_allows_everything(self):
        tf = TrendFilter(period=50)
        tf.seed([100, 90, 80])
        self.assertTrue(tf.allows('buy', 70))


class TestRiskFixes(unittest.TestCase):

    def test_unrealized_loss_counts_toward_daily_limit(self):
        with patch.object(Config, 'DAILY_LOSS_LIMIT', 10.0):
            r = RiskManager()
            r.daily_loss = 4.0
            r.set_unrealized(-7.0)
            self.assertFalse(r.can_trade())
            r.set_unrealized(+20.0)   # kar gunluk zarari silmez ama engellemez
            self.assertTrue(r.can_trade())

    def test_consecutive_losses_pause_then_resume(self):
        with patch.object(Config, 'MAX_CONSECUTIVE_LOSSES', 2), \
                patch.object(Config, 'CONSECUTIVE_LOSS_PAUSE_MINUTES', 1, create=True), \
                patch.object(Config, 'DAILY_LOSS_LIMIT', 1e9):
            r = RiskManager()
            r.consecutive_losses = 2
            self.assertFalse(r.can_trade())
            r.loss_streak_pause_until = time.time() - 1
            self.assertTrue(r.can_trade(), "Mola bitince islem acilabilmeli")
            self.assertEqual(r.consecutive_losses, 0)


class TestBacktestUsesRealPrices(unittest.TestCase):

    def _ohlcv(self, closes):
        return [[i, c, c, c, c, 1] for i, c in enumerate(closes)]

    def test_flat_market_no_trades(self):
        from backtest.framework import BacktestFramework
        bt = BacktestFramework(initial_balance=100, fee_rate=0.0005)
        rep = bt.run_grid_backtest(self._ohlcv([100.0] * 50), levels=6, grid_pct=3,
                                   order_amount=10)
        self.assertEqual(rep['total_trades'], 0)
        self.assertEqual(rep['net_profit'], 0)

    def test_oscillation_is_profitable_and_report_consistent(self):
        from backtest.framework import BacktestFramework
        closes = []
        for _ in range(20):
            closes += [100, 99, 98.2, 99, 100, 101, 101.8, 101, 100]
        bt = BacktestFramework(initial_balance=100, fee_rate=0.0005)
        rep = bt.run_grid_backtest(self._ohlcv(closes), levels=6, grid_pct=4,
                                   order_amount=10, stop_pct=4)
        self.assertGreater(rep['total_trades'], 10)
        self.assertGreater(rep['net_profit'], 0)
        self.assertAlmostEqual(rep['final_balance'] - 100, rep['net_profit'], places=1)

    def test_trend_filter_reduces_counter_trend_entries(self):
        from backtest.framework import BacktestFramework
        closes = [100 * (0.999 ** i) for i in range(600)]
        base = BacktestFramework(100, 0.0005).run_grid_backtest(
            self._ohlcv(closes), levels=6, grid_pct=3, order_amount=10)
        filt = BacktestFramework(100, 0.0005).run_grid_backtest(
            self._ohlcv(closes), levels=6, grid_pct=3, order_amount=10,
            trend_ema=50, trend_threshold_pct=0.5)
        self.assertGreater(filt['filtered_opens'], 0)
        self.assertGreaterEqual(filt['net_profit'], base['net_profit'])


class TestLearningEntrySnapshot(unittest.TestCase):

    def test_old_model_version_discarded(self):
        from bot import learning
        learner = learning.OnlineLearner.__new__(learning.OnlineLearner)
        learner.state_file = 'nonexistent.json'
        learner.samples = learning.deque(maxlen=500)
        learner.signal_stats = {'BUY': {'wins': 0, 'losses': 0},
                                'SELL': {'wins': 0, 'losses': 0}}
        learner.weights = learning.np.zeros(6)
        old = {'samples': [{'features': [0] * 6, 'label': 1}], 'weights': [1] * 6}
        with patch('bot.database.get_db') as gdb:
            gdb.return_value.get_model_state.return_value = old
            learner._load_state()
        self.assertEqual(len(learner.samples), 0)

    def test_learn_uses_entry_snapshot(self):
        import test_run_bot_grid_close as base
        holder = type('H', (), {})()
        base.TestExecuteGridClose.setUp(holder)
        bot = holder.bot
        recorded = {}
        bot.learner = type('L', (), {'record_trade': lambda s, sig, p, pr, gp: recorded.update(sig=sig)})()
        bot.adaptive = type('A', (), {'record_trade': lambda s, p, strategy=None: None,
                                      'maybe_switch': lambda s: None})()
        bot.last_signal = {'signal': 'HOLD', 'rsi': 80}
        bot.grid_info = {}
        bot._snapshot_entry(holder.level)
        bot.last_signal = {'signal': 'SELL', 'rsi': 20}
        snap = holder.level.position['entry_signal']
        type(bot)._learn(bot, 1.0, 100.0, snap)
        self.assertEqual(recorded['sig']['rsi'], 80, "Acilis anindaki RSI kullanilmali")
        self.assertEqual(recorded['sig']['signal'], 'BUY', "Yon seviye yonunden gelmeli")


class TestGridRange(unittest.TestCase):

    def test_narrow_grid_widened_to_min_range(self):
        import test_run_bot_grid_close as base
        holder = type('H', (), {})()
        base.TestExecuteGridClose.setUp(holder)
        bot = holder.bot
        bot.grid_info = {'lower': 99.4, 'upper': 100.6}   # %1.2
        with patch.object(Config, 'GRID_MIN_RANGE_PCT', 3.0, create=True), \
                patch.object(Config, 'GRID_LEVELS', 8), \
                patch.object(Config, 'EXCHANGE_FEE_RATE', 0.0005):
            n = bot._tradeable_level_count()
        rng = (bot.grid_info['upper'] - bot.grid_info['lower']) / bot.grid_info['lower'] * 100
        self.assertGreaterEqual(rng, 2.99)
        step = rng / (n - 1)
        self.assertGreaterEqual(step, (0.0005 * 2 * 100 + Config.GRID_MIN_PROFIT_PCT))


if __name__ == '__main__':
    unittest.main()


class TestRestartDiagnosis(unittest.TestCase):

    def _bot(self):
        import run_bot
        return run_bot.TradingBot.__new__(run_bot.TradingBot)

    def test_first_then_killed_then_signal(self):
        import json as _json
        import tempfile
        d = tempfile.mkdtemp()
        bot = self._bot()
        self.assertEqual(bot._previous_session_info(d)['kind'], 'first')
        # heartbeat var, olum kaydi yok -> sinyalsiz olduruldu
        open(os.path.join(d, '.heartbeat'), 'w').write('x')
        info = bot._previous_session_info(d)
        self.assertEqual(info['kind'], 'killed')
        self.assertEqual(info['restarts_24h'], 2)
        # SIGTERM kaydi -> 'signal'
        with open(os.path.join(d, '.last_death'), 'w') as f:
            _json.dump({'reason': 'Signal alindi: SIGTERM', 'ts': time.time() + 1}, f)
        self.assertEqual(bot._previous_session_info(d)['kind'], 'signal')
        # panel istegi -> 'manual'
        open(os.path.join(d, '.restart_reason'), 'w').write('panelden yeniden baslatma istegi')
        self.assertEqual(bot._previous_session_info(d)['kind'], 'manual')

    def test_killed_reports_last_resource_stats(self):
        import tempfile
        import run_bot
        d = tempfile.mkdtemp()
        bot = self._bot()
        bot._previous_session_info(d)
        open(os.path.join(d, '.heartbeat'), 'w').write(
            '1700000000.0 cpu_s=812.5 maxrss_mb=410.2 rss_mb=388.0')
        info = bot._previous_session_info(d)
        self.assertEqual(info['kind'], 'killed')
        self.assertEqual(info['last_stats']['rss_mb'], 388.0)
        self.assertEqual(info['last_stats']['cpu_s'], 812.5)
        snap = run_bot._resource_snapshot()
        self.assertIsInstance(snap, dict)
        self.assertIsInstance(run_bot._resource_limits(), dict)
