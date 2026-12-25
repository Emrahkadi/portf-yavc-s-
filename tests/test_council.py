"""Yuvarlak masa: karar kurali, konusma metni, kayitlar ve 'masadaki hata emirleri etkilemez' guvencesi."""
import copy
import itertools
import json
import os
import random
import re
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bot import council as C  # noqa: E402
from bot.council import Council, decide, expert_of, talk  # noqa: E402
from bot.dca_mode import DcaBot  # noqa: E402
from test_dca_mode import DB, DIP15, DOGE, DOWN4, FLAT15, M15, RISE15, SOL, T0, UP4, XRP, Borsa  # noqa: E402

SIX = ['{0}/USDT:USDT'.format(c) for c in ('SOL', 'BNB', 'XRP', 'DOGE', 'ADA', 'AVAX')]
NOW = T0 + 5000
HEAD = {'t': 'Kripto piyasasında yeni gün', 's': 'Kaynak', 'u': 'https://a.b/c', 'ts': NOW, 'm': 0, 'c': []}
BAD = dict(HEAD, t='Borsa hacklendi', m=-1)


def feed(**coin):
    row = dict({'news': 3, 'pos': 2, 'neg': 1, 'bull': 9, 'bear': 2, 'forum_ts': NOW, 'long_pct': 71.5, 'top': HEAD,
                'alert': None, 'topic': HEAD}, **coin)
    return {'ts': NOW, 'ok': 20, 'all': 20, 'fng': 15, 'btc': -3, 'eth': 2, 'heads': [HEAD, BAD], 'alert': BAD,
            'coins': {s.split('/')[0]: row for s in SIX}}


FEEDS = {'yok': {}, 'dolu': feed(), 'bos coin': dict(feed(), coins={}), 'olumsuz': feed(pos=0, neg=4, bull=1, bear=9),
         'uyari': feed(alert=BAD), 'haber yok': feed(news=0, top=None, topic=None, bull=0, bear=0),
         'baslik yok': dict(feed(news=0, top=None, topic=None), heads=[], alert=None),
         'eski': dict(feed(), ts=NOW - 4 * 3600000), 'eksik': {'ts': NOW, 'btc': None, 'fng': None}}


class Feed:
    def __init__(self, data):
        self.data = data

    def snapshot(self):
        return self.data

    panel = snapshot


def facts(sym=SIX[0], direction=1, rsi=50.0, deal=None, opened=False, why=None, slot=0, news=None, **more):
    d = None
    if deal:
        d = {'side': deal, 'entry': 100.0, 'usd': 5.05, 'n': 1 if opened else 3, 'next': 96.0, 'tp': 102.0, 'pct': -1.25}
    f = {'sym': sym, 'slot': slot * M15, 'now': NOW, 'px': 98.75, 'closes': [100.0, 98.75], 'c24': -3.4, 'rsi': rsi,
         'low': 35.0, 'high': 65.0, 'signal': 1 if rsi < 35 else -1 if rsi > 65 else 0,
         'votes': None if direction is None else 3 * direction, 'dir': direction, 'busy': False, 'foreign': False,
         'dirs': dict(zip(SIX, (direction, 1, -1, 0, None, 1))), 'deal': d, 'opened': opened, 'why': why,
         'blocked': False, 'equity': 91.0, 'total': 40.0, 'cap': 91.0, 'step': 4.0, 'extra': 5,
         'feed': news or {}, 'coin': sym.split('/')[0], 'idx': SIX.index(sym), 'symbols': SIX}
    f.update(more)
    return f


class TestDecide(unittest.TestCase):

    @staticmethod
    def old_rule(rsi, direction, taken, fresh, block):
        """Masadan onceki _entries govdesi (6a8060d), birebir."""
        sig = 1 if rsi < 35 else (-1 if rsi > 65 else 0)
        if sig == 0 or sig != direction or taken:
            return 0, None
        if not fresh:
            return 0, 'Trend verisi güncel değil'
        if block:
            return 0, block
        return sig, None

    def test_same_as_the_tested_rule(self):
        rng = random.Random(4)
        seen = set()
        for _ in range(20000):
            rsi = rng.choice([rng.uniform(0, 100), 35.0, 65.0, 34.999, 65.001])
            case = (rsi, rng.choice([None, -1, 0, 1]), rng.random() < .3, rng.random() < .8,
                    rng.choice([None, None, 'Bakiye 15$ altında']))
            got = decide(case[0], case[1], 35.0, 65.0, taken=case[2], fresh=case[3], block=case[4])
            self.assertEqual(got, self.old_rule(*case), case)
            seen.add(got)
        self.assertEqual(len(seen), 5)

    def test_specialists_share_the_list(self):
        self.assertEqual([expert_of(SIX, s) for s in SIX], ['tugra', 'zubeyde', 'sude', 'zubeyde', 'sude', 'tugra'])
        self.assertEqual([expert_of(SIX[:3], s) for s in SIX[:3]], ['tugra', 'zubeyde', 'sude'])
        three = ['BTC/USDT:USDT', 'ETH/USDT:USDT', 'SOL/USDT:USDT']
        self.assertEqual([expert_of(three, s) for s in three], ['zubeyde', 'sude', 'tugra'])
        self.assertEqual([expert_of(three[::-1], s) for s in three[::-1]], ['tugra', 'sude', 'zubeyde'])
        self.assertEqual(expert_of(three + ['BNB/USDT:USDT'], 'BNB/USDT:USDT'), 'zubeyde')
        for n in range(1, 13):
            syms = ['C{0}/USDT:USDT'.format(i) for i in range(n)]
            who = [expert_of(syms, s) for s in syms]
            self.assertEqual(who, [C.EXPERTS[i % 3] for i in range(n)])
            for extra in (['SOL/USDT:USDT'], three):
                load = [(expert_of(syms + extra, s)) for s in syms + extra]
                self.assertLessEqual(max(load.count(e) for e in C.EXPERTS) - min(load.count(e) for e in C.EXPERTS), 1)


class TestText(unittest.TestCase):

    def test_numbers(self):
        self.assertEqual([C.num(1234.5), C.num(-0.5, 1, True), C.num(35, 0)], ['1.234,50', '−0,5', '35'])
        self.assertEqual([C.price(v) for v in (187.234, 0.081712, 50123.4, 99.9996, 0.00001234, 0)],
                         ['187,23', '0,081712', '50.123', '100', '0,00001234', '0'])
        self.assertEqual([C.score(v) for v in (3, -2, 0)], ['+3', '−2', '0'])

    def test_turkish_suffixes(self):
        self.assertEqual([C.at(c) for c in ('SOL', 'BNB', 'AVAX', 'ZZZ')], ["SOL'da", "BNB'de", "AVAX'ta", 'ZZZ tarafında'])
        self.assertEqual([C.too(['BNB']), C.too(['XRP', 'ADA']), C.too(['A', 'B', 'SOL'])],
                         ['BNB de', 'XRP ve ADA da', 'A, B ve SOL da'])
        self.assertEqual([C.count_of(n) for n in range(1, 7)], ["1'i", "2'si", "3'ü", "4'ü", "5'i", "6'sı"])

    def test_cut_never_breaks_a_word(self):
        self.assertEqual(C.cut('kısa  metin'), 'kısa metin')
        out = C.cut('uzun kelimeler ' * 20, 50)
        self.assertLessEqual(len(out), 50)
        self.assertTrue(out.endswith(('uzun…', 'kelimeler…')))


class TestTalk(unittest.TestCase):
    BROKEN = re.compile(r'None|\bnan\b|\binf\b|[{}]|  | \.| ,|\.\.')

    def check(self, f):
        act, lines, votes = talk(f)
        self.assertIn(act, ('gir', 'girme', 'tut', 'kapat'))
        self.assertTrue(5 <= len(lines) <= 9, lines)
        self.assertEqual((lines[0][0], lines[-1][0], lines[-1][2]), ('emrah', 'emrah', '!'))
        self.assertTrue(lines[-1][1].startswith('Karar: '))
        self.assertEqual(set(votes), set(C.NAME))
        self.assertTrue(set(votes.values()) <= {-1, 0, 1})
        for who, text, tone in lines:
            self.assertIn(who, C.NAME)
            self.assertIn(tone, ('', '+', '-', '!'))
            self.assertTrue(10 < len(text) <= 260, text)
            self.assertIsNone(self.BROKEN.search(text), text)
        return act, lines, votes

    def test_every_situation_reads_well(self):
        whys = ('Toplam pozisyon bakiyeye ulaştı', 'Trend verisi güncel değil', 'Bakiye 15$ altında',
                'Kayıt yazılamadı, işlem açılmadı', 'Emir gönderilemedi')
        n = 0
        for (key, fd), d, rsi, slot, sym in itertools.product(
                FEEDS.items(), (None, -1, 0, 1), (12.0, 50.0, 88.0), range(5), (SIX[0], SIX[3], SIX[5])):
            for state in ({}, {'deal': 'long'}, {'deal': 'short'}, {'busy': True}, {'foreign': True}, {'blocked': True}):
                act, lines, _ = self.check(facts(sym, d, rsi, slot=slot, news=fd, **state))
                side = {'long': 1, 'short': -1}.get(state.get('deal'))
                self.assertEqual(act, 'girme' if not side else 'kapat' if d == -side else 'tut')
                n += 1
            if d and (rsi < 35 and d > 0 or rsi > 65 and d < 0):
                act, lines, votes = self.check(facts(sym, d, rsi, 'long' if d > 0 else 'short', True, slot=slot, news=fd))
                self.assertEqual((act, votes['emrah'], votes[expert_of(SIX, sym)]), ('gir', 1, 1))
                self.assertIn('GİRİLECEK. {0} {1}'.format(sym.split('/')[0], C.SIDE[d]), lines[-1][1])
                for why in whys:
                    act, lines, _ = self.check(facts(sym, d, rsi, slot=slot, news=fd, why=why))
                    self.assertEqual(act, 'girme')
                    self.assertIn(why, lines[-1][1])
        self.assertGreater(n, 5000)

    def test_talk_only_reads(self):
        for fd in FEEDS.values():
            f = facts(rsi=20.0, deal='long', opened=True, news=fd)
            before = copy.deepcopy(f)
            talk(f)
            self.assertEqual(f, before)

    def test_advisers_cannot_change_the_decision(self):
        for d, rsi, state in ((1, 20.0, {'deal': 'long', 'opened': True}), (1, 50.0, {}), (-1, 50.0, {'deal': 'short'})):
            acts = {talk(facts(direction=d, rsi=rsi, news=fd, **state))[0] for fd in FEEDS.values()}
            self.assertEqual(len(acts), 1)

    def test_objections_are_written_down(self):
        act, lines, votes = talk(facts(rsi=20.0, deal='long', opened=True, news=FEEDS['uyari']))
        self.assertEqual((act, votes['gul'], votes['ismail']), ('gir', -1, -1))       # riskli haber, BTC asagi
        self.assertRegex(lines[-1][1], r'(Zübeyde, |Sude, )?Gül ve İsmail temkinli')

    def test_an_opinion_comes_with_its_reason(self):
        for name, want in (('dolu', 1), ('olumsuz', -1)):
            for slot in range(4):
                lines, votes = talk(facts(rsi=50.0, slot=slot, news=FEEDS[name]))[1:]
                gul, ismail = [next(x for x in lines if x[0] == k) for k in ('gul', 'ismail')]
                self.assertEqual((votes['gul'], gul[2]), (want, '+' if want > 0 else '-'))
                self.assertIn('Hava olumlu, LONG için destek' if want > 0 else 'Hava olumsuz, LONG için ters', gul[1])
                self.assertEqual((votes['ismail'], ismail[2]), (-1, '-'))             # BTC asagi, coin yukari
                self.assertIn('BTC aşağı (puan −3): LONG için rüzgâr karşıdan', ismail[1])

    def test_objection_gets_an_answer(self):
        f = facts(rsi=50.0, slot=1)
        f['dirs'] = dict.fromkeys(SIX, -1)
        who = [(x[0], x[2]) for x in talk(f)[1]]
        self.assertEqual(who[:4], [('emrah', ''), ('tugra', '-'), ('sude', '-'), ('tugra', '')])

    def test_same_sentences_are_not_repeated_in_one_round(self):
        for slot in range(12):
            said = [line[1] for s in SIX for line in talk(facts(s, 0, news=feed(), slot=slot))[1]]
            self.assertLessEqual(max(said.count(t) for t in said), 3)


class TestRecords(unittest.TestCase):

    def setUp(self):
        self.log = patch('bot.council.log').start()
        self.addCleanup(patch.stopall)
        self.db = DB()

    def test_sessions_and_ledger_survive_restart(self):
        c = Council(SIX, self.db, Feed(feed()))
        c.hold_session(lambda: facts(rsi=20.0, deal='long', opened=True))
        c.hold_session(lambda: facts(SIX[1]))
        c.event('kapandi', SIX[0], NOW + 9, 1, c=2, n=0.21, p=102.0, x='hedef')
        c.save()
        st = Council(SIX, self.db, Feed(feed())).status()
        self.assertEqual(st, c.status())
        self.assertEqual([(s['s'], s['by'], s['act']) for s in st['sessions']], [('SOL', 'tugra', 'gir'), ('BNB', 'zubeyde', 'girme')])
        self.assertEqual([(x['k'], x['s'], x['id']) for x in st['ledger']], [('kapandi', 'SOL', 2), ('gir', 'SOL', 1)])
        self.assertEqual([a['coins'] for a in st['agents']], [[], ['BNB', 'DOGE'], ['XRP', 'ADA'], ['SOL', 'AVAX'], [], []])
        self.log.error.assert_not_called()

    def test_result_is_written_next_to_the_advice(self):
        c = Council(SIX, self.db, Feed(FEEDS['olumsuz']))
        for s in SIX[:2]:
            c.hold_session(lambda: facts(s, rsi=20.0, deal='long', opened=True))
        c.event('kapandi', SIX[0], NOW + 9, 1, c=2, n=-0.4, p=99.0, x='trend döndü')
        c.event('kapandi', SIX[0], NOW + 10, 1, c=1, n=5.0, p=99.0, x='ikinci kez yazılmamalı')
        rows = self.db.get_model_state(C.HISTORY_KEY)
        self.assertEqual([(r['s'], r.get('kz'), r.get('emir'), r['oy']['gul']) for r in rows],
                         [('SOL', -0.4, 2, -1), ('BNB', None, None, -1)])

    def test_same_refusal_is_one_row(self):
        c = Council(SIX, self.db, None)
        for i in range(6):
            c.hold_session(lambda: facts(rsi=20.0, why='Toplam pozisyon bakiyeye ulaştı', slot=i, now=NOW + i * M15))
        c.hold_session(lambda: facts(rsi=20.0, why='Bakiye 15$ altında', now=NOW + 6 * M15))
        self.assertEqual([(x['k'], x.get('c')) for x in c.status()['ledger']], [('girme', None), ('girme', 6)])

    def test_size_stays_small(self):
        long = dict(HEAD, t='u' * 200, u='https://a.b/' + 'c' * 200)
        fd = feed(top=long, alert=long, topic=long)
        fd['heads'] = [long] * 14
        c = Council(SIX, self.db, Feed(fd))
        for i in range(200):
            c.hold_session(lambda: facts(SIX[i % 6], rsi=20.0, deal='long', opened=True, slot=i, closes=[1.23456] * 97))
            c.event('ek', SIX[i % 6], NOW, 1, c=2, p=1.0)
        self.assertLess(len(json.dumps(c.status())), 40000)
        self.assertLessEqual(len(c.ledger), C.LEDGER_MAX)
        with patch.object(C, 'HISTORY_MAX', 50):
            c.hold_session(lambda: facts(rsi=20.0, deal='long', opened=True))
        self.assertEqual(len(self.db.get_model_state(C.HISTORY_KEY)), 50)

    def test_broken_record_is_ignored(self):
        for bad in ('metin', [1], {'sessions': [], 'ledger': 5}, {'sessions': {SIX[0]: None, 'YOK': {'lines': [1]}}, 'no': 'x'}):
            self.db.set_model_state(C.STATE_KEY, bad)
            c = Council(SIX, self.db, None)
            c.hold_session(lambda: facts())
            self.assertEqual(len(c.status()['sessions']), 1, bad)


class TestTradingIsUntouched(unittest.TestCase):
    """Ayni piyasa, farkli masa: borsaya giden emirler birebir ayni olmali."""

    def setUp(self):
        for name in ('bot.dca_mode.log', 'bot.council.log'):
            patch(name).start()
        self.addCleanup(patch.stopall)

    def run_market(self, prepare, seed=11, steps=110):
        rng = random.Random(seed)
        syms = [SOL, XRP, DOGE]
        ex = Borsa(syms)
        for s in syms:
            ex.k4[s], ex.k15[s] = UP4, FLAT15
        db = DB()
        bot = DcaBot(ex, syms, db=db, feed=prepare.get('feed'))
        prepare.get('bot', lambda b: None)(bot)
        for i in range(steps):
            ex.now = T0 + i * M15 + 5000
            for s in syms:
                ex.k15[s] = rng.choice([DIP15, FLAT15, FLAT15, RISE15])
                if rng.random() < .02:
                    ex.k4[s] = rng.choice([UP4, DOWN4])
                ex.move(s, round(ex.px[s] * (1 + rng.uniform(-.02, .02)), 2))
            bot.step(ex.equity(), allow_open=rng.random() > .05, now_ms=ex.now)
        return ex.log, {s: round(q, 8) for s, q in ex.q.items()}, round(ex.cash, 8), bot

    def test_orders_do_not_depend_on_the_table(self):
        plain = self.run_market({})
        self.assertGreater(len(plain[0]), 60)
        self.assertGreater(plain[3].closed_total, 3)
        boom = MagicMock(side_effect=RuntimeError('masa coktu'))

        class BrokenFeed:
            snapshot = panel = boom

        def broken_council(b):
            b.council.db = MagicMock(**{'get_model_state.side_effect': RuntimeError('x'), 'set_model_state.side_effect': RuntimeError('y')})

        def no_facts(b):
            b._facts = boom

        cases = {k: {'feed': Feed(v)} for k, v in FEEDS.items()}
        cases.update({'bozuk haber': {'feed': BrokenFeed()}, 'bozuk kayit': {'bot': broken_council}, 'bozuk malzeme': {'bot': no_facts}})
        for name, prep in cases.items():
            self.assertEqual(self.run_market(prep)[:3], plain[:3], name)
        with patch('bot.council.talk', boom):
            self.assertEqual(self.run_market({})[:3], plain[:3])

    def test_story_matches_the_orders(self):
        bot = self.run_market({'feed': Feed(feed())})[3]
        rows = bot.db.get_model_state(C.HISTORY_KEY)
        done = [r for r in rows if 'kz' in r]
        self.assertEqual(len(done), bot.closed_total)
        self.assertAlmostEqual(sum(r['kz'] for r in done), bot.pnl_total, places=2)
        self.assertEqual({r['s'] for r in rows if 'son' not in r}, {s.split('/')[0] for s in bot.deals})
        st = bot.status()['council']
        json.dumps(st)
        self.assertEqual(len(st['sessions']), 3)
        for s in st['sessions']:
            self.assertEqual(s['t'] % M15, 0)
            self.assertTrue(re.match('Karar: (GİRİLECEK|GİRİLMEYECEK|TUTULACAK|KAPATILACAK)', s['lines'][-1][1]))


if __name__ == '__main__':
    unittest.main()
