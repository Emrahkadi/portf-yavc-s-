"""Haber/forum toplayicisi: ayiklama, ton, sayim, bozuk kaynak, kayit. Internete cikmaz."""
import json
import os
import sys
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import run_bot  # noqa: E402
from bot import market_feed as M  # noqa: E402
from bot.market_feed import MarketFeed, coins_in, parse_feed, tone  # noqa: E402
from test_dca_mode import DB, H4, T0, UP4  # noqa: E402

NOW = T0 + 3600000
SYMS = ['{0}/USDT:USDT'.format(c) for c in ('SOL', 'ADA')]


def when(hours, iso=False):
    t = datetime.fromtimestamp(NOW / 1000 - hours * 3600, timezone.utc)
    return t.strftime('%Y-%m-%dT%H:%M:%S.123Z' if iso else '%a, %d %b %Y %H:%M:%S +0000')


def rss(*items):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel><title>x</title>' + ''.join(
        '<item><title><![CDATA[{0}]]></title><link>{1}</link><pubDate>{2}</pubDate></item>'.format(t, u, when(h))
        for t, h, u in items) + '</channel></rss>').encode('utf-8')


class Web:
    """Sahte internet: adresin icindeki parcaya gore yanit."""

    def __init__(self):
        self.asked, self.down = [], ()
        self.pages = {
            'tr.cointelegraph': rss(('Solana ağı yükseliyor', 2, 'https://a.b/1'), ('SOL ve ADA için rekor', 1, 'http://guvensiz'),
                                    ('Eski haber SOL', 30, 'https://a.b/2')),
            'decrypt': rss(('Solana hacked, funds stolen', 3, 'https://a.b/3'), ('Cardano &amp; friends', 5, 'https://a.b/4'),
                           ('Bitcoin crash fears', 4, 'https://a.b/5')),
            'theblock': rss(('Solana  hacked, funds stolen!', 3.5, 'https://a.b/6')),
            'q=solana': {'posts': [self.post('a', 'Solana rally, bullish'), self.post('a', 'SOL to surge again'),
                                   self.post('b', 'SOL crash incoming'), self.post('c', 'Solana is a chain'),
                                   self.post('d', 'sol dayı yükseldi'), self.post('e', 'SOL dump', 40)]},
            'q=cardano': {'posts': []},
            'q=bitcoin': {'posts': [self.post('f', 'Bitcoin rally, bullish'), self.post('g', 'BTC is money')]},
            'delvingbitcoin': {'topic_list': {'topics': [{'id': 4, 'title': 'Cluster mempool', 'last_posted_at': when(10, True)}]}},
            'forum.solana': {'topic_list': {'topics': [
                {'id': 7, 'title': 'Old', 'last_posted_at': when(50, True)},
                {'id': 9, 'title': 'New &amp; hot', 'last_posted_at': when(6, True)}]}},
            'forum.cardano': {'topic_list': {'topics': [{'id': 1, 'title': 'Stale', 'last_posted_at': when(200, True)}]}},
            'globalLongShort': [{'longAccount': '0.7351'}],
            'fng': {'data': [{'value': '15'}]},
            'klines': [[T0 - (500 - i) * H4, c, c, c, c, 1] for i, c in enumerate(UP4)] + [[T0, 1, 1, 1, 1, 1]]}

    @staticmethod
    def post(who, text, hours=1):
        return {'author': {'did': who}, 'record': {'text': text}, 'indexedAt': when(hours, True)}

    def __call__(self, url):
        self.asked.append(url)
        for key, page in self.pages.items():
            if key in url:
                if key in self.down or 'hepsi' in self.down:
                    break
                return page if isinstance(page, bytes) else json.dumps(page).encode()
        raise IOError('ulasilamadi')


class TestParts(unittest.TestCase):

    def test_tone(self):
        for title, want in (('Bitcoin surges to a record', 1), ('BTC yükselişe geçti', 1), ('Exchange hacked, coins stolen', -1),
                            ("Bitcoin'de sert düşüş", -1), ('Weekly market review', 0), ('Rally fades into selloff', 0)):
            self.assertEqual(tone(title), want, title)

    def test_tickers_are_not_turkish_words(self):
        self.assertEqual(coins_in('Ada sahilinde sol kolunu tuttu', ['SOL', 'ADA']), [])
        self.assertEqual(coins_in('SOL ve ADA; solana, Cardano', ['SOL', 'ADA', 'XRP']), ['SOL', 'ADA'])

    def test_rss(self):
        rows = parse_feed(rss(('  A &amp; B\n c ', 1, 'https://x.y/z'), ('D', 1, 'javascript:alert(1)')), 'K')
        self.assertEqual([(r['t'], r['u']) for r in rows], [('A & B c', 'https://x.y/z'), ('D', '')])
        self.assertEqual(rows[0]['ts'], NOW - 3600000)
        no_date = rss(('E', 1, 'https://x.y')).replace(b'pubDate', b'tarih')
        self.assertEqual(parse_feed(no_date, 'K'), [])

    def test_dangerous_xml_is_refused(self):
        bomb = b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY b "bbbb">]><rss><channel><item><title>&b;</title></item></channel></rss>'
        with self.assertRaises(ValueError):
            parse_feed(bomb, 'K')
        with self.assertRaises(Exception):
            parse_feed(b'<html>bakim</html', 'K')

    def test_slow_or_huge_answers_are_dropped(self):
        r = MagicMock()
        r.__enter__.return_value = r
        r.iter_content.return_value = iter([b'x' * (M.MAX_BYTES + 1)])
        with patch('requests.get', return_value=r) as get, self.assertRaises(ValueError):
            MarketFeed._http('https://a.b')
        self.assertEqual(get.call_args[1]['timeout'], (5, 10))


class TestRound(unittest.TestCase):

    def setUp(self):
        p = patch('bot.market_feed.log')
        p.start()
        self.addCleanup(p.stop)
        self.web, self.db = Web(), DB()
        self.feed = MarketFeed(SYMS, db=self.db, get=self.web, pause=0)

    def test_counts(self):
        d = self.feed.refresh(NOW)
        sol, ada = d['coins']['SOL'], d['coins']['ADA']
        self.assertEqual((sol['news'], sol['pos'], sol['neg']), (3, 2, 1))              # ayni baslik bir kez, eski haber yok
        self.assertEqual((sol['top']['t'], sol['alert']['t']), ('Solana ağı yükseliyor', 'Solana hacked, funds stolen'))
        self.assertEqual((sol['bull'], sol['bear']), (1, 1))                            # hesap basina bir ses
        self.assertEqual(sol['topic'], {'t': 'New & hot', 's': 'Solana Forum', 'u': 'https://forum.solana.com/t/9',
                                        'ts': NOW - 6 * 3600000})
        self.assertEqual((ada['news'], ada['top']['t'], ada['alert'], ada['topic']), (2, 'Cardano & friends', None, None))
        self.assertEqual((sol['long_pct'], d['fng'], d['btc'], d['eth']), (73.5, 15, 5, 5))
        # SOL, ADA + izlenen BTC, ETH: 4 sosyal arama, 4 forum (ETH'nin ikisi de bu sahte internette yok)
        self.assertEqual((d['ok'], d['all']), (3 + 3 + 3 + 1, len(M.FEEDS) + 4 + 4 + 1))
        self.assertEqual(list(d['coins']), ['BTC', 'ETH', 'SOL', 'ADA'])
        btc, eth = d['coins']['BTC'], d['coins']['ETH']
        self.assertEqual((btc['news'], btc['neg'], btc['top']['t'], btc['bull'], btc['bear']), (1, 1, 'Bitcoin crash fears', 1, 0))
        self.assertEqual((btc['topic']['s'], btc['topic']['u']), ('Delving Bitcoin', 'https://delvingbitcoin.org/t/4'))
        self.assertEqual((eth['news'], 'bull' in eth, eth.get('topic'), eth['long_pct']), (0, False, None, 73.5))
        self.assertEqual([h['t'] for h in d['heads']][:2], ['SOL ve ADA için rekor', 'Solana ağı yükseliyor'])
        self.assertEqual(d['heads'][0]['u'], '')                                        # http baglantisi verilmez
        self.assertLess(len(json.dumps(self.feed.panel())), 9000)

    def test_trend_is_read_once_per_four_hours(self):
        self.feed.refresh(NOW)
        self.feed.refresh(NOW + 600000)
        self.assertEqual(sum('klines' in u for u in self.web.asked), 2)
        self.feed.refresh(NOW + H4)
        self.assertEqual(sum('klines' in u for u in self.web.asked), 4)

    def test_dead_sources_keep_the_last_values(self):
        first = self.feed.refresh(NOW)
        copy = json.dumps(first)
        self.web.down = ('hepsi',)
        d = self.feed.refresh(NOW + 600000)
        self.assertEqual(json.dumps(first), copy)                                       # verilen sozluk yerinde degismez
        self.assertEqual((d['ok'], d['fng'], d['btc']), (0, 15, 5))
        self.assertEqual((d['coins']['SOL']['news'], d['coins']['SOL']['bull']), (3, 1))
        d = self.feed.refresh(NOW + 26 * 3600000)
        self.assertEqual((d['coins']['SOL']['news'], 'bull' in d['coins']['SOL'], d['heads']), (0, False, []))

    def test_nothing_reachable_from_the_start(self):
        self.web.down = ('hepsi',)
        d = self.feed.refresh(NOW)
        self.assertEqual((d['ok'], d['fng'], d['btc'], d['heads'], d['alert']), (0, None, None, [], None))

    def test_strange_answers_do_not_stop_the_round(self):
        for bad in ({}, [], {'posts': [{}]}, {'topic_list': {'topics': []}}, {'data': []}, None, {'topic_list': {'topics': [{'id': 'x'}]}}):
            for key in ('q=solana', 'forum.solana', 'globalLongShort', 'fng', 'klines'):
                self.web.pages[key] = bad
            self.assertEqual(self.feed.refresh(NOW)['coins']['ADA']['news'], 2, bad)

    def test_last_round_survives_restart(self):
        self.feed.refresh(NOW)
        new = MarketFeed(SYMS, db=self.db, get=self.web)
        self.assertEqual(new.snapshot(), self.feed.snapshot())
        self.db.set_model_state(M.STATE_KEY, 'bozuk')
        self.assertEqual(MarketFeed(SYMS, db=self.db).panel(), {})

    def test_one_thread_that_outlives_errors(self):
        self.feed.refresh = MagicMock(side_effect=[RuntimeError('x'), None, SystemExit])
        with patch('bot.market_feed.time.sleep'), patch('bot.market_feed.threading.Thread') as T:
            self.feed.start()
            self.feed.start()
            self.assertEqual((T.call_count, T.call_args[1]['daemon']), (1, True))
            with self.assertRaises(SystemExit):
                T.call_args[1]['target']()
        self.assertEqual(self.feed.refresh.call_count, 3)


class TestSwitch(unittest.TestCase):

    def setUp(self):
        p = patch('run_bot.log')
        p.start()
        self.addCleanup(p.stop)
        self.bot = run_bot.TradingBot.__new__(run_bot.TradingBot)
        self.bot.db = DB()

    def test_off_in_tests(self):
        self.assertIsNone(self.bot._get_feed())

    def test_started_once_and_optional(self):
        with patch.object(run_bot.Config, 'COUNCIL_FEED_ENABLED', True), patch('run_bot.MarketFeed') as F:
            F.side_effect = RuntimeError('baslamadi')
            self.assertIsNone(self.bot._get_feed())
            F.side_effect = None
            feed = self.bot._get_feed()
            self.assertIs(self.bot._get_feed(), feed)
            feed.start.assert_called_once_with()
            self.assertEqual(F.call_count, 2)


if __name__ == '__main__':
    unittest.main()
