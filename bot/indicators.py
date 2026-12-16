"""
Teknik indikatorler - saf numpy
ATR, MACD, Bollinger Bands, VWAP, Stochastic RSI
"""
import numpy as np
from config import Config


def _safe(val, default=0.0):
    """NaN/Inf guvenli sayi"""
    try:
        f = float(val)
        if np.isnan(f) or np.isinf(f):
            return default
        return f
    except (TypeError, ValueError):
        return default


def sma(values, period):
    """Simple moving average"""
    if len(values) < period:
        return np.array([])
    arr = np.asarray(values, dtype=float)
    cumsum = np.cumsum(np.insert(arr, 0, 0))
    return (cumsum[period:] - cumsum[:-period]) / period


def ema(values, period):
    """Exponential moving average"""
    if len(values) < period:
        return np.array([])
    arr = np.asarray(values, dtype=float)
    # NaN degerleri at (macd_line gibi serilerde olabilir)
    arr = arr[~np.isnan(arr)]
    if len(arr) < period:
        return np.array([])
    k = 2.0 / (period + 1.0)
    out = np.empty(len(arr))
    out[:] = np.nan
    # Ilk deger: SMA
    out[period - 1] = np.mean(arr[:period])
    for i in range(period, len(arr)):
        out[i] = arr[i] * k + out[i - 1] * (1 - k)
    return out


def atr(highs, lows, closes, period=14):
    """
    Average True Range - gercek volatilite olcumu.
    Stop mesafesi ATR'ye gore ayarlanabilir.
    """
    if len(highs) < period + 1:
        return 0.0

    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    c = np.asarray(closes, dtype=float)

    prev_close = c[:-1]
    tr = np.maximum.reduce([
        h[1:] - l[1:],          # Gercek aralik
        np.abs(h[1:] - prev_close),
        np.abs(l[1:] - prev_close)
    ])

    if len(tr) < period:
        return float(np.mean(tr)) if len(tr) else 0.0

    # Wilder's smoothing
    atr_val = np.mean(tr[:period])
    for i in range(period, len(tr)):
        atr_val = (atr_val * (period - 1) + tr[i]) / period

    return float(atr_val)


def macd(closes, fast=12, slow=26, signal=9):
    """
    MACD - trend momentum gostergesi.
    Returns: dict {macd, signal, histogram, cross}
    """
    empty = {'macd': 0.0, 'signal': 0.0, 'histogram': 0.0, 'cross': 'none'}

    if len(closes) < slow + signal:
        return empty

    c = np.asarray(closes, dtype=float)
    ef = ema(c, fast)
    es = ema(c, slow)

    if len(ef) == 0 or len(es) == 0:
        return empty

    # es'yi ef ile hizala (es daha kisa -> ofset)
    offset = len(ef) - len(es)
    if offset < 0:
        return empty

    # Ortak gecerli (NaN'siz) bolgeyi bul
    start = max(fast - 1, offset + slow - 1)
    if start >= len(ef):
        return empty

    macd_line = ef[start:] - es[start - offset:]

    if len(macd_line) < signal:
        return {'macd': float(macd_line[-1]) if len(macd_line) else 0.0,
                'signal': 0.0, 'histogram': 0.0, 'cross': 'none'}

    signal_line = ema(macd_line, signal)
    if len(signal_line) == 0 or np.isnan(signal_line[-1]):
        return empty

    macd_val = _safe(macd_line[-1])
    signal_val = _safe(signal_line[-1])
    hist = macd_val - signal_val

    cross = 'none'
    if len(macd_line) >= 2 and len(signal_line) >= 2:
        prev_diff = _safe(macd_line[-2]) - _safe(signal_line[-2])
        if prev_diff <= 0 and hist > 0:
            cross = 'bullish'
        elif prev_diff >= 0 and hist < 0:
            cross = 'bearish'

    return {
        'macd': round(macd_val, 4),
        'signal': round(signal_val, 4),
        'histogram': round(hist, 4),
        'cross': cross
    }


def bollinger(closes, period=20, std_mult=2.0):
    """
    Bollinger Bands - ortalamadan sapma.
    Returns: dict {upper, middle, lower, bandwidth, percent_b, squeeze}
    """
    if len(closes) < period:
        return {'upper': 0.0, 'middle': 0.0, 'lower': 0.0,
                'bandwidth': 0.0, 'percent_b': 0.5, 'squeeze': False}

    c = np.asarray(closes, dtype=float)[-period:]
    c = c[~np.isnan(c)]
    if len(c) < 2:
        return {'upper': 0.0, 'middle': 0.0, 'lower': 0.0,
                'bandwidth': 0.0, 'percent_b': 0.5, 'squeeze': False}

    middle = float(np.mean(c))
    std = float(np.std(c))
    upper = middle + (std * std_mult)
    lower = middle - (std * std_mult)

    bandwidth = ((upper - lower) / middle * 100) if middle > 0 else 0.0
    rng = upper - lower
    percent_b = ((c[-1] - lower) / rng) if rng > 0 else 0.5

    # Squeeze: bantlar daralmis (volatilite artisinin oncesi)
    squeeze = bandwidth < 2.0

    return {
        'upper': round(upper, 2),
        'middle': round(middle, 2),
        'lower': round(lower, 2),
        'bandwidth': round(bandwidth, 3),
        'percent_b': round(percent_b, 4),
        'squeeze': squeeze
    }


def vwap(highs, lows, closes, volumes):
    """
    VWAP - hacim agirlikli ortalama fiyat.
    Gun ici destek/direnç seviyesi olarak kullanilir.
    """
    if len(closes) < 2 or len(volumes) != len(closes):
        return 0.0

    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    c = np.asarray(closes, dtype=float)
    v = np.asarray(volumes, dtype=float)

    typical = (h + l + c) / 3.0
    total_vol = float(np.sum(v))
    if total_vol <= 0:
        return float(c[-1])

    return float(np.sum(typical * v) / total_vol)


def stochastic_rsi(closes, rsi_values, period=14, k_period=3, d_period=3):
    """
    Stochastic RSI - RSI'nin stochastic versiyonu.
    Overbought/oversold sinyalleri icin.
    """
    if len(rsi_values) < period + k_period + d_period:
        return {'k': 50.0, 'd': 50.0, 'oversold': False, 'overbought': False}

    r = np.asarray(rsi_values, dtype=float)
    window = r[-period:]
    lo = np.min(window)
    hi = np.max(window)

    if hi - lo < 1e-9:
        stoch = np.full(len(r) - period, 50.0)
    else:
        stoch = (r[-len(r) + period:] - lo) / (hi - lo) * 100

    k = sma(stoch, k_period)
    d = sma(k, d_period)

    k_val = float(k[-1]) if len(k) else 50.0
    d_val = float(d[-1]) if len(d) else 50.0

    return {
        'k': round(k_val, 2),
        'd': round(d_val, 2),
        'oversold': k_val < 20,
        'overbought': k_val > 80
    }


class IndicatorEngine:
    """
    Tum indikatorleri tek nesnede toplar.
    OHLCV verisinden hesaplar, sonuclari cache'ler.
    """

    def __init__(self):
        self.last_result = {}
        self.last_price = 0.0

    def calculate(self, ohlcv, current_price=0.0):
        """
        OHLCV'den indikatorleri hesapla.
        ohlcv: [[timestamp, open, high, low, close, volume], ...]
        """
        if not ohlcv or len(ohlcv) < 5:
            return self._empty()

        highs = [c[2] for c in ohlcv]
        lows = [c[3] for c in ohlcv]
        closes = [c[4] for c in ohlcv]
        volumes = [c[5] for c in ohlcv if len(c) > 5] or [1] * len(closes)

        if len(volumes) != len(closes):
            volumes = [1] * len(closes)

        price = current_price or closes[-1]
        self.last_price = price

        result = {
            'price': round(price, 2),
            'atr': 0.0,
            'atr_pct': 0.0,
            'macd': {'macd': 0.0, 'signal': 0.0, 'histogram': 0.0, 'cross': 'none'},
            'bollinger': {'upper': 0.0, 'middle': 0.0, 'lower': 0.0,
                          'bandwidth': 0.0, 'percent_b': 0.5, 'squeeze': False},
            'vwap': 0.0,
            'vwap_diff_pct': 0.0,
            'trend_strength': 0.0,
            'signals': []
        }

        # --- ATR ---
        if Config.ATR_ENABLED:
            a = _safe(atr(highs, lows, closes, Config.ATR_PERIOD))
            result['atr'] = round(a, 2)
            result['atr_pct'] = round((a / price * 100), 3) if price > 0 else 0.0

        # --- MACD ---
        if Config.MACD_ENABLED:
            result['macd'] = macd(closes, Config.MACD_FAST,
                                  Config.MACD_SLOW, Config.MACD_SIGNAL)
            if result['macd']['cross'] != 'none':
                result['signals'].append(
                    'MACD {0}'.format(result['macd']['cross']))

        # --- Bollinger ---
        if Config.BOLLINGER_ENABLED:
            result['bollinger'] = bollinger(closes, Config.BOLLINGER_PERIOD,
                                           Config.BOLLINGER_STD)
            bb = result['bollinger']
            if bb['percent_b'] > 1.0:
                result['signals'].append('BB üst bandı üstü')
            elif bb['percent_b'] < 0.0:
                result['signals'].append('BB alt bandı altı')
            if bb['squeeze']:
                result['signals'].append('BB squeeze (volatilite patlaması)')

        # --- VWAP ---
        if Config.VWAP_ENABLED:
            v = _safe(vwap(highs, lows, closes, volumes))
            result['vwap'] = round(v, 2)
            result['vwap_diff_pct'] = round((price - v) / v * 100, 3) if v > 0 else 0.0
            if abs(result['vwap_diff_pct']) > 1.0:
                result['signals'].append(
                    'VWAP {0}'.format('üstü' if price > v else 'altı'))

        # --- Trend gucu (MACD histogram normalize) ---
        hist = abs(_safe(result['macd']['histogram']))
        if hist > 0 and price > 0:
            result['trend_strength'] = round(min(100.0, hist / price * 10000), 1)

        self.last_result = result
        return result

    def _empty(self):
        return {
            'price': 0.0, 'atr': 0.0, 'atr_pct': 0.0,
            'macd': {'macd': 0.0, 'signal': 0.0, 'histogram': 0.0, 'cross': 'none'},
            'bollinger': {'upper': 0.0, 'middle': 0.0, 'lower': 0.0,
                          'bandwidth': 0.0, 'percent_b': 0.5, 'squeeze': False},
            'vwap': 0.0, 'vwap_diff_pct': 0.0, 'trend_strength': 0.0,
            'signals': []
        }

    def get_status(self):
        """Dashboard icin"""
        r = dict(self.last_result or self._empty())
        return {
            'price': r.get('price', 0),
            'atr': r.get('atr', 0),
            'atr_pct': r.get('atr_pct', 0),
            'macd': r.get('macd', {}),
            'bollinger': r.get('bollinger', {}),
            'vwap': r.get('vwap', 0),
            'vwap_diff_pct': r.get('vwap_diff_pct', 0),
            'trend_strength': r.get('trend_strength', 0),
            'signals': r.get('signals', [])
        }

    def suggested_stop_distance(self, price, atr_value=None):
        """
        ATR bazli stop mesafesi onerisi.
        ATR yoksa default yuzde.
        """
        if atr_value is None:
            atr_value = self.last_result.get('atr', 0)

        if atr_value and price > 0:
            # 1.5 ATR - makul bir stop mesafesi
            return round(atr_value * 1.5 / price * 100, 3)
        return round(Config.STOP_LOSS_PCT, 3)
