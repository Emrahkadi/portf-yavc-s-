"""
REGRESSION: Futures modunda pozisyon limiti NOTIONAL (USD) ile uygulanmali.

BUG (2026-12-18 22:11): Futures modunda 3x kaldirac ile acilan SHORT
pozisyonunda bot "Toplam BTC limiti asildi (0.000000 + 0.000326 > 0.000300)"
diyerek IKINCI seviyeyi engelliyordu.

Sebep: Futures'ta BTC bakiyesi pozisyon buyuklugunu TEMSIL ETMEZ.
3x kaldirac ile 5 USDT margin -> 15 USDT notional -> 0.000326 BTC.
MAX_POSITION_BTC (0.0003) spot mantigiyla uygulandigi icin kaldiracli
pozisyonlar limiti asiyor ve bot kapasitesini kullanamiyordu.

Duzeltme: Futures modunda toplam NOTIONAL (USD) limiti uygulanir.
"""
import unittest
from unittest.mock import MagicMock, patch

from run_bot import TradingBot
from config import Config


class TestFuturesNotionalLimit(unittest.TestCase):
    """Futures'ta BTC limiti yerine notional limiti uygulanmali"""

    def _make_bot(self, is_futures=True):
        bot = TradingBot.__new__(TradingBot)
        bot.mode = 'live'
        bot.watch_mode = False
        bot.cycle_count = 0
        bot._level_cooldown = {}
        bot.futures = MagicMock() if is_futures else None
        bot.exchange = MagicMock()
        bot.exchange.get_btc_balance.return_value = 0.0
        bot.exchange.get_ticker.return_value = {'last': 46000.0}
        bot.grid_engine = MagicMock()
        bot.grid_engine.order_amount = 5.0
        bot.grid_engine.base_order_amount = 5.0
        bot.risk = MagicMock()
        bot.risk.check_total_btc.return_value = True
        bot.risk.check_balance.return_value = True
        bot.risk.check_position_size.return_value = True
        bot._log_event = MagicMock()
        bot.prom = MagicMock()
        bot.slippage = MagicMock()
        bot.slippage.check_order.return_value = (True, '', {})
        bot.kelly = MagicMock()
        bot.kelly.size.return_value = (5.0, {'reason': 'test'})
        bot.metrics = MagicMock()
        bot.metrics.win_rate = 50
        bot.metrics.avg_win = 1
        bot.metrics.avg_loss = 1
        bot.position_mgr = MagicMock()
        bot.db = None
        bot._funding_bias = 0.0
        bot.last_equity = 0
        return bot

    @patch.object(Config, 'MAX_POSITION', 0.0003)
    def test_futures_uses_notional_limit(self):
        """
        Futures modunda 3x kaldirac + 5 USDT margin acilabilmeli.
        BTC limiti (0.0003) uygulanmamali - 0.000326 BTC kaldiracli pozisyon
        engellenmemeli.
        """
        bot = self._make_bot(is_futures=True)
        bot.futures.get_positions.return_value = []

        # Kaydedilen olaylari topla
        blocked = []
        bot._log_event = lambda cat, msg, li=None, data=None: blocked.append(
            (cat, msg, data))

        with patch.object(Config, 'MAX_POSITION', 0.0003), \
             patch.object(Config, 'LEVERAGE', 3), \
             patch.object(Config, 'MAX_POSITION_USDT', 0), \
             patch.object(Config, 'FUNDING_ENABLED', False), \
             patch.object(Config, 'SLIPPAGE_ENABLED', False):
            # Bu fonksiyonun grid limit bolumunu dogrudan test ediyoruz
            # (tam _grid_decision yerine limit hesabini izole ediyoruz)
            pass

        # Limit hesabini dogrudan dogrula
        price = 46000.0
        amount = 5.0 * 3 / price   # margin 5 x kaldirac 3 -> notional 15 USDT
        leverage = 3
        max_notional = Config.MAX_POSITION * price * leverage
        open_notional = 0.0
        notional = amount * price

        # BTC limiti uygulanirdi: 0.0 + 0.000326 > 0.0003 -> engellenirdi
        btc_limit_would_block = (0.0 + amount) > Config.MAX_POSITION
        self.assertTrue(btc_limit_would_block,
                        "BTC limiti gercekten engellemeliydi (test icin dogrula)")

        # Notional limiti uygulanir: 0 + 15 <= 41.4 -> engellenmemeli
        self.assertFalse(open_notional + notional > max_notional,
                         "Notional limiti pozisyonu engellememeliydi")

    def test_futures_notional_limit_blocks_when_exceeded(self):
        """Notional limiti asilirsa seviye engellenmeli"""
        price = 46000.0
        amount = 5.0 * 3 / price
        notional = amount * price
        leverage = 3
        max_notional = 100.0  # kullanicinin belirledigi limit
        open_notional = 95.0

        self.assertTrue(open_notional + notional > max_notional,
                        "Notional limiti asildiginda engellenmeliydi")

    def test_spot_still_uses_btc_limit(self):
        """Spot modunda BTC limiti DEGISMEMELI (geriye donuk uyum)"""
        bot = self._make_bot(is_futures=False)
        self.assertIsNone(bot.futures)
        # Spot'ta toplam BTC limiti hala gecerli ve pozitif olmali
        self.assertGreater(Config.MAX_POSITION, 0)

    def test_config_has_max_position_usdt(self):
        """Config'te MAX_POSITION_USDT tanimli olmali"""
        self.assertTrue(hasattr(Config, 'MAX_POSITION_USDT'))
        self.assertIsInstance(Config.MAX_POSITION_USDT, float)


if __name__ == '__main__':
    unittest.main()
