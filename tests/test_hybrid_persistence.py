# -*- coding: utf-8 -*-
"""
Hibrit kalicilik testi: Binance (defter) + SQLite (bot karari).

Yine oyun:
  1. Bot borsa islemini DB'ye yazar (idempotent)
  2. Ayni islem tekrar gelirse tekrar yazilmaz
  3. Restart sonrasi risk sayaclari korunur -> limitler ATLANMAZ
  4. Restart sonrasi ogrenme modeli korunur
  5. Grid pozisyonu restart sonrasi DB'den geri yuklenir
  6. Dashboard gorunum katmani cift kayit uretmez
"""
import os
import sys
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Bot modulleri 'config', 'bot.*' gibi yollarla import ediliyor ->
# app/ dizini ve proje kokü sys.path'e eklenmeli.
sys.path.insert(0, os.path.join(_ROOT, 'app'))
sys.path.insert(0, _ROOT)

from bot.database import Database
from bot.kelly import KellySizer
from bot.risk_manager import RiskManager


class TestHybridPersistence(unittest.TestCase):
    """Restart senaryolarini simule eder"""

    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix='.db')
        os.close(fd)
        os.unlink(self.path)
        self.db = Database(self.path)

    def tearDown(self):
        self.db.close()
        for suffix in ('', '-wal', '-shm'):
            try:
                os.unlink(self.path + suffix)
            except OSError:
                pass

    # ------------------------------------------------------------------
    def test_scenario_borsa_kayitlari_survive_restart(self):
        """Borsa islemleri restart'tan sonra da DB'de olmali"""
        trades = [
            {'exchange_id': '70460028797', 'ts': 1797600000000,
             'time_text': '16:31:00', 'side': 'buy', 'price': 43992.85,
             'amount': 0.00012, 'cost': 5.2791, 'fee': 0.0053},
            {'exchange_id': '70460028919', 'ts': 1797600001000,
             'time_text': '16:30:24', 'side': 'buy', 'price': 43986.89,
             'amount': 0.00012, 'cost': 5.2784, 'fee': 0.0053},
            {'exchange_id': '70460050592', 'ts': 1797600020000,
             'time_text': '16:30:23', 'side': 'buy', 'price': 43986.89,
             'amount': 0.00012, 'cost': 5.2784, 'fee': 0.0053},
        ]
        for t in trades:
            self.db.upsert_exchange_trade(t)

        # RESTART: yeni process ayni DB'ye baglaniyor
        db2 = Database(self.path)
        self.assertEqual(db2.count_trades(), 3,
                         "borsa islemleri restart'ta kayboldu")
        # yeniden senkronize edilirse tekrar eklenmemeli
        for t in trades:
            db2.upsert_exchange_trade(t)
        self.assertEqual(db2.count_trades(), 3, "duplicate borsa kaydi yazildi")
        db2.close()

    # ------------------------------------------------------------------
    def test_scenario_risk_limit_survives_restart(self):
        """
        EN KRITIK SENARYO:
        Gunluk islem limiti doldu. Restart oldu. Sayaçlar sıfırlanırsa
        bot gun icinde sinirsiz islem yapar -> RISK KORUMASI ATLANIR.
        """
        db = self.db
        risk = RiskManager(db=db)
        risk.register_open()
        risk.register_open()
        risk.register_open()
        self.assertEqual(risk.daily_trades, 3)

        # RESTART
        db2 = Database(self.path)
        risk2 = RiskManager(db=db2)
        self.assertEqual(risk2.daily_trades, 3,
                         "gunluk islem sayaci restart'ta sifirlandi!")
        db2.close()

    def test_scenario_consecutive_loss_survives_restart(self):
        """Ardisik kayip sayaci restart'ta korunmali (circuit breaker)"""
        risk = RiskManager(db=self.db)
        risk.record_trade(-1.0)
        risk.record_trade(-1.0)

        db2 = Database(self.path)
        risk2 = RiskManager(db=db2)
        self.assertEqual(risk2.consecutive_losses, 2,
                         "ardisik kayip sayaci kayboldu!")
        db2.close()

    # ------------------------------------------------------------------
    def test_scenario_learning_model_survives_restart(self):
        """Ogrenme agirliklari restart'ta korunmali"""
        self.db.set_model_state('learning', {
            'weights': [0.11, 0.22, 0.33, 0.44, 0.55, 0.66],
            'samples': [[1, 2, 3, 4]],
        })
        db2 = Database(self.path)
        got = db2.get_model_state('learning')
        self.assertEqual(got['weights'][3], 0.44)
        db2.close()

    # ------------------------------------------------------------------
    def test_scenario_grid_position_reloaded_after_restart(self):
        """
        Bot 0.00036 BTC aldi. Restart. Grid hafizasi sifirlandi ama
        borsada BTC var. Pozisyon DB'den geri yuklenmeli.
        """
        self.db.open_position(2, 'buy', 43958.44, 0.00036)

        # RESTART
        db2 = Database(self.path)
        positions = db2.open_positions()
        self.assertEqual(len(positions), 1)
        self.assertEqual(positions[0]['level_index'], 2)
        self.assertAlmostEqual(positions[0]['entry_price'], 43958.44, places=2)
        self.assertAlmostEqual(positions[0]['amount'], 0.00036, places=8)
        db2.close()

    # ------------------------------------------------------------------
    def test_scenario_kelly_never_returns_zero(self):
        """
        Bakiye 5.12 USDT, cap %15 -> 0.77 USDT. Minimum 5 USDT altinda.
        ESKI KOD 0 donuyordu -> "Miktar 0.0 minimum altinda" ->
        bot HIC emir gondermiyordu.
        """
        kelly = KellySizer()
        amount, info = kelly.size(5.12, 75.0, 0.5, 0.3, base_amount=5.0)
        self.assertGreater(amount, 0, "kelly 0 dondu - emir gonderilmez")
        self.assertGreaterEqual(amount, 5.0,
                                "kelly minimum tutarin altinda")

    # ------------------------------------------------------------------
    def test_scenario_dashboard_no_duplicate_rows(self):
        """Borsa kaydi + bot kaydi birlikte varsa tek satir gosterilmeli"""
        self.db.upsert_exchange_trade({
            'exchange_id': 'E1', 'ts': 1000, 'time_text': '16:30:00',
            'side': 'buy', 'price': 43992.85, 'amount': 0.00012, 'cost': 5.28,
        })
        self.db.add_bot_trade({
            'time': '16:30:00', 'side': 'buy', 'price': 43992.85,
            'amount': 0.00012, 'cost': 5.28, 'profit': 0,
            'reason': 'GRID_L2', 'closed': False, 'level_index': 2,
        })
        rows = self.db.recent_trades(limit=50)
        self.assertEqual(len(rows), 1, "dashboard cift satir gosteriyor")
        self.assertEqual(rows[0]['reason'], 'GRID_L2',
                         "bot kaydi tercih edilmedi")


if __name__ == '__main__':
    unittest.main(verbosity=2)
