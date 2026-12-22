"""Trend modu (kanal kirilimi + ATR iz suren stop) testleri."""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))

from bot.trend_mode import TrendTrader, channel_signal, atr_series  # noqa: E402

H = 3600 * 1000


class FakeEx:
    """Tek yonlu (one-way) futures borsasi taklidi."""

    def __init__(self):
        self.candles = []
        self.net = 0.0
        self.orders = []
        self.stop = None
        self.price = 100.0

    def get_ohlcv(self, symbol, tf, limit):
        return self.candles[-limit:]

    def get_net_position(self):
        return self.net

    def get_positions(self, strict=False):
        if not self.net:
            return []
        return [{'side': 'long' if self.net > 0 else 'short', 'contracts': abs(self.net),
                 'entry_price': self.price, 'mark_price': self.price}]

    def create_order(self, symbol, side, amount, price=None, type='market', params=None):
        self.orders.append((side, amount, price))
        self.net += amount if side == 'buy' else -amount
        return {'status': 'closed', 'filled': amount, 'average': price}

    def close_position_order(self, close_side, amount, price=None, expected_net=None):
        if not self.net:
            return {'ok': True, 'already_flat': True}
        qty = min(amount, abs(self.net))
        self.orders.append((close_side, qty, price))
        self.net += qty if close_side == 'buy' else -qty
        return {'ok': True, 'filled': qty, 'order': {'average': price}}

    def ensure_stop_at(self, close_side, trigger):
        self.stop = (close_side, trigger)
        return {'status': 'placed'}

    def cancel_stops(self):
        self.stop = None
        return 1


class FakeDB:
    def __init__(self):
        self.ms = {}
        self.trades = []

    def get_model_state(self, k):
        return self.ms.get(k)

    def set_model_state(self, k, v):
        self.ms[k] = v

    def add_bot_trade(self, t):
        self.trades.append(t)


def bars(closes, start=0, spread=0.5):
    out = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i else c
        out.append([start + i * H, o, max(o, c) + spread, min(o, c) - spread, c, 1])
    return out


def make(ex=None, db=None):
    ex = ex or FakeEx()
    db = db or FakeDB()
    tr = TrendTrader(ex, 'ETH/USDT:USDT', db=db, channel=20, atr_mult=2.0, fee_rate=0.0005)
    tr._sync_at = 1e18      # testte borsa esitlemesi elle tetiklenir
    tr._stop_at = 1e18
    return tr, ex, db


class TestSignals(unittest.TestCase):

    def test_breakout_up_and_down(self):
        flat = [100.0] * 25
        self.assertEqual(channel_signal(bars(flat + [105.0]), 20)[0], 1)
        self.assertEqual(channel_signal(bars(flat + [95.0]), 20)[0], -1)
        self.assertEqual(channel_signal(bars(flat + [100.2]), 20)[0], 0)

    def test_atr_positive(self):
        self.assertGreater(atr_series(bars([100.0 + i for i in range(30)]))[-1], 0)


class TestTrader(unittest.TestCase):

    def _run(self, tr, ex, closes, price=None):
        ex.candles = bars(closes)
        now = ex.candles[-1][0] + H + 60 * 1000       # son mum 1 dk once kapandi
        tr._candles_at = 0
        with patch('bot.trend_mode.log'):
            tr.step(price or closes[-1], 25.0, now_ms=now)

    def test_opens_long_on_breakout_with_stop(self):
        tr, ex, db = make()
        self._run(tr, ex, [100.0] * 25 + [105.0])
        self.assertEqual(tr.pos['side'], 'long')
        self.assertGreater(ex.net, 0)
        self.assertLess(tr.pos['stop'], 105.0)
        self.assertEqual(db.trades[-1]['reason'], 'TREND_LONG')
        self.assertFalse(db.trades[-1]['closed'])

    def test_flip_to_short_records_close(self):
        tr, ex, db = make()
        closes = [100.0] * 25 + [105.0]
        self._run(tr, ex, closes)
        closes = closes + [104.0] * 20 + [90.0]
        self._run(tr, ex, closes)
        self.assertEqual(tr.pos['side'], 'short')
        self.assertAlmostEqual(ex.net, -25.0 / 90.0, places=6)   # long tamamen kapandi
        closes_rec = [t for t in db.trades if t['closed']]
        self.assertEqual(closes_rec[-1]['reason'], 'TREND_FLIP')

    def test_stale_bar_does_not_open(self):
        tr, ex, db = make()
        ex.candles = bars([100.0] * 25 + [105.0])
        now = ex.candles[-1][0] + H + 45 * 60 * 1000  # 45 dk gec
        with patch('bot.trend_mode.log'):
            tr.step(105.0, 25.0, now_ms=now)
        self.assertIsNone(tr.pos)
        self.assertEqual(ex.net, 0)

    def test_trailing_only_moves_in_profit_direction(self):
        tr, ex, db = make()
        closes = [100.0] * 25 + [105.0]
        self._run(tr, ex, closes)
        s0 = tr.pos['stop']
        closes += [110.0]
        self._run(tr, ex, closes)
        s1 = tr.pos['stop']
        self.assertGreater(s1, s0)
        closes += [107.0]
        self._run(tr, ex, closes)
        self.assertEqual(tr.pos['stop'], s1)

    def test_price_through_stop_closes(self):
        tr, ex, db = make()
        closes = [100.0] * 25 + [105.0]
        self._run(tr, ex, closes)
        stop = tr.pos['stop']
        with patch('bot.trend_mode.log'):
            tr._maintain_stop(stop - 0.1)
        self.assertIsNone(tr.pos)
        self.assertEqual(ex.net, 0)
        self.assertEqual(db.trades[-1]['reason'], 'TREND_STOP')

    def test_exchange_stop_hit_detected(self):
        tr, ex, db = make()
        self._run(tr, ex, [100.0] * 25 + [105.0])
        tr.pos['opened_ts'] = 0
        ex.net = 0.0                      # borsadaki stop tetiklendi
        tr._sync_at = 0
        with patch('bot.trend_mode.log'):
            tr._reconcile(101.0)
        self.assertIsNone(tr.pos)
        self.assertEqual(db.trades[-1]['reason'], 'TREND_STOP')
        self.assertLess(db.trades[-1]['profit'], 0)

    def test_state_survives_restart(self):
        tr, ex, db = make()
        self._run(tr, ex, [100.0] * 25 + [105.0])
        tr2, _, _ = make(ex, db)
        self.assertEqual(tr2.pos['side'], 'long')
        self.assertEqual(tr2.last_bar_ts, tr.last_bar_ts)

    def test_adopts_orphan_position_with_stop(self):
        tr, ex, db = make()
        ex.net = -0.011
        ex.price = 1462.59
        tr.last_info = {'atr': 10.0}
        tr._sync_at = 0
        with patch('bot.trend_mode.log'):
            tr._reconcile(1460.0)
        self.assertEqual(tr.pos['side'], 'short')
        self.assertAlmostEqual(tr.pos['stop'], 1482.59, places=2)

    def test_no_open_when_not_allowed(self):
        tr, ex, db = make()
        ex.candles = bars([100.0] * 25 + [105.0])
        now = ex.candles[-1][0] + H + 60 * 1000
        with patch('bot.trend_mode.log'):
            tr.step(105.0, 25.0, allow_open=False, now_ms=now)
        self.assertIsNone(tr.pos)


class TestBotGlue(unittest.TestCase):

    def test_grid_mode_disables_trend(self):
        from run_bot import TradingBot
        bot = TradingBot.__new__(TradingBot)
        with patch('run_bot.Config') as C:
            C.TRADING_STRATEGY = 'grid'
            self.assertIsNone(bot._get_trend())

    def test_notional_capped_by_equity(self):
        from run_bot import TradingBot
        bot = TradingBot.__new__(TradingBot)

        class GE:
            order_amount = 8.5
        bot.grid_engine = GE()
        with patch('run_bot.Config') as C:
            C.TREND_NOTIONAL_USDT = 0
            C.LEVERAGE = 3
            C.MAX_LEVERAGE = 3
            C.TREND_MAX_EXPOSURE = 1.5
            self.assertAlmostEqual(bot._trend_notional(1460, {'equity': 20.9}), 25.5)
            self.assertAlmostEqual(bot._trend_notional(1460, {'equity': 10}), 15.0)


if __name__ == '__main__':
    unittest.main()


class TestBnbFee(unittest.TestCase):

    def _fx(self, get_resp=None, get_exc=None, bnb=0.004):
        from unittest.mock import MagicMock
        from bot.futures import FuturesExchange
        fx = FuturesExchange.__new__(FuturesExchange)
        fx.watch_mode = False
        fx.symbol = 'ETH/USDT:USDT'
        ex = MagicMock()
        if get_exc:
            ex.fapiPrivateGetFeeBurn.side_effect = get_exc
        else:
            ex.fapiPrivateGetFeeBurn.return_value = get_resp
        ex.fapiPrivatePostFeeBurn.return_value = {'code': 200, 'msg': 'success'}
        ex.fetch_balance.return_value = {'total': {'USDT': 20.9, 'BNB': bnb}}
        ex.fetch_ticker.return_value = {'last': 650.0}
        fx.exchange = ex
        return fx, ex

    def test_enables_when_off(self):
        fx, ex = self._fx({'feeBurn': False})
        st = fx.ensure_bnb_fee_burn()
        ex.fapiPrivatePostFeeBurn.assert_called_once_with({'feeBurn': 'true'})
        self.assertTrue(st['fee_burn'])
        self.assertTrue(st['changed'])
        self.assertAlmostEqual(st['bnb'], 0.004)
        self.assertAlmostEqual(st['bnb_usdt'], 2.6)

    def test_no_change_when_already_on(self):
        fx, ex = self._fx({'feeBurn': True})
        st = fx.ensure_bnb_fee_burn()
        ex.fapiPrivatePostFeeBurn.assert_not_called()
        self.assertTrue(st['fee_burn'])
        self.assertFalse(st['changed'])

    def test_error_does_not_raise(self):
        fx, ex = self._fx(get_exc=RuntimeError('binance -2015 izin yok'))
        st = fx.ensure_bnb_fee_burn()
        self.assertIn('-2015', st['error'])
        ex.fapiPrivatePostFeeBurn.assert_not_called()

    def test_taker_rate_discount_only_with_bnb(self):
        from run_bot import TradingBot
        with patch('run_bot.Config') as C:
            C.FUTURES_TAKER_FEE = 0.0005
            self.assertAlmostEqual(TradingBot._taker_fee_rate({'fee_burn': True, 'bnb': 0.004}), 0.00045)
            self.assertAlmostEqual(TradingBot._taker_fee_rate({'fee_burn': True, 'bnb': 0}), 0.0005)
            self.assertAlmostEqual(TradingBot._taker_fee_rate(None), 0.0005)
