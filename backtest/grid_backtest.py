"""
Grid Backtest - 200 USDT'lik dusus senaryosunu test et
Gercek Binance verisiyle, komisyon dahil, net kâr hesaplar.
"""
import ccxt
import numpy as np
from datetime import datetime

from config import Config


class GridBacktest:
    """Multi-level grid backtest"""

    def __init__(self, symbol='BTC/USDT', timeframe='15m', days=7):
        self.exchange = ccxt.binance({'enableRateLimit': True})
        self.symbol = symbol
        self.timeframe = timeframe
        self.days = days
        self.fee_rate = 0.001
        self.initial_balance = 10000.0
        self.balance = self.initial_balance
        self.btc = 0.0
        self.short_btc = 0.0
        self.trades = []

    def fetch(self):
        """Gecmis veri"""
        print("Veri cekiliyor...")
        since = self.exchange.parse8601(
            '{:.0f}'.format(datetime.now().timestamp() * 1000 - self.days * 86400000))
        ohlcv = self.exchange.fetch_ohlcv(self.symbol, self.timeframe, since=since, limit=1000)
        return ohlcv

    def run(self, ohlcv, drop_target=200, drop_pct=0.45):
        """
        Belirli bir dusus yapisini simule et.
        drop_target: 200 USDT'lik dusus
        drop_pct: yuzde cinsinden dusus
        """
        prices = [c[4] for c in ohlcv]
        start_price = prices[0]
        print("Baslangic fiyati: ${:.2f}".format(start_price))
        print("Vergi: %{:.3f} (her emir)".format(self.fee_rate * 100))

        # Grid kurulumu (bot ile ayni mantik)
        grid_range = start_price * (Config.GRID_PERCENT_RANGE / 100)
        lower = start_price - grid_range / 2
        upper = start_price + grid_range / 2
        levels = np.linspace(lower, upper, Config.GRID_LEVELS)
        step = levels[1] - levels[0]
        midpoint = (lower + upper) / 2

        print("Grid: {:.0f} - {:.0f} ({} seviye, adim ${:.0f} = %{:.3f})".format(
            lower, upper, len(levels), step, step / start_price * 100))
        print("Simule edilen dusus: ${:.0f} (%{:.2f})".format(drop_target, drop_pct))
        print()

        # Simule: once duşus, sonra toparlanma
        scenario = []
        # Dusus fazi
        for i in range(30):
            scenario.append(start_price * (1 - (drop_pct / 100) * (i / 29)))
        # Toparlanma fazi (eski fiyata donus)
        for i in range(1, 21):
            scenario.append(start_price * (1 - (drop_pct / 100) * (1 - i / 20)))

        open_positions = {}
        total_profit = 0.0

        for price in scenario:
            # 1) Kapanmalar
            for idx in list(open_positions.keys()):
                lvl = levels[idx]
                side = 'buy' if lvl < midpoint else 'sell'
                entry = open_positions[idx]

                if side == 'buy':
                    target = levels[idx + 1] if idx + 1 < len(levels) else lvl + step
                    if price >= target:
                        profit = (price - entry) * self.btc_amount
                        fee = (price + entry) * self.btc_amount * self.fee_rate
                        net = profit - fee
                        total_profit += net
                        self.balance += net
                        self.btc -= self.btc_amount
                        self.trades.append({
                            'level': idx, 'side': side, 'entry': entry,
                            'exit': price, 'gross': profit, 'net': net
                        })
                        del open_positions[idx]
                else:
                    target = levels[idx - 1] if idx > 0 else lvl - step
                    if price <= target:
                        profit = (entry - price) * self.btc_amount
                        fee = (price + entry) * self.btc_amount * self.fee_rate
                        net = profit - fee
                        total_profit += net
                        self.balance += net
                        self.short_btc -= self.btc_amount
                        self.trades.append({
                            'level': idx, 'side': side, 'entry': entry,
                            'exit': price, 'gross': profit, 'net': net
                        })
                        del open_positions[idx]

            # 2) Acilislar
            for idx, lvl in enumerate(levels):
                if idx in open_positions:
                    continue
                if len(open_positions) >= Config.MAX_GRID_POSITIONS:
                    break

                side = 'buy' if lvl < midpoint else 'sell'
                should_open = (price <= lvl) if side == 'buy' else (price >= lvl)

                if should_open:
                    cost = Config.ORDER_AMOUNT
                    if side == 'buy':
                        if self.balance < cost * 1.01:
                            continue
                        self.balance -= cost
                        self.btc += self.btc_amount
                    else:
                        self.balance += cost * (1 - self.fee_rate)
                        self.short_btc += self.btc_amount
                    open_positions[idx] = price

        # Kapanmamis pozisyonlari mevcut fiyattan kapat
        final_price = scenario[-1]
        for idx in list(open_positions.keys()):
            entry = open_positions[idx]
            lvl = levels[idx]
            side = 'buy' if lvl < midpoint else 'sell'
            if side == 'buy':
                profit = (final_price - entry) * self.btc_amount
                fee = (final_price + entry) * self.btc_amount * self.fee_rate
                net = profit - fee
                self.balance += net
                total_profit += net
                self.btc -= self.btc_amount
            else:
                profit = (entry - final_price) * self.btc_amount
                fee = (final_price + entry) * self.btc_amount * self.fee_rate
                net = profit - fee
                self.balance += net
                total_profit += net
                self.short_btc -= self.btc_amount
            self.trades.append({
                'level': idx, 'side': side, 'entry': entry,
                'exit': final_price, 'gross': profit, 'net': net
            })

        self._print_results()

    @property
    def btc_amount(self):
        return Config.ORDER_AMOUNT / 45000.0

    def _print_results(self):
        print("=" * 62)
        print("GRID BACKTEST SONUCU")
        print("=" * 62)

        buys = [t for t in self.trades if t['side'] == 'buy']
        sells = [t for t in self.trades if t['side'] == 'sell']
        wins = [t for t in self.trades if t['net'] > 0]

        gross_total = sum(t['gross'] for t in self.trades)
        net_total = sum(t['net'] for t in self.trades)
        fees = sum(abs(t['net'] - t['gross']) for t in self.trades)

        print("Toplam islem: {}".format(len(self.trades)))
        print("  AL: {} | SAT: {}".format(len(buys), len(sells)))
        print("Kazanan: {} ({:.0f}%)".format(
            len(wins), (len(wins) / len(self.trades) * 100) if self.trades else 0))
        print()
        print("Brut kar/zarar: {:+.2f} USDT".format(gross_total))
        print("Komisyon:       {:.2f} USDT".format(fees))
        print("NET KAR/ZARAR:  {:+.2f} USDT".format(net_total))
        print("Bakiye:         {:.2f} USDT".format(self.balance))
        print("ROI:            {:+.3f}%".format(
            (self.balance - self.initial_balance) / self.initial_balance * 100))
        print("=" * 62)

        if self.trades:
            print()
            print("Islem Detaylari:")
            for t in self.trades[:15]:
                print("  L{:<2} {:<4} Gir: ${:>9,.2f} Cik: ${:>9,.2f} Net: {:+7.2f}".format(
                    t['level'], t['side'].upper(), t['entry'], t['exit'], t['net']))

        print()
        if net_total > 0:
            print("[OK] Grid stratejisi bu senaryoda KAR etti")
        else:
            print("[UYARI] Grid stratejisi bu senaryoda ZARAR etti")


if __name__ == '__main__':
    bt = GridBacktest()
    bt.run(bt.fetch())
