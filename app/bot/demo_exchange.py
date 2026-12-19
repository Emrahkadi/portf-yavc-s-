"""
Demo Exchange - API'siz simülasyon modu
Gerçekçi fiyat simülasyonu + OHLCV mum verisi üretimi
"""
import random
import time
from datetime import datetime, timedelta
from bot.logger import log


class DemoExchange:
    """Simülasyon borsası - gerçek para riski yok"""

    def __init__(self, initial_balance=10000.0, start_price=47000.0):
        self.balance_usdt = initial_balance
        self.initial_balance = initial_balance
        self.balance_btc = 0.0
        self.short_position = 0.0
        self.current_price = start_price
        self.orders = []
        self.trade_history = []
        self.price_history = [{'time': datetime.now(), 'price': self.current_price}]
        self.candle_data = []
        self._generate_history(100)

        log.info("🎮 DEMO MOD AKTİF - Gerçek para riski yok!")
        log.info(f"💰 Sanal Bakiye: {self.balance_usdt:.2f} USDT")
        log.info(f"💹 Başlangıç Fiyatı: {self.current_price:.2f} USDT")

    def _generate_history(self, count):
        """Geçmiş mum verisi üret (analiz için)"""
        price = self.current_price * 0.985
        candles = []

        for i in range(count):
            change = random.uniform(-0.008, 0.008)
            open_p = price
            close_p = price * (1 + change)
            high_p = max(open_p, close_p) * (1 + random.uniform(0, 0.003))
            low_p = min(open_p, close_p) * (1 - random.uniform(0, 0.003))
            volume = random.uniform(50, 500)

            candles.append([
                int((datetime.now() - timedelta(minutes=15 * (count - i))).timestamp() * 1000),
                open_p, high_p, low_p, close_p, volume
            ])
            price = close_p

        self.candle_data = candles
        self.current_price = candles[-1][4]
        log.info(f"📊 {count} mum verisi üretildi")

    def _update_price(self):
        """Gerçekçi fiyat simülasyonu"""
        change_pct = random.gauss(0, 0.0035)  # Ortalaması 0, std 0.35%
        self.current_price *= (1 + change_pct)
        self.current_price = max(40000, min(55000, self.current_price))

        self.price_history.append({
            'time': datetime.now(),
            'price': self.current_price
        })

        # Yeni mum ekle
        if len(self.price_history) % 4 == 0:
            self._add_candle()

        return self.current_price

    def _add_candle(self):
        """Yeni mum oluştur"""
        last = self.candle_data[-1]
        open_p = last[4]
        close_p = self.current_price
        high_p = max(open_p, close_p) * 1.001
        low_p = min(open_p, close_p) * 0.999
        volume = random.uniform(50, 300)

        self.candle_data.append([
            int(datetime.now().timestamp() * 1000),
            open_p, high_p, low_p, close_p, volume
        ])
        self.candle_data = self.candle_data[-120:]

    def get_balance(self):
        """Bakiye bilgisi"""
        return {
            'free': self.balance_usdt,
            'used': 0,
            'total': self.balance_usdt + (self.balance_btc * self.current_price)
        }

    def get_ticker(self, symbol):
        """Guncel fiyat"""
        price = self._update_price()
        spread = price * 0.0002

        return {
            'bid': price - spread,
            'ask': price + spread,
            'last': price,
            'volume': random.uniform(1000, 5000)
        }

    def get_ohlcv(self, symbol, timeframe='15m', limit=100):
        """Mum verisi"""
        return self.candle_data[-limit:] if self.candle_data else []

    def create_order(self, symbol, side, amount, price=None, type='limit'):
        """Sanal emir olustur"""
        order_id = f"DEMO_{int(time.time() * 1000)}"

        if type == 'limit' and price:
            price_diff = abs(self.current_price - price) / self.current_price

            if price_diff < 0.005:  # %0.5 yakinsa gercekles
                fill_price = self.current_price
                success = self._execute_trade(side, amount, fill_price)
                status = 'filled' if success else 'rejected'
            else:
                status = 'pending'
                fill_price = price
        else:
            success = self._execute_trade(side, amount, self.current_price)
            status = 'filled' if success else 'rejected'
            fill_price = self.current_price

        order = {
            'id': order_id,
            'symbol': symbol,
            'side': side,
            'amount': amount,
            'price': fill_price,
            'status': status,
            'time': datetime.now()
        }

        self.orders.append(order)
        log.info(f"[EMIR] {side.upper()} {amount:.6f} BTC @ {fill_price:.2f} [{status}]")

        return order

    def _execute_trade(self, side, amount, price):
        """İşlemi gerçekleştir"""
        cost = amount * price

        if side == 'buy':
            if self.balance_usdt >= cost:
                self.balance_usdt -= cost
                self.balance_btc += amount
                log.info(f"📥 ALIS: {amount:.6f} BTC @ {price:.2f} = {cost:.2f} USDT")
            else:
                log.warning(f"⚠️ Yetersiz bakiye! Gereken: {cost:.2f}, Mevcut: {self.balance_usdt:.2f}")
                return False
        else:  # sell
            if self.balance_btc >= amount:
                self.balance_usdt += cost
                self.balance_btc -= amount
                log.info(f"📤 SATIS: {amount:.6f} BTC @ {price:.2f} = {cost:.2f} USDT")
            else:
                # Short simülasyonu: BTC ödünç alınır, pozisyon kapanınca geri alınır
                self.short_position += amount
                self.balance_usdt += cost * 0.999  # %0.1 fee
                log.info(f"📤 SATIS-SHORT: {amount:.6f} BTC @ {price:.2f} = {cost:.2f} USDT (simule)")

        self.trade_history.append({
            'side': side,
            'amount': amount,
            'price': price,
            'time': datetime.now()
        })
        return True

    def get_open_orders(self, symbol):
        """Açık emirler"""
        return [o for o in self.orders if o['status'] == 'pending']

    def cancel_order(self, order_id, symbol):
        """Emir iptal"""
        for order in self.orders:
            if order['id'] == order_id:
                order['status'] = 'cancelled'
                log.info(f"🗑️ Emir iptal: {order_id}")
                return True
        return False

    def get_btc_balance(self):
        """Net BTC (long - short). Mutabakat bu metodu kullanir."""
        return float(self.balance_btc) - float(self.short_position)

    def close_short(self, amount, price):
        """Short pozisyonu kapat - BTC borcu iade edilir"""
        if self.short_position < amount:
            return False
        self.short_position -= amount
        cost = amount * price
        self.balance_usdt -= cost * 0.999
        log.info(f"📥 SHORT KAPAT: {amount:.6f} BTC @ {price:.2f}")
        return True

    def get_stats(self):
        """Demo istatistikleri - short borcu dusulur"""
        total_trades = len(self.trade_history)
        initial_value = self.initial_balance
        current_value = (self.balance_usdt
                         + (self.balance_btc * self.current_price)
                         - (self.short_position * self.current_price))
        profit = current_value - initial_value
        profit_pct = (profit / initial_value) * 100

        return {
            'initial': initial_value,
            'current': current_value,
            'profit': profit,
            'profit_pct': profit_pct,
            'total_trades': total_trades,
            'btc_holding': self.balance_btc,
            'usdt_balance': self.balance_usdt
        }
