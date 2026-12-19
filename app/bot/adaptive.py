"""
Adaptive Engine - Online ogrenme ile parametreleri otomatik ayarlar
Gecmis performansa bakarak TP/SL, grid araligi ve risk limitlerini gunceller.

Yontem: "Bandit" (multi-armed bandit) yaklasimi + Bayesian guncelleme
- Her strateji adayinin (kombinasyon) basarisi tutulur
- Basarili kombinasyonlar daha fazla denenir
- Kayan pencere ile eski veriler unutulur
"""
import json
import os
from collections import defaultdict
from datetime import datetime

from bot.logger import log


class AdaptiveEngine:
    """
    Adaptif parametre motoru.
    Botun TP/SL ve grid ayarlarini canli performansa gore ayarlar.
    """

    # Onerilen parametre kombinasyonlari (kazananlar onecelikli denenir)
    STRATEGIES = [
        {'name': 'conservative', 'take_profit': 1.5, 'stop_loss': 3.0, 'grid_range': 8.0},
        {'name': 'balanced',    'take_profit': 1.0, 'stop_loss': 2.5, 'grid_range': 6.0},
        {'name': 'moderate',    'take_profit': 0.8, 'stop_loss': 2.0, 'grid_range': 5.0},
        {'name': 'aggressive',  'take_profit': 0.5, 'stop_loss': 1.5, 'grid_range': 4.0},
        {'name': 'scalp',       'take_profit': 0.35, 'stop_loss': 1.0, 'grid_range': 3.0},
    ]

    def __init__(self, state_file='data/adaptive_state.json'):
        self.state_file = state_file
        self.enabled = os.getenv('ADAPTIVE_ENABLED', 'true').lower() == 'true'

        # Her strateji icin: {"wins": int, "losses": int, "profit": float}
        self.stats = defaultdict(lambda: {'wins': 0, 'losses': 0, 'profit': 0.0})

        # UCB degerleri (Ucimustan guvenli Ust Confidence Bound)
        self.exploration = float(os.getenv('ADAPTIVE_EXPLORATION', '0.15'))
        self.min_trades_before_switch = 8
        self.current_strategy = None
        self.current_strategy_since = None
        self.total_trades = 0

        self._load_state()

        if self.enabled:
            log.info("[ADAPTIVE] Adaptif motor aktif - {0} strateji adayi".format(
                len(self.STRATEGIES)))
        else:
            log.info("[ADAPTIVE] Adaptif motor devre disi")

    # ---------------- Kalicilik ----------------

    def _load_state(self):
        """Durumu yukle - once DB, sonra JSON yedek"""
        data = None
        try:
            from bot.database import get_db
            db = get_db()
            if db:
                data = db.get_model_state('adaptive')
                if data:
                    log.info("[DB] Adaptif durum DB'den yuklendi")
        except Exception as e:
            log.warning("[DB] Adaptif durum DB'den yuklenemedi: {0}".format(e))

        if not data:
            try:
                if os.path.exists(self.state_file):
                    with open(self.state_file, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                    log.info("[ADAPTIVE] Kayitli durum yuklendi (JSON)")
            except Exception as e:
                log.warning("[ADAPTIVE] Durum yuklenemedi: {0}".format(e))

        if not data:
            return

        try:
            self.stats = defaultdict(
                lambda: {'wins': 0, 'losses': 0, 'profit': 0.0},
                {k: dict(v) for k, v in data.get('stats', {}).items()}
            )
            self.current_strategy = data.get('current_strategy')
            self.total_trades = data.get('total_trades', 0)
            log.info("[ADAPTIVE] Kayitli durum yuklendi ({0} islem)".format(self.total_trades))
        except Exception as e:
            log.warning("[ADAPTIVE] Durum verisi bozuk: {0}".format(e))

    def _save_state(self):
        """Durumu kaydet - once DB, sonra JSON yedek"""
        since = self.current_strategy_since
        since_str = since.isoformat() if hasattr(since, 'isoformat') else since
        payload = {
            'stats': {k: dict(v) for k, v in self.stats.items()},
            'current_strategy': self.current_strategy,
            'current_strategy_since': since_str,
            'total_trades': self.total_trades,
            'updated_at': datetime.now().isoformat()
        }

        try:
            from bot.database import get_db
            db = get_db()
            if db:
                db.set_model_state('adaptive', payload)
        except Exception as e:
            log.warning("[DB] Adaptif durum kaydedilemedi: {0}".format(e))

        try:
            d = os.path.dirname(self.state_file)
            if d:
                os.makedirs(d, exist_ok=True)
            with open(self.state_file, 'w', encoding='utf-8') as f:
                json.dump(payload, f, indent=2)
        except Exception as e:
            log.warning("[ADAPTIVE] Durum kaydedilemedi: {0}".format(e))

    # ---------------- Strateji secimi ----------------

    def get_strategy(self):
        """Aktif stratejiyi dondur"""
        if not self.enabled:
            return self.STRATEGIES[1]

        if self.current_strategy is None:
            self.current_strategy = self._select_best_strategy()
            self.current_strategy_since = datetime.now()
            log.info("[ADAPTIVE] Baslangic stratejisi: {0}".format(self.current_strategy['name']))
            self._save_state()

        return self.current_strategy

    def _select_best_strategy(self):
        """En iyi stratejiyi sec (UCB)"""
        total = sum(s['wins'] + s['losses'] for s in self.stats.values())

        if total == 0:
            # Ilk seferde balanced ile basla
            return self.STRATEGIES[1]

        best = None
        best_score = -999

        for strat in self.STRATEGIES:
            stat = self.stats[strat['name']]
            n = stat['wins'] + stat['losses']

            if n == 0:
                # Hi denenmemis - keif degeri ver
                score = 999
            else:
                win_rate = stat['wins'] / n
                # UCB: ust guven sinir
                exploration_bonus = self.exploration * (2 ** 0.5)
                score = win_rate + exploration_bonus / ((n + 1) ** 0.5)

            if score > best_score:
                best_score = score
                best = strat

        return best

    # ---------------- Ogrenme ----------------

    def record_trade(self, profit, reason=None, strategy=None):
        """
        Islem sonucunu ogren.
        strategy: islemin ACILDIGI andaki strateji adi. Verilmezse
        guncel strateji kullanilir (eski davranis: sonuc, islem sirasinda
        degisen yeni stratejiye yaziliyordu -> yanlis atama).
        """
        if not self.enabled:
            return

        names = {s['name'] for s in self.STRATEGIES}
        name = strategy if strategy in names else self.get_strategy()['name']

        self.stats[name]['profit'] += profit
        if profit > 0:
            self.stats[name]['wins'] += 1
        else:
            self.stats[name]['losses'] += 1

        self.total_trades += 1
        self._save_state()

    def maybe_switch(self):
        """Basari dusukse strateji degistir"""
        if not self.enabled:
            return None

        strat = self.get_strategy()
        stat = self.stats[strat['name']]
        n = stat['wins'] + stat['losses']

        if n < self.min_trades_before_switch:
            return None

        win_rate = stat['wins'] / n

        # Win rate %40 altindaysa ve yeterli veri varsa degistir
        if win_rate < 0.40:
            # En iyiyi bul (mevcut hariç)
            best = None
            best_wr = -1

            for s in self.STRATEGIES:
                if s['name'] == strat['name']:
                    continue
                s_stat = self.stats[s['name']]
                s_n = s_stat['wins'] + s_stat['losses']
                if s_n == 0:
                    continue
                s_wr = s_stat['wins'] / s_n
                if s_wr > best_wr:
                    best_wr = s_wr
                    best = s

            if best:
                log.info("[ADAPTIVE] Strateji degistirildi: {0} -> {1} (WR: {2:.0%} -> {3:.0%})".format(
                    strat['name'], best['name'], win_rate, best_wr))

                self.current_strategy = best
                self.current_strategy_since = datetime.now()
                self._save_state()
                return best

        return None

    # ---------------- Parametre uretimi ----------------

    def get_parameters(self):
        """Bot icin guncel parametreleri dondur"""
        strat = self.get_strategy()

        # Varsayilanlardan baslayip stratejiye gore ayarla
        base_tp = float(os.getenv('TAKE_PROFIT_PERCENT', '1.0'))
        base_sl = float(os.getenv('STOP_LOSS_PERCENT', '2.5'))
        base_grid = float(os.getenv('GRID_PERCENT_RANGE', '6.0'))

        # Strateji degerlerine gore adaptasyon (max %30 sapma limiti)
        tp = self._blend(base_tp, strat['take_profit'])
        sl = self._blend(base_sl, strat['stop_loss'])
        grid = self._blend(base_grid, strat['grid_range'])

        return {
            'take_profit': round(tp, 2),
            'stop_loss': round(sl, 2),
            'grid_range': round(grid, 2),
            'strategy': strat['name']
        }

    @staticmethod
    def _blend(base, target, max_deviation=0.30):
        """Temel ve hedef degeri guvenli sekilde birlestir"""
        if base <= 0:
            return target

        deviation = abs(target - base) / base
        if deviation > max_deviation:
            # Sapma limitini uygula
            diff = base * max_deviation
            if target > base:
                target = base + diff
            else:
                target = base - diff

        return target

    # ---------------- Raporlama ----------------

    def get_status(self):
        """Dashboard icin durum"""
        strat = self.get_strategy()
        stat = self.stats[strat['name']]
        n = stat.get('wins', 0) + stat.get('losses', 0)
        win_rate = (stat.get('wins', 0) / n * 100) if n else 0

        # Tum stratejilerin performansi
        leaderboard = []
        for s in self.STRATEGIES:
            s_stat = self.stats[s['name']]
            s_n = s_stat['wins'] + s_stat['losses']
            leaderboard.append({
                'name': s['name'],
                'trades': s_n,
                'win_rate': round((s_stat.get('wins', 0) / s_n * 100) if s_n else 0, 1),
                'profit': round(s_stat.get('profit', 0.0), 2),
                'current': s['name'] == strat['name']
            })

        leaderboard.sort(key=lambda x: x['profit'], reverse=True)

        return {
            'enabled': self.enabled,
            'current_strategy': strat['name'],
            'strategy_trades': n,
            'strategy_win_rate': round(win_rate, 1),
            'strategy_profit': round(stat.get('profit', 0.0), 2),
            'total_trades': self.total_trades,
            'leaderboard': leaderboard,
            'parameters': self.get_parameters()
        }

    def reset(self):
        """Ogrenme verisini sifirla"""
        self.stats = defaultdict(lambda: {'wins': 0, 'losses': 0, 'profit': 0.0})
        self.total_trades = 0
        self.current_strategy = None
        self._save_state()
        log.info("[ADAPTIVE] Ogrenme verisi sifirlandi")
