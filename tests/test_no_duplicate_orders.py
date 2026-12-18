"""
REGRESSION: Ayni grid seviyesi icin MUKERRER emir gonderilmemeli.

BUG (2026-12-18 22:11): Canli log'da "[FUTURES] Seviye 2 SATIS @ 45986.70"
22 saniye icinde IKI KEZ gorundu -> ayni seviye icin iki emir gonderildi.

Sebepler:
  1. Emir gonderilmeden ONCE seviye kilitlenmiyordu. Emir gonderilirken
     bir istisna olursa veya order None donerse, ayni seviye bir sonraki
     dongude tekrar denenir.
  2. Pozisyon "self.grid_engine.levels[level.index].position" uzerine
     yaziliyordu. Grid rebuild sonrasi levels[index] FARKLI bir nesne
     olabiliyor -> pozisyon yanlis seviyeye yaziliyor, level.position None
     kaliyor ve seviye yeniden denenir.
  3. "_execute_grid_open" icinde limit kontrolunun KOPYASI vardi ve
     cooldown cagrilmiyordu.

Duzeltme:
  - Emir gonderilmeden hemen once _cooldown_level() cagrilir
  - Pozisyon level.position uzerine yazilir (index ile degil)
  - Kopya limit kontrolu kaldirildi
"""
import unittest
from unittest.mock import MagicMock, patch

from run_bot import TradingBot


class TestNoDuplicateOrders(unittest.TestCase):
    """Ayni seviye icin birden fazla emir gonderilmemeli"""

    def _make_bot(self):
        bot = TradingBot.__new__(TradingBot)
        bot.mode = 'live'
        bot.watch_mode = False
        bot.cycle_count = 0
        bot._level_cooldown = {}
        bot.futures = None
        bot.exchange = MagicMock()
        bot.trading_symbol = 'BTC/USDT'
        bot.exchange.get_btc_balance.return_value = 0.0
        bot.exchange.get_balance.return_value = {'free': 100, 'used': 0,
                                                 'total': 100}
        bot.grid_engine = MagicMock()
        bot.grid_engine.order_amount = 5.0
        bot.grid_engine.base_order_amount = 5.0
        bot.risk = MagicMock()
        bot.risk.check_balance.return_value = True
        bot.risk.check_position_size.return_value = True
        bot.risk.can_trade.return_value = True
        bot._log_event = MagicMock()
        bot.prom = MagicMock()
        bot.slippage = MagicMock()
        bot.position_mgr = MagicMock()
        bot.audit = MagicMock()
        bot.db = None
        bot.fifo = MagicMock()
        bot._funding_bias = 0.0
        bot.last_equity = 0
        bot._grid_slots = 2
        return bot

    def _make_level(self, index=2, price=46000.0):
        level = MagicMock()
        level.index = index
        level.price = price
        level.side = 'sell'
        level.trades = 0
        level.position = None
        return level

    def test_cooldown_set_before_order(self):
        """Emir gonderilmeden ONCE cooldown ayarlanmali"""
        bot = self._make_bot()
        level = self._make_level()
        bot.grid_engine.open_position = MagicMock()

        # Emir None donerse (gonderilemedi) -> cooldown ZATEN set olmali
        bot.exchange.create_order.return_value = None

        with patch('run_bot.state'), patch('run_bot.log'):
            bot._execute_grid_open(level, 46000.0)

        self.assertIn(level.index, bot._level_cooldown,
                      "Cooldown emir gonderilmeden once set edilmeliydi")

    def test_duplicate_blocked_by_cooldown(self):
        """Ayni seviye icin 2. cagirmada emir GONDERILMEMELI"""
        bot = self._make_bot()
        level = self._make_level()
        bot.grid_engine.open_position = MagicMock()

        bot.exchange.create_order.return_value = {
            'status': 'filled', 'price': 46000.0, 'amount': 0.0001,
            'filled': 0.0001
        }
        # open_position gercekten position atamasi (MagicMock degil)
        def real_open(lvl, price):
            lvl.position = {'price': price, 'amount': 0.0001, 'time': None,
                            'pnl_pct': 0.0}
        bot.grid_engine.open_position.side_effect = real_open

        with patch('run_bot.state'), patch('run_bot.log'):
            bot._execute_grid_open(level, 46000.0)
            first_calls = bot.exchange.create_order.call_count
            bot._execute_grid_open(level, 46000.0)
            second_calls = bot.exchange.create_order.call_count

        self.assertEqual(first_calls, 1)
        self.assertEqual(second_calls, 1,
                         "Ikinci cagrida emir GONDERILMEMELI (mukerrer emir korumasi)")

    def test_position_written_to_level_not_index(self):
        """Pozisyon level.position'a yazilmali, levels[index]'e degil"""
        bot = self._make_bot()
        level = self._make_level()
        bot.grid_engine.open_position = MagicMock()

        def real_open(lvl, price):
            lvl.position = {'price': price, 'amount': 0.0001, 'time': None,
                            'pnl_pct': 0.0}
        bot.grid_engine.open_position.side_effect = real_open

        bot.exchange.create_order.return_value = {
            'status': 'filled', 'price': 46000.0, 'amount': 0.0001,
            'filled': 0.0001
        }

        with patch('run_bot.state'), patch('run_bot.log'):
            bot._execute_grid_open(level, 46000.0)

        # level.position gercekten guncellenmis olmali
        self.assertIsNotNone(level.position)
        self.assertAlmostEqual(level.position['amount'], 0.0001, places=8)
        self.assertIsNotNone(level.position.get('time'))

    def test_cooldown_cleared_after_close(self):
        """Pozisyon kapaninca cooldown temizlenmeli (seviye tekrar acabilsin)"""
        bot = self._make_bot()
        level = self._make_level()
        level.position = {'price': 46000.0, 'amount': 0.0001, 'time': '22:11:32',
                          'pnl_pct': 0.0}

        bot.grid_engine.preview_close = MagicMock(return_value={
            'entry': 46000.0, 'amount': 0.0001, 'price': 45900.0,
            'gross': 0.01, 'fees': 0.004, 'net': 0.006, 'pnl_pct': 0.013,
        })
        bot.grid_engine.commit_close = MagicMock(
            side_effect=lambda lvl, prev: setattr(lvl, 'position', None))
        bot.exchange.create_order.return_value = {
            'status': 'filled', 'price': 45900.0, 'amount': 0.0001,
            'filled': 0.0001
        }
        bot.exchange.close_short = MagicMock(return_value=None)

        # Once cooldown ayarla (acilis sonrasi durumu)
        bot._cooldown_level(level.index)
        self.assertIn(level.index, bot._level_cooldown)

        with patch('run_bot.state'), patch('run_bot.log'):
            result = bot._execute_grid_close(level, 45900.0)

        self.assertTrue(result, "Kapanis basarili olmali")
        self.assertNotIn(level.index, bot._level_cooldown,
                         "Basarili kapanistan sonra cooldown temizlenmeli")


if __name__ == '__main__':
    unittest.main()
