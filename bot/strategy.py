"""
Grid Trading Stratejisi
Belirli fiyat aralığında alım-satım yaparak küçük kârler elde eder
"""
import numpy as np
from config import Config
from bot.logger import log


class GridStrategy:
    """Grid trading stratejisi"""

    def __init__(self):
        self.lower = Config.GRID_LOWER
        self.upper = Config.GRID_UPPER
        self.levels = Config.GRID_LEVELS
        self.order_amount = Config.ORDER_AMOUNT
        self.grid_prices = self._calculate_grid()

    def _calculate_grid(self):
        """Grid seviyelerini hesapla"""
        prices = np.linspace(self.lower, self.upper, self.levels)
        log.info(f"📊 Grid oluşturuldu: {len(prices)} seviye")
        log.info(f"   Alt: {prices[0]:.2f} | Üst: {prices[-1]:.2f}")
        return prices.tolist()

    def get_grid_status(self, current_price):
        """Mevcut fiyata göre grid durumunu göster"""
        if current_price < self.lower:
            return "BELOW_GRID", "Fiyat grid altında - alım fırsatı"
        elif current_price > self.upper:
            return "ABOVE_GRID", "Fiyat grid üstünde - satış fırsatı"
        else:
            # Hangi seviyede?
            for i, price in enumerate(self.grid_prices):
                if current_price <= price:
                    return f"LEVEL_{i}", f"Seviye {i}: {price:.2f}"
            return "ABOVE_GRID", "Fiyat grid üstünde"

    def should_buy(self, current_price):
        """Alım sinyali - fiyat grid'in alt yarısındaysa"""
        midpoint = (self.lower + self.upper) / 2
        # Fiyat midpoint'in %0.3 altındaysa al (çok daha hassas)
        return current_price < midpoint * 0.997

    def should_sell(self, current_price):
        """Satış sinyali - fiyat grid'in üst yarısındaysa"""
        midpoint = (self.lower + self.upper) / 2
        # Fiyat midpoint'in %0.3 üstündeyse sat (çok daha hassas)
        return current_price > midpoint * 1.003

    def get_buy_price(self, current_price):
        """Alım için hedef fiyat (mevcut fiyata yakın grid seviyesi)"""
        for price in reversed(self.grid_prices):
            if price < current_price:
                return price
        return self.grid_prices[0]

    def get_sell_price(self, current_price):
        """Satış için hedef fiyat"""
        for price in self.grid_prices:
            if price > current_price:
                return price
        return self.grid_prices[-1]

    def calculate_profit_target(self, buy_price):
        """Kâr hedefi hesapla"""
        return buy_price * (1 + Config.TAKE_PROFIT_PCT / 100)

    def calculate_stop_loss(self, buy_price):
        """Stop-loss hesapla"""
        return buy_price * (1 - Config.STOP_LOSS_PCT / 100)
