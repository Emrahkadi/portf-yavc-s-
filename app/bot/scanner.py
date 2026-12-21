"""
Coin tarayici: Binance USDT paritelerini grid ticaretine uygunluklarina gore siralar.

Grid botu yatay ama hareketli piyasada kazanir, tek yone giden piyasada stop yer.
Her coin icin son 3 gunun 1 saatlik mumlarindan:
  - hareket (ATR %): ne kadar salindigi (grid adimlarini doldurur)
  - verimlilik orani (ER): |net degisim| / toplam yol. 0'a yakin = yatay salinim
  - hacim: likidite (kayma / dolum riski)
Puan = ATR% x (1 - ER), dusuk hacim ve asiri oynaklik cezali.

Yalnizca ONERI uretir: bot sembolu kendisi degistirmez.
"""
import time
from datetime import datetime

from config import Config
from bot.logger import log


def _cfg(name, default):
    return getattr(Config, name, default)


class CoinScanner:

    def __init__(self, futures=True, client=None, top_n=None):
        self.futures = futures
        self._client = client
        self.top_n = int(top_n or _cfg('SCANNER_TOP_N', 40))
        self.min_volume = float(_cfg('SCANNER_MIN_VOLUME_USDT', 20_000_000))

    def _exchange(self):
        if self._client is not None:
            return self._client
        import ccxt
        cls = ccxt.binanceusdm if self.futures else ccxt.binance
        self._client = cls({'enableRateLimit': True, 'timeout': 20000})
        return self._client

    def _universe(self, ex):
        tickers = ex.fetch_tickers()
        rows = []
        for sym, t in tickers.items():
            if self.futures:
                if not sym.endswith('/USDT:USDT'):
                    continue
            elif not sym.endswith('/USDT') or ':' in sym:
                continue
            base = sym.split('/')[0]
            if base.endswith(('UP', 'DOWN', 'BULL', 'BEAR')) or base in ('USDC', 'FDUSD', 'TUSD', 'BUSD'):
                continue
            vol = float(t.get('quoteVolume') or 0)
            if vol < self.min_volume:
                continue
            rows.append((sym, vol, float(t.get('last') or 0), float(t.get('percentage') or 0)))
        rows.sort(key=lambda r: r[1], reverse=True)
        return rows[:self.top_n]

    @staticmethod
    def metrics(candles):
        """1h mumlardan (ts, o, h, l, c, v) grid uygunluk olculeri."""
        if len(candles) < 24:
            return None
        closes = [float(c[4]) for c in candles]
        trs = []
        for i in range(1, len(candles)):
            h, low, pc = float(candles[i][2]), float(candles[i][3]), closes[i - 1]
            trs.append(max(h - low, abs(h - pc), abs(low - pc)) / pc * 100 if pc else 0.0)
        atr = sum(trs) / len(trs) if trs else 0.0
        path = sum(abs(closes[i] - closes[i - 1]) for i in range(1, len(closes)))
        er = abs(closes[-1] - closes[0]) / path if path else 1.0
        hi, lo = max(float(c[2]) for c in candles), min(float(c[3]) for c in candles)
        range_pct = (hi - lo) / lo * 100 if lo else 0.0
        change = (closes[-1] / closes[0] - 1) * 100 if closes[0] else 0.0
        return {'atr_pct': round(atr, 3), 'er': round(er, 3), 'range_pct': round(range_pct, 2),
                'change_pct': round(change, 2)}

    @staticmethod
    def score(m, volume):
        if not m:
            return 0.0
        atr = m['atr_pct']
        s = atr * (1.0 - m['er'])
        # cok sakin (ucret ustu adim cikmaz) ya da asiri oynak (stop riski) cezasi
        if atr < 0.35:
            s *= atr / 0.35
        if atr > 2.5:
            s *= 2.5 / atr
        # hacim: 20M -> 0.8x, 1B+ -> 1.0x
        s *= min(1.0, 0.8 + 0.2 * min(1.0, volume / 1e9))
        return round(s * 100, 1)

    def scan(self, current_symbol=None, hours=72):
        t0 = time.time()
        out = {'ran_at': datetime.now().isoformat(timespec='seconds'), 'ok': False}
        try:
            ex = self._exchange()
            uni = self._universe(ex)
            rows = []
            since = int((time.time() - hours * 3600) * 1000)
            for sym, vol, last, chg24 in uni:
                try:
                    candles = ex.fetch_ohlcv(sym, '1h', since=since, limit=hours + 2)
                except Exception as exc:  # tek coin hatasi taramayi durdurmasin
                    log.debug("[TARAMA] {0}: {1}".format(sym, exc))
                    continue
                m = self.metrics(candles[:-1] if len(candles) > 1 else candles)
                if not m:
                    continue
                rows.append(dict(m, symbol=sym, volume=round(vol), last=last, change24=round(chg24, 2),
                                 score=self.score(m, vol), current=(sym == current_symbol)))
            rows.sort(key=lambda r: r['score'], reverse=True)
            for i, r in enumerate(rows):
                r['rank'] = i + 1
            cur = next((r for r in rows if r['current']), None)
            out.update(ok=True, coins=rows[:15], scanned=len(rows), current=cur,
                       duration_s=round(time.time() - t0, 1))
            if rows:
                log.info("[TARAMA] {0} coin tarandi. En uygun: {1}{2}".format(
                    len(rows), ', '.join('{0} ({1})'.format(r['symbol'].split('/')[0], r['score'])
                                         for r in rows[:3]),
                    '' if not cur else ' | mevcut {0}: #{1}'.format(cur['symbol'].split('/')[0], cur['rank'])))
        except Exception as exc:
            out['error'] = str(exc)[:200]
            log.warning("[TARAMA] Basarisiz: {0}".format(exc))
        return out
