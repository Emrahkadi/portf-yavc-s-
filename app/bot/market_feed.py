"""
Yuvarlak masanin gozu kulagi: haberler, forum havasi ve piyasanin gidisi.

Ayri bir is parcaciginda calisir; alim satim dongusunu bekletmez, emir vermez, karar
degistirmez. Bir kaynak okunamazsa o kaynak atlanir ve son bilinen deger kullanilir.
Hepsi herkese acik, anahtarsiz kaynaklardir:

  Haber  : kripto sitelerinin RSS akislari (Turkce + Ingilizce)
  Forum  : Bluesky iletileri (hesap basina bir ses) ve coinlerin topluluk forumlari
           (BTC: Delving Bitcoin, ETH: Ethereum Magicians, SOL, BNB, ADA: resmi forumlar)

BTC ve ETH, bot onlarla islem yapmasa da izlenir: masadaki BTC ve ETH uzmanlarinin
(Zubeyde, Sude) raporu bunlardan cikar.
  Piyasa : Binance (BTC/ETH 4 saatlik mumlari, long/short hesap orani),
           korku-acgozluluk endeksi (alternative.me)

Ton kelimelerden cikarilir (yapay zeka modeli degildir): yaklasik bir olcudur.
Disaridan gelen metin yalniz GOSTERILIR; icindeki hicbir sey komut sayilmaz. Sosyal
iletilerin metni gosterilmez (reklam ve dolandiricilik cok), yalniz sayilir.
"""
import calendar
import html
import json
import re
import threading
import time
from email.utils import parsedate_tz, mktime_tz
from xml.etree import ElementTree

from bot.dca_mode import H4, TREND_BARS, trend_votes
from bot.logger import log

STATE_KEY = 'dca_council_feed'
FEEDS = (('Cointelegraph', 'https://cointelegraph.com/rss'),
         ('Cointelegraph TR', 'https://tr.cointelegraph.com/rss'),
         ('Decrypt', 'https://decrypt.co/feed'),
         ('The Block', 'https://www.theblock.co/rss.xml'),
         ('U.Today', 'https://u.today/rss'),
         ('CryptoSlate', 'https://cryptoslate.com/feed/'),
         ('BeInCrypto', 'https://beincrypto.com/feed/'),
         ('BeInCrypto TR', 'https://tr.beincrypto.com/feed/'),
         ('Coin-Turk', 'https://coin-turk.com/feed'),
         ('Bitcoin Sistemi', 'https://www.bitcoinsistemi.com/feed/'))
SOCIAL = 'https://api.bsky.app/xrpc/app.bsky.feed.searchPosts?q={0}&sort=latest&limit=100'
WORD = {'BTC': 'bitcoin', 'ETH': 'ethereum', 'SOL': 'solana', 'DOGE': 'dogecoin', 'ADA': 'cardano', 'LINK': 'chainlink',
        'LTC': 'litecoin', 'DOT': 'polkadot'}         # sosyal aramada kisaltma yerine gecer
BOARDS = {'SOL': ('Solana Forum', 'https://forum.solana.com'), 'BNB': ('BNB Chain Forum', 'https://forum.bnbchain.org'),
          'ADA': ('Cardano Forum', 'https://forum.cardano.org'),
          'ETH': ('Ethereum Magicians', 'https://ethereum-magicians.org'),
          'BTC': ('Delving Bitcoin', 'https://delvingbitcoin.org')}
WATCH = ('BTC', 'ETH')                 # uzmanlarin kendi coinleri: islem listesinde olmasalar da izlenir
FNG = 'https://api.alternative.me/fng/?limit=1'
FAPI = 'https://fapi.binance.com'
HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; NewsReader/1.0)'}
TURKISH = ('Cointelegraph TR', 'BeInCrypto TR', 'Coin-Turk', 'Bitcoin Sistemi')
MAX_BYTES = 2 * 1024 * 1024
DAY = 24 * 3600 * 1000

# Kisaltmalar BUYUK harfle aranir: "sol" ve "ada" Turkcede baska anlama gelir
COINS = {'BTC': r'\bBTC\b|(?i:\bbitcoin)', 'ETH': r'\bETH\b|(?i:\bethereum\b)', 'SOL': r'\bSOL\b|(?i:\bsolana\b)',
         'BNB': r'\bBNB\b', 'XRP': r'\bXRP\b|\bRipple\b', 'DOGE': r'\bDOGE\b|(?i:\bdogecoin\b)',
         'ADA': r'\bADA\b|(?i:\bcardano\b)', 'AVAX': r'\bAVAX\b|\bAvalanche\b', 'LINK': r'\bLINK\b|\bChainlink\b',
         'LTC': r'\bLTC\b|(?i:\blitecoin\b)', 'DOT': r'\bDOT\b|\bPolkadot\b'}
GOOD = re.compile(
    r"\b(surg|soar|rall(y|ies)|jump|gain|ris(e|es|ing)\b|climb|record|all-time high|bullish|approv|inflow|adopt|partner|"
    r"upgrad|integrat|break(s|ing)? out|breakout|recover|rebound|accumulat|boost|outperform|win(s|ning)?\b)|"
    r"yüksel|rekor|onay|artış|arttı|artıyor|ralli|ortaklık|toparlan|olumlu|boğa|güncelleme|zirve|giriş(i|ler)? (rekor|sürüyor)",
    re.I)
BAD = re.compile(
    r"\b(crash|plung|tumbl|drop|fall(s|ing)?\b|slump|sink|dump|sell-?off|liquidat|hack|exploit|scam|fraud|lawsuit|sue[sd]?\b|"
    r"ban(s|ned)?\b|probe|charged?\b|bearish|outflow|outage|halt|delist|bankrupt|fear|warn|stolen|steal|slid|slip|loss|"
    r"weak|bottom may not)|"
    r"düşüş|düştü|düşüyor|geriledi|çöküş|çakıl|saldırı|dava\b|yasak|dolandır|iflas|satış baskısı|uyarı|kayıp|kaybetti|"
    r"çalın|hacklen|olumsuz|tasfiye", re.I)
ALERT = re.compile(
    r"\b(hacked|exploited|delist(ed|ing|s)?|outage|halts?\b|halted|bankruptcy|insolven|rug ?pull|stolen)|"
    r"hacklen|çalındı|iflas|saldırı|listeden çıkar|ağ(ı)? durdu", re.I)


def tone(title):
    """+1 olumlu, -1 olumsuz, 0 notr."""
    g, b = len(GOOD.findall(title)), len(BAD.findall(title))
    return (g > b) - (b > g)


def coins_in(title, coins):
    return [c for c in coins if re.search(COINS.get(c, r'\b{0}\b'.format(re.escape(c))), title)]


def _stamp(text):
    """RSS ya da ISO tarihini ms'ye cevir; okunamazsa None."""
    t = parsedate_tz(text or '')
    if t:
        return mktime_tz(t) * 1000
    m = re.match(r'(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)', text or '')
    return calendar.timegm(tuple(int(x) for x in m.groups()) + (0,)) * 1000 if m else None


def parse_feed(raw, source):
    """RSS metninden [{'t': baslik, 's': kaynak, 'u': adres, 'ts': ms}]."""
    if b'<!ENTITY' in raw or len(raw) > MAX_BYTES:
        raise ValueError('beklenmeyen icerik')
    out = []
    for item in ElementTree.fromstring(raw.strip()).iter('item'):
        title = ' '.join(html.unescape(item.findtext('title') or '').split())[:200]
        ts, link = _stamp((item.findtext('pubDate') or '').strip()), (item.findtext('link') or '').strip()
        if title and ts:
            out.append({'t': title, 's': source, 'u': link if link.startswith('https://') else '', 'ts': ts})
    return out


class MarketFeed:

    def __init__(self, symbols, db=None, get=None, every=600, pause=1.0):
        self.coins = list(dict.fromkeys(list(WATCH) + [str(s).split('/')[0] for s in symbols]))
        self.db = db
        self.every = every
        self.pause = pause                     # sosyal istekler arasi (sn): kaynagi yormamak icin
        self._get = get or self._http
        self._data = {}
        self._news = {}                        # kaynak -> son okunan basliklar
        self._err = set()
        self._thread = None
        try:
            old = db.get_model_state(STATE_KEY) if db else None
            if isinstance(old, dict) and old.get('ts'):
                self._data = old
        except Exception as e:
            log.warning("[HABER] Kayit okunamadi: {0}".format(e))

    # ------------------------------------------------------------------
    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name='haber')
            self._thread.start()

    def _loop(self):
        time.sleep(5)
        while True:
            try:
                self.refresh()
            except Exception as e:
                self._warn('tur', e)
            time.sleep(self.every)

    def snapshot(self):
        """Son toplanan bilgiler. Sozluk yerinde degismez, her turda yenisi konur."""
        return self._data

    def panel(self):
        d = self._data
        return {k: d.get(k) for k in ('ts', 'ok', 'all', 'fng', 'btc', 'eth', 'heads', 'alert', 'coins')} if d else {}

    # ------------------------------------------------------------------
    @staticmethod
    def _http(url):
        """Yaniti bayt olarak dondurur; boyut ve sure sinirli (yavas bir site turu kilitlemesin)."""
        import requests
        end, body = time.time() + 20, b''
        with requests.get(url, headers=HEADERS, timeout=(5, 10), stream=True) as r:
            r.raise_for_status()
            for part in r.iter_content(65536):
                body += part
                if len(body) > MAX_BYTES or time.time() > end:
                    raise ValueError('yanit cok buyuk ya da yavas')
        return body

    def _json(self, url):
        return json.loads(self._get(url).decode('utf-8'))

    def _warn(self, name, e):
        if name not in self._err:              # ayni kaynak surec basina bir kez yazilsin
            self._err.add(name)
            log.info("[HABER] {0} okunamadi: {1}".format(name, str(e)[:120]))

    def _try(self, name, fn, *args):
        try:
            return fn(*args)
        except Exception as e:
            self._warn(name, e)
            return None

    def refresh(self, now_ms=None):
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        old, ok, total = self._data, 0, 0
        for source, url in FEEDS:
            total += 1
            rows = self._try(source, lambda: parse_feed(self._get(url), source))
            if rows is not None:
                self._news[source] = rows
                ok += 1
        coins = {c: dict((old.get('coins') or {}).get(c) or {}) for c in self.coins}
        heads, alert = self._count_news(coins, now)
        for i, c in enumerate(self.coins):
            total += 1
            if i:
                time.sleep(self.pause)
            r = self._try('Bluesky ' + c, self._social, c, now)
            if r:
                coins[c].update(r)
                ok += 1
            elif now - coins[c].get('forum_ts', 0) > DAY:
                for k in ('bull', 'bear', 'forum_ts'):
                    coins[c].pop(k, None)
            if c in BOARDS:
                total += 1
                r = self._try(BOARDS[c][0], self._board, c, now)
                if r is not None:
                    coins[c]['topic'] = r or None
                    ok += 1
            r = self._try('Binance oran ' + c, self._long_pct, c)
            if r:
                coins[c]['long_pct'] = r
        new = {'ts': now, 'heads': heads, 'alert': alert, 'coins': coins, 'fng': old.get('fng'), 'btc': old.get('btc'),
               'eth': old.get('eth'), 'slot': old.get('slot', 0)}
        fng = self._try('Korku endeksi', lambda: int(self._json(FNG)['data'][0]['value']))
        total, ok = total + 1, ok + (fng is not None)
        new['fng'] = fng if fng is not None else old.get('fng')
        slot = now - now % H4
        if new['slot'] < slot or new['btc'] is None:
            btc, eth = (self._try(c + ' mumlari', self._trend, c, now) for c in ('BTC', 'ETH'))
            if btc is not None and eth is not None:
                new.update(btc=btc, eth=eth, slot=slot)
        new.update(ok=ok, all=total)
        self._data = new
        if self.db:
            self.db.set_model_state(STATE_KEY, new)
        log.info("[HABER] {0}/{1} kaynak okundu".format(ok, total))
        return new

    # ------------------------------------------------------------------
    def _count_news(self, coins, now):
        """Coin basina son 24 saatin sayimi. Donen: (genel gundemin son basliklari, piyasa geneli uyari)."""
        rows, seen = [], set()
        for x in sorted((x for r in self._news.values() for x in r), key=lambda x: -x['ts']):
            key = re.sub(r'\W+', '', x['t'].lower())[:60]
            if key not in seen and -3600000 < now - x['ts'] <= DAY:
                seen.add(key)
                rows.append(dict(x, m=tone(x['t']), c=coins_in(x['t'], self.coins)))
        if not rows and not self._news:
            return self._data.get('heads') or [], self._data.get('alert')     # hicbir kaynak okunamadi
        turkish_first = sorted(rows, key=lambda x: x['s'] not in TURKISH)     # panelin dili Turkce
        for c, d in coins.items():
            own = [x for x in turkish_first if c in x['c']]
            # Tek coini anlatan baslik, liste haberinden once gelir
            top = sorted(own, key=lambda x: len(x['c']))[:1]
            alert = [x for x in own if len(x['c']) == 1 and ALERT.search(x['t'])][:1]
            d.update(news=len(own), pos=sum(x['m'] > 0 for x in own), neg=sum(x['m'] < 0 for x in own),
                     top=top[0] if top else None, alert=alert[0] if alert else None)
        general = [x for x in turkish_first if ALERT.search(x['t'])][:1]
        fresh = [x for x in turkish_first if x['s'] in TURKISH][:8]
        rest = [x for x in rows if x not in fresh]
        return sorted(fresh + rest[:14 - len(fresh)], key=lambda x: -x['ts']), general[0] if general else None

    def _social(self, coin, now):
        """Son 24 saatte coinden olumlu / olumsuz soz eden hesap sayisi (bir hesap = bir ses)."""
        who = {}
        for p in self._json(SOCIAL.format(WORD.get(coin, coin.lower())))['posts']:
            text, ts = str((p.get('record') or {}).get('text') or ''), _stamp(p.get('indexedAt'))
            if ts is not None and now - ts <= DAY and coins_in(text, [coin]):
                key = (p.get('author') or {}).get('did')
                who[key] = who.get(key, 0) + tone(text)
        return {'bull': sum(v > 0 for v in who.values()), 'bear': sum(v < 0 for v in who.values()), 'forum_ts': now}

    def _board(self, coin, now):
        """Coinin resmi forumunda son 3 gunun en yeni konusu; yoksa {}."""
        name, home = BOARDS[coin]
        rows = [(_stamp(t.get('last_posted_at')) or 0, t) for t in self._json(home + '/latest.json')['topic_list']['topics']]
        ts, t = max(rows, key=lambda r: r[0])
        title = ' '.join(html.unescape(str(t.get('title') or '')).split())[:200]
        if now - ts > 3 * DAY or not title:
            return {}
        return {'t': title, 's': name, 'u': '{0}/t/{1}'.format(home, int(t['id'])), 'ts': ts}

    def _long_pct(self, coin):
        rows = self._json('{0}/futures/data/globalLongShortAccountRatio?symbol={1}USDT&period=15m&limit=1'.format(
            FAPI, coin))
        return round(float(rows[-1]['longAccount']) * 100, 1)

    def _trend(self, coin, now):
        rows = self._json('{0}/fapi/v1/klines?symbol={1}USDT&interval=4h&limit={2}'.format(FAPI, coin, TREND_BARS))
        return trend_votes([r for r in rows if int(r[0]) + H4 <= now])
