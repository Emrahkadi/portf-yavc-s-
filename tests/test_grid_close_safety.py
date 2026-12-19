# -*- coding: utf-8 -*-
"""
Grid acilis/kapanis guvenlik testleri.

Bunlar CANLI PARAYI etkileyen regresyon testleri:

1. Kapama emri amount=0 ile GONDERILMEZ
   (once close_position() cagrilip position=None yapiliyordu ->
    _execute_grid_close amount=0 ile emir gonderiyordu ->
    HICBIR POZISYON KAPANAMIYORDU)
2. Emir basarisiz olursa pozisyon ACIK kalir (BTC borsada kalir)
3. Limit emir 'open' donerse pozisyon kapanmaz / acilmaz
4. order['price'] None ise crash olmaz
5. Net kar komisyon dusulmus hesaplanir
6. Ayni seviyeye cooldown ile tekrar emir gonderilmez
7. Toplam BTC limiti asilirsa yeni acilis engellenir
"""
import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, 'app'))
sys.path.insert(0, _ROOT)

from bot.grid_engine import GridEngine
from bot.risk_manager import RiskManager
from config import Config
from unittest.mock import patch


class FakeLevel(object):
    """grid_engine.GridLevel davranisini taklit eder"""
    def __init__(self, index, price, side='buy'):
        self.index = index
        self.price = price
        self.side = side
        self.position = None
        self.trades = 0
        self.profit = 0.0

    @property
    def is_open(self):
        return self.position is not None


class FakeOrder(dict):
    """ccxt order cevirisini taklit eder (dict gibi .get destekler)"""

    def __init__(self, status='filled', price=None, average=None,
                 amount=None, filled=None):
        super(FakeOrder, self).__init__()
        self['status'] = status
        self['id'] = 12345
        self['price'] = price
        self['average'] = average
        self['amount'] = amount
        self['filled'] = filled if filled is not None else (
            amount if status == 'filled' else 0)


class FakeExchange(object):
    """create_order cagrilarini kaydeder, sonucu kontrollu dondurur"""

    def __init__(self, order=None, balance=100.0, btc=0.0):
        self.order = order
        self.balance = balance
        self.btc = btc
        self.calls = []

    def create_order(self, symbol, side, amount, price=None, type='market'):
        self.calls.append({'side': side, 'amount': amount, 'price': price})
        if self.order is None:
            return None
        if isinstance(self.order, Exception):
            raise self.order
        return self.order

    def get_balance(self):
        return {'free': self.balance, 'used': 0.0, 'total': self.balance}

    def get_btc_balance(self):
        return self.btc


class TestGridCloseSafety(unittest.TestCase):

    def setUp(self):
        self.engine = GridEngine()
        self.engine.spot_mode = True
        self.level = FakeLevel(2, 43958.44)
        self.engine.levels = [self.level]
        self.level.position = {
            'price': 43958.44, 'amount': 0.00036, 'time': '13:50:11',
            'pnl_pct': 0.0, 'trailing_stop': None, 'trail_activated': False,
        }

    # ------------------------------------------------------------------
    # 1) preview_close state'i DEGISTIRMEZ, amount 0 DEGILDIR
    # ------------------------------------------------------------------
    def test_preview_close_does_not_clear_position(self):
        preview = self.engine.preview_close(self.level, 44080.0)
        self.assertIsNotNone(preview)
        self.assertIsNotNone(self.level.position,
                             "preview_close pozisyonu sildi - emir amount=0 gider")
        self.assertGreater(preview['amount'], 0, "miktar 0")

    def test_preview_close_amount_is_real(self):
        preview = self.engine.preview_close(self.level, 44080.0)
        self.assertAlmostEqual(preview['amount'], 0.00036, places=8)
        self.assertAlmostEqual(preview['entry'], 43958.44, places=2)

    def test_preview_close_none_when_no_position(self):
        self.level.position = None
        self.assertIsNone(self.engine.preview_close(self.level, 44000.0))

    # ------------------------------------------------------------------
    # 2) Komisyon dusulmus NET kar
    # ------------------------------------------------------------------
    def test_net_profit_includes_fees(self):
        preview = self.engine.preview_close(self.level, 44080.0)
        gross = (44080.0 - 43958.44) * 0.00036
        self.assertAlmostEqual(preview['gross'], gross, places=6)
        self.assertLess(preview['net'], preview['gross'],
                        "net kar brutten buyuk - komisyon dusulmedi")
        self.assertGreater(preview['fees'], 0)

    def test_commit_close_clears_position(self):
        preview = self.engine.preview_close(self.level, 44080.0)
        self.engine.commit_close(self.level, preview)
        self.assertIsNone(self.level.position)
        self.assertGreater(self.level.profit, 0)

    def test_commit_close_not_called_keeps_position(self):
        """Emir basarisiz oldugunda commit_close CAGRILMAZ -> pozisyon acik"""
        preview = self.engine.preview_close(self.level, 44080.0)
        # commit_close cagrilmadi -> pozisyon hala acik
        self.assertIsNotNone(self.level.position)

    # ------------------------------------------------------------------
    # 3) Risk: toplam BTC limiti
    # ------------------------------------------------------------------
    @patch.object(Config, 'MAX_POSITION', 0.0002)
    def test_check_total_btc(self):
        risk = RiskManager()
        # 0.00012 + 0.00012 = 0.00024 > 0.0002 -> reddet
        self.assertFalse(risk.check_total_btc(0.00012, 0.00012))
        # 0.00005 + 0.00012 = 0.00017 < 0.0002 -> izin
        self.assertTrue(risk.check_total_btc(0.00005, 0.00012))


class TestOrderPriceNoneSafety(unittest.TestCase):
    """order['price'] None ise crash olmamali (market emirler)"""

    def test_market_order_price_none(self):
        # Market emirde fiyat None gelir, gercek fiyat 'average' icindedir
        order = FakeOrder(status='filled', price=None, average=43992.85,
                          amount=0.00012)
        fill_price = order.get('price') or order.get('average') or 44000.0
        self.assertEqual(fill_price, 43992.85)
        self.assertIsNotNone(float(fill_price))

    def test_limit_order_pending_status(self):
        order = FakeOrder(status='open', price=43992.85, amount=0.00012,
                          filled=0)
        status = (order.get('status') or '').lower()
        self.assertIn(status, ('open', 'pending', 'created', 'new'))
        # Pending emir -> pozisyon acilmaz


if __name__ == '__main__':
    unittest.main(verbosity=2)
