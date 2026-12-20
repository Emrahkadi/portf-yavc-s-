# -*- coding: utf-8 -*-
"""
REGRESSION (2026-12-20, 1000SHIB @ 0.0032 USDT, gercek hesap):

  - Fiyat/grid round(x, 2) ile 0.00'a indi, dinamik grid kurulamadi.
  - Bot eski tek-pozisyon yoluna dustu; ccxt'nin dolan emir icin dondurdugu
    'closed' durumunu "dolmadi" sandi -> pozisyon kaydedilmedi, islem
    gecmisine yazilmadi ve her dongude yeni kaldiracli ALIS gonderildi
    (2 dk'da 5 emir, bakiye bitene kadar).
"""
import unittest
from unittest.mock import MagicMock, patch

from bot.precision import round_price
from bot.market_analyzer import MarketAnalyzer
from run_bot import TradingBot


class TestRoundPrice(unittest.TestCase):

    def test_large_prices_two_decimals(self):
        self.assertEqual(round_price(45123.456), 45123.46)
        self.assertEqual(round_price(1565.844), 1565.84)

    def test_small_prices_keep_significant_digits(self):
        self.assertEqual(round_price(0.0031934567), 0.00319346)
        self.assertGreater(round_price(0.000006123), 0)
        self.assertEqual(round_price(0.5123456), 0.512346)

    def test_zero_and_bad_values(self):
        self.assertEqual(round_price(0), 0)
        self.assertIsNone(round_price(None))


class TestDynamicGridLowPrice(unittest.TestCase):

    def test_grid_bounds_not_zero(self):
        an = MarketAnalyzer.__new__(MarketAnalyzer)
        an.candles = [[0, 0, 0, 0, 0.0032 * (1 + 0.001 * (i % 5))]
                      for i in range(30)]
        an.current_regime = 'YATAY'
        with patch('bot.market_analyzer.log'):
            info = an.calculate_dynamic_grid(0.003193)
        self.assertGreater(info['lower'], 0)
        self.assertGreater(info['upper'], info['lower'])
        self.assertGreater(info['step'], 0)
        self.assertLess(info['lower'], 0.003193)
        self.assertGreater(info['upper'], 0.003193)


class TestOrderFilled(unittest.TestCase):

    def test_ccxt_closed_is_filled(self):
        self.assertTrue(TradingBot._order_filled({'status': 'closed'}))
        self.assertTrue(TradingBot._order_filled({'status': 'filled'}))
        self.assertTrue(TradingBot._order_filled({'status': 'open', 'filled': 3}))
        self.assertFalse(TradingBot._order_filled({'status': 'open', 'filled': 0}))
        self.assertFalse(TradingBot._order_filled(None))


def _bot(futures):
    bot = TradingBot.__new__(TradingBot)
    bot.grid_engine = MagicMock()
    bot.grid_engine.levels = []
    bot.position = None
    bot.futures = futures
    bot.trading_symbol = '1000SHIB/USDT:USDT'
    bot.learner = MagicMock()
    bot.learner.should_take_trade.return_value = (True, 80)
    bot._log_event = MagicMock()
    bot.exchange = MagicMock()
    bot.risk = MagicMock()
    bot.db = None
    return bot


class TestFallbackPath(unittest.TestCase):

    def test_futures_without_grid_opens_nothing(self):
        bot = _bot(futures=MagicMock())
        with patch('run_bot.log'), patch('run_bot.state'):
            for _ in range(3):
                bot._make_decision(0.003193, {'signal': 'BUY'})
        bot.exchange.create_order.assert_not_called()

    def test_legacy_open_with_closed_status_records_once(self):
        """Spot fallback: 'closed' emir pozisyon + gecmis kaydi olusturur,
        sonraki dongude ayni emir tekrar gonderilmez."""
        bot = _bot(futures=None)
        bot.risk.check_position_size.return_value = True
        bot.risk.check_total_btc.return_value = True
        bot.risk.check_balance.return_value = True
        bot.exchange.get_balance.return_value = {'free': 100}
        bot.exchange.create_order.return_value = {
            'status': 'closed', 'price': None, 'average': 45000.0,
            'amount': 0.0001, 'filled': 0.0001}
        bot._check_exit = MagicMock()
        with patch('run_bot.log'), patch('run_bot.state') as st, \
                patch('run_bot.get_notifier'):
            bot._make_decision(45000.0, {'signal': 'BUY'})
            bot._make_decision(45000.0, {'signal': 'BUY'})
        bot.exchange.create_order.assert_called_once()
        self.assertIsNotNone(bot.position)
        st.add_trade.assert_called_once()
        trade = st.add_trade.call_args[0][0]
        self.assertEqual(trade['side'], 'buy')
        self.assertEqual(trade['price'], 45000.0)


if __name__ == '__main__':
    unittest.main()
