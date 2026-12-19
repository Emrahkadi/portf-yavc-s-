"""
REGRESSION: Futures emir gonderiminde ccxt parametre sirasi.

BUG (2026-12-18 22:25): Canli log'da
  "[FUTURES] Emir hatasi: 'float' object has no attribute 'upper'"
goruldu. Bot 5+ saat "islem yapiyorum" loglariyordu ama HICBIR EMIR
borsaya ulasmiyordu.

Sebep: ccxt 4.x imzasi:
    create_order(symbol, type, side, amount, price, params)
Bizim cagri:
    create_order(symbol, side, amount, price, type, params)   # YANLIS
-> ccxt "type" parametresine float (amount) aliyor ve .upper() diyordu.

Bu test, futures create_order'in ccxt'a DOGRU parametre sirasiyla
baglandigini dogrular.
"""
import unittest
from unittest.mock import MagicMock, patch

from bot.futures import FuturesExchange


class TestFuturesCreateOrderSignature(unittest.TestCase):
    """Futures emir cagrisi ccxt 4.x imzasiyla uyumlu olmali"""

    def _make_exchange(self):
        ex = FuturesExchange.__new__(FuturesExchange)
        ex.symbol = 'BTC/USDT:USDT'
        ex.exchange = MagicMock()
        ex.leverage = 3
        ex.margin_mode = 'isolated'
        ex.watch_mode = False
        return ex

    def test_create_order_uses_ccxt_signature(self):
        """create_order -> ccxt'a (symbol, type, side, amount, price)"""
        ex = self._make_exchange()
        ex.exchange.create_order.return_value = {'status': 'filled',
                                                'id': '12345'}

        with patch('bot.futures.log'):
            order = ex.create_order('BTC/USDT:USDT', 'sell', 0.000326,
                                    45782.9, 'market')

        self.assertEqual(order.get('status'), 'filled')
        ex.exchange.create_order.assert_called_once()

        args, kwargs = ex.exchange.create_order.call_args
        # ccxt 4.x: (symbol, type, side, amount, price, params)
        self.assertEqual(args[0], 'BTC/USDT:USDT', "symbol ilk arguman olmali")
        self.assertEqual(args[1], 'market', "type ikinci arguman olmali")
        self.assertEqual(args[2], 'sell', "side ucuncu arguman olmali")
        self.assertAlmostEqual(args[3], 0.000326, places=8,
                               msg="amount dorduncu arguman olmali")
        self.assertAlmostEqual(args[4], 45782.9, places=4,
                               msg="price besincil arguman olmali")

    def test_create_order_limit_type(self):
        """Limit emirde de type dogru pozisyonda olmali"""
        ex = self._make_exchange()
        ex.exchange.create_order.return_value = {'status': 'open', 'id': '1'}

        with patch('bot.futures.log'):
            ex.create_order('BTC/USDT:USDT', 'buy', 0.0001, 45000.0, 'limit')

        args, _ = ex.exchange.create_order.call_args
        self.assertEqual(args[1], 'limit')
        self.assertEqual(args[2], 'buy')

    def test_watch_mode_does_not_call_exchange(self):
        """Watch modunda emir gonderilmemeli"""
        ex = self._make_exchange()
        ex.watch_mode = True

        with patch('bot.futures.log'):
            order = ex.create_order('BTC/USDT:USDT', 'sell', 0.0001,
                                    45000.0, 'market')

        ex.exchange.create_order.assert_not_called()
        self.assertEqual(order.get('status'), 'filled')

    def test_close_short_uses_correct_signature(self):
        """close_short da dogru imzayi kullanmali"""
        ex = self._make_exchange()
        ex.exchange.fetch_positions.return_value = [
            {'contracts': 0.002, 'side': 'short', 'entryPrice': 45000}]
        ex.exchange.markets = {}
        ex.exchange.market.return_value = {'limits': {}, 'precision': {'amount': 0.001}}
        ex.exchange.create_order.return_value = {'status': 'filled',
                                                'id': '999', 'filled': 0.002}

        with patch('bot.futures.log'):
            ok = ex.close_short(0.002, 45700.0)

        self.assertTrue(ok)
        args, _ = ex.exchange.create_order.call_args
        self.assertEqual(args[1], 'market', "type ikinci arguman olmali")
        self.assertEqual(args[2], 'buy', "short kapatma BUY olmali")
        self.assertEqual(args[5].get('reduceOnly'), True,
                         "kapatma emri reduceOnly olmali")


if __name__ == '__main__':
    unittest.main()
