# -*- coding: utf-8 -*-
"""
run_bot.py grid acilis/kapanis ENTEGRASYON testleri.

Gercek bot nesnesi kurulur (ag baglanti kurulmadan) ve
_execute_grid_close / _execute_grid_open davranislari dogrulanir.
"""
import os
import sys
import types
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, 'app'))
sys.path.insert(0, _ROOT)


def _stub_modules():
    """run_bot.py'nin agir bagimliliklarini test icin sahte modullerle degistir"""
    import config as config_mod

    if not hasattr(config_mod.Config, 'ORDER_AMOUNT'):
        return
    # Testlerde kullanilacak sabitler
    config_mod.Config.ORDER_AMOUNT = 5.0
    config_mod.Config.EXCHANGE_FEE_RATE = 0.001
    config_mod.Config.MAX_POSITION = 0.0002
    config_mod.Config.MAX_GRID_POSITIONS = 2
    config_mod.Config.MAX_DAILY_TRADES = 4
    config_mod.Config.DAILY_LOSS_LIMIT = 2
    config_mod.Config.MAX_CONSECUTIVE_LOSSES = 2
    config_mod.Config.GRID_MIN_PROFIT_PCT = 0.08
    config_mod.Config.TRAILING_ENABLED = True
    config_mod.Config.TRAILING_STOP_PCT = 1.0
    config_mod.Config.TRAILING_ACTIVATION_PCT = 0.3
    config_mod.Config.MULTI_TP_ENABLED = False
    config_mod.Config.PARTIAL_CLOSE_ENABLED = False
    config_mod.Config.DYNAMIC_GRID = True
    config_mod.Config.GRID_LEVELS = 5
    config_mod.Config.SLIPPAGE_ENABLED = False
    config_mod.Config.ORDERBOOK_ENABLED = False
    config_mod.Config.FUNDING_ENABLED = False
    config_mod.Config.KELLY_ENABLED = False
    config_mod.Config.WATCH_MODE = False
    config_mod.Config.USE_TREND_FILTER = False
    config_mod.Config.MIN_CONFIDENCE = 0


class FakeExchange(object):

    def __init__(self, order=None, balance=100.0, btc=0.0):
        self.order = order
        self.balance = balance
        self.btc = btc
        self.calls = []
        self.permission_error = None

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

    def get_ticker(self, symbol=None):
        return {'last': 44080.0, 'bid': 44079.0, 'ask': 44081.0}

    def get_stats(self):
        return {'balance': {'free': self.balance, 'used': 0, 'total': self.balance},
                'btc': self.btc, 'price': 44080.0, 'initial': self.balance,
                'profit': 0, 'profit_pct': 0, 'total_trades': 0,
                'win_rate': 0, 'daily_pnl': 0}


class FakeLevel(object):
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


class TestExecuteGridClose(unittest.TestCase):

    def setUp(self):
        _stub_modules()
        import run_bot
        self.run_bot = run_bot

        self.bot = run_bot.TradingBot.__new__(run_bot.TradingBot)
        self.bot.mode = 'live'
        self.bot.watch_mode = False
        self.bot.futures = None
        self.bot.exchange = FakeExchange()
        self.bot.grid_engine = run_bot.GridEngine()
        self.bot.grid_engine.spot_mode = True
        self.bot.risk = run_bot.RiskManager()
        self.bot.trading_symbol = 'BTC/USDT'
        self.bot.db = None
        self.bot._grid_slots = 1
        self.bot._level_cooldown = {}

        self.level = FakeLevel(2, 43958.44)
        self.bot.grid_engine.levels = [self.level]
        self.level.position = {
            'price': 43958.44, 'amount': 0.00036, 'time': '13:50:11',
            'pnl_pct': 0.0, 'trailing_stop': None, 'trail_activated': False,
        }

        # Gerekli yardimci nitelikler
        self.bot.position_mgr = types.SimpleNamespace(
            on_position_close=lambda i: None, get_status=lambda: {})
        self.bot.audit = types.SimpleNamespace(
            log_order_close=lambda *a, **k: None,
            log_order_open=lambda *a, **k: None,
            log_error=lambda *a, **k: None,
            get_status=lambda: {})
        self.bot.prom = types.SimpleNamespace(
            inc=lambda *a, **k: None,
            inc_labeled=lambda *a, **k: None,
            get_status=lambda: {})
        self.bot.fifo = types.SimpleNamespace(
            add=lambda *a, **k: None, add_short=lambda *a, **k: None,
            get_status=lambda: {})
        self.bot.kelly = types.SimpleNamespace(get_status=lambda: {})
        self.bot.metrics = types.SimpleNamespace(record_trade=lambda *a: None,
                                                get_status=lambda: {})
        self.bot._learn = lambda *a, **k: None
        self.bot._record_metrics = lambda *a, **k: None
        self.bot._log_event = lambda *a, **k: None

    # ------------------------------------------------------------------
    # EN KRITIK: emir amount=0 OLMAMALI
    # ------------------------------------------------------------------
    def test_close_sends_real_amount(self):
        """Kapanis emri GERCEK miktarla gonderilmeli (0 degil!)"""
        self.bot.exchange.order = {
            'status': 'filled', 'price': 44080.0, 'average': 44080.0,
            'amount': 0.00036, 'filled': 0.00036, 'id': 1,
        }
        self.bot._execute_grid_close(self.level, 44080.0)

        self.assertEqual(len(self.bot.exchange.calls), 1, "emir gonderilmedi")
        call = self.bot.exchange.calls[0]
        self.assertEqual(call['side'], 'sell')
        self.assertGreater(call['amount'], 0,
                           "emir amount=0 ile gonderildi - pozisyon kapanamaz!")
        self.assertAlmostEqual(call['amount'], 0.00036, places=8)

    def test_close_clears_position_on_success(self):
        self.bot.exchange.order = {
            'status': 'filled', 'price': 44080.0, 'average': 44080.0,
            'amount': 0.00036, 'filled': 0.00036, 'id': 1,
        }
        self.bot._execute_grid_close(self.level, 44080.0)
        self.assertIsNone(self.level.position,
                          "basarili kapanista pozisyon kapanmadi")

    # ------------------------------------------------------------------
    # Emir basarisiz: pozisyon ACIK kalmali
    # ------------------------------------------------------------------
    def test_close_failure_keeps_position_open(self):
        """Emir basarisiz olursa pozisyon ACIK kalmali (BTC borsada)"""
        self.bot.exchange.order = None  # emir gonderilemedi
        self.bot._execute_grid_close(self.level, 44080.0)
        self.assertIsNotNone(self.level.position,
                             "basarisiz kapanista pozisyon kapandi - BTC kaybolur!")

    def test_close_pending_order_keeps_position_open(self):
        """Limit emir bekliyorsa pozisyon kapanmamali"""
        self.bot.exchange.order = {
            'status': 'open', 'price': 44080.0, 'amount': 0.00036,
            'filled': 0, 'id': 2,
        }
        self.bot._execute_grid_close(self.level, 44080.0)
        self.assertIsNotNone(self.level.position,
                             "pending emirde pozisyon kapandi")

    # ------------------------------------------------------------------
    # order['price'] None
    # ------------------------------------------------------------------
    def test_close_with_none_price_does_not_crash(self):
        """order['price'] None ise crash olmamali"""
        self.bot.exchange.order = {
            'status': 'filled', 'price': None, 'average': 44080.0,
            'amount': 0.00036, 'filled': 0.00036, 'id': 3,
        }
        try:
            self.bot._execute_grid_close(self.level, 44080.0)
        except Exception as e:
            self.fail("order['price'] None ile crash: {0}".format(e))
        self.assertIsNone(self.level.position)


class TestOpenSafety(unittest.TestCase):

    def setUp(self):
        _stub_modules()
        import run_bot
        self.run_bot = run_bot
        self.bot = run_bot.TradingBot.__new__(run_bot.TradingBot)
        self.bot.mode = 'live'
        self.bot.watch_mode = False
        self.bot.futures = None
        self.bot.exchange = FakeExchange(balance=100.0, btc=0.0)
        self.bot.grid_engine = run_bot.GridEngine()
        self.bot.grid_engine.spot_mode = True
        self.bot.grid_engine.order_amount = 5.0
        self.bot.grid_engine.base_order_amount = 5.0
        self.bot.risk = run_bot.RiskManager()
        self.bot.trading_symbol = 'BTC/USDT'
        self.bot.db = None
        self.bot._grid_slots = 1
        self.bot._level_cooldown = {}
        self.level = FakeLevel(2, 43958.44)
        self.bot.grid_engine.levels = [self.level]
        self.bot.position_mgr = types.SimpleNamespace(
            on_position_open=lambda *a, **k: None, get_status=lambda: {})
        self.bot.audit = types.SimpleNamespace(
            log_order_open=lambda *a, **k: None, log_error=lambda *a, **k: None,
            get_status=lambda: {})
        self.bot.prom = types.SimpleNamespace(
            inc=lambda *a, **k: None, inc_labeled=lambda *a, **k: None,
            get_status=lambda: {})
        self.bot.fifo = types.SimpleNamespace(
            add=lambda *a, **k: None, add_short=lambda *a, **k: None,
            get_status=lambda: {})
        self.bot.risk.register_open = lambda: None
        self.bot._log_event = lambda *a, **k: None

    def test_open_none_price_uses_average(self):
        """order['price'] None ise 'average' kullanilmali"""
        self.bot.exchange.order = {
            'status': 'filled', 'price': None, 'average': 43992.85,
            'amount': 0.00012, 'filled': 0.00012, 'id': 4,
        }
        self.bot._execute_grid_open(self.level, 43992.85)
        self.assertIsNotNone(self.level.position, "pozisyon acilmadi")
        self.assertAlmostEqual(self.level.position['price'], 43992.85, places=2)

    def test_open_pending_does_not_open_position(self):
        """Limit emir bekliyorsa pozisyon ACILMAMALI"""
        self.bot.exchange.order = {
            'status': 'open', 'price': 43992.85, 'amount': 0.00012,
            'filled': 0, 'id': 5,
        }
        self.bot._execute_grid_open(self.level, 43992.85)
        self.assertIsNone(self.level.position,
                          "pending emirde pozisyon acildi - cift emir riski!")

    def test_open_none_order_does_not_open_position(self):
        self.bot.exchange.order = None
        self.bot._execute_grid_open(self.level, 43992.85)
        self.assertIsNone(self.level.position)

    def test_open_sets_cooldown(self):
        """Basarisiz acilistan sonra ayni seviyeye tekrar denenmemeli"""
        self.bot.exchange.order = None
        self.bot._execute_grid_open(self.level, 43992.85)
        self.assertTrue(self.bot._level_in_cooldown(2),
                        "cooldown kurulmadi - her dongude tekrar emir gonderilir")


if __name__ == '__main__':
    unittest.main(verbosity=2)
