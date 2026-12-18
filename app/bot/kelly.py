"""
Kelly Criterion - Pozisyon Boyutlandirma

Sabit emir tutari yerine, kazanma oranina gore otomatik boyutlandirma.
Kazaninca buyutur, kaybedince kuculur.

Kelly = (W - (1-W)/R) / R
  W = kazanma orani
  R = ortalama kazanc / ortalama kayip (pay/odds)

Guvenlik: Full Kelly cok agresiftir -> 1/4 Kelly (fraction) kullanilir.
Ayrıca hard cap: bakiyenin max %X'ini tek emirde kullanma.
"""
from config import Config
from bot.logger import log


class KellySizer:
    """Kelly criterion tabanli pozisyon boyutlandirma"""

    def __init__(self, fraction=0.25, max_cap_pct=0.15, min_amount=5.0, max_amount=None):
        """
        fraction: Kelly carpani (0.25 = 1/4 Kelly, guvenli)
        max_cap_pct: Tek emirde kullanilabilecek max bakiye orani
        min_amount: Minimum emir tutari (Binance min 5 USDT)
        max_amount: Mutlak max emir tutari
        """
        self.fraction = float(getattr(Config, 'KELLY_FRACTION', fraction))
        self.max_cap_pct = float(getattr(Config, 'KELLY_MAX_CAP_PCT', max_cap_pct))
        self.min_amount = float(getattr(Config, 'KELLY_MIN_AMOUNT', min_amount))
        self.max_amount = max_amount
        self.last_size = 0.0
        self.last_kelly_raw = 0.0

    # ------------------------------------------------------------------
    def calculate_kelly(self, win_rate_pct, avg_win, avg_loss):
        """
        Ham Kelly oranini hesapla.
        win_rate_pct: 0-100 arasi kazanma orani
        avg_win: ortalama kazanc (USDT)
        avg_loss: ortalama kayip (USDT, pozitif deger)
        Donus: 0.0 - 1.0 arası oran
        """
        if avg_loss <= 0 or avg_win <= 0:
            return 0.0

        w = win_rate_pct / 100.0
        if w <= 0 or w >= 1:
            return 0.0

        r = avg_win / avg_loss
        kelly = (w - (1 - w) / r) / r

        # Negatifse (beklenen zarar) islem yapma
        if kelly < 0:
            return 0.0

        return min(kelly, 1.0)

    def size(self, balance, win_rate_pct, avg_win, avg_loss, base_amount=None):
        """
        Emir tutarini hesapla.
        balance: guncel bakiye (USDT)
        Donus: (amount, info_dict)
        """
        info = {
            'balance': round(balance, 2),
            'win_rate': round(win_rate_pct, 1),
            'avg_win': round(avg_win, 3),
            'avg_loss': round(avg_loss, 3),
            'kelly_raw': 0.0,
            'kelly_fraction': 0.0,
            'capped': False,
            'reason': ''
        }

        if balance <= 0:
            info['reason'] = 'bakiye yok'
            return (0.0, info)

        # Veri yetersizse varsayilan tutari kullan
        if avg_win <= 0 or avg_loss <= 0 or win_rate_pct <= 0:
            base = base_amount if base_amount else Config.ORDER_AMOUNT
            amount = min(base, balance * self.max_cap_pct)
            # ONEMLI: Cap ile kuculen tutar minimumun altinda kalinca
            # 0 donmek "emir tutari 0" hatasina yol acardi ve bot
            # hic emir gondermiyordu. Bunun yerine taban tutar kullanilir
            # (Binance MIN_NOTIONAL = 5 USDT).
            if amount < self.min_amount:
                amount = base
                info['reason'] = 'yetersiz veri - taban tutar'
            else:
                info['reason'] = 'yetersiz veri - varsayilan'
            info['capped'] = True
            self.last_size = amount
            return (amount, info)

        kelly = self.calculate_kelly(win_rate_pct, avg_win, avg_loss)
        info['kelly_raw'] = round(kelly, 4)

        if kelly <= 0:
            # Beklenen zarar - minimum tutarla devam et ya da dur
            base = base_amount if base_amount else Config.ORDER_AMOUNT
            amount = min(base, balance * self.max_cap_pct)
            if amount < self.min_amount:
                amount = base
            info['reason'] = 'kelly <= 0 (riskli) - taban tutar'
            info['capped'] = True
            self.last_size = amount
            return (amount, info)

        # Kesirli Kelly
        fraction = kelly * self.fraction
        info['kelly_fraction'] = round(fraction, 4)

        amount = balance * fraction

        # Cap uygula
        cap = balance * self.max_cap_pct
        if amount > cap:
            amount = cap
            info['capped'] = True
            info['reason'] = 'cap uygulandi (max %{0:.0f})'.format(self.max_cap_pct * 100)

        # Maks limit
        if self.max_amount and amount > self.max_amount:
            amount = self.max_amount
            info['capped'] = True
            info['reason'] = 'maks tutar'

        # Minimum emir tutari (Binance 5 USDT)
        if amount < self.min_amount:
            # ONEMLI: 0 donmek yerine TABAN tutari kullan. 0 tutarla
            # emir gondermek "Miktar 0.0 minimum altinda" hatasina
            # yol acardi ve bot hic islem yapmiyordu.
            base = base_amount if base_amount else Config.ORDER_AMOUNT
            amount = base
            info['reason'] = 'kelly cap altinda - taban tutar'
            info['capped'] = True
        else:
            amount = round(amount, 2)
            if not info['reason']:
                info['reason'] = 'kelly {0:.1f}x'.format(self.fraction)

        self.last_size = amount
        self.last_kelly_raw = kelly
        return (amount, info)

    def get_status(self):
        return {
            'fraction': self.fraction,
            'max_cap_pct': self.max_cap_pct,
            'min_amount': self.min_amount,
            'last_size': round(self.last_size, 2),
            'last_kelly_raw': round(self.last_kelly_raw, 4)
        }
