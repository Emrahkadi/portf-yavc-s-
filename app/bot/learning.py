"""
Online Learning Sinyal Motoru - ML benzeri, saf numpy
Gecmis islemlerden ogrenir ve sinyal guvenini hesaplar.

Yontem:
1. Ozellik vektoru (features) olustur: RSI, trend, volatilite, grid konumu
2. Basari (win/loss) etiketlerini sakla
3. Kayan pencere ile "benzer durumlarin basari oranini" hesapla
4. Bu orani sinyal guveni olarak kullan

Ek paket gerektirmez (numpy yeterli), hizlidir ve anlasilirdir.
"""
import json
import os
from collections import deque
from datetime import datetime

import numpy as np

from bot.logger import log


MODEL_VERSION = 2


class OnlineLearner:
    """
    Cevrimici ogrenen sinyal motoru.
    Gecmis islem sonuclarindan ogrenir, benzer piyasa durumlarinda
    sinyalin gucunu artirir veya azaltir.
    """

    def __init__(self, state_file='data/learning_state.json'):
        self.state_file = state_file
        self.enabled = os.getenv('LEARNING_ENABLED', 'true').lower() == 'true'

        # Ozellik vektorlari + etiketler (son N islem)
        self.samples = deque(maxlen=500)

        # Sinyal bazli istatistikler
        self.signal_stats = {
            'BUY': {'wins': 0, 'losses': 0},
            'SELL': {'wins': 0, 'losses': 0}
        }

        # Ozellik agirliklari (basit perceptron benzeri)
        self.weights = np.zeros(6)
        self.learning_rate = float(os.getenv('LEARNING_RATE', '0.01'))

        self._load_state()

        if self.enabled:
            log.info("[ML] Online ogrenme motoru aktif ({0} ornek)".format(len(self.samples)))
        else:
            log.info("[ML] Online ogrenme devre disi")

    # ---------------- Durum kaydetme ----------------

    def _load_state(self):
        # ONEMLI: Once SQLite'a bak. DB restart'larda modeli korur.
        # JSON dosyasi yedek olarak kalir (migration / geri donus).
        data = None
        try:
            from bot.database import get_db
            db = get_db()
            if db:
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

        # v1 modeller KAPANIS anindaki sinyalle (ve analizor sinyaline gore
        # is_buy) egitilmisti -> etiketler ile ozellikler eslesmiyordu.
        # Bu veri modele zarar verir; bir kez sifirlanir.
        if int(data.get('version', 1) or 1) < MODEL_VERSION:
            log.warning("[ML] Eski model (v{0}) yanlis ozelliklerle egitilmisti - "
                        "sifirdan ogrenmeye baslaniyor".format(data.get('version', 1)))
            return

        try:
            self.signal_stats = data.get('signal_stats', self.signal_stats)
            self.weights = np.array(data.get('weights', list(self.weights)))
            self.samples = deque(data.get('samples', []), maxlen=500)
        except Exception as e:
            log.warning("[ML] Model verisi bozuk: {0}".format(e))

    def _save_state(self):
        payload = {
            'version': MODEL_VERSION,
            'signal_stats': self.signal_stats,
            'weights': list(map(float, self.weights)),
            'samples': list(self.samples),
            'updated_at': datetime.now().isoformat()
        }
        # Once DB'ye yaz (kalici kaynak)
        try:
            from bot.database import get_db
            db = get_db()
            if db:
                db.set_model_state('learning', payload)
        except Exception as e:
            log.warning("[DB] Ogrenme modeli kaydedilemedi: {0}".format(e))

        # JSON yedek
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
        Sinyalden ozellik vektoru uret
        [rsi_norm, trend_enc, volatility, grid_pos, is_buy, momentum]
        """
        rsi = signal.get('rsi', 50) / 100.0
        trend = signal.get('trend', 'YATAY')
        vol = min(signal.get('volatility', 1) / 3.0, 1.0)
        grid_pos = (grid_position_pct / 100.0) if grid_position_pct is not None else 0.5

        trend_enc = 0.0
        if trend == 'YUKSELEN':
            trend_enc = 1.0
        elif trend == 'DUSEN':
            trend_enc = -1.0

        is_buy = 1.0 if signal.get('signal') == 'BUY' else 0.0

        # Momentum: grid ortasina uzaklik
        momentum = grid_pos - 0.5

        return np.array([rsi, trend_enc, vol, grid_pos, is_buy, momentum])

    # ---------------- Ogrenme ----------------

    def record_trade(self, signal, price, profit, grid_position_pct=None):
        """
        Islem sonucunu kaydet ve modeli guncelle
        """
        if not self.enabled:
            return

        features = self.extract_features(signal, price, grid_position_pct)
        label = 1 if profit > 0 else 0

        self.samples.append({
            'features': list(map(float, features)),
            'label': label,
            'signal': signal.get('signal', 'HOLD'),
            'profit': round(profit, 4),
            'time': datetime.now().isoformat()
        })

        # Sinyal bazli istatistik
        sig = signal.get('signal', 'HOLD')
        if sig in self.signal_stats:
            if profit > 0:
                self.signal_stats[sig]['wins'] += 1
            else:
                self.signal_stats[sig]['losses'] += 1

        # Agirliklari guncelle (basit perceptron - hata duzeltme)
        predicted = self._predict_raw(features)
        error = label - predicted
        self.weights += self.learning_rate * error * features

        # Agirliklari normalize et (buyuk degerlere kacmasin)
        norm = np.linalg.norm(self.weights)
        if norm > 10:
            self.weights = self.weights / norm * 10

        self._save_state()

    def _predict_raw(self, features):
        """Ham tahmin (0-1 arasi olasilik)"""
        dot = np.dot(self.weights, features)
        return 1.0 / (1.0 + np.exp(-np.clip(dot, -10, 10)))

    # ---------------- Sinyal guveni ----------------

    def get_confidence(self, signal, grid_position_pct=None):
        """
        Mevcut sinyal icin ogrenilmis guven degeri (0-100)
        Yeterli veri yoksa None doner
        """
        if not self.enabled:
            return None

        features = self.extract_features(signal, signal.get('price', 0), grid_position_pct)
        probability = self._predict_raw(features)

        # Benzer orneklerin gercek basari orani (guvenilir yontem)
        similar_wins = 0
        similar_total = 0
        for sample in self.samples:
            s_features = np.array(sample['features'])
            # Ozellik uzayinda yakinlik (euclidean)
            distance = np.linalg.norm(s_features - features)
            if distance < 0.35:
                similar_total += 1
                if sample['label'] == 1:
                    similar_wins += 1

        if similar_total >= 3:
            empirical_wr = similar_wins / similar_total
            # Model olasiligi ile birlestir
            confidence = (probability * 0.4 + empirical_wr * 0.6) * 100
        elif len(self.samples) >= 10:
            confidence = probability * 100
        else:
            return None

        return round(min(100, max(0, confidence)), 1)

    def should_take_trade(self, signal, min_confidence=55, grid_position_pct=None):
        """
        Sinyal yeterince guvenli mi? (yeterli veri yoksa True doner)
        """
        confidence = self.get_confidence(signal, grid_position_pct)
        if confidence is None:
            return True, confidence
        return confidence >= min_confidence, confidence

    # ---------------- Raporlama ----------------

    def get_status(self):
        """Dashboard icin durum"""
        total = len(self.samples)
        wins = sum(1 for s in self.samples if s['label'] == 1)

        return {
            'enabled': self.enabled,
            'samples': total,
            'win_rate': round((wins / total * 100) if total else 0, 1),
            'buy': dict(self.signal_stats.get('BUY', {'wins': 0, 'losses': 0})),
            'sell': dict(self.signal_stats.get('SELL', {'wins': 0, 'losses': 0})),
            'weights': [round(float(w), 3) for w in self.weights],
            'learning_rate': self.learning_rate
        }

    def reset(self):
        """Modeli sifirla"""
        self.samples.clear()
        self.signal_stats = {'BUY': {'wins': 0, 'losses': 0}, 'SELL': {'wins': 0, 'losses': 0}}
        self.weights = np.zeros(6)
        self._save_state()
        log.info("[ML] Model sifirlandi")
