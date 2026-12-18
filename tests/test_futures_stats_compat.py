"""
REGRESSION: FuturesExchange.get_stats() spot ile uyumlu olmali.

BUG (2026-12-18 22:05): Futures modu acikken bot HER DONGUDE
"KeyError: 'profit'" veriyordu. Sebep:
  run_bot.py -> stats = self.exchange.get_stats()
  run_bot.py -> profit=round(stats['profit'], 2)

FuturesExchange.get_stats() sozlugunde 'profit' / 'profit_pct' anahtarlari
YOKTU -> state.update() patliyordu -> _make_decision() (adim 7) HIC
CAGRILMIYORDU -> bot hicbir emir gondermiyordu.

Dashboard "Guncellendi" zamani donuyordu ve canli log'da
"Grid seviyesine dokundu (AL)" gorunmesine ragmen ISLEM GECMISI bos kaliyordu.

Bu test, futures sozlugunde spot uyumluluk anahtarlarinin ZORUNLU
oldugugu sabitler.
"""
import unittest
from unittest.mock import MagicMock, patch

from bot.futures import FuturesExchange


REQUIRED_SPOT_KEYS = ('balance', 'btc', 'price', 'initial', 'profit',
                       'profit_pct', 'total_trades', 'win_rate', 'daily_pnl')


class TestFuturesStatsCompat(unittest.TestCase):
    """FuturesExchange.get_stats() spot Exchange.get_stats() ile uyumlu olmali"""

    def _make_futures(self):
        fx = FuturesExchange.__new__(FuturesExchange)
        fx.exchange = MagicMock()
        fx.leverage = 3
        fx.margin_mode = 'isolated'
        fx.symbol = 'BTC/USDT:USDT'
        fx._funding_cache = {}
        fx._oi_cache = {}
        return fx

    def _patch_deps(self, fx, balance=None):
        bal = balance or {
            'total': 20.94, 'free': 20.94, 'used': 0.0,
            'unrealized': 1.25, 'equity': 22.19, 'assets': {},
        }
        p = patch.object(FuturesExchange, 'get_balance', return_value=bal)
        p2 = patch.object(FuturesExchange, 'get_positions', return_value=[])
        p3 = patch.object(FuturesExchange, 'get_btc_balance', return_value=0.0)
        p4 = patch.object(FuturesExchange, 'get_ticker',
                          return_value={'last': 46000.0, 'bid': 45999,
                                        'ask': 46001, 'volume': 1})
        p5 = patch.object(FuturesExchange, 'liquidation_distance',
                          return_value={'distance_pct': 100,
                                        'liquidation_price': 0})
        for mock in (p, p2, p3, p4, p5):
            mock.start()
            self.addCleanup(mock.stop)

    def test_stats_contains_spot_keys(self):
        """get_stats() spot'ta kullanilan TUM anahtarlari icermeli"""
        fx = self._make_futures()
        self._patch_deps(fx)
        stats = fx.get_stats()
        for key in REQUIRED_SPOT_KEYS:
            self.assertIn(key, stats,
                          "get_stats() '{0}' anahtarini icermiyor - "
                          "run_bot.py stats['{0}'] ile erisip KeyError verir".format(key))

    def test_stats_profit_is_numeric(self):
        """profit / profit_pct sayi olmali (round() cagirilabilmeli)"""
        fx = self._make_futures()
        self._patch_deps(fx)
        stats = fx.get_stats()
        self.assertIsInstance(stats['profit'], (int, float))
        self.assertIsInstance(stats['profit_pct'], (int, float))
        # unrealized P/L kar olarak yansimali
        self.assertAlmostEqual(stats['profit'], 1.25, places=4)

    def test_stats_balance_has_total(self):
        """balance sozlugu 'total' icermeli (run_bot.py balance['total'] okur)"""
        fx = self._make_futures()
        self._patch_deps(fx)
        stats = fx.get_stats()
        self.assertIn('total', stats['balance'])
        self.assertIn('free', stats['balance'])
        self.assertIn('used', stats['balance'])

    def test_stats_survives_ticker_none(self):
        """get_ticker() None donse bile stats uretilmeli"""
        fx = self._make_futures()
        self._patch_deps(fx)
        with patch.object(FuturesExchange, 'get_ticker', return_value=None):
            stats = fx.get_stats()
        self.assertIn('profit', stats)
        self.assertEqual(stats['price'], 0)

    def test_run_bot_stats_usage_does_not_raise(self):
        """
        Entegrasyon: run_bot.py'nin stats kullanim satirlari
        futures sozluguyle KeyError vermemeli.
        """
        fx = self._make_futures()
        self._patch_deps(fx)
        stats = fx.get_stats()

        # run_bot.py:1181-1185 ve _print_final_stats satirlarini taklit et
        profit = round(stats['profit'], 2)
        profit_pct = round(stats['profit_pct'], 2)
        daily_pnl = round(stats.get('daily_pnl', 0), 2)
        total_trades = stats.get('total_trades', 0)
        win_rate = stats.get('win_rate', 0)
        balance_total = round(stats['balance']['total'], 2)

        self.assertIsInstance(profit, float)
        self.assertIsInstance(profit_pct, float)
        self.assertIsInstance(daily_pnl, float)
        self.assertIsInstance(total_trades, int)
        self.assertIsInstance(win_rate, (int, float))
        self.assertIsInstance(balance_total, float)

    def test_futures_key_sanity(self):
        """get_stats() futures'a ozel anahtarlari da korumali"""
        fx = self._make_futures()
        self._patch_deps(fx)
        stats = fx.get_stats()
        for key in ('total', 'free', 'equity', 'unrealized', 'leverage',
                    'margin_mode', 'symbol', 'positions',
                    'funding_rate_pct', 'funding_direction',
                    'open_interest', 'liquidation_distance_pct'):
            self.assertIn(key, stats)


if __name__ == '__main__':
    unittest.main()
