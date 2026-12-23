"""
Trend modu: kanal kirilimi + ATR iz suren stop (long ve short).

Kural (saatlik mumlar, sadece KAPANMIS mumlar kullanilir):
  - Kapanis son N mumun en yuksegini gecerse  -> LONG
  - Kapanis son N mumun en dusugunun altina inerse -> SHORT
  - Ters sinyal gelirse pozisyon kapatilir ve ters yone gecilir
  - Stop: giris - k x ATR (long) / giris + k x ATR (short); her kapanan
    mumda kapanis -/+ k x ATR'ye dogru SADECE kar yonunde kaydirilir.
    trail_minutes < 60 ise saat icinde de (orn. 15 dk'da bir) kapanan
    alt-mumun kapanisi -/+ k x ATR(1s) ile kaydirilir.
  - Basabas: fiyat girisin breakeven_atr x ATR ilerisine gelince stop
    giris + komisyona cekilir (karli islem zarara donmez).
  - Kar kilidi: kar (kapanisa gore) lock_after_atr x ATR'yi gecince stop
    en az giris + lock_pct x kar olur (orn. %50: giris ile fiyatin ortasi).
  - Kar hedefi: fiyat girisin take_profit_pct kadar karina gelince pozisyon
    kapatilir (0 = kapali).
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


class _TagLog:
    """Ek coinlerin log satirlarina coin adini ekler: [TREND] -> [TREND ETH]."""

    def __init__(self, tag):
        self.tag = tag

    def _m(self, msg):
        if self.tag and isinstance(msg, str):
            return msg.replace('[TREND]', '[TREND {0}]'.format(self.tag), 1)
        return msg

    def debug(self, msg, *a, **k):
        log.debug(self._m(msg), *a, **k)

    def info(self, msg, *a, **k):
        log.info(self._m(msg), *a, **k)

    def warning(self, msg, *a, **k):
        log.warning(self._m(msg), *a, **k)

    def error(self, msg, *a, **k):
        log.error(self._m(msg), *a, **k)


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
                 timeframe='1h', fee_rate=0.0005, notify=None, record_trade=None,
                 max_dd_pct=35.0, daily_loss_pct=10.0, dd_pause_h=24.0,
                 trail_minutes=60, breakeven_atr=0.0, lock_pct=0.0, lock_after_atr=2.0,
                 take_profit_pct=0.0, state_key=None, label=None):
        self.ex = exchange
        self.symbol = symbol
        # Ek coinler (ETH, SOL...) kendi kayit anahtariyla saklanir; ana coin eski anahtarla
        self.state_key = state_key or STATE_KEY
        self.label = label or ''
        self.log = _TagLog(self.label)
        self.db = db
        self.channel = max(5, int(channel))
        self.k = max(0.5, float(atr_mult))
        self.atr_period = max(2, int(atr_period))
        self.timeframe = timeframe
        self.tf_ms = self._tf_ms(timeframe)
        self.fee_rate = float(fee_rate)
        # Saat ici iz suren stop (0 = kapali, sadece mum kapanisinda)
        tm = int(trail_minutes or 0)
        self.trail_ms = tm * 60000 if 0 < tm * 60000 < self.tf_ms and self.tf_ms % (tm * 60000) == 0 else 0
        self.be_atr = max(0.0, float(breakeven_atr or 0))
        # Kar kilidi (0 = kapali): kar >= lock_after x ATR olunca stop >= giris + lock_pct x kar
        self.lock_pct = min(0.9, max(0.0, float(lock_pct or 0)))
        self.lock_after = max(0.0, float(lock_after_atr or 0))
        # Sabit kar hedefi (fiyat yuzdesi, 0 = kapali)
        self.tp = max(0.0, float(take_profit_pct or 0)) / 100.0
        self._trail_slot = 0
        self._trail_tries = (0, 0)
        self.notify = notify
        self.record_trade = record_trade
        # Guvenlik (bakiyeden degil ISLEM K/Z'sinden olculur: cuzdan
        # transferi / para ekleme-cekme yanlis alarm vermez)
        self.max_dd_pct = float(max_dd_pct or 0)
        self.daily_loss_pct = float(daily_loss_pct or 0)
        self.dd_pause_h = float(dd_pause_h or 0)
        self.pnl_total = 0.0       # trend islemlerinin toplam net K/Z'si ($)
        self.pnl_peak = 0.0
        self.day = ''
        self.day_pnl = 0.0
        self.dd_block_until = 0.0
        self.last_block = None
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
            data = self.db.get_model_state(self.state_key) or {}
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
            self.pnl_total = float(data.get('pnl_total') or 0)
            self.pnl_peak = float(data.get('pnl_peak') or 0)
            self.day = str(data.get('day') or '')
            self.day_pnl = float(data.get('day_pnl') or 0)
            self.dd_block_until = float(data.get('dd_block_until') or 0)
        except (TypeError, ValueError):
            self.last_bar_ts = 0

    def _save(self):
        if not self.db:
            return
        try:
            self.db.set_model_state(self.state_key, {
                'symbol': self.symbol, 'pos': self.pos, 'last_bar_ts': self.last_bar_ts,
                'pnl_total': round(self.pnl_total, 6), 'pnl_peak': round(self.pnl_peak, 6),
                'day': self.day, 'day_pnl': round(self.day_pnl, 6),
                'dd_block_until': self.dd_block_until})
        except Exception as e:
            self.log.warning("[TREND] Durum kaydedilemedi: {0}".format(e))

    def has_position(self):
        return bool(self.pos)

    # ------------------------------------------------------------------
    def _closed_candles(self, now_ms):
        """Kapanmis mumlar (60 sn onbellek)."""
        if time.time() - self._candles_at > 60 or not self._candles:
            try:
                rows = self.ex.get_ohlcv(self.symbol, self.timeframe, 200) or []
            except Exception as e:
                self.log.warning("[TREND] Mum verisi alinamadi: {0}".format(e))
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
            self.log.error("[TREND] Acilis emri hatasi: {0}".format(e))
            return False
        status = str((order or {}).get('status') or '').lower()
        filled = float((order or {}).get('filled') or 0) or (
            amount if status in ('filled', 'closed') else 0)
        if not order or filled <= 0:
            self.log.warning("[TREND] Acilis emri dolmadi ({0})".format(status or 'yok'))
            return False
        entry = self._fill_price(order, price)
        stop = entry - self.k * atr if side == 'long' else entry + self.k * atr
        self.pos = {'side': side, 'amount': round(filled, 8), 'entry': round(entry, 4),
                    'stop': round(stop, 4), 'opened_ts': int(time.time() * 1000),
                    'entry_bar_ts': int(bar_ts) + self.tf_ms, 'atr0': round(float(atr), 4),
                    'be': False}
        self._save()
        self._stop_at = 0.0
        msg = "[TREND] {0} ACILDI {1} @ {2:.2f} | stop {3:.2f} (ATR {4:.2f})".format(
            side.upper(), self.pos['amount'], entry, stop, atr)
        self.log.info(msg)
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
                self.log.error("[TREND] Kapatma hatasi: {0}".format(e))
                return False
            if not res.get('ok') and not res.get('already_flat'):
                self.log.error("[TREND] Pozisyon kapatilamadi ({0})".format(res.get('status')))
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
        self.log.info(msg)
        self.last_event = msg
        self._record(close_side, exit_px, amount, net, reason, True, pct)
        self._notify("Trend: {0} kapandi ({1})\n{2:.2f} -> {3:.2f}\nNet ${4:+.3f}".format(
            pos['side'].upper(), reason, entry, exit_px, net))
        self._add_pnl(net)
        self.pos = None
        self._save()
        try:
            if hasattr(self.ex, 'cancel_stops'):
                self.ex.cancel_stops()
        except Exception:
            pass
        return True

    @staticmethod
    def _today():
        return datetime.now(timezone.utc).strftime('%Y-%m-%d')

    def _add_pnl(self, net):
        today = self._today()
        if self.day != today:
            self.day, self.day_pnl = today, 0.0
        self.day_pnl += float(net)
        self.pnl_total += float(net)
        self.pnl_peak = max(self.pnl_peak, self.pnl_total)

    def block_reason(self, equity):
        """Yeni pozisyon acmayi engelleyen guvenlik kurali (yoksa None)."""
        now = time.time()
        try:
            equity = float(equity or 0)
        except (TypeError, ValueError):
            equity = 0.0
        if self.day != self._today():
            self.day, self.day_pnl = self._today(), 0.0
        reason = None
        if self.dd_block_until:
            if now < self.dd_block_until:
                reason = 'Trend: buyuk dusus molasi ({0:.0f} dk kaldi)'.format(
                    (self.dd_block_until - now) / 60)
            else:
                # Mola bitti: zirve bugunku seviyeye cekilir, yeniden baslar
                self.dd_block_until = 0.0
                self.pnl_peak = self.pnl_total
                self._save()
                self.log.info("[TREND] Dusus molasi bitti - islemlere devam")
        if reason is None and self.max_dd_pct > 0 and equity > 0:
            dd_usd = self.pnl_peak - self.pnl_total
            base = equity + max(dd_usd, 0.0)
            dd_pct = dd_usd / base * 100 if base > 0 else 0.0
            if dd_pct >= self.max_dd_pct:
                self.dd_block_until = now + self.dd_pause_h * 3600
                self._save()
                reason = 'Trend: islem zararindan dusus %{0:.1f} (limit %{1:.0f})'.format(
                    dd_pct, self.max_dd_pct)
                self.log.error("[TREND] Dusus %{0:.1f} >= %{1:.0f} - {2:.0f} saat yeni pozisyon yok".format(
                    dd_pct, self.max_dd_pct, self.dd_pause_h))
                self._notify("Trend: dusus %{0:.1f} - {1:.0f} saat yeni pozisyon acilmayacak".format(
                    dd_pct, self.dd_pause_h))
        if reason is None and self.daily_loss_pct > 0 and equity > 0 and \
                self.day_pnl <= -equity * self.daily_loss_pct / 100.0:
            reason = 'Trend: gunluk zarar limiti (${0:.2f}, bakiyenin %{1:.0f}u)'.format(
                -self.day_pnl, self.daily_loss_pct)
        if reason != self.last_block and reason:
            self.log.warning("[TREND] Yeni pozisyon engellendi: {0}".format(reason))
        self.last_block = reason
        return reason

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
                self.log.warning("[TREND] Islem kaydedilemedi: {0}".format(e))
        if callable(self.record_trade):
            try:
                self.record_trade(trade)
            except Exception:
                pass

    def _notify(self, text):
        if callable(self.notify):
            try:
                self.notify('[{0}] {1}'.format(self.label, text) if self.label else text)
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
                        'entry_bar_ts': 0, 'atr0': round(float(atr), 4), 'be': False,
                        'entry_synced': True}
            self._save()
            self._stop_at = 0.0
            self.log.warning("[TREND] Borsadaki {0} {1} pozisyonu sahiplenildi, stop {2:.2f}".format(
                side.upper(), abs(net), stop))
            return
        if self.pos:
            side_ok = (net > 0) == (self.pos['side'] == 'long')
            if not side_ok:
                self.log.warning("[TREND] Borsadaki yon farkli (net {0}) - kayit borsaya gore duzeltiliyor".format(net))
                self.pos['side'] = 'long' if net > 0 else 'short'
            if abs(abs(net) - float(self.pos['amount'])) > 1e-9:
                self.pos['amount'] = abs(net)
            if not side_ok:
                self._save()
            if not self.pos.get('entry_synced'):
                self._sync_entry()

    def _sync_entry(self):
        """Borsadaki ortalama giris fiyatini bir kez al (emir yaniti cogu zaman
        ortalama fiyat icermiyor): K/Z ve basabas stop gercek girise gore olsun."""
        tries = int(self.pos.get('entry_sync_tries') or 0)
        if tries >= 5 or not hasattr(self.ex, 'get_positions'):
            return
        self.pos['entry_sync_tries'] = tries + 1
        try:
            rows = self.ex.get_positions(strict=True) or []
        except Exception:
            return
        for p in rows:
            if p.get('side') != self.pos['side']:
                continue
            e = float(p.get('entry_price') or 0)
            if e > 0:
                old = float(self.pos['entry'])
                if abs(e - old) > old * 1e-6:
                    self.log.info("[TREND] Giris fiyati borsaya gore duzeltildi {0:.2f} -> {1:.2f}".format(old, e))
                self.pos['entry'] = round(e, 4)
                self.pos['entry_synced'] = True
                self._save()
            return

    def _trail_intrabar(self, now_ms):
        """Saat icinde (trail_minutes'ta bir) iz suren stop: son kapanan alt-mumun
        kapanisi -/+ k x ATR (son kapanan saatlik mumun ATR'si). Sadece kar yonunde."""
        if not self.pos or not self.trail_ms:
            return
        slot = now_ms - now_ms % self.trail_ms
        if slot <= self._trail_slot:
            return
        top = slot % self.tf_ms == 0
        if top and self.lock_pct <= 0:
            self._trail_slot = slot       # saat basi: saatlik mum kapanisi zaten kaydiriyor
            return
        bar_ts = slot - self.trail_ms
        opened = int(self.pos.get('opened_ts') or 0)
        atr = float(self.last_info.get('atr') or 0)
        if atr <= 0 or bar_ts < opened - opened % self.trail_ms:
            self._trail_slot = slot
            return
        # Ayni dilim icin en fazla 5 deneme (borsa mumu hemen yansitmayabilir)
        tslot, tries = self._trail_tries
        tries = tries + 1 if tslot == slot else 1
        self._trail_tries = (slot, tries)
        if tries >= 5:
            self._trail_slot = slot
        try:
            rows = self.ex.get_ohlcv(self.symbol, '{0}m'.format(self.trail_ms // 60000), 3) or []
        except Exception as e:
            self.log.debug("[TREND] Alt-mum alinamadi: {0}".format(e))
            return
        bar = next((r for r in rows if int(r[0]) == bar_ts), None)
        if bar is None:
            return
        self._trail_slot = slot
        close = float(bar[4])
        stop = float(self.pos['stop'])
        long_ = self.pos['side'] == 'long'
        ns = stop
        if not top:                       # saat basinda ATR izi saatlik kapanista yapildi
            t = close - self.k * atr if long_ else close + self.k * atr
            ns = max(ns, t) if long_ else min(ns, t)
        lk = self._lock_level(close)
        if lk is not None:
            ns = max(ns, lk) if long_ else min(ns, lk)
        if abs(ns - stop) > 1e-9:
            self.log.info("[TREND] Stop kaydirildi ({0} dk{1}) {2:.2f} -> {3:.2f}".format(
                self.trail_ms // 60000, ', kar kilidi' if lk is not None and abs(ns - lk) < 1e-9 else '', stop, ns))
            self.pos['stop'] = round(ns, 4)
            self._stop_at = 0.0
            if lk is not None:
                self._lock_note(ns)
            self._save()

    def _check_take_profit(self, price):
        """Kar hedefi: fiyat girisin tp kadar karina geldiyse pozisyonu kapat."""
        p = self.pos
        if not p or self.tp <= 0:
            return False
        entry = float(p['entry'])
        long_ = p['side'] == 'long'
        target = entry * (1 + self.tp) if long_ else entry * (1 - self.tp)
        if (long_ and price < target) or (not long_ and price > target):
            return False
        self.log.info("[TREND] Kar hedefi: fiyat {0:.2f} (giris {1:.2f} {2}%{3:g}) - kapatiliyor".format(
            price, entry, '+' if long_ else '-', self.tp * 100))
        return self._close(price, 'TREND_TP')

    def _lock_level(self, close):
        """Kar kilidi seviyesi: kar >= lock_after x ATR(giris) ise giris + lock_pct x kar.
        Devrede degilse None."""
        p = self.pos
        if not p or self.lock_pct <= 0:
            return None
        atr0 = float(p.get('atr0') or self.last_info.get('atr') or 0)
        entry = float(p['entry'])
        sign = 1 if p['side'] == 'long' else -1
        g = sign * (float(close) - entry)
        if atr0 <= 0 or g <= 0 or g < self.lock_after * atr0:
            return None
        return entry + sign * self.lock_pct * g

    def _lock_note(self, ns):
        """Kar kilidi ilk kez devreye girince bildir (sonraki kaydirmalar sadece log)."""
        if self.pos.get('lock_on'):
            return
        self.pos['lock_on'] = True
        msg = "[TREND] Kar kilidi devrede: stop {0:.2f} (karin %{1:.0f}'i korunuyor)".format(ns, self.lock_pct * 100)
        self.log.info(msg)
        self.last_event = msg
        self._notify("Trend: kar kilidi devrede - stop {0:.2f}, karin %{1:.0f}'i korunuyor".format(
            ns, self.lock_pct * 100))

    def _check_breakeven(self, price):
        """Fiyat girisin be_atr x ATR ilerisine geldiyse stopu giris + komisyona cek."""
        p = self.pos
        if not p or self.be_atr <= 0 or p.get('be'):
            return
        atr0 = float(p.get('atr0') or self.last_info.get('atr') or 0)
        if atr0 <= 0:
            return
        entry = float(p['entry'])
        long_ = p['side'] == 'long'
        trigger = entry + self.be_atr * atr0 if long_ else entry - self.be_atr * atr0
        if (long_ and price < trigger) or (not long_ and price > trigger):
            return
        off = 2 * (self.fee_rate + 0.0002)      # giris + cikis komisyonu + kayma payi
        be = entry * (1 + off) if long_ else entry * (1 - off)
        stop = float(p['stop'])
        ns = max(stop, be) if long_ else min(stop, be)
        p['be'] = True
        if abs(ns - stop) > 1e-9:
            msg = "[TREND] Basabas: fiyat {0:.2f} (giris + {1:g} ATR) - stop {2:.2f} -> {3:.2f}".format(
                price, self.be_atr, stop, ns)
            self.log.info(msg)
            self.last_event = msg
            p['stop'] = round(ns, 4)
            self._stop_at = 0.0
            self._notify("Trend: stop girise cekildi ({0:.2f}) - bu islem artik zararla kapanmaz".format(ns))
        self._save()

    def _maintain_stop(self, price):
        if not self.pos:
            return
        stop = float(self.pos['stop'])
        long_ = self.pos['side'] == 'long'
        # Yedek: borsa stopu calismadiysa bot kapatir
        if (long_ and price <= stop) or (not long_ and price >= stop):
            self.log.warning("[TREND] Fiyat stopu gecti ({0:.2f} / {1:.2f}) - kapatiliyor".format(price, stop))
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
                lk = self._lock_level(close)
                if lk is not None:
                    ns = max(ns, lk) if self.pos['side'] == 'long' else min(ns, lk)
                if abs(ns - float(self.pos['stop'])) > 1e-9:
                    self.log.info("[TREND] Stop kaydirildi {0:.2f} -> {1:.2f}{2}".format(
                        float(self.pos['stop']), ns, ' (kar kilidi)' if lk is not None and abs(ns - lk) < 1e-9 else ''))
                    self.pos['stop'] = round(ns, 4)
                    self._stop_at = 0.0
                    if lk is not None:
                        self._lock_note(ns)
            # 2) Sinyal
            want = 'long' if sig > 0 else ('short' if sig < 0 else None)
            if want and fresh:
                if self.pos and self.pos['side'] != want:
                    if self._close(price, 'TREND_FLIP') and allow_open:
                        self._open(want, price, notional, bar_ts, atr)
                elif not self.pos and allow_open:
                    self._open(want, price, notional, bar_ts, atr)
            self._save()

        self._trail_intrabar(now_ms)
        self._check_take_profit(price)
        self._check_breakeven(price)
        self._maintain_stop(price)

    def close_now(self, price, reason='MANUAL'):
        return self._close(price, reason)

    def status(self, price=None):
        info = dict(self.last_info)
        out = {'enabled': True, 'channel': self.channel, 'atr_mult': self.k,
               'timeframe': self.timeframe, 'last_event': self.last_event,
               'trail_minutes': (self.trail_ms or self.tf_ms) // 60000, 'breakeven_atr': self.be_atr,
               'lock_pct': self.lock_pct, 'lock_after_atr': self.lock_after,
               'take_profit_pct': round(self.tp * 100, 4),
               'limits': {'daily_loss_pct': self.daily_loss_pct, 'max_dd_pct': self.max_dd_pct},
               'atr': info.get('atr'), 'high': info.get('next_high'), 'low': info.get('next_low'),
               'last_bar': (datetime.fromtimestamp(info['bar_ts'] / 1000, timezone.utc).isoformat()
                            if info.get('bar_ts') else None),
               'position': None, 'pnl_total': round(self.pnl_total, 4),
               'day_pnl': round(self.day_pnl, 4), 'block_reason': self.last_block}
        if self.pos:
            p = dict(self.pos)
            sign = 1 if p['side'] == 'long' else -1
            if price:
                p['pnl_pct'] = round(sign * (float(price) / float(p['entry']) - 1) * 100, 2)
            atr0 = float(p.get('atr0') or info.get('atr') or 0)
            if self.be_atr > 0 and not p.get('be') and atr0 > 0:
                p['be_trigger'] = round(float(p['entry']) + sign * self.be_atr * atr0, 2)
            if self.lock_pct > 0 and atr0 > 0:
                p['lock_trigger'] = round(float(p['entry']) + sign * self.lock_after * atr0, 2)
            if self.tp > 0:
                p['tp_price'] = round(float(p['entry']) * (1 + sign * self.tp), 2)
            out['position'] = p
        return out
