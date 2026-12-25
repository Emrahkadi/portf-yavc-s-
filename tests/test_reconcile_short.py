"""
REGRESSION: Short pozisyonlarda mutabakat (reconciliation) hatası.

BUG (2026-12-19): _reconcile_open_positions() icinde "btc_balance <= 0"
kontrolu vardi. Futures modunda SHORT pozisyonlarda bakiye NEGATIFTIR
(-0.017 ETH). Bu kontrol "borsada hicbir sey yok" varsayiyordu ve:

  1. Grid hafizasi + DB'deki ACIK pozisyon kaydini SILECEKTI
     (borsada pozisyon varken!)
  2. Bot pozisyonu hic kapanmiyordu
  3. Dashboard "Acik Pozisyon: 0" gosteriyordu ama Binance'de 1 pozisyon vardi

Duzeltme: "borsada pozisyon var mi" kontrolu borsadaki GERCEK pozisyon
listesinden yapilir (isaretten bagimsiz). Ayrica DB'den geri yuklerken
short yonu (negatif miktar) korunur.

Bu test mutabakat fonksiyonunu sahte borsa ile dener.
"""
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

# run_bot modulu iceri aktarimi icin app dizini yol'a eklenir
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _FakeLevel:
    """grid_engine.levels icindeki seviye nesnesi (test icin minimal)"""

    def __init__(self, index, price, side):
        self.index = index
        self.price = price
        self.side = side
        self.position = None
        self.trades = 0

    @property
    def is_open(self):
        return self.position is not None


class _FakeDB:
    """Veritabani mock'u - cagrilari kaydeder"""

    def __init__(self, open_rows=None):
        self.open_rows = open_rows or []
        self.closed = []
        self.inserted = []

    def open_positions(self, symbol=None):
        return list(self.open_rows)

    def close_position(self, level_index, price, profit, ts=None):
        self.closed.append((level_index, price, profit))
        return True

    def open_position(self, level_index, side, price, amount, ts=None,
                      status='open', symbol=''):
        self.inserted.append((level_index, side, price, amount, status, symbol))
        return True


class TestReconcileShortPosition(unittest.TestCase):
    """_reconcile_open_positions davranisi"""

    def _make_bot(self, exchange, db=None, levels=None):
        """run_bot.TradingBot benzeri sahte bot"""
        bot = MagicMock()
        bot.exchange = exchange
        bot.db = db
        bot.futures = True
        bot.trading_symbol = 'ETH/USDT:USDT'
        bot.grid_info = {'lower': 1500.0}
        bot.grid_engine = MagicMock()
        bot.grid_engine.levels = levels if levels is not None else [
            _FakeLevel(1, 1495.0, 'buy'),
            _FakeLevel(2, 1517.0, 'sell'),
        ]
        bot.grid_engine.open_position = lambda lv, price: setattr(
            lv, 'position', {'amount': 0, 'price': price, 'time': ''})
        bot.grid_engine.order_amount = 8.5
        bot._get_trend = lambda: None      # grid mutabakati (trend pozisyonu yok)
        bot._dca_enabled = lambda: False   # DCA modunda grid mutabakati yapilmaz
        # FIFO defteri (short lot isareti testi icin gerekli)
        from bot.fifo import FifoTracker
        bot.fifo = FifoTracker()
        return bot

    def _call_reconcile(self, bot):
        """run_bot modulundeki sinif metodunu cagir"""
        from run_bot import TradingBot
        return TradingBot._reconcile_open_positions(bot)

    def test_short_position_db_record_not_deleted(self):
        """
        KRITIK: Borsada SHORT pozisyon varken DB'deki acik kayit
        SILINMEMELI. Eski kod bakiye<0 gordugu icin siliyordu.
        """
        # Borsada short pozisyon var -> bakiye NEGATIF
        exchange = MagicMock()
        exchange.get_btc_balance.return_value = -0.017
        exchange.get_positions.return_value = [{
            'side': 'short', 'contracts': 0.017,
            'entry_price': 1517.56, 'mark_price': 1516.0,
        }]

        db = _FakeDB(open_rows=[{
            'level_index': 2, 'side': 'sell', 'entry_price': 1517.56,
            'amount': 0.017, 'opened_at': '2026-12-19T23:20:34',
        }])

        bot = self._make_bot(exchange, db)
        self._call_reconcile(bot)

        # DB kaydi silinmemeli
        self.assertEqual(
            len(db.closed), 0,
            "Short pozisyon varken DB kaydi silindi - borsadaki pozisyon "
            "kayboldu, bot hic kapanamaz")

    def test_short_position_loaded_as_closable_short(self):
        """
        DB'den geri yuklenen short: miktar POZITIF, seviye yonu 'sell'.
        (Eski davranis negatif miktar yaziyordu -> preview_close None
        donuyor ve short HIC kapatilamiyordu.)
        """
        exchange = MagicMock()
        exchange.get_btc_balance.return_value = -0.017
        exchange.get_positions.return_value = [{
            'side': 'short', 'contracts': 0.017,
            'entry_price': 1517.56, 'mark_price': 1516.0,
        }]

        # DB'de isaret kaybolmus (pozitif miktar)
        db = _FakeDB(open_rows=[{
            'level_index': 2, 'side': 'sell', 'entry_price': 1517.56,
            'amount': 0.017, 'opened_at': '2026-12-19T23:20:34',
        }])

        bot = self._make_bot(exchange, db)
        self._call_reconcile(bot)

        # Seviye 2 geri yuklenmis olmali: miktar pozitif, yon 'sell'
        lv2 = bot.grid_engine.levels[1]
        self.assertIsNotNone(lv2.position, "Pozisyon geri yuklenmedi")
        self.assertGreater(lv2.position['amount'], 0)
        self.assertEqual(lv2.side, 'sell',
                         "Short seviye yonu 'sell' olmali (kapanis = BUY)")
        preview = bot.grid_engine.preview_close(lv2, 1500.0)
        self.assertIsNotNone(preview, "Geri yuklenen short kapatilabilir olmali")

    def test_no_position_still_cleans_stale(self):
        """Borsada HICBIR pozisyon yoksa hayalet kayitlar temizlenmeli"""
        exchange = MagicMock()
        exchange.get_btc_balance.return_value = 0
        exchange.get_positions.return_value = []

        db = _FakeDB(open_rows=[{
            'level_index': 2, 'side': 'sell', 'entry_price': 1517.56,
            'amount': 0.017, 'opened_at': '2026-12-19T23:20:34',
        }])

        bot = self._make_bot(exchange, db)
        self._call_reconcile(bot)

        # Hayalet kayit temizlenmeli
        self.assertEqual(len(db.closed), 1,
                         "Borsada pozisyon yokken hayalet kayit temizlenmedi")

    def test_long_position_still_works(self):
        """Long pozisyon normal calismaya devam etmeli"""
        exchange = MagicMock()
        exchange.get_btc_balance.return_value = 0.017
        exchange.get_positions.return_value = [{
            'side': 'long', 'contracts': 0.017,
            'entry_price': 1495.0, 'mark_price': 1500.0,
        }]

        db = _FakeDB(open_rows=[{
            'level_index': 1, 'side': 'buy', 'entry_price': 1495.0,
            'amount': 0.017, 'opened_at': '2026-12-19T23:20:34',
        }])

        bot = self._make_bot(exchange, db)
        self._call_reconcile(bot)

        self.assertEqual(len(db.closed), 0)
        lv1 = bot.grid_engine.levels[0]
        self.assertIsNotNone(lv1.position)
        self.assertGreater(lv1.position['amount'], 0)


if __name__ == '__main__':
    unittest.main()
