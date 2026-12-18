"""
REGRESSION: Binance Futures minimum emir gereksinimleri.

BUG (2026-12-18 22:25): Bot 5 USDT margin x 3x kaldirac = 15 USDT
notional (0.000326 BTC) emri gonderiyordu. Binance BTCUSDT Futures
minimum gereksinimleri:
    - min amount  : 0.001 BTC
    - min notional: 50 USDT
Emir "Quantity 0.000326 less than minimum 0.001" ile REDDEDILIYORDU.

Bu test, miktarin Binance minimumuna yukleltilmesini dogrular.
"""
import unittest
from unittest.mock import MagicMock, patch

from bot.futures import FuturesExchange


class TestFuturesMinOrder(unittest.TestCase):
    """Futures emri Binance minimum gereksinimlerine uymali"""

    def _make_exchange(self, min_amount=0.001, min_notional=50.0):
        ex = FuturesExchange.__new__(FuturesExchange)
        ex.symbol = 'BTC/USDT:USDT'
        ex.exchange = MagicMock()
        ex.leverage = 3
        ex.margin_mode = 'isolated'
        ex.watch_mode = False
        ex.exchange.market.return_value = {
            'symbol': 'BTC/USDT:USDT',
            'limits': {
                'amount': {'min': min_amount, 'max': 1000.0},
                'cost': {'min': min_notional, 'max': None},
            },
            'precision': {'amount': 0.001, 'price': 0.1},
        }
        # ccxt precisionMode sayisal: TICK_SIZE=4
        ex.exchange.precisionMode = 4
        # amount_to_precision gercek davranisi taklit etsin:
        # tick 0.001 -> asagi yuvarlama (ccxt 4.2.20 davranisi)
        def _amount_to_precision(symbol, amount):
            try:
                step = 0.001
                return str(round(float(amount) / step) * step)
            except (TypeError, ValueError):
                return str(amount)
        ex.exchange.amount_to_precision = MagicMock(side_effect=_amount_to_precision)
        return ex

    def test_get_min_order_requirements(self):
        ex = self._make_exchange()
        req = ex.get_min_order_requirements()
        self.assertAlmostEqual(req['min_amount'], 0.001, places=6)
        self.assertAlmostEqual(req['min_notional'], 50.0, places=2)

    def test_min_amount_derived_from_precision(self):
        """limits.amount.min yoksa precision'dan turetilmeli"""
        ex = self._make_exchange()
        ex.exchange.market.return_value = {
            'symbol': 'BTC/USDT:USDT',
            'limits': {'cost': {'min': 50.0}},
            'precision': {'amount': 0.001, 'price': 0.1},
        }
        req = ex.get_min_order_requirements()
        self.assertAlmostEqual(req['min_amount'], 0.001, places=6,
                               msg="Min amount precision'dan turetilmeli")

    def test_decimal_places_mode_is_not_step(self):
        """
        KRITIK: ccxt precisionMode DECIMAL_PLACES ise precision=3
        (ondalik basamak sayisi). Bunu ADIM olarak kullanmak devasa
        miktar uretirdi (ceil(x/3)*3). DECIMAL_PLACES modunda sadece
        yuvarlama yapilmalidir.
        """
        ex = self._make_exchange()
        ex.exchange.market.return_value = {
            'symbol': 'BTC/USDT:USDT',
            'limits': {'amount': {'min': 0.001}, 'cost': {'min': 50.0}},
            'precision': {'amount': 3, 'price': 0.1},
        }
        ex.exchange.precisionMode = 'DECIMAL_PLACES'
        new_amount, _ = ex.adjust_amount_to_minimum(0.0012, 45000.0)
        self.assertLess(new_amount, 0.01,
                        "DECIMAL_PLACES modunda miktar ADIM ile buyutulmemeli")

    def test_get_min_order_notional_is_tick_rounded(self):
        """Gercek minimum notional tick'e yuvarlanmis olmali"""
        ex = self._make_exchange()
        # 50 USDT / 45782.9 = 0.001092 -> tick 0.001 -> 0.002 -> 91.57 USDT
        mn = ex.get_min_order_notional(45782.9)
        self.assertAlmostEqual(mn, 91.57, places=1)
        self.assertGreater(mn, 50.0,
                           "Tick yuvarlamasi sonrasi minimum 50'den buyuk olmali")

    def test_amount_below_min_is_raised(self):
        """0.000326 BTC -> en az 0.001 BTC olmali"""
        ex = self._make_exchange()
        new_amount, note = ex.adjust_amount_to_minimum(0.000326, 45782.9)
        self.assertGreaterEqual(new_amount, 0.001,
                                "Miktar Binance minimumunun altinda kalmamali")
        self.assertIn('Miktar Binance minimumuna yuklendi', note)

    def test_min_notional_is_respected(self):
        """0.002 BTC @ 10000 = 20 USDT -> 0.005 BTC olmali"""
        ex = self._make_exchange()
        new_amount, note = ex.adjust_amount_to_minimum(0.002, 10000.0)
        self.assertGreaterEqual(new_amount * 10000.0, 50.0,
                                "Notional en az 50 USDT olmali")

    def test_tick_size_rounding(self):
        """Miktar adim (0.001) kati olmali"""
        ex = self._make_exchange()
        new_amount, _ = ex.adjust_amount_to_minimum(0.0035, 50000.0)
        # 0.0035 -> adim 0.001 -> yukari yuvarla
        self.assertAlmostEqual(new_amount, 0.004, places=6)

    def test_amount_above_min_unchanged(self):
        """Yeterli miktar degistirilmemeli"""
        ex = self._make_exchange()
        new_amount, note = ex.adjust_amount_to_minimum(0.005, 50000.0)
        self.assertAlmostEqual(new_amount, 0.005, places=6)
        self.assertEqual(note, "")

    def test_amount_to_precision_round_down_is_corrected(self):
        """
        KRITIK: ccxt 4.2.20 (sunucudaki surum) TICK_SIZE modunda
        AAsagi yuvarlar: 0.002 -> 0.001 (= 45.76 USDT)
        -> Binance "-4164 notional must be no smaller than 50" ile REDDEDER.
        Duzeltme: ccxt sonucu notional'i korumuyorsa reddedilir,
        kendi tick hesabimiz (0.002) korunur.
        """
        ex = self._make_exchange()
        # ccxt 4.2.20 davranisi: asagi yuvarlar
        ex.exchange.amount_to_precision = MagicMock(return_value='0.001')
        new_amount, _ = ex.adjust_amount_to_minimum(0.001093, 45782.9)
        self.assertGreaterEqual(new_amount * 45782.9, 50.0,
                                "Notional 50 USDT'nin altinda kalmamali")
        self.assertGreaterEqual(new_amount, 0.002,
                                "Tick yukari yuvarlanmali (0.002)")

    def test_amount_to_precision_up_is_accepted(self):
        """ccxt dogru yuvarlarsa (4.5.x) sonucu kabul edilir"""
        ex = self._make_exchange()
        ex.exchange.amount_to_precision = MagicMock(return_value='0.002')
        new_amount, _ = ex.adjust_amount_to_minimum(0.001093, 45782.9)
        self.assertAlmostEqual(new_amount, 0.002, places=6)

    def test_create_order_rounds_amount_up_to_tick(self):
        """
        KRITIK: create_order miktari TICK'e YUKARI yuvarlayip string
        olarak gecirir. Boylece ccxt 4.2.20'nin ASAGI yuvarlamasi
        (0.002 -> 0.001) devreye girmez ve Binance -4164 hatasi olusmaz.
        """
        ex = self._make_exchange()
        sent = {}

        def fake_create(symbol, type_, side, amount, price=None, params=None):
            sent.update(dict(symbol=symbol, type=type_, side=side,
                             amount=amount, price=price))
            return {'id': '1', 'status': 'filled', 'price': price,
                    'amount': amount, 'filled': amount}
        ex.exchange.create_order = fake_create

        with patch('bot.futures.log'):
            ex.create_order('BTC/USDT:USDT', 'sell', 0.000327, 45939.0,
                            'market')

        self.assertIn('amount', sent)
        amt = float(sent['amount'])
        self.assertGreaterEqual(amt * 45939.0, 50.0,
                                "Gonderilen notional 50 USDT'nin altinda olmamali")
        self.assertAlmostEqual(amt, 0.002, places=6)

    def test_create_order_keeps_tick_multiple_amount(self):
        """Zaten tick kati olan miktar degistirilmemeli"""
        ex = self._make_exchange()
        sent = {}

        def fake_create(symbol, type_, side, amount, price=None, params=None):
            sent.update(dict(amount=amount))
            return {'id': '1', 'status': 'filled'}
        ex.exchange.create_order = fake_create

        with patch('bot.futures.log'):
            ex.create_order('BTC/USDT:USDT', 'sell', 0.002, 45939.0,
                            'market')

        self.assertAlmostEqual(float(sent['amount']), 0.002, places=6)

    def test_min_notional_is_respected_after_rounding(self):
        """Yuvarlama sonrasi notional >= min_notional"""
        ex = self._make_exchange()
        for price in (45782.9, 45000.0, 46000.0, 47000.0):
            new_amount, _ = ex.adjust_amount_to_minimum(0.000328, price)
            self.assertGreaterEqual(new_amount * price, 50.0,
                                    "Notional {0} USDT'de eksik".format(price))

    def test_ccxt_4_2_20_round_down_scenario(self):
        """
        TAM CANLI SENARYO: ccxt 4.2.20 sunucusunda asagi yuvarlar.
        Bot 0.000328 BTC gonderiyor -> 0.002 olmali (91.5 USDT).
        """
        ex = self._make_exchange()
        ex.exchange.amount_to_precision = MagicMock(return_value='0.001')
        new_amount, note = ex.adjust_amount_to_minimum(0.000328, 45895.0)
        self.assertAlmostEqual(new_amount, 0.002, places=6,
                               msg="Canli senaryoda 0.002 BTC olmali")
        self.assertGreaterEqual(new_amount * 45895.0, 50.0)

    def test_market_lookup_failure_is_safe(self):
        """Market bilgisi alinamazsa hata firlatmamali"""
        ex = self._make_exchange()
        ex.exchange.market.side_effect = Exception('network')
        req = ex.get_min_order_requirements()
        self.assertEqual(req['min_amount'], 0.0)
        new_amount, _ = ex.adjust_amount_to_minimum(0.0003, 45000.0)
        self.assertGreater(new_amount, 0)

    def test_grid_open_uses_adjusted_amount(self):
        """_execute_grid_open minimuma yukleltilmis miktari kullanmali"""
        import sys
        sys.path.insert(0, 'app')
        from run_bot import TradingBot

        bot = TradingBot.__new__(TradingBot)
        bot.mode = 'live'
        bot.watch_mode = False
        bot.cycle_count = 0
        bot._level_cooldown = {}
        bot.futures = self._make_exchange()
        bot.trading_symbol = 'BTC/USDT:USDT'
        bot.exchange = MagicMock()
        bot.exchange.get_btc_balance.return_value = 0.0
        bot.exchange.get_balance.return_value = {'free': 100, 'used': 0,
                                                 'total': 100}
        bot.exchange.create_order.return_value = {
            'status': 'filled', 'price': 45782.9, 'amount': 0.001,
            'filled': 0.001
        }
        bot.grid_engine = MagicMock()
        bot.grid_engine.order_amount = 5.0
        bot.grid_engine.base_order_amount = 5.0
        bot.risk = MagicMock()
        bot._log_event = MagicMock()
        bot.prom = MagicMock()
        bot.slippage = MagicMock()
        bot.position_mgr = MagicMock()
        bot.audit = MagicMock()
        bot.db = None
        bot.fifo = MagicMock()
        bot._funding_bias = 0.0
        bot.last_equity = 0
        bot._grid_slots = 2

        level = MagicMock()
        level.index = 2
        level.price = 45782.9
        level.side = 'sell'
        level.trades = 0
        level.position = None

        def real_open(lvl, price):
            lvl.position = {'price': price, 'amount': 0.001, 'time': None,
                            'pnl_pct': 0.0}
        bot.grid_engine.open_position.side_effect = real_open

        with patch('run_bot.state'), patch('run_bot.log'):
            bot._execute_grid_open(level, 45782.9)

        bot.exchange.create_order.assert_called_once()
        args, _ = bot.exchange.create_order.call_args
        sent_amount = args[2]
        self.assertGreaterEqual(sent_amount, 0.001,
                                "Gonderilen miktar Binance minimumunun altinda")


if __name__ == '__main__':
    unittest.main()
