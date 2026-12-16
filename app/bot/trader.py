"""
Ana Trading Motoru - Strateji + Risk + Exchange birleşimi
Spot ve Futures modlarini destekler.
"""
import time
from config import Config
from bot.exchange import Exchange
from bot.futures import FuturesExchange
from bot.strategy import GridStrategy
from bot.risk_manager import RiskManager
from bot.logger import log


class Trader:
    """Ana trading botu"""

    def __init__(self):
        # Spot veya futures secimi
        if Config.FUTURES_ENABLED:
            log.info("[TRADER] Futures modu aktif (kaldirac: {0}x)".format(
                Config.LEVERAGE))
            self.exchange = FuturesExchange()
            self.mode = 'futures'
        else:
            log.info("[TRADER] Spot modu aktif")
            self.exchange = Exchange()
            self.mode = 'spot'

        self.strategy = GridStrategy()
        self.risk = RiskManager()
        self.position = None  # {'side': 'buy', 'price': X, 'amount': Y}
        self.running = False
        self._last_funding_check = 0
        self._funding_bias = 0.0  # -1 (short bias) ... +1 (long bias)

    def start(self):
        """Botu başlat"""
        log.info("=" * 50)
        log.info("🚀 BTC TRADING BOT BAŞLATILDI")
        log.info("=" * 50)

        if not Config.validate():
            log.error("❌ Konfigürasyon hatası! Bot durduruluyor.")
            return

        # Exchange bağlantısı
        try:
            self.exchange.connect()
        except Exception as e:
            log.error("❌ Exchange bağlantı hatası: {0}".format(e))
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
                symbol = Config.FUTURES_SYMBOL if self.mode == 'futures' else Config.SYMBOL
                ticker = self.exchange.get_ticker(symbol)
                if not ticker:
                    time.sleep(10)
                    continue

                price = ticker['last']
                log.info(f"💹 Fiyat: {price:.2f} USDT")

                # 2. Grid durumunu göster
                status, msg = self.strategy.get_grid_status(price)
                log.info(f"📊 Durum: {msg}")

                # 3. Futures: funding bias güncelle (her 5 dakikada bir)
                if self.mode == 'futures' and Config.FUNDING_ENABLED:
                    self._update_funding_bias()

                # 4. Futures: liquidation guard
                if self.mode == 'futures':
                    liq_check = self.exchange.check_liquidation_risk()
                    if not liq_check['safe']:
                        log.error("⛔ {0}".format(liq_check['reason']))
                        if self.position:
                            self._close_position(price, "LIQUIDATION_GUARD")
                        time.sleep(60)
                        continue

                # 5. Risk kontrolü
                if not self.risk.can_trade():
                    log.warning("⛔ Risk limiti - bekleniyor...")
                    time.sleep(60)
                    continue

                # 6. İşlem kararı
                self._make_decision(price)

                # 7. İstatistikler
                if cycle % 10 == 0:
                    stats = self.risk.get_stats()
                    log.info(f"📈 İstatistik: {stats}")

                # 8. Bekle
                time.sleep(30)  # 30 saniye bekle

            except KeyboardInterrupt:
                log.info("⌨️ Kullanıcı tarafından durduruldu")
                self.stop()
            except Exception as e:
                log.error(f"❌ Hata: {e}")
                time.sleep(10)

    def _update_funding_bias(self):
        """
        Funding rate'e gore sinyal bias'i guncelle.
        Pozitif funding = long'lar oduyor -> short bias
        Negatif funding = short'lar oduyor -> long bias
        """
        now = time.time()
        if now - self._last_funding_check < 300:  # 5 dakikada bir
            return
        self._last_funding_check = now

        try:
            funding = self.exchange.get_funding_rate()
            current = funding.get('current_pct', 0)

            # -1 (short bias) ... +1 (long bias)
            # 0.05% funding = tam bias
            self._funding_bias = max(-1.0, min(1.0, current / 0.05))

            log.info("[FUNDING] Rate: {0:.4f}% | Bias: {1:+.2f} | {2}".format(
                current, self._funding_bias,
                funding.get('interpretation', '')))
        except Exception as e:
            log.warning("[FUNDING] Bias guncelleme hatasi: {0}".format(e))

    def _make_decision(self, current_price):
        """Alım-satım kararı ver"""
        try:
            # Pozisyon yoksa - giriş sinyali ara
            if self.position is None:
                should_buy = self.strategy.should_buy(current_price)
                should_sell = self.strategy.should_sell(current_price)

                # Funding bias uygula (sadece futures)
                if self.mode == 'futures' and abs(self._funding_bias) > 0.1:
                    # Short bias (funding > 0): long'a karsi hafif direnc
                    # Long bias (funding < 0): short'a karsi hafif direnc
                    if self._funding_bias > 0 and should_buy:
                        # %30 olasilikla long'u engelle
                        if abs(self._funding_bias) > 0.3:
                            log.info("[FUNDING-BIAS] Long engellendi (funding: {0:+.2f})".format(
                                self._funding_bias))
                            should_buy = False
                    elif self._funding_bias < 0 and should_sell:
                        if abs(self._funding_bias) > 0.3:
                            log.info("[FUNDING-BIAS] Short engellendi (funding: {0:+.2f})".format(
                                self._funding_bias))
                            should_sell = False

                if should_buy:
                    self._open_position('buy', current_price)
                elif should_sell:
                    self._open_position('sell', current_price)

            # Pozisyon varsa - çıkış kontrolü
            else:
                self._check_exit(current_price)

        except Exception as e:
            log.error(f"Karar hatası: {e}")

    def _open_position(self, side, price):
        """Yeni pozisyon aç"""
        try:
            # Pozisyon boyutu: kaldiracli modda daha kucuk notional
            if self.mode == 'futures' and Config.LEVERAGE > 1:
                # Margin = ORDER_AMOUNT, notional = margin * leverage
                margin = Config.ORDER_AMOUNT
                notional = margin * Config.LEVERAGE
                amount = notional / price
                log.info("[FUTURES] Margin: {0} | Notional: {1} | Amount: {2:.6f}".format(
                    margin, notional, amount))
            else:
                amount = Config.ORDER_AMOUNT / price

            # Risk kontrolü
            if not self.risk.check_position_size(amount):
                return

            # Emir oluştur
            symbol = Config.FUTURES_SYMBOL if self.mode == 'futures' else Config.SYMBOL
            order = self.exchange.create_order(
                symbol,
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
                    'order_id': order['id'],
                    'mode': self.mode,
                    'leverage': Config.LEVERAGE if self.mode == 'futures' else 1
                }
                log.info(f"📥 Pozisyon açıldı: {side} @ {price:.2f} | {self.mode}")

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
            symbol = Config.FUTURES_SYMBOL if self.mode == 'futures' else Config.SYMBOL

            # Futures'ta reduceOnly kullan (pozisyon kapatma emri)
            params = {'reduceOnly': True} if self.mode == 'futures' else None

            order = self.exchange.create_order(
                symbol,
                close_side,
                amount,
                price,
                'limit',
                params=params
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

    def get_futures_state(self):
        """Dashboard için futures durumu"""
        if self.mode != 'futures':
            return {'enabled': False}

        try:
            funding = self.exchange.get_funding_rate()
            oi = self.exchange.get_open_interest()
            positions = self.exchange.get_positions()
            liq = self.exchange.liquidation_distance()
            balance = self.exchange.get_balance()

            return {
                'enabled': True,
                'leverage': Config.LEVERAGE,
                'margin_mode': Config.MARGIN_MODE,
                'funding': funding,
                'open_interest': oi,
                'positions': positions,
                'liquidation': liq,
                'balance': balance,
                'funding_bias': self._funding_bias
            }
        except Exception as e:
            log.error("[FUTURES-STATE] {0}".format(e))
            return {'enabled': True, 'error': str(e)}
