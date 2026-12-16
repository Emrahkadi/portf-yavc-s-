"""
Performans Metrikleri - Risk Ayarlı Getiri

Sadece "kac para kazandim" degil, "kazanma riski ne kadar" olcer.

Metrikler:
  Sharpe  = (ort getiri - risksiz) / standart sapma
  Sortino = (ort getiri - risksiz) / downside sapma
  Calmar  = yillik getiri / max drawdown
  Profit Factor = toplam kazanc / toplam kayip
  Expectancy = (win_rate * avg_win) - (loss_rate * avg_loss)
"""
import math
from bot.logger import log


class PerformanceMetrics:
    """Trade sonuclarindan risk ayarli getiri metrikleri"""

    def __init__(self, risk_free_rate_pct=0.0, periods_per_year=365):
        self.risk_free_rate_pct = risk_free_rate_pct
        self.periods_per_year = periods_per_year
        self.trades = []          # {'profit': float, 'balance': float, 'time': str}
        self.equity_curve = []    # bakiye serisi

    # ------------------------------------------------------------------
    def record_trade(self, profit, balance=None):
        """Islem sonucunu kaydet"""
        self.trades.append({'profit': profit, 'balance': balance})
        if balance is not None:
            self.equity_curve.append(balance)
        return len(self.trades)

    def reset(self):
        self.trades = []
        self.equity_curve = []

    # ------------------------------------------------------------------
    @property
    def total_trades(self):
        return len(self.trades)

    @property
    def wins(self):
        return [t for t in self.trades if t['profit'] > 0]

    @property
    def losses(self):
        return [t for t in self.trades if t['profit'] < 0]

    @property
    def win_rate(self):
        if not self.trades:
            return 0.0
        return len(self.wins) / len(self.trades) * 100

    @property
    def avg_win(self):
        w = self.wins
        return sum(t['profit'] for t in w) / len(w) if w else 0.0

    @property
    def avg_loss(self):
        """Ortalama kayip (pozitif deger olarak)"""
        losses = [abs(t['profit']) for t in self.losses]
        return sum(losses) / len(losses) if losses else 0.0

    @property
    def total_profit(self):
        return sum(t['profit'] for t in self.trades)

    @property
    def profit_factor(self):
        """Toplam kazanc / toplam kayip"""
        gross_win = sum(t['profit'] for t in self.wins)
        gross_loss = sum(abs(t['profit']) for t in self.losses)
        if gross_loss <= 0:
            return float('inf') if gross_win > 0 else 0.0
        return gross_win / gross_loss

    @property
    def expectancy(self):
        """Beklenen deger (islem basina)"""
        if not self.trades:
            return 0.0
        wr = self.win_rate / 100
        return wr * self.avg_win - (1 - wr) * self.avg_loss

    # ------------------------------------------------------------------
    def returns_series(self):
        """Islem bazli getiri serisi (yuzde)"""
        out = []
        prev = None
        for t in self.trades:
            if t['balance'] is not None:
                if prev is not None and prev > 0:
                    out.append((t['balance'] - prev) / prev * 100)
                prev = t['balance']
            else:
                out.append(t['profit'])
        return out

    def sharpe_ratio(self):
        """Sharpe ratio (islem bazli, yillik degerlendirmeye uygun)"""
        rets = self.returns_series()
        if len(rets) < 2:
            return 0.0

        mean = sum(rets) / len(rets)
        variance = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        std = math.sqrt(variance)

        if std <= 0:
            return 0.0

        sharpe = (mean - self.risk_free_rate_pct) / std
        # Yilliklestir
        return sharpe * math.sqrt(self.periods_per_year)

    def sortino_ratio(self):
        """Sortino ratio - sadece downside riski olcer"""
        rets = self.returns_series()
        if len(rets) < 2:
            return 0.0

        mean = sum(rets) / len(rets)
        downside = [min(0, r) for r in rets]
        downside_var = sum(d ** 2 for d in downside) / len(downside)
        downside_std = math.sqrt(downside_var)

        if downside_std <= 0:
            return 0.0

        sortino = (mean - self.risk_free_rate_pct) / downside_std
        return sortino * math.sqrt(self.periods_per_year)

    def max_drawdown(self):
        """Max drawdown (yuzde) ve maksimum düşüş noktası"""
        if len(self.equity_curve) < 2:
            return {'pct': 0.0, 'peak': 0, 'trough': 0}

        peak = self.equity_curve[0]
        peak_idx = 0
        max_dd = 0.0
        dd_peak = 0
        dd_trough = 0

        for i, val in enumerate(self.equity_curve):
            if val > peak:
                peak = val
                peak_idx = i
            if peak > 0:
                dd = (peak - val) / peak * 100
                if dd > max_dd:
                    max_dd = dd
                    dd_peak = peak_idx
                    dd_trough = i

        return {'pct': round(max_dd, 2), 'peak': dd_peak, 'trough': dd_trough}

    def calmar_ratio(self):
        """Calmar ratio = yillik getiri / max drawdown"""
        md = self.max_drawdown()['pct']
        if md <= 0:
            return 0.0

        rets = self.returns_series()
        if not rets:
            return 0.0

        mean_per_trade = sum(rets) / len(rets)
        annual = mean_per_trade * self.periods_per_year
        return annual / md

    def get_status(self):
        """Dashboard icin ozet"""
        md = self.max_drawdown()
        pf = self.profit_factor

        return {
            'total_trades': self.total_trades,
            'wins': len(self.wins),
            'losses': len(self.losses),
            'win_rate': round(self.win_rate, 1),
            'total_profit': round(self.total_profit, 2),
            'avg_win': round(self.avg_win, 3),
            'avg_loss': round(self.avg_loss, 3),
            'profit_factor': (round(pf, 2) if pf != float('inf') else 'inf'),
            'expectancy': round(self.expectancy, 3),
            'sharpe': round(self.sharpe_ratio(), 2),
            'sortino': round(self.sortino_ratio(), 2),
            'calmar': round(self.calmar_ratio(), 2),
            'max_drawdown': md['pct'],
            'equity_points': len(self.equity_curve)
        }
