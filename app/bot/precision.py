"""
Fiyat yuvarlama - coinin fiyat buyuklugune gore.

Eskiden her yerde round(price, 2) kullaniliyordu. 1000SHIB gibi 0.0032
USDT'lik coinlerde fiyat, grid alt/ust siniri ve adim 0.00'a iniyor,
dinamik grid kurulamiyor ve bot BTC'ye gore ayarli sabit grid ile
(44000-50000) her dongude ALIS emri gonderiyordu.
"""
import math


def round_price(value, sig=6):
    """1 ve ustu fiyatlarda 2 basamak, altinda `sig` anlamli basamak."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return value
    if v == 0 or not math.isfinite(v):
        return v
    if abs(v) >= 1:
        return round(v, 2)
    decimals = sig - 1 - int(math.floor(math.log10(abs(v))))
    return round(v, decimals)
