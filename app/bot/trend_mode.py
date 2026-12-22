"""
Trend modu: kanal kirilimi + ATR iz suren stop (long ve short).

Kural (saatlik mumlar, sadece KAPANMIS mumlar kullanilir):
  - Kapanis son N mumun en yuksegini gecerse  -> LONG
  - Kapanis son N mumun en dusugunun altina inerse -> SHORT
  - Ters sinyal gelirse pozisyon kapatilir ve ters yone gecilir
  - Stop: giris - k x ATR (long) / giris + k x ATR (short); her kapanan
    mumda kapanis -/+ k x ATR'ye dogru SADECE kar yonunde kaydirilir.
  - Stop borsada STOP_MARKET (closePosition) olarak durur: bot dursa da
    (Hostinger 60 dk limiti) pozisyon korunur.

Neden: 1 yillik ETH/BTC/SOL saatlik veride grid tum ayarlarda zarar
ederken bu kural (N=20, k=2) uc coinde de yili karla kapatti
(kaldiracsiz ETH +%28, BTC +%25, SOL +%21; en kotu dusus %18-32).
Garanti degildir: aylarin yarisi zararli, kazanc az sayida buyuk
trendden gelir. Bu yuzden pozisyon buyuklugu bakiye kadar tutulur.
"""
import time
from datetime import datetime, timezone

from bot.logger import log

STATE_KEY = 'trend_position'


def ema_series(values, n):
    if not values:
        return []
    k = 2.0 / (n + 1)
    out = [float(values[0])]
    for v in values[1:]:
        out.append(out[-1] + k * (float(v) - out[-1]))
    return out


def atr_series(candles, n=14):
    """Backtest ile ayni: gercek araligin EMA'si."""
    if not candles:
        return []
    tr = [float(candles[0][2]) - float(candles[0][3])]
    for i in range(1, len(candles)):
        h, lo, pc = float(candles[i][2]), float(candles[i][3]), float(candles[i - 1][4])
        tr.append(max(h - lo, abs(h - pc), abs(lo - pc)))
    return ema_series(tr, n)


def channel_signal(candles, n):
    """Son KAPANMIS mumun kanal sinyali: 1 long, -1 short, 0 yok."""
    if len(candles) < n + 1:
        return 0, None, None
    prev = candles[-n - 1:-1]
    hh = max(float(c[2]) for c in prev)
    ll = min(float(c[3]) for c in prev)
    close = float(candles[-1][4])
    if close > hh:
        return 1, hh, ll
    if close < ll:
        return -1, hh, ll
    return 0, hh, ll


class TrendTrader:

    def __init__(self, exchange, symbol, db=None, channel=20, atr_mult=2.0, atr_period=14,
                 timeframe='1h', fee_rate=0.0005, notify=None, record_trade=None):
        self.ex = exchange
        self.symbol = symbol
        self.db = db
        self.channel = max(5, int(channel))
        self.k = max(0.5, float(atr_mult))
        self.atr_period = max(2, int(atr_period))
        self.timeframe = timeframe
        self.tf_ms = self._tf_ms(timeframe)
        self.fee_rate = float(fee_rate)
        self.notify = notify
        self.record_trade = record_trade
        self.pos = None            # {'side','amount','entry','stop','opened_ts','entry_bar_ts'}
        self.last_bar_ts = 0
        self.last_info = {}
        self.last_event = ''
        self._candles = []
        self._candles_at = 0.0
        self._sync_at = 0.0
        self._stop_at = 0.0
        self._load()

    # ------------------------------------------------------------------
    @staticmethod
    def _tf_ms(tf):
        unit = {'m': 60, 'h': 3600, 'd': 86400}.get(str(tf)[-1:], 3600)
        try:
            return int(str(tf)[:-1]) * unit * 1000
        except ValueError:
            return 3600 * 1000

    def _load(self):
        if not self.db:
            return
        try:
            data = self.db.get_model_state(STATE_KEY) or {}
        except Exception:
            data = {}
        if not isinstance(data, dict):
            return
        if data.get('symbol') and data.get('symbol') != self.symbol:
            return
        pos = data.get('pos')
        if isinstance(pos, dict) and pos.get('side') in ('long', 'short') and pos.get('entry'):
            self.pos = pos
        try:
            self.last_bar_ts = int(data.get('last_bar_ts') or 0)
        except (TypeError, ValueError):
            self.last_bar_ts = 0

    def _save(self):
        if not self.db:
            return
        try:
            self.db.set_model_state(STATE_KEY, {'symbol': self.symbol, 'pos': self.pos,
                                                'last_bar_ts': self.last_bar_ts})
        except Exception as e:
            log.warning("[TREND] Durum kaydedilemedi: {0}".format(e))

    def has_position(self):
        return bool(self.pos)

    # ------------------------------------------------------------------
    def _closed_candles(self, now_ms):
        """Kapanmis mumlar (60 sn onbellek)."""
        if time.time() - self._candles_at > 60 or not self._candles:
            try:
                rows = self.ex.get_ohlcv(self.symbol, self.timeframe, 200) or []
            except Exception as e:
                log.warning("[TREND] Mum verisi alinamadi: {0}".format(e))
                rows = []
            if rows:
                self._candles = rows
                self._candles_at = time.time()
        return [c for c in self._candles if int(c[0]) + self.tf_ms <= now_ms]

    def _net(self):
        try:
            return self.ex.get_net_position()
        except Exception:
            return None

    def _amount_for(self, notional, price):
        amount = float(notional) / float(price)
        adj = getattr(self.ex, 'adjust_amount_to_minimum', None)
        if callable(adj):
            new_amount, _ = adj(amount, price)
            if new_amount > 0:
                amount = new_amount
        rs = getattr(self.ex, '_round_step', None)
        if callable(rs):
            amount = rs(amount, price)
        return amount

    def _fill_price(self, order, fallback):
        for key in ('average', 'price'):
            try:
                v = float((order or {}).get(key) or 0)
            except (TypeError, ValueError):
                v = 0.0
            if v > 0:
                return v
        return float(fallback)

    # ------------------------------------------------------------------
    def _open(self, side, price, notional, bar_ts, atr):
        amount = self._amount_for(notional, price)
        if amount <= 0:
            return False
        order_side = 'buy' if side == 'long' else 'sell'
        try:
            order = self.ex.create_order(self.symbol, order_side, amount, price, 'market')
        except Exception as e:
            log.error("[TREND] Acilis emri hatasi: {0}".format(e))
            return False
        status = str((order or {}).get('status') or '').lower()
        filled = float((order or {}).get('filled') or 0) or (
            amount if status in ('filled', 'closed') else 0)
        if not order or filled <= 0:
            log.warning("[TREND] Acilis emri dolmadi ({0})".format(status or 'yok'))
            return False
        entry = self._fill_price(order, price)
        stop = entry - self.k * atr if side == 'long' else entry + self.k * atr
        self.pos = {'side': side, 'amount': round(filled, 8), 'entry': round(entry, 4),
                    'stop': round(stop, 4), 'opened_ts': int(time.time() * 1000),
                    'entry_bar_ts': int(bar_ts) + self.tf_ms}
        self._save()
        self._stop_at = 0.0
        msg = "[TREND] {0} ACILDI {1} @ {2:.2f} | stop {3:.2f} (ATR {4:.2f})".format(
            side.upper(), self.pos['amount'], entry, stop, atr)
        log.info(msg)
        self.last_event = msg
        self._record(order_side, entry, filled, 0.0, 'TREND_{0}'.format(side.upper()), False)
        self._notify("Trend: {0} acildi\n{1} @ {2:.2f}\nStop {3:.2f}".format(
            side.upper(), self.pos['amount'], entry, stop))
        return True

    def _close(self, price, reason, already_flat=False):
        pos = self.pos
        if not pos:
            return True
        close_side = 'sell' if pos['side'] == 'long' else 'buy'
        exit_px = float(price)
        amount = float(pos['amount'])
        if not already_flat:
            try:
                res = self.ex.close_position_order(close_side, amount, price)
            except Exception as e:
                log.error("[TREND] Kapatma hatasi: {0}".format(e))
                return False
            if not res.get('ok') and not res.get('already_flat'):
                log.error("[TREND] Pozisyon kapatilamadi ({0})".format(res.get('status')))
                return False
            if res.get('filled'):
                amount = float(res['filled'])
            exit_px = self._fill_price(res.get('order'), price)
        entry = float(pos['entry'])
        sign = 1 if pos['side'] == 'long' else -1
        gross = sign * (exit_px - entry) * amount
        net = gross - (entry + exit_px) * amount * self.fee_rate
        pct = sign * (exit_px / entry - 1) * 100
        msg = "[TREND] {0} KAPANDI ({1}) @ {2:.2f} | giris {3:.2f} | %{4:+.2f} | net ${5:+.3f}".format(
            pos['side'].upper(), reason, exit_px, entry, pct, net)
        log.info(msg)
        self.last_event = msg
        self._record(close_side, exit_px, amount, net, reason, True, pct)
        self._notify("Trend: {0} kapandi ({1})\n{2:.2f} -> {3:.2f}\nNet ${4:+.3f}".format(
            pos['side'].upper(), reason, entry, exit_px, net))
        self.pos = None
        self._save()
        try:
            if hasattr(self.ex, 'cancel_stops'):
                self.ex.cancel_stops()
        except Exception:
            pass
        return True

    def _record(self, side, price, amount, profit, reason, closed, pct=0.0):
        trade = {'time': datetime.now().strftime('%H:%M:%S'), 'side': side,
                 'price': round(float(price), 2), 'amount': round(float(amount), 8),
                 'cost': round(float(price) * float(amount), 2), 'profit': round(float(profit), 4),
                 'profit_pct': round(float(pct), 4), 'reason': reason, 'closed': bool(closed),
                 'symbol': self.symbol}
        if self.db:
            try:
                self.db.add_bot_trade(trade)
            except Exception as e:
                log.warning("[TREND] Islem kaydedilemedi: {0}".format(e))
        if callable(self.record_trade):
            try:
                self.record_trade(trade)
            except Exception:
                pass

    def _notify(self, text):
        if callable(self.notify):
            try:
                self.notify(text)
            except Exception:
                pass

    # ------------------------------------------------------------------
    def _reconcile(self, price):
        """Borsadaki gercek pozisyonla esitle (15 sn'de bir)."""
        if time.time() - self._sync_at < 15:
            return
        self._sync_at = time.time()
        net = self._net()
        if net is None:
            return
        if self.pos and abs(net) < 1e-9:
            if time.time() * 1000 - int(self.pos.get('opened_ts') or 0) < 30000:
                return            # yeni acildi, borsa henuz yansitmamis olabilir
            # Borsada pozisyon yok: stop (borsada) tetiklendi
            stop = float(self.pos.get('stop') or price)
            self._close(stop, 'TREND_STOP', already_flat=True)
            return
        if not self.pos and abs(net) > 1e-9:
            # Sahipsiz pozisyon (or. eski surecten): sahiplen ve stop koy
            atr = self.last_info.get('atr') or 0
            side = 'long' if net > 0 else 'short'
            entry = float(price)
            try:
                p = (self.ex.get_positions(strict=True) or [{}])[0]
                entry = float(p.get('entry_price') or price)
            except Exception:
                pass
            if atr <= 0:
                atr = entry * 0.01
            stop = entry - self.k * atr if side == 'long' else entry + self.k * atr
            self.pos = {'side': side, 'amount': abs(net), 'entry': round(entry, 4),
                        'stop': round(stop, 4), 'opened_ts': int(time.time() * 1000),
                        'entry_bar_ts': 0}
            self._save()
            self._stop_at = 0.0
            log.warning("[TREND] Borsadaki {0} {1} pozisyonu sahiplenildi, stop {2:.2f}".format(
                side.upper(), abs(net), stop))
            return
        if self.pos:
            side_ok = (net > 0) == (self.pos['side'] == 'long')
            if not side_ok:
                log.warning("[TREND] Borsadaki yon farkli (net {0}) - kayit borsaya gore duzeltiliyor".format(net))
                self.pos['side'] = 'long' if net > 0 else 'short'
            if abs(abs(net) - float(self.pos['amount'])) > 1e-9:
                self.pos['amount'] = abs(net)
            if not side_ok:
                self._save()

    def _maintain_stop(self, price):
        if not self.pos:
            return
        stop = float(self.pos['stop'])
        long_ = self.pos['side'] == 'long'
        # Yedek: borsa stopu calismadiysa bot kapatir
        if (long_ and price <= stop) or (not long_ and price >= stop):
            log.warning("[TREND] Fiyat stopu gecti ({0:.2f} / {1:.2f}) - kapatiliyor".format(price, stop))
            self._close(price, 'TREND_STOP')
            return
        if time.time() - self._stop_at < 60 or not hasattr(self.ex, 'ensure_stop_at'):
            return
        self._stop_at = time.time()
        res = self.ex.ensure_stop_at('sell' if long_ else 'buy', stop)
        if res.get('status') == 'breached':
            self._close(price, 'TREND_STOP')

    # ------------------------------------------------------------------
    def step(self, price, notional, allow_open=True, now_ms=None):
        """Her dongude cagrilir."""
        now_ms = int(now_ms or time.time() * 1000)
        price = float(price)
        candles = self._closed_candles(now_ms)
        if len(candles) >= self.channel + 2:
            atr = atr_series(candles, self.atr_period)[-1]
            sig, hh, ll = channel_signal(candles, self.channel)
            nxt = candles[-self.channel:]
            self.last_info = {'atr': round(atr, 4), 'high': hh, 'low': ll,
                              'next_high': max(float(c[2]) for c in nxt),
                              'next_low': min(float(c[3]) for c in nxt),
                              'bar_ts': int(candles[-1][0]), 'close': float(candles[-1][4]),
                              'signal': sig}
        else:
            atr, sig = 0.0, 0
        self._reconcile(price)

        bar_ts = int(candles[-1][0]) if candles else 0
        if bar_ts and bar_ts > self.last_bar_ts and atr > 0:
            # Sinyale sadece mum yeni kapandiysa uyulur (bot uzun sure
            # kapali kalip gec kalirsa eski kirilima gec girilmez)
            fresh = now_ms - (bar_ts + self.tf_ms) < 30 * 60 * 1000
            self.last_bar_ts = bar_ts
            close = float(candles[-1][4])
            # 1) Iz suren stop (sadece kar yonunde)
            if self.pos and bar_ts >= int(self.pos.get('entry_bar_ts') or 0):
                if self.pos['side'] == 'long':
                    ns = max(float(self.pos['stop']), close - self.k * atr)
                else:
                    ns = min(float(self.pos['stop']), close + self.k * atr)
                if abs(ns - float(self.pos['stop'])) > 1e-9:
                    log.info("[TREND] Stop kaydirildi {0:.2f} -> {1:.2f}".format(
                        float(self.pos['stop']), ns))
                    self.pos['stop'] = round(ns, 4)
                    self._stop_at = 0.0
            # 2) Sinyal
            want = 'long' if sig > 0 else ('short' if sig < 0 else None)
            if want and fresh:
                if self.pos and self.pos['side'] != want:
                    if self._close(price, 'TREND_FLIP') and allow_open:
                        self._open(want, price, notional, bar_ts, atr)
                elif not self.pos and allow_open:
                    self._open(want, price, notional, bar_ts, atr)
            self._save()

        self._maintain_stop(price)

    def close_now(self, price, reason='MANUAL'):
        return self._close(price, reason)

    def status(self, price=None):
        info = dict(self.last_info)
        out = {'enabled': True, 'channel': self.channel, 'atr_mult': self.k,
               'timeframe': self.timeframe, 'last_event': self.last_event,
               'atr': info.get('atr'), 'high': info.get('next_high'), 'low': info.get('next_low'),
               'last_bar': (datetime.fromtimestamp(info['bar_ts'] / 1000, timezone.utc).isoformat()
                            if info.get('bar_ts') else None),
               'position': None}
        if self.pos:
            p = dict(self.pos)
            if price:
                sign = 1 if p['side'] == 'long' else -1
                p['pnl_pct'] = round(sign * (float(price) / float(p['entry']) - 1) * 100, 2)
            out['position'] = p
        return out
