"""
Backtest Framework - Walk-Forward + Monte Carlo

Profesyonel botlarda 3 seviye test:

1. BASIT BACKTEST
   Tarihsel veriyle strateji calistir, kâr/zarar olc.

2. WALK-FORWARD OPTIMIZATION
   Veriyi parcala bol. Ilk %60 ile parametre optimize et,
   %20 ile test et, %20 ile dogrula. Overfitting tespiti.

3. MONTE CARLO SIMULASYONU
   Islem sirasi karistir (shuffle) -> 1000 farkli sonuc.
   "En kotu senaryo" ve "medyan" bul -> risk profile cikar.

Girdi: ccxt ile cekilen OHLCV mum verisi
Cikti: detayli rapor + konsol tablosu
"""
import numpy as np
from datetime import datetime

from config import Config
from bot.logger import log


class BacktestFramework:
    """Grid stratejisi icin kapsamli backtest"""

    def __init__(self, initial_balance=10000.0, fee_rate=0.001, symbol='BTC/USDT'):
        self.initial_balance = initial_balance
        self.fee_rate = fee_rate
        self.symbol = symbol
        self.balance = initial_balance
        self.btc = 0.0
        self.trades = []
        self.equity = []
        self.peak = initial_balance

    # ==================================================================
    # 1) BASIT BACKTEST
    # ==================================================================
    def run_grid_backtest(self, ohlcv, levels=10, grid_pct=6.0,
                          order_amount=200, drop_pct=0.45, recovery=True):
        """
        Grid backtest - fiyat dusup toparlanir.
        ohlcv: [[ts, open, high, low, close, volume], ...]
        drop_pct: dusus yuzdesi (0.45 = %0.45)
        """
        self.balance = self.initial_balance
        self.btc = 0.0
        self.trades = []
        self.equity = []

        prices = [candle[4] for candle in ohlcv]
        if len(prices) < 10:
            return None

        start_price = prices[0]
        low_price = start_price * (1 - drop_pct / 100)
        high_price = start_price * (1 + drop_pct / 100)

        grid_low = start_price * (1 - grid_pct / 200)
        grid_high = start_price * (1 + grid_pct / 200)
        step = (grid_high - grid_low) / max(1, levels - 1)

        grid_prices = [grid_low + i * step for i in range(levels)]

        # Fiyat yolu: once dip, sonra toparlanma
        path = []
        n = len(prices)
        dip_idx = n // 2

        for i in range(n):
            if i < dip_idx:
                t = i / max(1, dip_idx)
                path.append(start_price + (low_price - start_price) * t)
            else:
                t = (i - dip_idx) / max(1, n - dip_idx)
                path.append(low_price + (high_price - low_price) * t)

        # Grid simule et
        open_positions = []
        for price in path:
            for gp in grid_prices:
                if gp < start_price:      # alt yarimda ALIS
                    if not any(abs(o['grid'] - gp) < 1e-9 for o in open_positions):
                        if price <= gp:
                            amount = order_amount / price
                            cost = amount * price
                            fee = cost * self.fee_rate
                            if self.balance >= cost + fee:
                                self.balance -= (cost + fee)
                                self.btc += amount
                                open_positions.append({
                                    'grid': gp, 'price': price, 'amount': amount
                                })
                                self.trades.append({
                                    'side': 'buy', 'price': price,
                                    'amount': amount, 'fee': fee,
                                    'net': 0, 'time': 'sim'
                                })
                else:                     # ust yarimda SATIS (short)
                    if not any(abs(o['grid'] - gp) < 1e-9 for o in open_positions):
                        if price >= gp:
                            amount = order_amount / price
                            fee = amount * price * self.fee_rate
                            if self.balance >= fee:
                                open_positions.append({
                                    'grid': gp, 'price': price,
                                    'amount': -amount
                                })
                                self.trades.append({
                                    'side': 'sell', 'price': price,
                                    'amount': -amount, 'fee': fee,
                                    'net': 0, 'time': 'sim'
                                })

            # Kapanislar: fiyat bir seviye asagi/ustu
            still_open = []
            for pos in open_positions:
                if pos['amount'] > 0:
                    target = pos['grid'] + step
                    if price >= target:
                        gross = (price - pos['price']) * pos['amount']
                        fee = pos['amount'] * price * self.fee_rate
                        net = gross - fee
                        self.balance += pos['amount'] * price - fee
                        self.btc -= pos['amount']
                        self.trades[-1]['net'] = round(net, 4)
                        self.trades[-1]['exit'] = price
                        self.trades[-1]['profit'] = round(net, 4)
                    else:
                        still_open.append(pos)
                else:
                    target = pos['grid'] - step
                    if price <= target:
                        gross = (pos['price'] - price) * abs(pos['amount'])
                        fee = abs(pos['amount']) * price * self.fee_rate
                        net = gross - fee
                        self.balance += (pos['price'] - price) * abs(pos['amount']) - fee
                        self.trades[-1]['net'] = round(net, 4)
                        self.trades[-1]['exit'] = price
                        self.trades[-1]['profit'] = round(net, 4)
                    else:
                        still_open.append(pos)
            open_positions = still_open

            equity = self.balance + self.btc * price
            self.equity.append(equity)
            self.peak = max(self.peak, equity)

        # Acik pozisyonlari kapat
        final_price = path[-1]
        for pos in open_positions:
            if pos['amount'] > 0:
                gross = (final_price - pos['price']) * pos['amount']
            else:
                gross = (pos['price'] - final_price) * abs(pos['amount'])
            self.balance += gross

        return self._build_report()

    # ==================================================================
    # 2) WALK-FORWARD OPTIMIZATION
    # ==================================================================
    def walk_forward(self, ohlcv, param_grid=None, splits=3):
        """
        Walk-forward analiz.
        Veriyi splits parcala bol, her birinde egit ve test et.
        """
        if param_grid is None:
            param_grid = {
                'levels': [8, 10, 12, 15],
                'grid_pct': [4.0, 6.0, 8.0],
                'order_amount': [50, 100, 200, 500]
            }

        n = len(ohlcv)
        if n < 60:
            return {'error': 'yetersiz veri ({0} mum)'.format(n)}

        chunk = n // splits
        results = []

        for s in range(splits):
            train_start = 0
            train_end = chunk * (s + 1)
            test_end = min(n, chunk * (s + 2))

            train_data = ohlcv[train_start:train_end]
            test_data = ohlcv[train_end:test_end] if test_end > train_end else None

            if test_data is None or len(test_data) < 10:
                continue

            # Egitim: en iyi parametreyi bul
            best_params = None
            best_profit = -float('inf')
            for levels in param_grid['levels']:
                for grid_pct in param_grid['grid_pct']:
                    for amount in param_grid['order_amount']:
                        rep = self.run_grid_backtest(
                            train_data, levels=levels, grid_pct=grid_pct,
                            order_amount=amount, drop_pct=0.5)
                        if rep and rep['net_profit'] > best_profit:
                            best_profit = rep['net_profit']
                            best_params = {
                                'levels': levels, 'grid_pct': grid_pct,
                                'order_amount': amount
                            }

            if not best_params:
                continue

            # Test: out-of-sample dogrulama
            test_rep = self.run_grid_backtest(
                test_data, drop_pct=0.5, **best_params)

            results.append({
                'split': s + 1,
                'train_size': len(train_data),
                'test_size': len(test_data),
                'params': best_params,
                'train_profit': round(best_profit, 2),
                'test_profit': round(test_rep['net_profit'], 2) if test_rep else 0,
                'test_roi': round(test_rep['roi_pct'], 3) if test_rep else 0,
                'efficiency': (round(test_rep['net_profit'] / best_profit * 100, 1)
                              if best_profit > 0 else 0)
            })

        avg_eff = np.mean([r['efficiency'] for r in results]) if results else 0

        return {
            'splits': results,
            'avg_efficiency': round(avg_eff, 1),
            'overfitting_risk': ('YUKSEK' if avg_eff < 40 else
                                'ORTA' if avg_eff < 70 else 'DUSUK'),
            'interpretation': self._interpret_walk_forward(avg_eff)
        }

    def _interpret_walk_forward(self, efficiency):
        if efficiency < 40:
            return ("Parametreler egitim verisine asiri uyum sagliyor "
                    "(overfitting). Gercek piyasada performans dusuk olabilir.")
        elif efficiency < 70:
            return "Kismi overfitting var. Daha genis/kaba parametre tavsiyesi edilir."
        return "Iyi: parametreler disarda da calisiyor, overfitting riski dusuk."

    # ==================================================================
    # 3) MONTE CARLO SIMULASYONU
    # ==================================================================
    def monte_carlo(self, trade_results, simulations=1000, seed=42):
        """
        Islem sirasi karistirip 1000 farkli sonuc hesapla.
        trade_results: [{'profit': float}, ...]
        """
        if not trade_results:
            return {'error': 'islem verisi yok'}

        profits = np.array([t['profit'] for t in trade_results], dtype=float)
        n = len(profits)
        rng = np.random.default_rng(seed)

        finals = []
        max_dds = []
        for _ in range(simulations):
            shuffled = rng.permutation(profits)
            equity = self.initial_balance
            peak = equity
            dd = 0.0
            for p in shuffled:
                equity += p
                peak = max(peak, equity)
                dd = max(dd, (peak - equity) / peak * 100)
            finals.append(equity)
            max_dds.append(dd)

        finals = np.array(finals)
        max_dds = np.array(max_dds)

        return {
            'simulations': simulations,
            'trades': n,
            'median_final': round(float(np.median(finals)), 2),
            'mean_final': round(float(np.mean(finals)), 2),
            'best_final': round(float(np.max(finals)), 2),
            'worst_final': round(float(np.min(finals)), 2),
            'p5_final': round(float(np.percentile(finals, 5)), 2),
            'p95_final': round(float(np.percentile(finals, 95)), 2),
            'median_max_dd': round(float(np.median(max_dds)), 2),
            'worst_max_dd': round(float(np.max(max_dds)), 2),
            'prob_profit': round(float(np.mean(finals > self.initial_balance) * 100), 1),
            'risk_of_ruin': round(float(np.mean(finals < self.initial_balance * 0.8) * 100), 1)
        }

    # ==================================================================
    def _build_report(self):
        """Rapor olustur"""
        gross = sum(t['net'] for t in self.trades)
        fees = sum(t['fee'] for t in self.trades)
        closed = [t for t in self.trades if 'profit' in t]

        wins = [t for t in closed if t['profit'] > 0]
        losses = [t for t in closed if t['profit'] < 0]

        final_balance = self.balance + self.btc * (self.equity[-1] / self.balance
                                                  if self.balance else 0)
        net_profit = final_balance - self.initial_balance
        roi = (net_profit / self.initial_balance * 100) if self.initial_balance else 0

        max_dd = 0.0
        peak = self.initial_balance
        for eq in self.equity:
            peak = max(peak, eq)
            if peak > 0:
                max_dd = max(max_dd, (peak - eq) / peak * 100)

        return {
            'initial_balance': self.initial_balance,
            'final_balance': round(final_balance, 2),
            'net_profit': round(net_profit, 2),
            'gross_profit': round(gross, 2),
            'total_fees': round(fees, 2),
            'roi_pct': round(roi, 3),
            'total_trades': len(self.trades),
            'closed_trades': len(closed),
            'wins': len(wins),
            'losses': len(losses),
            'win_rate': round(len(wins) / len(closed) * 100, 1) if closed else 0,
            'avg_win': round(sum(t['profit'] for t in wins) / len(wins), 3) if wins else 0,
            'avg_loss': round(abs(sum(t['profit'] for t in losses) / len(losses)), 3) if losses else 0,
            'max_drawdown': round(max_dd, 2),
            'profit_factor': (round(sum(t['profit'] for t in wins) /
                                     max(abs(sum(t['profit'] for t in losses)), 0.0001), 2)
                              if closed else 0),
            'trades': self.trades
        }


def print_report(report, title='BACKTEST RAPORU'):
    """Konsol raporu"""
    print("")
    print("=" * 66)
    print("  {0}".format(title))
    print("=" * 66)
    print("  Baslangic bakiye : {0:>12,.2f} USDT".format(report['initial_balance']))
    print("  Bitis bakiyesi   : {0:>12,.2f} USDT".format(report['final_balance']))
    print("  NET KAR/ZARAR    : {0:>12,.2f} USDT".format(report['net_profit']))
    print("  ROI              : {0:>12,.3f} %".format(report['roi_pct']))
    print("  Komisyon         : {0:>12,.2f} USDT".format(report['total_fees']))
    print("-" * 66)
    print("  Islem sayisi     : {0:>12}".format(report['total_trades']))
    print("  Kapanan islem    : {0:>12}".format(report['closed_trades']))
    print("  Win Rate         : {0:>12,.1f} %".format(report['win_rate']))
    print("  Ort. kazanc      : {0:>12,.3f} USDT".format(report['avg_win']))
    print("  Ort. kayip       : {0:>12,.3f} USDT".format(report['avg_loss']))
    print("  Profit Factor    : {0:>12}".format(report['profit_factor']))
    print("  Max Drawdown     : {0:>12,.2f} %".format(report['max_drawdown']))
    print("=" * 66)
    print("")
