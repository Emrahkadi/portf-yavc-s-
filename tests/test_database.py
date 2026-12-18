# -*- coding: utf-8 -*-
"""
SQLite veri katmani testleri.

Kontrol edilenler:
  1. Sema olusur, tekrar cagrilabilir (idempotent)
  2. Borsa kaydi idempotent (ayni trade tekrar gelirse tekrar yazilmaz)
  3. Risk sayaclari kalici -> restart simule edilince geri gelir
  4. Pozisyon acilip kapanabilir, mutabakat calisir
  5. Model durumu (ogrenme/adaptif) DB'de saklanir
  6. Dashboard gorunum katmani: bot kaydi tercih edilir, cift kayit olmaz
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


class TestDatabaseSchema(unittest.TestCase):

    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix='.db')
        os.close(fd)
        os.unlink(self.path)
        self.db = Database(self.path)

    def tearDown(self):
        self.db.close()
        try:
            os.unlink(self.path)
            os.unlink(self.path + '-wal')
            os.unlink(self.path + '-shm')
        except OSError:
            pass

    # ------------------------------------------------------------------
    def test_schema_created(self):
        rows = self.db._query(
            "SELECT name FROM sqlite_master WHERE type='table'")
        names = {r['name'] for r in rows}
        for t in ('trades', 'positions', 'bot_events', 'risk_counters',
                  'model_state', 'sync_state'):
            self.assertIn(t, names, "tablo eksik: {0}".format(t))

    def test_schema_idempotent(self):
        """Ayni DB'ye tekrar baglanmak hata vermemeli"""
        db2 = Database(self.path)
        self.assertIsNotNone(db2.conn)
        db2.close()

    # ------------------------------------------------------------------
    def test_exchange_trade_idempotent(self):
        trade = {
            'exchange_id': '70460028797',
            'ts': 1797600000000,
            'time_text': '16:30:00',
            'side': 'buy',
            'price': 43992.85,
            'amount': 0.00012,
            'cost': 5.2791,
            'fee': 0.0053,
        }
        self.assertTrue(self.db.upsert_exchange_trade(trade))
        self.assertTrue(self.db.upsert_exchange_trade(trade))
        self.assertEqual(self.db.count_trades(), 1,
                         "ayni borsa kaydi iki kez yazildi")

    def test_exchange_trade_sell_is_closed(self):
        self.db.upsert_exchange_trade({
            'exchange_id': 'X1', 'ts': 1, 'time_text': '10:00:00',
            'side': 'sell', 'price': 44000.0, 'amount': 0.0001, 'cost': 4.4,
        })
        rows = self.db.recent_trades()
        self.assertEqual(rows[0]['closed'], True, "satis kapali olmali")

    def test_exchange_trade_buy_is_open(self):
        self.db.upsert_exchange_trade({
            'exchange_id': 'X2', 'ts': 1, 'time_text': '10:00:00',
            'side': 'buy', 'price': 44000.0, 'amount': 0.0001, 'cost': 4.4,
        })
        rows = self.db.recent_trades()
        self.assertEqual(rows[0]['closed'], False, "alis acik olmali")

    # ------------------------------------------------------------------
    def test_risk_counters_persist(self):
        """Risk sayaclari restart'ta kaybolmamali"""
        self.db.save_risk_counters({
            'counter_date': '2026-12-18',
            'daily_trades': 3,
            'daily_loss': 1.5,
            'daily_pnl': 2.0,
            'consecutive_losses': 2,
            'total_trades': 10,
            'total_profit': 5.0,
            'wins': 6, 'losses': 4,
        })
        # yeni "process" - ayni DB'ye baglan
        db2 = Database(self.path)
        c = db2.get_risk_counters('2026-12-18')
        self.assertEqual(c['daily_trades'], 3)
        self.assertEqual(c['consecutive_losses'], 2)
        self.assertEqual(c['total_trades'], 10)
        db2.close()

    def test_risk_counters_upsert(self):
        """Gun icinde birden fazla kez yazilabilmeli"""
        for i in range(1, 6):
            self.db.save_risk_counters({
                'counter_date': '2026-12-18', 'daily_trades': i,
                'daily_loss': 0.0, 'daily_pnl': 0.0,
                'consecutive_losses': 0, 'total_trades': i,
                'total_profit': 0.0, 'wins': 0, 'losses': 0,
            })
        c = self.db.get_risk_counters('2026-12-18')
        self.assertEqual(c['daily_trades'], 5, "upsert calismadi")

    # ------------------------------------------------------------------
    def test_position_open_close(self):
        self.assertTrue(self.db.open_position(2, 'buy', 43958.44, 0.00036))
        open_pos = self.db.open_positions()
        self.assertEqual(len(open_pos), 1)
        self.assertEqual(open_pos[0]['level_index'], 2)

        self.assertTrue(self.db.close_position(2, 44080.0, 0.44))
        self.assertEqual(len(self.db.open_positions()), 0)
        rows = self.db._query("SELECT * FROM positions WHERE status='closed'")
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]['profit'], 0.44, places=4)

    def test_position_unique_per_level(self):
        """Ayni seviyede iki acik pozisyon olmamali"""
        self.db.open_position(1, 'buy', 44000.0, 0.0001)
        self.db.open_position(1, 'buy', 43900.0, 0.0001)
        self.assertEqual(len(self.db.open_positions()), 1)

    def test_reconciled_position_is_loadable(self):
        """Mutabakat pozisyonu restart sonrasi geri yuklenebilmeli"""
        self.db.open_position(2, 'buy', 43958.44, 0.00036, status='reconciled')
        pos = self.db.open_positions()
        self.assertEqual(len(pos), 1)
        self.assertAlmostEqual(pos[0]['entry_price'], 43958.44, places=2)

    # ------------------------------------------------------------------
    def test_model_state_roundtrip(self):
        payload = {'weights': [0.1, 0.2, 0.3], 'samples': [[1, 2, 3]]}
        self.assertTrue(self.db.set_model_state('learning', payload))
        got = self.db.get_model_state('learning')
        self.assertEqual(got['weights'], payload['weights'])
        self.assertIsNone(self.db.get_model_state('yok'))

    def test_sync_state(self):
        self.db.set_sync_state('last_exchange_ts', 1797600000000)
        self.assertEqual(self.db.get_sync_state('last_exchange_ts'),
                         1797600000000)

    # ------------------------------------------------------------------
    def test_bot_events(self):
        self.db.log_event('block', 'Pozisyon limiti dolu', 2,
                          {'open_count': 2, 'max': 2})
        evts = self.db.recent_events(limit=5)
        self.assertEqual(len(evts), 1)
        self.assertEqual(evts[0]['category'], 'block')
        self.assertEqual(evts[0]['level_index'], 2)

    def test_events_category_filter(self):
        self.db.log_event('open', 'a')
        self.db.log_event('close', 'b')
        self.assertEqual(len(self.db.recent_events(category='open')), 1)

    # ------------------------------------------------------------------
    def test_dashboard_merges_without_duplicates(self):
        """Bot kaydi varsa ayni borsa kaydi TEKRAR gosterilmemeli"""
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
        self.assertEqual(len(rows), 1,
                         "cift kayit var: {0}".format(rows))

    def test_stats(self):
        self.db.upsert_exchange_trade({
            'exchange_id': 'E9', 'ts': 1, 'time_text': '10:00:00',
            'side': 'buy', 'price': 44000.0, 'amount': 0.0001, 'cost': 4.4,
        })
        self.db.open_position(1, 'buy', 44000.0, 0.0001)
        s = self.db.stats()
        self.assertEqual(s['trades'], 1)
        self.assertEqual(s['exchange_trades'], 1)
        self.assertEqual(s['open_positions'], 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
