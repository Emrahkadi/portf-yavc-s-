"""
Backtest - Geçmiş verilerle strateji test et
Gerçek parayla işlem yapmadan önce stratejini dene
"""
import ccxt
import pandas as pd
import numpy as np
from datetime import datetime
from config import Config


class Backtester:
    """Geçmiş veriyle strateji test"""

    def __init__(self):
        self.exchange = ccxt.binance({'enableRateLimit': True})
        self.initial_balance = 1000  # USDT
        self.balance = self.initial_balance
        self.position = None
        self.trades = []

    def fetch_data(self, symbol='BTC/USDT', timeframe='1h', days=30):
        """Geçmiş veri çek"""
        print(f"📥 {days} günlük veri çekiliyor...")
        since = self.exchange.parse8601(f'{datetime.now().timestamp() * 1000 - days * 24 * 60 * 60 * 1000:.0f}')
        ohlcv = self.exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
        df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        print(f"✅ {len(df)} mum verisi yüklendi")
        return df

    def run(self, df):
        """Backtest çalıştır"""
        print("\n🧪 Backtest başlıyor...\n")

        grid_lower = Config.GRID_LOWER
        grid_upper = Config.GRID_UPPER
        grid_levels = Config.GRID_LEVELS
        order_amount = Config.ORDER_AMOUNT
        take_profit = Config.TAKE_PROFIT_PCT / 100
        stop_loss = Config.STOP_LOSS_PCT / 100

        grid_prices = np.linspace(grid_lower, grid_upper, grid_levels)
        midpoint = (grid_lower + grid_upper) / 2

        for i, row in df.iterrows():
            price = row['close']

            # Pozisyon yoksa giriş
            if self.position is None:
                if price < midpoint and self.balance >= order_amount:
                    # Al
                    amount = order_amount / price
                    self.position = {'side': 'buy', 'price': price, 'amount': amount}
                    self.balance -= order_amount

                elif price > midpoint:
                    # Short (basit simülasyon)
                    self.position = {'side': 'sell', 'price': price, 'amount': order_amount / price}
                    self.balance += order_amount * 0.999  # fee

            # Pozisyon varsa çıkış kontrolü
            else:
                entry = self.position['price']

                if self.position['side'] == 'buy':
                    pnl_pct = (price - entry) / entry
                else:
                    pnl_pct = (entry - price) / entry

                # Take profit
                if pnl_pct >= take_profit:
                    self._close_trade(price, 'TP')

                # Stop loss
                elif pnl_pct <= -stop_loss:
                    self._close_trade(price, 'SL')

                # Midpoint'e geldi
                elif (self.position['side'] == 'buy' and price > midpoint) or \
                     (self.position['side'] == 'sell' and price < midpoint):
                    self._close_trade(price, 'MID')

        # Son pozisyonu kapat
        if self.position:
            self._close_trade(df.iloc[-1]['close'], 'END')

        self._print_results()

    def _close_trade(self, price, reason):
        """İşlemi kapat"""
        if not self.position:
            return

        entry = self.position['price']
        amount = self.position['amount']

        if self.position['side'] == 'buy':
            profit = (price - entry) * amount
            self.balance += amount * price * 0.999  # fee
        else:
            profit = (entry - price) * amount
            self.balance -= amount * price * 0.999

        self.trades.append({
            'reason': reason,
            'profit': profit,
            'entry': entry,
            'exit': price
        })

        self.position = None

    def _print_results(self):
        """Sonuçları yazdır"""
        total_profit = sum(t['profit'] for t in self.trades)
        winning = [t for t in self.trades if t['profit'] > 0]
        losing = [t for t in self.trades if t['profit'] < 0]

        win_rate = len(winning) / len(self.trades) * 100 if self.trades else 0
        roi = (self.balance - self.initial_balance) / self.initial_balance * 100

        print("=" * 50)
        print("📊 BACKTEST SONUÇLARI")
        print("=" * 50)
        print(f"💰 Başlangıç: {self.initial_balance:.2f} USDT")
        print(f"💰 Bitiş: {self.balance:.2f} USDT")
        print(f"📈 Toplam Kâr: {total_profit:.2f} USDT")
        print(f"📊 ROI: {roi:.2f}%")
        print(f"🔢 Toplam İşlem: {len(self.trades)}")
        print(f"✅ Kârlı: {len(winning)} | ❌ Zararlı: {len(losing)}")
        print(f"🎯 Win Rate: {win_rate:.1f}%")
        print("=" * 50)


if __name__ == "__main__":
    bt = Backtester()
    df = bt.fetch_data(days=30)
    bt.run(df)
