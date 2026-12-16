"""
Order Book Analizi - Emir Defteri Sinyalleri

Alis/satış duvarlarini analiz ederek fiyat yonu tahmini yapar.

Metrikler:
  imbalance = (bid_vol - ask_vol) / (bid_vol + ask_vol)
    > 0.2  -> ALIS baskisi (fiyat yukari)
    < -0.2 -> SATIS baskisi (fiyat asagi)

  spread = (ask - bid) / mid  -> likidite olcumu
  depth_ratio -> buyuk duvarin toplam hacme orani
  walls -> buyuk emir duvarlari (destek/destek)

Bu sinyal grid'in yon tespitine ek destek verir.
"""
import time
from bot.logger import log


class OrderBookAnalyzer:
    """Emir defteri analiz edici"""

    def __init__(self, depth=20, imbalance_threshold=0.2, wall_threshold=3.0):
        self.depth = depth                      # kac seviye analyze edilecek
        self.imbalance_threshold = imbalance_threshold
        self.wall_threshold = wall_threshold    # kac katlik duvar "buyuk" sayilir
        self.last_update = None
        self.cache = None
        self.cache_ttl = 2.0                   # saniye

    # ------------------------------------------------------------------
    def _fetch(self, exchange, symbol):
        """Order book verisini cek"""
        try:
            ob = exchange.fetch_order_book(symbol, limit=self.depth)
            return ob
        except Exception as e:
            log.warning("[OB] Order book alinamadi: {0}".format(e))
            return None

    def analyze(self, exchange, symbol, current_price=None):
        """
        Analiz yap.
        Donus: dict
        """
        # Cache kontrolu
        now = time.time()
        if self.cache and (now - self.last_update) < self.cache_ttl:
            return self.cache

        ob = self._fetch(exchange, symbol)
        if not ob:
            self.cache = {'error': 'order book alinamadi', 'analyzed': False}
            return self.cache

        bids = ob.get('bids', [])
        asks = ob.get('asks', [])

        if not bids or not asks:
            self.cache = {'error': 'order book bos', 'analyzed': False}
            return self.cache

        bid_vol = sum(b[1] for b in bids)
        ask_vol = sum(a[1] for a in asks)

        total_vol = bid_vol + ask_vol
        imbalance = 0.0
        if total_vol > 0:
            imbalance = (bid_vol - ask_vol) / total_vol

        best_bid = bids[0][0]
        best_ask = asks[0][0]
        mid = (best_bid + best_ask) / 2

        spread_pct = 0.0
        if mid > 0:
            spread_pct = (best_ask - best_bid) / mid * 100

        # En buyuk duvarlar
        bid_walls = self._find_walls(bids, 'buy')
        ask_walls = self._find_walls(asks, 'sell')

        # Sinyal
        if imbalance >= self.imbalance_threshold:
            signal = 'BUY'
            strength = min(1.0, abs(imbalance))
        elif imbalance <= -self.imbalance_threshold:
            signal = 'SELL'
            strength = min(1.0, abs(imbalance))
        else:
            signal = 'NEUTRAL'
            strength = abs(imbalance) / max(self.imbalance_threshold, 0.001)

        result = {
            'imbalance': round(imbalance, 4),
            'signal': signal,
            'strength': round(strength, 3),
            'bid_volume': round(bid_vol, 4),
            'ask_volume': round(ask_vol, 4),
            'best_bid': best_bid,
            'best_ask': best_ask,
            'mid_price': round(mid, 2),
            'spread_pct': round(spread_pct, 4),
            'bid_walls': bid_walls,
            'ask_walls': ask_walls,
            'depth': self.depth,
            'timestamp': time.time()
        }

        self.cache = result
        self.last_update = now
        return result

    def _find_walls(self, levels, side):
        """Buyuk emir duvarlarini bul"""
        if not levels:
            return []

        vols = [l[1] for l in levels]
        avg = sum(vols) / len(vols) if vols else 0

        walls = []
        for price, vol in levels:
            if avg > 0 and vol >= avg * self.wall_threshold:
                walls.append({
                    'price': price,
                    'volume': round(vol, 4),
                    'ratio': round(vol / avg, 2),
                    'side': side
                })

        walls.sort(key=lambda w: w['volume'], reverse=True)
        return walls[:3]

    def get_status(self):
        """Son analiz durumu"""
        if not self.cache:
            return {'analyzed': False}
        c = dict(self.cache)
        c['analyzed'] = True if 'error' not in c else False
        return c
