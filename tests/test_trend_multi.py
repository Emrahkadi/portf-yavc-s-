"""Coin sepeti (BTC + ETH + SOL ayni anda trend) testleri."""
import os
import sys
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bot.trend_mode import TrendTrader  # noqa: E402
from test_trend_mode import FakeEx, FakeDB, bars  # noqa: E402


class MinEx(FakeEx):
    def __init__(self, min_notional=5.0, leverage=1):
        super().__init__()
        self.min_notional = min_notional
        self.leverage = leverage
        self.lev_calls = []

    def get_min_order_notional(self, price=None):
        return self.min_notional

    def set_leverage(self, n, cap=None):
        self.lev_calls.append(n)
        self.leverage = min(n, cap or n)
        return True

    def get_ticker(self, symbol=None):
        return {'last': self.price}


def bot_with(symbols, main='BTC/USDT:USDT'):
    from run_bot import TradingBot
    bot = TradingBot.__new__(TradingBot)
    bot.trading_symbol = main
    bot.db = FakeDB()
    bot.futures = MinEx()
    bot._is_live_futures = lambda: True
    return bot


def cfg(C, symbols):
    C.TRADING_STRATEGY = 'trend'
    C.TREND_SYMBOLS = symbols
    C.TREND_CHANNEL_BARS, C.TREND_ATR_MULT, C.TREND_ATR_PERIOD, C.TREND_TIMEFRAME = 20, 2.5, 14, '1h'
    C.TREND_MAX_DRAWDOWN_PCT, C.TREND_DAILY_LOSS_PCT, C.TREND_DD_PAUSE_HOURS = 35, 0, 24
    C.TREND_TRAIL_MINUTES, C.TREND_BREAKEVEN_ATR = 15, 2.0
    C.TREND_LOCK_PCT, C.TREND_LOCK_AFTER_ATR, C.TREND_TAKE_PROFIT_PCT = 0.5, 2.25, 8.0
    C.FUTURES_TAKER_FEE = 0.0005
    C.TREND_MIN_SIZE_TOLERANCE = 2.0
    C.TREND_MAX_LEVERAGE = 10


class TestBasket(unittest.TestCase):

    def test_extra_symbols_exclude_main(self):
        bot = bot_with(None)
        with patch('run_bot.Config') as C:
            cfg(C, ['BTC/USDT:USDT', 'ETH/USDT:USDT', 'SOL/USDT:USDT'])
            self.assertEqual(bot._trend_extra_symbols(), ['ETH/USDT:USDT', 'SOL/USDT:USDT'])
            self.assertEqual(bot._trend_coin_count(), 3)
            bot.trading_symbol = 'ETH/USDT:USDT'
            self.assertEqual(bot._trend_extra_symbols(), ['BTC/USDT:USDT', 'SOL/USDT:USDT'])
            C.TREND_SYMBOLS = []
            self.assertEqual(bot._trend_coin_count(), 1)

    def test_default_basket(self):
        from config import Config
        self.assertEqual(Config.TREND_SYMBOLS, ['BTC/USDT:USDT', 'ETH/USDT:USDT', 'SOL/USDT:USDT'])

    def test_extras_get_own_exchange_and_state_key(self):
        bot = bot_with(None)
        made = []

        def fake_fx(sym):
            ex = MinEx()
            ex.symbol = sym
            ex.connect = lambda: True
            ex.set_watch_mode = lambda on: None
            made.append(ex)
            return ex
        with patch('run_bot.Config') as C, patch('run_bot.log'), \
                patch('run_bot.FuturesExchange', side_effect=fake_fx), patch('bot.trend_mode.log'):
            cfg(C, ['BTC/USDT:USDT', 'ETH/USDT:USDT', 'SOL/USDT:USDT'])
            extras = bot._get_trend_extras()
            again = bot._get_trend_extras()
        self.assertEqual([t.symbol for t in extras], ['ETH/USDT:USDT', 'SOL/USDT:USDT'])
        self.assertEqual(len(made), 2)                      # ikinci cagrida yeniden baglanmaz
        self.assertIs(extras[0], again[0])
        self.assertIs(extras[0].ex, made[0])
        self.assertEqual(extras[0].state_key, 'trend_position:ETH/USDT:USDT')
        self.assertEqual(extras[0].label, 'ETH')

    def test_failed_connection_retried_later(self):
        bot = bot_with(None)
        with patch('run_bot.Config') as C, patch('run_bot.log'), \
                patch('run_bot.FuturesExchange', side_effect=RuntimeError('down')):
            cfg(C, ['BTC/USDT:USDT', 'SOL/USDT:USDT'])
            self.assertEqual(bot._get_trend_extras(), [])
            self.assertGreater(bot._trend_extra_retry['SOL/USDT:USDT'], 0)


class TestStateSeparation(unittest.TestCase):

    def test_two_coins_do_not_overwrite_each_other(self):
        db = FakeDB()
        a = TrendTrader(FakeEx(), 'BTC/USDT:USDT', db=db)
        b = TrendTrader(FakeEx(), 'ETH/USDT:USDT', db=db, state_key='trend_position:ETH/USDT:USDT', label='ETH')
        a.pos = {'side': 'long', 'amount': 0.002, 'entry': 46000.0, 'stop': 45000.0}
        b.pos = {'side': 'short', 'amount': 0.01, 'entry': 3000.0, 'stop': 3100.0}
        a._save()
        b._save()
        a2 = TrendTrader(FakeEx(), 'BTC/USDT:USDT', db=db)
        b2 = TrendTrader(FakeEx(), 'ETH/USDT:USDT', db=db, state_key='trend_position:ETH/USDT:USDT')
        self.assertEqual(a2.pos['side'], 'long')
        self.assertEqual(b2.pos['side'], 'short')
        self.assertIn('trend_position', db.ms)          # ana coin eski anahtarda kalir

    def test_extra_coin_tags_logs_and_notifications(self):
        sent = []
        tr = TrendTrader(FakeEx(), 'SOL/USDT:USDT', db=FakeDB(), label='SOL', notify=sent.append)
        with patch('bot.trend_mode.log') as L:
            tr.log.info("[TREND] SHORT ACILDI")
        L.info.assert_called_once_with("[TREND SOL] SHORT ACILDI")
        tr._notify("Trend: kapandi")
        self.assertEqual(sent, ["[SOL] Trend: kapandi"])

    def test_main_coin_messages_unchanged(self):
        sent = []
        tr = TrendTrader(FakeEx(), 'BTC/USDT:USDT', db=FakeDB(), notify=sent.append)
        with patch('bot.trend_mode.log') as L:
            tr.log.warning("[TREND] x")
        L.warning.assert_called_once_with("[TREND] x")
        tr._notify("y")
        self.assertEqual(sent, ["y"])


class TestSizing(unittest.TestCase):

    def _bot(self):
        bot = bot_with(None)
        return bot

    def test_min_order_too_big_blocks_coin(self):
        bot = self._bot()
        ex = MinEx(min_notional=93.0)
        tr = MagicMock(pos=None)
        tr.log = MagicMock()
        with patch('run_bot.Config') as C, patch('run_bot.log'):
            cfg(C, [])
            # 21$ bakiye, 3 coin: pay 8.4$ < 93$/2 -> acilmaz
            bot._trend_step_coin(tr, ex, 46000.0, 8.4, 7.0, True)
        tr.step.assert_called_once_with(46000.0, 8.4, allow_open=False)
        self.assertIn('minimum', tr.size_block)
        self.assertEqual(ex.lev_calls, [])

    def test_ok_coin_sized_to_its_budget(self):
        bot = self._bot()
        ex = MinEx(min_notional=5.0, leverage=1)
        tr = MagicMock(pos=None)
        tr.log = MagicMock()
        with patch('run_bot.Config') as C, patch('run_bot.log'):
            cfg(C, [])
            # 300$ bakiye, x1.2, 3 coin: pay 120$, butce 100$ -> 2x kaldirac gerekir
            bot._trend_step_coin(tr, ex, 150.0, 120.0, 100.0, True)
        self.assertEqual(ex.lev_calls, [2])
        tr.step.assert_called_once_with(150.0, 120.0, allow_open=True)
        self.assertIsNone(tr.size_block)

    def test_open_position_still_managed_when_blocked(self):
        """Pozisyon acikken minimum kontrolu yapilmaz, stop/cikis yonetimi surer."""
        bot = self._bot()
        ex = MinEx(min_notional=93.0)
        tr = MagicMock(pos={'side': 'long'})
        tr.log = MagicMock()
        with patch('run_bot.Config') as C, patch('run_bot.log'):
            cfg(C, [])
            bot._trend_step_coin(tr, ex, 46000.0, 8.4, 7.0, True)
        tr.step.assert_called_once_with(46000.0, 8.4, allow_open=True)

    def test_status_reports_per_coin_share(self):
        bot = self._bot()
        bot.grid_engine = MagicMock()
        bot.grid_engine.get_open_levels.return_value = []
        bot.last_equity = 300.0
        bot._trend_cfg_cache = None
        with patch('run_bot.Config') as C, patch('run_bot.log'), patch('bot.trend_mode.log'):
            cfg(C, ['BTC/USDT:USDT', 'ETH/USDT:USDT', 'SOL/USDT:USDT'])
            C.TREND_NOTIONAL_USDT = 0
            C.TREND_EXPOSURE = 1.2
            bot._trend_extras = {}
            bot._trend_extra_retry = {'ETH/USDT:USDT': 1e18, 'SOL/USDT:USDT': 1e18}
            with patch.object(type(bot), '_trend_exposure', lambda self: 1.2):
                st = bot._trend_status()
        self.assertEqual(st['coins'], 3)
        self.assertAlmostEqual(st['next_notional'], 120.0)
        self.assertEqual(st['extras'], [])


class TestExtraCoinTrades(unittest.TestCase):

    def test_extra_coin_opens_and_places_stop_on_its_own_exchange(self):
        ex = MinEx()
        db = FakeDB()
        tr = TrendTrader(ex, 'SOL/USDT:USDT', db=db, channel=20, atr_mult=2.5,
                         state_key='trend_position:SOL/USDT:USDT', label='SOL')
        tr._sync_at = 1e18
        closes = [100.0] * 25 + [106.0]
        ex.candles = bars(closes)
        now = ex.candles[-1][0] + 3600 * 1000 + 1000
        with patch('bot.trend_mode.log'):
            tr._stop_at = 0
            tr.step(106.0, 40.0, now_ms=now)
        self.assertEqual(tr.pos['side'], 'long')
        self.assertEqual(ex.orders[0][0], 'buy')
        self.assertIsNotNone(ex.stop)
        self.assertEqual(db.trades[0]['symbol'], 'SOL/USDT:USDT')
        self.assertIn('trend_position:SOL/USDT:USDT', db.ms)


class TestChartTrades(unittest.TestCase):

    def test_basket_coins_included_others_dropped(self):
        from run_bot import TradingBot
        bot = TradingBot.__new__(TradingBot)
        bot.trading_symbol = 'ETH/USDT:USDT'
        bot._chart_trades_cache = (0.0, [])
        bot._trend_extras = {'BTC/USDT:USDT': object(), 'SOL/USDT:USDT': object()}
        bot.db = MagicMock()
        bot.db.chart_trades.return_value = [
            {'ts': 1, 'symbol': 'ETH/USDT:USDT'}, {'ts': 2, 'symbol': 'SOL/USDT:USDT'},
            {'ts': 3, 'symbol': 'DOGE/USDT:USDT'}, {'ts': 4, 'symbol': ''}]
        data = bot._chart_trades()
        self.assertEqual([t['ts'] for t in data], [1, 2, 4])
        bot.db.chart_trades.assert_called_once_with(None, limit=600)


if __name__ == '__main__':
    unittest.main()
