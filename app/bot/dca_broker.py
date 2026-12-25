"""
DCA modunun borsa katmani: birden fazla coin, TEK ccxt baglantisi.

Ana FuturesExchange'in ccxt istemcisi paylasilir (her coin icin ayri istemci
~500 piyasanin verisini bellege yeniden yukluyordu). Miktar adimi ve en kucuk
emir, Binance filtrelerinden okunur: DOGE/ADA/AVAX gibi adimi 1 olan coinlerde
FuturesExchange yardimcilari adimi "basamak sayisi" saniyor.

Okuma hatalari YUTULMAZ, cagirana iletilir: "okunamadi" ile "pozisyon yok"
ayni sey degildir.
"""
import itertools
import time

from bot.futures import FuturesExchange
from bot.logger import log

# Botun verdigi emirleri digerlerinden (or. telefondan elle verilen) ayirir
PREFIX = 'dcabot'


def _num(*vals):
    """Ilk pozitif sayi, yoksa 0."""
    for v in vals:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f > 0:
            return f
    return 0.0


class DcaBroker:

    def __init__(self, main, symbols, leverage=3):
        self.main = main
        self.symbols = list(symbols)
        self.leverage = max(1, int(leverage))
        self._fx = {}
        self._rules = {}
        self._ready = set()
        self._ids = itertools.count(1)
        self._sent = {}            # emir no -> gonderildigi an (sn)

    @property
    def client(self):
        return self.main.exchange

    def fx(self, sym):
        """Coine bagli FuturesExchange (ccxt istemcisi ortak, yeniden baglanmaz)."""
        f = self._fx.get(sym)
        if f is None:
            f = self._fx[sym] = FuturesExchange(sym)
            f.exchange = self.main.exchange
            f.watch_mode = bool(getattr(self.main, 'watch_mode', False))
            f.margin_mode = 'cross'
            f.leverage = self.leverage
        return f

    # --- Piyasa kurallari -------------------------------------------------
    def rules(self, sym):
        r = self._rules.get(sym)
        if r is None:
            m = self.client.market(sym)
            f = {x.get('filterType'): x for x in ((m.get('info') or {}).get('filters') or [])
                 if isinstance(x, dict)}
            lot, mlot = f.get('LOT_SIZE') or {}, f.get('MARKET_LOT_SIZE') or {}
            lim, prec = m.get('limits') or {}, m.get('precision') or {}
            step = max(_num(lot.get('stepSize')), _num(mlot.get('stepSize'))) or _num(
                (lim.get('amount') or {}).get('min'), prec.get('amount'))
            tick = _num((f.get('PRICE_FILTER') or {}).get('tickSize'), prec.get('price'))
            if step <= 0 or tick <= 0:
                raise ValueError('{0}: miktar/fiyat adimi okunamadi'.format(sym))
            r = self._rules[sym] = {
                'step': step, 'tick': tick,
                'min_qty': max(_num(lot.get('minQty')), _num(mlot.get('minQty')), step),
                'min_notional': _num((f.get('MIN_NOTIONAL') or {}).get('notional'),
                                     (lim.get('cost') or {}).get('min'), 5.0)}
        return r

    def round_price(self, sym, price):
        return float(self.client.price_to_precision(sym, price))

    # --- Okuma ------------------------------------------------------------
    def positions(self):
        """Hesaptaki TUM acik pozisyonlar: {sembol: {qty (short < 0), entry, mark, pnl, liq}}."""
        out = {}
        for p in self.client.fetch_positions():
            c = abs(float(p.get('contracts') or 0))
            if c <= 0:
                continue
            out[p['symbol']] = {
                'qty': c if p.get('side') == 'long' else -c,
                'entry': float(p.get('entryPrice') or 0), 'mark': float(p.get('markPrice') or 0),
                'pnl': float(p.get('unrealizedPnl') or 0), 'liq': float(p.get('liquidationPrice') or 0)}
        return out

    def prices(self, symbols):
        try:
            rows = self.client.fetch_last_prices(list(symbols))
            out = {s: _num((rows.get(s) or {}).get('price')) for s in symbols}
            if all(out.values()):
                return out
        except Exception as e:
            log.debug("[DCA] Toplu fiyat okunamadi, tek tek deneniyor: {0}".format(e))
        out = {}
        for s in symbols:
            t = self.fx(s).get_ticker(s)
            out[s] = _num((t or {}).get('last'))
        return out

    def candles(self, sym, tf, limit):
        return self.client.fetch_ohlcv(sym, tf, limit=limit) or []

    def order(self, sym, order_id):
        """{'status','filled','average','amount'} ya da None (okunamadi)."""
        st = self.fx(sym).order_state(order_id)
        if (st and st['status'] == 'canceled' and not st.get('amount')
                and time.time() - self._sent.get(str(order_id), 0) < 60):
            return None                       # az once gonderildi, borsa henuz bulamiyor: iptal SAYMA
        return st

    def own_orders(self, sym):
        """Bu coinde botun (PREFIX) bekleyen emirleri."""
        out = []
        for o in self.client.fetch_open_orders(sym) or []:
            info = o.get('info') or {}
            cid = str(o.get('clientOrderId') or info.get('clientOrderId') or '')
            if cid.startswith(PREFIX):
                reduce = o.get('reduceOnly') if o.get('reduceOnly') is not None else info.get('reduceOnly')
                out.append({'id': o.get('id'), 'side': o.get('side'),
                            'reduce': str(reduce).lower() == 'true'})
        return out

    # --- Emir -------------------------------------------------------------
    def prepare(self, sym):
        """Ilk emirden once (surec basina bir kez): ortak (cross) teminat ve kaldirac."""
        if sym in self._ready or self.fx(sym).watch_mode:
            return
        try:
            self.client.set_margin_mode('cross', sym)
        except Exception as e:
            if '-4046' not in str(e):         # -4046: zaten cross (ccxt 4.5 bunu hata olarak iletir)
                raise
        self.client.set_leverage(self.leverage, sym)
        self._ready.add(sym)
        log.info("[DCA {0}] Teminat cross, Binance kaldiraci {1}x".format(sym.split('/')[0], self.leverage))

    def _cid(self):
        return '{0}-{1}-{2}'.format(PREFIX, int(time.time() * 1000), next(self._ids))

    def _amount(self, sym, qty):
        """Adima yuvarlanmis miktar, metin olarak (ccxt'nin asagi yuvarlamasina kalmasin)."""
        step = self.rules(sym)['step']
        dec = max(0, len('{0:.10f}'.format(step).rstrip('0').split('.')[1]))
        return '{0:.{1}f}'.format(round(float(qty) / step) * step, dec)

    def _order(self, sym, kind, side, qty, price, params):
        if self.fx(sym).watch_mode:
            raise RuntimeError('izleme modu: emir gonderilmedi')
        params = dict(params, newClientOrderId=self._cid())
        amount = self._amount(sym, qty)
        o = self.client.create_order(sym, kind, side, amount, price, params)
        if not o or not o.get('id'):
            raise RuntimeError('borsa emir numarasi dondurmedi')
        self._sent[str(o['id'])] = time.time()
        log.info("[DCA {0}] Emir: {1} {2} {3}{4}{5}".format(
            sym.split('/')[0], kind, side, amount, ' @ {0}'.format(price) if price else '',
            ' (kapatma)' if params.get('reduceOnly') else ''))
        return {'id': str(o['id']), 'status': str(o.get('status') or '').lower(),
                'filled': float(o.get('filled') or 0), 'average': o.get('average')}

    def market(self, sym, side, qty, reduce=False):
        return self._order(sym, 'market', side, qty, None, {'reduceOnly': True} if reduce else {})

    def limit(self, sym, side, qty, price, reduce=False):
        params = {'timeInForce': 'GTC'}
        if reduce:
            params['reduceOnly'] = True
        return self._order(sym, 'limit', side, qty, self.round_price(sym, price), params)

    def cancel(self, sym, order_id):
        """Sonuc order() ile dogrulanir: zaten dolmus emirde Binance iptali reddeder."""
        return self.fx(sym).cancel_order(order_id, sym)

    def stop(self, sym, close_side, trigger):
        return self.fx(sym).ensure_stop_at(close_side, trigger)

    def cancel_stops(self, sym):
        """Kalan stop emirlerini iptal et; bulunan sayiyi dondurur (0 = kalmadi)."""
        f = self.fx(sym)
        if f.watch_mode:
            return 0
        stops = f._open_protective_stops()
        if stops is None:
            raise RuntimeError('bekleyen stop emirleri okunamadi')
        for st in stops:
            f._cancel_stop(st)
        return len(stops)
