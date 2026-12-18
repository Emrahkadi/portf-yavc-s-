"""
REGRESSION: Coin (sembol) secimi destegi.

BUG (2026-12-19): Bot sadece BTC futures ile calisiyordu. Kullanicinin
bakiyesi 20.94 USDT idi. Binance BTCUSDT futures minimum gereksinimleri:
    - min amount 0.001 BTC (~45.80 USDT)
    - min notional 50 USDT
3x kaldiracla bile gereken margin ~30.53 USDT > bakiye -> HICBIR ISLEM
acilmazdi.

Cozum: Coin secimi. ETH/SOL/XRP gibi alt coinlerde min notional 5-20
USDT -> ayni bakiye ile islem yapilabilir.

Bu test:
  1. Config.FUTURES_SYMBOLS okunuyor
  2. MarketAnalyzer futures sembolunu kullanir (Config.SYMBOL degil)
  3. Futures min order gereksinimleri sembol-generiktir
  4. Notional limiti bakiyeye gore hesaplanir (BTC limiti degil)
"""
import os
import unittest
from unittest.mock import MagicMock, patch

from config import Config
from bot.futures import FuturesExchange
from bot.market_analyzer import MarketAnalyzer


class TestSymbolConfig(unittest.TestCase):
    """Config sembol ayarlari"""

    def test_futures_symbols_parsed(self):
        """FUTURES_SYMBOLS virgulle ayrilmis liste olarak okunmali"""
        with patch.dict(os.environ, {'FUTURES_SYMBOLS': 'ETH/USDT:USDT,SOL/USDT:USDT'}):
            import importlib
            import config as cfg_mod
            importlib.reload(cfg_mod)
            self.assertEqual(
                cfg_mod.Config.FUTURES_SYMBOLS,
                ['ETH/USDT:USDT', 'SOL/USDT:USDT'])

    def test_futures_symbols_empty_default(self):
        """Bos deger bos liste olmali"""
        with patch.dict(os.environ, {'FUTURES_SYMBOLS': ''}):
            import importlib
            import config as cfg_mod
            importlib.reload(cfg_mod)
            self.assertEqual(cfg_mod.Config.FUTURES_SYMBOLS, [])

    def test_futures_symbol_default(self):
        """FUTURES_SYMBOL varsayilani BTC olmali"""
        self.assertEqual(Config.FUTURES_SYMBOL, 'BTC/USDT:USDT')


class TestAnalyzerSymbol(unittest.TestCase):
    """Analyzer dogru sembolun mumlarini cekmeli"""

    def test_analyzer_uses_futures_symbol(self):
        """Futures modunda analyzer Config.SYMBOL (spot) kullanmamali"""
        with patch.object(Config, 'FUTURES_ENABLED', True), \
             patch.object(Config, 'FUTURES_SYMBOL', 'ETH/USDT:USDT'), \
             patch.object(Config, 'SYMBOL', 'BTC/USDT'):
            an = MarketAnalyzer(exchange=MagicMock())
            an.exchange.get_ohlcv.return_value = []
            an.fetch_analysis_data()
            args = an.exchange.get_ohlcv.call_args
            self.assertEqual(args[0][0], 'ETH/USDT:USDT')

    def test_analyzer_explicit_symbol_wins(self):
        """Verilen sembol varsayilani gecersiz kilar"""
        an = MarketAnalyzer(exchange=MagicMock())
        an.exchange.get_ohlcv.return_value = []
        an.fetch_analysis_data('SOL/USDT:USDT')
        args = an.exchange.get_ohlcv.call_args
        self.assertEqual(args[0][0], 'SOL/USDT:USDT')

    def test_analyzer_spot_mode_uses_spot_symbol(self):
        """Spot modunda Config.SYMBOL kullanilmali"""
        with patch.object(Config, 'FUTURES_ENABLED', False), \
             patch.object(Config, 'SYMBOL', 'BTC/USDT'):
            an = MarketAnalyzer(exchange=MagicMock())
            an.exchange.get_ohlcv.return_value = []
            an.fetch_analysis_data()
            args = an.exchange.get_ohlcv.call_args
            self.assertEqual(args[0][0], 'BTC/USDT')


class TestSymbolGenericMinOrder(unittest.TestCase):
    """Min emir gereksinimleri sembol-generik olmali"""

    def _make_exchange(self, symbol, min_amount, min_notional, precision):
        ex = FuturesExchange.__new__(FuturesExchange)
        ex.symbol = symbol
        ex.exchange = MagicMock()
        market = {
            'limits': {
                'amount': {'min': min_amount},
                'cost': {'min': min_notional},
            },
            'precision': {'amount': precision},
            'precisionMode': 4,
        }
        ex.exchange.market.return_value = market
        return ex

    def test_eth_min_order(self):
        """ETH: min notional 20, step 0.001"""
        ex = self._make_exchange('ETH/USDT:USDT', 0.001, 20.0, 0.001)
        req = ex.get_min_order_requirements(1520.0)
        self.assertEqual(req['min_amount'], 0.001)
        self.assertEqual(req['min_notional'], 20.0)

        # 5 USDT margin x 3x = 15 USDT -> 20 USDT'a yukseltilmeli
        amount, note = ex.adjust_amount_to_minimum(15.0 / 1520.0, 1520.0)
        self.assertGreaterEqual(amount * 1520.0, 20.0)

    def test_sol_min_order(self):
        """SOL: min notional 5, step 0.01"""
        ex = self._make_exchange('SOL/USDT:USDT', 0.01, 5.0, 0.01)
        amount, note = ex.adjust_amount_to_minimum(15.0 / 57.9, 57.9)
        self.assertGreaterEqual(amount * 57.9, 5.0)
        # adima uygun olmali
        steps = amount / 0.01
        self.assertAlmostEqual(steps, round(steps), places=4)

    def test_btc_min_order_still_works(self):
        """BTC: min notional 50, step 0.001 (regresyon)"""
        ex = self._make_exchange('BTC/USDT:USDT', 0.001, 50.0, 0.001)
        amount, note = ex.adjust_amount_to_minimum(15.0 / 45798.0, 45798.0)
        self.assertGreaterEqual(amount * 45798.0, 50.0)

    def test_min_notional_scales_with_symbol(self):
        """Farkli semboller farkli minimum notional dondurmeli"""
        btc = self._make_exchange('BTC/USDT:USDT', 0.001, 50.0, 0.001)
        eth = self._make_exchange('ETH/USDT:USDT', 0.001, 20.0, 0.001)
        self.assertGreater(btc.get_min_order_notional(45798.0),
                           eth.get_min_order_notional(1520.0))


if __name__ == '__main__':
    unittest.main()
