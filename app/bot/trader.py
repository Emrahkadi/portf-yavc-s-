"""
Ana Trading Motoru - Strateji + Risk + Exchange birleşimi
"""
import time
from config import Config
from bot.exchange import Exchange
from bot.strategy import GridStrategy
from bot.risk_manager import RiskManager
from bot.logger import log


class Trader:
    """Ana trading botu"""

    def __init__(self):
        self.exchange = Exchange()
        self.strategy = GridStrategy()
        self.risk = RiskManager()
        self.position = None  # {'side': 'buy', 'price': X, 'amount': Y}
        self.running = False

    def start(self):
        """Botu başlat"""
        log.info("=" * 50)
        log.info("🚀 BTC TRADING BOT BAŞLATILDI")
        log.info("=" * 50)

        if not Config.validate():
            log.error("❌ Konfigürasyon hatası! Bot durduruluyor.")
            return

        self.running = True
        self._run_loop()

    def stop(self):
        """Botu durdur"""
        log.info("🛑 Bot durduruluyor...")
        self.running = False

    def _run_loop(self):
        """Ana çalışma döngüsü"""
        cycle = 0

        while self.running:
            try:
                cycle += 1
                log.info(f"\n--- Döngü #{cycle} ---")

                # 1. Fiyatı al
                ticker = self.exchange.get_ticker(Config.SYMBOL)
                if not ticker:
                    time.sleep(10)
                    continue

                price = ticker['last']
                log.info(f"💹 Fiyat: {price:.2f} USDT")

                # 2. Grid durumunu göster
                status, msg = self.strategy.get_grid_status(price)
                log.info(f"📊 Durum: {msg}")

                # 3. Risk kontrolü
                if not self.risk.can_trade():
                    log.warning("⛔ Risk limiti - bekleniyor...")
                    time.sleep(60)
                    continue

                # 4. İşlem kararı
                self._make_decision(price)

                # 5. İstatistikler
                if cycle % 10 == 0:
                    stats = self.risk.get_stats()
                    log.info(f"📈 İstatistik: {stats}")

                # 6. Bekle
                time.sleep(30)  # 30 saniye bekle

            except KeyboardInterrupt:
                log.info("⌨️ Kullanıcı tarafından durduruldu")
                self.stop()
            except Exception as e:
                log.error(f"❌ Hata: {e}")
                time.sleep(10)

    def _make_decision(self, current_price):
        """Alım-satım kararı ver"""
        try:
            # Pozisyon yoksa - giriş sinyali ara
            if self.position is None:
                if self.strategy.should_buy(current_price):
                    self._open_position('buy', current_price)
                elif self.strategy.should_sell(current_price):
                    self._open_position('sell', current_price)

            # Pozisyon varsa - çıkış kontrolü
            else:
                self._check_exit(current_price)

        except Exception as e:
            log.error(f"Karar hatası: {e}")

    def _open_position(self, side, price):
        """Yeni pozisyon aç"""
        try:
            amount = Config.ORDER_AMOUNT / price

            # Risk kontrolü
            if not self.risk.check_position_size(amount):
                return

            # Emir oluştur
            order = self.exchange.create_order(
                Config.SYMBOL,
                side,
                amount,
                price,
                'limit'
            )

            if order:
                self.position = {
                    'side': side,
                    'price': price,
                    'amount': amount,
                    'order_id': order['id']
                }
                log.info(f"📥 Pozisyon açıldı: {side} @ {price:.2f}")

        except Exception as e:
            log.error(f"Pozisyon açma hatası: {e}")

    def _check_exit(self, current_price):
        """Çıkış sinyali kontrolü"""
        if not self.position:
            return

        entry_price = self.position['price']
        side = self.position['side']

        # Kâr/zarar hesapla
        if side == 'buy':
            pnl_pct = ((current_price - entry_price) / entry_price) * 100
        else:
            pnl_pct = ((entry_price - current_price) / entry_price) * 100

        # Take profit
        if pnl_pct >= Config.TAKE_PROFIT_PCT:
            self._close_position(current_price, "TAKE_PROFIT")
            return

        # Stop loss
        if pnl_pct <= -Config.STOP_LOSS_PCT:
            self._close_position(current_price, "STOP_LOSS")
            return

        # Grid ortasına geldiyse kapat
        midpoint = (Config.GRID_LOWER + Config.GRID_UPPER) / 2
        if side == 'buy' and current_price > midpoint:
            self._close_position(current_price, "GRID_MID")
        elif side == 'sell' and current_price < midpoint:
            self._close_position(current_price, "GRID_MID")

    def _close_position(self, price, reason):
        """Pozisyonu kapat"""
        try:
            if not self.position:
                return

            close_side = 'sell' if self.position['side'] == 'buy' else 'buy'
            amount = self.position['amount']

            order = self.exchange.create_order(
                Config.SYMBOL,
                close_side,
                amount,
                price,
                'limit'
            )

            if order:
                # Kâr/zarar hesapla
                if self.position['side'] == 'buy':
                    profit = (price - self.position['price']) * amount
                else:
                    profit = (self.position['price'] - price) * amount

                self.risk.record_trade(profit)
                log.info(f"📤 Pozisyon kapatıldı: {reason} | Kâr: {profit:.2f} USDT")
                self.position = None

        except Exception as e:
            log.error(f"Kapatma hatası: {e}")
