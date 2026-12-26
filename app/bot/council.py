"""
Yuvarlak masa: DCA botunun giris kararini veren alti ajan.

  3 coin uzmani   Zubeyde BTC, Sude ETH, Tugra SOL uzmanidir. Listedeki diger coinler en az
                  isi olana verilir. Yon (trend puani) ve zamanlama (RSI) onun sozudur. ONAYI SART
  Finans          Kasayi korur: guvenlik molasi, en az bakiye, toplam pozisyon siniri
                  (ONAYI SART). Ayrica piyasanin gidisini yorumlar (danisman).
  Haber ve forum  bot/market_feed.py'nin topladigi basliklari ve forum havasini aktarir
                  (danisman).
  Beyin takimi    Raporlari toplar, ozetler ve karari duyurur: GIRILECEK / GIRILMEYECEK.

Kural ile konusma ayridir:
  - decide() yalniz sayilara bakar; gecmis fiyatlarda test edilmis kuralin aynisidir.
    Danismanlarin sozu karari DEGISTIRMEZ, oylari kaydedilir.
  - Konusma emirden SONRA yazilir. Orada cikacak bir hata ne karari ne emri etkiler.
"""
import math
import threading

from bot.logger import log

STATE_KEY = 'dca_council'
HISTORY_KEY = 'dca_council_history'    # girilen her islem: danisman oylari + sonuc (ileride olculebilsin)
HISTORY_MAX = 1000
M15 = 15 * 60 * 1000
EXPERTS = ('zubeyde', 'sude', 'tugra')
HOME = {'BTC': 'zubeyde', 'ETH': 'sude', 'SOL': 'tugra'}       # her uzmanin kendi coini
AGENTS = (('emrah', 'Emrah', 'Beyin takımı'), ('zubeyde', 'Zübeyde', 'BTC uzmanı'), ('sude', 'Sude', 'ETH uzmanı'),
          ('tugra', 'Tuğra', 'SOL uzmanı'), ('gul', 'Gül', 'Haber ve forum'), ('ismail', 'İsmail', 'Finans'))
NAME = {a[0]: a[1] for a in AGENTS}
LEDGER_MAX = 30
FEED_STALE = 3 * 3600 * 1000           # bundan eski haberle yorum yapilmaz
# Turkce ekler okunusa gore: SOL'da, BNB'de ... Listede olmayan coin icin "X tarafinda"
LOC = {'SOL': "'da", 'BNB': "'de", 'XRP': "'de", 'DOGE': "'de", 'ADA': "'da", 'AVAX': "'ta", 'BTC': "'de",
       'ETH': "'de", 'LINK': "'te", 'DOT': "'ta", 'LTC': "'de"}
TAIL = {0: "'ı", 1: "'i", 2: "'si", 3: "'ü", 4: "'ü", 5: "'i", 6: "'sı", 7: "'si", 8: "'i", 9: "'u"}
WAY = {1: 'yukarı', -1: 'aşağı', 0: 'yönsüz'}
SIDE = {1: 'LONG', -1: 'SHORT'}


def decide(rsi, direction, low, high, taken=False, fresh=True, block=None):
    """
    Masanin karari: (yon, engel).
      yon   : +1 LONG ac, -1 SHORT ac, 0 girme
      engel : sinyal VAR ama girilemiyorsa sebebi (panelde gorunur), yoksa None

    taken: coinde zaten islem var · fresh: trend oyu guncel · block: kasanin itirazi (metin)
    """
    signal = 1 if rsi < low else (-1 if rsi > high else 0)      # uzman: zamanlama
    if signal == 0 or signal != direction or taken:             # uzman: yon
        return 0, None
    if not fresh:
        return 0, 'Trend verisi güncel değil'
    if block:                                                   # finans: kasa
        return 0, block
    return signal, None


def expert_of(symbols, sym):
    """Coinin uzmani: BTC, ETH ve SOL kendi uzmaninda; diger coinler sirayla en az isi olana."""
    load = dict.fromkeys(EXPERTS, 0)
    for s in symbols:
        if base(s) in HOME:
            load[HOME[base(s)]] += 1
    for s in symbols:
        who = HOME.get(base(s))
        if who is None:
            who = min(EXPERTS, key=lambda e: (load[e], EXPERTS.index(e)))
            load[who] += 1
        if s == sym:
            return who
    raise ValueError(sym)


# ----------------------------------------------------------------------
# Metin yardimcilari
# ----------------------------------------------------------------------
def base(sym):
    return str(sym).split('/')[0]


def num(v, dec=2, sign=False):
    """Turkce sayi: 1.234,50"""
    s = '{0:{1},.{2}f}'.format(float(v), '+' if sign else '', dec)
    return s.replace(',', '_').replace('.', ',').replace('_', '.').replace('-', '−')


def price(v):
    """5 anlamli basamak: 187,23 · 0,08171 · 50.123"""
    v = float(v)
    if v <= 0:
        return '0'
    dec = min(10, max(0, 4 - int(math.floor(math.log10(v)))))
    s = num(v, dec)
    return s.rstrip('0').rstrip(',') if ',' in s else s


def score(v):
    return '{0:+d}'.format(int(v)).replace('-', '−') if v else '0'


def at(coin):
    return coin + LOC.get(coin, ' tarafında')


def too(coins):
    """'BNB de', 'SOL ve ADA da'"""
    return join(coins) + (' da' if LOC.get(coins[-1], "'de")[-1] == 'a' else ' de')


def count_of(n):
    return '{0}{1}'.format(n, TAIL[n % 10])


def join(items):
    items = list(items)
    return items[0] if len(items) == 1 else ', '.join(items[:-1]) + ' ve ' + items[-1]


def cut(text, n=84):
    text = ' '.join(str(text).split())
    return text if len(text) <= n else text[:n - 1].rsplit(' ', 1)[0] + '…'


# ----------------------------------------------------------------------
# Konusma. f: DcaBot._facts() sozlugu. Donen: ([[kim, metin, ton]], {kim: oy})
# ton: '+' destek, '-' itiraz, '' notr, '!' karar · oy: 1 gir/tut, -1 girme, 0 cekimser
# ----------------------------------------------------------------------
def _pick(f, options, salt=0):
    """Ayni cumle her turda tekrar etmesin; ayni mum icin hep ayni metin."""
    return options[(f['slot'] // M15 + f['idx'] + salt) % len(options)]


def _owner(f):
    s, v, d, rsi = f['coin'], score(f['votes'] or 0), f['dir'], num(f['rsi'], 0)
    low, high = num(f['low'], 0), num(f['high'], 0)
    if f['busy']:
        return 'Eski kuralın açtığı pozisyon duruyor. O kapanmadan {0} için yeni işlem yok.'.format(s), '-'
    if f['foreign']:
        return 'Bu coinde botun açmadığı bir pozisyon var, dokunmuyorum.', '-'
    if f['deal'] and not f['opened']:
        x = f['deal']
        k = 1 if x['side'] == 'long' else -1
        pnl = '%' + num(abs(x['pct']), 1) + (' kârda' if x['pct'] >= 0 else ' ekside')
        head = 'Ortalamamız {0}$, şu an {1}. '.format(price(x['entry']), pnl)
        if d == k:
            return head + 'Yön hâlâ {0}, tutalım.'.format(WAY[k]), '+'
        if d == -k:
            return head + 'Yön döndü, kapatma emri verildi.', '-'
        return head + 'Yön zayıfladı ama tersine dönmedi, tutalım.', '+'
    if d is None:
        return 'Trend verisi henüz gelmedi. Veri yokken görüş bildirmem.', '-'
    sig = f['signal']
    if sig and sig == d and (f['why'] or '').startswith('Trend'):
        return 'Fiyat uygun ama trend verim eski kaldı. Tazelenmeden onay vermem.', '-'
    if sig and sig == d:
        return ('Beklediğim an geldi: yön {0} (puan {1}), fiyat kısa süre {2}, RSI {3}. {4} açalım.'.format(
            WAY[d], v, 'geriledi' if d > 0 else 'yükseldi', rsi, SIDE[d])), '+'
    if d == 0:
        if sig:
            return ('RSI {0}, {1}; ama yön belli değil, puan {2}. {3}'.format(
                rsi, 'ucuz görünüyor' if sig > 0 else 'hızlı yükselmiş', v,
                'Yönü olmayan coinde ucuzluk tuzak olabilir.' if sig > 0 else 'Peşinden koşmam.')), '-'
        return _pick(f, (
            'Yön net değil: trend puanı {0}. Yön demem için en az +{1} ya da −{1} lazım.'.format(
                v, int(f.get('min_votes') or 2)),
            '{0} kararsız. Trend puanı {1}, RSI {2}. Burada işlem aramam.'.format(s, v, rsi),
            'Grafik ne yukarı ne aşağı diyor, puan {0}. Beklemek en doğrusu.'.format(v))), '-'
    if d > 0:
        if sig:
            return 'Yön yukarı ama fiyat hızlı koştu, RSI {0}. Tepeden almam, geri çekilmeyi bekliyorum.'.format(rsi), '-'
        return _pick(f, (
            'Yön yukarı, puan {0}. Ama pahalıdan almam: RSI {1}. {2} altına inerse LONG derim.'.format(v, rsi, low),
            'LONG tarafındayım, puan {0}. Kısa bir geri çekilme bekliyorum: RSI {1}, {2} altına inmeli.'.format(
                v, rsi, low))), '-'
    if sig:
        return 'Yön aşağı ama fiyat zaten sert düştü, RSI {0}. Dipten SHORT açmam, toparlanmayı bekliyorum.'.format(rsi), '-'
    return _pick(f, (
        'Yön aşağı, puan {0}. SHORT için kısa bir yükseliş bekliyorum: RSI {1}, {2} üstüne çıkmalı.'.format(v, rsi, high),
        'SHORT tarafındayım, puan {0}. Fiyat biraz toparlansın: RSI {1}, {2} üstünde satarım.'.format(v, rsi, high))), '-'


def _peer(f, who, want):
    """Diger uzman kendi coinlerinin yonuyle karsilastirir: (metin, ton, oy) ya da None."""
    own = [(base(s), f['dirs'].get(s)) for s in f['symbols'] if s != f['sym'] and expert_of(f['symbols'], s) == who]
    own = [(c, d) for c, d in own if d is not None]
    if not own:
        return None
    say = ', '.join('{0} {1}'.format(join(c for c, x in own if x == d), WAY[d]) for d in (1, -1, 0)
                    if any(x == d for _, x in own))
    if not want:
        if any(d for _, d in own):
            return 'Benim tarafta {0}. {1} onlardan ayrı gidiyor.'.format(say, f['coin']), '', 0
        return 'Benim tarafta da durum aynı: {0} yönsüz.'.format(join(c for c, _ in own)), '', 0
    same, opp = [c for c, d in own if d == want], [c for c, d in own if d == -want]
    if same and not opp:
        return _pick(f, ('Destekliyorum: {0} {1} bakıyor.', 'Katılıyorum, {0} {1} bakıyor.')).format(
            too(same), WAY[want]), '+', 1
    if opp and not same:
        return 'Ben temkinliyim: {0} {1} bakıyor, coinler aynı yönde değil.'.format(join(opp), WAY[-want]), '-', -1
    return 'Benim coinlerim net değil: {0}. Çekimserim.'.format(say), '', 0


def _news(f, want):
    fd = f['feed'] or {}
    if not fd.get('ts') or f['now'] - fd['ts'] > FEED_STALE:
        return 'Haber kaynaklarına şu an ulaşamıyorum, bu tur yorumum yok.', '', 0
    c = (fd.get('coins') or {}).get(f['coin']) or {}
    n, pos, neg = c.get('news', 0), c.get('pos', 0), c.get('neg', 0)
    bull, bear = c.get('bull', 0), c.get('bear', 0)
    news_mood = (pos > neg) - (neg > pos)
    mood = news_mood + (1 if bull > 2 * bear and bull >= 4 else -1 if bear > 2 * bull and bear >= 4 else 0)
    vote = 0 if not want or not mood else (1 if mood * want > 0 else -1)
    tone = {1: '+', -1: '-', 0: ''}[vote]
    if c.get('alert'):
        return 'Dikkat, {0} için riskli haber var: “{1}” ({2}).'.format(
            f['coin'], cut(c['alert']['t']), c['alert']['s']), '-', -1 if want >= 0 else vote
    say = []
    if n and c.get('top'):
        say.append('Son 24 saatte {0} için {1} haber var{2}. Öne çıkan: “{3}” ({4}).'.format(
            f['coin'], n, ': {0} olumlu, {1} olumsuz'.format(pos, neg) if pos + neg else ', tonu nötr',
            cut(c['top']['t'], 72), c['top']['s']))
    if bull + bear:
        say.append('Forumlarda {0} için {1} olumlu, {2} olumsuz ses var. {3}'.format(
            f['coin'], bull, bear, 'Haberlerde {0} olumlu, {1} olumsuz başlık.'.format(pos, neg) if pos + neg else
            'Haberlerin tonu nötr.' if n else 'Yeni haber yok.'))
    if vote and say:                       # destek ya da itiraz varsa sebebi soylenir
        return '{0} Hava {1}, {2} için {3}.'.format(
            say[0] if news_mood * mood > 0 else say[-1], 'olumlu' if mood > 0 else 'olumsuz', SIDE[want],
            'destek' if vote > 0 else 'ters'), tone, vote
    if c.get('topic'):
        say.append('Resmî forumda son konu: “{0}” ({1}).'.format(cut(c['topic']['t'], 78), c['topic']['s']))
    if not (n and c.get('top')):
        heads, alert = [h for h in fd.get('heads') or [] if h.get('t')], fd.get('alert')
        h = alert if alert and _pick(f, (0, 1)) else _pick(f, heads[:6]) if heads else None
        say.append('{0} için yeni haber yok.'.format(f['coin']) + (' {0}: “{1}” ({2}).'.format(
            'Piyasa geneli için uyarı' if h is alert else 'Gündemde', cut(h['t'], 78), h['s']) if h else ''))
    return _pick(f, say), tone, vote


def _fear(v):
    return ('aşırı korku' if v <= 24 else 'korku' if v <= 44 else 'dengeli' if v <= 55 else
            'açgözlülük' if v <= 74 else 'aşırı açgözlülük')


def refused(f):
    """Uzmanin sinyali vardi ama islem acilamadi."""
    return bool(f['why'] and f['signal'] and f['signal'] == f['dir'] and not f['deal'])


def _finance(f, want):
    """Kasa sozu baglayicidir; piyasa yorumu danismandir."""
    fd, s = f['feed'] or {}, f['coin']
    btc = fd.get('btc')
    bd = None if btc is None else (1 if btc >= 2 else -1 if btc <= -2 else 0)
    vote = 0 if not want or not bd else (1 if bd == want else -1)
    tone = {1: '+', -1: '-', 0: ''}[vote]
    if refused(f) and not f['why'].startswith('Trend'):
        if 'Toplam' in f['why']:
            return ('Kasadan onay yok: açık pozisyon {0}$, sınır {1}$. Bu emir sığmıyor.'.format(
                num(f['total']), num(f['cap']))), '-', -1
        return 'Kasadan onay yok: {0}.'.format(f['why']), '-', -1
    if f['opened']:
        text = 'Kasa onaylıyor: emir {0}$, toplam pozisyon {1}$, sınır {2}$.'.format(
            num(f['deal']['usd']), num(f['total']), num(f['cap']))
        if bd is not None:
            text += ' BTC {0}.'.format('de ' + WAY[bd] + ' bakıyor' if bd == want else
                                       WAY[bd] + (' bakıyor, dikkatli olalım' if bd else ''))
        return text, tone or '+', vote or 1
    if f['blocked']:
        return 'Güvenlik molasındayız: yeni işlem açılmıyor, açık işlemler yönetiliyor.', '-', -1
    ways = list(f['dirs'].values())
    topics = ['Kasa: bakiye {0}$, açık pozisyon {1}$, sınır {2}$.'.format(
        num(f['equity']), num(f['total']), num(f['cap']))]
    if bd == 0:
        topics.append('Piyasanın lokomotifi BTC yönsüz, puan {0}. Oradan destek beklemeyelim.'.format(score(btc)))
    if fd.get('fng') is not None:
        v = int(fd['fng'])
        topics.append('Korku endeksi {0}: {1}. {2}'.format(v, _fear(v), (
            'Herkes korkarken fiyat sert oynar, emirleri küçük tutuyoruz.' if v <= 44 else
            'Herkes hırslıyken tepeden almamak lazım.' if v >= 56 else 'Piyasa sakin.')))
    if len(ways) > 1:
        topics.append('Genel tablo: {0} coin yukarı, {1} coin aşağı, {2} coin yönsüz.'.format(
            ways.count(1), ways.count(-1), len(ways) - ways.count(1) - ways.count(-1)))
    ls = ((fd.get('coins') or {}).get(s) or {}).get('long_pct')
    if ls:
        topics.append('Binance hesaplarında {0} LONG oranı %{1}. {2}'.format(s, num(ls, 0), (
            'Kalabalık tek tarafta, ters hareket sert olabilir.' if ls >= 68 or ls <= 32 else
            'Kalabalık tek tarafa yığılmamış.')))
    # Sirayla farkli konu: ayni turda her coinde ayni cumle duyulmasin
    text = topics[(f['slot'] // M15 + f['idx']) % len(topics)]
    if bd:
        text += ' BTC {0} (puan {1}){2}'.format(WAY[bd], score(btc), '.' if not vote else ': {0} için rüzgâr {1}.'.format(
            SIDE[want], 'arkadan' if vote > 0 else 'karşıdan'))
    return text, tone, vote


def talk(f):
    s, d, me = f['coin'], f['dir'] or 0, expert_of(f['symbols'], f['sym'])
    holding = bool(f['deal']) and not f['opened']
    want = (1 if f['deal']['side'] == 'long' else -1) if f['deal'] else d
    lines, votes = [], {}

    def say(who, text, tone=''):
        lines.append([who, text, tone])

    if holding:
        say('emrah', '{0} açık bir {1} işlemimiz var. {2}, tutuyor muyuz?'.format(at(s), SIDE[want], NAME[me]))
    else:
        say('emrah', _pick(f, ('Sırada {0} var, fiyat {1}$. {2}, raporun ne diyor?',
                               '{2}, {0} raporunu alayım. Fiyat {1}$.',
                               '{0} dosyasını açıyorum, fiyat {1}$. Rapor sende {2}.')).format(s, price(f['px']), NAME[me]))
    text, tone = _owner(f)
    say(me, text, tone)
    votes[me] = 1 if tone == '+' else -1

    peers = [p for p in EXPERTS if p != me]
    if (f['slot'] // M15 + f['idx']) % 2:
        peers.reverse()
    heard = False
    for p in peers:
        r = _peer(f, p, want)
        votes[p] = r[2] if r else 0
        if r and not heard:
            say(p, r[0], r[1])
            heard = True
            if r[1] == '-' and d == want:
                say(me, _pick(f, ('Not ettim. Ama kural her coini kendi grafiğiyle ölçer: {0} {1} bakıyor.',
                                  'Doğru, coinler ayrıştı. Yine de {0} kendi grafiğinde {1}, bana o yeter.')).format(s, WAY[d]))
        elif f['opened']:
            c24 = f['c24']
            say(p, ('{0} 24 saatte %{1} {2}. Ya ters gitmeye devam ederse?'.format(
                s, num(abs(c24), 1), 'düştü' if c24 < 0 else 'yükseldi') if c24 is not None and c24 * want < -2
                else 'Ya fiyat ters giderse?'), '-' if votes[p] < 0 else '')
            say(me, 'Her %{0} ters gidişte aynı tutarı ekleriz, en fazla {1} kez{2}. Ortalama yaklaşır, hedef de yaklaşır.'.format(
                num(f['step'], 0), f['extra'], ' (ilki {0}$)'.format(price(f['deal']['next'])) if f['deal'].get('next') else ''))
    if holding and f['deal'].get('next'):
        say(peers[-1], 'Ters giderse {0}. parça {1}$ seviyesinde. {2} hakkın {3} kullanıldı.'.format(
            f['deal']['n'] + 1, price(f['deal']['next']), f['extra'] + 1, count_of(f['deal']['n'])))

    text, tone, votes['gul'] = _news(f, want)
    say('gul', text, tone)
    text, tone, votes['ismail'] = _finance(f, want)
    say('ismail', text, tone)

    against = [NAME[k] for k in EXPERTS + ('gul', 'ismail') if k != me and votes[k] < 0]
    if holding:
        act, x = 'tut', f['deal']
        if d == -want:
            act, end = 'kapat', 'Karar: KAPATILACAK. {0} için yön {1} döndü.'.format(s, WAY[d])
        else:
            end = 'Karar: TUTULACAK. Hedef {0}$; yön {1} dönerse kapatırız.'.format(price(x['tp']), WAY[-want])
    elif f['opened']:
        act, x = 'gir', f['deal']
        end = 'Karar: GİRİLECEK. {0} {1}, {2}$. Hedef {3}$.'.format(s, SIDE[want], num(x['usd']), price(x['tp']))
        if against:
            end += ' {0} temkinli, not aldım; yön, zamanlama ve kasa uygun.'.format(join(against))
    else:
        act = 'girme'
        if f['busy'] or f['foreign']:
            end = '{0} sırasını bekliyor.'.format(s)
        elif refused(f):
            end = 'Sinyal vardı ama onay çıkmadı: {0}.'.format(f['why'])
        elif f['dir'] is None:
            end = 'Trend verisi gelince yeniden bakarız.'
        elif d == 0:
            end = _pick(f, ('Yön belli olunca yeniden bakarız.', 'Yön yoksa işlem de yok.', 'Beklemek de bir karardır.'))
        else:
            end = _pick(f, ('Yön var, doğru an gelmedi.', 'Acele yok, {0} doğru fiyatı bekliyor.'.format(NAME[me])))
        end = 'Karar: GİRİLMEYECEK. ' + end
    say('emrah', end, '!')
    votes['emrah'] = 1 if act in ('gir', 'tut') else -1
    return act, lines, votes


# ----------------------------------------------------------------------
class Council:
    """Oturumlarin ve karar defterinin kaydi. Buradaki hicbir hata cagirana ulasmaz."""

    def __init__(self, symbols, db=None, feed=None):
        self.symbols = list(symbols)
        self.db = db
        self.feed = feed
        self.sessions = {}             # sembol -> son oturum
        self.ledger = []               # yeniden eskiye: girilen, girilmeyen (sinyal vardi), ek emir, kapanan
        self.no = 0
        self.lock = threading.Lock()
        self._dirty = False
        self._err = set()
        self._safe('kayit okuma', self._load)

    def _safe(self, what, fn, *args):
        try:
            return fn(*args)
        except Exception as e:
            if what not in self._err:              # ayni hata bir kez yazilsin
                self._err.add(what)
                log.error("[MASA] {0} hatasi: {1}: {2}".format(what, type(e).__name__, e))
            return None

    def _load(self):
        data = (self.db.get_model_state(STATE_KEY) if self.db else None) or {}
        self.sessions = {k: v for k, v in (data.get('sessions') or {}).items()
                         if k in self.symbols and isinstance(v, dict) and v.get('lines')}
        self.ledger = [x for x in (data.get('ledger') or []) if isinstance(x, dict) and x.get('t')][:LEDGER_MAX]
        self.no = int(data.get('no') or 0)

    def save(self):
        if self._dirty and self.db:
            self._dirty = False
            self._safe('kayit yazma', self.db.set_model_state, STATE_KEY,
                       {'sessions': self.sessions, 'ledger': self.ledger, 'no': self.no})

    def _history(self, change_rows):
        """Gunde birkac kez degisir; bellekte tutulmaz."""
        if self.db:
            rows = self.db.get_model_state(HISTORY_KEY) or []
            change_rows(rows)
            self.db.set_model_state(HISTORY_KEY, rows[-HISTORY_MAX:])

    # ------------------------------------------------------------------
    def hold_session(self, facts):
        """Bir coinin 15 dakikalik oturumu: konusmayi yaz, sakla. facts: sozluk donduren islev."""
        self._safe('oturum', self._session, facts)

    def _session(self, facts):
        f = facts()
        f['feed'] = self.feed.snapshot() if self.feed else {}
        f['coin'], f['idx'] = base(f['sym']), self.symbols.index(f['sym'])
        f['symbols'] = self.symbols
        act, lines, votes = talk(f)
        with self.lock:
            self.sessions[f['sym']] = {'t': f['slot'], 'act': act, 'side': (1 if f['deal']['side'] == 'long' else -1)
                                       if f['deal'] else 0, 'px': f['px'], 'rsi': round(f['rsi'], 1),
                                       'votes': votes, 'lines': lines, 'closes': f['closes'][-32:]}
            self._dirty = True
        if act == 'gir':
            self._add('gir', f['sym'], f['now'], f['signal'], u=round(f['deal']['usd'], 2), p=f['deal']['entry'])
            fd = f['feed']
            row = {'t': f['now'], 's': f['coin'], 'd': f['signal'], 'p': f['deal']['entry'], 'rsi': round(f['rsi'], 1),
                   'trend': f['votes'], 'oy': votes, 'btc': fd.get('btc'), 'fng': fd.get('fng'),
                   'haber': {k: v for k, v in ((fd.get('coins') or {}).get(f['coin']) or {}).items()
                             if isinstance(v, (int, float))}}
            self._history(lambda rows: rows.append(row))
        elif refused(f):
            last = next((x for x in self.ledger if x['s'] == f['coin']), None)
            if last and last['k'] == 'girme' and last['x'] == f['why'] and f['now'] - last['t'] < 8 * M15:
                last['t'], last['c'] = f['now'], last.get('c', 1) + 1      # ayni sebep her mumda tekrarlanmasin
            else:
                self._add('girme', f['sym'], f['now'], f['signal'], p=f['px'], x=f['why'])

    def _add(self, kind, sym, now, side, **more):
        with self.lock:
            self.no += 1
            self.ledger.insert(0, dict(more, id=self.no, t=int(now), s=base(sym), d=side, k=kind))
            del self.ledger[LEDGER_MAX:]
            self._dirty = True

    def event(self, kind, sym, now, side, **more):
        """Masanin disinda olan bitenler: 'ek' emir doldu, islem 'kapandi', ilk emir 'dolmadi'."""
        self._safe('defter', lambda: self._add(kind, sym, now, side, **more))
        if kind in ('kapandi', 'dolmadi'):
            self._safe('karne', self._history, lambda rows: self._result(rows, base(sym), kind, now, more))

    @staticmethod
    def _result(rows, coin, kind, now, more):
        for r in reversed(rows):
            if r.get('s') == coin:
                if 'son' not in r:
                    r.update(son=int(now), kz=more.get('n'), emir=more.get('c'), sebep=more.get('x') or kind)
                break

    # ------------------------------------------------------------------
    def status(self):
        return self._safe('panel', self._status) or {}

    def _status(self):
        with self.lock:
            rows = [dict(self.sessions[s], s=base(s), sym=s, by=expert_of(self.symbols, s))
                    for s in self.symbols if s in self.sessions]
            ledger = [dict(x) for x in self.ledger[:20]]
        coins = {}
        for s in self.symbols:
            coins.setdefault(expert_of(self.symbols, s), []).append(base(s))
        return {'agents': [{'id': i, 'name': n, 'role': r, 'coins': coins.get(i, [])} for i, n, r in AGENTS],
                'sessions': rows, 'ledger': ledger, 'feed': self.feed.panel() if self.feed else {}}
