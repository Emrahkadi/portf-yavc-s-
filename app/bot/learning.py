"""
Online Learning Sinyal Motoru - saf numpy

Gecmis islemlerden ogrenir ve bir grid acilisinin kazanma olasiligini
tahmin eder.

Iki veri kaynagi:
  1. CANLI islemler  (agirlik 1.0)   - botun gercekten actigi/kapattigi
  2. SIMULASYON      (agirlik ~0.3)  - history_trainer'in gecmis grafigi
                                       parcalara bolup grid'i oynattigi
                                       islemler (yuzlerce ornek)

Model: agirlikli lojistik regresyon (bias + L2), her yeni veride toplu
(batch) olarak yeniden egitilir. Eski surum tek adimli perceptron idi;
lr=0.01 ile 9 ornekte agirliklar ~0.01'de kaliyor, model kararlari
etkilemiyordu.

Guven = model olasiligi + benzer orneklerin (ozellik uzayinda yakin)
gercek basari orani. Yeterli kanit yoksa None doner -> islem ENGELLENMEZ.
"""
import json
import os
from collections import deque
from datetime import datetime

import numpy as np

from bot.logger import log


MODEL_VERSION = 3
N_FEATURES = 6
SIM_WEIGHT = float(os.getenv('LEARNING_SIM_WEIGHT', '0.3'))
MAX_SIM_SAMPLES = 3000
SIMILAR_DIST = 0.35


class OnlineLearner:
    """
    Cevrimici + gecmis veriyle egitilen sinyal motoru.
    """

    def __init__(self, state_file='data/learning_state.json'):
        self.state_file = state_file
        self.enabled = os.getenv('LEARNING_ENABLED', 'true').lower() == 'true'

        # Canli ornekler (son N islem)
        self.samples = deque(maxlen=500)
        # Simulasyon ornekleri (her egitimde yenilenir)
        self.sim_samples = []
        self.sim_meta = {}

        self.signal_stats = {
            'BUY': {'wins': 0, 'losses': 0},
            'SELL': {'wins': 0, 'losses': 0}
        }

        # Agirliklar: N_FEATURES + bias
        self.weights = np.zeros(N_FEATURES)
        self.bias = 0.0
        self.learning_rate = float(os.getenv('LEARNING_RATE', '0.01'))
        self.l2 = float(os.getenv('LEARNING_L2', '0.02'))
        self.fit_info = {}

        self._load_state()

        if self.enabled:
            log.info("[ML] Ogrenme motoru aktif ({0} canli + {1} simulasyon ornegi)".format(
                len(self.samples), len(self.sim_samples)))
        else:
            log.info("[ML] Online ogrenme devre disi")

    # ---------------- Durum kaydetme ----------------

    @staticmethod
    def _db():
        try:
            from bot.database import get_db
            return get_db()
        except Exception:
            return None

    def _load_state(self):
        # Once SQLite (restart'larda kalici), JSON yedek.
        data = None
        db = self._db()
        if db:
            try:
                data = db.get_model_state('learning')
                if data:
                    log.info("[DB] Ogrenme modeli DB'den yuklendi")
            except Exception as e:
                log.warning("[DB] Ogrenme modeli DB'den yuklenemedi: {0}".format(e))

        if not data:
            try:
                if os.path.exists(self.state_file):
                    with open(self.state_file, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                    log.info("[ML] Kayitli model yuklendi (JSON)")
            except Exception as e:
                log.warning("[ML] Model yuklenemedi: {0}".format(e))

        if not data:
            return

        version = int(data.get('version', 1) or 1)
        # v1: KAPANIS anindaki sinyalle egitilmisti -> kullanilamaz.
        if version < 2:
            log.warning("[ML] Eski model (v{0}) yanlis ozelliklerle egitilmisti - "
                        "sifirdan ogrenmeye baslaniyor".format(version))
            return

        try:
            self.samples = deque(data.get('samples', []), maxlen=500)
            self.sim_samples = list(data.get('sim_samples', []))[-MAX_SIM_SAMPLES:]
            self.sim_meta = dict(data.get('sim_meta', {}) or {})
            self.fit_info = dict(data.get('fit_info', {}) or {})
            w = data.get('weights', [])
            if len(w) == N_FEATURES:
                self.weights = np.array(w, dtype=float)
            self.bias = float(data.get('bias', 0.0) or 0.0)
        except Exception as e:
            log.warning("[ML] Model verisi bozuk: {0}".format(e))
            return

        if version < 3:
            # v2 -> v3: yeniden baslatmada geri yuklenen pozisyonlarin
            # acilis bilgisi kayboluyordu; ornek KAPANIS anindaki analizor
            # sinyaliyle (yon dahil) etiketleniyordu. Short'lar "BUY"
            # olarak ogrenildi. DB'deki islem kayitlarindan yon duzeltilir.
            fixed = self._relabel_from_db(db)
            log.info("[ML] Model v3'e tasindi ({0} ornegin yonu duzeltildi)".format(fixed))
            self._recount_stats()
            self.fit()
            self._save_state()
        else:
            self._recount_stats()

    def _relabel_from_db(self, db):
        """Canli orneklerin yonunu DB'deki kapanis kayitlarindan duzelt."""
        if not db:
            return 0
        try:
            rows = db.recent_trades(limit=1000, source='bot')
        except Exception:
            return 0
        closes = [(int(r.get('ts') or 0) / 1000.0, (r.get('side') or '').lower())
                  for r in rows if r.get('closed')]
        if not closes:
            return 0
        fixed = 0
        for s in self.samples:
            try:
                t = datetime.fromisoformat(s.get('time')).timestamp()
            except Exception:
                continue
            best = None
            for ts, side in closes:
                d = abs(ts - t)
                if d <= 15 and (best is None or d < best[0]):
                    best = (d, side)
            if not best or best[1] not in ('buy', 'sell'):
                continue
            want = 'BUY' if best[1] == 'buy' else 'SELL'
            if s.get('signal') != want:
                s['signal'] = want
                f = list(s.get('features') or [])
                if len(f) == N_FEATURES:
                    f[4] = 1.0 if want == 'BUY' else 0.0
                    s['features'] = f
                fixed += 1
        return fixed

    def _recount_stats(self):
        stats = {'BUY': {'wins': 0, 'losses': 0}, 'SELL': {'wins': 0, 'losses': 0}}
        for s in self.samples:
            sig = s.get('signal')
            if sig in stats:
                stats[sig]['wins' if s.get('label') == 1 else 'losses'] += 1
        self.signal_stats = stats

    def _save_state(self):
        payload = {
            'version': MODEL_VERSION,
            'signal_stats': self.signal_stats,
            'weights': list(map(float, self.weights)),
            'bias': float(self.bias),
            'samples': list(self.samples),
            'sim_samples': self.sim_samples,
            'sim_meta': self.sim_meta,
            'fit_info': self.fit_info,
            'updated_at': datetime.now().isoformat()
        }
        db = self._db()
        if db:
            try:
                db.set_model_state('learning', payload)
            except Exception as e:
                log.warning("[DB] Ogrenme modeli kaydedilemedi: {0}".format(e))
        try:
            d = os.path.dirname(self.state_file)
            if d:
                os.makedirs(d, exist_ok=True)
            with open(self.state_file, 'w', encoding='utf-8') as f:
                json.dump(payload, f)
        except Exception as e:
            log.warning("[ML] Model kaydedilemedi: {0}".format(e))

    # ---------------- Ozellik cikarimi ----------------

    @staticmethod
    def extract_features(signal, price, grid_position_pct=None):
        """
        [rsi_norm, trend_enc, volatility, grid_pos, is_buy, momentum]
        """
        rsi = float(signal.get('rsi', 50) or 50) / 100.0
        trend = signal.get('trend', 'YATAY')
        vol = min(float(signal.get('volatility', 1) or 1) / 3.0, 1.0)
        grid_pos = (float(grid_position_pct) / 100.0) if grid_position_pct is not None else 0.5
        grid_pos = max(-0.5, min(1.5, grid_pos))

        trend_enc = 0.0
        if trend == 'YUKSELEN':
            trend_enc = 1.0
        elif trend == 'DUSEN':
            trend_enc = -1.0

        is_buy = 1.0 if signal.get('signal') == 'BUY' else 0.0
        momentum = grid_pos - 0.5
        return np.array([rsi, trend_enc, vol, grid_pos, is_buy, momentum])

    # ---------------- Ogrenme ----------------

    def _dataset(self):
        X, y, w = [], [], []
        for s in self.samples:
            f = s.get('features')
            if f and len(f) == N_FEATURES:
                X.append(f)
                y.append(1.0 if s.get('label') == 1 else 0.0)
                w.append(1.0)
        for s in self.sim_samples:
            f = s.get('f') or s.get('features')
            if f and len(f) == N_FEATURES:
                X.append(f)
                y.append(1.0 if (s.get('y', s.get('label')) == 1) else 0.0)
                w.append(SIM_WEIGHT)
        if not X:
            return None, None, None
        return np.array(X, dtype=float), np.array(y), np.array(w)

    def fit(self, iterations=400, lr=0.5):
        """Agirlikli lojistik regresyon - tum veriyle toplu egitim."""
        X, y, w = self._dataset()
        if X is None or len(X) < 5:
            self.fit_info = {'n': 0 if X is None else int(len(X))}
            return self.fit_info
        wsum = w.sum()
        weights = np.array(self.weights, dtype=float)
        bias = float(self.bias)
        for _ in range(iterations):
            z = np.clip(X.dot(weights) + bias, -20, 20)
            p = 1.0 / (1.0 + np.exp(-z))
            err = (p - y) * w
            grad_w = X.T.dot(err) / wsum + self.l2 * weights
            grad_b = err.sum() / wsum
            weights -= lr * grad_w
            bias -= lr * grad_b
        self.weights = weights
        self.bias = bias
        z = np.clip(X.dot(weights) + bias, -20, 20)
        p = 1.0 / (1.0 + np.exp(-z))
        acc = float((((p >= 0.5) == (y >= 0.5)) * w).sum() / wsum)
        base = float((y * w).sum() / wsum)
        self.fit_info = {
            'n': int(len(X)),
            'live': len(self.samples),
            'sim': len(self.sim_samples),
            'accuracy': round(acc * 100, 1),
            'base_win_rate': round(base * 100, 1),
            'fitted_at': datetime.now().isoformat(timespec='seconds'),
        }
        return self.fit_info

    def record_trade(self, signal, price, profit, grid_position_pct=None):
        """Canli islem sonucunu kaydet ve modeli yeniden egit."""
        if not self.enabled:
            return

        features = self.extract_features(signal, price, grid_position_pct)
        label = 1 if profit > 0 else 0
        sig = signal.get('signal', 'HOLD')

        self.samples.append({
            'features': [round(float(v), 5) for v in features],
            'label': label,
            'signal': sig,
            'profit': round(profit, 4),
            'time': datetime.now().isoformat()
        })
        if sig in self.signal_stats:
            self.signal_stats[sig]['wins' if profit > 0 else 'losses'] += 1

        self.fit()
        self._save_state()

    def set_sim_samples(self, samples, meta=None):
        """
        Gecmis grafik simulasyonundan gelen ornekler.
        samples: [{'f': [6 ozellik], 'y': 0/1, 'p': net_kar, 's': 'BUY'/'SELL'}]
        """
        self.sim_samples = list(samples or [])[-MAX_SIM_SAMPLES:]
        self.sim_meta = dict(meta or {})
        info = self.fit()
        self._save_state()
        log.info("[ML] Gecmis veriyle egitildi: {0} simulasyon + {1} canli ornek, dogruluk %{2}".format(
            len(self.sim_samples), len(self.samples), info.get('accuracy', '-')))
        return info

    def _predict_raw(self, features):
        z = float(np.dot(self.weights, features) + self.bias)
        return 1.0 / (1.0 + np.exp(-np.clip(z, -10, 10)))

    # ---------------- Sinyal guveni ----------------

    def get_confidence(self, signal, grid_position_pct=None):
        """
        Ogrenilmis guven (0-100). Yeterli kanit yoksa None
        (None -> islem engellenmez).
        """
        if not self.enabled:
            return None

        features = self.extract_features(signal, signal.get('price', 0), grid_position_pct)
        probability = self._predict_raw(features)

        win_w = 0.0
        tot_w = 0.0
        for s in self.samples:
            f = s.get('features')
            if f and len(f) == N_FEATURES and np.linalg.norm(np.array(f) - features) < SIMILAR_DIST:
                tot_w += 1.0
                win_w += 1.0 if s.get('label') == 1 else 0.0
        for s in self.sim_samples:
            f = s.get('f')
            if f and len(f) == N_FEATURES and np.linalg.norm(np.array(f) - features) < SIMILAR_DIST:
                tot_w += SIM_WEIGHT
                win_w += SIM_WEIGHT if s.get('y') == 1 else 0.0

        effective = len(self.samples) + SIM_WEIGHT * len(self.sim_samples)
        if tot_w >= 3:
            confidence = (probability * 0.4 + (win_w / tot_w) * 0.6) * 100
        elif effective >= 30:
            confidence = probability * 100
        else:
            return None

        return round(min(100, max(0, confidence)), 1)

    def should_take_trade(self, signal, min_confidence=55, grid_position_pct=None):
        confidence = self.get_confidence(signal, grid_position_pct)
        if confidence is None:
            return True, confidence
        return confidence >= min_confidence, confidence

    # ---------------- Raporlama ----------------

    def get_status(self):
        total = len(self.samples)
        wins = sum(1 for s in self.samples if s.get('label') == 1)
        sim_total = len(self.sim_samples)
        sim_wins = sum(1 for s in self.sim_samples if s.get('y') == 1)
        return {
            'enabled': self.enabled,
            'version': MODEL_VERSION,
            'samples': total,
            'win_rate': round((wins / total * 100) if total else 0, 1),
            'sim_samples': sim_total,
            'sim_win_rate': round((sim_wins / sim_total * 100) if sim_total else 0, 1),
            'sim_weight': SIM_WEIGHT,
            'buy': dict(self.signal_stats.get('BUY', {'wins': 0, 'losses': 0})),
            'sell': dict(self.signal_stats.get('SELL', {'wins': 0, 'losses': 0})),
            'weights': [round(float(w), 3) for w in self.weights],
            'bias': round(float(self.bias), 3),
            'fit': dict(self.fit_info),
            'learning_rate': self.learning_rate
        }

    def reset(self):
        self.samples.clear()
        self.sim_samples = []
        self.sim_meta = {}
        self.signal_stats = {'BUY': {'wins': 0, 'losses': 0}, 'SELL': {'wins': 0, 'losses': 0}}
        self.weights = np.zeros(N_FEATURES)
        self.bias = 0.0
        self.fit_info = {}
        self._save_state()
        log.info("[ML] Model sifirlandi")
