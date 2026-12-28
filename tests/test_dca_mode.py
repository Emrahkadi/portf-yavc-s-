"""DCA modu (trend yonunde kademeli alim, ortalamanin %2 ilerisinde kapama) testleri."""
import copy
import os
import random
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))

from bot import dca_mode  # noqa: E402
from bot.dca_mode import DcaBot, STATE_KEY, direction_of, rsi_last, trend_votes  # noqa: E402

M15 = 15 * 60 * 1000
H4 = 16 * M15
DAY = 6 * H4
T0 = 20000 * DAY                       # gun ve 4 saat siniri
SOL, XRP, DOGE = 'SOL/USDT:USDT', 'XRP/USDT:USDT', 'DOGE/USDT:USDT'

UP4 = [50.0 + i * 0.1 for i in range(500)]           # 4s kapanislar: yukari trend (+5 oy)
DOWN4 = list(reversed(UP4))                          # asagi trend (-5 oy)
DIP15 = [110.0 - i * 0.1 for i in range(60)]         # 15 dk: RSI 0
RISE15 = list(reversed(DIP15))                       # RSI 100
FLAT15 = [100.0 + (i % 2) * 0.1 for i in range(60)]  # RSI ~50


class Borsa:
    """
    DcaBroker taklidi: tek yonlu hesap, bekleyen limit emirler, komisyon.
    fail[ad] = n : sonraki n cagri islenmeden hata verir (baglanti hatasi)
    lost[ad] = n : sonraki n cagri ISLENIR ama yanit kaybolur (hata verir)
    """

    def __init__(self, coins, price=100.0, step=0.01, tick=0.01, taker=0.0005, maker=0.0002):
        self.px = {c: price for c in coins}
        self.rule = {c: {'step': step, 'tick': tick, 'min_qty': step, 'min_notional': 5.0} for c in coins}
        self.q, self.av, self.stops = {}, {}, {}
        self.o, self.k4, self.k15 = {}, {}, {}
        self.cash, self.taker, self.maker = 91.0, taker, maker
        self.now = T0
        self.log, self.fail, self.lost = [], {}, {}
        self.n = 0
        self.hide = 0                  # sonraki n pozisyon okumasi yanlislikla bos doner

    # --- hata enjeksiyonu
    def _in(self, name):
        if self.fail.get(name):
            self.fail[name] -= 1
            raise RuntimeError('baglanti hatasi: ' + name)

    def _out(self, name, value):
        if self.lost.get(name):
            self.lost[name] -= 1
            raise RuntimeError('yanit kayboldu: ' + name)
        return value

    # --- okuma
    def rules(self, s):
        return self.rule[s]

    def round_price(self, s, p):
        t = self.rule[s]['tick']
        return round(round(p / t) * t, 8)

    def positions(self):
        self._in('positions')
        if self.hide:
            self.hide -= 1
            return {}
        return {s: {'qty': q, 'entry': self.av[s], 'mark': self.px[s], 'pnl': q * (self.px[s] - self.av[s]),
                    'liq': 0} for s, q in self.q.items() if q}

    def prices(self, syms):
        self._in('prices')
        return {s: self.px[s] for s in syms}

    def candles(self, s, tf, limit):
        self._in('candles')
        ms, src = (H4, self.k4) if tf == '4h' else (M15, self.k15)
        slot = self.now - self.now % ms
        rows = [[slot - (len(src[s]) - i) * ms, c, c, c, c, 1] for i, c in enumerate(src[s])]
        return (rows + [[slot] + [self.px[s]] * 4 + [1]])[-limit:]

    def order(self, s, oid):
        try:
            self._in('order')
        except RuntimeError:
            return None
        o = self.o.get(str(oid))
        return dict(o) if o else {'status': 'canceled', 'filled': 0.0, 'average': None, 'amount': 0.0}

    def own_orders(self, s):
        self._in('own_orders')
        return [{'id': i, 'side': o['side'], 'reduce': o['reduce']} for i, o in self.o.items()
                if o['sym'] == s and o['status'] == 'open']

    # --- emir
    def prepare(self, s):
        self.log.append(('prepare', s))

    def _add(self, **o):
        self.n += 1
        o['id'] = str(self.n)
        self.o[o['id']] = o
        return o

    def _fill(self, s, side, qty, price, rate):
        q, sg = self.q.get(s, 0.0), 1 if side == 'buy' else -1
        self.cash -= qty * price * rate
        if q * sg >= 0:
            self.av[s] = (abs(q) * self.av.get(s, 0.0) + qty * price) / (abs(q) + qty)
        else:
            self.cash += (price - self.av[s]) * min(qty, abs(q)) * (1 if q > 0 else -1)
        q = round(q + sg * qty, 8)
        self.q[s] = q

    def market(self, s, side, qty, reduce=False):
        self._in('market')
        self.log.append(('market', s, side, qty, reduce))
        q = self.q.get(s, 0.0)
        if reduce:
            assert q * (1 if side == 'buy' else -1) < 0, 'reduceOnly reddedilir'
            qty = min(qty, abs(q))
        else:
            assert qty * self.px[s] >= 5 - 1e-9, 'kucuk emir'
        self._fill(s, side, qty, self.px[s], self.taker)
        return self._out('market', self._add(sym=s, side=side, status='closed', filled=qty, average=self.px[s],
                                             amount=qty, px=None, reduce=reduce))

    def limit(self, s, side, qty, price, reduce=False):
        self._in('limit')
        assert reduce or qty * price >= 5 - 1e-9, 'kucuk emir'
        assert (self.px[s] - price) * (1 if side == 'buy' else -1) > 0, 'limit fiyati piyasayi gecmis'
        self.log.append(('limit', s, side, qty, price, reduce))
        return self._out('limit', self._add(sym=s, side=side, status='open', filled=0.0, average=None,
                                            amount=qty, px=price, reduce=reduce))

    def cancel(self, s, oid):
        self._in('cancel')
        o = self.o.get(str(oid))
        if o and o['status'] == 'open':
            o['status'] = 'canceled'
        return True

    def stop(self, s, side, trigger):
        self._in('stop')
        self.stops[s] = (side, trigger)
        return {'status': 'placed'}

    def cancel_stops(self, s):
        self._in('stop')
        return 1 if self.stops.pop(s, None) else 0

    # --- test yardimcilari
    def open(self, s, reduce=None):
        return [o for o in self.o.values() if o['sym'] == s and o['status'] == 'open'
                and (reduce is None or o['reduce'] == reduce)]

    def equity(self):
        return self.cash + sum(q * (self.px[s] - self.av[s]) for s, q in self.q.items() if q)

    def move(self, s, price, part=1.0):
        """Fiyati goturur; gecilen limit emirler (part oraninda) dolar, stop tetiklenir."""
        old, self.px[s] = self.px[s], price
        for o in sorted(self.open(s), key=lambda o: abs(o['px'] - old)):
            if (o['side'] == 'buy' and price <= o['px']) or (o['side'] == 'sell' and price >= o['px']):
                left = o['amount'] - o['filled']
                qty = left if part >= 1 else round(round(o['amount'] * part / 0.01) * 0.01, 8)
                if o['reduce']:
                    qty = min(qty, abs(self.q.get(s, 0.0)))
                    if qty <= 0:
                        o['status'] = 'canceled'
                        continue
                self._fill(s, o['side'], qty, o['px'], self.maker)
                o['filled'] = round(o['filled'] + qty, 8)
                o['average'] = o['px']
                if part >= 1:
                    o['status'] = 'closed'
        st = self.stops.get(s)
        q = self.q.get(s, 0.0)
        if st and q and ((q > 0 and price <= st[1]) or (q < 0 and price >= st[1])):
            self._fill(s, st[0], abs(q), st[1], self.taker)
            del self.stops[s]


class DB:
    def __init__(self):
        self.ms, self.trades, self.broken = {}, [], False

    def get_model_state(self, k):
        return copy.deepcopy(self.ms.get(k))

    def set_model_state(self, k, v):
        if self.broken:
            return False
        self.ms[k] = copy.deepcopy(v)
        return True

    def add_bot_trade(self, t):
        self.trades.append(t)


class Base(unittest.TestCase):
    coins = [SOL]

    def setUp(self):
        p = patch('bot.dca_mode.log')
        self.L = p.start()
        self.addCleanup(p.stop)
        self.ex = Borsa(self.coins)
        for c in self.coins:
            self.ex.k4[c], self.ex.k15[c] = UP4, FLAT15
        self.db = DB()
        self.sent = []
        self.now = T0 + 5000
        self.bot = self.new()

    def new(self, **kw):
        # Mekanik testleri eski boyutla (bakiye/18, sinir 1 kat): sayilar ona gore elle hesaplandi.
        # Canli boyut (bakiye/6, sinir 3 kat) TestLiveSize'da.
        kw.setdefault('divisor', 18.0)
        kw.setdefault('max_exposure', 1.0)
        return DcaBot(self.ex, self.coins, db=self.db, notify=self.sent.append, **kw)

    def step(self, dt=0, bot=None, equity=None, **kw):
        self.now += int(dt * 1000)
        self.ex.now = self.now
        eq = self.ex.equity() if equity is None else equity
        return (bot or self.bot).step(eq, now_ms=self.now, **kw)

    def open_long(self, sym=SOL):
        self.ex.k15[sym] = DIP15
        self.step()
        if sym not in self.bot.deals:
            self.step(M15 / 1000)                         # bu mum islenmisti: sonraki
        self.ex.k15[sym] = FLAT15
        self.assertIn(sym, self.bot.deals)
        return self.bot.deals[sym]

    def reasons(self):
        return [t['reason'] for t in self.db.trades]

    def markets(self, sym=None):
        return [c for c in self.ex.log if c[0] == 'market' and (sym is None or c[1] == sym)]


class TestSignals(unittest.TestCase):

    @staticmethod
    def rows(closes, start=T0):
        return [[start + i * H4, c, c, c, c, 1] for i, c in enumerate(closes)]

    def test_votes_in_clear_trends(self):
        self.assertEqual(trend_votes(self.rows(UP4)), 5)
        self.assertEqual(trend_votes(self.rows(DOWN4)), -5)
        self.assertEqual(trend_votes([]), 0)

    def test_short_history_only_uses_windows_that_fit(self):
        # 12 gun: yalniz 5 ve 10 gunluk kanallar hesaplanabilir
        self.assertEqual(trend_votes(self.rows(UP4[:72])), 2)

    def test_votes_match_plain_reference(self):
        """Ayni kuralin yalin (yavas) yazimiyla karsilastirma: 40 rastgele seri."""
        def reference(rows, n):
            state, line = {1: False, -1: False}, {1: 0.0, -1: 0.0}
            day_close = {}
            for t, *_, p, _v in rows:
                day = (t + H4 - 1) // DAY
                past = [day_close[d] for d in range(day - n + 1, day) if d in day_close]
                if len(past) == n - 1:
                    hi, lo = max(past + [p]), min(past + [p])
                    mid = (hi + lo) / 2
                    for s in (1, -1):
                        if state[s]:
                            if s * (p - line[s]) < 0:
                                state[s] = False
                            else:
                                line[s] = max(line[s], mid) if s > 0 else min(line[s], mid)
                        if not state[s] and ((s > 0 and p >= hi) or (s < 0 and p <= lo)):
                            state[s], line[s] = True, mid
                day_close[day] = p
            return int(state[1]) - int(state[-1])
        rnd = random.Random(7)
        seen = set()
        for _ in range(40):
            p, closes = 100.0, []
            for _i in range(rnd.randint(60, 520)):
                p *= 1 + rnd.gauss(0, 0.012)
                closes.append(p)
            rows = self.rows(closes, T0 + rnd.randint(0, 5) * H4)
            want = sum(reference(rows, n) for n in dca_mode.TREND_DAYS)
            seen.add(want)
            self.assertEqual(trend_votes(rows), want)
        self.assertGreater(len(seen), 5)

    def test_direction_threshold(self):
        self.assertEqual([direction_of(v) for v in (5, 2, 1, 0, -1, -2, -5, None)], [1, 1, 1, 0, -1, -1, -1, None])

    def test_rsi(self):
        self.assertEqual(rsi_last([1.0] * 30), 50.0)
        self.assertEqual(rsi_last(RISE15), 100.0)
        self.assertEqual(rsi_last(DIP15), 0.0)
        self.assertTrue(40 < rsi_last(FLAT15) < 60)


class TestOpen(Base):

    def test_dip_in_uptrend_opens_long(self):
        self.ex.k15[SOL] = DIP15
        self.step()
        d = self.bot.deals[SOL]
        self.assertEqual((d['side'], d['n'], d['seen'], d['qty']), ('long', 1, True, 0.06))
        self.assertEqual(self.markets(), [('market', SOL, 'buy', 0.06, False)])
        self.assertIn(('prepare', SOL), self.ex.log)
        self.assertEqual([(o['side'], o['px'], o['amount']) for o in self.ex.open(SOL, False)], [('buy', 96.0, 0.06)])
        self.assertEqual([(o['side'], o['px'], o['amount']) for o in self.ex.open(SOL, True)], [('sell', 102.0, 0.06)])
        self.assertEqual(self.ex.stops[SOL], ('sell', 50.0))
        t = self.db.trades[0]
        self.assertEqual((t['reason'], t['side'], t['closed'], t['symbol']), ('DCA_ILK', 'buy', False, SOL))
        self.assertIn('LONG', self.sent[0])

    def test_rise_in_downtrend_opens_short(self):
        self.ex.k4[SOL], self.ex.k15[SOL] = DOWN4, RISE15
        self.step()
        self.assertEqual(self.bot.deals[SOL]['side'], 'short')
        self.assertEqual([(o['side'], o['px']) for o in self.ex.open(SOL, False)], [('sell', 104.0)])
        self.assertEqual([(o['side'], o['px']) for o in self.ex.open(SOL, True)], [('buy', 98.0)])
        self.assertEqual(self.ex.stops[SOL], ('buy', 150.0))
        self.assertEqual(self.db.trades[0]['side'], 'sell')

    def test_no_entry_against_or_without_trend(self):
        for k4, k15 in ((UP4, RISE15), (DOWN4, DIP15), (UP4, FLAT15), ([100.0] * 10, DIP15)):
            self.ex.k4[SOL], self.ex.k15[SOL] = k4, k15
            bot = self.new()
            self.step(M15 / 1000, bot=bot)
            self.assertEqual(bot.deals, {})
        self.assertEqual(self.markets(), [])

    def test_one_look_per_candle(self):
        self.step()                                       # sinyal yok, mum islendi
        self.ex.k15[SOL] = DIP15
        self.step(60)
        self.assertEqual(self.markets(), [])
        self.step(M15 / 1000)                             # yeni mum
        self.assertEqual(len(self.markets()), 1)

    def test_waits_for_candle_to_close_on_exchange(self):
        self.now = T0 + 1000                              # mum kapanali 1 sn
        self.ex.k15[SOL] = DIP15
        self.step()
        self.assertEqual(self.markets(), [])
        self.step(3)
        self.assertEqual(len(self.markets()), 1)

    def test_order_size_with_real_exchange_steps(self):
        """91$ bakiyede Binance adimlariyla ilk emir tutari (25 Aralik fiyatlari)."""
        for price, step, qty, usd in ((62.28, 0.01, 0.09, 5.61), (471.76, 0.01, 0.02, 9.44), (0.8259, 0.1, 6.2, 5.12),
                                      (0.05078, 1, 100, 5.08), (0.1325, 1, 39, 5.17), (6.009, 1, 1, 6.01)):
            self.ex.rule[SOL]['step'] = step
            got = self.bot._qty(SOL, 91.0 / 18, price, 1.01)
            self.assertAlmostEqual(got, qty)
            self.assertAlmostEqual(got * price, usd, places=2)

    def test_order_grows_with_balance(self):
        self.ex.cash = 1800.0
        d = self.open_long()
        self.assertAlmostEqual(d['usd'], 100.0)

    def test_low_balance_blocks_entry(self):
        self.ex.k15[SOL] = DIP15
        self.step(equity=14.0)
        self.assertEqual(self.markets(), [])
        self.assertIn('Bakiye', self.bot.why[SOL])

    def test_safety_pause_blocks_entry_only(self):
        self.ex.k15[SOL] = DIP15
        self.step(allow_open=False)
        self.assertEqual(self.markets(), [])
        self.assertIn('güvenlik', self.bot.why[SOL])

    def test_stale_trend_blocks_entry(self):
        self.step()
        self.ex.k15[SOL] = DIP15
        self.ex.fail['candles'] = 0
        real = self.ex.candles
        self.ex.candles = lambda s, tf, n: (_ for _ in ()).throw(RuntimeError('x')) if tf == '4h' else real(s, tf, n)
        self.step((H4 + 2 * M15) / 1000)
        self.assertEqual(self.markets(), [])
        self.assertIn('Trend', self.bot.why[SOL])

    def test_db_write_failure_opens_nothing(self):
        self.db.broken = True
        self.ex.k15[SOL] = DIP15
        self.step()
        self.assertEqual((self.bot.deals, self.markets()), ({}, []))
        self.assertIn('Kayıt', self.bot.why[SOL])


class TestDeal(Base):

    def test_extra_order_lowers_average_and_moves_target(self):
        self.open_long()
        self.ex.move(SOL, 95.5)
        self.step(20)
        d = self.bot.deals[SOL]
        self.assertEqual((d['n'], d['qty']), (2, 0.12))
        self.assertAlmostEqual(d['entry'], 98.0)
        self.assertEqual([(o['px'], o['amount']) for o in self.ex.open(SOL, True)], [(99.96, 0.12)])
        self.assertEqual([o['px'] for o in self.ex.open(SOL, False)], [92.0])      # hep ILK fiyattan %4 adim
        self.assertEqual(self.reasons(), ['DCA_ILK', 'DCA_EK1'])

    def test_at_most_five_extra_orders(self):
        self.ex.cash = 1000.0
        self.open_long()
        for px in (96, 92, 88, 84, 80, 76, 70):
            self.ex.move(SOL, float(px))
            self.step(20)
            self.step(20)
        d = self.bot.deals[SOL]
        self.assertEqual(d['n'], 6)
        self.assertEqual(self.ex.open(SOL, False), [])
        self.assertIsNone(self.bot.next_add(SOL))
        self.assertEqual(self.reasons(), ['DCA_ILK', 'DCA_EK1', 'DCA_EK2', 'DCA_EK3', 'DCA_EK4', 'DCA_EK5'])
        self.assertEqual(self.ex.stops[SOL], ('sell', 50.0))

    def test_target_closes_everything_with_right_profit(self):
        self.open_long()
        self.ex.move(SOL, 95.5)
        self.step(20)
        self.ex.move(SOL, 100.5)
        self.step(20)
        self.assertEqual(self.bot.deals, {})
        self.assertEqual(self.ex.open(SOL), [])
        self.assertNotIn(SOL, self.ex.stops)
        t = self.db.trades[-1]
        self.assertEqual((t['reason'], t['closed'], t['side'], t['amount'], t['price']),
                         ('DCA_KAR', True, 'buy', 0.12, 99.96))
        # defter = borsa bakiyesindeki gercek degisim (komisyonlar dahil)
        self.assertAlmostEqual(self.bot.pnl_total, self.ex.cash - 91.0, places=6)
        self.assertGreater(self.bot.pnl_total, 0.2)
        self.assertEqual((self.bot.closed_total, self.bot.won_total, self.bot.day_orders), (1, 1, 3))

    def test_starts_again_after_target(self):
        self.open_long()
        self.ex.move(SOL, 103.0)
        self.ex.k15[SOL] = DIP15
        self.step(M15 / 1000)
        self.assertEqual([m[2] for m in self.markets()], ['buy', 'buy'])
        self.assertEqual(self.bot.deals[SOL]['first'], 103.0)

    def test_trend_turn_closes_at_market(self):
        self.open_long()
        self.ex.k4[SOL] = DOWN4
        self.step(H4 / 1000)
        self.assertEqual(self.bot.deals, {})
        self.assertEqual(self.markets()[-1], ('market', SOL, 'sell', 0.06, True))
        self.assertEqual(self.reasons()[-1], 'DCA_TREND')
        self.assertEqual(self.ex.open(SOL), [])
        self.assertAlmostEqual(self.bot.pnl_total, self.ex.cash - 91.0, places=6)

    def test_neutral_trend_keeps_deal(self):
        self.open_long()
        self.ex.k4[SOL] = [100.0] * 10
        self.step(H4 / 1000)
        self.assertEqual(self.bot.direction(SOL), 0)
        self.assertIn(SOL, self.bot.deals)

    def test_passed_extra_level_is_bought_at_market(self):
        """Bekleyen ek emir yokken (or. bot kapaliyken) fiyat seviyeyi gecmisse simdiki fiyattan alinir."""
        self.open_long()
        self.bot.pause(now_ms=self.now)
        self.ex.move(SOL, 95.0)
        self.step(20)
        self.step(20)
        self.assertEqual(self.markets()[-1], ('market', SOL, 'buy', 0.06, False))
        self.assertEqual(self.bot.deals[SOL]['n'], 2)
        self.assertEqual([o['px'] for o in self.ex.open(SOL, False)], [92.0])

    def test_passed_target_is_closed_at_market(self):
        self.open_long()
        for o in self.ex.open(SOL, True):
            o['status'] = 'canceled'                      # kar emri elle silinmis
        self.ex.px[SOL] = 103.0
        self.step(61)
        self.assertEqual(self.bot.deals, {})
        self.assertEqual(self.reasons()[-1], 'DCA_KAR')

    def test_deleted_orders_are_put_back(self):
        self.open_long()
        for o in self.ex.open(SOL):
            o['status'] = 'canceled'
        self.step(61)
        self.assertEqual(sorted(o['px'] for o in self.ex.open(SOL)), [96.0, 102.0])
        self.assertEqual(self.bot.deals[SOL]['n'], 1)

    def test_partial_fills(self):
        self.ex.cash = 1800.0                             # 100$'lik emirler: 1.00 @ 100, 1.04 @ 96
        self.open_long()
        self.ex.move(SOL, 95.9, part=0.3)                 # ek emrin %30'u doldu
        self.step(20)
        d = self.bot.deals[SOL]
        self.assertEqual((d['n'], d['qty']), (1, 1.31))
        self.assertEqual(self.ex.open(SOL, True)[0]['amount'], 1.31)
        self.ex.move(SOL, 95.8)                           # kalani
        self.step(20)
        self.assertEqual((d['n'], d['qty']), (2, 2.04))
        self.ex.move(SOL, 100.2, part=0.4)                # kar emrinin %40'i
        self.step(20)
        self.assertEqual(d['qty'], 1.22)
        self.assertEqual(len(self.ex.open(SOL, True)), 1)
        self.ex.move(SOL, 100.3)
        self.step(20)
        self.assertEqual(self.bot.deals, {})
        self.assertAlmostEqual(self.bot.pnl_total, self.ex.cash - 1800.0, places=5)

    def test_pause_removes_only_growing_orders(self):
        self.open_long()
        self.bot.pause(now_ms=self.now)
        self.assertEqual([o['reduce'] for o in self.ex.open(SOL)], [True])
        self.assertIn(SOL, self.ex.stops)
        self.step(20)
        self.assertEqual(sorted(o['px'] for o in self.ex.open(SOL)), [96.0, 102.0])

    def test_pause_right_after_restart(self):
        self.open_long()
        self.new().pause(now_ms=self.now)                 # hic step calismadan
        self.assertEqual([o['reduce'] for o in self.ex.open(SOL)], [True])

    def test_close_now_from_panel(self):
        self.open_long()
        self.assertTrue(self.bot.close_now(SOL, now_ms=self.now))
        self.assertEqual((self.ex.q[SOL], self.bot.deals, self.ex.open(SOL)), (0.0, {}, []))
        self.assertEqual(self.reasons()[-1], 'DCA_ELLE')
        self.assertFalse(self.bot.close_now(SOL))

    def test_close_now_when_panel_already_closed_position(self):
        self.open_long()
        self.ex.market(SOL, 'sell', 0.06, reduce=True)    # PHP once kendisi kapatir
        n = len(self.markets())
        self.assertTrue(self.bot.close_now(SOL, now_ms=self.now))
        self.assertEqual(len(self.markets()), n)          # ikinci (ters) emir YOK
        self.assertEqual((self.bot.deals, self.ex.open(SOL)), ({}, []))
        self.assertEqual(self.reasons()[-1], 'DCA_ELLE')

    def test_emergency_stop_hit_is_booked(self):
        self.open_long()
        self.bot.pause(now_ms=self.now)
        self.ex.move(SOL, 49.0)
        self.step(20)
        self.step(20)
        self.assertEqual(self.bot.deals, {})
        self.assertEqual(self.reasons()[-1], 'DCA_ACIL_STOP')
        self.assertAlmostEqual(self.bot.pnl_total, self.ex.cash - 91.0, places=6)

    def test_closed_outside_is_booked(self):
        self.open_long()
        self.ex.px[SOL] = 99.0
        self.ex.market(SOL, 'sell', 0.06, reduce=True)    # telefondan kapatildi
        self.step(20)
        self.step(20)
        self.assertEqual(self.reasons()[-1], 'DCA_DISARIDAN')
        self.assertEqual((self.bot.deals, self.ex.open(SOL)), ({}, []))

    def test_status_for_panel(self):
        self.open_long()
        self.ex.move(SOL, 101.0)
        self.step(20)
        st = self.bot.status()
        c = st['coins'][0]
        self.assertEqual((c['symbol'], c['votes'], c['dir'], c['price']), (SOL, 5, 1, 101.0))
        d = c['deal']
        self.assertEqual((d['side'], d['entry'], d['tp'], d['next_add'], d['stop'], d['orders'], d['max_orders']),
                         ('long', 100.0, 102.0, 96.0, 50.0, 1, 6))
        self.assertTrue(d['tp_live'] and d['add_live'])
        self.assertAlmostEqual(d['pnl'], 0.06)
        self.assertAlmostEqual(d['pnl_pct'], 1.0)
        self.assertEqual((st['total_notional'], st['cap_usd'], st['day_orders']), (6.06, 91.06, 1))


class TestCap(Base):
    coins = [SOL, XRP, DOGE]

    def pending(self):
        return sum(o['px'] * (o['amount'] - o['filled']) for c in self.coins for o in self.ex.open(c, False))

    def test_entry_blocked_when_total_reaches_balance(self):
        self.ex.cash = 91.0
        self.ex.q['ETH/USDT:USDT'], self.ex.av['ETH/USDT:USDT'], self.ex.px['ETH/USDT:USDT'] = 0.86, 100.0, 100.0
        self.ex.k15[SOL] = DIP15
        self.step()                                       # 86 + 6 > 91
        self.assertEqual(self.markets(), [])
        self.assertIn('Toplam', self.bot.why[SOL])

    def test_extra_orders_share_free_room_nearest_first(self):
        for c in self.coins:
            self.open_long(c)
        self.assertAlmostEqual(self.pending(), 3 * 96.0 * 0.06)
        # yer daralir: yalniz fiyati seviyesine en yakin olan coinin ek emri kalir
        self.ex.px[XRP] = 97.0
        self.step(20, equity=18 + 8.0)
        self.assertEqual([len(self.ex.open(c, False)) for c in self.coins], [0, 1, 0])
        self.assertEqual([len(self.ex.open(c, True)) for c in self.coins], [1, 1, 1])   # kar emirleri durur
        self.step(20)                                     # yer acilinca geri konur
        self.assertEqual([len(self.ex.open(c, False)) for c in self.coins], [1, 1, 1])

    def test_position_and_pending_never_exceed_balance(self):
        rnd = random.Random(3)
        for i in range(300):
            for c in self.coins:
                self.ex.k15[c] = DIP15
                self.ex.move(c, self.ex.px[c] * (1 + rnd.gauss(-0.0002, 0.012)))
            self.step(M15 / 1000)
            self.step(20)
            pos = sum(abs(q) * self.ex.px[c] for c, q in self.ex.q.items())
            self.assertLessEqual(pos + self.pending(), self.ex.equity() * 1.0 + 1.0)
        self.assertGreater(len(self.db.trades), 30)


class TestLiveSize(Base):
    """Canli boyut, 2026-12-28 kullanici secimi: emir bakiye/6, toplam sinir bakiyenin 3 kati."""
    coins = [SOL, XRP, DOGE]

    def live(self):
        return DcaBot(self.ex, self.coins, db=self.db, notify=self.sent.append)

    def pending(self):
        return sum(o['px'] * (o['amount'] - o['filled']) for c in self.coins for o in self.ex.open(c, False))

    def other(self, qty):
        e = 'ETH/USDT:USDT'
        self.ex.q[e], self.ex.av[e], self.ex.px[e] = qty, 100.0, 100.0

    def test_defaults(self):
        b = self.live()
        self.assertEqual((b.divisor, b.cap), (6.0, 3.0))

    def test_first_order_is_balance_over_6(self):
        self.bot = self.live()
        self.ex.k15[SOL] = DIP15
        self.step()                                       # 91 / 6 = 15,2$ -> 0.15 @ 100
        self.assertEqual(self.markets(), [('market', SOL, 'buy', 0.15, False)])
        self.assertEqual([(o['px'], o['amount']) for o in self.ex.open(SOL, False)], [(96.0, 0.16)])   # 15,2$ @ 96
        st = self.bot.status()
        self.assertEqual((st['cap'], st['cap_usd'], st['rule']['divisor'], st['leverage']), (3.0, 273.0, 6.0, None))   # 3 x 91

    def test_entry_allowed_above_2_5x_below_3x(self):
        self.bot = self.live()
        self.other(2.5)
        self.ex.k15[SOL] = DIP15
        self.step()                                       # 250 + 15,2 <= 273
        self.assertEqual(self.markets(), [('market', SOL, 'buy', 0.15, False)])

    def test_entry_blocked_at_3x(self):
        self.bot = self.live()
        self.other(2.6)
        self.ex.k15[SOL] = DIP15
        self.step()                                       # 260 + 15,2 > 273
        self.assertEqual(self.markets(), [])
        self.assertIn('Toplam', self.bot.why[SOL])

    def test_position_and_pending_never_exceed_3x(self):
        self.bot = self.live()
        rnd = random.Random(3)
        for i in range(300):
            for c in self.coins:
                self.ex.k15[c] = DIP15
                self.ex.move(c, self.ex.px[c] * (1 + rnd.gauss(-0.0002, 0.012)))
            self.step(M15 / 1000)
            self.step(20)
            pos = sum(abs(q) * self.ex.px[c] for c, q in self.ex.q.items())
            # Fiyat acik pozisyonlarin aleyhine giderse bakiye duser ve pozisyonlar TEK BASINA sinirin
            # ustune cikabilir (bu tohumda 133. turda ~3$): o zaman bot yeni emir koymamali.
            # Botun KENDI emirleri (ilk emir + bekleyen ek emirler) siniri asmamali.
            self.assertLessEqual(pos + self.pending(), max(pos, self.ex.equity() * 3.0) + 1.0)
        self.assertGreater(len(self.db.trades), 30)


class TestSafety(Base):
    coins = [SOL, XRP]

    def test_restart_continues_without_new_orders(self):
        self.open_long()
        n = len(self.ex.log)
        self.bot = self.new()
        self.step(20)
        self.step(20)
        self.assertEqual(len(self.ex.log), n)
        self.assertEqual(self.bot.deals[SOL]['qty'], 0.06)
        self.assertIn(SOL, self.bot.rsi)                  # panel RSI'i yeniden baslatmada bos kalmaz

    def test_unreadable_balance_places_no_orders_and_keeps_the_last_value(self):
        self.step()
        eq = self.bot.status()['equity']
        self.assertGreater(eq, 0)
        self.ex.k15[SOL] = DIP15
        for bad in (0, None, 'x', float('nan')):
            self.assertFalse(self.bot.step(bad, now_ms=self.now + M15))
            st = self.bot.status()
            self.assertEqual((st['equity'], self.bot.deals, self.markets()), (eq, {}, []))
            self.assertGreater(st['cap_usd'], 0)          # panelde "en fazla 0$" gorunmesin

    def test_deal_is_saved_before_the_order(self):
        seen = []
        real = self.ex.market
        self.ex.market = lambda *a, **k: (seen.append(copy.deepcopy(self.db.ms[STATE_KEY]['deals'])), real(*a, **k))[1]
        self.open_long()
        self.assertFalse(seen[0][SOL]['seen'])

    def test_crash_right_after_first_order(self):
        """Emir gitti, surec kayit yapamadan oldu: yeni surec islemi tanir."""
        class Dead(BaseException):
            pass
        real = self.ex.market

        def die(*a, **k):
            real(*a, **k)
            raise Dead()
        self.ex.market = die
        self.ex.k15[SOL] = DIP15
        with self.assertRaises(Dead):
            self.step()
        self.ex.market = real
        self.bot = self.new()
        self.step(20)
        self.assertEqual((self.bot.deals[SOL]['qty'], self.bot.deals[SOL]['seen']), (0.06, True))
        self.assertEqual(len(self.markets()), 1)
        self.assertEqual(len(self.ex.open(SOL)), 2)

    def test_first_order_never_arrived(self):
        self.ex.fail['market'] = 1
        self.ex.k15[SOL] = DIP15
        self.step()
        self.assertFalse(self.bot.deals[SOL]['seen'])
        self.step(30)
        self.assertIn(SOL, self.bot.deals)                # gec ulasabilir: 1 dk beklenir
        self.step(40)
        self.assertEqual((self.bot.deals, self.db.trades), ({}, []))

    def test_first_order_reply_lost(self):
        self.ex.lost['market'] = 1
        self.open_long()
        self.step(20)
        self.assertEqual(len(self.markets()), 1)
        self.assertTrue(self.bot.deals[SOL]['seen'])

    def test_extra_or_target_reply_lost_leaves_no_duplicate(self):
        for n in (1, 2):
            self.setUp()
            self.ex.lost['limit'] = n
            self.open_long()
            for _ in range(8):
                self.step(20)
            self.assertEqual(sorted(o['px'] for o in self.ex.open(SOL)), [96.0, 102.0])

    def test_extra_fills_while_being_cancelled(self):
        self.open_long()
        real = self.ex.cancel

        def fill_first(s, oid):
            self.ex.cancel = real
            self.ex.move(SOL, 95.9)
            return real(s, oid)
        self.ex.cancel = fill_first
        self.bot.pause(now_ms=self.now)
        self.step(20)
        self.step(20)
        self.assertEqual(self.bot.deals[SOL]['n'], 2)
        self.assertEqual(self.ex.q[SOL], 0.12)
        self.assertEqual([o['px'] for o in self.ex.open(SOL, False)], [92.0])

    def test_extra_fill_with_unreadable_status_counts_once(self):
        self.open_long()
        self.ex.move(SOL, 95.9)
        self.ex.fail['order'] = 1                         # tam doldugu anda emir durumu okunamadi
        for _ in range(3):
            self.step(20)
        self.assertEqual((self.bot.deals[SOL]['n'], self.bot.deals[SOL]['qty']), (2, 0.12))
        self.assertEqual([o['px'] for o in self.ex.open(SOL, False)], [92.0])
        self.assertEqual(self.reasons(), ['DCA_ILK', 'DCA_EK1'])

    def test_target_fills_while_being_moved(self):
        self.open_long()
        self.ex.move(SOL, 95.9)                           # ek emir doldu: hedef tasinacak
        real = self.ex.cancel

        def fill_first(s, oid):
            self.ex.cancel = real
            self.ex.move(SOL, 102.5)                      # eski hedef (0.06 adet) o anda doldu
            return real(s, oid)
        self.ex.cancel = fill_first
        for _ in range(4):
            self.step(20)
        self.assertEqual((self.bot.deals, self.ex.q[SOL]), ({}, 0.0))
        self.assertAlmostEqual(self.bot.pnl_total, self.ex.cash - 91.0, places=6)

    def test_no_orders_when_positions_cannot_be_read(self):
        self.ex.k15[SOL] = DIP15
        self.ex.fail['positions'] = 1
        self.assertFalse(self.step())
        self.assertEqual(self.ex.log, [])
        self.step(20)                                     # ayni mum kaybolmaz
        self.assertEqual(len(self.markets()), 1)

    def test_old_price_is_not_used(self):
        self.open_long()
        self.bot.pause(now_ms=self.now)
        self.bot.price[SOL] = 95.0
        self.ex.fail['prices'] = 1
        self.step(20)                                     # borsadaki isaret fiyati (100) kullanilir
        self.assertEqual([o['px'] for o in self.ex.open(SOL, False)], [96.0])
        self.assertEqual(len(self.markets()), 1)

    def test_single_empty_position_read_does_not_drop_deal(self):
        self.open_long()
        self.ex.hide = 1
        self.step(20)
        self.assertIn(SOL, self.bot.deals)
        self.step(20)
        self.assertEqual(self.bot.deals[SOL]['gone'], 0)
        self.assertEqual(len(self.ex.open(SOL)), 2)

    def test_trend_close_error_is_retried(self):
        self.open_long()
        self.ex.k4[SOL] = DOWN4
        self.ex.fail['market'] = 1
        self.step(H4 / 1000)
        self.assertIn(SOL, self.bot.deals)
        self.step(61)
        self.assertEqual((self.bot.deals, self.ex.q[SOL]), ({}, 0.0))

    def test_profit_is_not_invented_when_price_is_unreadable(self):
        self.open_long()
        self.ex.px[SOL] = 90.0
        self.ex.market(SOL, 'sell', 0.06, reduce=True)
        self.ex.fail['prices'] = 3
        for _ in range(5):
            self.step(20)
        self.assertEqual(self.bot.deals, {})
        self.assertAlmostEqual(self.bot.pnl_total, self.ex.cash - 91.0, places=6)

    def test_foreign_position_is_left_alone(self):
        self.ex.q[SOL], self.ex.av[SOL] = -0.5, 100.0
        self.ex.stops[SOL] = ('buy', 105.0)
        self.ex.k15[SOL] = self.ex.k15[XRP] = DIP15
        self.step()
        self.assertEqual(self.markets(SOL), [])
        self.assertEqual(self.ex.stops[SOL], ('buy', 105.0))
        self.assertTrue(self.bot.status()['coins'][0]['foreign'])
        self.assertEqual(len(self.markets(XRP)), 1)       # digerini engellemez

    def test_opposite_manual_position_keeps_its_stop(self):
        self.open_long()
        self.ex.q[SOL] = -0.5                             # kapatilip elle short acilmis
        self.ex.stops[SOL] = ('buy', 105.0)
        for o in self.ex.open(SOL, True):
            o['status'] = 'canceled'
        self.step(20)
        self.step(20)
        self.step(20)
        self.assertNotIn(SOL, self.bot.deals)
        self.assertTrue(self.bot.foreign[SOL])
        self.assertEqual(self.ex.stops[SOL], ('buy', 105.0))
        self.assertEqual(self.ex.q[SOL], -0.5)

    def test_busy_coin_is_not_touched(self):
        self.ex.q[SOL], self.ex.av[SOL] = 0.5, 100.0
        self.ex.k15[SOL] = DIP15
        self.step(busy=[SOL])
        self.assertEqual(self.ex.log, [])
        self.assertTrue(self.bot.status()['coins'][0]['busy'])
        self.ex.q[SOL] = 0.0                              # eski pozisyon kapandi
        self.step(M15 / 1000)
        self.assertEqual(len(self.markets(SOL)), 1)

    def test_error_on_one_coin_does_not_stop_others(self):
        self.ex.k15[SOL] = self.ex.k15[XRP] = DIP15
        real = self.ex.market

        def fail_sol(s, *a, **k):
            if s == SOL:
                raise RuntimeError('x')
            return real(s, *a, **k)
        self.ex.market = fail_sol
        self.step()
        self.assertTrue(self.bot.deals[XRP]['seen'])

    def test_orphan_orders_are_removed_at_start(self):
        self.ex.limit(SOL, 'buy', 0.06, 90.0)
        self.step()
        self.assertEqual(self.ex.open(SOL), [])

    def test_lost_record_is_rebuilt_from_exchange(self):
        self.open_long()
        self.ex.move(SOL, 95.9)
        self.step(20)
        want = dict(self.bot.deals[SOL])
        self.db = DB()                                    # kayit tamamen kayboldu
        self.bot = self.new()
        self.step(20)
        d = self.bot.deals[SOL]
        self.assertEqual((d['side'], d['n'], d['qty']), (want['side'], want['n'], want['qty']))
        self.assertAlmostEqual(d['first'], 100.0, delta=0.05)
        self.assertEqual(sorted(round(o['px']) for o in self.ex.open(SOL)), [92, 100])
        self.ex.move(SOL, 100.5)
        self.step(20)
        self.assertEqual((self.bot.deals, self.ex.q[SOL]), ({}, 0.0))

    def test_save_failure_is_retried(self):
        self.open_long()
        self.db.broken = True
        self.ex.move(SOL, 95.9)
        self.step(20)
        self.db.broken = False
        self.step(20)
        self.assertEqual(self.db.ms[STATE_KEY]['deals'][SOL]['n'], 2)

    def test_coin_removed_from_list_still_managed(self):
        self.open_long()
        self.coins = [XRP]
        self.bot = self.new()
        self.step(20)
        self.assertEqual([c['symbol'] for c in self.bot.status()['coins']], [XRP, SOL])
        self.ex.move(SOL, 102.5)
        self.step(20)
        self.assertEqual(self.reasons()[-1], 'DCA_KAR')

    def test_close_all(self):
        self.open_long(SOL)
        self.open_long(XRP)
        self.assertEqual(self.bot.close_all(now_ms=self.now), 2)
        self.assertEqual((self.bot.deals, self.ex.q), ({}, {SOL: 0.0, XRP: 0.0}))


class TestRandomFaults(Base):
    """Rastgele fiyat + rastgele baglanti hatalari: bot hicbir zaman cift emir / sahipsiz pozisyon birakmamali."""
    coins = [SOL, XRP, DOGE]

    def run_seed(self, seed):
        self.setUp()
        rnd = random.Random(seed)
        names = ['market', 'limit', 'cancel', 'order', 'positions', 'prices', 'own_orders', 'stop', 'candles']
        drift = {c: 0.0 for c in self.coins}
        for i in range(700):
            if i % 60 == 0:
                for c in self.coins:
                    drift[c] = rnd.choice((-0.0015, 0.0, 0.0015))
                    self.ex.k4[c] = rnd.choice((UP4, DOWN4, UP4[:30]))
            if rnd.random() < 0.10:
                rnd.choice((self.ex.fail, self.ex.lost))[rnd.choice(names)] = rnd.randint(1, 3)
            for c in self.coins:
                self.ex.k15[c] = rnd.choice((DIP15, RISE15, FLAT15))
                self.ex.move(c, self.ex.px[c] * (1 + drift[c] + rnd.gauss(0, 0.006)))
            if rnd.random() < 0.03:
                self.bot = self.new()                     # surec yeniden basladi
            self.step(rnd.choice((20, 60, 300, 900)))
            for c in self.coins:
                d = self.bot.deals.get(c)
                self.assertLessEqual(d['n'] if d else 0, 6)
        # hatalar bitti, bot toparlanir
        self.ex.fail.clear()
        self.ex.lost.clear()
        for c in self.coins:
            self.ex.k15[c] = FLAT15
        for _ in range(8):
            self.step(61)
        for c in self.coins:
            d, q = self.bot.deals.get(c), self.ex.q.get(c, 0.0)
            if d is None:
                self.assertEqual((q, self.ex.open(c)), (0.0, []), 'sahipsiz pozisyon/emir')
                self.assertNotIn(c, self.ex.stops)
                continue
            self.assertAlmostEqual(q * (1 if d['side'] == 'long' else -1), d['qty'])
            self.assertEqual([o['amount'] for o in self.ex.open(c, True)], [d['qty']])
            self.assertLessEqual(len(self.ex.open(c, False)), 1)
            self.assertIn(c, self.ex.stops)
        return self.bot.closed_total

    def test_many_random_runs(self):
        closed = sum(self.run_seed(s) for s in range(12))
        self.assertGreater(closed, 60)


if __name__ == '__main__':
    unittest.main()
