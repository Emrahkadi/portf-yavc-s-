"""
FIFO P&L - Gercek Borsa Muhasebesi

Borsalarda ortalama maliyet degil FIFO (Ilk Giren Ilk Cikar) kullanilir.
Alis emirleri bir "lot" (batch) listesi olarak tutulur, satista
en eski lot'tan satilir.

FIFO avantaji: Gercek borsadaki kâr/zarar hesabina birebir uyar.
Bakiye BTC = sum(lot.amount)
"""
from bot.logger import log


class FifoTracker:
    """FIFO pozisyon takipcisi"""

    def __init__(self):
        self.lots = []          # [{'price': float, 'amount': float, 'time': str}]

    # ------------------------------------------------------------------
    def add(self, price, amount, time_str=None):
        """Alis (long) lot ekle"""
        self.lots.append({
            'price': float(price),
            'amount': float(amount),
            'time': time_str
        })
        return len(self.lots)

    def remove(self, price, amount, time_str=None):
        """
        Satis (long) - FIFO ile kapat.
        Donus: (profit, matched_lots)
        """
        remaining = float(amount)
        profit = 0.0
        matched = []

        while remaining > 1e-12 and self.lots:
            lot = self.lots[0]
            if lot['amount'] <= remaining:
                # Lot tamamen kapatilir
                profit += (price - lot['price']) * lot['amount']
                matched.append({
                    'entry': lot['price'],
                    'amount': lot['amount'],
                    'profit': round((price - lot['price']) * lot['amount'], 4)
                })
                remaining -= lot['amount']
                self.lots.pop(0)
            else:
                # Lotun bir kismi kapanir
                part = remaining
                profit += (price - lot['price']) * part
                matched.append({
                    'entry': lot['price'],
                    'amount': round(part, 8),
                    'profit': round((price - lot['price']) * part, 4)
                })
                lot['amount'] -= part
                remaining = 0

        if remaining > 1e-12:
            # Kapanmayan kism - mevcut pozisyon fazlasi
            log.warning("[FIFO] Kapanmayan miktar: {0:.8f}".format(remaining))

        return profit, matched

    # ------------------------------------------------------------------
    def add_short(self, price, amount, time_str=None):
        """Satis (short) - short lot ekle"""
        self.lots.append({
            'price': float(price),
            'amount': -float(amount),      # negatif = short
            'time': time_str
        })

    def remove_short(self, price, amount):
        """Alis (short kapat) - FIFO ile"""
        remaining = float(amount)
        profit = 0.0
        matched = []

        while remaining > 1e-12 and self.lots:
            lot = self.lots[0]
            if lot['amount'] >= 0:
                # Long lot - short lotu kapatamaz, atla
                break

            lot_amount = abs(lot['amount'])
            if lot_amount <= remaining:
                profit += (lot['price'] - price) * lot_amount
                matched.append({
                    'entry': lot['price'],
                    'amount': lot_amount,
                    'profit': round((lot['price'] - price) * lot_amount, 4)
                })
                remaining -= lot_amount
                self.lots.pop(0)
            else:
                part = remaining
                profit += (lot['price'] - price) * part
                matched.append({
                    'entry': lot['price'],
                    'amount': round(part, 8),
                    'profit': round((lot['price'] - price) * part, 4)
                })
                lot['amount'] += part
                remaining = 0

        return profit, matched

    # ------------------------------------------------------------------
    @property
    def total_amount(self):
        """Toplam BTC (net)"""
        return sum(lot['amount'] for lot in self.lots)

    @property
    def avg_price(self):
        """Ortalama giris fiyati"""
        long_lots = [l for l in self.lots if l['amount'] > 0]
        if not long_lots:
            return 0.0
        total = sum(l['amount'] for l in long_lots)
        if total <= 0:
            return 0.0
        return sum(l['price'] * l['amount'] for l in long_lots) / total

    def unrealized_pnl(self, current_price):
        """Acik pozisyonun gerceklesmemis kar/zarari"""
        if not self.lots:
            return 0.0

        pnl = 0.0
        for lot in self.lots:
            if lot['amount'] > 0:
                pnl += (current_price - lot['price']) * lot['amount']
            else:
                pnl += (lot['price'] - current_price) * abs(lot['amount'])
        return pnl

    def reset(self):
        self.lots = []

    def get_status(self):
        return {
            'lot_count': len(self.lots),
            'total_btc': round(self.total_amount, 8),
            'avg_price': round(self.avg_price, 2),
            'lots': [
                {'price': round(l['price'], 2), 'amount': round(l['amount'], 8),
                 'time': l['time']}
                for l in self.lots[-10:]
            ]
        }
