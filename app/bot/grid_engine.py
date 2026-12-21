"""
Multi-Level Grid Engine - GERCEK grid trading mantigi

Sorun: Tek pozisyonlu bot, yatay piyasada calisir ama yatay olmayan
piyasada (ozellikle yukselen trendde) surekli stop-loss yer.

Cozum: Her grid seviyesinde BAGIMSIZ bir pozisyon tutulur.
- Fiyat bir AL seviyesine indi  -> o seviyede ALIS ac
- Fiyat bir ust seviyeye cikti  -> alis KAPAT (1 grid adimi kâr)
- Fiyat bir SAT seviyesine cikti -> o seviyede SATIS ac (short)
- Fiyat bir alt seviyeye indi   -> satis KAPAT (1 grid adimi kâr)

Boylece her seviye bagimsiz kazandir: fiyat asagi inip tekrar yukselirse
birden fazla seviye kapanir, toplam kar = seviye_sayisi x grid_adimi.
"""
import time

import numpy as np

from config import Config
from bot.logger import log
from bot.precision import round_price


def parse_roi_table(text):
    """'0:1,4:0.6,8:0.35,16:0' -> [(0.0, 1.0), (4.0, 0.6), ...] (saate gore sirali)."""
    out = []
    for part in str(text or '').split(','):
        if ':' not in part:
            continue
        h, f = part.split(':', 1)
        try:
            out.append((max(0.0, float(h)), max(0.0, min(1.0, float(f)))))
        except ValueError:
            continue
    out.sort()
    return out


class GridLevel:
    """Tek bir grid seviyesinin durumu"""

    def __init__(self, index, price, side):
        self.index = index
        self.price = price
        self.side = side              # 'buy', 'sell' veya 'none' (orta seviye)
        # Seviyenin grid'deki asil yonu. Geri yukleme/mutabakat bir
        # pozisyonu farkli yonlu seviyeye baglayabilir (side degisir);
        # pozisyon kapaninca seviye asil yonune doner.
        self.base_side = side
        self._position = None         # acik pozisyon bilgisi
        self.trades = 0
        self.profit = 0.0
        # Seviye ancak fiyat KARSI tarafinda goruldukten sonra tetiklenir.
        # Grid mevcut fiyatin etrafinda kurulunca (her yeniden baslatma)
        # orta seviye "dokunulmus" sayilip aninda islem aciliyordu
        # (2026-12-21 gecesi: 3 islem devirden saniyeler sonra acildi).
        self.armed = False

    def arm_if_away(self, current_price):
        """Fiyat tetik tarafinin karsisindaysa seviyeyi kur."""
        if self.side == 'buy' and current_price > self.price:
            self.armed = True
        elif self.side == 'sell' and current_price < self.price:
            self.armed = True

    @property
    def position(self):
        return self._position

    @position.setter
    def position(self, value):
        self._position = value
        if value is None:
            self.side = self.base_side

    @property
    def is_open(self):
        return self.position is not None

    def to_dict(self):
        pos = self.position or {}
        return {
            'index': self.index,
            'price': round_price(self.price),
            'side': self.side,
            'open': self.is_open,
            'trades': self.trades,
            'profit': round(self.profit, 2),
            'entry_price': (round_price(pos['price'])
                            if pos.get('price') is not None else None),
            'pnl_pct': (round(pos.get('pnl_pct', 0) or 0, 2)
                        if pos else None),
            'opened_at': pos.get('time'),
            'tp_price': (round_price(pos.get('tp_eff') or pos['tp']) if pos.get('tp') else None),
            'roi_stage': pos.get('roi_stage', 0) if pos else None,
            'stop_price': (round_price(pos['stop']) if pos.get('stop') else None),
            'opened_ts': pos.get('opened_ts'),
        }


class GridEngine:
    """
    Multi-level grid motoru.
    Her seviye bagimsiz - fiyat seviyeye dokununca acar, ust seviyeye
    cikinca kapanir (1 grid adimi kâr).
    """

    def __init__(self):
        self.levels = []              # GridLevel listesi
        self.lower = 0
        self.upper = 0
        self.step = 0
        self.max_open_positions = int(getattr(Config, 'MAX_GRID_POSITIONS', 5))
        self.order_amount = Config.ORDER_AMOUNT
        # TABAN emir tutari. Kelly gibi dinamik hesaplar order_amount'u
        # gecici olarak degistirebilir; bu deger her zaman Config'deki
        # temel tutari tutar (geri donus icin).
        self.base_order_amount = Config.ORDER_AMOUNT
        # Komisyon payi (2 emir x %0.1). Kâr bunu asmali.
        self.min_profit_pct = float(getattr(Config, 'GRID_MIN_PROFIT_PCT', 0.08))
        # Borsa taker komisyonu (Binance spot %0.10)
        self.fee_rate = float(getattr(Config, 'EXCHANGE_FEE_RATE', 0.001))
        # SPOT modu: short (sell) acilamaz, sadece long + close
        self.spot_mode = True
        # Simulasyon (history_trainer) her saat grid kurar: log basmasin
        self.quiet = False
        # Egitimin sectigi stop mesafesi (None = Config.GRID_STOP_LOSS_PCT)
        self.stop_loss_pct = None
        # ZAMANA BAGLI HEDEF (Freqtrade "minimal_roi" benzeri):
        # [(saat, hedef_orani)] - pozisyon acik kaldikca kar hedefi
        # kuculur; 0 = basa bas (komisyon + %0.05).
        self.roi_stages = parse_roi_table(getattr(Config, 'ROI_TABLE', '0:1,4:0.6,8:0.35,16:0'))

    def setup(self, lower, upper, level_count):
        """
        Grid seviyelerini kur.
        ACIL pozisyonlar korunur - sadece yeni seviyeler eklenir/guncellenir.
        """
        new_step = (upper - lower) / max(1, level_count - 1)

        # Cok buyuk degisiklikte tamamen yeniden kur
        if self.levels and abs(new_step - self.step) / max(self.step, 1) > 0.25:
            if not self.quiet:
                log.info("[GRID] Grid araligi buyuk degisti - yeniden kuruluyor")
            # KRITIK: Eskiden self.levels = [] ile ACIK POZISYONLAR da
            # siliniyordu; borsada acik kalan pozisyonu bot artik
            # yonetmiyordu (hedef/stop/sure yok). Acik pozisyonlar korunur.
            had_open = any(lv.is_open for lv in self.levels)
            self.lower = lower
            self.upper = upper
            self.step = new_step
            if had_open:
                self._rebuild_preserving_positions(level_count)
            else:
                self.levels = []
                self._build_levels(level_count)
            return

        self.lower = lower
        self.upper = upper
        self.step = new_step

        if not self.levels:
            self._build_levels(level_count)
        else:
            # Mevcut acik pozisyonlari koru, fiyatlarini guncelle
            self._rebuild_preserving_positions(level_count)

    def _build_levels(self, level_count):
        """Seviyeleri sifirdan olustur"""
        prices = np.linspace(self.lower, self.upper, level_count)
        midpoint = (self.lower + self.upper) / 2

        self.levels = []
        for i, price in enumerate(prices):
            self.levels.append(GridLevel(i, float(price), self._side_for(price, midpoint)))

        if self.quiet:
            return
        log.info("[GRID] {0} seviye kuruldu: {1:.0f} - {2:.0f} (adim {3:.0f}){4}".format(
            level_count, self.lower, self.upper, self.step,
            " [SPOT]" if self.spot_mode else ""))

    def _side_for(self, price, midpoint):
        """
        Seviyenin yonu.
        Spot: short acilamaz -> tum seviyeler AL; kapanis bir ust seviyede.
        Futures: ortanin alti AL (long), ustu SAT (short).

        ORTA SEVIYE NOTR ('none'): Grid her yeniden kurulusta guncel
        fiyatin etrafina ortalaniyor. Eskiden orta seviye 'sell' sayiliyordu
        (price < midpoint degil) ve fiyat hep onun yaninda oldugu icin bot
        2 gun boyunca SADECE short acti (2026-12-21: 10/10 islem GRID_L2
        short). Orta seviye artik islem acmaz; AL ve SAT seviyeleri fiyatin
        bir adim altinda/ustunde simetrik durur.
        """
        if self.spot_mode:
            return 'buy'
        tol = max(float(self.step or 0) * 0.25, abs(midpoint) * 1e-9)
        if abs(price - midpoint) <= tol:
            return 'none'
        return 'buy' if price < midpoint else 'sell'

    def _ensure_targets(self, level):
        """
        Acik pozisyonun kar hedefi (tp) ve zarar durdurma (stop) fiyatlari.

        GIRISE SABITLENIR: Eskiden hedef "komsu seviye", stop "grid sinirinin
        %GRID_STOP_LOSS_PCT disi" idi. Grid her saat (planli devir) fiyatin
        etrafina yeniden kuruldugu icin hedef ve stop pozisyonla birlikte
        kayiyordu; aleyhte giden bir pozisyonun stop'u hic gelmiyordu.
        Simdi: tp = giris -/+ 1 grid adimi, stop = giris +/- (GRID_STOP_LOSS_PCT
        + grid yari genisligi) - eski davranisin acilis anindaki karsiligi.
        """
        pos = level.position
        if not pos:
            return
        if pos.get('target_side') == level.side and pos.get('tp') and pos.get('stop'):
            return
        entry = float(pos.get('price') or 0)
        if entry <= 0:
            return
        step = float(self.step or 0) or entry * 0.005
        mid = (self.lower + self.upper) / 2 if (self.lower and self.upper) else entry
        half_pct = ((self.upper - self.lower) / 2 / mid * 100) if mid > 0 and self.upper > self.lower else 0.0
        base_stop = getattr(self, 'stop_loss_pct', None)
        if base_stop is None:
            base_stop = float(getattr(Config, 'GRID_STOP_LOSS_PCT', 4.0))
        stop_pct = float(base_stop) + half_pct
        if level.side == 'sell':
            pos['tp'] = entry - step
            pos['stop'] = entry * (1 + stop_pct / 100)
        else:
            pos['tp'] = entry + step
            pos['stop'] = entry * (1 - stop_pct / 100)
        pos['target_side'] = level.side

    def roi_target(self, level, now=None):
        """
        Zamana bagli kar hedefi: (hedef_fiyat, asama).
        Asama 0 = tam hedef (giris -/+ 1 adim). Sonraki asamalarda hedef
        mesafesi ROI_TABLE oranina kuculur; en az komisyon + %0.05 net.
        """
        pos = level.position
        if not pos:
            return None, 0
        self._ensure_targets(level)
        tp = pos.get('tp')
        entry = float(pos.get('price') or 0)
        if not tp or entry <= 0:
            return tp, 0
        stage = 0
        frac = 1.0
        ts = pos.get('opened_ts')
        if self.roi_stages and ts:
            hours = ((now or time.time()) - float(ts)) / 3600.0
            for i, (h, f) in enumerate(self.roi_stages):
                if hours >= h:
                    stage, frac = i, f
        dist = abs(tp - entry) * frac
        dist = max(dist, entry * (self.fee_rate * 2 + 0.0005))
        target = entry - dist if level.side == 'sell' else entry + dist
        pos['tp_eff'] = target
        pos['roi_stage'] = stage
        return target, stage

    def stop_hits(self, current_price):
        """Girise sabit stop fiyatini asan acik seviyeler."""
        hits = []
        for level in self.levels:
            if not level.is_open:
                continue
            self._ensure_targets(level)
            stop = level.position.get('stop')
            if not stop:
                continue
            if level.side == 'sell' and current_price >= stop:
                hits.append(level)
            elif level.side != 'sell' and current_price <= stop:
                hits.append(level)
        return hits

    def held_too_long(self, max_hours, now=None):
        """MAX_HOLD_HOURS'tan uzun suredir acik seviyeler (0 = kapali)."""
        if not max_hours or max_hours <= 0:
            return []
        now = now or time.time()
        out = []
        for level in self.levels:
            if not level.is_open:
                continue
            ts = level.position.get('opened_ts')
            if ts and now - float(ts) >= max_hours * 3600:
                out.append(level)
        return out

    def spot_safe_levels(self):
        """
        SPOT uyumlu seviyeler.
        Spot'ta BTC yokken 'sell' (short) seviyesi acilamaz.
        Bu durumda ust yaridaki seviyeler, acik AL pozisyonlarini
        KAPATMA (close long) gorevi ustlenir.
        """
        if not self.levels:
            return []
        if self.spot_mode:
            # Spot: sadece ALT yari AL olarak calisir.
            # Ust yari kapanis seviyesi olarak kullanilir (close).
            buys = [lv for lv in self.levels if lv.side == 'buy']
            if buys:
                return buys
        return list(self.levels)

    def _rebuild_preserving_positions(self, level_count):
        """Acik pozisyonlari koruyarak seviyeleri yeniden sirala"""
        open_levels = [lv for lv in self.levels if lv.is_open]

        prices = np.linspace(self.lower, self.upper, level_count)
        midpoint = (self.lower + self.upper) / 2

        new_levels = []
        for i, price in enumerate(prices):
            new_levels.append(GridLevel(i, float(price), self._side_for(price, midpoint)))

        # Eski acik pozisyonlari yeni seviyelere eslestir (en yakin fiyata)
        for old in open_levels:
            best = None
            best_dist = float('inf')
            for new in new_levels:
                if new.is_open:
                    continue
                dist = abs(new.price - old.price)
                if dist < best_dist:
                    best_dist = dist
                    best = new
            if best:
                best.position = old.position
                best.trades = old.trades
                best.profit = old.profit
                best.side = old.side

        self.levels = new_levels

    def update(self, current_price, now=None):
        """
        Fiyat degistiginde seviyeleri kontrol et.
        now: simulasyonda sanal zaman (zamana bagli hedef icin).
        Donus: {'to_open': [...], 'to_close': [...]}
        """
        if not self.levels or current_price <= 0:
            return {'to_open': [], 'to_close': []}

        to_open = []
        to_close = []

        if self.spot_mode:
            # --- SPOT MODU ---
            # Short acilamaz. Sadece AL seviyelerinde pozisyon acilir,
            # kapanma fiyat bir UST seviyeye cikanda olur (1 adim kar).
            buys = [lv for lv in self.levels if lv.side == 'buy']
            for idx, level in enumerate(buys):
                if level.is_open:
                    target = self.roi_target(level, now)[0] or (
                        buys[idx + 1].price if idx + 1 < len(buys) else level.price + self.step)
                    if current_price >= target:
                        to_close.append(level)
                else:
                    level.arm_if_away(current_price)
                    if level.armed and current_price <= level.price:
                        to_open.append(level)
            return {'to_open': to_open, 'to_close': to_close}

        for idx, level in enumerate(self.levels):
            if level.is_open:
                # Kapanma: fiyat girisin 1 adim ustune cikti (BUY) / altina indi (SELL)
                tp = self.roi_target(level, now)[0]
                if level.side == 'buy':
                    target = tp or (self.levels[idx + 1].price if idx + 1 < len(self.levels)
                                    else level.price + self.step)
                    if current_price >= target:
                        to_close.append(level)
                else:
                    target = tp or (self.levels[idx - 1].price if idx - 1 >= 0
                                    else level.price - self.step)
                    if current_price <= target:
                        to_close.append(level)
            else:
                if level.side not in ('buy', 'sell'):
                    continue          # orta (notr) seviye islem acmaz
                # Acilma: fiyat seviyeye GELDI (once karsi tarafta goruldu)
                level.arm_if_away(current_price)
                if not level.armed:
                    continue
                if level.side == 'buy':
                    if current_price <= level.price:
                        to_open.append(level)
                else:
                    if current_price >= level.price:
                        to_open.append(level)

        return {'to_open': to_open, 'to_close': to_close}

    def can_open(self, level):
        """Bu seviyede yeni pozisyon acilabilir mi?"""
        if level.is_open:
            return False

        open_count = sum(1 for lv in self.levels if lv.is_open)
        if open_count >= self.max_open_positions:
            return False

        return True

    def open_position(self, level, price):
        """Seviyede pozisyon ac"""
        level.position = {
            'price': price,
            'amount': self.order_amount / price,
            'time': None,
            'pnl_pct': 0.0,
            'trailing_stop': None,
            'trail_activated': False,
            'opened_ts': time.time(),
        }
        self._ensure_targets(level)
        level.trades += 1

    def step_pct(self):
        """Bir grid adiminin yuzde degeri (fiyattan bagimsiz)"""
        if not self.levels or self.lower <= 0:
            return 0.0
        return (self.step / self.lower) * 100

    def is_step_profitable(self):
        """
        Grid adimi komisyon + minimum kar payini karsi mi?
        Binance spot komisyonu 2 emir icin %0.20 (al + sat).
        Adim bu esigin altindaysa islem ZARAR eder -> acilma.
        """
        step_pct = self.step_pct()
        if step_pct <= 0:
            return True, step_pct, 0.0
        # 2 x borsa komisyonu (varsayilan %0.10 taker)
        fee_pct = self.fee_rate * 2 * 100
        required = fee_pct + self.min_profit_pct
        if step_pct < required:
            return False, step_pct, required
        return True, step_pct, required

    def nearest_level_distance_pct(self, current_price):
        """
        Fiyatin en yakin grid seviyesine olan mesafesi (yuzde).
        Kacik dokunus icin bu degerin kucuk olmasi gerekir.
        """
        if not self.levels or current_price <= 0:
            return 0.0
        best = None
        for level in self.levels:
            dist = abs(level.price - current_price) / current_price * 100
            if best is None or dist < best:
                best = dist
        return best if best is not None else 0.0

    def preview_close(self, level, price):
        """
        Pozisyon kapatmanin SONUCLARINI hesapla - state'i DEGISTIRMEZ.

        KRITIK: Once close_position() cagriliyordu, o da level.position'i
        None yapiyordu. Sonra _execute_grid_close() amount=0 ile emir
        gonderiyordu -> HICBIR POZISYON KAPANAMIYORDU (canli modda).

        Artik akis:
            preview = grid_engine.preview_close(level, price)   # hesapla
            ... emri gonder (amount = preview['amount']) ...
            grid_engine.commit_close(level, preview)            # basariliysa
        """
        if not level.position:
            return None

        entry = float(level.position.get('price') or 0)
        amount = float(level.position.get('amount') or 0)
        if entry <= 0 or amount <= 0:
            return None

        if level.side == 'buy':
            gross = (price - entry) * amount
        else:
            gross = (entry - price) * amount

        # KOMISYON: Binance spot taker fee %0.10. Al + sat = 2 emir.
        # Brut kar "kar" sanilmamali - gercek net kar dusulmus olmali.
        fee_rate = float(getattr(Config, 'EXCHANGE_FEE_RATE', 0.001))
        entry_fee = entry * amount * fee_rate
        exit_fee = price * amount * fee_rate
        fees = entry_fee + exit_fee
        net = gross - fees

        return {
            'entry': entry,
            'amount': amount,
            'price': price,
            'gross': gross,
            'fees': fees,
            'net': net,
            'pnl_pct': (net / (entry * amount) * 100) if entry * amount > 0 else 0.0,
        }

    def commit_close(self, level, preview):
        """
        Basarili kapanistan SONRA cagrilir - pozisyonu kapatir.
        Emir basarisiz olursa cagrilmaz -> pozisyon AÇIK kalir (dogru).
        """
        if not preview or not level.position:
            return preview['net'] if preview else 0.0

        level.profit += preview['net']
        level.position = None
        return preview['net']

    def close_position(self, level, price):
        """
        Geriye donuk uyumluluk katmani - state'i hemen degistirir.

        YENI KOD BU FONKSIYONU KULLANMAMALI. Emri gondermeden once
        miktar hesaplanip emir basarili olduktan sonra commit_close()
    ile kapatma yapilir.
        """
        if not level.position:
            return 0.0

        entry = level.position['price']
        amount = level.position['amount']

        if level.side == 'buy':
            profit = (price - entry) * amount
        else:
            profit = (entry - price) * amount

        level.profit += profit
        level.position = None

        return profit

    def update_trailing(self, level, current_price, trail_stop_pct=1.0,
                        activation_pct=0.3):
        """
        Trailing stop guncelle.
        Donus: {'stop_hit': bool, 'stop_price': float|None, 'unrealized_pct': float}
        """
        if not level.position:
            return {'stop_hit': False, 'stop_price': None, 'unrealized_pct': 0.0}

        entry = level.position['price']

        if level.side == 'buy':
            favorable_pct = (current_price - entry) / entry * 100
        else:
            favorable_pct = (entry - current_price) / entry * 100

        # KRITIK: Trailing stop KAR KILITLEMEK icindir. Eskiden aktivasyon
        # %0.3 karda olup stop fiyatin %1 altina konuyordu -> stop GIRISIN
        # %0.7 ALTINDA kaliyor ve "trailing" pozisyonu ZARARLA kapatiyordu.
        # Artik stop en kotu ihtimalle giris + komisyon + TRAILING_MIN_PROFIT_PCT.
        # 2026-12-21: taban "komisyon + %0.02" iken trail 3 islemi brut
        # +$0.04-0.06 / komisyon $0.05 ile NET ~0 kapatti; trail kar kilitlemiyor,
        # yalnizca girisi koruyordu. Taban artik anlamli net kar birakir.
        min_net = max(0.02, float(getattr(Config, 'TRAILING_MIN_PROFIT_PCT', 0.15)))
        lock_pct = (self.fee_rate * 2 * 100) + min_net
        if level.side == 'buy':
            floor = entry * (1 + lock_pct / 100)

            def _clamp(stop):
                return max(stop, floor)
        else:
            floor = entry * (1 - lock_pct / 100)

            def _clamp(stop):
                return min(stop, floor)
        if activation_pct < lock_pct + 0.05:
            activation_pct = lock_pct + 0.05

        # Trail stop aktif mi?
        if not level.position.get('trail_activated'):
            if favorable_pct >= activation_pct:
                level.position['trail_activated'] = True
                if level.side == 'buy':
                    level.position['trailing_stop'] = _clamp(current_price * (1 - trail_stop_pct / 100))
                else:
                    level.position['trailing_stop'] = _clamp(current_price * (1 + trail_stop_pct / 100))
                level.position['highest'] = current_price
        else:
            # En iyi fiyati takip et
            if level.side == 'buy':
                if current_price > level.position.get('highest', current_price):
                    level.position['highest'] = current_price
                    new_stop = _clamp(current_price * (1 - trail_stop_pct / 100))
                    if new_stop > level.position['trailing_stop']:
                        level.position['trailing_stop'] = new_stop
            else:
                if current_price < level.position.get('highest', current_price):
                    level.position['highest'] = current_price
                    new_stop = _clamp(current_price * (1 + trail_stop_pct / 100))
                    if new_stop < level.position['trailing_stop']:
                        level.position['trailing_stop'] = new_stop

        # Stop tetiklendi mi?
        stop_hit = False
        stop = level.position.get('trailing_stop')
        if stop:
            if level.side == 'buy':
                stop_hit = current_price <= stop
            else:
                stop_hit = current_price >= stop

        return {
            'stop_hit': stop_hit,
            'stop_price': round_price(stop) if stop else None,
            'unrealized_pct': round(favorable_pct, 3),
            'activated': level.position.get('trail_activated', False)
        }

    def get_status(self):
        """Dashboard icin durum"""
        open_levels = [lv for lv in self.levels if lv.is_open]
        total_profit = sum(lv.profit for lv in self.levels)
        total_trades = sum(lv.trades for lv in self.levels)
        winning = sum(1 for lv in self.levels if lv.profit > 0)

        trailing_active = sum(1 for lv in open_levels
                              if lv.position.get('trail_activated'))

        return {
            'lower': round_price(self.lower),
            'upper': round_price(self.upper),
            'step': round_price(self.step),
            'step_pct': round((self.step / self.lower * 100) if self.lower else 0, 3),
            'levels': [lv.to_dict() for lv in self.levels],
            'open_positions': len(open_levels),
            'max_positions': self.max_open_positions,
            'total_profit': round(total_profit, 2),
            'total_trades': total_trades,
            'profitable_levels': winning,
            'trailing_active': trailing_active
        }

    def get_open_levels(self):
        """Acik pozisyon seviyeleri"""
        return [lv for lv in self.levels if lv.is_open]
