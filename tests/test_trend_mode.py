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
        self.candles15 = []
        self.net = 0.0
        self.orders = []
        self.stop = None
        self.price = 100.0

    def get_ohlcv(self, symbol, tf, limit):
        if tf == '15m':
            return self.candles15[-limit:]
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

    def test_get_trend_passes_trail_and_breakeven(self):
        from run_bot import TradingBot
        bot = TradingBot.__new__(TradingBot)
        bot._is_live_futures = lambda: True
        bot.trading_symbol = 'ETH/USDT:USDT'
        bot.futures = FakeEx()
        bot.db = FakeDB()
        with patch('run_bot.Config') as C, patch('run_bot.log'):
            C.TRADING_STRATEGY = 'trend'
            C.TREND_CHANNEL_BARS, C.TREND_ATR_MULT, C.TREND_ATR_PERIOD, C.TREND_TIMEFRAME = 20, 2.5, 14, '1h'
            C.TREND_MAX_DRAWDOWN_PCT, C.TREND_DAILY_LOSS_PCT, C.TREND_DD_PAUSE_HOURS = 35, 10, 24
            C.TREND_TRAIL_MINUTES, C.TREND_BREAKEVEN_ATR = 15, 2.0
            C.TREND_LOCK_PCT, C.TREND_LOCK_AFTER_ATR = 0.5, 2.25
            C.TREND_TAKE_PROFIT_PCT = 8.0
            C.FUTURES_TAKER_FEE = 0.0005
            tr = bot._get_trend()
        self.assertEqual(tr.k, 2.5)
        self.assertEqual(tr.trail_ms, 15 * 60000)
        self.assertEqual(tr.be_atr, 2.0)
        self.assertEqual(tr.lock_pct, 0.5)
        self.assertEqual(tr.lock_after, 2.25)
        self.assertAlmostEqual(tr.tp, 0.08)

    def test_config_defaults(self):
        from config import Config
        self.assertEqual(Config.TREND_ATR_MULT, 2.5)
        self.assertEqual(Config.TREND_TRAIL_MINUTES, 15)
        self.assertEqual(Config.TREND_BREAKEVEN_ATR, 2.0)
        self.assertEqual(Config.TREND_LOCK_PCT, 0.5)
        self.assertEqual(Config.TREND_LOCK_AFTER_ATR, 2.25)
        self.assertEqual(Config.TREND_DAILY_LOSS_PCT, 0.0)          # gunluk durdurma kapali
        self.assertEqual(Config.TREND_TAKE_PROFIT_PCT, 8.0)
        self.assertEqual(Config.TREND_MAX_DRAWDOWN_PCT, 35.0)       # buyuk dusus korumasi acik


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


class TestTrendRiskAndSizing(unittest.TestCase):

    def test_notional_follows_balance(self):
        from run_bot import TradingBot
        bot = TradingBot.__new__(TradingBot)
        with patch('run_bot.Config') as C:
            C.TREND_NOTIONAL_USDT = 0
            C.TREND_EXPOSURE = 1.2
            self.assertAlmostEqual(bot._trend_notional(1460, {'equity': 21.14}), 25.368)
            self.assertAlmostEqual(bot._trend_notional(1460, {'equity': 100}), 120.0)
            C.TREND_EXPOSURE = 5.0
            self.assertAlmostEqual(bot._trend_notional(1460, {'equity': 21.14}), 105.7)

    def test_leverage_raised_only_when_needed(self):
        from unittest.mock import MagicMock
        from run_bot import TradingBot
        bot = TradingBot.__new__(TradingBot)
        bot.futures = MagicMock()
        bot.futures.leverage = 3

        def setlev(n, cap=None):
            bot.futures.leverage = min(n, cap or 3)
            return True
        bot.futures.set_leverage.side_effect = setlev
        with patch('run_bot.Config') as C, patch('run_bot.log'):
            C.TREND_MAX_LEVERAGE = 10
            self.assertEqual(bot._ensure_trend_leverage(25.4, 21.14), 3)      # 1.2x: 3x yeter
            bot.futures.set_leverage.assert_not_called()
            self.assertEqual(bot._ensure_trend_leverage(105.7, 21.14), 6)     # 5x: 6x gerekir
            bot.futures.set_leverage.assert_called_once_with(6, cap=10)

    def test_daily_loss_blocks_new_positions(self):
        tr, ex, db = make()
        with patch('bot.trend_mode.log'):
            tr._add_pnl(-2.5)
            self.assertIn('gunluk', tr.block_reason(21.0))
            tr2, _, _ = make(ex, db)
            tr2.day_pnl = -0.5
            tr2.pnl_total = tr2.pnl_peak = 0
            self.assertIsNone(tr2.block_reason(21.0))

    def test_drawdown_pause_then_resume(self):
        tr, ex, db = make()
        tr.max_dd_pct = 35.0
        tr.daily_loss_pct = 0
        with patch('bot.trend_mode.log'):
            tr._add_pnl(+1.0)
            tr._add_pnl(-9.0)            # zirve +1, simdi -8 -> dusus 9$ / (14+9) = %39
            self.assertIn('dusus', tr.block_reason(14.0))
            self.assertGreater(tr.dd_block_until, 0)
            tr.dd_block_until = 1.0      # mola bitti
            self.assertIsNone(tr.block_reason(14.0))
            self.assertEqual(tr.pnl_peak, tr.pnl_total)

    def test_wallet_transfer_is_not_drawdown(self):
        tr, ex, db = make()
        tr.max_dd_pct = 35.0
        with patch('bot.trend_mode.log'):
            tr._add_pnl(+0.5)
            # bakiye 21 -> 6 (cuzdandan para cekildi) ama islem zarari yok
            self.assertIsNone(tr.block_reason(6.0))

    def test_close_updates_pnl_and_persists(self):
        tr, ex, db = make()
        TestTrader()._run(tr, ex, [100.0] * 25 + [105.0])
        with patch('bot.trend_mode.log'):
            tr._close(104.0, 'TREND_STOP')
        self.assertLess(tr.pnl_total, 0)
        self.assertAlmostEqual(db.ms['trend_position']['pnl_total'], round(tr.pnl_total, 6))


class TestPanelExposure(unittest.TestCase):

    def test_reads_panel_setting(self):
        import json
        import tempfile
        from run_bot import TradingBot
        bot = TradingBot.__new__(TradingBot)
        d = tempfile.mkdtemp()
        env = {'BOT_STATE_FILE': os.path.join(d, 'bot_state.json')}
        with patch.dict(os.environ, env), patch('run_bot.Config') as C, patch('run_bot.log'):
            C.TREND_EXPOSURE = 1.2
            self.assertEqual(bot._trend_exposure(), 1.2)            # dosya yok
            with open(os.path.join(d, 'trend_settings.json'), 'w') as f:
                json.dump({'exposure': 5}, f)
            self.assertEqual(bot._trend_exposure(), 5.0)
            C.TREND_NOTIONAL_USDT = 0
            self.assertAlmostEqual(bot._trend_notional(1460, {'equity': 21.14}), 105.7)
            p = os.path.join(d, 'trend_settings.json')
            with open(p, 'w') as f:
                json.dump({'exposure': 9}, f)                       # gecersiz
            os.utime(p, (1, 1))
            self.assertEqual(bot._trend_exposure(), 1.2)


class TestLiquidationCover(unittest.TestCase):
    """Trend stopu likidasyondan once tetikleniyorsa grid'in likidasyon korumasi devreye girmez."""

    def _bot(self, pos):
        from run_bot import TradingBot
        bot = TradingBot.__new__(TradingBot)
        tr = type('T', (), {})()
        tr.pos = pos
        bot._get_trend = lambda: tr
        return bot

    @staticmethod
    def _risk(side, liq):
        return {'safe': False, 'action': 'close_position',
                'liquidation': {'side': side, 'liquidation_price': liq, 'distance_pct': 16.2}}

    def test_long_stop_above_liquidation_covers(self):
        bot = self._bot({'side': 'long', 'stop': 1482.57})
        self.assertAlmostEqual(bot._trend_stop_covers(self._risk('long', 1274.89)), 1482.57)

    def test_short_stop_below_liquidation_covers(self):
        bot = self._bot({'side': 'short', 'stop': 1540.0})
        self.assertAlmostEqual(bot._trend_stop_covers(self._risk('short', 1770.0)), 1540.0)

    def test_stop_beyond_liquidation_does_not_cover(self):
        bot = self._bot({'side': 'long', 'stop': 1280.0})           # likidasyona %2'den yakin
        self.assertEqual(bot._trend_stop_covers(self._risk('long', 1274.89)), 0.0)

    def test_no_trend_position_or_side_mismatch(self):
        self.assertEqual(self._bot(None)._trend_stop_covers(self._risk('long', 1274.89)), 0.0)
        bot = self._bot({'side': 'short', 'stop': 1540.0})
        self.assertEqual(bot._trend_stop_covers(self._risk('long', 1274.89)), 0.0)
        from run_bot import TradingBot
        grid_bot = TradingBot.__new__(TradingBot)
        grid_bot._get_trend = lambda: None
        self.assertEqual(grid_bot._trend_stop_covers(self._risk('long', 1274.89)), 0.0)


class TestLeverageFromPosition(unittest.TestCase):
    """Acik isolated pozisyonda kaldirac dusurulemezse gercek kaldirac pozisyondan okunur."""

    def test_reads_leverage_from_open_position(self):
        from bot.futures import FuturesExchange
        fe = FuturesExchange.__new__(FuturesExchange)
        fe.leverage = 3
        fe.get_positions = lambda: [{'side': 'long', 'leverage': 6}]
        self.assertEqual(fe._sync_leverage_from_position(), 6)
        self.assertEqual(fe.leverage, 6)

    def test_no_position_keeps_value(self):
        from bot.futures import FuturesExchange
        fe = FuturesExchange.__new__(FuturesExchange)
        fe.leverage = 3
        fe.get_positions = lambda: []
        self.assertEqual(fe._sync_leverage_from_position(), 0)
        self.assertEqual(fe.leverage, 3)


class TestIntrabarTrailAndBreakeven(unittest.TestCase):
    """Stop 15 dk'da bir (2.5 ATR) yukari cekilir; 2 ATR karda stop basabasa gelir."""
    M15 = 15 * 60 * 1000

    def _trader(self, **kw):
        ex, db = FakeEx(), FakeDB()
        tr = TrendTrader(ex, 'ETH/USDT:USDT', db=db, channel=20, atr_mult=2.5, fee_rate=0.0005, **kw)
        tr._sync_at = 1e18
        tr._stop_at = 1e18
        return tr, ex, db

    def _open(self, tr, ex, last=105.0):
        ex.candles = bars([100.0] * 25 + [last])
        now = ex.candles[-1][0] + H + 60 * 1000
        with patch('bot.trend_mode.log'):
            tr.step(last, 25.0, now_ms=now)
        tr.pos['opened_ts'] = now          # test saati (mumlar 1970'ten basliyor)
        return now

    def test_stop_moves_every_15_minutes_only_up(self):
        tr, ex, db = self._trader(trail_minutes=15)
        now = self._open(tr, ex)
        s0, atr = tr.pos['stop'], tr.last_info['atr']
        hour = now - now % H
        ex.candles15 = [[hour, 105, 108.5, 104.5, 108.0, 1], [hour + self.M15, 108, 108, 108, 108, 0]]
        with patch('bot.trend_mode.log'):
            tr.step(108.0, 25.0, now_ms=hour + self.M15 + 5000)
        s1 = tr.pos['stop']
        self.assertAlmostEqual(s1, round(108.0 - 2.5 * atr, 4), places=4)
        self.assertGreater(s1, s0)
        self.assertEqual(ex.stop, ('sell', s1))                 # borsadaki stop guncellendi
        # daha dusuk kapanis (ama stopun ustunde): stop inmez
        ex.candles15 = [[hour + self.M15, 108, 108, 106, 106.0, 1], [hour + 2 * self.M15, 106, 106, 106, 106, 0]]
        with patch('bot.trend_mode.log'):
            tr.step(106.0, 25.0, now_ms=hour + 2 * self.M15 + 5000)
        self.assertIsNotNone(tr.pos)
        self.assertEqual(tr.pos['stop'], s1)

    def test_top_of_hour_left_to_hourly_close(self):
        tr, ex, db = self._trader(trail_minutes=15)
        now = self._open(tr, ex)
        hour = now - now % H
        ex.candles15 = [[hour + 3 * self.M15, 200, 200, 200, 200.0, 1]]
        s0 = tr.pos['stop']
        with patch('bot.trend_mode.log'):
            tr.step(150.0, 25.0, now_ms=hour + H + 5000)
        self.assertEqual(tr.pos['stop'], s0)

    def test_hourly_only_when_disabled(self):
        tr, ex, db = self._trader()                              # trail_minutes varsayilan 60
        now = self._open(tr, ex)
        hour = now - now % H
        ex.candles15 = [[hour, 105, 120, 105, 120.0, 1]]
        s0 = tr.pos['stop']
        with patch('bot.trend_mode.log'):
            tr.step(120.0, 25.0, now_ms=hour + self.M15 + 5000)
        self.assertEqual(tr.pos['stop'], s0)

    def test_breakeven_moves_stop_to_entry_plus_fees(self):
        tr, ex, db = self._trader(breakeven_atr=2.0)
        self._open(tr, ex)
        entry, atr0, s0 = tr.pos['entry'], tr.pos['atr0'], tr.pos['stop']
        with patch('bot.trend_mode.log'):
            tr._check_breakeven(entry + 2.0 * atr0 - 0.01)
        self.assertEqual(tr.pos['stop'], s0)
        self.assertFalse(tr.pos['be'])
        with patch('bot.trend_mode.log'):
            tr._check_breakeven(entry + 2.0 * atr0 + 0.01)
        self.assertTrue(tr.pos['be'])
        self.assertAlmostEqual(tr.pos['stop'], round(entry * (1 + 2 * (0.0005 + 0.0002)), 4))
        self.assertGreater(tr.pos['stop'], entry)

    def test_breakeven_short_never_loosens_stop(self):
        tr, ex, db = self._trader(breakeven_atr=2.0)
        self._open(tr, ex, last=95.0)
        self.assertEqual(tr.pos['side'], 'short')
        entry, atr0 = tr.pos['entry'], tr.pos['atr0']
        tr.pos['stop'] = round(entry * 0.99, 4)                  # stop zaten basabastan iyi
        with patch('bot.trend_mode.log'):
            tr._check_breakeven(entry - 2.0 * atr0 - 0.01)
        self.assertTrue(tr.pos['be'])
        self.assertEqual(tr.pos['stop'], round(entry * 0.99, 4))

    def test_breakeven_off_by_default(self):
        tr, ex, db = self._trader()
        self._open(tr, ex)
        s0 = tr.pos['stop']
        with patch('bot.trend_mode.log'):
            tr._check_breakeven(1e9)
        self.assertEqual(tr.pos['stop'], s0)
        self.assertFalse(tr.pos['be'])

    def test_old_position_without_atr0_uses_current_atr(self):
        tr, ex, db = self._trader(breakeven_atr=2.0)
        self._open(tr, ex)
        tr.pos.pop('atr0')                                        # eski surumden kalan kayit
        tr.pos.pop('be')
        atr = tr.last_info['atr']
        with patch('bot.trend_mode.log'):
            tr._check_breakeven(tr.pos['entry'] + 2.0 * atr + 0.01)
        self.assertTrue(tr.pos['be'])
        self.assertGreater(tr.pos['stop'], tr.pos['entry'])

    def test_entry_synced_once_from_exchange(self):
        tr, ex, db = self._trader()
        self._open(tr, ex)
        ex.price = 104.6                                          # borsadaki gercek ortalama giris
        tr._sync_at = 0
        with patch('bot.trend_mode.log'):
            tr._reconcile(105.0)
        self.assertAlmostEqual(tr.pos['entry'], 104.6)
        self.assertTrue(tr.pos['entry_synced'])
        self.assertEqual(db.ms['trend_position']['pos']['entry'], 104.6)

    def test_status_reports_new_settings(self):
        tr, ex, db = self._trader(trail_minutes=15, breakeven_atr=2.0)
        self._open(tr, ex)
        st = tr.status(105.0)
        self.assertEqual(st['trail_minutes'], 15)
        self.assertEqual(st['breakeven_atr'], 2.0)
        self.assertAlmostEqual(st['position']['be_trigger'], round(tr.pos['entry'] + 2.0 * tr.pos['atr0'], 2))


class TestProfitLock(unittest.TestCase):
    """Kar 2 ATR'yi gecince stop en az giris + %50 x kar (giris ile fiyatin ortasi)."""
    M15 = 15 * 60 * 1000

    def _trader(self, **kw):
        ex, db = FakeEx(), FakeDB()
        kw.setdefault('trail_minutes', 15)
        tr = TrendTrader(ex, 'ETH/USDT:USDT', db=db, channel=20, atr_mult=2.5, fee_rate=0.0005, **kw)
        tr._sync_at = 1e18
        tr._stop_at = 1e18
        return tr, ex, db

    def _open(self, tr, ex, last=105.0):
        ex.candles = bars([100.0] * 25 + [last])
        now = ex.candles[-1][0] + H + 60 * 1000
        with patch('bot.trend_mode.log'):
            tr.step(last, 25.0, now_ms=now)
        tr.pos['opened_ts'] = now
        return now

    def _step15(self, tr, ex, slot, close, price=None):
        ex.candles15 = [[slot - self.M15, close, close, close, close, 1], [slot, close, close, close, close, 0]]
        with patch('bot.trend_mode.log'):
            tr.step(price if price is not None else close, 25.0, now_ms=slot + 5000)

    def test_lock_moves_stop_to_midpoint_after_2_atr(self):
        tr, ex, db = self._trader(lock_pct=0.5, lock_after_atr=2.0)
        now = self._open(tr, ex)
        entry, a0 = tr.pos['entry'], tr.pos['atr0']
        hour = now - now % H
        close = entry + 3.0 * a0                                 # kar 3 ATR
        self._step15(tr, ex, hour + self.M15, close)
        self.assertAlmostEqual(tr.pos['stop'], round(entry + 0.5 * (close - entry), 4), places=4)
        self.assertTrue(tr.pos['lock_on'])
        self.assertEqual(ex.stop, ('sell', tr.pos['stop']))       # borsadaki stop da tasindi

    def test_no_lock_below_threshold(self):
        tr, ex, db = self._trader(lock_pct=0.5, lock_after_atr=2.0)
        now = self._open(tr, ex)
        entry, a0, atr = tr.pos['entry'], tr.pos['atr0'], tr.last_info['atr']
        hour = now - now % H
        close = entry + 1.9 * a0                                 # kar 2 ATR'nin altinda
        self._step15(tr, ex, hour + self.M15, close)
        self.assertAlmostEqual(tr.pos['stop'], round(max(entry - 2.5 * a0, close - 2.5 * atr), 4), places=4)
        self.assertFalse(tr.pos.get('lock_on', False))

    def test_lock_applies_at_top_of_hour_and_right_after_restart(self):
        tr, ex, db = self._trader(lock_pct=0.5, lock_after_atr=2.0)
        now = self._open(tr, ex)
        entry, a0 = tr.pos['entry'], tr.pos['atr0']
        hour = now - now % H
        close = entry + 2.5 * a0
        # yeni surec: saat basindan 1 dk sonra, son kapanan 15dk mumu (saatin son ceyregi)
        slot = hour + H
        ex.candles15 = [[slot - self.M15, close, close, close, close, 1], [slot, close, close, close, close, 0]]
        with patch('bot.trend_mode.log'):
            tr.step(close, 25.0, now_ms=slot + 60 * 1000)
        self.assertAlmostEqual(tr.pos['stop'], round(entry + 0.5 * (close - entry), 4), places=4)

    def test_lock_never_loosens_and_works_for_short(self):
        tr, ex, db = self._trader(lock_pct=0.5, lock_after_atr=2.0)
        now = self._open(tr, ex, last=95.0)
        self.assertEqual(tr.pos['side'], 'short')
        entry, a0 = tr.pos['entry'], tr.pos['atr0']
        hour = now - now % H
        close = entry - 4.0 * a0
        self._step15(tr, ex, hour + self.M15, close)
        s1 = tr.pos['stop']
        self.assertAlmostEqual(s1, round(entry - 0.5 * (entry - close), 4), places=4)
        self.assertLess(s1, entry)
        # fiyat geri geldi (kar azaldi ama hala 2 ATR ustunde): stop geri gitmez
        close2 = entry - 2.2 * a0
        self._step15(tr, ex, hour + 2 * self.M15, close2)
        self.assertEqual(tr.pos['stop'], s1)

    def test_lock_off_by_default(self):
        tr, ex, db = self._trader()
        now = self._open(tr, ex)
        entry, a0, atr = tr.pos['entry'], tr.pos['atr0'], tr.last_info['atr']
        hour = now - now % H
        close = entry + 3.0 * a0
        self._step15(tr, ex, hour + self.M15, close)
        self.assertAlmostEqual(tr.pos['stop'], round(close - 2.5 * atr, 4), places=4)
        self.assertNotIn('lock_on', tr.pos)

    def test_lock_on_hourly_close_when_intrabar_off(self):
        tr, ex, db = self._trader(trail_minutes=60, lock_pct=0.5, lock_after_atr=2.0)
        self._open(tr, ex)
        entry, a0 = tr.pos['entry'], tr.pos['atr0']
        close = entry + 3.0 * a0
        ex.candles = ex.candles + bars([close], start=ex.candles[-1][0] + H)
        tr._candles_at = 0                                       # 60 sn mum onbellegini atla
        with patch('bot.trend_mode.log'):
            tr.step(close, 25.0, now_ms=ex.candles[-1][0] + H + 5000)
        self.assertGreaterEqual(tr.pos['stop'], round(entry + 0.5 * (close - entry), 4) - 1e-6)
        self.assertTrue(tr.pos['lock_on'])

    def test_status_reports_lock(self):
        tr, ex, db = self._trader(lock_pct=0.5, lock_after_atr=2.0)
        self._open(tr, ex)
        st = tr.status(105.0)
        self.assertEqual(st['lock_pct'], 0.5)
        self.assertEqual(st['lock_after_atr'], 2.0)
        self.assertEqual(st['limits'], {'daily_loss_pct': 10.0, 'max_dd_pct': 35.0})
        p = st['position']
        self.assertAlmostEqual(p['lock_trigger'], round(p['entry'] + 2.0 * p['atr0'], 2))


class TestTakeProfit(unittest.TestCase):
    """Fiyat girisin %8 karina gelince pozisyon kapanir."""

    def _trader(self, **kw):
        ex, db = FakeEx(), FakeDB()
        tr = TrendTrader(ex, 'ETH/USDT:USDT', db=db, channel=20, atr_mult=2.5, fee_rate=0.0005, **kw)
        tr._sync_at = 1e18
        tr._stop_at = 1e18
        return tr, ex, db

    def _open(self, tr, ex, last=105.0):
        ex.candles = bars([100.0] * 25 + [last])
        now = ex.candles[-1][0] + H + 60 * 1000
        with patch('bot.trend_mode.log'):
            tr.step(last, 25.0, now_ms=now)
        return now

    def test_long_closes_at_target(self):
        tr, ex, db = self._trader(take_profit_pct=8.0)
        now = self._open(tr, ex)
        entry = tr.pos['entry']
        with patch('bot.trend_mode.log'):
            tr.step(entry * 1.079, 25.0, now_ms=now + 1000)
        self.assertIsNotNone(tr.pos)                             # hedefin hemen altinda: acik
        with patch('bot.trend_mode.log'):
            tr.step(entry * 1.08, 25.0, now_ms=now + 2000)
        self.assertIsNone(tr.pos)
        self.assertEqual(ex.net, 0.0)
        self.assertEqual(db.trades[-1]['reason'], 'TREND_TP')
        self.assertGreater(db.trades[-1]['profit'], 0)

    def test_short_closes_at_target(self):
        tr, ex, db = self._trader(take_profit_pct=8.0)
        now = self._open(tr, ex, last=95.0)
        self.assertEqual(tr.pos['side'], 'short')
        entry = tr.pos['entry']
        with patch('bot.trend_mode.log'):
            tr.step(entry * 0.92, 25.0, now_ms=now + 1000)
        self.assertIsNone(tr.pos)
        self.assertEqual(db.trades[-1]['reason'], 'TREND_TP')

    def test_off_by_default(self):
        tr, ex, db = self._trader()
        now = self._open(tr, ex)
        with patch('bot.trend_mode.log'):
            tr.step(tr.pos['entry'] * 1.5, 25.0, now_ms=now + 1000)
        self.assertIsNotNone(tr.pos)

    def test_status_reports_target(self):
        tr, ex, db = self._trader(take_profit_pct=8.0)
        self._open(tr, ex)
        st = tr.status(105.0)
        self.assertEqual(st['take_profit_pct'], 8.0)
        self.assertAlmostEqual(st['position']['tp_price'], round(tr.pos['entry'] * 1.08, 2))


if __name__ == '__main__':
    unittest.main()
