"""
Risk Yönetimi - Kayıpları sınırlar, botu korur
Gelişmiş: günlük işlem limiti, ardışık kayıp koruması, kâr koruması,
           max drawdown (enforce), circuit breaker
"""
import time
from datetime import datetime, timedelta, date
from config import Config
from bot.logger import log


class RiskManager:
    """Risk kontrolü"""

    def __init__(self, db=None):
        self.daily_loss = 0.0
        self.daily_profit = 0.0
        self.daily_reset = date.today()
        self.total_trades = 0
        self.daily_trades = 0
        self.winning_trades = 0
        self.losing_trades = 0
        self.consecutive_losses = 0
        self.max_consecutive_losses = 0
        self.total_profit = 0.0
        self.watch_mode = False
        # Acik pozisyonlarin gerceklesmemis K/Z'si (gunluk limite dahil)
        self.unrealized_pnl = 0.0
        # Ardisik zarar sonrasi mola bitis zamani (time.time())
        self.loss_streak_pause_until = None

        # --- Kalici depolama (SQLite) ---
        # ONEMLI: Risk sayaclari restart'ta hafizada kayboluyordu.
        # Bu durumda MAX_DAILY_TRADES / MAX_CONSECUTIVE_LOSSES
        # limitleri her restart'ta sifirlaniyor ve BOT RISK KORUMASINI
        # ATLIYORDU. Sayaclar artik DB'den geri yuklenir.
        self.db = db
        self._load_counters()

        # --- Max drawdown ---
        self.equity_peak = 0.0        # En yuksek bakiye (equity)
        self.current_drawdown = 0.0   # Anlik drawdown (%)
        self.max_drawdown = 0.0       # En kotu drawdown (%)
        self.drawdown_pause_until = None
        self.drawdown_triggered = False

        # --- Circuit breaker ---
        self.errors = []              # (timestamp, message) listesi
        self.circuit_open = False
        self.circuit_opened_at = None
        self.circuit_reason = None

    def reset_daily(self):
        """Günlük limitleri sıfırla"""
        today = date.today()
        if today > self.daily_reset:
            log.info("🔄 Yeni gün - günlük limitler sıfırlandı")
            self.daily_loss = 0.0
            self.daily_profit = 0.0
            self.daily_trades = 0
            self.consecutive_losses = 0
            self.daily_reset = today
            self._save_counters()

    # ------------------------------------------------------------------
    # Kalici sayaclar (SQLite)
    # ------------------------------------------------------------------
    def _load_counters(self):
        """Risk sayaclarini DB'den geri yukle"""
        if not self.db:
            return
        try:
            c = self.db.get_risk_counters()
            if not c:
                return
            self.daily_loss = float(c.get('daily_loss', 0) or 0)
            self.daily_profit = float(c.get('daily_pnl', 0) or 0)
            self.daily_trades = int(c.get('daily_trades', 0) or 0)
            self.consecutive_losses = int(c.get('consecutive_losses', 0) or 0)
            self.total_trades = int(c.get('total_trades', 0) or 0)
            self.total_profit = float(c.get('total_profit', 0) or 0)
            self.winning_trades = int(c.get('wins', 0) or 0)
            self.losing_trades = int(c.get('losses', 0) or 0)
            log.info("🗄️ Risk sayaclari yuklendi: {0} islem (bugun {1}), "
                     "{2} ardışık kayıp".format(
                         self.total_trades, self.daily_trades,
                         self.consecutive_losses))
        except Exception as e:
            log.warning("[DB] Risk sayaclari yuklenemedi: {0}".format(e))

    def _save_counters(self):
        """Risk sayaclarini DB'ye yaz"""
        if not self.db:
            return
        try:
            self.db.save_risk_counters({
                'counter_date': date.today().strftime('%Y-%m-%d'),
                'daily_trades': self.daily_trades,
                'daily_loss': self.daily_loss,
                'daily_pnl': self.daily_profit,
                'consecutive_losses': self.consecutive_losses,
                'total_trades': self.total_trades,
                'total_profit': self.total_profit,
                'wins': self.winning_trades,
                'losses': self.losing_trades,
            })
        except Exception as e:
            log.warning("[DB] Risk sayaclari kaydedilemedi: {0}".format(e))

    # ------------------------------------------------------------------
    # Max drawdown
    # ------------------------------------------------------------------
    def update_equity(self, equity):
        """
        Bakiye guncelle - drawdown takip et.
        equity: toplam bakiye (USDT + BTC*price)
        """
        if not Config.EQUITY_PEAK_TRACKING or equity <= 0:
            return

        if equity > self.equity_peak:
            self.equity_peak = equity
            self.current_drawdown = 0.0
            return

        if self.equity_peak > 0:
            self.current_drawdown = (self.equity_peak - equity) / self.equity_peak * 100
            if self.current_drawdown > self.max_drawdown:
                self.max_drawdown = self.current_drawdown

            # Drawdown limiti asildi mi?
            if (self.current_drawdown >= Config.MAX_DRAWDOWN_PCT
                    and not self.drawdown_triggered):
                self._trigger_drawdown_pause()

    def _trigger_drawdown_pause(self):
        """Drawdown limiti asildi - botu duraklat"""
        self.drawdown_triggered = True
        pause_until = datetime.now() + timedelta(minutes=Config.DRAWDOWN_PAUSE_MINUTES)
        self.drawdown_pause_until = pause_until
        log.error("⛔ MAX DRAWDOWN ASILDI: {0:.2f}% (limit %{1}) - {2} dakika duraklatildi".format(
            self.current_drawdown, Config.MAX_DRAWDOWN_PCT, Config.DRAWDOWN_PAUSE_MINUTES))

    def drawdown_paused(self):
        """Drawdown duraklatmasi aktif mi?"""
        if not self.drawdown_triggered:
            return False

        if self.drawdown_pause_until and datetime.now() < self.drawdown_pause_until:
            return True

        # Sure doldu - drawdown toparlandi mi?
        if self.current_drawdown < Config.MAX_DRAWDOWN_PCT * 0.5:
            log.info("✅ Drawdown toparlandi ({0:.2f}%) - islem devam".format(
                self.current_drawdown))
            self.drawdown_triggered = False
            self.drawdown_pause_until = None
            return False

        # Sure doldu ama toparlanmadi - tekrar uzat
        self.drawdown_pause_until = datetime.now() + timedelta(
            minutes=Config.DRAWDOWN_PAUSE_MINUTES)
        log.warning("⚠️ Drawdown hala limitte ({0:.2f}%) - duraklatma uzatildi".format(
            self.current_drawdown))
        return True

    # ------------------------------------------------------------------
    # Circuit breaker
    # ------------------------------------------------------------------
    def record_error(self, message):
        """Hata kaydet - circuit breaker icin"""
        if not Config.CIRCUIT_BREAKER_ENABLED:
            return

        now = time.time()
        self.errors.append((now, str(message)[:200]))

        # Eski hatalari temizle
        cutoff = now - Config.CB_WINDOW_SECONDS
        self.errors = [(t, m) for t, m in self.errors if t >= cutoff]

        if len(self.errors) >= Config.CB_ERROR_THRESHOLD and not self.circuit_open:
            self._open_circuit()

    def record_success(self):
        """Basarili islem - hata sayacini sifirla"""
        if not Config.CIRCUIT_BREAKER_ENABLED:
            return
        if self.errors:
            self.errors = []

    def _open_circuit(self):
        """Circuit breaker ac - botu duraklat"""
        self.circuit_open = True
        self.circuit_opened_at = datetime.now()
        self.circuit_reason = "{0} hata / {1} sn".format(
            len(self.errors), Config.CB_WINDOW_SECONDS)
        log.error("🔌 CIRCUIT BREAKER AÇIK: {0} - {1} sn beklenecek".format(
            self.circuit_reason, Config.CB_COOLDOWN_SECONDS))

    def circuit_blocked(self):
        """Circuit breaker bloklu mu?"""
        if not self.circuit_open:
            return False

        elapsed = (datetime.now() - self.circuit_opened_at).total_seconds()
        if elapsed >= Config.CB_COOLDOWN_SECONDS:
            log.info("🔌 Circuit breaker kapandi - tekrar deneniyor")
            self.circuit_open = False
            self.errors = []
            self.circuit_opened_at = None
            self.circuit_reason = None
            return False

        remaining = int(Config.CB_COOLDOWN_SECONDS - elapsed)
        log.warning("🔌 Circuit breaker bloklu - {0} sn kaldi".format(remaining))
        return True

    # ------------------------------------------------------------------
    # Genel kontroller
    # ------------------------------------------------------------------
    def set_unrealized(self, pnl):
        """Acik pozisyonlarin anlik K/Z'si (negatif = zarar)"""
        try:
            self.unrealized_pnl = float(pnl or 0)
        except (TypeError, ValueError):
            self.unrealized_pnl = 0.0

    def effective_daily_loss(self):
        """
        Gunluk kayip = gerceklesen zarar + acik pozisyonlarin zarari.
        KRITIK: Eskiden sadece kapanan islemler sayiliyordu; acik bir
        pozisyon limitin cok otesinde zarardayken bot yeni pozisyon
        acmaya devam edebiliyordu.
        """
        return self.daily_loss + max(0.0, -self.unrealized_pnl)

    def _loss_streak_blocked(self):
        """
        Ardisik zarar limiti -> MOLA (gun sonuna kadar kilit degil).
        Eskiden limit dolunca bot gun bitene kadar HIC islem acmiyordu;
        kazanc da gelemedigi icin sayac hic sifirlanmiyordu.
        """
        if self.consecutive_losses < Config.MAX_CONSECUTIVE_LOSSES:
            self.loss_streak_pause_until = None
            return False
        now = time.time()
        if self.loss_streak_pause_until is None:
            minutes = float(getattr(Config, 'CONSECUTIVE_LOSS_PAUSE_MINUTES', 120))
            self.loss_streak_pause_until = now + minutes * 60
            log.warning("⛔ {0} ardışık zarar - {1:.0f} dk mola".format(
                self.consecutive_losses, minutes))
            return True
        if now >= self.loss_streak_pause_until:
            log.info("🔄 Ardışık zarar molası bitti - sayaç sıfırlandı")
            self.consecutive_losses = 0
            self.loss_streak_pause_until = None
            self._save_counters()
            return False
        return True

    def block_reason(self):
        """Yeni islem engelleniyorsa sebebi, yoksa None"""
        self.reset_daily()
        loss = self.effective_daily_loss()
        if loss >= Config.DAILY_LOSS_LIMIT:
            return "Günlük kayıp limiti: {0:.2f} USDT (açık zarar dahil)".format(loss)
        if self.daily_trades >= Config.MAX_DAILY_TRADES:
            return "Günlük işlem limiti: {0}".format(self.daily_trades)
        if self._loss_streak_blocked():
            return "Ardışık kayıp molası ({0} zarar)".format(self.consecutive_losses)
        if self.drawdown_paused():
            return "Max drawdown duraklatması"
        if self.circuit_blocked():
            return "Circuit breaker aktif"
        return None

    def can_trade(self):
        """İşlem yapılabilir mi? (sadece YENI acilislar icin)"""
        reason = self.block_reason()
        if reason:
            if reason != getattr(self, '_last_block_reason', None):
                log.warning("⛔ " + reason)
            self._last_block_reason = reason
            return False
        self._last_block_reason = None
        return True

    def check_total_btc(self, current_total_btc, adding_btc):
        """
        TOPLAM BTC limiti kontrolu.

        ONEMLI: Once sadece TEK pozisyonun boyutu kontrol ediliyordu.
        3 seviye x 0.00012 = 0.00036 > MAX_POSITION_BTC (0.0002) -> limit
        ASILDI. Artik mevcut toplam + yeni miktar kontrol edilir.
        """
        total = float(current_total_btc or 0) + float(adding_btc or 0)
        if total > Config.MAX_POSITION:
            log.warning(f"⚠️ Toplam pozisyon aşıldı: {total:.6f} > {Config.MAX_POSITION}")
            return False
        return True

    def check_position_size(self, amount_btc, notional_usdt=None):
        """
        Pozisyon boyutu kontrolu.

        KRITIK (futures): BTC limiti SPOT mantigindadir. Futures'ta
        kaldiracli pozisyonun gercek riski NOTIONAL (USD) tutaridir.
        Binance BTCUSDT futures minimum gereksinimleri:
            - min amount 0.001 BTC
            - min notional 50 USDT
        0.001 BTC > MAX_POSITION_BTC (0.0003) oldugu icin eski kontrol
        futures emIRLERINI ENGELLIYORDU.

        Bu yuzden futures'ta notional (USD) limiti kullanilir.
        notional_usdt verilirse BTC limiti atlanir.
        """
        if notional_usdt is not None:
            # Futures: USD limiti
            max_usdt = float(getattr(Config, 'MAX_POSITION_USDT', 0) or 0)
            if max_usdt > 0:
                if float(notional_usdt) > max_usdt:
                    log.warning(f"⚠️ Maks notional aşıldı: "
                                f"{float(notional_usdt):.2f} > {max_usdt:.2f} USDT")
                    return False
                return True
            # MAX_POSITION_USDT tanimli degilse BTC limiti uygulanmaz
            # (notional limiti run_bot tarafinda zaten kontrol ediliyor)
            return True

        if amount_btc > Config.MAX_POSITION:
            log.warning(f"⚠️ Maks pozisyon aşıldı: {amount_btc:.6f} > {Config.MAX_POSITION}")
            return False
        return True

    def check_balance(self, required_usdt, available_usdt):
        """Bakiye kontrolü"""
        # Watch modu - bakiye kontrolu yapilmayacak (emir gonderilmiyor)
        if getattr(self, 'watch_mode', False):
            return True

        if available_usdt < required_usdt:
            log.warning(f"⚠️ Yetersiz bakiye: {available_usdt:.2f} < {required_usdt:.2f}")
            return False
        return True

    def record_trade(self, profit):
        """İşlem sonucunu kaydet (KAPANIS)"""
        # NOT: daily_trades ACILISTA register_open() ile artirilir.
        # Burada artirilirsa ayni islem iki kez sayilir.
        self.total_trades += 1
        self.total_profit += profit

        if profit > 0:
            self.winning_trades += 1
            self.daily_profit += profit
            self.consecutive_losses = 0
            log.info(f"✅ Kârlı işlem: +{profit:.2f} USDT (Toplam: {self.total_profit:+.2f})")
        else:
            self.losing_trades += 1
            self.daily_loss += abs(profit)
            self.consecutive_losses += 1
            self.max_consecutive_losses = max(self.max_consecutive_losses, self.consecutive_losses)
            log.warning(f"❌ Zararlı işlem: {profit:.2f} USDT (Ardışık: {self.consecutive_losses})")
        # Kalici kayit - restart limitleri atlamasin
        self._save_counters()

    def register_open(self):
        """
        Pozisyon ACILDI - gunluk islem sayacini artir.

        ONEMLI: record_trade() sadece KAPANISTA cagriliyordu. Bu yuzden
        MAX_DAILY_TRADES limiti hic uygulanmiyordu: bot gun boyunca
        sinirsiz pozisyon acabiliyordu. Grid acilisinda bu cagriliyor.
        """
        self.reset_daily()
        self.daily_trades += 1
        self._save_counters()
        log.info("📊 Günlük işlem: {0}/{1}".format(
            self.daily_trades, Config.MAX_DAILY_TRADES))

    def get_stats(self):
        """İstatistikleri getir"""
        win_rate = 0
        if self.total_trades > 0:
            win_rate = (self.winning_trades / self.total_trades) * 100

        return {
            'total_trades': self.total_trades,
            'daily_trades': self.daily_trades,
            'winning': self.winning_trades,
            'losing': self.losing_trades,
            'win_rate': f"{win_rate:.1f}%",
            'daily_loss': f"{self.daily_loss:.2f} USDT",
            'daily_profit': f"{self.daily_profit:.2f} USDT",
            'total_profit': f"{self.total_profit:+.2f} USDT",
            'consecutive_losses': self.consecutive_losses
        }

    def get_status(self):
        """Risk durumu - dashboard için"""
        return {
            'daily_loss': round(self.daily_loss, 2),
            'daily_loss_limit': Config.DAILY_LOSS_LIMIT,
            'daily_profit': round(self.daily_profit, 2),
            'daily_trades': self.daily_trades,
            'max_daily_trades': Config.MAX_DAILY_TRADES,
            'consecutive_losses': self.consecutive_losses,
            'max_consecutive_losses': Config.MAX_CONSECUTIVE_LOSSES,
            'total_profit': round(self.total_profit, 2),
            'win_rate': round((self.winning_trades / self.total_trades * 100) if self.total_trades else 0, 1),
            # Drawdown
            'current_drawdown': round(self.current_drawdown, 2),
            'max_drawdown': round(self.max_drawdown, 2),
            'max_drawdown_limit': Config.MAX_DRAWDOWN_PCT,
            'equity_peak': round(self.equity_peak, 2),
            'drawdown_paused': self.drawdown_triggered and self.drawdown_paused(),
            # Circuit breaker
            'circuit_open': self.circuit_open,
            'circuit_reason': self.circuit_reason or '',
            'recent_errors': len(self.errors),
            'unrealized_pnl': round(self.unrealized_pnl, 4),
            'effective_daily_loss': round(self.effective_daily_loss(), 4),
            'block_reason': self.block_reason() or '',
            'can_trade': self.block_reason() is None
        }
