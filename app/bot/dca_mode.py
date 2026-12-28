"""
DCA modu: grafik trendinin yonunde, kisa geri cekilmede alan, fiyat ters gittikce
esit eklemeler yapan ve ortalama maliyetin %2 ilerisinde hepsini kapatan bot.

Kural (coin basina; hesap ve bakiye ortak):
  - Yon: 5, 10, 20, 30 ve 60 gunluk fiyat kanallari 4 saatte bir oy verir
    (yukari +1, asagi -1). Toplam >= +1 yukari, <= -1 asagi, 0 yonsuz.
    (2026-12-26 kullanicinin istegiyle esik 2'den 1'e indi: daha sik islem.
    Testte 12 aylik pencereler kotu/tipik/iyi 91/104/175$, en kotu dusus %27;
    gorulmemis coinlerde tipik 101$ (esik 2 iken 124$).)
  - Ilk emir: 15 dk'lik mum kapanisinda RSI, yukari trendde 42'nin altindaysa
    LONG; asagi trendde 58'in ustundeyse SHORT.
    (2026-12-26 kullanicinin istegiyle 35/65'ten 40/60'a: daha sik islem.
    Gercek kodla 16 pencere: kotu/tipik/iyi 89/109/188$, ortalama 129$ (35/65:
    91/104/175$, 122$); en kotu dusus %46 (35/65: %27), gunde 3,9 kapanan islem.
    2026-12-28 kullanicinin secimiyle 42/58'e: 7 coin, 3 kat, 16 pencere: kotu/tipik/iyi
    60/117/546$ (40/60: 49/121/619$), zararli 6/16 ve en kotu dusus %83 (ayni), tasfiye yok.
    45/55 ve 48/52 bazi pencerelerde hesabi sifirladi.)
    Tutar = max(Binance'in en kucuk emri, bakiye / 6).
    (2026-12-27 kullanici onayiyla once bakiye/18'den bakiye/12'ye ve toplam sinir 1 kattan
    1,5 kata; ayni gun kullanicinin secimiyle bakiye/7,2 ve 2,5 kat, Binance kaldiraci 5x.
    Gercek kodla 16 pencere, tasfiye dahil: kotu/tipik/iyi 61/96/457$, ortalama 184$
    (1,5 katta 85/107/232$, 156,5$); zararli pencere %38, tipik dusus %54, en kotu %72;
    tasfiye olmadi; en buyuk pozisyon bakiyenin 4,8 kati.
    2026-12-28 ETH 7. coin; kullanicinin secimiyle bakiye/6 ve 3 kat. 7 coinle 16 pencere:
    kotu/tipik/iyi 49/121/619$ (2,5 katta 70/125/443$), zararli 6/16, en kotu dusus %83,
    tasfiye olmadi.)
  - Ek emir: ILK fiyattan her %4 ters gidiste ayni tutar, en fazla 5 kez.
    Borsada bekleyen limit emirdir.
  - Kar: ortalama maliyetin %2 ilerisinde hepsi kapanir (borsada bekleyen
    reduceOnly limit emir).
  - Trend ters donerse islem piyasa emriyle kapanir. Yonsuz kalirsa yeni islem
    acilmaz, acik islem devam eder.
  - Toplam pozisyon bakiyenin 3 katini asacaksa yeni emir (ilk ya da ek) verilmez.
  - Acil stop: ilk fiyattan %50 uzakta borsada durur. Bot ya da sunucu olurse
    diye; testte sonucu degistirmedi (%25-40 ise belirgin kotulestirdi).

"Girilecek mi" kararini yuvarlak masa verir (bot/council.py, decide): yukaridaki kuralin aynisi.

Test (6 coin, tek hesap, gercek en kucuk emirler, komisyon + funding dahil):
12 aylik 16 pencerede 91$ -> kotu 70 / tipik 114 / iyi 170, pencerelerin %38'i
zararli, tipik dusus %27, en kotu %42. Garanti degildir.
"""
import math
import threading
import time
from datetime import datetime, timezone

from bot.council import Council, decide
from bot.logger import log

STATE_KEY = 'dca_state'
M15 = 15 * 60 * 1000
H4 = 4 * 3600 * 1000
DAY = 24 * 3600 * 1000
TREND_DAYS = (5, 10, 20, 30, 60)
TREND_BARS = 1000                      # 4s mum (~166 gun): tum gecmisle ayni yonu verir (6 coinde fark 0)
MIN_VOTES = 1                          # trend yonu icin gereken en az oy (once 2 idi)
DONE = ('closed', 'filled')
DEAD = ('canceled', 'cancelled', 'expired', 'rejected')
SIGN = {'long': 1, 'short': -1}
# Borsa yeni kapanan mumu birkac saniye gec yansitabilir
CANDLE_DELAY = 3000


def trend_votes(candles, windows=TREND_DAYS):
    """
    KAPANMIS 4 saatlik mumlardan (eskiden yeniye) trend oyu: -5 .. +5.

    n gunluk kanal = son n-1 gunun kapanislari + o anki fiyat. Fiyat kanalin
    tepesine ulasinca "yukari" oyu baslar; kanal ortasinin (sadece yukari
    kayan cizgi) altina inince biter. "Asagi" oyu bunun aynasidir.
    """
    rows, daily = [], {}
    for c in candles:
        day = (int(c[0]) + H4 - 1) // DAY
        price = float(c[4])
        rows.append((day, price))
        daily[day] = price
    if not rows:
        return 0
    first = rows[0][0]
    closes, last = [], rows[0][1]
    for day in range(first, rows[-1][0] + 1):
        last = daily.get(day, last)
        closes.append(last)
    votes = 0
    for n in windows:
        k = n - 1
        chan = [(max(closes[i - k:i]), min(closes[i - k:i])) if i >= k else None
                for i in range(len(closes))]
        up = down = False
        up_line = down_line = 0.0
        for day, p in rows:
            hl = chan[day - first]
            if hl is None:
                continue
            hi, lo = max(hl[0], p), min(hl[1], p)
            mid = (hi + lo) / 2
            if up:
                if p < up_line:
                    up = False
                elif mid > up_line:
                    up_line = mid
            if not up and p >= hi:
                up, up_line = True, mid
            if down:
                if p > down_line:
                    down = False
                elif mid < down_line:
                    down_line = mid
            if not down and p <= lo:
                down, down_line = True, mid
        votes += int(up) - int(down)
    return votes


def direction_of(votes):
    if votes is None:
        return None
    return 1 if votes >= MIN_VOTES else (-1 if votes <= -MIN_VOTES else 0)


def rsi_last(closes, n=14):
    """Son kapanisin RSI'i (Wilder yumusatmasi)."""
    gain = loss = 0.0
    prev = None
    for c in closes:
        c = float(c)
        if prev is not None:
            d = c - prev
            gain += ((d if d > 0 else 0.0) - gain) / n
            loss += ((-d if d < 0 else 0.0) - loss) / n
        prev = c
    if loss <= 0:
        return 100.0 if gain > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + gain / loss)


def sig6(v):
    """Fiyat gosterimi: 6 anlamli basamak (DOGE 0.05078, BNB 471.76)."""
    return float('{0:.6g}'.format(float(v)))


class DcaBot:

    def __init__(self, broker, symbols, db=None, notify=None, record_trade=None,
                 rsi_low=42.0, rsi_high=58.0, extra_orders=5, step_pct=4.0, tp_pct=2.0,
                 divisor=6.0, max_exposure=3.0, stop_pct=50.0, min_equity=15.0,
                 taker=0.0005, maker=0.0002, feed=None):
        self.br = broker
        self.symbols = list(symbols)
        self.db = db
        self.notify = notify
        self.record_trade = record_trade
        self.rsi_low = float(rsi_low)
        self.rsi_high = float(rsi_high)
        self.extra = max(0, int(extra_orders))
        self.dev = float(step_pct) / 100.0
        self.tp = float(tp_pct) / 100.0
        self.divisor = max(1.0, float(divisor))
        self.cap = float(max_exposure)
        self.stop_pct = float(stop_pct) / 100.0
        self.min_equity = float(min_equity)
        self.taker = float(taker)
        self.maker = float(maker)

        self.deals = {}            # sembol -> acik islem (kalici)
        self.bars = {}             # sembol -> son islenen 15 dk mumunun kapanis zamani (kalici)
        self.pnl_total = 0.0
        self.closed_total = 0
        self.won_total = 0
        self.day = ''
        self.day_pnl = 0.0
        self.day_closed = 0
        self.day_orders = 0
        self.last_event = ''

        self.equity = 0.0
        self.pos = {}              # borsadaki TUM pozisyonlar
        self.price = {}
        self.votes = {}            # sembol -> trend oyu
        self.trend_at = {}         # sembol -> oyun ait oldugu 4s kapanis zamani
        self.rsi = {}
        self.busy = set()          # eski 1 saatlik kuralin hala yonettigi coinler
        self.foreign = {}          # botun acmadigi pozisyon olan coinler
        self.wait = {}             # sembol -> bu zamana kadar emir deneme (hata sonrasi)
        self.why = {}              # sembol -> yeni islem neden acilmadi (panel)
        self.clean = set(self.symbols)   # bekleyen emirleri gozden gecirilecek coinler (acilista hepsi)
        self.booted = set()        # bu surecte emirleri ilk kez okunmus coinler
        self.lock = threading.RLock()   # acil durdurma Telegram is parcacigindan gelebilir
        self._dirty = False
        self._err_at = {}
        self.council = Council(self.symbols, db=db, feed=feed)
        self._agenda = []          # karari verilen, konusmasi henuz yazilmamis coinler
        self._load()

    # ------------------------------------------------------------------
    # Kayit
    # ------------------------------------------------------------------
    def _load(self):
        if not self.db:
            return
        try:
            data = self.db.get_model_state(STATE_KEY) or {}
        except Exception as e:
            log.error("[DCA] Kayit okunamadi: {0}".format(e))
            data = {}
        if not isinstance(data, dict):
            return
        for sym, d in (data.get('deals') or {}).items():
            if isinstance(d, dict) and d.get('side') in SIGN and d.get('first'):
                self.deals[sym] = d
        try:
            self.bars = {k: int(v) for k, v in (data.get('bars') or {}).items()}
            self.pnl_total = float(data.get('pnl_total') or 0)
            self.closed_total = int(data.get('closed_total') or 0)
            self.won_total = int(data.get('won_total') or 0)
            self.day = str(data.get('day') or '')
            self.day_pnl = float(data.get('day_pnl') or 0)
            self.day_closed = int(data.get('day_closed') or 0)
            self.day_orders = int(data.get('day_orders') or 0)
            self.last_event = str(data.get('last_event') or '')
        except (TypeError, ValueError, AttributeError) as e:
            log.warning("[DCA] Kayitta bozuk alan: {0}".format(e))

    def _save(self, force=True):
        """Durumu veritabanina yaz. False: yazilamadi (her dongunun sonunda yeniden denenir)."""
        if not self.db or not (force or self._dirty):
            return True
        self._dirty = True
        try:
            ok = self.db.set_model_state(STATE_KEY, {
                'deals': self.deals, 'bars': self.bars,
                'pnl_total': round(self.pnl_total, 6), 'closed_total': self.closed_total,
                'won_total': self.won_total, 'day': self.day, 'day_pnl': round(self.day_pnl, 6),
                'day_closed': self.day_closed, 'day_orders': self.day_orders,
                'last_event': self.last_event})
        except Exception as e:
            ok = False
            log.error("[DCA] Durum kaydedilemedi: {0}".format(e))
        if ok is False:                       # Database hatayi yutup False dondurur
            log.error("[DCA] Durum veritabanina yazilamadi - yeniden denenecek")
            return False
        self._dirty = False
        return True

    # ------------------------------------------------------------------
    # Yardimcilar
    # ------------------------------------------------------------------
    @staticmethod
    def _base(sym):
        return str(sym).split('/')[0]

    def _coins(self):
        """Listedeki coinler + (listeden cikarilmis olsa da) islemi acik kalanlar."""
        return list(dict.fromkeys(self.symbols + list(self.deals)))

    def _say(self, sym, text, notify=True, level='info'):
        msg = "[DCA {0}] {1}".format(self._base(sym), text)
        getattr(log, level)(msg)
        self.last_event = msg
        self._dirty = True
        if notify and callable(self.notify):
            try:
                self.notify("DCA {0}: {1}".format(self._base(sym), text))
            except Exception:
                pass

    def _error(self, sym, what, e, now, pause_s=60):
        """Hatayi logla (ayni hata dakikada bir) ve coine kisa sure emir verme."""
        self.wait[sym] = now + pause_s * 1000
        key = (sym, what)
        if now - self._err_at.get(key, -10 ** 15) >= 60000:
            self._err_at[key] = now
            log.error("[DCA {0}] {1}: {2}".format(self._base(sym), what, str(e)[:300]))

    def _roll_day(self, now):
        today = datetime.fromtimestamp(now / 1000.0, timezone.utc).strftime('%Y-%m-%d')
        if self.day != today:
            self.day, self.day_pnl, self.day_closed, self.day_orders = today, 0.0, 0, 0
            self._dirty = True

    def _record(self, sym, side, price, amount, profit, reason, closed, pct=0.0):
        # side = POZISYONUN yonu (panel kapanista AL/SAT'i buna gore cevirir)
        trade = {'time': datetime.now().strftime('%H:%M:%S'),
                 'side': 'buy' if side == 'long' else 'sell',
                 'price': sig6(price), 'amount': round(float(amount), 8),
                 'cost': round(float(price) * float(amount), 2), 'profit': round(float(profit), 4),
                 'profit_pct': round(float(pct), 4), 'reason': reason, 'closed': bool(closed),
                 'symbol': sym}
        if self.db:
            try:
                self.db.add_bot_trade(trade)
            except Exception as e:
                log.warning("[DCA] Islem kaydedilemedi: {0}".format(e))
        if callable(self.record_trade):
            try:
                self.record_trade(trade)
            except Exception:
                pass

    def _leverage(self):
        """Binance'te yeni islemlere verilen kaldirac (panel icin); bilinmiyorsa None."""
        lev = getattr(self.br, 'leverage', None)
        return lev if isinstance(lev, (int, float)) and not isinstance(lev, bool) else None

    def _qty(self, sym, usd, price, pad):
        """usd tutarinin adima yuvarlanmis miktari; Binance'in en kucuk emrinden kucuk olmaz."""
        r = self.br.rules(sym)
        step = float(r['step'])
        n = max(int(round(usd / price / step)),
                int(math.ceil(float(r['min_notional']) * pad / price / step - 1e-9)),
                int(math.ceil(float(r['min_qty']) / step - 1e-9)), 1)
        return round(n * step, 8)

    def _refresh(self):
        """Borsadaki pozisyonlar ve fiyatlar. Okunamazsa False: o dongude HICBIR emir verilmez."""
        try:
            self.pos = self.br.positions()
        except Exception as e:
            log.warning("[DCA] Pozisyonlar okunamadi, bu tur atlandi: {0}".format(str(e)[:200]))
            return False
        self.price = {}                       # okunamazsa eski fiyatla emir verilmesin
        try:
            self.price = {s: float(p) for s, p in self.br.prices(self._coins()).items() if p}
        except Exception as e:
            log.warning("[DCA] Fiyatlar okunamadi: {0}".format(str(e)[:200]))
        for sym, p in self.pos.items():
            if p.get('mark') and not self.price.get(sym):
                self.price[sym] = float(p['mark'])
        return True

    def total_notional(self):
        """Hesaptaki TUM pozisyonlarin buyuklugu ($); borsaya yeni gonderilen ilk emirler dahil."""
        tot = sum(abs(float(p['qty'])) * float(p.get('mark') or p.get('entry') or 0)
                  for p in self.pos.values())
        for sym, d in self.deals.items():
            if not d.get('seen') and sym not in self.pos:
                tot += float(d['usd'])
        return tot

    # ------------------------------------------------------------------
    # Ana adim
    # ------------------------------------------------------------------
    def step(self, equity, allow_open=True, now_ms=None, busy=()):
        """Her dongude cagrilir. busy: baska bir kuralin yonettigi coinler (dokunulmaz)."""
        with self.lock:
            return self._step(equity, allow_open, now_ms, busy)

    def _step(self, equity, allow_open, now_ms, busy):
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        self.busy = set(busy or ())
        try:
            eq = float(equity or 0)
        except (TypeError, ValueError):
            eq = 0.0
        if not eq > 0:                        # NaN dahil
            return False                      # bakiye okunamadi: bu tur emir yok, panelde son deger kalir
        self.equity = eq
        if not self._refresh():
            return False
        self._roll_day(now)
        for sym in sorted(self.clean - self.busy):
            if self._guard(self._tidy, sym, now, sym not in self.booted):
                self.booted.add(sym)
        for sym in self._coins():
            self._guard(self._sync, sym, now)
        self._update_trend(now)
        for sym in list(self.deals):
            d = self.deals[sym]
            if (sym not in self.busy and d.get('seen') and self.direction(sym) == -SIGN[d['side']]):
                self._guard(self._close, sym, now, 'DCA_TREND')
        opened = self._entries(now, allow_open)
        if opened and self._refresh():
            for sym in opened:
                self._guard(self._sync, sym, now)
        self._maintain(now)
        self._save(force=False)
        self._meet(now, allow_open)
        return True

    def _guard(self, fn, sym, now, *args):
        """Bir coindeki hata digerlerini durdurmasin."""
        try:
            return fn(sym, now, *args)
        except Exception as e:
            self._error(sym, getattr(fn, '__name__', 'adim').strip('_'), e, now)
            return None

    def direction(self, sym):
        return direction_of(self.votes.get(sym))

    # ------------------------------------------------------------------
    # Trend yonu ve giris sinyali
    # ------------------------------------------------------------------
    def _update_trend(self, now):
        slot = now - now % H4
        if now - slot < CANDLE_DELAY:
            return
        for sym in self._coins():
            if self.trend_at.get(sym, 0) >= slot or self.wait.get('trend:' + sym, 0) > now:
                continue
            try:
                rows = [c for c in self.br.candles(sym, '4h', TREND_BARS) if int(c[0]) + H4 <= now]
            except Exception as e:
                self._error('trend:' + sym, 'Trend mumlari alinamadi', e, now, pause_s=30)
                continue
            if not rows or int(rows[-1][0]) + H4 != slot:
                self.wait['trend:' + sym] = now + 10000    # yeni mum henuz yansimadi
                continue
            old, self.votes[sym] = self.votes.get(sym), trend_votes(rows)
            self.trend_at[sym] = slot
            if old is not None and direction_of(old) != self.direction(sym):
                log.info("[DCA {0}] Trend yonu degisti: {1} -> {2}".format(
                    self._base(sym), old, self.votes[sym]))

    def _entries(self, now, allow_open):
        """15 dk'lik mum kapaninca RSI'a bak, uygunsa ilk emri ver. Acilan coinleri dondurur."""
        slot = now - now % M15
        opened = []
        if now - slot < CANDLE_DELAY:
            return opened
        for sym in self.symbols:
            done = self.bars.get(sym, 0) >= slot
            if done and sym in self.rsi:
                continue
            try:
                rows = [c for c in self.br.candles(sym, '15m', 499) if int(c[0]) + M15 <= now]
            except Exception as e:
                self._error(sym, '15 dk mumlari alinamadi', e, now, pause_s=20)
                continue
            if not rows or int(rows[-1][0]) + M15 != slot:
                continue
            self.rsi[sym] = rsi_last([c[4] for c in rows])
            if done:
                continue                      # yeniden baslatma: bu mum islenmisti, RSI yalniz panel icin
            self.bars[sym] = slot
            self._dirty = True
            if not self.price.get(sym):
                self.price[sym] = float(rows[-1][4])
            side, self.why[sym] = decide(
                self.rsi[sym], self.direction(sym), self.rsi_low, self.rsi_high,
                taken=sym in self.deals or sym in self.busy or bool(self.foreign.get(sym)),
                fresh=now - self.trend_at.get(sym, 0) <= H4 + M15, block=self._block(sym, allow_open))
            if side and self._guard(self._open, sym, now, 'long' if side > 0 else 'short'):
                opened.append(sym)
            self._agenda.append((sym, slot, side, sym in opened, [c[4] for c in rows[-97:]]))
        return opened

    def _block(self, sym, allow_open):
        if not allow_open:
            return 'Yeni işlem durduruldu (güvenlik molası)'
        if sym in self.clean:
            return 'Borsadaki eski emirler temizleniyor'
        if self.equity < self.min_equity:
            return 'Bakiye {0:.0f}$ altında'.format(self.min_equity)
        return None

    def _open(self, sym, now, side):
        price = float(self.price[sym])
        qty = self._qty(sym, self.equity / self.divisor, price, 1.01)
        usd = qty * price
        if self.total_notional() + usd > self.cap * self.equity + 1e-9:
            self.why[sym] = 'Toplam pozisyon sınıra ulaştı'
            log.info("[DCA {0}] Sinyal var ama toplam pozisyon sinirda (${1:.2f} / ${2:.2f})".format(
                self._base(sym), self.total_notional(), self.cap * self.equity))
            return False
        self.br.prepare(sym)
        # Emirden ONCE kaydet: surec tam bu anda olurse yeni surec pozisyonu taniyabilsin
        self.deals[sym] = {'side': side, 'first': price, 'entry': price, 'qty': qty, 'usd': round(usd, 6),
                           'n': 1, 'opened': now, 'seen': False, 'chk': 0, 'fee': 0.0, 'real': 0.0,
                           'tp': None, 'add': None, 'stop': None, 'stop_at': 0}
        if not self._save():
            del self.deals[sym]
            self.why[sym] = 'Kayıt yazılamadı, işlem açılmadı'
            return False
        try:
            self.br.market(sym, 'buy' if side == 'long' else 'sell', qty)
        except Exception as e:
            # Emir ulasmis da olabilir: karari bir sonraki esitleme verir
            self._error(sym, 'Ilk emir hatasi', e, now)
        return True

    # ------------------------------------------------------------------
    # Yuvarlak masa: emirler verildikten SONRA konusma yazilir
    # ------------------------------------------------------------------
    def _meet(self, now, allow_open):
        agenda, self._agenda = self._agenda, []
        for item in agenda:
            self.council.hold_session(lambda: self._facts(now, allow_open, *item))
        self.council.save()

    def _facts(self, now, allow_open, sym, slot, side, sent, closes):
        """Masa konusmasinin malzemesi. Yalniz okur."""
        d, deal, rsi = self.deals.get(sym), None, self.rsi[sym]
        closes = [sig6(c) for c in closes]
        px = float(self.price.get(sym) or closes[-1])
        if d:
            s, nx = SIGN[d['side']], self.next_add(sym)
            deal = {'side': d['side'], 'entry': d['entry'], 'usd': d['qty'] * d['entry'], 'n': int(d['n']),
                    'next': nx[0] if nx else None, 'tp': d['entry'] * (1 + s * self.tp),
                    'pct': s * (px / d['entry'] - 1) * 100}
        return {'sym': sym, 'slot': slot, 'now': now, 'px': px, 'closes': closes,
                'c24': (closes[-1] / closes[0] - 1) * 100 if len(closes) > 96 else None,
                'rsi': rsi, 'low': self.rsi_low, 'high': self.rsi_high,
                'signal': 1 if rsi < self.rsi_low else (-1 if rsi > self.rsi_high else 0),
                'votes': self.votes.get(sym), 'dir': self.direction(sym),
                'dirs': {x: self.direction(x) for x in self.symbols}, 'min_votes': MIN_VOTES,
                'busy': sym in self.busy, 'foreign': bool(self.foreign.get(sym)),
                'deal': deal, 'opened': bool(sent and deal),
                'why': self.why.get(sym) or ('Emir gönderilemedi' if side and not sent else None),
                'blocked': not allow_open, 'equity': self.equity, 'total': self.total_notional(),
                'cap': self.cap * self.equity, 'step': self.dev * 100, 'extra': self.extra}

    # ------------------------------------------------------------------
    # Borsayla esitleme
    # ------------------------------------------------------------------
    def _sync(self, sym, now):
        if sym in self.busy:
            return
        p = self.pos.get(sym)
        q = float(p['qty']) if p else 0.0
        d = self.deals.get(sym)
        if d is None:
            foreign = abs(q) > 0
            if foreign and not self.foreign.get(sym):
                log.warning("[DCA {0}] Borsada botun acmadigi pozisyon var ({1}) - bu coine dokunulmuyor".format(
                    self._base(sym), q))
            self.foreign[sym] = foreign
            return
        self.foreign[sym] = False
        half = float(self.br.rules(sym)['step']) / 2
        have = q * SIGN[d['side']]
        if not d.get('seen'):
            if have <= half:
                if now - int(d['opened']) > 60000:
                    log.warning("[DCA {0}] Ilk emir dolmadi, islem iptal".format(self._base(sym)))
                    del self.deals[sym]
                    self._save()
                    self.council.event('dolmadi', sym, now, SIGN[d['side']])
                return
            self._opened(sym, d, p, have)
            return
        if abs(have - d['qty']) <= half and now - int(d.get('chk') or 0) < 60000:
            return
        d['chk'] = now
        self._dirty = True
        if have > half:
            d['gone'] = 0
        known, unsure = float(d['qty']), False
        if d['add']:
            before = float(d['add'].get('done') or 0)
            st = self.br.order(sym, d['add']['id'])
            if st:
                known += max(float(st['filled'] or 0) - before, 0.0)
                self._apply_add(sym, d, st)
            else:
                d['chk'], unsure = 0, True    # ek emrin durumu okunamadi: sonraki dongude yine bak
        if have <= half:
            self._finish(sym, now)
            return
        if d['tp']:
            st = self.br.order(sym, d['tp']['id'])
            if st:
                self._apply_tp(d, st)
        d['qty'] = round(have, 8)
        d['entry'] = float(p.get('entry') or d['entry'])
        if have > known + half and not unsure:
            # Kayitsiz buyume (or. emir yaniti kayboldu): adet, toplam maliyetten bulunur
            d['n'] = max(int(d['n']), min(self.extra + 1, int(round(have * d['entry'] / d['usd']))))
        self._save()

    def _opened(self, sym, d, p, have):
        d['qty'] = round(have, 8)
        d['entry'] = d['first'] = float(p.get('entry') or d['first'])
        d['seen'] = True
        d['fee'] = d['qty'] * d['entry'] * self.taker
        self.day_orders += 1
        self._save()
        self._record(sym, d['side'], d['entry'], d['qty'], 0.0, 'DCA_ILK', False)
        self._say(sym, "{0} açıldı: {1:g} adet @ {2:g} (~{3:.2f}$)".format(
            d['side'].upper(), d['qty'], sig6(d['entry']), d['qty'] * d['entry']))

    def _apply_add(self, sym, d, st):
        """Ek emrin durumunu isle: doldu / iptal oldu / bekliyor."""
        a = d['add']
        filled = float(st['filled'] or 0)
        price = float(st.get('average') or a['px'])
        new = filled - float(a.get('done') or 0)
        if new > 0:
            a['done'] = filled
            d['fee'] += new * price * (self.taker if a.get('mkt') else self.maker)
            self._dirty = True
        if st['status'] in DONE or (st['status'] in DEAD and filled >= a['qty'] * 0.5):
            d['add'] = None
            d['n'] = int(d['n']) + 1
            self.day_orders += 1
            self._save()
            self._record(sym, d['side'], price, filled, 0.0, 'DCA_EK{0}'.format(d['n'] - 1), False)
            self._say(sym, "{0}. ek emir doldu: {1:g} adet @ {2:g}".format(d['n'] - 1, filled, sig6(price)))
            self.council.event('ek', sym, d.get('chk') or time.time() * 1000, SIGN[d['side']], c=d['n'], p=sig6(price))
        elif st['status'] in DEAD:
            d['add'] = None
            self._dirty = True

    def _apply_tp(self, d, st):
        """Kar emrinin kismi dolumunu isle; emir borsada kalmadiysa yeniden konulsun."""
        t = d['tp']
        new = float(st['filled'] or 0) - float(t.get('done') or 0)
        if new > 0:
            px = float(st.get('average') or t['px'])
            t['done'] = float(st['filled'])
            d['real'] += SIGN[d['side']] * (px - d['entry']) * new - px * new * self.maker
            self._dirty = True
        if st['status'] in DONE + DEAD:
            d['tp'] = None
            self._dirty = True

    def _finish(self, sym, now, reason=None):
        """Borsada pozisyon kalmamis: nasil kapandigini bul, kaydet, emirleri temizle."""
        d = self.deals[sym]
        s = SIGN[d['side']]
        price, rate, why = None, self.taker, 'DCA_DISARIDAN'
        st = self.br.order(sym, d['tp']['id']) if d['tp'] else None
        if st and st['status'] in DONE:
            price, rate, why = float(st.get('average') or d['tp']['px']), self.maker, 'DCA_KAR'
        elif reason is None:
            # Kar emriyle kapanmamis: tek bir hatali okumaya guvenip pozisyonu birakma,
            # sonraki dongude dogrula (emir durumu okunamiyorsa 5 kez dene)
            d['gone'] = int(d.get('gone') or 0) + 1
            if d['gone'] <= (5 if d['tp'] and st is None else 1):
                d['chk'] = 0
                return False
        if price is None:
            if not self.price.get(sym):
                d['chk'], d['gone'] = 0, max(1, int(d.get('gone') or 0))
                return False                  # fiyat okunamadi: K/Z uydurma, sonraki dongu
            price = float(self.price[sym])
            if d.get('stop') and s * (price - d['stop']) <= 0.02 * d['stop']:
                price, why = float(d['stop']), 'DCA_ACIL_STOP'
        self._book(sym, now, price, float(d['qty']), reason or why, rate)
        return True

    def _book(self, sym, now, price, qty, reason, rate):
        """Kapanan islemi kaydet ve arkasindaki emirleri temizle."""
        d = self.deals.pop(sym)
        s = SIGN[d['side']]
        net = s * (price - d['entry']) * qty - price * qty * rate + float(d['real']) - float(d['fee'])
        pct = s * (price / d['entry'] - 1) * 100
        self._roll_day(now)
        self.pnl_total += net
        self.day_pnl += net
        self.closed_total += 1
        self.day_closed += 1
        self.day_orders += 1
        self.won_total += int(net > 0)
        self._save()
        text = {'DCA_KAR': 'kâr hedefi', 'DCA_TREND': 'trend döndü', 'DCA_ELLE': 'elle kapatıldı',
                'DCA_ACIL_STOP': 'acil stop', 'DCA_DISARIDAN': 'borsada kapanmış',
                'EMERGENCY': 'acil durdurma'}.get(reason, reason)
        self._record(sym, d['side'], price, qty, net, reason, True, pct)
        self._say(sym, "{0} kapandı ({1}): {2:g} → {3:g}, {4} emir, net {5:+.2f}$ (bugün {6:+.2f}$)".format(
            d['side'].upper(), text, sig6(d['entry']), sig6(price), d['n'], net, self.day_pnl))
        self.council.event('kapandi', sym, now, s, c=int(d['n']), n=round(net, 4), p=sig6(price), x=text)
        if s * float((self.pos.get(sym) or {}).get('qty') or 0) > 0:
            del self.pos[sym]                 # az once biz kapattik; yeni okuma bir sonraki dongude
        self.clean.add(sym)                   # emirleri temizlenene kadar bu coinde yeni islem acilmaz
        self._guard(self._tidy, sym, now)

    def _tidy(self, sym, now, first_run=False):
        """
        Botun bu coinde bekleyen ama kaydinda olmayan emirlerini iptal et (acilista,
        islem kapaninca ve hatali emir gonderiminden sonra); pozisyon da yoksa kalan
        stoplari sil. Hic kalmadigi gorulene kadar coin self.clean'de durur ve yeni
        emir verilmez.
        """
        for _ in range(2):                    # ikinci tur iptallerin gerceklestigini dogrular
            own = self.br.own_orders(sym)
            if first_run and own and sym not in self.deals and self._restorable(sym, own):
                self._restore(sym, now)
            d = self.deals.get(sym) or {}
            keep = {str((d.get(k) or {}).get('id')) for k in ('tp', 'add')}
            stale = [o['id'] for o in own if str(o['id']) not in keep]
            for oid in stale:
                log.info("[DCA {0}] Kayitsiz emir iptal ediliyor: {1}".format(self._base(sym), oid))
                self.br.cancel(sym, oid)
            left = len(stale)
            if sym not in self.deals and sym not in self.pos:
                left += int(self.br.cancel_stops(sym) or 0)
            if not left:
                self.clean.discard(sym)
                break
        return True

    def _restorable(self, sym, own):
        """Kayitsiz pozisyon botun mu? Botun onu kapatacak kar emri bekliyorsa evet."""
        p = self.pos.get(sym)
        if not p:
            return False
        close = 'sell' if float(p['qty']) > 0 else 'buy'
        return any(o.get('reduce') and o.get('side') == close for o in own)

    def _restore(self, sym, now):
        """Kayit kaybolmus ama pozisyon ve botun kar emri borsada duruyor: islemi geri kur."""
        p = self.pos[sym]
        s = 1 if float(p['qty']) > 0 else -1
        qty, entry = abs(float(p['qty'])), float(p['entry'])
        one = self._qty(sym, self.equity / self.divisor, entry, 1.01) * entry
        n = max(1, min(self.extra + 1, int(round(qty * entry / one))))
        # n esit tutarli emrin ortalamasindan ilk fiyat
        first = entry * sum(1.0 / (1 - s * self.dev * i) for i in range(n)) / n
        self.deals[sym] = {'side': 'long' if s > 0 else 'short', 'first': first, 'entry': entry,
                           'qty': round(qty, 8), 'usd': round(qty * entry / n, 6), 'n': n, 'opened': now,
                           'seen': True, 'chk': 0, 'fee': qty * entry * self.taker, 'real': 0.0,
                           'tp': None, 'add': None, 'stop': None, 'stop_at': 0}
        self._save()
        self._say(sym, "kayıt bulunamadı, borsadaki {0} pozisyonu geri yüklendi ({1} emir, ortalama {2:g})".format(
            self.deals[sym]['side'].upper(), n, sig6(entry)), level='warning')

    # ------------------------------------------------------------------
    # Kapatma
    # ------------------------------------------------------------------
    def _drop_add(self, sym, now):
        """Bekleyen ek emri iptal et. True: borsada ek emir kalmadigi kesin."""
        d = self.deals[sym]
        if not d['add']:
            return True
        self.br.cancel(sym, d['add']['id'])
        st = self.br.order(sym, d['add']['id'])
        if st:
            self._apply_add(sym, d, st)       # iptalden hemen once dolmus olabilir
        d['chk'] = 0
        self._dirty = True
        return d['add'] is None

    def _drop_tp(self, sym, now):
        """Bekleyen kar emrini iptal et. False: dolmus ya da durumu bilinmiyor."""
        d = self.deals[sym]
        if not d['tp']:
            return True
        self.br.cancel(sym, d['tp']['id'])
        st = self.br.order(sym, d['tp']['id'])
        d['chk'] = 0
        self._dirty = True
        if not st or st['status'] not in DEAD:
            return False
        self._apply_tp(d, st)
        return True

    def _close(self, sym, now, reason):
        """Islemi piyasa emriyle kapat. Basarisizsa kayit durur, sonraki dongu yeniden dener."""
        if self.wait.get(sym, 0) > now and reason not in ('EMERGENCY', 'DCA_ELLE'):
            return False
        d = self.deals[sym]
        s = SIGN[d['side']]
        if not self._drop_add(sym, now) or not self._drop_tp(sym, now):
            return False
        p = self.br.positions().get(sym)
        qty = float(p['qty']) * s if p else 0.0
        half = float(self.br.rules(sym)['step']) / 2
        if qty <= half:
            # Elle kapatmada beklenen durum; digerlerinde sonraki dongu dogrular
            return self._finish(sym, now, reason if reason in ('EMERGENCY', 'DCA_ELLE') else None)
        d['qty'], d['entry'] = round(qty, 8), float(p.get('entry') or d['entry'])
        o = self.br.market(sym, 'sell' if s > 0 else 'buy', d['qty'], reduce=True)
        st = self.br.order(sym, o.get('id')) or o
        price = float(st.get('average') or o.get('average') or self.price.get(sym) or d['entry'])
        filled = float(st.get('filled') or 0) or d['qty']
        if filled < d['qty'] - half:
            d['real'] += s * (price - d['entry']) * filled - price * filled * self.taker
            d['qty'] = round(d['qty'] - filled, 8)
            self._save()
            return False
        self._book(sym, now, price, d['qty'], reason, self.taker)
        return True

    def close_now(self, sym, reason='DCA_ELLE', now_ms=None):
        """Panel / acil durdurma: bu coindeki islemi hemen kapat."""
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        with self.lock:
            if sym not in self.deals or not self._refresh():
                return False
            return bool(self._guard(self._close, sym, now, reason))

    def close_all(self, reason='EMERGENCY', now_ms=None):
        return sum(1 for sym in list(self.deals) if self.close_now(sym, reason, now_ms))

    def pause(self, now_ms=None):
        """Bot duraklatildi: pozisyon BUYUTEN bekleyen emirler kalkar; kar emri ve acil stop kalir."""
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        with self.lock:
            for sym in list(self.deals):
                if self.deals[sym].get('add') and sym not in self.busy:
                    self._guard(self._drop_add, sym, now)
            self._save(force=False)

    # ------------------------------------------------------------------
    # Borsada bekleyen emirler: ek emir, kar emri, acil stop
    # ------------------------------------------------------------------
    def next_add(self, sym):
        """(fiyat, miktar) siradaki ek emir; kalmadiysa None."""
        d = self.deals[sym]
        if d['n'] > self.extra:
            return None
        px = self.br.round_price(sym, d['first'] * (1 - SIGN[d['side']] * self.dev * d['n']))
        return (px, self._qty(sym, d['usd'], px, 1.001)) if px > 0 else None

    def _maintain(self, now):
        # 'gone': borsada pozisyon gorunmedi, dogrulanana kadar emir YOK (yoksa pozisyonu yeniden acar)
        live = [s for s, d in self.deals.items() if s not in self.busy and d.get('seen') and not d.get('gone')
                and self.price.get(s)]
        # 1) Ek emirler: hepsi birden dolsa bile toplam pozisyon siniri asmasin.
        #    Yer yetmiyorsa fiyati seviyesine en yakin olan coin once alir.
        rows = []
        for sym in live:
            nx = self.next_add(sym)
            if nx:
                s = SIGN[self.deals[sym]['side']]
                rows.append((s * (self.price[sym] - nx[0]) / self.price[sym], sym, nx))
        free = self.cap * self.equity - self.total_notional()
        want = {}
        for dist, sym, (px, qty) in sorted(rows):
            # Yeni emirde %1 pay: sinirda her dongude koy-iptal yapmasin
            pad = 0.0 if self.deals[sym]['add'] else 0.01 * self.cap * self.equity
            if px * qty + pad <= free + 1e-9:
                want[sym] = (px, qty, self.deals[sym]['n'])
                free -= px * qty
        for sym in live:
            a = self.deals[sym]['add']
            if a and (sym not in want or a['k'] != self.deals[sym]['n']):
                self._guard(self._drop_add, sym, now)
        for sym in live:
            if self.wait.get(sym, 0) > now or sym in self.clean:
                continue
            if sym in want and sym in self.deals and not self.deals[sym]['add']:
                self._guard(self._place_add, sym, now, want[sym])
            if sym in self.deals:
                self._guard(self._place_tp, sym, now)
            if sym in self.deals:
                self._guard(self._place_stop, sym, now)

    def _place_add(self, sym, now, nx):
        d = self.deals[sym]
        px, qty, k = nx
        if d['n'] != k:
            return                            # eski ek emir iptal edilirken dolmus: seviye degisti
        s = SIGN[d['side']]
        side = 'buy' if s > 0 else 'sell'
        if s * (self.price[sym] - px) <= 0:
            # Fiyat seviyeyi coktan gecmis (yer yeni acildi): simdiki fiyattan al
            qty = self._qty(sym, d['usd'], self.price[sym], 1.01)
            o = self._send(sym, self.br.market, side, qty)
            d['add'] = {'id': o['id'], 'px': self.price[sym], 'qty': qty, 'k': k, 'done': 0.0, 'mkt': True}
            d['chk'] = 0
        else:
            o = self._send(sym, self.br.limit, side, qty, px)
            d['add'] = {'id': o['id'], 'px': px, 'qty': qty, 'k': k, 'done': 0.0}
        self._save()

    def _place_tp(self, sym, now):
        d = self.deals[sym]
        if d['add'] and d['add'].get('mkt'):
            return                            # ek emir az once doldu: once ortalama maliyet guncellensin
        s = SIGN[d['side']]
        r = self.br.rules(sym)
        px = self.br.round_price(sym, d['entry'] * (1 + s * self.tp))
        t = d['tp']
        if t:
            left = float(t['qty']) - float(t.get('done') or 0)
            if abs(t['px'] - px) <= float(r['tick']) / 2 and abs(left - d['qty']) <= float(r['step']) / 2:
                return
            if not self._drop_tp(sym, now):
                return
        if s * (self.price[sym] - px) >= 0:
            self._close(sym, now, 'DCA_KAR')  # fiyat hedefi zaten gecmis
            return
        o = self._send(sym, self.br.limit, 'sell' if s > 0 else 'buy', d['qty'], px, True)
        d['tp'] = {'id': o['id'], 'px': px, 'qty': d['qty'], 'done': 0.0}
        self._save()

    def _send(self, sym, fn, *args):
        """Emir gonder. Hata olsa da emir ulasmis olabilir: yenisinden once _tidy calisir."""
        try:
            return fn(sym, *args)
        except Exception:
            self.clean.add(sym)
            raise

    def _place_stop(self, sym, now):
        """Acil stop: ilk fiyattan stop_pct uzakta, borsada durur (10 dk'da bir dogrulanir)."""
        d = self.deals[sym]
        if self.stop_pct <= 0 or now - int(d.get('stop_at') or 0) < 600000:
            return
        s = SIGN[d['side']]
        d['stop'] = self.br.round_price(sym, d['first'] * (1 - s * self.stop_pct))
        res = (self.br.stop(sym, 'sell' if s > 0 else 'buy', d['stop']) or {}).get('status')
        if res == 'breached':
            self._close(sym, now, 'DCA_ACIL_STOP')
            return
        # Konulamadiysa 1 dk sonra yeniden dene
        d['stop_at'] = now if res in ('ok', 'placed', 'skipped') else now - 540000
        self._dirty = True

    # ------------------------------------------------------------------
    # Panel
    # ------------------------------------------------------------------
    def unrealized(self, every=False):
        """Acik K/Z ($): DCA islemleri; every=True ise hesaptaki TUM pozisyonlar."""
        return sum(float(p.get('pnl') or 0) for s, p in self.pos.items() if every or s in self.deals)

    def status(self):
        coins = []
        for sym in self._coins():
            d = self.deals.get(sym)
            px = self.price.get(sym)
            row = {'symbol': sym, 'price': sig6(px) if px else None, 'votes': self.votes.get(sym),
                   'dir': self.direction(sym),
                   'rsi': round(self.rsi[sym], 1) if sym in self.rsi else None,
                   'busy': sym in self.busy, 'foreign': bool(self.foreign.get(sym)),
                   'note': self.why.get(sym), 'deal': None}
            if d and d.get('seen'):
                s = SIGN[d['side']]
                nx = self.next_add(sym)
                p = self.pos.get(sym) or {}
                row['deal'] = {
                    'side': d['side'], 'entry': sig6(d['entry']), 'first': sig6(d['first']),
                    'qty': d['qty'], 'usd': round(d['qty'] * d['entry'], 2),
                    'orders': int(d['n']), 'max_orders': self.extra + 1,
                    'tp': sig6(d['entry'] * (1 + s * self.tp)), 'tp_live': bool(d['tp']),
                    'next_add': sig6(nx[0]) if nx else None, 'add_live': bool(d['add']),
                    'stop': sig6(d['stop']) if d.get('stop') else None,
                    'pnl': round(float(p.get('pnl') or 0), 3),
                    'pnl_pct': round(s * (px / d['entry'] - 1) * 100, 2) if px else None,
                    'opened_ts': int(d['opened'])}
            coins.append(row)
        return {'enabled': True, 'coins': coins, 'equity': round(self.equity, 2),
                'total_notional': round(self.total_notional(), 2),
                'cap_usd': round(self.cap * self.equity, 2), 'cap': self.cap, 'leverage': self._leverage(),
                'unrealized': round(self.unrealized(), 3), 'open_pnl': round(self.unrealized(True), 3),
                'pnl_total': round(self.pnl_total, 4),
                'closed_total': self.closed_total, 'won_total': self.won_total,
                'day_pnl': round(self.day_pnl, 4), 'day_closed': self.day_closed,
                'day_orders': self.day_orders, 'last_event': self.last_event,
                'rule': {'rsi_low': self.rsi_low, 'rsi_high': self.rsi_high, 'extra': self.extra,
                         'step_pct': round(self.dev * 100, 4), 'tp_pct': round(self.tp * 100, 4),
                         'divisor': self.divisor, 'stop_pct': round(self.stop_pct * 100, 4),
                         'min_votes': MIN_VOTES},
                'council': self.council.status()}
