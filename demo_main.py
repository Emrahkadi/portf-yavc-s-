"""
Demo Bot - API'siz çalışan simülasyon
Gerçek para riski olmadan stratejiyi test et
"""
import time
from config import Config
from bot.demo_exchange import DemoExchange
from bot.strategy import GridStrategy
from bot.risk_manager import RiskManager
from bot.logger import log


class DemoTrader:
    """Demo trading botu"""

    def __init__(self):
        self.exchange = DemoExchange()
        self.strategy = GridStrategy()
        self.risk = RiskManager()
        self.position = None
        self.running = False
        self.cycle_count = 0

    def start(self):
        """Botu başlat"""
        log.info("=" * 60)
        log.info("🎮 DEMO TRADING BOT BAŞLATILDI")
        log.info("=" * 60)
        log.info("⚠️  Bu simülasyondur - gerçek para riski yok!")
        log.info("")

        if not Config.validate():
            log.error("❌ Konfigürasyon hatası!")
            return

        self.running = True
        self._run_loop()

    def stop(self):
        """Botu durdur"""
        log.info("🛑 Demo bot durduruluyor...")
        self._print_final_stats()
        self.running = False

    def _run_loop(self):
        """Ana döngü"""
        try:
            while self.running:
                self.cycle_count += 1
                log.info(f"\n{'─' * 50}")
                log.info(f"🔄 Döngü #{self.cycle_count}")
                log.info(f"{'─' * 50}")

                # 1. Fiyat al
                ticker = self.exchange.get_ticker(Config.SYMBOL)
                if not ticker:
                    time.sleep(5)
                    continue

                price = ticker['last']
                log.info(f"💹 BTC Fiyat: {price:.2f} USDT")

                # 2. Bakiye göster
                balance = self.exchange.get_balance()
                log.info(f"💰 Bakiye: {balance['total']:.2f} USDT")

                # 3. Grid durumu
                status, msg = self.strategy.get_grid_status(price)
                log.info(f"📊 Grid: {msg}")

                # 4. Risk kontrolü
                if not self.risk.can_trade():
                    log.warning("⛔ Günlük kayıp limiti - bekleniyor...")
                    time.sleep(30)
                    continue

                # 5. İşlem kararı
                self._make_decision(price)

                # 6. Her 10 döngüde istatistik
                if self.cycle_count % 10 == 0:
                    self._print_stats()

                # 7. Bekle (demo için hızlı)
                time.sleep(3)

        except KeyboardInterrupt:
            log.info("\n⌨️ Kullanıcı tarafından durduruldu")
            self.stop()

    def _make_decision(self, current_price):
        """Alım-satım kararı"""
        try:
            if self.position is None:
                # Yeni pozisyon aç
                if self.strategy.should_buy(current_price):
                    self._open_position('buy', current_price)
                elif self.strategy.should_sell(current_price):
                    self._open_position('sell', current_price)
            else:
                # Mevcut pozisyonu kontrol et
                self._check_exit(current_price)

        except Exception as e:
            log.error(f"Karar hatası: {e}")

    def _open_position(self, side, price):
        """Pozisyon aç"""
        try:
            amount = Config.ORDER_AMOUNT / price

            if not self.risk.check_position_size(amount):
                return

            order = self.exchange.create_order(
                Config.SYMBOL,
                side,
                amount,
                price,
                'limit'
            )

            if order and order['status'] == 'filled':
                self.position = {
                    'side': side,
                    'price': price,
                    'amount': amount,
                    'order_id': order['id']
                }
                log.info(f"📥 Pozisyon açıldı: {side.upper()} @ {price:.2f}")

        except Exception as e:
            log.error(f"Açma hatası: {e}")

    def _check_exit(self, current_price):
        """Çıkış kontrolü"""
        if not self.position:
            return

        entry_price = self.position['price']
        side = self.position['side']

        # PnL hesapla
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

        # Grid ortasına geldi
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

            if order and order['status'] == 'filled':
                # Kâr/zarar
                if self.position['side'] == 'buy':
                    profit = (price - self.position['price']) * amount
                else:
                    profit = (self.position['price'] - price) * amount

                self.risk.record_trade(profit)

                emoji = "✅" if profit > 0 else "❌"
                log.info(f"{emoji} Kapatıldı: {reason} | Kâr: {profit:+.2f} USDT")
                self.position = None

        except Exception as e:
            log.error(f"Kapatma hatası: {e}")

    def _print_stats(self):
        """İstatistikleri yazdır"""
        stats = self.exchange.get_stats()
        risk_stats = self.risk.get_stats()

        log.info("")
        log.info("📊 İSTATİSTİKLER")
        log.info(f"   Başlangıç: {stats['initial']:.2f} USDT")
        log.info(f"   Şimdi: {stats['current']:.2f} USDT")
        log.info(f"   Kâr: {stats['profit']:+.2f} USDT ({stats['profit_pct']:+.2f}%)")
        log.info(f"   İşlem: {stats['total_trades']} | Win Rate: {risk_stats['win_rate']}")
        log.info("")

    def _print_final_stats(self):
        """Final istatistikleri"""
        stats = self.exchange.get_stats()

        log.info("")
        log.info("=" * 60)
        log.info("🏁 DEMO BOT SONUÇLARI")
        log.info("=" * 60)
        log.info(f"💰 Başlangıç Bakiye: {stats['initial']:.2f} USDT")
        log.info(f"💰 Final Bakiye: {stats['current']:.2f} USDT")
        log.info(f"📈 Toplam Kâr: {stats['profit']:+.2f} USDT")
        log.info(f"📊 ROI: {stats['profit_pct']:+.2f}%")
        log.info(f"🔢 Toplam İşlem: {stats['total_trades']}")
        log.info(f"₿ BTC: {stats['btc_holding']:.6f}")
        log.info(f"💵 USDT: {stats['usdt_balance']:.2f}")
        log.info("=" * 60)


def main():
    """Demo botu başlat"""
    print("""
    ╔══════════════════════════════════════════╗
    ║   🎮 DEMO BTC TRADING BOT                ║
    ║   API'siz Simülasyon - Risksiz Test      ║
    ╚══════════════════════════════════════════╝
    """)

    trader = DemoTrader()

    try:
        trader.start()
    except KeyboardInterrupt:
        trader.stop()
        print("\n👋 Demo bot kapatıldı!")


if __name__ == "__main__":
    main()
