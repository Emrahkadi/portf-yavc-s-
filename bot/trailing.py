"""
Trailing Stop & Trailing Take-Profit Motoru

Sabit TP/SL yerine kârı takip eden (trailing) mekanizma.
Fiyat lehine gittikçe stop seviyesi yukarı taşınır -> kâr kilitlenir.

Ornek (LONG, entry 43000, trail %1):
  Fiyat 44000 -> stop 43570'ye taşınır (giriş + %1.3 kâr)
  Fiyat 44500 -> stop 44055'e taşınır
  Fiyat 43000'e dönse bile 44055'ten kapanır -> kâr korunur
"""
from bot.logger import log


class TrailingStop:
    """Tek bir pozisyon için trailing stop takibi"""

    def __init__(self, entry_price, side, trail_pct=None, activation_pct=None):
        self.entry_price = entry_price
        self.side = side                    # 'buy' (long) veya 'sell' (short)
        self.trail_pct = trail_pct if trail_pct is not None else 1.0
        self.activation_pct = activation_pct if activation_pct is not None else 0.3
        self.stop_price = None              # aktif trail stop fiyati
        self.highest = entry_price          # LONG icin en yuksek, SHORT icin en dusuk
        self.activated = False
        self.tp_hits = []                   # kismi kar alimlari (multi-TP)

    # ------------------------------------------------------------------
    def _favorable_pct(self, price):
        """Fiyat lehine yuzde"""
        if self.side == 'buy':
            return (price - self.entry_price) / self.entry_price * 100
        return (self.entry_price - price) / self.entry_price * 100

    def _stop_for_price(self, price):
        """Fiyattan trail stop hesapla"""
        if self.side == 'buy':
            return price * (1 - self.trail_pct / 100)
        return price * (1 + self.trail_pct / 100)

    def update(self, price):
        """
        Fiyat guncelle - trail stop ve TP durumunu dondurur.
        Donus: {'stop_hit': bool, 'tp_hit': bool, 'stop_price': float,
                'unrealized_pct': float}
        """
        if price <= 0:
            return {'stop_hit': False, 'tp_hit': False,
                    'stop_price': self.stop_price, 'unrealized_pct': 0.0}

        # En iyi fiyati takip et
        if self.side == 'buy':
            if price > self.highest:
                self.highest = price
        else:
            if price < self.highest:
                self.highest = price

        favorable = self._favorable_pct(price)

        # Trail stop'u aktiflestir
        if not self.activated and favorable >= self.activation_pct:
            self.activated = True
            self.stop_price = self._stop_for_price(self.highest)
            log.info("[TRAIL] Aktif: giriş {0:.2f}, fiyat {1:.2f}, stop {2:.2f}".format(
                self.entry_price, price, self.stop_price))

        # Trail stop'u guncelle (sadece yonu iyilestir)
        if self.activated:
            new_stop = self._stop_for_price(self.highest)
            if self.side == 'buy':
                if new_stop > self.stop_price:
                    self.stop_price = new_stop
            else:
                if new_stop < self.stop_price:
                    self.stop_price = new_stop

        # Stop tetiklendi mi?
        stop_hit = False
        if self.activated and self.stop_price:
            if self.side == 'buy':
                stop_hit = price <= self.stop_price
            else:
                stop_hit = price >= self.stop_price

        return {
            'stop_hit': stop_hit,
            'tp_hit': False,
            'stop_price': round(self.stop_price, 2) if self.stop_price else None,
            'unrealized_pct': round(favorable, 3),
            'activated': self.activated
        }

    def to_dict(self):
        return {
            'entry_price': round(self.entry_price, 2),
            'side': self.side,
            'trail_pct': self.trail_pct,
            'activated': self.activated,
            'stop_price': round(self.stop_price, 2) if self.stop_price else None,
            'highest': round(self.highest, 2),
            'tp_hits': self.tp_hits
        }


class MultiTakeProfit:
    """
    Kademeli kar alim (multi-TP).
    Ornek: %1 -> TP1 (emirin %40'i), %2 -> TP2 (%35'i), %3.5 -> TP3 (kalan %25)
    Grid'in "ya hep ya hic" yaklasimini yumuşatir.
    """

    def __init__(self, levels=None):
        # varsayilan: [(1.0, 0.40), (2.0, 0.35), (3.5, 0.25)]
        self.levels = levels or [
            (1.0, 0.40),
            (2.0, 0.35),
            (3.5, 0.25)
        ]
        self.hits = []          # tetiklenen TP indexleri

    def check(self, favorable_pct):
        """Yeni tetiklenen TP seviyeleri dondurur"""
        newly = []
        for i, (pct, fraction) in enumerate(self.levels):
            if i in self.hits:
                continue
            if favorable_pct >= pct:
                self.hits.append(i)
                newly.append({'index': i, 'pct': pct, 'fraction': fraction})
        return newly

    def remaining_fraction(self):
        """Kalan pozisyon orani"""
        used = sum(self.levels[i][1] for i in self.hits)
        return max(0.0, 1.0 - used)

    def reset(self):
        self.hits = []

    def to_dict(self):
        return {
            'levels': [{'pct': p, 'fraction': f, 'hit': i in self.hits}
                       for i, (p, f) in enumerate(self.levels)],
            'hit_count': len(self.hits),
            'remaining': round(self.remaining_fraction(), 3)
        }
