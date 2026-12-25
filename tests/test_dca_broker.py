"""DCA modunun borsa katmani: miktar adimi, emir parametreleri, okuma hatalari."""
import os
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))

from bot.dca_broker import DcaBroker, PREFIX  # noqa: E402

SOL, XRP, DOGE = 'SOL/USDT:USDT', 'XRP/USDT:USDT', 'DOGE/USDT:USDT'
STEPS = {SOL: ('0.01', '0.0100'), XRP: ('0.1', '0.0001'), DOGE: ('1', '0.000010')}


def market(sym):
    step, tick = STEPS[sym]
    return {'info': {'filters': [
        {'filterType': 'PRICE_FILTER', 'tickSize': tick},
        {'filterType': 'LOT_SIZE', 'stepSize': step, 'minQty': step},
        {'filterType': 'MARKET_LOT_SIZE', 'stepSize': step, 'minQty': step},
        {'filterType': 'MIN_NOTIONAL', 'notional': '5'}]}}


class Base(unittest.TestCase):

    def setUp(self):
        for name in ('bot.dca_broker.log', 'bot.futures.log'):
            p = patch(name)
            p.start()
            self.addCleanup(p.stop)
        self.cl = MagicMock()
        self.cl.market.side_effect = market
        self.cl.price_to_precision.side_effect = lambda s, p: str(round(float(p), 5 if s == DOGE else 2))
        self.cl.create_order.return_value = {'id': 77, 'status': 'closed', 'filled': 0.09, 'average': 62.3}
        self.br = DcaBroker(MagicMock(exchange=self.cl, watch_mode=False), [SOL, XRP, DOGE])

    def sent(self):
        return self.cl.create_order.call_args[0]


class TestRules(Base):

    def test_steps_come_from_exchange_filters(self):
        self.assertEqual(self.br.rules(SOL), {'step': 0.01, 'tick': 0.01, 'min_qty': 0.01, 'min_notional': 5.0})
        self.assertEqual(self.br.rules(DOGE)['step'], 1.0)
        self.assertEqual(self.br.rules(DOGE)['tick'], 0.00001)
        self.br.rules(SOL)
        self.assertEqual(self.cl.market.call_count, 2)           # ikinci kez sorulmaz

    def test_unknown_step_is_an_error(self):
        self.cl.market.side_effect = lambda s: {'info': {}, 'limits': {}, 'precision': {}}
        with self.assertRaises(ValueError):
            self.br.rules(SOL)


class TestOrders(Base):

    def test_amount_is_exact_text(self):
        for sym, qty, text in ((SOL, 0.29000000000000004, '0.29'), (XRP, 6.199999999, '6.2'), (DOGE, 100.0, '100')):
            self.br.market(sym, 'buy', qty)
            self.assertEqual(self.sent()[:5], (sym, 'market', 'buy', text, None))

    def test_market_and_limit_parameters(self):
        r = self.br.market(SOL, 'sell', 0.09, reduce=True)
        self.assertEqual(r, {'id': '77', 'status': 'closed', 'filled': 0.09, 'average': 62.3})
        p = self.sent()[5]
        self.assertIs(p['reduceOnly'], True)
        self.assertTrue(p['newClientOrderId'].startswith(PREFIX + '-'))
        self.assertLessEqual(len(p['newClientOrderId']), 36)
        self.br.limit(SOL, 'buy', 0.09, 59.7888)
        self.assertEqual(self.sent()[:5], (SOL, 'limit', 'buy', '0.09', 59.79))
        self.assertEqual(self.sent()[5]['timeInForce'], 'GTC')
        self.assertNotIn('reduceOnly', self.sent()[5])

    def test_missing_order_id_is_an_error(self):
        self.cl.create_order.return_value = {}
        with self.assertRaises(RuntimeError):
            self.br.market(SOL, 'buy', 0.09)

    def test_watch_mode_sends_nothing(self):
        br = DcaBroker(MagicMock(exchange=self.cl, watch_mode=True), [SOL])
        br.prepare(SOL)
        with self.assertRaises(RuntimeError):
            br.market(SOL, 'buy', 0.09)
        self.cl.create_order.assert_not_called()
        self.cl.set_leverage.assert_not_called()

    def test_prepare_once_and_already_cross_is_fine(self):
        self.cl.set_margin_mode.side_effect = RuntimeError('binance {"code":-4046,"msg":"No need to change margin type."}')
        self.br.prepare(SOL)
        self.br.prepare(SOL)
        self.cl.set_margin_mode.assert_called_once_with('cross', SOL)
        self.cl.set_leverage.assert_called_once_with(3, SOL)

    def test_prepare_other_errors_block_the_trade(self):
        self.cl.set_margin_mode.side_effect = RuntimeError('binance {"code":-4048}')
        with self.assertRaises(RuntimeError):
            self.br.prepare(SOL)
        self.cl.set_margin_mode.side_effect = None
        self.br.prepare(SOL)                                     # sonraki denemede yeniden kurulur
        self.cl.set_leverage.assert_called_once_with(3, SOL)


class TestReads(Base):

    def test_positions_and_errors(self):
        self.cl.fetch_positions.return_value = [
            {'symbol': SOL, 'contracts': 0.09, 'side': 'long', 'entryPrice': 62.28, 'markPrice': 62.5, 'unrealizedPnl': 0.02},
            {'symbol': XRP, 'contracts': 6.2, 'side': 'short', 'entryPrice': 0.82, 'markPrice': 0.83, 'unrealizedPnl': -0.06},
            {'symbol': DOGE, 'contracts': 0, 'side': None}]
        p = self.br.positions()
        self.assertEqual((set(p), p[SOL]['qty'], p[XRP]['qty']), ({SOL, XRP}, 0.09, -6.2))
        self.cl.fetch_positions.side_effect = RuntimeError('x')
        with self.assertRaises(RuntimeError):                    # "okunamadi" pozisyon yok DEMEK DEGIL
            self.br.positions()

    def test_prices_fall_back_to_single_tickers(self):
        self.cl.fetch_last_prices.return_value = {SOL: {'price': 62.3}, XRP: {'price': 0.82}}
        self.assertEqual(self.br.prices([SOL, XRP]), {SOL: 62.3, XRP: 0.82})
        self.cl.fetch_ticker.assert_not_called()
        self.cl.fetch_last_prices.side_effect = RuntimeError('x')
        self.cl.fetch_ticker.return_value = {'last': 62.4}
        self.assertEqual(self.br.prices([SOL]), {SOL: 62.4})

    def test_new_order_not_found_is_unknown_not_cancelled(self):
        self.cl.fetch_order.side_effect = RuntimeError('binance {"code":-2013,"msg":"Order does not exist."}')
        self.br.market(SOL, 'buy', 0.09)
        self.assertIsNone(self.br.order(SOL, '77'))
        self.br._sent['77'] = time.time() - 61
        self.assertEqual(self.br.order(SOL, '77')['status'], 'canceled')

    def test_own_orders_only(self):
        self.cl.fetch_open_orders.return_value = [
            {'id': 5, 'side': 'sell', 'reduceOnly': True, 'clientOrderId': PREFIX + '-1-1'},
            {'id': 6, 'side': 'buy', 'clientOrderId': 'web_abc'},
            {'id': 7, 'side': 'buy', 'info': {'clientOrderId': PREFIX + '-1-2', 'reduceOnly': False}}]
        self.assertEqual(self.br.own_orders(SOL), [{'id': 5, 'side': 'sell', 'reduce': True},
                                                   {'id': 7, 'side': 'buy', 'reduce': False}])

    def test_unreadable_stops_are_an_error(self):
        f = self.br.fx(SOL)
        with patch.object(f, '_open_protective_stops', return_value=None):
            with self.assertRaises(RuntimeError):
                self.br.cancel_stops(SOL)
        with patch.object(f, '_open_protective_stops', return_value=[{'id': 1}, {'id': 2}]), \
                patch.object(f, '_cancel_stop') as c:
            self.assertEqual(self.br.cancel_stops(SOL), 2)
            self.assertEqual(c.call_count, 2)

    def test_coins_share_one_connection(self):
        self.assertIs(self.br.fx(SOL).exchange, self.cl)
        self.assertIs(self.br.fx(XRP).exchange, self.cl)
        self.assertEqual(self.br.fx(SOL).symbol, SOL)
        self.assertIs(self.br.fx(SOL), self.br.fx(SOL))


if __name__ == '__main__':
    unittest.main()
