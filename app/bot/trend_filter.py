"""
Trend filtresi - grid'in trende KARSI pozisyon acmasini engeller.

Grid stratejisi yatay piyasada kazanir, guclu trendde ise surekli trendin
tersine pozisyon biriktirip stop olur. Bu filtre:
  - Fiyat EMA'nin threshold% ALTINDA ve EMA dusuyorsa  -> yeni LONG yok
  - Fiyat EMA'nin threshold% USTUNDE ve EMA yukseliyorsa -> yeni SHORT yok
Trend yonundeki acilislar ve tum kapanislar serbesttir.
"""


class TrendFilter:

    def __init__(self, period=96, threshold_pct=0.5):
        self.period = max(2, int(period))
        self.threshold = float(threshold_pct) / 100.0
        self.alpha = 2.0 / (self.period + 1)
        self.ema = None
        self.prev_ema = None
        self.count = 0

    def update(self, price):
        price = float(price)
        self.prev_ema = self.ema
        self.ema = price if self.ema is None else (
            self.ema + self.alpha * (price - self.ema))
        self.count += 1
        return self.ema

    def seed(self, prices):
        for p in prices:
            self.update(p)

    @property
    def ready(self):
        return self.ema is not None and self.count >= self.period

    def direction(self, price):
        """'down' | 'up' | 'flat'"""
        if not self.ready or self.prev_ema is None:
            return 'flat'
        slope = self.ema - self.prev_ema
        if price < self.ema * (1 - self.threshold) and slope < 0:
            return 'down'
        if price > self.ema * (1 + self.threshold) and slope > 0:
            return 'up'
        return 'flat'

    def allows(self, side, price):
        d = self.direction(price)
        if d == 'down' and side == 'buy':
            return False
        if d == 'up' and side == 'sell':
            return False
        return True

    def get_status(self, price=None):
        return {'ema': round(self.ema, 4) if self.ema else None,
                'period': self.period,
                'threshold_pct': round(self.threshold * 100, 3),
                'direction': self.direction(price) if price else 'flat',
                'ready': self.ready}
