"""
Paper Exchange - GERÇEK piyasa verisi + SANAL bakiye
En kritik araç: Binance'den canlı fiyat gelir ama para harcanmaz.
Testnet'e erişim yoksa veya "gerçekçi" görmek istiyorsan bu mod.
"""
import time
from datetime import datetime

import ccxt

from config import Config
from bot.logger import log


class PaperExchange:
    """
    Gerçek piyasa verisi + sanal para.
    - Fiyatlar, mum verisi, ticker -> BINANCE'DEN GERÇEK
    - Bakiye, emirler, pozisyon -> SANAL (kaydedilir, gerçek para harcanmaz)
    """

    def __init__(self, initial_balance=10000.0):
        self.exchange = ccxt.binance({
            'apiKey': '',           # API key gereksiz - sadece public veri
            'secret': '',
            'enableRateLimit': True,
        })
        self.exchange.load_markets()

        self.balance_usdt = initial_balance
        self.initial_balance = initial_balance
        self.balance_btc = 0.0
        self.short_position = 0.0
        self.orders = []
        self.trade_history = []
        self.fee_rate = 0.001  # %0.1 Binance spot maker/taker

        log.info("📰 PAPER TRADING MODU AKTİF")
        log.info("💰 Sanal Bakiye: {0:.2f} USDT".format(self.balance_usdt))
        log.info("⚠️  Gerçek fiyat kullanılır, para harcanmaz!")

    # ---------------- Market Data (GERÇEK) ----------------

    def get_ticker(self, symbol):
        """Gerçek fiyat"""
        try:
            ticker = self.exchange.fetch_ticker(symbol)
            return {
                'bid': ticker['bid'],
                'ask': ticker['ask'],
                'last': ticker['last'],
                'volume': ticker.get('quoteVolume', 0)
            }
        except Exception as e:
            log.error(f"Gercek ticker alinamadi: {e}")
            return None

    def get_ohlcv(self, symbol, timeframe='15m', limit=100):
        """Gerçek mum verisi"""
        try:
            return self.exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
        except Exception as e:
            log.error(f"Gercek OHLCV alinamadi: {e}")
            return []

    def get_precision(self, symbol):
        """Lot/Miktar hassasiyet bilgisi"""
        try:
            market = self.exchange.market(symbol)
            return {
                'amount_precision': market['precision']['amount'],
                'price_precision': market['precision']['price'],
                'min_cost': market.get('limits', {}).get('cost', {}).get('min', 5),
                'min_amount': market.get('limits', {}).get('amount', {}).get('min', 0.00001)
            }
        except Exception as e:
            log.error(f"Precision bilgisi alinamadi: {e}")
            return {'amount_precision': 8, 'price_precision': 2, 'min_cost': 5, 'min_amount': 0.00001}

    def get_current_price(self):
        """Anlik fiyat (hizli)"""
        ticker = self.exchange.fetch_ticker(Config.SYMBOL)
        return ticker['last']

    # ---------------- Balance (SANAL) ----------------

    def get_balance(self):
        """Sanal bakiye - short borcu dusulur"""
        price = self._safe_price()
        return {
            'free': self.balance_usdt,
            'used': 0,
            'total': (self.balance_usdt
                      + (self.balance_btc * price)
                      - (self.short_position * price))
        }

    def _safe_price(self):
        """Fiyat al (hata durumunda 0)"""
        try:
            return self.exchange.fetch_ticker(Config.SYMBOL)['last']
        except Exception:
            return 0

    # ---------------- Trading (SANAL) ----------------

    def create_order(self, symbol, side, amount, price=None, type='limit'):
        """Sanal emir - gerçek emir GÖNDERILMEZ"""
        order_id = f"PAPER_{int(time.time() * 1000)}"

        precision = self.get_precision(symbol)
        amount = self._round_amount(amount, precision['amount_precision'])

        current = self._safe_price()

        # Limit emir gerçekleşme kontrolü
        if type == 'limit' and price and current > 0:
            price_diff = abs(current - price) / current
            if price_diff < 0.0015:  # %0.15 icinde gerceklesir (gercekci)
                fill_price = self._round_price(current, precision['price_precision'])
                success = self._execute_trade(side, amount, fill_price)
                status = 'filled' if success else 'rejected'
            else:
                status = 'pending'
                fill_price = price
        else:
            fill_price = self._round_price(current, precision['price_precision'])
            success = self._execute_trade(side, amount, fill_price)
            status = 'filled' if success else 'rejected'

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

        if status == 'filled':
            log.info("[EMIR-FIL] {0} {1:.6f} BTC @ {2:.2f} [FILED]".format(
                side.upper(), amount, fill_price))
        else:
            log.info("[EMIR-BEKLE] {0} {1:.6f} BTC @ {2:.2f} [{3}]".format(
                side.upper(), amount, fill_price, status))

        return order

    def _execute_trade(self, side, amount, price):
        """Sanal islem"""
        cost = amount * price
        fee = cost * self.fee_rate

        if side == 'buy':
            if self.balance_usdt >= cost + fee:
                self.balance_usdt -= (cost + fee)
                self.balance_btc += amount
                log.info("[FIL-AL] {0:.6f} BTC @ {1:.2f} (fee {2:.2f})".format(amount, price, fee))
            else:
                log.warning("[RED] Yetersiz bakiye: {0:.2f} gerekli, {1:.2f} mevcut".format(
                    cost + fee, self.balance_usdt))
                return False
        else:
            if self.balance_btc >= amount:
                self.balance_usdt += (cost - fee)
                self.balance_btc -= amount
                log.info("[FIL-SAT] {0:.6f} BTC @ {1:.2f} (fee {2:.2f})".format(amount, price, fee))
            else:
                # Short simulasyonu
                self.short_position += amount
                self.balance_usdt += (cost - fee)
                log.info("[FIL-SHORT] {0:.6f} BTC @ {1:.2f} (simule)".format(amount, price))

        self.trade_history.append({
            'side': side,
            'amount': amount,
            'price': price,
            'fee': fee,
            'time': datetime.now()
        })
        return True

    def close_short(self, amount, price):
        """Short pozisyonu kapat - BTC borcu iade edilir"""
        if self.short_position < amount:
            return False
        self.short_position -= amount
        cost = amount * price
        fee = cost * self.fee_rate
        self.balance_usdt -= (cost + fee)
        log.info("[FIL-SHORT-KAPAT] {0:.6f} BTC @ {1:.2f}".format(amount, price))
        return True

    def get_open_orders(self, symbol):
        """Acik emirler"""
        return [o for o in self.orders if o['status'] == 'pending']

    def cancel_order(self, order_id, symbol):
        """Emir iptal"""
        for order in self.orders:
            if order['id'] == order_id:
                order['status'] = 'cancelled'
                return True
        return False

    def get_stats(self):
        """Istatistikler - short borcu dusulur"""
        price = self._safe_price()
        current_value = (self.balance_usdt
                         + (self.balance_btc * price)
                         - (self.short_position * price))
        profit = current_value - self.initial_balance
        profit_pct = (profit / self.initial_balance) * 100

        return {
            'initial': self.initial_balance,
            'current': current_value,
            'profit': profit,
            'profit_pct': profit_pct,
            'total_trades': len(self.trade_history),
            'btc_holding': self.balance_btc,
            'usdt_balance': self.balance_usdt
        }

    # ---------------- Precision yardimcilari ----------------

    def _round_amount(self, amount, precision):
        """Miktar yuvarlama"""
        decimals = self._precision_to_decimals(precision)
        return float(f"{amount:.{decimals}f}")

    def _round_price(self, price, precision):
        """Fiyat yuvarlama"""
        decimals = self._precision_to_decimals(precision)
        return float(f"{price:.{decimals}f}")

    @staticmethod
    def _precision_to_decimals(precision):
        """ccxt precision -> ondalik basamak"""
        if precision is None:
            return 8
        if isinstance(precision, int):
            return max(0, 8 - precision)
        return 8
