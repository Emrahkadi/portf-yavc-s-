# -*- coding: utf-8 -*-
"""
Gercek para guvenligi duzeltmelerinin testleri.

  - Kapatma emirleri reduceOnly + net pozisyonla sinirli
  - Borsa zaten duz iken kapatma emri GONDERILMEZ (ters pozisyon acilmaz)
  - Karisik grid (long + short seviyeler) senkronken normal emir
  - Equity / unrealized isaretli (zarar kar sayilmaz)
  - Borsa tarafi koruyucu STOP_MARKET
  - Risk limiti dolunca da grid stop-loss calisir
  - Short pozisyonlar icin yukari yon stop-loss
"""
import os
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, 'app'))
sys.path.insert(0, os.path.join(_ROOT, 'tests'))

from bot.futures import FuturesExchange  # noqa: E402


def _make_futures(positions=None, positions_error=None):
    ex = FuturesExchange.__new__(FuturesExchange)
    ex.symbol = 'BTC/USDT:USDT'
    ex.exchange = MagicMock()
    ex.leverage = 3
    ex.margin_mode = 'cross'
    ex.watch_mode = False
    ex._funding_cache = None
    ex._oi_cache = None
    ex.exchange.market.return_value = {
        'limits': {'amount': {'min': 0.001}, 'cost': {'min': 50}},
        'precision': {'amount': 0.001, 'price': 0.1}}
    if positions_error is not None:
        ex.exchange.fetch_positions.side_effect = positions_error
    else:
        ex.exchange.fetch_positions.return_value = positions or []
    ex.exchange.create_order.return_value = {'status': 'closed', 'filled': None}
    return ex


def _pos(side, contracts, entry=100.0, mark=None, upnl=0.0, liq=0.0):
    return {'side': side, 'contracts': contracts, 'entryPrice': entry,
            'markPrice': mark if mark is not None else entry,
            'unrealizedPnl': upnl, 'liquidationPrice': liq, 'leverage': 3}


class TestSafeClose(unittest.TestCase):

    def test_reduces_long_reduce_only_and_capped(self):
        ex = _make_futures([_pos('long', 0.002)])
        with patch('bot.futures.log'):
            res = ex.close_position_order('sell', 0.004, 100.0, expected_net=0.004)
        self.assertTrue(res['ok'])
        args, _ = ex.exchange.create_order.call_args
        self.assertEqual(args[2], 'sell')
        self.assertAlmostEqual(float(args[3]), 0.002, "net pozisyonla sinirli olmali")
        self.assertTrue(args[5].get('reduceOnly'))

    def test_flat_exchange_sends_no_order(self):
        """Manuel kapatma sonrasi borsa duz: bot TERS pozisyon acmamali"""
        ex = _make_futures([])
        with patch('bot.futures.log'):
            res = ex.close_position_order('sell', 0.002, 100.0, expected_net=0.002)
        self.assertTrue(res['already_flat'])
        ex.exchange.create_order.assert_not_called()

    def test_mixed_grid_in_sync_normal_order(self):
        """Long 0.002 + short 0.002 = net 0, bot hesabi esit -> short kapanisi gecerli"""
        ex = _make_futures([])
        with patch('bot.futures.log'):
            res = ex.close_position_order('buy', 0.002, 100.0, expected_net=0.0)
        self.assertTrue(res['ok'])
        args, _ = ex.exchange.create_order.call_args
        self.assertEqual(args[2], 'buy')
        self.assertFalse(args[5].get('reduceOnly', False))

    def test_api_error_falls_back_to_reduce_only(self):
        ex = _make_futures(positions_error=Exception('timeout'))
        with patch('bot.futures.log'):
            ex.close_position_order('buy', 0.002, 100.0, expected_net=-0.002)
        args, _ = ex.exchange.create_order.call_args
        self.assertTrue(args[5].get('reduceOnly'))

    def test_reduce_only_not_upsized_to_min_notional(self):
        """reduceOnly kismi kapanis 0.001 -> 0.002'ye cikmamali"""
        ex = _make_futures([_pos('long', 0.003)])
        with patch('bot.futures.log'):
            ex.create_order('BTC/USDT:USDT', 'sell', 0.001, 45000.0, 'market',
                            {'reduceOnly': True})
        args, _ = ex.exchange.create_order.call_args
        self.assertAlmostEqual(float(args[3]), 0.001)

    def test_strict_positions_raise(self):
        ex = _make_futures(positions_error=Exception('timeout'))
        with patch('bot.futures.log'):
            self.assertEqual(ex.get_positions(), [])
            with self.assertRaises(Exception):
                ex.get_positions(strict=True)
            self.assertIsNone(ex.get_net_position())


class TestBalance(unittest.TestCase):

    def test_unrealized_loss_is_negative_and_not_double_counted(self):
        ex = _make_futures([_pos('long', 0.002, upnl=-5.0)])
        ex.exchange.fetch_balance.return_value = {
            'total': {'USDT': 100.0}, 'free': {'USDT': 80.0}}
        with patch('bot.futures.log'):
            bal = ex.get_balance()
        self.assertEqual(bal['unrealized'], -5.0)
        self.assertEqual(bal['equity'], 100.0)
        self.assertEqual(bal['wallet'], 105.0)


class TestProtectiveStop(unittest.TestCase):

    def test_places_stop_for_long(self):
        ex = _make_futures([_pos('long', 0.002, entry=100.0, mark=100.0)])
        ex.exchange.fetch_open_orders.return_value = []
        ex.exchange.price_to_precision.side_effect = lambda s, p: str(round(p, 1))
        with patch('bot.futures.log'):
            res = ex.ensure_protective_stop(6.0)
        self.assertEqual(res['status'], 'placed')
        # Binance -4120: kosullu emirler Algo Order API ile konur
        ex.exchange.create_order.assert_not_called()
        (params,), _ = ex.exchange.fapiPrivatePostAlgoOrder.call_args
        self.assertEqual(params['algoType'], 'CONDITIONAL')
        self.assertEqual(params['type'], 'STOP_MARKET')
        self.assertEqual(params['side'], 'SELL')
        self.assertEqual(params['closePosition'], 'true')
        self.assertAlmostEqual(float(params['triggerPrice']), 94.0)

    def test_short_stop_is_above_entry(self):
        ex = _make_futures([_pos('short', 0.002, entry=100.0, mark=100.0)])
        ex.exchange.fetch_open_orders.return_value = []
        ex.exchange.price_to_precision.side_effect = lambda s, p: str(round(p, 1))
        with patch('bot.futures.log'):
            ex.ensure_protective_stop(6.0)
        (params,), _ = ex.exchange.fapiPrivatePostAlgoOrder.call_args
        self.assertEqual(params['side'], 'BUY')
        self.assertAlmostEqual(float(params['triggerPrice']), 106.0)

    def test_algo_failure_falls_back_to_legacy(self):
        ex = _make_futures([_pos('long', 0.002, entry=100.0, mark=100.0)])
        ex.exchange.fetch_open_orders.return_value = []
        ex.exchange.fapiPrivatePostAlgoOrder.side_effect = Exception('algo yok')
        ex.exchange.price_to_precision.side_effect = lambda s, p: str(round(p, 1))
        with patch('bot.futures.log'):
            res = ex.ensure_protective_stop(6.0)
        self.assertEqual(res['status'], 'placed')
        args, _ = ex.exchange.create_order.call_args
        self.assertEqual(args[1], 'STOP_MARKET')

    def test_existing_algo_stop_kept(self):
        ex = _make_futures([_pos('long', 0.002, entry=100.0, mark=100.0)])
        ex.exchange.fetch_open_orders.return_value = []
        ex.exchange.fapiPrivateGetOpenAlgoOrders.return_value = [
            {'algoId': 55, 'orderType': 'STOP_MARKET', 'side': 'SELL',
             'triggerPrice': '94.0'}]
        with patch('bot.futures.log'):
            res = ex.ensure_protective_stop(6.0)
        self.assertEqual(res['status'], 'ok')
        ex.exchange.fapiPrivatePostAlgoOrder.assert_not_called()
        ex.exchange.fapiPrivateDeleteAlgoOrder.assert_not_called()

    def test_flat_cancels_leftover_algo_stop(self):
        ex = _make_futures([])
        ex.exchange.fetch_open_orders.return_value = []
        ex.exchange.fapiPrivateGetOpenAlgoOrders.return_value = [
            {'algoId': 55, 'orderType': 'STOP_MARKET', 'side': 'SELL',
             'triggerPrice': '94.0'}]
        with patch('bot.futures.log'):
            res = ex.ensure_protective_stop(6.0)
        self.assertEqual(res['status'], 'flat')
        ex.exchange.fapiPrivateDeleteAlgoOrder.assert_called_once_with({'algoId': 55})

    def test_algo_list_error_places_nothing(self):
        """Acik algo stoplari okunamazsa mukerrer stop konmaz."""
        ex = _make_futures([_pos('long', 0.002, entry=100.0, mark=100.0)])
        ex.exchange.fapiPrivateGetOpenAlgoOrders.side_effect = Exception('net')
        with patch('bot.futures.log'):
            res = ex.ensure_protective_stop(6.0)
        self.assertEqual(res['status'], 'error')
        ex.exchange.fapiPrivatePostAlgoOrder.assert_not_called()

    def test_existing_matching_stop_kept(self):
        ex = _make_futures([_pos('long', 0.002, entry=100.0, mark=100.0)])
        ex.exchange.fetch_open_orders.return_value = [
            {'id': '7', 'type': 'stop_market', 'side': 'sell', 'triggerPrice': 94.0}]
        with patch('bot.futures.log'):
            res = ex.ensure_protective_stop(6.0)
        self.assertEqual(res['status'], 'ok')
        ex.exchange.create_order.assert_not_called()
        ex.exchange.cancel_order.assert_not_called()

    def test_breached_returns_breached(self):
        ex = _make_futures([_pos('long', 0.002, entry=100.0, mark=90.0)])
        ex.exchange.fetch_open_orders.return_value = []
        with patch('bot.futures.log'):
            res = ex.ensure_protective_stop(6.0)
        self.assertEqual(res['status'], 'breached')
        ex.exchange.create_order.assert_not_called()

    def test_flat_cancels_leftover_stops(self):
        ex = _make_futures([])
        ex.exchange.fetch_open_orders.return_value = [
            {'id': '7', 'type': 'stop_market', 'side': 'sell', 'triggerPrice': 94.0}]
        with patch('bot.futures.log'):
            res = ex.ensure_protective_stop(6.0)
        self.assertEqual(res['status'], 'flat')
        ex.exchange.cancel_order.assert_called_once()


class TestBotIntegration(unittest.TestCase):

    def setUp(self):
        import test_run_bot_grid_close as base
        base.TestExecuteGridClose.setUp(self)
        self.base = base

    def _futures_bot(self, positions):
        fx = _make_futures(positions)
        fx.get_ticker = lambda symbol=None: {'last': 44080.0}
        self.bot.exchange = fx
        self.bot.futures = fx
        self.bot.grid_engine.spot_mode = False
        return fx

    def test_grid_close_when_exchange_flat_commits_without_order(self):
        fx = self._futures_bot([])
        with patch('bot.futures.log'):
            ok = self.bot._execute_grid_close(self.level, 44080.0, force=True,
                                              reason='manual_close')
        self.assertTrue(ok)
        self.assertIsNone(self.level.position)
        fx.exchange.create_order.assert_not_called()

    def test_grid_close_long_reduce_only(self):
        fx = self._futures_bot([_pos('long', 0.00036, entry=43958.44)])
        fx.exchange.market.return_value['precision']['amount'] = 0.00001
        with patch('bot.futures.log'):
            ok = self.bot._execute_grid_close(self.level, 44080.0)
        self.assertTrue(ok)
        args, _ = fx.exchange.create_order.call_args
        self.assertEqual(args[2], 'sell')
        self.assertTrue(args[5].get('reduceOnly'))

    def _prepare_decision(self):
        self.bot.grid_info = {'lower': 40000.0, 'upper': 44000.0}
        self.bot._update_grid = lambda price: None
        self.bot._setup_grid_engine = lambda: None
        self.bot._maintain_protective_stop = lambda price, force=False: None
        self.bot.exchange = self.base.FakeExchange(
            order={'status': 'filled', 'filled': 0.00036})

    def test_grid_stop_runs_even_when_opening_blocked(self):
        """Risk limiti doluyken (allow_open=False) stop-loss yine calismali"""
        self._prepare_decision()
        self.bot._grid_decision(37000.0, {'signal': 'HOLD'}, allow_open=False)
        self.assertIsNone(self.level.position)
        self.assertEqual(self.bot.exchange.calls[0]['side'], 'sell')

    def test_short_upside_stop(self):
        self._prepare_decision()
        self.level.side = 'sell'
        self.bot.grid_engine.spot_mode = False
        self.bot._grid_decision(47000.0, {'signal': 'HOLD'}, allow_open=False)
        self.assertIsNone(self.level.position, "Short yukari yonde stop olmali")
        self.assertEqual(self.bot.exchange.calls[0]['side'], 'buy')


if __name__ == '__main__':
    unittest.main()
