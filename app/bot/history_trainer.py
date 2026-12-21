"""
Gecmis Grafikten Kendi Kendine Egitim (walk-forward grid simulasyonu)

Bot, canli islemlerin yavas gelmesini beklemeden GECMIS GRAFIKTEN ogrenir:

  1. Mum verisi cekilir (5m). Kac gun? -> "gerektigi kadar":
     2 gunle baslar; yeterli islem / benzer piyasa kesiti yoksa
     3, 5, 7, 10, 14 gune kadar geriye gider.
  2. Grafik PARCALARA bolunur (varsayilan 12 saatlik kesitler).
     Her kesitin piyasa rejimi cikarilir (YUKSELEN / DUSEN / YATAY,
     degisim %, volatilite).
  3. Her kesitte CANLI GRID MOTORU (GridEngine, ayni kod) farkli
     ayarlarla oynatilir: grid genisligi x seviye sayisi. Canlidaki gibi
     grid her saat fiyatin etrafina yeniden kurulur, hedef/stop girise
     sabittir, komisyon dusulur.
  4. Skor: yakin zamanli kesitler ve SU ANKI piyasaya benzeyen kesitler
     daha agir sayilir; buyuk dusus (drawdown) cezalandirilir.
  5. Cikti:
       - en iyi ayar (grid genisligi, seviye) -> bot uygular (guvenli
         sinirlar icinde ve mevcut ayardan belirgin iyiyse)
       - simule edilen her islemin ACILIS anindaki ozellikleri + sonucu
         -> ogrenme modeli (OnlineLearner) bunlarla egitilir

Basitlestirmeler: trailing stop ve kismi kar alma simule edilmez
(canlida sonuclari genelde iyilestirir); emirler seviye fiyatindan
dolmus sayilir.
"""
import time
from datetime import datetime, timezone

import numpy as np

from config import Config
from bot.grid_engine import GridEngine
from bot.learning import OnlineLearner
from bot import regime
from bot.logger import log


TIMEFRAME = '5m'
TF_MS = 5 * 60 * 1000
CANDLES_PER_HOUR = 12
LOOKBACK_STEPS = [2, 3, 5, 7, 10, 14, 21, 30]


RISK_KEYS = ('stop_pct', 'cooldown_min', 'max_hold_h', 'trend_pause_er', 'max_positions')


def _cfg(name, default):
    return getattr(Config, name, default)


class HistoryTrainer:

    RANGE_CANDIDATES = [3.0, 4.0, 5.0, 6.0, 8.0]
    LEVEL_CANDIDATES = [4, 5, 6, 7]
    STOP_CANDIDATES = [0.5, 1.0, 2.0, 4.0]     # GRID_STOP_LOSS_PCT (+ grid yari genisligi)
    COOLDOWN_CANDIDATES = [0.0, 360.0]         # dakika
    MAXPOS_CANDIDATES = [1, 2]                 # ayni anda acik pozisyon
    HOLD_CANDIDATES = [12.0, 24.0]             # saat
    TREND_PAUSE_CANDIDATES = [0.0, 0.45, 0.6]  # trend durdurma ER esigi (0 = kapali)

    def __init__(self, symbol, futures=True, fee_rate=None, client=None):
        self.symbol = symbol
        self.futures = futures
        self.fee_rate = float(fee_rate if fee_rate is not None else _cfg('EXCHANGE_FEE_RATE', 0.001))
        self._client = client
        self.min_days = int(_cfg('HISTORY_MIN_DAYS', 2))
        self.max_days = int(_cfg('HISTORY_MAX_DAYS', 14))
        self.segment_hours = float(_cfg('HISTORY_SEGMENT_HOURS', 12))
        self.min_trades = int(_cfg('HISTORY_MIN_TRADES', 40))
        self.max_positions = int(_cfg('MAX_GRID_POSITIONS', 2))
        self.max_hold_h = float(_cfg('MAX_HOLD_HOURS', 24) or 0)
        self.min_range = float(_cfg('GRID_MIN_RANGE_PCT', 3.0))
        self.min_profit = float(_cfg('GRID_MIN_PROFIT_PCT', 0.08))
        self.order_usdt = float(_cfg('ORDER_AMOUNT_USDT', 0) or 0) or 25.0
        self.use_trend_filter = bool(_cfg('USE_TREND_FILTER', True))
        self.stop_cooldown_min = float(_cfg('STOP_COOLDOWN_MINUTES', 120) or 0)
        self.trend_period = int(_cfg('TREND_EMA_PERIOD', 96))
        self.trend_threshold = float(_cfg('TREND_THRESHOLD_PCT', 0.5)) / 100.0
        self.trend_pause_er = float(_cfg('TREND_PAUSE_ER', 0) or 0)
        self.trend_pause_move = float(_cfg('TREND_PAUSE_MOVE_PCT', 1.5))
        self.trend_pause_bars = int(_cfg('TREND_PAUSE_LOOKBACK', 16))
        self.shock_pct = float(_cfg('SHOCK_PCT', 1.5) or 0)
        self.shock_pause_min = float(_cfg('SHOCK_PAUSE_MINUTES', 30) or 0)
        self._last_data = None
        # Gostergeler (trend EMA'si 96 x 15m = 24 saat) icin isinma suresi
        self.warmup_hours = max(8.0, self.trend_period * 0.25 + 2)
        self.progress = ''

    # ------------------------------------------------------------ veri
    def _exchange(self):
        if self._client is not None:
            return self._client
        import ccxt
        # Ayri, anahtarsiz (public) istemci: ana dongunun ccxt nesnesiyle
        # ayni anda kullanilmaz.
        cls = ccxt.binanceusdm if self.futures else ccxt.binance
        self._client = cls({'enableRateLimit': True, 'timeout': 20000})
        return self._client

    def fetch(self, days, warmup_hours=8):
        """Son `days` gunun 5m mumlari (+ gostergeler icin isinma)."""
        ex = self._exchange()
        now = int(time.time() * 1000)
        since = now - int((days * 24 + warmup_hours) * 3600 * 1000)
        out = []
        guard = 0
        while since < now and guard < 30:
            guard += 1
            batch = ex.fetch_ohlcv(self.symbol, TIMEFRAME, since=since, limit=1000)
            if not batch:
                break
            out.extend(batch)
            last = batch[-1][0]
            if last <= since:
                break
            since = last + TF_MS
            if len(batch) < 1000:
                break
        # tekillestir + sirala; son (kapanmamis) mumu at
        seen = {}
        for c in out:
            seen[int(c[0])] = c
        rows = [seen[k] for k in sorted(seen)]
        if rows and rows[-1][0] + TF_MS > now:
            rows = rows[:-1]
        return rows

    # ------------------------------------------------------ gostergeler
    @staticmethod
    def _context(closes15, i15):
        """Canli MarketAnalyzer ile ayni: 15m, son 24 mum."""
        lo = max(0, i15 - 24 + 1)
        win = closes15[lo:i15 + 1]
        if len(win) < 5:
            return 50.0, 'YATAY', 1.0
        rets = np.diff(win) / win[:-1] * 100
        vol = float(np.std(rets))
        # RSI 14
        rw = closes15[max(0, i15 - 14):i15 + 1]
        if len(rw) >= 15:
            d = np.diff(rw)
            g = np.where(d > 0, d, 0).mean()
            ls = np.where(d < 0, -d, 0).mean()
            rsi = 100.0 if ls == 0 else 100 - 100 / (1 + g / ls)
        else:
            rsi = 50.0
        trend = 'YATAY'
        if len(win) >= 21:
            ma_s = win[-9:].mean()
            ma_l = win[-21:].mean()
            ch = (win[-1] - win[-21]) / win[-21] * 100
            if ma_s > ma_l * 1.005 and ch > 1.0:
                trend = 'YUKSELEN'
            elif ma_s < ma_l * 0.995 and ch < -1.0:
                trend = 'DUSEN'
        return float(rsi), trend, vol

    def _grid_bounds(self, price, range_pct, vol, trend):
        """MarketAnalyzer.calculate_dynamic_grid + _enforce_min_range."""
        base = price * range_pct / 100
        f = 1.0
        if vol > 2.0:
            f = 1.4
        elif vol > 1.2:
            f = 1.2
        elif vol < 0.5:
            f = 0.75
        rng = base * f
        shift = -rng * 0.25 if trend == 'DUSEN' else (rng * 0.25 if trend == 'YUKSELEN' else 0)
        lower = price - rng / 2 + shift
        upper = price + rng / 2 + shift
        if (upper - lower) / lower * 100 < self.min_range:
            mid = (lower + upper) / 2
            half = mid * self.min_range / 100 / 2
            lower, upper = mid - half, mid + half
        return lower, upper

    def _level_count(self, lower, upper, wanted):
        """run_bot._tradeable_level_count ile ayni mantik (adim > komisyon)."""
        required = (self.fee_rate * 2 * 100 + self.min_profit) * 1.05
        n = max(3, int(wanted))
        while n > 3:
            step_pct = (upper - lower) / (n - 1) / lower * 100
            if step_pct >= required:
                break
            n -= 1
        return n

    # ------------------------------------------------------ simulasyon
    def simulate(self, candles, start, end, range_pct, levels, ctx, collect=False, risk=None):
        """
        candles[start:end] uzerinde grid'i KESINTISIZ oynat (pozisyonlar
        kesit sinirlarinda kapanmaz - canlidaki gibi devam eder).
        Donus: her kapanis icin (kapanis_indeksi, net_%) + ozet.
        """
        closes15, map15, ema15 = ctx
        risk = dict(risk or {})
        cool_min = float(risk.get('cooldown_min', self.stop_cooldown_min) or 0)
        hold_h = float(risk.get('max_hold_h', self.max_hold_h) or 0)
        pause_er = float(risk.get('trend_pause_er', self.trend_pause_er) or 0)
        max_pos = int(risk.get('max_positions') or self.max_positions)
        shock_until = 0.0
        pauses = {'trend': 0, 'shock': 0}
        eng = GridEngine()
        eng.quiet = True
        if risk.get('stop_pct') is not None:
            eng.stop_loss_pct = float(risk['stop_pct'])
        eng.spot_mode = not self.futures
        eng.fee_rate = self.fee_rate
        eng.max_open_positions = max_pos
        fee2 = self.fee_rate * 2 * 100
        thr = self.trend_threshold

        closes = []          # (idx, net, reason)
        samples = []
        side_block = {'buy': 0.0, 'sell': 0.0}   # stop sonrasi yon sogumasi
        last_grid = -10 ** 9
        lower = upper = 0.0

        def close(level, px, reason, idx):
            pos = level.position
            entry = float(pos['price'])
            g = ((entry - px) if level.side == 'sell' else (px - entry)) / entry * 100
            net = g - fee2
            closes.append((idx, net, reason))
            if reason == 'STOP' and net < 0 and cool_min > 0:
                side_block[level.side] = candles[idx][0] / 1000.0 + cool_min * 60
            if collect and pos.get('_f') is not None and reason != 'END':
                samples.append({'f': pos['_f'], 'y': 1 if net > 0 else 0,
                                'p': round(net, 4), 's': 'BUY' if level.side == 'buy' else 'SELL',
                                't': int(candles[idx][0])})
            level.position = None

        for i in range(start, end):
            ts, o, h, l, c = candles[i][0], candles[i][1], candles[i][2], candles[i][3], candles[i][4]
            now_s = ts / 1000.0
            i15 = map15[i]
            if i - last_grid >= CANDLES_PER_HOUR:
                rsi, trend, vol = self._context(closes15, i15)
                lower, upper = self._grid_bounds(o, range_pct, vol, trend)
                eng.setup(lower, upper, self._level_count(lower, upper, levels))
                last_grid = i
            path = (o, l, h, c) if c >= o else (o, h, l, c)
            for px in path:
                for lv in eng.stop_hits(px):
                    close(lv, lv.position['stop'], 'STOP', i)
                if hold_h > 0:
                    for lv in eng.held_too_long(hold_h, now=now_s):
                        close(lv, px, 'MAX_HOLD', i)
                acts = eng.update(px, now=now_s)
                for lv in acts['to_close']:
                    if lv.is_open:
                        close(lv, lv.position.get('tp_eff') or lv.position.get('tp') or px, 'TP', i)
                if not acts['to_open']:
                    continue
                # Trend durdurma / ani hareket (canli botla ayni kural)
                if pause_er > 0 or self.shock_pct > 0:
                    if now_s < shock_until:
                        pauses['shock'] += 1
                        continue
                    lo15 = max(0, i15 - self.trend_pause_bars - 1)
                    g = regime.check(closes15[lo15:i15], px, lookback=self.trend_pause_bars,
                                     er_min=pause_er, move_min=self.trend_pause_move,
                                     shock_pct=self.shock_pct)
                    if g['shock'] and self.shock_pause_min > 0:
                        shock_until = now_s + self.shock_pause_min * 60
                        pauses['shock'] += 1
                        continue
                    if g['trend']:
                        pauses['trend'] += 1
                        continue
                open_n = len(eng.get_open_levels())
                ok, _, _ = eng.is_step_profitable()
                # Canli trend filtresi (EMA, 15m): trende karsi acilis yok
                direction = 'flat'
                if self.use_trend_filter and i15 >= self.trend_period and i15 >= 1:
                    e, ep = ema15[i15], ema15[i15 - 1]
                    if px < e * (1 - thr) and e < ep:
                        direction = 'down'
                    elif px > e * (1 + thr) and e > ep:
                        direction = 'up'
                for lv in acts['to_open']:
                    if not ok or open_n >= max_pos or lv.is_open:
                        continue
                    if (direction == 'down' and lv.side == 'buy') or (direction == 'up' and lv.side == 'sell'):
                        continue
                    if side_block.get(lv.side, 0) > now_s:
                        continue
                    eng.open_position(lv, lv.price)
                    lv.position['opened_ts'] = now_s
                    if collect:
                        rsi, trend, vol = self._context(closes15, i15)
                        gp = (lv.price - lower) / (upper - lower) * 100 if upper > lower else 50
                        sig = {'rsi': rsi, 'trend': trend, 'volatility': vol,
                               'signal': 'BUY' if lv.side == 'buy' else 'SELL'}
                        lv.position['_f'] = [round(float(v), 4) for v in
                                             OnlineLearner.extract_features(sig, lv.price, gp)]
                    open_n += 1
        # donem sonu: hala acik pozisyonlar piyasa fiyatindan degerlenir
        last_c = candles[end - 1][4]
        for lv in eng.get_open_levels():
            close(lv, last_c, 'END', end - 1)
        return {'closes': closes, 'samples': samples, 'pauses': pauses}

    @staticmethod
    def _summary(closes):
        n = len(closes)
        eq = peak = dd = 0.0
        for _, net, _ in closes:
            eq += net
            peak = max(peak, eq)
            dd = max(dd, peak - eq)
        wins = sum(1 for _, net, _ in closes if net > 0)
        return {'net_pct': round(sum(x[1] for x in closes), 3), 'trades': n,
                'win_rate': round(wins / n * 100, 1) if n else 0.0, 'max_dd': round(dd, 3),
                'stops': sum(1 for x in closes if x[2] == 'STOP')}

    # ------------------------------------------------------ kesitler
    def _segments(self, candles, first):
        seg_len = int(self.segment_hours * CANDLES_PER_HOUR)
        out = []
        end = len(candles)
        # en yeniden geriye dogru, tam kesitler
        while end - seg_len >= first:
            out.append((end - seg_len, end))
            end -= seg_len
        out.reverse()
        return out

    @staticmethod
    def _regime(candles, a, b):
        closes = np.array([c[4] for c in candles[a:b]], dtype=float)
        ch = (closes[-1] - closes[0]) / closes[0] * 100
        rets = np.diff(closes) / closes[:-1] * 100
        vol = float(np.std(rets)) if len(rets) else 0.0
        hi = max(c[2] for c in candles[a:b])
        lo = min(c[3] for c in candles[a:b])
        rng = (hi - lo) / lo * 100
        if ch > 1.5:
            reg = 'YUKSELEN'
        elif ch < -1.5:
            reg = 'DUSEN'
        else:
            reg = 'YATAY'
        return {'regime': reg, 'change_pct': round(float(ch), 2),
                'vol': round(vol, 3), 'range_pct': round(float(rng), 2)}

    def _build_ctx(self, candles):
        """5m -> 15m kapanislari, her 5m mumun 15m indeksi, 15m EMA."""
        closes15 = []
        map15 = []
        cur = None
        for c in candles:
            b = int(c[0] // (15 * 60 * 1000))
            if cur is None or b != cur:
                closes15.append(c[4])
                cur = b
            else:
                closes15[-1] = c[4]
            map15.append(len(closes15) - 1)
        closes15 = np.array(closes15, dtype=float)
        ema = np.zeros(len(closes15))
        alpha = 2.0 / (self.trend_period + 1)
        for k, v in enumerate(closes15):
            ema[k] = v if k == 0 else ema[k - 1] + alpha * (v - ema[k - 1])
        return closes15, map15, ema

    # ------------------------------------------------------ ana akis
    def recent_check(self, params, hours=24):
        """
        Son `hours` saati verilen ayarla simule et (run() sonrasi, ayni veriyle).
        Canli sonucla karsilastirmak icin: donem sonunda acik kalanlar sayilmaz
        (canlida da henuz kapanmadilar).
        """
        if not self._last_data or not params:
            return None
        candles, ctx = self._last_data
        warm = int(self.warmup_hours * CANDLES_PER_HOUR)
        start = max(warm, len(candles) - int(hours * CANDLES_PER_HOUR))
        if start >= len(candles) - 1:
            return None
        sim = self.simulate(candles, start, len(candles), float(params['range_pct']), int(params['levels']),
                            ctx, risk={k: params[k] for k in RISK_KEYS if params.get(k) is not None})
        closes = [c for c in sim['closes'] if c[2] != 'END']
        tot = self._summary(closes)
        return {'from_ts': int(candles[start][0]), 'to_ts': int(candles[-1][0]),
                'sim_net': tot['net_pct'], 'sim_trades': tot['trades'], 'sim_stops': tot['stops'],
                'sim_win_rate': tot['win_rate']}

    def backtest(self, days, params):
        """
        Panelden istenen tek ayarli geriye donuk test.
        params: range_pct, levels, stop_pct, cooldown_min, max_hold_h (eksikler .env'den).
        """
        t0 = time.time()
        days = max(1, min(30, int(days or 7)))
        p = dict(params or {})
        rp = max(1.0, min(20.0, float(p.get('range_pct') or _cfg('GRID_PERCENT_RANGE', 6.0))))
        lv = max(2, min(12, int(p.get('levels') or _cfg('GRID_LEVELS', 5))))
        risk = {
            'stop_pct': max(0.2, min(20.0, float(p.get('stop_pct') or _cfg('GRID_STOP_LOSS_PCT', 4.0)))),
            'cooldown_min': max(0.0, min(1440.0, float(p.get('cooldown_min', self.stop_cooldown_min) or 0))),
            'max_hold_h': max(0.0, min(168.0, float(p.get('max_hold_h', self.max_hold_h) or 0))),
            'trend_pause_er': max(0.0, min(1.0, float(p.get('trend_pause_er', self.trend_pause_er) or 0))),
            'max_positions': max(1, min(5, int(p.get('max_positions') or self.max_positions))),
        }
        base = {'ran_at': datetime.now().isoformat(timespec='seconds'), 'symbol': self.symbol,
                'days': days, 'params': dict(risk, range_pct=rp, levels=lv), 'fee_rate': self.fee_rate}
        try:
            self.progress = '{0} gunluk grafik indiriliyor'.format(days)
            candles = self.fetch(days, warmup_hours=self.warmup_hours)
            warm = int(self.warmup_hours * CANDLES_PER_HOUR)
            if len(candles) < warm + CANDLES_PER_HOUR * 6:
                return dict(base, ok=False, error='yetersiz mum verisi')
            ctx = self._build_ctx(candles)
            self.progress = 'simule ediliyor'
            sim = self.simulate(candles, warm, len(candles), rp, lv, ctx, risk=risk)
            tot = self._summary(sim['closes'])
            eq, cum, reasons, daily = [], 0.0, {}, {}
            for idx, net, reason in sim['closes']:
                cum += net
                ts = int(candles[idx][0] / 1000)
                eq.append([ts, round(cum, 3)])
                reasons[reason] = reasons.get(reason, 0) + 1
                day = datetime.fromtimestamp(ts, timezone.utc).strftime('%m-%d')
                daily[day] = round(daily.get(day, 0.0) + net, 3)
            first, last = candles[warm][4], candles[-1][4]
            return dict(base, ok=True, duration_s=round(time.time() - t0, 1),
                        summary=tot, equity=eq[-400:], reasons=reasons, pauses=sim.get('pauses'),
                        daily=[[d, v] for d, v in sorted(daily.items())],
                        hold_pct=round((last / first - 1) * 100, 2) if first else 0.0)
        except Exception as exc:  # ag / borsa hatasi
            return dict(base, ok=False, error=str(exc)[:200])
        finally:
            self.progress = ''

    def run(self, current=None):
        """
        current: {'range_pct': float, 'levels': int} - su anki ayar.
        Donus: rapor (dict) + 'samples' (ML icin).
        """
        t0 = time.time()
        current = dict(current or {})
        cur_key = (float(current.get('range_pct') or _cfg('GRID_PERCENT_RANGE', 6.0)),
                   int(current.get('levels') or _cfg('GRID_LEVELS', 5)))
        env_risk = {
            'stop_pct': float(current.get('stop_pct', _cfg('GRID_STOP_LOSS_PCT', 4.0))),
            'cooldown_min': float(current.get('cooldown_min', self.stop_cooldown_min)),
            'max_hold_h': float(current.get('max_hold_h', self.max_hold_h)),
            'trend_pause_er': float(current.get('trend_pause_er', self.trend_pause_er)),
            'max_positions': int(current.get('max_positions') or self.max_positions),
        }
        ranges = sorted(set(self.RANGE_CANDIDATES + [max(self.min_range, cur_key[0])]))
        level_opts = sorted(set(self.LEVEL_CANDIDATES + [cur_key[1]]))

        steps = [d for d in LOOKBACK_STEPS if self.min_days <= d <= self.max_days] or [self.min_days]
        candles, segs, regimes = [], [], []
        reason = ''
        days = steps[0]
        warm = int(self.warmup_hours * CANDLES_PER_HOUR)
        for days in steps:
            self.progress = '{0} gunluk grafik indiriliyor'.format(days)
            candles = self.fetch(days, warmup_hours=self.warmup_hours)
            if len(candles) < warm + CANDLES_PER_HOUR * 12:
                reason = 'yetersiz mum verisi'
                segs = []
                continue
            ctx = self._build_ctx(candles)
            segs = self._segments(candles, warm)
            if not segs:
                continue
            regimes = [self._regime(candles, a, b) for a, b in segs]
            start = segs[0][0]
            base = self.simulate(candles, start, len(candles), cur_key[0], cur_key[1], ctx, risk=env_risk)
            total_trades = len(base['closes'])
            now_reg = regimes[-1]['regime']
            similar = sum(1 for r in regimes if r['regime'] == now_reg)
            if total_trades >= self.min_trades and len(segs) >= 4 and similar >= 2:
                reason = ('{0} gun yeterli: {1} kesit, {2} islem, su anki piyasaya ({3}) '
                          'benzeyen {4} kesit').format(days, len(segs), total_trades, now_reg, similar)
                break
            reason = ('{0} gunde {1} islem / {2} benzer kesit - daha geriye bakildi').format(
                days, total_trades, similar)
        if not segs:
            self.progress = ''
            return {'ok': False, 'error': reason or 'veri yok',
                    'ran_at': datetime.now().isoformat(timespec='seconds')}, []

        ctx = self._build_ctx(candles)
        self._last_data = (candles, ctx)
        now_reg = regimes[-1]['regime']
        k = len(segs)
        start = segs[0][0]
        # agirlik: yakinlik (yeni kesit 1.0, geriye 0.85^n) x benzerlik (ayni rejim 1.5)
        seg_w = [(0.85 ** (k - 1 - j)) * (1.5 if regimes[j]['regime'] == now_reg else 1.0)
                 for j in range(k)]

        def bucket(closes):
            per = [[] for _ in range(k)]
            for item in closes:
                for j, (a, b) in enumerate(segs):
                    if a <= item[0] < b:
                        per[j].append(item)
                        break
            return [self._summary(x) for x in per]

        results = {}

        def evaluate(rp, lv, risk):
            risk = {k: risk[k] for k in RISK_KEYS}
            key = (rp, lv) + tuple(risk[k] for k in RISK_KEYS)
            if key in results:
                return results[key]
            sim = self.simulate(candles, start, len(candles), rp, lv, ctx, risk=risk)
            tot = self._summary(sim['closes'])
            per = bucket(sim['closes'])
            score = sum(per[j]['net_pct'] * seg_w[j] for j in range(k)) - 0.5 * tot['max_dd']
            h = k // 2
            results[key] = dict(tot, range_pct=rp, levels=lv, score=round(score, 3), per=per,
                                **risk,
                                first_half=round(sum(p['net_pct'] for p in per[:h]), 3),
                                second_half=round(sum(p['net_pct'] for p in per[h:]), 3))
            return results[key]

        # 1. asama: grid genisligi x seviye (mevcut risk ayariyla)
        self.progress = '{0} kesit x {1} grid ayari simule ediliyor'.format(k, len(ranges) * len(level_opts))
        for rp in ranges:
            for lv in level_opts:
                evaluate(rp, lv, env_risk)
        min_tr = max(10, self.min_trades // 3)
        pool = [r for r in results.values() if r['trades'] >= min_tr] or list(results.values())
        best_grid = max(pool, key=lambda r: r['score'])
        # 2. asama: en iyi grid icin stop mesafesi x soguma x tutma suresi
        self.progress = 'stop / soguma / tutma suresi deneniyor'
        for st_pct in self.STOP_CANDIDATES:
            for cool in self.COOLDOWN_CANDIDATES:
                for hold in self.HOLD_CANDIDATES:
                    for mp in self.MAXPOS_CANDIDATES:
                        evaluate(best_grid['range_pct'], best_grid['levels'],
                                 {'stop_pct': st_pct, 'cooldown_min': cool, 'max_hold_h': hold,
                                  'trend_pause_er': env_risk['trend_pause_er'], 'max_positions': mp})
        # 3. asama: en iyi risk ayari icin trend durdurma esigi
        self.progress = 'trend durdurma deneniyor'
        pool = [r for r in results.values() if r['trades'] >= min_tr] or list(results.values())
        best_risk = max(pool, key=lambda r: r['score'])
        for er in self.TREND_PAUSE_CANDIDATES:
            evaluate(best_risk['range_pct'], best_risk['levels'],
                     dict({k: best_risk[k] for k in RISK_KEYS}, trend_pause_er=er))
        # 4. asama: bulunan risk ayariyla grid genisligi / seviye yeniden secilir
        # (1. asama .env riskiyle yapildi; stop degisince en iyi grid de degisebilir)
        self.progress = 'grid yeni risk ayariyla tekrar deneniyor'
        pool = [r for r in results.values() if r['trades'] >= min_tr] or list(results.values())
        best_r2 = max(pool, key=lambda r: r['score'])
        for rp in ranges:
            for lv in level_opts:
                evaluate(rp, lv, {k: best_r2[k] for k in RISK_KEYS})

        pool = [r for r in results.values() if r['trades'] >= min_tr] or list(results.values())
        best = max(pool, key=lambda r: r['score'])
        baseline = evaluate(max(self.min_range, cur_key[0]), cur_key[1], env_risk)

        margin = 0.25 + 0.1 * abs(baseline['score'])
        robust = (best['first_half'] > 0 and best['second_half'] > 0) or (
            best['first_half'] >= baseline['first_half'] and best['second_half'] >= baseline['second_half'])
        if best is baseline:
            apply, why = False, 'mevcut ayar zaten en iyisi'
        elif best['net_pct'] <= 0:
            apply, why = False, 'hicbir ayar net kar uretmedi - mevcut ayar korunuyor'
        elif best['score'] < baseline['score'] + margin:
            apply, why = False, 'fark kucuk ({0:+.2f} puan) - mevcut ayar korunuyor'.format(
                best['score'] - baseline['score'])
        elif not robust:
            apply, why = False, ('en iyi ayar donemin iki yarisinda tutarli degil (%{0:+.2f} / %{1:+.2f}) '
                                 '- sansa bagli olabilir, mevcut ayar korunuyor').format(
                best['first_half'], best['second_half'])
        else:
            both_pos = best['first_half'] > 0 and best['second_half'] > 0
            apply, why = True, 'skor {0:+.2f} -> {1:+.2f}, {2} (%{3:+.2f} / %{4:+.2f})'.format(
                baseline['score'], best['score'],
                'iki yarida da karda' if both_pos else 'iki yarida da mevcut ayardan iyi',
                best['first_half'], best['second_half'])

        chosen = best if apply else baseline
        # ML ornekleri: secilen ayarla (botun gercekte oynayacagi)
        self.progress = 'ogrenme ornekleri cikariliyor'
        samples = self.simulate(candles, start, len(candles), chosen['range_pct'], chosen['levels'],
                                ctx, collect=True,
                                risk={x: chosen[x] for x in RISK_KEYS})['samples']

        def _seg_row(j, a, b):
            best_j = max(results.values(), key=lambda r: r['per'][j]['net_pct'])
            ch = chosen['per'][j]
            return dict(regimes[j], **{
                'start': datetime.fromtimestamp(candles[a][0] / 1000, timezone.utc).isoformat(),
                'end': datetime.fromtimestamp(candles[b - 1][0] / 1000, timezone.utc).isoformat(),
                'weight': round(seg_w[j], 2),
                'chosen': {'net_pct': ch['net_pct'], 'trades': ch['trades'], 'win_rate': ch['win_rate']},
                'best': {'range_pct': best_j['range_pct'], 'levels': best_j['levels'],
                         'net_pct': best_j['per'][j]['net_pct']},
            })

        def _strip(r):
            return {x: r[x] for x in ('range_pct', 'levels', 'score', 'net_pct', 'trades',
                                      'win_rate', 'max_dd', 'stops', 'stop_pct', 'cooldown_min',
                                      'max_hold_h', 'trend_pause_er', 'max_positions', 'first_half',
                                      'second_half')}

        top = sorted(results.values(), key=lambda r: r['score'], reverse=True)[:8]
        sim_usdt = self.order_usdt / 100.0
        report = {
            'ok': True,
            'ran_at': datetime.now().isoformat(timespec='seconds'),
            'duration_s': round(time.time() - t0, 1),
            'symbol': self.symbol,
            'timeframe': TIMEFRAME,
            'lookback_days': days,
            'lookback_reason': reason,
            'candles': len(candles),
            'segment_hours': self.segment_hours,
            'current_regime': now_reg,
            'segments': [_seg_row(j, a, b) for j, (a, b) in enumerate(segs)],
            'candidates': [_strip(r) for r in top],
            'best': _strip(best),
            'baseline': _strip(baseline),
            'chosen': _strip(chosen),
            'apply': apply,
            'apply_reason': why,
            'order_usdt': self.order_usdt,
            'chosen_net_usdt': round(chosen['net_pct'] * sim_usdt, 2),
            'sim_trades': len(samples),
            'sim_win_rate': round(sum(s['y'] for s in samples) / len(samples) * 100, 1) if samples else 0.0,
        }
        self.progress = ''
        log.info("[EGITIM] {0} gun / {1} kesit / {2} ayar simule edildi ({3}s). Secilen: "
                 "grid %{4} x {5} seviye, stop %{10}, soguma {11:.0f} dk, tutma {12:.0f} sa, "
                 "net %{6} ({7} islem, kazanma %{8}) - {9}".format(
                     days, k, len(results), report['duration_s'], chosen['range_pct'],
                     chosen['levels'], chosen['net_pct'], chosen['trades'], chosen['win_rate'], why,
                     chosen['stop_pct'], chosen['cooldown_min'], chosen['max_hold_h'])
                 + " , en fazla {0} pozisyon, trend durdurma {1}".format(
                     chosen['max_positions'], chosen['trend_pause_er'] or 'kapali'))
        return report, samples
