"""
Piyasa durumu korumasi: grid'in para kaybettigi anlarda yeni acilisi durdurur.

Grid yatay piyasada kazanir; fiyat tek yone guclu gittiginde acilan her
ters pozisyon stop'a gider. Iki koruma:

1. TREND DURDURMA: son `lookback` 15 dk'lik mumda fiyat hem belirgin
   hareket ettiyse (|degisim| >= move_min %) hem de bu hareket "duz"
   olduysa (verimlilik orani ER >= er_min: net degisim / toplam yol),
   yeni acilis yok. Acik pozisyonlar (hedef/stop) yonetilmeye devam eder.
2. ANI HAREKET: tek 15 dk'lik mumda >= shock_pct hareket -> bir sure yeni
   acilis yok (haber / likidasyon dalgasi).

Ayni fonksiyon canli botta ve egitim simulasyonunda kullanilir, boylece
egitim bu korumanin acik/kapali halini dogru olcer.
"""


def efficiency(seq):
    """Verimlilik orani: |son - ilk| / toplam yol (0 = salinim, 1 = dumduz trend)."""
    if len(seq) < 2:
        return 0.0
    path = 0.0
    for a, b in zip(seq, seq[1:]):
        path += abs(b - a)
    if path <= 0:
        return 0.0
    return abs(seq[-1] - seq[0]) / path


def check(closes_done, price, lookback=16, er_min=0.55, move_min=1.5, shock_pct=1.5):
    """
    closes_done: tamamlanmis 15 dk kapanislari (eskiden yeniye), price: anlik fiyat.
    Donus: {'trend': bool, 'shock': bool, 'er': float, 'move_pct': float, 'jump_pct': float}
    """
    out = {'trend': False, 'shock': False, 'er': 0.0, 'move_pct': 0.0, 'jump_pct': 0.0}
    n = len(closes_done)
    if n < 2 or not price:
        return out
    last = float(closes_done[-1])
    if shock_pct and shock_pct > 0:
        prev = float(closes_done[-2])
        jumps = [abs(price / last - 1) * 100 if last else 0.0,
                 abs(last / prev - 1) * 100 if prev else 0.0]
        out['jump_pct'] = round(max(jumps), 3)
        out['shock'] = out['jump_pct'] >= shock_pct
    if er_min and er_min > 0 and n >= lookback:
        seq = [float(x) for x in closes_done[-lookback:]] + [float(price)]
        er = efficiency(seq)
        move = (seq[-1] / seq[0] - 1) * 100 if seq[0] else 0.0
        out['er'] = round(er, 3)
        out['move_pct'] = round(move, 3)
        out['trend'] = er >= er_min and abs(move) >= move_min
    return out
