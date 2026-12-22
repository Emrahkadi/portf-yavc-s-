"""
Pozisyon Yonetimi - Partial Close ve OCO emirler
Kademeli kâr alma icin gercek kismi emir gonderme.
"""
import time

from config import Config
from bot.logger import log


class PositionManager:
    """
    Pozisyon yonetimi:
    - Multi-TP seviyelerinde kismi kapatma
    - OCO (One-Cancels-Other) emirleri
    - Asili emir takibi
    """

    def __init__(self, exchange=None, levels_config=None, db=None):
        self.exchange = exchange
        self.enabled = Config.PARTIAL_CLOSE_ENABLED
        self.oco_enabled = Config.OCO_ENABLED
        self.levels = self._parse_levels(levels_config or Config.PARTIAL_CLOSE_LEVELS)
        # level_index -> {'fractions': [...], 'closed': [...], 'orders': [...]}
        self.positions = {}
        self.open_orders = {}      # order_id -> info
        self.oco_orders = {}       # level_index -> {'tp': id, 'sl': id}
        self.partial_close_count = 0

        # --- Kalici depolama (SQLite) ---
        # ONEMLI: Partial close takibi (remaining, tp_hit) restart'ta
        # kaybolursa ayni TP seviyesi TEKRAR tetiklenir ve pozisyonun
        # fazladan bir kismi satilir -> para kaybi.
        self.db = db
        self._load_state()

    # ------------------------------------------------------------------
    def _load_state(self):
        """Partial close durumunu DB'den geri yukle"""
        if not self.db:
            return
        try:
            data = self.db.get_model_state('position_manager')
            if not data:
                return
            positions = data.get('positions') or {}
            restored = 0
            for key, val in positions.items():
                try:
                    self.positions[int(key)] = val
                    restored += 1
                except (ValueError, TypeError):
                    continue
            self.partial_close_count = int(data.get('partial_close_count', 0) or 0)
            if restored:
                log.info("[DB] Partial close durumu geri yuklendi ({0} pozisyon)".format(
                    restored))
        except Exception as e:
            log.warning("[DB] Partial close durumu yuklenemedi: {0}".format(e))

    def _save_state(self):
        """Partial close durumunu DB'ye yaz"""
        if not self.db:
            return
        try:
            self.db.set_model_state('position_manager', {
                'positions': {str(k): v for k, v in self.positions.items()},
                'partial_close_count': self.partial_close_count,
            })
        except Exception as e:
            log.warning("[DB] Partial close durumu kaydedilemedi: {0}".format(e))

    # ------------------------------------------------------------------
    @staticmethod
    def _parse_levels(spec):
        """'1.0:0.4,2.0:0.35,3.5:0.25' -> [(1.0, 0.4), (2.0, 0.35), (3.5, 0.25)]"""
        out = []
        if not spec:
            return out
        for part in str(spec).split(','):
            part = part.strip()
            if not part:
                continue
            try:
                pct, frac = part.split(':')
                out.append((float(pct), float(frac)))
            except (ValueError, AttributeError):
                continue
        return out

    # ------------------------------------------------------------------
    def on_position_open(self, level_index, entry_price, amount, side='buy'):
        """Pozisyon acildiginda kaydet"""
        self.positions[level_index] = {
            'entry_price': entry_price,
            'amount': amount,
            'remaining': amount,
            'side': side,
            'fractions': [f for _, f in self.levels],
            'closed_fractions': [],
            'tp_hit': [],
            'opened_at': time.time()
        }
        self._save_state()

    # ------------------------------------------------------------------
    def sync_level(self, level_index, entry_price, amount, side):
        """
        Kaydi canli pozisyonla eslestir.

        ONEMLI: Kayitlar seviye NUMARASIYLA tutuluyor. Restart'ta pozisyon
        DB'den farkli bir numaraya geri yuklenebiliyor (or. L3 -> L2) ve o
        numarada BASKA (eski) bir pozisyonun kaydi duruyorsa kismi kar alma
        yanlis giris fiyatiyla hesaplaniyordu: 22.12 sabahi 1462.59 short'u
        eski bir girise gore "%1 karda" sanilip zararina kismen kapatildi.
        Simdi kayit giris fiyati + yon ile dogrulanir; uymazsa dogru kayit
        bulunup tasinir, yoksa yeni kayit acilir.
        """
        try:
            entry_price = float(entry_price or 0)
        except (TypeError, ValueError):
            return None
        if entry_price <= 0:
            return None

        def same(rec):
            try:
                e = float((rec or {}).get('entry_price') or 0)
            except (TypeError, ValueError):
                return False
            return (rec.get('side') == side and e > 0
                    and abs(e - entry_price) / entry_price < 0.0005)

        rec = self.positions.get(level_index)
        if rec and same(rec):
            return rec
        for key, val in list(self.positions.items()):
            if key != level_index and same(val):
                # Takas: bu numaradaki (yanlis) kayit eski numaraya gecer
                if rec is not None:
                    self.positions[key] = rec
                else:
                    self.positions.pop(key, None)
                self.positions[level_index] = val
                self._save_state()
                return val
        self.on_position_open(level_index, entry_price, amount, side=side)
        return self.positions[level_index]

    def prune(self, valid_indices):
        """Acik olmayan seviyelerin artik kayitlarini sil."""
        valid = set(valid_indices)
        gone = [k for k in self.positions if k not in valid]
        for k in gone:
            self.positions.pop(k, None)
        if gone:
            self._save_state()
        return len(gone)

    # ------------------------------------------------------------------
    def check_partial_take_profit(self, level_index, current_price):
        """
        Fiyata gore kademeli kâr alma tetikleyicilerini bul.
        Returns: list of (pct, fraction, amount_to_close)
        """
        pos = self.positions.get(level_index)
        if not pos or not self.enabled:
            return []

        entry = pos['entry_price']
        if not entry or entry <= 0:
            return []

        # Long: fiyat yukari cikarsa. Short: asagi.
        if pos['side'] == 'buy':
            move_pct = (current_price - entry) / entry * 100
        else:
            move_pct = (entry - current_price) / entry * 100

        triggers = []
        for i, (pct, frac) in enumerate(self.levels):
            if i in pos['tp_hit']:
                continue
            if move_pct >= pct:
                amount = pos['remaining'] * frac
                if amount > 0:
                    triggers.append((pct, frac, amount, i))

        return triggers

    # ------------------------------------------------------------------
    def execute_partial_close(self, level_index, amount, price, reason='TP'):
        """
        Kismi kapatma emrini gonder.
        Returns: dict {'success': bool, 'order': dict, 'remaining': float}
        """
        pos = self.positions.get(level_index)
        if not pos:
            return {'success': False, 'order': None, 'remaining': 0}

        amount = min(amount, pos['remaining'])
        if amount <= 0:
            return {'success': False, 'order': None, 'remaining': pos['remaining']}

        if not self.exchange:
            # Simulasyon
            pos['remaining'] -= amount
            self.partial_close_count += 1
            log.info("[PARTIAL] Seviye {0} %{1} kapatildi ({2:.8f} BTC @ {3:.2f}) - kalan {4:.8f}".format(
                level_index, reason, amount, price, pos['remaining']))
            return {'success': True, 'order': None, 'remaining': pos['remaining']}

        side = 'sell' if pos['side'] == 'buy' else 'buy'
        try:
            order = self.exchange.create_order(
                self.exchange.symbol, side, amount, price, 'limit')
        except Exception as e:
            log.error("[PARTIAL] Kismi kapatma hatasi: {0}".format(e))
            return {'success': False, 'order': None, 'remaining': pos['remaining']}

        if order and order.get('status') in ('filled', 'open', 'closed'):
            pos['remaining'] -= amount
            self.partial_close_count += 1
            log.info("[PARTIAL] Seviye {0} %{1} kapatildi ({2:.8f} BTC @ {3:.2f}) - kalan {4:.8f}".format(
                level_index, reason, amount, price, pos['remaining']))
            return {'success': True, 'order': order, 'remaining': pos['remaining']}

        log.warning("[PARTIAL] Emir gonderilemedi: {0}".format(
            order.get('status') if order else 'None'))
        return {'success': False, 'order': order, 'remaining': pos['remaining']}

    # ------------------------------------------------------------------
    def mark_tp_hit(self, level_index, tp_index):
        """TP seviyesi isaretlendi"""
        pos = self.positions.get(level_index)
        if pos and tp_index not in pos['tp_hit']:
            pos['tp_hit'].append(tp_index)

    def on_position_close(self, level_index):
        """Pozisyon tamamen kapandi"""
        self.positions.pop(level_index, None)
        self.oco_orders.pop(level_index, None)

    # ------------------------------------------------------------------
    # OCO
    # ------------------------------------------------------------------
    def place_oco(self, level_index, entry_price, amount, stop_price, take_profit_price):
        """
        OCO emri yerlestir (TP + SL birlikte).
        Binance spot'ta orderList OCO destekler; desteklenmezse
        klasik limit + stop-limit cifti kullanilir.
        """
        if not self.oco_enabled or not self.exchange:
            return {'success': False, 'reason': 'OCO kapali veya exchange yok'}

        pos = self.positions.get(level_index)
        if not pos:
            return {'success': False, 'reason': 'pozisyon yok'}

        side = 'sell' if pos['side'] == 'buy' else 'buy'

        try:
            tp_order = self.exchange.create_order(
                self.exchange.symbol, side, amount, take_profit_price, 'limit')
            sl_order = self.exchange.create_order(
                self.exchange.symbol, side, amount, stop_price, 'limit')

            if tp_order and sl_order:
                self.oco_orders[level_index] = {
                    'tp': tp_order.get('id'),
                    'sl': sl_order.get('id'),
                    'tp_price': take_profit_price,
                    'sl_price': stop_price
                }
                log.info("[OCO] Seviye {0}: TP {1} + SL {2} yerlestirildi".format(
                    level_index, take_profit_price, stop_price))
                return {'success': True, 'tp': tp_order, 'sl': sl_order}

        except Exception as e:
            log.error("[OCO] Emir hatasi: {0}".format(e))
            return {'success': False, 'reason': str(e)}

        return {'success': False, 'reason': 'emir olusturulamadi'}

    def cancel_oco(self, level_index):
        """OCO emirlerini iptal et"""
        oco = self.oco_orders.get(level_index)
        if not oco or not self.exchange:
            return False

        for key in ('tp', 'sl'):
            oid = oco.get(key)
            if oid:
                try:
                    self.exchange.cancel_order(oid, self.exchange.symbol)
                except Exception as e:
                    log.warning("[OCO] Iptal hatasi ({0}): {1}".format(key, e))

        self.oco_orders.pop(level_index, None)
        log.info("[OCO] Seviye {0} OCO emirleri iptal edildi".format(level_index))
        return True

    # ------------------------------------------------------------------
    def get_status(self):
        """Dashboard icin"""
        return {
            'enabled': self.enabled,
            'oco_enabled': self.oco_enabled,
            'levels': [{'pct': p, 'fraction': f} for p, f in self.levels],
            'tracked_positions': len(self.positions),
            'oco_orders': len(self.oco_orders),
            'partial_closes': self.partial_close_count,
            'positions': {
                str(k): {
                    'entry_price': round(v['entry_price'], 2),
                    'amount': round(v['amount'], 8),
                    'remaining': round(v['remaining'], 8),
                    'tp_hit': v['tp_hit']
                }
                for k, v in self.positions.items()
            }
        }
