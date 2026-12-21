# -*- coding: utf-8 -*-
"""
2026-12-21: Ogrenme + gecmis grafikten egitim.

- OnlineLearner v3: toplu lojistik regresyon, simulasyon ornekleri,
  kanit yokken islemi ENGELLEMEZ (eskiden 10 ornekte guven ~%50 < %55
  olup tum yeni long'lari engelleyecekti).
- Yanlis etiketli (short'u BUY ogrenmis) ornekler DB'den duzeltilir.
- HistoryTrainer: gerektigi kadar geriye bakar, kesitlere boler,
  canli GridEngine ile simule eder, en iyi ayari ve ML orneklerini verir.
- Acilis sinyali DB'de saklanir (yeniden baslatmada kaybolmaz).
- Grid araligi buyuk degisince acik pozisyonlar SILINMEZ.
"""
import json
import math
import time
import unittest
from unittest.mock import patch

from bot.database import Database
from bot.grid_engine import GridEngine
from bot.history_trainer import HistoryTrainer
from bot.learning import OnlineLearner


def _learner():
    with patch.object(OnlineLearner, '_db', staticmethod(lambda: None)), \
            patch.object(OnlineLearner, '_load_state', lambda self: None), \
            patch.object(OnlineLearner, '_save_state', lambda self: None):
        lr = OnlineLearner(state_file='')
    lr._save_state = lambda: None
    return lr


class TestLearnerV3(unittest.TestCase):

    def test_no_evidence_does_not_block(self):
        lr = _learner()
        for i in range(9):
            lr.samples.append({'features': [0.4, 0, 0.1, 0.75, 0.0, 0.25], 'label': 1,
                               'signal': 'SELL', 'profit': 0.1, 'time': 'x'})
        lr.fit()
        ok, conf = lr.should_take_trade({'signal': 'BUY', 'rsi': 30, 'trend': 'DUSEN',
                                         'volatility': 0.3}, 55, grid_position_pct=25)
        self.assertTrue(ok)
        self.assertIsNone(conf)

    def test_learns_from_sim_samples(self):
        """Simulasyonda BUY'lar kaybediyor, SELL'ler kazaniyor -> model ayirt eder."""
        lr = _learner()
        sims = []
        for i in range(200):
            sims.append({'f': [0.5, 0, 0.1, 0.25, 1.0, -0.25], 'y': 0, 'p': -1, 's': 'BUY'})
            sims.append({'f': [0.5, 0, 0.1, 0.75, 0.0, 0.25], 'y': 1, 'p': 1, 's': 'SELL'})
        with patch('bot.learning.log'):
            info = lr.set_sim_samples(sims)
        self.assertGreater(info['accuracy'], 95)
        buy = lr.get_confidence({'signal': 'BUY', 'rsi': 50, 'trend': 'YATAY', 'volatility': 0.3}, 25)
        sell = lr.get_confidence({'signal': 'SELL', 'rsi': 50, 'trend': 'YATAY', 'volatility': 0.3}, 75)
        self.assertLess(buy, 40)
        self.assertGreater(sell, 60)

    def test_relabel_from_db(self):
        """Geri yuklenen short'un BUY olarak ogrenilmis ornegi duzeltilir."""
        lr = _learner()
        t = time.time()
        from datetime import datetime
        lr.samples.append({'features': [0.3, -1, 0.1, 0.1, 1.0, -0.4], 'label': 1,
                           'signal': 'BUY', 'profit': 0.19,
                           'time': datetime.fromtimestamp(t).isoformat()})

        class FakeDB:
            def recent_trades(self, limit, source):
                return [{'ts': int((t + 2) * 1000), 'side': 'sell', 'closed': True}]
        self.assertEqual(lr._relabel_from_db(FakeDB()), 1)
        s = lr.samples[0]
        self.assertEqual(s['signal'], 'SELL')
        self.assertEqual(s['features'][4], 0.0)


class _FakeClient:
    """ccxt fetch_ohlcv taklidi: sentetik 5m mumlar."""

    def __init__(self, days=16, seed_trend=0.0):
        now = int(time.time() * 1000) // 300000 * 300000
        n = days * 288
        self.rows = []
        price = 1500.0
        for i in range(n):
            ts = now - (n - i) * 300000
            # yatay salinim + hafif trend
            mid = 1500 * (1 + seed_trend * i / n) + 25 * math.sin(i / 18.0)
            o = price
            c = mid
            h = max(o, c) * 1.0012
            l_ = min(o, c) * 0.9988
            self.rows.append([ts, o, h, l_, c, 100.0])
            price = c
        self.calls = 0

    def fetch_ohlcv(self, symbol, tf, since=None, limit=1000):
        self.calls += 1
        out = [r for r in self.rows if r[0] >= (since or 0)]
        return out[:limit]


class TestHistoryTrainer(unittest.TestCase):

    def _trainer(self, client):
        tr = HistoryTrainer('ETH/USDT:USDT', futures=True, fee_rate=0.0005, client=client)
        tr.RANGE_CANDIDATES = [3.0, 5.0]
        tr.LEVEL_CANDIDATES = [4, 6]
        return tr

    def test_run_produces_report_and_samples(self):
        client = _FakeClient()
        tr = self._trainer(client)
        with patch('bot.history_trainer.log'):
            rep, samples = tr.run({'range_pct': 3.0, 'levels': 5})
        self.assertTrue(rep['ok'])
        self.assertGreaterEqual(len(rep['segments']), 4)
        self.assertIn(rep['lookback_days'], (2, 3, 5, 7, 10, 14))
        self.assertGreater(rep['baseline']['trades'], 0)
        self.assertTrue(samples)
        s = samples[0]
        self.assertEqual(len(s['f']), 6)
        self.assertIn(s['y'], (0, 1))
        # rapor JSON'a yazilabilir olmali (DB'ye kaydedilir)
        json.dumps(rep)

    def test_lookback_extends_when_not_enough(self):
        """Ilk 2 gun yetersizse daha geriye bakar."""
        client = _FakeClient()
        tr = self._trainer(client)
        tr.min_trades = 10 ** 6              # asla yetmesin -> en uzuna kadar gider
        with patch('bot.history_trainer.log'):
            rep, _ = tr.run({'range_pct': 3.0, 'levels': 5})
        self.assertEqual(rep['lookback_days'], max(d for d in (2, 3, 5, 7, 10, 14, 21, 30) if d <= tr.max_days))
        self.assertIn('geriye', rep['lookback_reason'])

    def test_no_data(self):
        class Empty:
            def fetch_ohlcv(self, *a, **k):
                return []
        tr = self._trainer(Empty())
        with patch('bot.history_trainer.log'):
            rep, samples = tr.run({'range_pct': 3.0, 'levels': 5})
        self.assertFalse(rep['ok'])
        self.assertEqual(samples, [])

    def test_simulation_respects_max_positions(self):
        client = _FakeClient(days=4, seed_trend=-0.08)
        tr = self._trainer(client)
        tr.max_positions = 1
        candles = client.rows
        ctx = tr._build_ctx(candles)
        res = tr.simulate(candles, 400, len(candles), 3.0, 6, ctx)
        # her kapanis bir acilisa karsilik gelir; ayni anda tek pozisyon
        idx = [c[0] for c in res['closes']]
        self.assertEqual(idx, sorted(idx))


class TestEntrySignalPersisted(unittest.TestCase):

    def test_db_roundtrip(self):
        import os
        import tempfile
        d = tempfile.mkdtemp()
        db = Database(os.path.join(d, 't.sqlite'))
        sig = {'rsi': 41.2, 'trend': 'DUSEN', 'signal': 'SELL', 'position_pct': 55.0}
        db.open_position(2, 'sell', 1477.26, 0.017, symbol='ETH/USDT:USDT', entry_signal=sig)
        rows = db.open_positions('ETH/USDT:USDT')
        self.assertEqual(json.loads(rows[0]['entry_signal']), sig)
        db.add_bot_trade({'symbol': 'ETH/USDT:USDT', 'time': '15:09:18', 'side': 'sell',
                          'price': 1477.26, 'amount': 0.017, 'closed': True, 'profit': 0.2})
        ct = db.chart_trades('ETH/USDT:USDT')
        self.assertEqual(len(ct), 1)
        self.assertGreater(ct[0]['ts'], 0)
        self.assertEqual(db.closed_bot_profits('ETH/USDT:USDT'), [0.2])
        db.close()


class TestGridKeepsPositionsOnBigChange(unittest.TestCase):

    def test_big_range_change_keeps_open_position(self):
        eng = GridEngine()
        eng.spot_mode = False
        eng.quiet = True
        eng.setup(1454.0, 1498.0, 5)
        lv = eng.levels[3]
        eng.open_position(lv, 1488.0)
        eng.setup(1400.0, 1560.0, 5)         # adim %25'ten fazla degisti
        opened = eng.get_open_levels()
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0].position['price'], 1488.0)
        self.assertEqual(opened[0].side, 'sell')


class TestBotTrainingFlow(unittest.TestCase):

    def _bot(self):
        from run_bot import TradingBot
        bot = TradingBot.__new__(TradingBot)
        bot.trading_symbol = 'ETH/USDT:USDT'
        bot.futures = object()
        bot.db = None
        bot._train_thread = None
        bot._trainer = None
        bot._train_error = None
        bot.training_report = {}
        bot.trained_params = None
        bot.learner = _learner()
        bot._log_event = lambda *a, **k: None
        return bot

    def test_worker_applies_and_reports(self):
        bot = self._bot()
        report = {'ok': True, 'ran_at': '2026-12-21T19:00:00', 'symbol': 'ETH/USDT:USDT',
                  'lookback_days': 10, 'segments': [{}] * 4, 'apply': True,
                  'apply_reason': 'skor', 'chosen': {'range_pct': 6.0, 'levels': 5}}
        samples = [{'f': [0.5, 0, 0.1, 0.25, 1.0, -0.25], 'y': 1, 'p': 1, 's': 'BUY'}] * 20
        with patch('run_bot.HistoryTrainer') as HT, patch('bot.learning.log'), patch('run_bot.log'):
            HT.return_value.run.return_value = (report, samples)
            HT.return_value.progress = ''
            bot._training_worker()
        self.assertEqual(bot.trained_params, {'range_pct': 6.0, 'levels': 5})
        self.assertTrue(bot.training_report['applied'])
        self.assertEqual(len(bot.learner.sim_samples), 20)
        st = bot._training_status()
        self.assertFalse(st['running'])
        self.assertEqual(st['active_params'], {'range_pct': 6.0, 'levels': 5})
        self.assertIsNotNone(st['next_run_at'])

    def test_stored_report_reapplied_after_restart(self):
        bot = self._bot()
        bot.training_report = {'ok': True, 'ran_at': '2999-01-01T00:00:00', 'symbol': 'ETH/USDT:USDT',
                               'apply': True, 'chosen': {'range_pct': 8.0, 'levels': 4}}
        with patch('run_bot.log'), patch('os.path.exists', return_value=False):
            bot._maybe_start_training()
        self.assertEqual(bot.trained_params, {'range_pct': 8.0, 'levels': 4})
        self.assertIsNone(bot._train_thread)        # taze rapor -> yeniden egitim yok

    def test_failure_is_reported_not_raised(self):
        bot = self._bot()
        with patch('run_bot.HistoryTrainer') as HT, patch('run_bot.log'):
            HT.return_value.run.side_effect = RuntimeError('ag hatasi')
            bot._training_worker()
        self.assertIn('ag hatasi', bot._train_error)
        self.assertIsNone(bot.trained_params)


if __name__ == '__main__':
    unittest.main()
