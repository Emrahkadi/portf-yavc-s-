"""
Audit Trail - karar kaydi
Her islem kararini JSONL formatinda dosyaya yazar.
Post-mortem analiz ve yasal uyum icin.
"""
import json
import os
import threading
from datetime import datetime

from config import Config
from bot.logger import log


class AuditTrail:
    """
    Karar gunlugu.
    - Emir acma/kapatma gerekceleri
    - Risk durumu
    - Sinyal + guven skoru
    - Hatalar
    """

    def __init__(self, directory=None, enabled=None):
        self.enabled = Config.AUDIT_ENABLED if enabled is None else enabled
        self.directory = directory or Config.AUDIT_DIR
        self.lock = threading.Lock()
        self.session_id = datetime.now().strftime('%Y%m%d_%H%M%S')
        self.count = 0
        self._ensure_dir()

    def _ensure_dir(self):
        if not self.enabled:
            return
        try:
            os.makedirs(self.directory, exist_ok=True)
        except Exception as e:
            log.warning("[AUDIT] Klasor olusturulamadi: {0}".format(e))
            self.enabled = False

    # ------------------------------------------------------------------
    def _today_file(self):
        return os.path.join(
            self.directory,
            "audit_{0}.jsonl".format(datetime.now().strftime('%Y-%m-%d')))

    def log(self, event_type, payload=None, level='info'):
        """
        Bir olay kaydet.
        event_type: 'order_open', 'order_close', 'signal', 'risk_block', ...
        payload: dict
        """
        if not self.enabled:
            return

        record = {
            'ts': datetime.now().isoformat(),
            'session': self.session_id,
            'event': event_type,
            'level': level
        }
        if payload:
            try:
                record['data'] = payload
            except Exception:
                record['data'] = {'raw': str(payload)[:500]}

        line = json.dumps(record, ensure_ascii=False, default=str)

        with self.lock:
            try:
                with open(self._today_file(), 'a', encoding='utf-8') as f:
                    f.write(line + '\n')
                self.count += 1
            except Exception as e:
                log.warning("[AUDIT] Yazma hatasi: {0}".format(e))

    # ------------------------------------------------------------------
    # Kontratli yardimcilar
    # ------------------------------------------------------------------
    def log_order_open(self, level_index, side, price, amount, mode='live'):
        self.log('order_open', {
            'grid_level': level_index,
            'side': side,
            'price': price,
            'amount': amount,
            'mode': mode
        })

    def log_order_close(self, level_index, side, price, profit, reason, mode='live'):
        self.log('order_close', {
            'grid_level': level_index,
            'side': side,
            'price': price,
            'profit': round(profit, 4),
            'reason': reason,
            'mode': mode
        })

    def log_signal(self, signal, confidence, price, indicators=None):
        self.log('signal', {
            'signal': signal,
            'confidence': confidence,
            'price': price,
            'indicators': indicators or {}
        })

    def log_risk_block(self, reason, details=None):
        self.log('risk_block', {
            'reason': reason,
            'details': details or {}
        }, level='warning')

    def log_error(self, message, context=None):
        self.log('error', {
            'message': str(message)[:500],
            'context': context or {}
        }, level='error')

    def log_state(self, state):
        """Periyodik durum anlik goruntusu"""
        self.log('state', {
            'price': state.get('price'),
            'balance': state.get('balance'),
            'profit': state.get('profit'),
            'trades': state.get('total_trades'),
            'drawdown': (state.get('risk') or {}).get('current_drawdown')
        })

    # ------------------------------------------------------------------
    def read_today(self, limit=50):
        """Bugunku kayitlari oku"""
        path = self._today_file()
        if not os.path.exists(path):
            return []

        out = []
        try:
            with open(path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        except Exception as e:
            log.warning("[AUDIT] Okuma hatasi: {0}".format(e))
            return []

        return out[-limit:]

    def get_status(self):
        """Dashboard icin"""
        recent = self.read_today(limit=10)
        return {
            'enabled': self.enabled,
            'session': self.session_id,
            'total_records': self.count,
            'file': os.path.basename(self._today_file()) if self.enabled else '',
            'recent': recent[-5:]
        }
