# -*- coding: utf-8 -*-
"""
REGRESSION: Spot toplam BTC limiti cuzdandaki TUM BTC'yi sayiyordu.

Hesapta MAX_POSITION_BTC'den (orn. 0.0002) fazla BTC varsa (elle alinmis
ya da eski islemden kalan) bot hic yeni alim yapamiyordu. Limit artik
yalnizca botun kendi acik grid pozisyonlarina uygulanir.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from config import Config
from run_bot import TradingBot


def _level(amount):
    return SimpleNamespace(is_open=True, position={'amount': amount})


class TestOpenGridBtc(unittest.TestCase):

    def _bot(self, levels, wallet_btc):
        bot = TradingBot.__new__(TradingBot)
        bot.grid_engine = MagicMock()
        bot.grid_engine.get_open_levels.return_value = levels
        bot.exchange = MagicMock()
        bot.exchange.get_btc_balance.return_value = wallet_btc
        return bot

    def test_ignores_wallet_btc(self):
        """Cuzdanda 0.01 BTC olsa da pozisyon yoksa toplam 0"""
        bot = self._bot([], wallet_btc=0.01)
        self.assertEqual(bot._open_grid_btc(), 0.0)

    def test_sums_open_levels_abs(self):
        bot = self._bot([_level(0.00011), _level(-0.00005),
                         SimpleNamespace(is_open=True, position=None)],
                        wallet_btc=0.0)
        self.assertAlmostEqual(bot._open_grid_btc(), 0.00016, places=8)

    @patch.object(Config, 'MAX_POSITION', 0.0002)
    def test_open_position_not_blocked_by_wallet(self):
        """_open_position: cuzdandaki BTC yeni alimi engellememeli"""
        bot = self._bot([], wallet_btc=0.01)
        bot.futures = None
        bot.trading_symbol = 'BTC/USDT'
        from bot.risk_manager import RiskManager
        bot.risk = MagicMock()
        bot.risk.check_position_size.return_value = True
        bot.risk.check_total_btc.side_effect = \
            RiskManager.check_total_btc.__get__(bot.risk)
        bot.risk.check_balance.return_value = False  # emirden once dur
        bot.exchange.get_balance.return_value = {'free': 0}

        with patch.object(Config, 'ORDER_AMOUNT', 5.0), \
                patch('run_bot.state'), patch('run_bot.log'):
            bot._open_position('buy', 45000.0)

        # Toplam BTC kontrolunden gecti, bakiye kontrolune ulasti
        bot.risk.check_balance.assert_called_once()
        args, _ = bot.risk.check_total_btc.call_args
        self.assertEqual(args[0], 0.0)


if __name__ == '__main__':
    unittest.main()
