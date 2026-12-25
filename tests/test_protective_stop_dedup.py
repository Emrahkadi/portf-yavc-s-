# -*- coding: utf-8 -*-
"""
ccxt 4.5+ fetch_open_orders(trigger=True) de Algo API'yi okur: borsadaki TEK stop iki
kez listelenebilir. Ikincisi "fazla" sanilip iptal edilirse gercek stop silinir.
Binance'in belgelenen yanitinda ccxt satiri 'market' diye etiketliyor ve satir
atlaniyor; stopun korunmasi bu etikete bagli kalmasin.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))

from bot.futures import FuturesExchange

SOL = 'SOL/USDT:USDT'


class FakeCcxt:
    """Algo stopunu hem Algo ucundan hem fetch_open_orders'tan donduren borsa."""

    def __init__(self, both=True):
        self.both, self.algo, self.legacy, self.next_id = both, {}, {}, 100

    def market(self, sym):
        return {'id': 'SOLUSDT'}

    def price_to_precision(self, sym, price):
        return '{0:.2f}'.format(price)

    def fetch_positions(self, symbols=None):
        return [{'symbol': SOL, 'side': 'long', 'contracts': 0.09, 'entryPrice': 62.0, 'markPrice': 62.0}]

    def fapiPrivatePostAlgoOrder(self, p):
        self.next_id += 1
        self.algo[self.next_id] = {'algoId': self.next_id, 'orderType': 'STOP_MARKET', 'side': p['side'],
                                   'triggerPrice': p['triggerPrice']}
        return self.algo[self.next_id]

    def fapiPrivateGetOpenAlgoOrders(self, p):
        return list(self.algo.values())

    def fapiPrivateDeleteAlgoOrder(self, p):
        return self.algo.pop(int(p['algoId']))

    def fetch_open_orders(self, sym, since=None, limit=None, params=None):
        rows = [{'id': str(a['algoId']), 'type': 'stop_market', 'side': a['side'].lower(),
                 'triggerPrice': float(a['triggerPrice']), 'info': a} for a in self.algo.values()] if self.both else []
        return rows + list(self.legacy.values())

    def cancel_order(self, order_id, sym, params=None):
        if str(order_id) in self.legacy:
            return self.legacy.pop(str(order_id))
        return self.algo.pop(int(order_id))


class TestProtectiveStopDedup(unittest.TestCase):

    def make(self, both=True):
        fx = FuturesExchange(SOL)
        fx.exchange = FakeCcxt(both)
        return fx

    def test_stop_survives_every_check(self):
        for both in (True, False):                # yeni ve eski ccxt
            fx = self.make(both)
            self.assertEqual(fx.ensure_stop_at('sell', 31.14)['status'], 'placed')
            for _ in range(4):
                self.assertEqual(fx.ensure_stop_at('sell', 31.14)['status'], 'ok')
                self.assertEqual(len(fx.exchange.algo), 1)
            self.assertEqual(fx.exchange.next_id, 101)       # hic yeniden konmadi

    def test_percent_stop_survives_too(self):
        fx = self.make()
        self.assertEqual(fx.ensure_protective_stop(4.0)['status'], 'placed')
        for _ in range(3):
            self.assertEqual(fx.ensure_protective_stop(4.0)['status'], 'ok')
            self.assertEqual(len(fx.exchange.algo), 1)

    def test_moved_stop_leaves_exactly_one(self):
        fx = self.make()
        fx.ensure_stop_at('sell', 31.14)
        fx.ensure_stop_at('sell', 40.0)
        self.assertEqual([a['triggerPrice'] for a in fx.exchange.algo.values()], ['40.0'])

    def test_real_old_style_stop_is_still_removed(self):
        fx = self.make()
        fx.exchange.legacy['7'] = {'id': '7', 'type': 'stop_market', 'side': 'sell', 'triggerPrice': 50.0, 'info': {}}
        fx.ensure_stop_at('sell', 31.14)
        self.assertEqual(fx.exchange.legacy, {})
        self.assertEqual(len(fx.exchange.algo), 1)

    def test_cancel_stops_counts_each_once(self):
        fx = self.make()
        fx.ensure_stop_at('sell', 31.14)
        self.assertEqual(len(fx._open_protective_stops()), 1)
        fx.cancel_stops()
        self.assertEqual(fx.exchange.algo, {})


if __name__ == '__main__':
    unittest.main()
