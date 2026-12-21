"""
Piyasa Analizi - Dinamik grid aralığı, trend tespiti, RSI
Botun "zeka" katmanı: piyasayı analiz eder ve stratejiye yön verir
"""
import numpy as np
from config import Config
from bot.logger import log
from bot.precision import round_price


class MarketAnalyzer:
    """Piyasa analiz modülü - grid aralığını otomatik belirler"""

    def __init__(self, exchange=None):
        self.exchange = exchange
        self.candles = []
        self.current_regime = 'UNKNOWN'
        # Aktif trading sembolu (futures modunda BTC/USDT:USDT vb olabilir)
        self.symbol = Config.FUTURES_SYMBOL if Config.FUTURES_ENABLED else Config.SYMBOL

    def fetch_analysis_data(self, symbol=None, timeframe=None, limit=None):
        """Analiz için mum verisi çek"""
        # ONEMLI: Futures modunda Config.SYMBOL (spot BTC/USDT) degil
        # FUTURES_SYMBOL kullanilir. Aksi halde analyzer futures
        # sembolunun degil spot sembolunun mumlarini analyze eder ve
        # grid araligi yanlis coin icin hesaplanir.
        if symbol is None:
            symbol = self.symbol
        timeframe = timeframe or Config.TRADING_TIMEFRAME
        limit = limit or Config.VOLATILITY_LOOKBACK

        if self.exchange is None:
            return []

        try:
            ohlcv = self.exchange.get_ohlcv(symbol, timeframe, limit)
            if ohlcv and len(ohlcv) >= 10:
                self.candles = ohlcv
                log.info(f"📊 {limit} mum analiz edildi ({timeframe})")
                return ohlcv
        except Exception as e:
            log.warning(f"Analiz verisi alınamadı: {e}")

        return self.candles

    def calculate_rsi(self, period=None):
        """RSI (Relative Strength Index) hesapla"""
        period = period or Config.RSI_PERIOD

        if len(self.candles) < period + 1:
            return 50.0

        closes = np.array([c[4] for c in self.candles[-period - 1:]], dtype=float)
        deltas = np.diff(closes)
        gains = np.where(deltas > 0, deltas, 0)
        losses = np.where(deltas < 0, -deltas, 0)

        avg_gain = np.mean(gains)
        avg_loss = np.mean(losses)

        if avg_loss == 0:
            return 100.0

        rs = avg_gain / avg_loss
        rsi = 100 - (100 / (1 + rs))
        return float(rsi)

    def calculate_volatility(self):
        """Volatilite (standart sapma yüzdesi) hesapla"""
        if len(self.candles) < 5:
            return 1.0

        closes = np.array([c[4] for c in self.candles], dtype=float)
        returns = np.diff(closes) / closes[:-1] * 100
        return float(np.std(returns))

    def detect_trend(self):
        """Trend tespiti: YÜKSELEN / DÜŞEN / YATAY"""
        if len(self.candles) < 20:
            return 'YATAY'

        closes = np.array([c[4] for c in self.candles], dtype=float)

        # Kısa ve uzun ortalama
        ma_short = np.mean(closes[-9:])
        ma_long = np.mean(closes[-21:])

        current = closes[-1]
        change_pct = ((current - closes[-21]) / closes[-21]) * 100

        # Trend gücü
        if ma_short > ma_long * 1.005 and change_pct > 1.0:
            self.current_regime = 'YUKSELEN'
        elif ma_short < ma_long * 0.995 and change_pct < -1.0:
            self.current_regime = 'DUSEN'
        else:
            self.current_regime = 'YATAY'

        return self.current_regime

    def calculate_dynamic_grid(self, current_price):
        """Dinamik grid aralığı hesapla - volatiliteye göre"""
        volatility = self.calculate_volatility()
        trend = self.detect_trend()

        # Temel genişlik: ATR benzeri volatilite
        # range_override_pct: gecmis grafik egitiminin sectigi genislik
        range_pct = getattr(self, 'range_override_pct', None) or Config.GRID_PERCENT_RANGE
        base_range = current_price * (float(range_pct) / 100)

        # Volatilite yüksekse genişlet, düşükse daralt
        vol_factor = 1.0
        if volatility > 2.0:
            vol_factor = 1.4
        elif volatility > 1.2:
            vol_factor = 1.2
        elif volatility < 0.5:
            vol_factor = 0.75

        grid_range = base_range * vol_factor

        # Trend varsa grid'i kaydır (düşen trendde aşağı, yükselende yukarı)
        shift = 0
        if trend == 'DUSEN':
            shift = -grid_range * 0.25
        elif trend == 'YUKSELEN':
            shift = grid_range * 0.25

        lower = current_price - grid_range / 2 + shift
        upper = current_price + grid_range / 2 + shift

        # Grid seviyesi sayısına göre mesafe
        # NOT: Eski kod max(5, ...) ile 5 seviyenin altina iniyordu.
        # Bu, kucuk aralik + az seviye kombinasyonunu (hizli tetikleme)
        # engelliyordu. Artik 3 seviyeye kadar izin verilir; adim
        # komisyon esiginin altinda kalirsa islem acilmaz (bkz.
        # GridEngine.is_step_profitable).
        level_count = max(3, Config.GRID_LEVELS)
        step = (upper - lower) / (level_count - 1)

        log.info(f"📐 Dinamik Grid: [{round_price(lower)} - {round_price(upper)}] | Adim: {round_price(step)} "
                 f"({(step / current_price * 100):.3f}%) | {level_count} seviye | "
                 f"Trend: {trend} | Vol: {volatility:.2f}%")

        return {
            'lower': round_price(lower),
            'upper': round_price(upper),
            'step': round_price(step),
            'trend': trend,
            'volatility': round(volatility, 2),
            'rsi': round(self.calculate_rsi(), 1),
            'level_count': level_count,
            'step_pct': round(step / current_price * 100, 4) if current_price else 0
        }

    def get_signal(self, current_price, grid_lower=None, grid_upper=None, grid_levels=None):
        """Birleşik sinyal: trend + RSI + grid pozisyonu"""
        rsi = self.calculate_rsi()
        trend = self.detect_trend()

        signal = 'HOLD'
        reason = 'Bekle'

        # Grid ortasına göre konum hesapla
        if grid_lower and grid_upper:
            grid_span = grid_upper - grid_lower
            position_pct = (current_price - grid_lower) / grid_span * 100 if grid_span else 50
        else:
            position_pct = 50

        # Grid seviyesine yakinlik kontrolu (asil grid mantigi)
        level_signal = self._check_grid_level(current_price, grid_levels)

        # 1) Grid seviyesine dokundu -> AL/SAT (oncelikli)
        if level_signal == 'BUY':
            signal = 'BUY'
            reason = "Grid seviyesine dokundu (AL)"

        elif level_signal == 'SELL':
            signal = 'SELL'
            reason = "Grid seviyesine dokundu (SAT)"

        # 2) RSI asiri satim -> AL
        elif rsi < Config.RSI_OVERSOLD and trend != 'YUKSELEN':
            signal = 'BUY'
            reason = f"RSI asiri satim ({rsi:.0f})"

        # 3) RSI asiri alim -> SAT
        elif rsi > Config.RSI_OVERBOUGHT and trend != 'DUSEN':
            signal = 'SELL'
            reason = f"RSI asiri alim ({rsi:.0f})"

        # 4) Grid alt bolge -> AL
        elif position_pct < 42 and trend != 'YUKSELEN':
            signal = 'BUY'
            reason = f"Grid alt bolge ({position_pct:.0f}%)"

        # 5) Grid ust bolge -> SAT
        elif position_pct > 58 and trend != 'DUSEN':
            signal = 'SELL'
            reason = f"Grid ust bolge ({position_pct:.0f}%)"

        # 6) Yukselen trendde momentum
        elif trend == 'YUKSELEN' and 45 < rsi < 70:
            signal = 'BUY'
            reason = "Yukselen trend momentumu"

        # 7) Dusen trendde momentum
        elif trend == 'DUSEN' and 30 < rsi < 55:
            signal = 'SELL'
            reason = "Dusen trend momentumu"

        # 8) Yatay piyasada RSI + grid konumu birlikte
        elif trend == 'YATAY' and position_pct < 47 and rsi < 52:
            signal = 'BUY'
            reason = f"Grid alt yari ({position_pct:.0f}%)"

        elif trend == 'YATAY' and position_pct > 53 and rsi > 48:
            signal = 'SELL'
            reason = f"Grid ust yari ({position_pct:.0f}%)"

        return {
            'signal': signal,
            'reason': reason,
            'rsi': round(rsi, 1),
            'trend': trend,
            'price': current_price,
            'position_pct': round(position_pct, 1),
            'volatility': round(self.calculate_volatility(), 2)
        }

    def _check_grid_level(self, current_price, grid_levels):
        """Fiyat bir grid seviyesine ne kadar yakin? Dokunduysa sinyal dondur."""
        if not grid_levels or current_price <= 0 or len(grid_levels) < 2:
            return None

        # En yakin grid seviyesini bul
        nearest = min(grid_levels, key=lambda lv: abs(lv - current_price))
        distance_pct = abs(current_price - nearest) / current_price * 100

        # Tolerans = grid mesafesinin yarisi (dinamik)
        grid_step = abs(grid_levels[1] - grid_levels[0])
        tolerance_pct = (grid_step / 2 / current_price) * 100
        tolerance_pct = max(0.15, min(tolerance_pct, 1.5))

        if distance_pct <= tolerance_pct:
            if current_price < nearest:
                return 'BUY'   # Seviyenin altinda - al
            else:
                return 'SELL'  # Seviyenin ustunda - sat

        return None
