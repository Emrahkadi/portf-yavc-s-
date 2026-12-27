"""
Ana coin (FUTURES_SYMBOL) DCA botunun listesindeyse baglanirken kaldirac ve
teminat modu DEGISTIRILMEZ (2026-12-28, ETH 7. coin oldu).

Sunucuda ana coin ETH, eski ayar 3x + isolated. Bot her ~55 dakikada yeniden
basladiginda connect() ETH'yi 3x/isolated'a cekmeye calisiyordu: acik DCA
isleminin kaldiraci 5x'ten 3x'e inerdi. Teminati (cross) ve kaldiraci
DcaBroker.prepare() kurar; DCA kapaliyken ya da baska coinde eski davranis surer.
"""
import unittest
from unittest.mock import MagicMock, patch

from config import Config
from bot.futures import FuturesExchange

ETH, BTC, SOL = 'ETH/USDT:USDT', 'BTC/USDT:USDT', 'SOL/USDT:USDT'


class TestDcaOwnedMainSymbol(unittest.TestCase):

    def _connect(self, symbol, dca_on, dca_symbols, positions=()):
        client = MagicMock()
        client.urls = {'api': {}}
        with patch.object(Config, 'DCA_ENABLED', dca_on), \
                patch.object(Config, 'DCA_SYMBOLS', list(dca_symbols)), \
                patch.object(Config, 'USE_TESTNET', False), \
                patch('bot.futures.ccxt.binance', return_value=client), \
                patch('bot.futures.log'), \
                patch.object(FuturesExchange, 'get_positions', return_value=list(positions)):
            fx = FuturesExchange(symbol)
            self.assertTrue(fx.connect())
        return fx, client

    def test_dca_coin_is_left_to_the_dca_bot(self):
        fx, client = self._connect(ETH, True, [SOL, ETH])
        client.set_leverage.assert_not_called()
        client.set_margin_mode.assert_not_called()
        self.assertEqual((fx.margin_mode, fx.leverage), ('cross', Config.DCA_LEVERAGE))

    def test_open_position_shows_its_real_leverage(self):
        fx, client = self._connect(ETH, True, [ETH], positions=[{'leverage': 3}])
        client.set_leverage.assert_not_called()
        client.set_margin_mode.assert_not_called()
        self.assertEqual(fx.leverage, 3)

    def test_other_main_coin_keeps_the_old_setup(self):
        fx, client = self._connect(BTC, True, [SOL, ETH])
        client.set_leverage.assert_called_once_with(fx.leverage, BTC)
        client.set_margin_mode.assert_called_once_with(Config.MARGIN_MODE, BTC)

    def test_dca_off_keeps_the_old_setup(self):
        fx, client = self._connect(ETH, False, [SOL, ETH])
        client.set_leverage.assert_called_once_with(fx.leverage, ETH)
        client.set_margin_mode.assert_called_once_with(Config.MARGIN_MODE, ETH)


if __name__ == '__main__':
    unittest.main()
