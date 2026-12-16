"""
Slippage / Spread Korumasi
Emir gonderilmeden once spread ve fiyat kaymasini kontrol eder.
"""
import time
from config import Config
from bot.logger import log


class SlippageGuard:
    """
    Emir gonderilmeden once:
    - Spread cok genisse engelle
    - Fiyat beklenenden cok kaydiysa engelle
    - Emir tipine gore limit/market esik degerleri
    """

    def __init__(self, max_slippage_pct=None, max_spread_pct=None):
        self.max_slippage_pct = (max_slippage_pct if max_slippage_pct is not None
                                 else Config.MAX_SLIPPAGE_PCT)
        self.max_spread_pct = (max_spread_pct if max_spread_pct is not None
                               else Config.MAX_SPREAD_PCT)
        self.enabled = Config.SLIPPAGE_ENABLED
        self.blocked_count = 0
        self.last_spread = 0.0
        self.last_slippage = 0.0
        self.history = []

    # ------------------------------------------------------------------
    def check_spread(self, ticker):
        """
        Spread kontrolu.
        ticker: {'bid': float, 'ask': float}
        Returns: (ok, reason, spread_pct)
        """
        if not self.enabled or not ticker:
            return True, '', 0.0

        bid = ticker.get('bid') or 0
        ask = ticker.get('ask') or 0

        if bid <= 0 or ask <= 0:
            return True, '', 0.0

        mid = (bid + ask) / 2
        if mid <= 0:
            return True, '', 0.0

        spread_pct = (ask - bid) / mid * 100
        self.last_spread = spread_pct

        if spread_pct > self.max_spread_pct:
            self.blocked_count += 1
            log.warning("⚠️ [SLIP] Spread cok genis: {0:.4f}% (limit {1}%) - emir engellendi".format(
                spread_pct, self.max_spread_pct))
            self._record('spread', spread_pct)
            return False, 'Spread çok geniş ({0:.3f}%)'.format(spread_pct), spread_pct

        return True, '', spread_pct

    # ------------------------------------------------------------------
    def check_slippage(self, intended_price, current_price, order_type='limit'):
        """
        Fiyat kaymasi kontrolu.
        - limit emir: fiyat kaydiysa gonderme (limit zaten korur ama yine de)
        - market emir: kayma toleransi asiliyorsa gonderme
        Returns: (ok, reason, slippage_pct)
        """
        if not self.enabled or not intended_price or not current_price:
            return True, '', 0.0

        slippage_pct = abs(current_price - intended_price) / intended_price * 100
        self.last_slippage = slippage_pct

        if order_type == 'market':
            if slippage_pct > self.max_slippage_pct:
                self.blocked_count += 1
                log.warning("⚠️ [SLIP] Fiyat kaymasi {0:.4f}% (limit {1}%) - emir engellendi".format(
                    slippage_pct, self.max_slippage_pct))
                self._record('slippage', slippage_pct)
                return False, 'Fiyat kayması çok yüksek ({0:.3f}%)'.format(slippage_pct), slippage_pct

        return True, '', slippage_pct

    # ------------------------------------------------------------------
    def check_order(self, ticker, intended_price=None, order_type='limit'):
        """
        Birleşik kontrol: spread + slippage.
        Returns: (ok, reason, info_dict)
        """
        info = {
            'spread_pct': 0.0,
            'slippage_pct': 0.0,
            'bid': 0.0,
            'ask': 0.0,
        }

        if not self.enabled:
            return True, '', info

        ok, reason, spread = self.check_spread(ticker)
        info['spread_pct'] = round(spread, 4)
        if ticker:
            info['bid'] = ticker.get('bid') or 0
            info['ask'] = ticker.get('ask') or 0
        if not ok:
            return False, reason, info

        if intended_price:
            current = ticker.get('last') if ticker else None
            if current:
                ok2, reason2, slip = self.check_slippage(
                    intended_price, current, order_type)
                info['slippage_pct'] = round(slip, 4)
                if not ok2:
                    return False, reason2, info

        return True, '', info

    # ------------------------------------------------------------------
    def _record(self, kind, value):
        """Kisa gecmis tut (son 50)"""
        self.history.append({
            'time': time.time(),
            'kind': kind,
            'value': round(value, 4)
        })
        if len(self.history) > 50:
            self.history = self.history[-50:]

    def get_status(self):
        """Dashboard icin durum"""
        return {
            'enabled': self.enabled,
            'max_slippage_pct': self.max_slippage_pct,
            'max_spread_pct': self.max_spread_pct,
            'last_spread_pct': round(self.last_spread, 4),
            'last_slippage_pct': round(self.last_slippage, 4),
            'blocked_count': self.blocked_count,
            'recent_blocks': self.history[-5:]
        }
