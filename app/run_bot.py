"""
Ana Bot - Dashboard entegrasyonlu, AI destekli gelişmiş trading bot
Modlar:
  demo  -> Tamamen simule (API'siz)
  paper -> GERCEK piyasa verisi + SANAL bakiye (para harcanmaz)
  live  -> GERCEK para (dikkatli kullan!)
"""
import sys
import os
import time
import json
import argparse
import threading
import gc
import traceback
import signal
import atexit
from datetime import datetime, timezone

try:
    import psutil
    _HAS_PSUTIL = True
except ImportError:
    _HAS_PSUTIL = False

def _get_rss_mb():
    """Mevcut process'in RSS (MB) degeri. psutil yoksa None."""
    if not _HAS_PSUTIL:
        return None
    try:
        p = psutil.Process(os.getpid())
        return round(p.memory_info().rss / 1024 / 1024, 1)
    except Exception:
        return None

def _resource_snapshot():
    """Process kaynak kullanimi (psutil gerektirmez).

    Hosting sureci SIGKILL ile oldurdugunde olum kaydi yazilamaz; bu
    degerler heartbeat'e yazilir ki bir sonraki baslangicta sebebin
    bellek mi, CPU suresi mi, duvar saati limiti mi oldugu anlasilsin.
    """
    snap = {}
    try:
        import resource
        ru = resource.getrusage(resource.RUSAGE_SELF)
        snap['cpu_s'] = round(ru.ru_utime + ru.ru_stime, 1)
        snap['maxrss_mb'] = round(ru.ru_maxrss / 1024.0, 1)  # Linux: KB
    except Exception:
        pass
    try:
        with open('/proc/self/status', 'r') as f:
            for line in f:
                if line.startswith('VmRSS:'):
                    snap['rss_mb'] = round(int(line.split()[1]) / 1024.0, 1)
                elif line.startswith('Threads:'):
                    snap['threads'] = int(line.split()[1])
    except Exception:
        rss = _get_rss_mb()
        if rss is not None:
            snap['rss_mb'] = rss
    return snap


def _resource_limits():
    """Isletim sisteminin bu surece koydugu limitler (CPU, bellek)."""
    out = {}
    try:
        import resource
        for name in ('RLIMIT_CPU', 'RLIMIT_AS', 'RLIMIT_DATA', 'RLIMIT_NPROC'):
            lim = getattr(resource, name, None)
            if lim is None:
                continue
            soft, _hard = resource.getrlimit(lim)
            if soft != resource.RLIM_INFINITY and soft >= 0:
                out[name] = soft
    except Exception:
        pass
    return out


def _session_dir():
    """Oturum kayitlarinin tutuldugu dizin (state dosyasinin dizini)."""
    return os.path.dirname(os.environ.get(
        'BOT_STATE_FILE', os.path.join('data', 'bot_state.json'))) or 'data'


def _write_death_record(reason, signum, uptime):
    """
    Olum sebebini KALICI dizine yaz. Bir sonraki baslangic bunu okuyup
    Telegram'a "neden yeniden basladi" bilgisini verir. (/tmp paylasimli
    hostingde kalici olmayabilir.)
    """
    try:
        d = _session_dir()
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, '.last_death')
        # SIGTERM -> sys.exit -> atexit sirasi: atexit kaydi sinyal kaydinin
        # uzerine yazmasin (gercek sebep sinyaldir).
        if reason.startswith('Process exit') and os.path.isfile(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    prev = json.load(f)
                if 'Signal' in str(prev.get('reason')) and time.time() - float(prev.get('ts', 0)) < 30:
                    return
            except Exception:
                pass
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'reason': reason, 'signum': signum,
                       'uptime_min': uptime, 'ts': time.time()}, f)
    except Exception:
        pass


_PROC_START = time.time()


def _pid_alive(pid):
    """Linux'ta surec ayakta mi (/proc). Windows'ta os.kill(pid, 0) sureci
    OLDURDUGU icin kullanilmaz."""
    if not os.path.isdir('/proc'):
        return False
    try:
        with open('/proc/{0}/status'.format(pid), 'r') as f:
            for line in f:
                if line.startswith('State:'):
                    return 'Z' not in line.split()[1]  # zombi = cikmis
        return True
    except (IOError, OSError):
        return False


def _wait_for_predecessor(timeout=90):
    """Planli devirde yeni surec, eski surec cikana kadar bekler.

    Ayni anda iki bot calisirsa ayni seviyeye iki emir gidebilir; bu
    yuzden eski surec tamamen kapanmadan islem dongusu baslamaz.
    """
    pid = os.environ.pop('BOT_HANDOVER_FROM', '').strip()
    if not pid.isdigit():
        return
    pid = int(pid)
    deadline = time.time() + timeout
    while time.time() < deadline and _pid_alive(pid):
        time.sleep(0.5)
    if _pid_alive(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except Exception:
            pass


def _log_death(reason, signum=None):
    """Olum aninda son durumu logla - gercek sebebi bulmak icin."""
    try:
        rss = _get_rss_mb()
        uptime = 0
        try:
            with open('/tmp/bot_started_at', 'r') as f:
                started = float(f.read().strip())
                uptime = int((time.time() - started) / 60)
        except Exception:
            pass
        msg = "[DEATH] Bot sonlandi: {0}".format(reason)
        if signum is not None:
            msg += " (signal={0})".format(signum)
        if rss is not None:
            msg += " | RSS={0} MB".format(rss)
        msg += " | uptime={0} dk".format(uptime)
        # Hem stdout'a hem dosyaya yaz
        try:
            sys.stderr.write(msg + "\n")
            sys.stderr.flush()
        except Exception:
            pass
        try:
            with open('/tmp/bot_death.log', 'a') as f:
                f.write("{0} | {1}\n".format(datetime.now().isoformat(), msg))
        except Exception:
            pass
        _write_death_record(reason, signum, uptime)
    except Exception:
        pass

def _signal_handler(signum, frame):
    """SIGTERM/SIGINT yakalandiginda logla."""
    sig_name = {signal.SIGTERM: 'SIGTERM', signal.SIGINT: 'SIGINT',
                signal.SIGHUP: 'SIGHUP', signal.SIGKILL: 'SIGKILL'}.get(signum, str(signum))
    if signum == getattr(signal, 'SIGXCPU', None):
        sig_name = 'SIGXCPU (hosting CPU suresi limiti)'
    _log_death("Signal alindi: {0}".format(sig_name), signum)
    sys.exit(0)

# Signal handler'lari kaydet
try:
    signal.signal(signal.SIGTERM, _signal_handler)
    signal.signal(signal.SIGHUP, _signal_handler)
    if hasattr(signal, 'SIGXCPU'):
        signal.signal(signal.SIGXCPU, _signal_handler)
except Exception:
    pass

# Normal cikista da logla
atexit.register(_log_death, "Process exit (atexit)")

from config import Config
from bot.demo_exchange import DemoExchange
from bot.precision import round_price
from bot.market_analyzer import MarketAnalyzer
from bot.risk_manager import RiskManager
from bot.logger import log
from bot.telegram import get_notifier, get_command_listener
from bot.adaptive import AdaptiveEngine
from bot.learning import OnlineLearner
from bot.history_trainer import HistoryTrainer
from bot.scanner import CoinScanner
from bot import regime as regime_guard
from bot.grid_engine import GridEngine
from bot.trend_mode import TrendTrader
from bot.dca_mode import DcaBot
from bot.dca_broker import DcaBroker
from bot.market_feed import MarketFeed
from bot.database import get_db
from bot.trailing import MultiTakeProfit
from bot.kelly import KellySizer
from bot.metrics import PerformanceMetrics
from bot.orderbook import OrderBookAnalyzer
from bot.fifo import FifoTracker
from bot.ws_feed import WebSocketFeed, MultiSymbolManager
from bot.slippage import SlippageGuard
from bot.indicators import IndicatorEngine
from bot.mtf import MTFAnalyzer
from bot.audit import AuditTrail
from bot.position_manager import PositionManager
from bot.metrics_exporter import MetricsCollector
from bot.futures import FuturesExchange
from bot.llm_analyzer import LLMAnalyzer
from dashboard.server import state, start_dashboard, DashboardLogHandler

# Dashboard ayri surecte calistigi icin state paylasim dosyasi
# Shared hosting'de PHP dashboard state dosyasini okur -> web kokune yakin
# bir yol secilir (/tmp farkli namespace'te olabilir)
_DEFAULT_STATE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'data', 'bot_state.json')
os.environ.setdefault('BOT_STATE_FILE', _DEFAULT_STATE)


class TradingBot:
    """Gelişmiş trading botu"""

    def __init__(self, mode='demo'):
        self.mode = mode
        self.exchange = None
        self.analyzer = MarketAnalyzer()

        # --- Kalici veri katmani (SQLite) ---
        # Binance = para defteri (sadece okunur)
        # SQLite = bot karar gecmisi + ic durum (yazilir)
        # ONEMLI: RiskManager'a DB verilmeden once olusturulursa
        # risk sayaclari DB'ye yazilmaz ve her restart'ta sifirlanir.
        self.db = get_db()

        self.risk = RiskManager(db=self.db)
        self.adaptive = AdaptiveEngine()
        self.learner = OnlineLearner()
        self.grid_engine = GridEngine()
        self.strategy = None
        self.position = None
        self.running = False
        self.paused = False
        self.watch_mode = False
        self.cycle_count = 0
        self.grid_info = {'lower': 0, 'upper': 0, 'levels': []}
        self.started_at = None
        self.last_signal = None

        # --- Yeni motorlar ---
        self.trailers = {}            # level_index -> TrailingStop
        self.multi_tp = MultiTakeProfit()
        self.kelly = KellySizer()
        self.metrics = PerformanceMetrics(risk_free_rate_pct=Config.RISK_FREE_RATE)
        self.orderbook = OrderBookAnalyzer(
            depth=Config.ORDERBOOK_DEPTH,
            imbalance_threshold=Config.ORDERBOOK_IMBALANCE_THRESHOLD)
        self.fifo = FifoTracker()
        # WebSocket sembol listesi: futures modunda aktif sembol de eklenir.
        # Aksi halde ws_feed.get_price(trading_symbol) None doner ve
        # fiyat yine REST API'den alinir (calisir ama yavas).
        _ws_symbols = list(Config.TRADING_SYMBOLS or [])
        if Config.FUTURES_ENABLED and Config.FUTURES_SYMBOL not in _ws_symbols:
            _ws_symbols.append(Config.FUTURES_SYMBOL)
        self.ws_feed = WebSocketFeed(symbols=_ws_symbols,
                                     enabled=Config.WEBSOCKET_ENABLED)

        # --- Risk & yonetim motorlari ---
        self.slippage = SlippageGuard()
        self.indicators = IndicatorEngine()
        self.mtf = MTFAnalyzer()
        self.audit = AuditTrail()
        self.position_mgr = PositionManager(exchange=self.exchange, db=self.db)
        self.prom = MetricsCollector()
        self.llm = LLMAnalyzer()
        self.futures = None
        self.last_equity = 0.0
        self.cycle_errors = 0
        # Trading sembolu - futures modunda BTC/USDT:USDT olur
        self.trading_symbol = Config.SYMBOL
        # Funding bias: -1 (short bias) ... +1 (long bias)
        self._funding_bias = 0.0

        # Futures baglantisi (opsiyonel)
        if Config.FUTURES_ENABLED:
            self.futures = self._connect_futures()

        # Grid motoru modu: spot'ta short acilamaz -> sadece long+close
        # Futures modunda short da acilabilir.
        self.grid_engine.spot_mode = (self.futures is None)

        # KOMISYON: Binance USDT-M futures taker %0.05, spot %0.10.
        # Eskiden futures'ta da %0.10 varsayiliyordu -> grid adimi
        # "komisyonu karsilamiyor" denip islemlerin cogu ENGELLENIYORDU.
        # EXCHANGE_FEE_RATE .env'de acikca verilmisse ona dokunulmaz.
        if 'EXCHANGE_FEE_RATE' not in os.environ:
            Config.EXCHANGE_FEE_RATE = 0.0005 if self.futures else 0.001
        self.grid_engine.fee_rate = float(Config.EXCHANGE_FEE_RATE)
        self.trend_filter = None
        self._trend_refresh_ts = 0.0

        # --- Gecmis grafikten egitim (bot/history_trainer.py) ---
        # Son rapor DB'de saklanir: saatlik devirlerde yeniden egitilmez,
        # secilen ayar yeni surecte de uygulanir.
        self._train_thread = None
        self._trainer = None
        self._train_error = None
        self.training_report = {}
        self.trained_params = None
        self._chart_trades_cache = (0.0, [])
        self.scan_report = {}
        self.backtest_report = {}
        self.sim_live = []
        self._bt_thread = None
        self._bt_trainer = None
        try:
            rep = (self.db.get_model_state('history_training') if self.db else None) or {}
            if isinstance(rep, dict) and rep.get('ok'):
                self.training_report = rep
            for attr, key in (('scan_report', 'coin_scan'), ('backtest_report', 'panel_backtest')):
                val = (self.db.get_model_state(key) if self.db else None) or {}
                if isinstance(val, dict):
                    setattr(self, attr, val)
            val = (self.db.get_model_state('sim_vs_live') if self.db else None) or []
            if isinstance(val, list):
                self.sim_live = val
        except Exception:
            pass
        self.multi_symbol = MultiSymbolManager(symbols=Config.TRADING_SYMBOLS,
                                               enabled=Config.MULTI_SYMBOL_ENABLED)
        self.last_orderbook = None

        self._setup()

    def _connect_futures(self, tries=3, wait_s=5):
        """
        Futures baglantisi; gecici ag hatasinda yeniden dener.

        Eskiden TEK hatada bot bir saat boyunca "spot modda" calisiyordu: futures
        pozisyonlari yonetilmiyor, spot grid islem acabiliyordu. DCA modunda
        baglanti hic kurulamazsa bot baslamaz (cron yeniden baslatir).
        """
        err = None
        for n in range(1, tries + 1):
            try:
                fut = FuturesExchange()
                fut.connect()
                fut.set_watch_mode(self.watch_mode)
                return fut
            except Exception as e:
                err = e
                log.error("[FUTURES] Baglanamadi ({0}/{1}): {2}".format(n, tries, e))
                if n < tries:
                    time.sleep(wait_s)
        if self.mode == 'live' and getattr(Config, 'DCA_ENABLED', False) is True:
            raise RuntimeError('Futures baglantisi kurulamadi: {0}'.format(err))
        log.error("[FUTURES] Spot modda devam ediliyor")
        return None

    def _setup(self):
        """Bileşenleri hazırla"""
        from bot.strategy import GridStrategy

        if self.mode == 'demo':
            self.exchange = DemoExchange(initial_balance=10000.0, start_price=47000.0)

        elif self.mode == 'paper':
            from bot.paper_exchange import PaperExchange
            self.exchange = PaperExchange(initial_balance=10000.0)
            self.analyzer.exchange = self.exchange

        elif self.mode == 'live':
            from bot.exchange import Exchange
            self.exchange = Exchange()
            self.analyzer.exchange = self.exchange

            # Restart sonrasi mutabakat - acik emirleri temizle
            self.exchange.sync_position()

            # Futures modu aktifse emirler futures exchange'e gider
            if self.futures:
                log.info("[SETUP] Futures modu: emirler {0} icine gidecek".format(
                    Config.FUTURES_SYMBOL))
                self.exchange = self.futures
                self.analyzer.exchange = self.exchange
                self.position_mgr.exchange = self.exchange
                # Futures sembolunu kullan
                self.trading_symbol = Config.FUTURES_SYMBOL
                # ONEMLI: Analyzer'in sembol parametresi de esitlenmeli.
                # Aksi halde analyzer Config.SYMBOL (spot BTC/USDT)
                # mumlarini analyze eder ve grid araligi yanlis coin icin
                # hesaplanir (orn. ETH fiyatina BTC gridi).
                self.analyzer.symbol = self.trading_symbol

        else:
            raise ValueError("Gecersiz mod: {0}".format(self.mode))

        self.strategy = GridStrategy()

        # Analiz verisini yükle
        self.analyzer.fetch_analysis_data(self.trading_symbol)

        # Başlangıç grid hesapla
        self._update_grid()

        # Multi-level grid motorunu kur
        self._setup_grid_engine()

    def _get_price(self):
        """Anlik fiyat - her modda çalışır"""
        try:
            if hasattr(self.exchange, 'current_price'):
                return self.exchange.current_price
            if hasattr(self.exchange, 'get_current_price'):
                return self.exchange.get_current_price()
            ticker = self.exchange.get_ticker(self.trading_symbol)
            return ticker['last'] if ticker else 0
        except Exception:
            return 0

    def _update_grid(self, price=None):
        """Grid aralığını güncelle (dinamik veya sabit)"""
        if price is None:
            price = self._get_price()

        # Egitimin sectigi stop mesafesi (yeni acilan pozisyonlara uygulanir)
        self.grid_engine.stop_loss_pct = self._trained('stop_pct', None)
        self.grid_engine.max_open_positions = int(self._trained(
            'max_positions', getattr(Config, 'MAX_GRID_POSITIONS', self.grid_engine.max_open_positions)))
        if Config.DYNAMIC_GRID and price > 0:
            # Egitimin sectigi grid genisligi (yoksa .env ayari)
            self.analyzer.range_override_pct = (getattr(self, 'trained_params', None) or {}).get('range_pct')
            info = self.analyzer.calculate_dynamic_grid(price)
            self.strategy.lower = info['lower']
            self.strategy.upper = info['upper']
            self.strategy.grid_prices = self.strategy._calculate_grid()
            self.grid_info = {
                'lower': info['lower'],
                'upper': info['upper'],
                'levels': [round_price(p) for p in self.strategy.grid_prices],
                'trend': info['trend'],
                'volatility': info['volatility'],
                'rsi': info['rsi'],
                'step_pct': info.get('step_pct', 0),
                'level_count': info.get('level_count', Config.GRID_LEVELS)
            }
            self._enforce_min_range()
        else:
            self.grid_info = {
                'lower': self.strategy.lower,
                'upper': self.strategy.upper,
                'levels': [round_price(p) for p in self.strategy.grid_prices],
                'trend': self.analyzer.current_regime,
                'volatility': self.analyzer.calculate_volatility(),
                'rsi': round(self.analyzer.calculate_rsi(), 1),
                'step_pct': 0,
                'level_count': Config.GRID_LEVELS
            }

        return self.grid_info

    def _setup_grid_engine(self):
        """Grid engine'i mevcut grid araligi ile kur"""
        if self.grid_info['lower'] <= 0:
            return

        levels = self._tradeable_level_count()
        self.grid_engine.setup(
            self.grid_info['lower'],
            self.grid_info['upper'],
            levels
        )

        # Bot yeniden basladiginda borsada ACIK pozisyonlar kalmis olabilir
        # (restart sirasinda grid pozisyonlari hafizadan kaybolur).
        # Bu pozisyonlari geri yukle veya en azindan muhasebeye al.
        self._reconcile_open_positions()

    def _enforce_min_range(self):
        """grid_info araligini GRID_MIN_RANGE_PCT'nin altina indirme."""
        lower = float(self.grid_info.get('lower') or 0)
        upper = float(self.grid_info.get('upper') or 0)
        if lower <= 0 or upper <= lower:
            return
        min_range = float(getattr(Config, 'GRID_MIN_RANGE_PCT', 3.0))
        range_pct = (upper - lower) / lower * 100
        if range_pct >= min_range:
            return
        mid = (lower + upper) / 2
        half = mid * min_range / 100 / 2
        self.grid_info['lower'] = round(mid - half, 8)
        self.grid_info['upper'] = round(mid + half, 8)

    def _tradeable_level_count(self):
        """
        Grid seviye sayisini, her adim komisyon + minimum kari KARSILAYACAK
        sekilde sec. Aralik cok darsa simetrik olarak genislet.

        KRITIK: Dinamik grid dar araliklarda (orn. %1.2 / 10 seviye =
        %0.13 adim) komisyon esiginin (%0.28) altinda kaliyordu ve
        is_step_profitable() HER acilisi engelliyordu -> bot hic al-sat
        yapmiyordu.
        """
        lower = float(self.grid_info.get('lower') or 0)
        upper = float(self.grid_info.get('upper') or 0)
        wanted = max(2, int((getattr(self, 'trained_params', None) or {}).get('levels') or Config.GRID_LEVELS))
        if lower <= 0 or upper <= lower:
            return wanted
        fee_pct = float(Config.EXCHANGE_FEE_RATE) * 2 * 100
        required = (fee_pct + float(getattr(Config, 'GRID_MIN_PROFIT_PCT', 0.08))) * 1.05
        range_pct = (upper - lower) / lower * 100
        min_range = float(getattr(Config, 'GRID_MIN_RANGE_PCT', 3.0))
        if range_pct < min_range:
            mid = (lower + upper) / 2
            half = mid * min_range / 100 / 2
            self.grid_info['lower'] = round(mid - half, 8)
            self.grid_info['upper'] = round(mid + half, 8)
            log.info("[GRID] Aralik %{0:.2f} -> %{1:.2f} (GRID_MIN_RANGE_PCT)".format(
                range_pct, min_range))
            lower, upper = self.grid_info['lower'], self.grid_info['upper']
            range_pct = min_range
        max_levels = int(range_pct / required) + 1
        if max_levels < 3:
            mid = (lower + upper) / 2
            half = mid * (required * 2) / 100 / 2 * 1.02
            self.grid_info['lower'] = round(mid - half, 8)
            self.grid_info['upper'] = round(mid + half, 8)
            log.warning("[GRID] Aralik komisyon icin cok dar ({0:.3f}%) - {1:.2f}-{2:.2f} "
                        "olarak genisletildi".format(range_pct, self.grid_info['lower'],
                                                     self.grid_info['upper']))
            return 3
        levels = max(2, min(wanted, max_levels))
        if levels < wanted:
            log.info("[GRID] Seviye sayisi {0} -> {1} (adim >= %{2:.3f} komisyon+kar)".format(
                wanted, levels, required))
        return levels

    def _check_close_sentinel(self):
        """
        Dashboard'dan gonderilen manuel kapatma komutunu kontrol et.

        data/.close_positions dosyasi varsa:
          - JSON icerigi: {symbol, reason, ts, user}
          - Tum acik pozisyonlari market emriyle kapat
          - Sentinel dosyasini sil (tek seferlik)

        KRITIK: Bu metod _cycle() basinda cagrilir. Sentinel 60 dk'dan
        eski ise yoksayilir (takilmis komut sonsuza kadar tekrar tetiklenmesin).
        """
        sentinel = os.path.join(os.path.dirname(os.environ.get(
            'BOT_STATE_FILE', os.path.join('data', 'bot_state.json'))), '.close_positions')
        if not os.path.isfile(sentinel):
            return
        try:
            mtime = os.path.getmtime(sentinel)
            age = time.time() - mtime
            if age > 3600:
                log.warning("[CLOSE] Eski kapatma komutu ({}s) - yoksayiliyor".format(int(age)))
                try:
                    os.remove(sentinel)
                except Exception:
                    pass
                return

            with open(sentinel, 'r', encoding='utf-8') as f:
                payload = json.loads(f.read() or '{}')
            target_symbol = payload.get('symbol', '') or ''
            reason = payload.get('reason', 'manual')
            log.warning("[CLOSE] Manuel kapatma komutu alindi (symbol={}, reason={})".format(
                target_symbol or 'ALL', reason))

            # Sentinel'i hemen sil (tekrar tekrar islenmesin)
            try:
                os.remove(sentinel)
            except Exception:
                pass

            # Acik pozisyonlari kapat
            closed = 0
            for lv in self.grid_engine.levels:
                if not lv.is_open or not lv.position:
                    continue
                # Sembol filtresi (bos ise hepsi)
                if target_symbol and lv.position.get('symbol', self.trading_symbol) != target_symbol:
                    continue
                try:
                    amount = abs(float(lv.position.get('amount', 0)))
                    if amount <= 0:
                        continue
                    ticker = self.exchange.get_ticker(self.trading_symbol)
                    price = float(ticker['last']) if ticker else lv.price
                    log.warning("[CLOSE] Seviye {0} kapatiliyor: {1:.6f} @ {2:.2f}".format(
                        lv.index, amount, price))
                    self._execute_grid_close(lv, price, force=True, reason='manual_close')
                    closed += 1
                except Exception as e:
                    log.error("[CLOSE] Seviye {0} kapatma hatasi: {1}".format(lv.index, e))

            trend = self._get_trend()
            if trend is not None and trend.pos and (
                    not target_symbol or target_symbol == self.trading_symbol):
                try:
                    ticker = self.exchange.get_ticker(self.trading_symbol)
                    tp = float(ticker['last']) if ticker else float(trend.pos['entry'])
                    if trend.close_now(tp, reason='TREND_MANUAL'):
                        closed += 1
                except Exception as e:
                    log.error("[CLOSE] Trend pozisyonu kapatma hatasi: {0}".format(e))
            for xt in (self._get_trend_extras() if trend is not None else []):
                if not xt.pos or (target_symbol and target_symbol != xt.symbol):
                    continue
                try:
                    tk = xt.ex.get_ticker(xt.symbol)
                    xp = float(tk['last']) if tk else float(xt.pos['entry'])
                    if xt.close_now(xp, reason='TREND_MANUAL'):
                        closed += 1
                except Exception as e:
                    log.error("[CLOSE] {0} trend pozisyonu kapatma hatasi: {1}".format(xt.symbol, e))
            dca = self._get_dca()
            for sym in (list(dca.deals) if dca is not None else []):
                if (not target_symbol or target_symbol == sym) and dca.close_now(sym):
                    closed += 1

            if closed > 0:
                log.warning("[CLOSE] {0} pozisyon kapatildi (sebep: {1})".format(closed, reason))
                self._log_event('manual_close', '{0} pozisyon kapatildi'.format(closed))
            else:
                log.info("[CLOSE] Acik pozisyon bulunamadi (symbol={})".format(target_symbol or 'ALL'))
        except Exception as e:
            log.error("[CLOSE] Sentinel okuma hatasi: {0}".format(e))
            try:
                os.remove(sentinel)
            except Exception:
                pass

    def _reconcile_open_positions(self):
        """
        Borsadaki gercek BTC bakiyesini grid pozisyonlari ile mutabakata al.

        Restart sonrasi grid pozisyonlari hafizadan kaybolur ama borsada
        BTC kalir. Bu durumda:
        - Borsada BTC varsa, en yakin seviyeye gercek bir pozisyon olustur
          (boylece bot onu kapatabilir)
        - Yoksa hicbir sey yapilmaz

        Bu olmadan bot, borsadaki acik pozisyonlari hicbir zaman kapatamaz.

        KRITIK (2026-12-19): SHORT pozisyonlarda bakiye NEGATIFTIR.
        Eski kod "btc_balance <= 0" kontrolu ile "borsada hicbir sey yok"
        varsayiyordu -> short pozisyon varken bile DB'deki ACIK kayit
        siliniyordu (borsada pozisyon varken!) ve bot pozisyonu hic
        kapanmiyordu. Artik "borsada pozisyon var mi" kontrolu borsadaki
        GERCEK pozisyon listesinden yapilir (isaretten bagimsiz).
        """
        if self._dca_enabled():
            return          # DCA modunda grid islem acmaz, borsadaki pozisyonlari da sahiplenmez
        trend = self._get_trend()
        if trend is not None and trend.has_position():
            log.info("[GRID] Mutabakat atlandi: borsadaki pozisyon TREND moduna ait")
            return
        # Borsada GERCEK pozisyon sayisi (long veya short, isaretten bagimsiz).
        # Bu, "borsada hicbir sey yok" kontrolunun dogru yoludur.
        # KRITIK: Futures'ta pozisyonlar strict okunur. Eskiden API hatasi
        # [] donuyor, bot bunu "borsada pozisyon yok" sanip grid ve DB
        # kayitlarini SILIYORDU -> gercek pozisyon sahipsiz kaliyordu.
        exchange_positions = []
        is_futures_exchange = hasattr(self.exchange, 'get_net_position')
        try:
            getter = getattr(self.exchange, 'get_positions', None)
            if is_futures_exchange:
                exchange_positions = self.exchange.get_positions(strict=True) or []
            elif callable(getter):
                exchange_positions = getter() or []
        except Exception as e:
            log.error("[GRID] Mutabakat ERTELENDI: borsa pozisyonlari okunamadi ({0}). "
                      "Kayitlara dokunulmadi.".format(e))
            return

        if is_futures_exchange:
            btc_balance = 0.0
            for p in exchange_positions:
                c = float(p.get('contracts') or 0)
                btc_balance += c if p.get('side') == 'long' else -c
        else:
            try:
                btc_balance = float(self.exchange.get_btc_balance() or 0)
            except Exception as e:
                log.error("[GRID] Mutabakat: BTC bakiyesi alinamadi: {0}".format(e))
                return

        has_exchange_position = len(exchange_positions) > 0

        already_open = [lv for lv in self.grid_engine.levels if lv.is_open]
        if not has_exchange_position:
            # Borsada HICBIR pozisyon YOK (ne long ne short). Eger grid
            # hafizasi veya DB'de acik pozisyon varsa bunlar HAYALET
            # pozisyonlardir:
            # - Borsada satildi ama bot'a yansimadi, ya da
            # - Bot yeniden basladiginda borsada zaten satilmis idi.
            # ONEMLI: Bu temizlenmezse bot sonsuza kadar kapanis emri
            # gonderir ("BTC yetersiz") ve pozisyon hic kapanmaz.
            #
            # NOT: Bakiye 0 veya negatif OLABILIR (short pozisyon).
            # Bu yuzden bakiyeye degil, borsadaki pozisyon listesine
            # bakilir. Aksi halde short pozisyon varken kayit silinirdi.
            stale = False
            for lv in already_open:
                if lv.position:
                    stale = True
                    log.warning("[GRID] MUTABAKAT: Borsada pozisyon yok ama Seviye {0} "
                                "acik gorunuyor ({1:.8f}) - hayalet pozisyon "
                                "temizleniyor".format(
                                    lv.index, lv.position.get('amount', 0)))
                    lv.position = None
                    lv.trades = 0

            if self.db:
                try:
                    db_open = self.db.open_positions(self.trading_symbol)
                    if db_open:
                        log.warning("[GRID] MUTABAKAT: DB'de {0} acik pozisyon var "
                                    "ama borsada pozisyon yok - kayitlar temizleniyor".format(
                                        len(db_open)))
                        for p in db_open:
                            self.db.close_position(p.get('level_index'),
                                                  float(p.get('entry_price') or 0),
                                                  0.0)
                except Exception as e:
                    log.warning("[DB] Hayalet pozisyon temizlenemedi: {0}".format(e))

            if stale:
                log.info("[GRID] MUTABAKAT tamamlandi - hayalet pozisyonlar temizlendi")
            return

        # Borsada pozisyon VAR. Bakiye isareti yonu gosterir
        # (negatif = short, pozitif = long).
        is_short = btc_balance < 0
        log.info("[GRID] Mutabakat: Borsada {0} pozisyon var (bakiye {1:.6f}{2})".format(
            len(exchange_positions), btc_balance,
            ', SHORT' if is_short else ', LONG'))

        if already_open:
            # Grid pozisyonlari zaten var - mutabakat sadece kontrol
            total = sum(lv.position.get('amount', 0) for lv in already_open)
            log.info("[GRID] Mutabakat: {0} acik pozisyon, toplam {1:.6f} "
                     "(borsa: {2:.6f}, {3})".format(
                         len(already_open), total, btc_balance,
                         'SHORT' if is_short else 'LONG'))
            return

        # --- ADIM 1: DB'de kayitli acik pozisyon var mi? ---
        # DB gercek giris fiyatini korudugu icin en dogru yol budur.
        db_positions = []
        if self.db:
            try:
                # ONEMLI: Sembol filtresi. Coin secimi ile sembol
                # degistiginde eski coin'in pozisyonlari yuklenmemeli.
                db_positions = self.db.open_positions(self.trading_symbol)
            except Exception:
                db_positions = []

        if db_positions:
            log.info("[DB] Mutabakat: {0} acik pozisyon DB'den geri yukleniyor".format(
                len(db_positions)))
            loaded = 0
            used_levels = set()
            for p in db_positions:
                lv = None
                entry = float(p.get('entry_price') or 0)
                amt = float(p.get('amount') or 0)
                if entry <= 0 or amt == 0:
                    continue

                # KRITIK: Yon SEVIYENIN side alaniyla tasinir, miktar HER
                # ZAMAN pozitiftir. Eski kod short miktarini negatif
                # yaziyordu -> preview_close() "amount <= 0" deyip None
                # donuyordu ve geri yuklenen short'lar HIC kapatilamiyordu
                # (stop-loss, trailing, manuel kapatma dahil).
                # Yon: once DB'deki kayit, yoksa miktar isareti, yoksa borsa.
                db_side = (p.get('side') or '').lower()
                if db_side not in ('buy', 'sell'):
                    db_side = 'sell' if (amt < 0 or is_short) else 'buy'
                amt = abs(amt)

                # ONEMLI: index ile eslestirme KIRILIR. Grid yeniden
                # kuruldugunda (fiyat %15+ degisti) level.index degisiyor,
                # DB'deki eski index artik o seviyeyi gostermiyor.
                # Dogru eslestirme: GIRIS FIYATINA EN YAKIN seviye.
                best_dist = float('inf')
                for candidate in self.grid_engine.levels:
                    if candidate.index in used_levels:
                        continue
                    if candidate.position is not None:
                        continue
                    dist = abs(candidate.price - entry)
                    if dist < best_dist:
                        best_dist = dist
                        lv = candidate

                # index ile eslesme de dene (grid degismediyse)
                if lv is None:
                    for candidate in self.grid_engine.levels:
                        if candidate.index == p.get('level_index'):
                            lv = candidate
                            break

                if lv is None:
                    continue
                try:
                    # KRITIK: Seviyenin yonu DB'deki yonle ayni olmali.
                    # Grid yeniden kurulunca eski bir long 'sell'
                    # seviyesine denk gelebiliyordu -> "kapanis" BUY
                    # gonderip long'u IKIYE KATLIYORDU.
                    lv.side = db_side
                    self.grid_engine.open_position(lv, entry)
                    lv.position['amount'] = amt
                    lv.position['time'] = p.get('opened_at') or datetime.now().strftime('%H:%M:%S')
                    # Acilis zamani DB'den: en uzun tutma suresi her
                    # yeniden baslatmada sifirlanmasin.
                    try:
                        if p.get('opened_ts'):
                            lv.position['opened_ts'] = float(p['opened_ts']) / 1000.0
                    except (TypeError, ValueError):
                        pass
                    # Acilis anindaki piyasa durumu (ogrenme icin) - DB'den
                    try:
                        if p.get('entry_signal'):
                            lv.position['entry_signal'] = json.loads(p['entry_signal'])
                    except (TypeError, ValueError):
                        pass
                    used_levels.add(lv.index)
                    loaded += 1
                    if self.db and (p.get('level_index') != lv.index or
                                    (p.get('side') or '') != db_side):
                        try:
                            self.db.reassign_position(p.get('id'), lv.index, db_side)
                        except Exception:
                            pass
                    # FIFO defteri de geri yuklenmeli. Aksi halde
                    # "Toplam BTC" 0 gosterir ve kapanista kazanc
                    # hesaplanamaz (short lot defterde yok).
                    try:
                        if db_side == 'sell':
                            self.fifo.add_short(entry, amt,
                                               p.get('opened_at') or
                                               datetime.now().strftime('%H:%M:%S'))
                        else:
                            self.fifo.add(entry, amt,
                                          p.get('opened_at') or
                                          datetime.now().strftime('%H:%M:%S'))
                    except Exception:
                        pass
                    log.info("[DB] Seviye {0} geri yuklendi: {1:.6f} @ {2:.2f} ({3})".format(
                        lv.index, amt, entry, 'SHORT' if db_side == 'sell' else 'LONG'))
                except Exception:
                    continue
            if loaded > 0:
                log.warning("[GRID] MUTABAKAT: {0} pozisyon DB'den geri yuklendi".format(loaded))
                return

        # --- ADIM 2: DB'de kayit yok -> borsadaki pozisyonu en yakin seviyeye bagla ---
        # Borsada pozisyon var ama grid hafizasi bos -> gercek pozisyon olustur
        log.warning("[GRID] MUTABAKAT: Borsada {0:.6f} ({1}) var ama grid hafizasi bos! "
                    "Pozisyon geri yukleniyor.".format(
                        btc_balance, 'SHORT' if is_short else 'LONG'))

        # En yakin seviyeyi bul
        try:
            ticker = self.exchange.get_ticker(self.trading_symbol)
            price = float(ticker['last']) if ticker else self.grid_info['lower']
        except Exception:
            price = self.grid_info['lower']

        # Futures modunda SHORT pozisyon da mutabakata alinmali.
        # ONEMLI: Sadece 'buy' seviyeleri araniyordu -> futures'ta short
        # pozisyon hic geri yuklenmiyor ve kapanamiyordu.
        # BTC bakiyesi negatifse -> short pozisyon (sat).
        # NOT: is_short yukarida hesaplandi (borsa pozisyon listesinden).
        abs_btc = abs(btc_balance)

        best = None
        best_dist = float('inf')
        for lv in self.grid_engine.levels:
            if self.futures:
                # Futures: long seviyeler AL, short seviyeler SAT
                wanted_side = 'sell' if is_short else 'buy'
                if lv.side != wanted_side:
                    continue
            else:
                # Spot: sadece AL
                if lv.side != 'buy':
                    continue
            dist = abs(lv.price - price)
            if dist < best_dist:
                best_dist = dist
                best = lv

        if best is None:
            # Futures'ta istenen yon bulunamadi -> zoraki en yakin seviye
            if not self.futures:
                return
            for lv in self.grid_engine.levels:
                dist = abs(lv.price - price)
                if dist < best_dist:
                    best_dist = dist
                    best = lv
            if best is None:
                return
            best.side = 'sell' if is_short else 'buy'

        # Gercek pozisyon olustur (ortalama giris fiyati bilinmiyor ->
        # mevcut fiyattan yaklasim). Bot bu pozisyonu fiyat yukselince kapatir.
        self.grid_engine.open_position(best, price)
        # Miktar HER ZAMAN pozitif; yon seviyenin side alanindadir.
        best.side = 'sell' if is_short else 'buy'
        pos_amount = abs_btc
        self.grid_engine.levels[best.index].position['amount'] = pos_amount
        self.grid_engine.levels[best.index].position['time'] = (
            datetime.now().strftime('%H:%M:%S'))
        log.warning("[GRID] MUTABAKAT: Seviye {0} gercek pozisyon olarak yuklendi "
                    "- {1:.6f} BTC ({2}) @ {3:.2f}".format(
                        best.index, pos_amount, 'SHORT' if is_short else 'LONG', price))

        # DB'ye kaydet (restart sonrasi geri yuklenebilsin)
        if self.db:
            try:
                self.db.open_position(best.index, best.side, price, pos_amount,
                                      status='reconciled',
                                      symbol=self.trading_symbol)
            except Exception as e:
                log.warning("[DB] Mutabakat pozisyonu kaydedilemedi: {0}".format(e))

        # Bu pozisyonu ISLEM GECMISI'ne de ekle. Yoksa dashboard'da
        # "Henuz islem yok" gorunur ve kullanici borsada BTC oldugunu
        # gorup bot'un neden bos durdugunu anlamaz.
        # TEKRAR KONTROLU: her yeniden baslatmada ayni pozisyon icin
        # yeni kayit eklenmesin (islem gecmisi duplicate ile dolar).
        reason_tag = 'GRID_L{0}_RECONCILE'.format(best.index)
        try:
            existing = state.data.get('trades', [])
            already = any(
                (tr.get('reason') or '').startswith('GRID_L{0}_RECONCILE'.format(best.index))
                and tr.get('closed') is not True
                for tr in existing
            )
            if already:
                log.info("[GRID] Mutabakat pozisyonu islem gecmisinde zaten var "
                        "(duplicate eklenmedi)")
            else:
                state.add_trade({
                    'time': datetime.now().strftime('%H:%M:%S'),
                    'side': 'sell' if is_short else 'buy',
                    'price': round_price(price),
                    'amount': round(pos_amount, 6),
                    'profit': 0,
                    'reason': reason_tag,
                    'closed': False
                })
                log.info("[GRID] Mutabakat pozisyonu islem gecmisine eklendi")
        except Exception as e:
            log.warning("[GRID] Islem gecmisine eklenemedi: {0}".format(e))

    def _update_grid_pnl(self, price):
        """Acik grid pozisyonlarinin PnL'sini guncelle"""
        for level in self.grid_engine.get_open_levels():
            if not level.position:
                continue
            entry = level.position.get('price')
            if not entry:
                continue
            if level.side == 'buy':
                pnl = ((price - entry) / entry) * 100
            else:
                pnl = ((entry - price) / entry) * 100
            level.position['pnl_pct'] = pnl

    def start(self):
        """Botu başlat"""
        log.info("=" * 60)
        log.info(f"🚀 {self.mode.upper()} TRADING BOT BAŞLATILDI")
        log.info("=" * 60)

        initial_balance = self.exchange.get_balance()['total']
        state.update(mode=self.mode.upper(), running=True,
                     watch_mode=self.watch_mode,
                     initial_balance=round(initial_balance, 2))

        if self.mode == 'demo':
            log.info("[SIMULASYON] Gercek para riski YOK")
        elif self.mode == 'paper':
            log.info("[PAPER] Gercek fiyat kullanilir, para harcanmaz")
        elif self.mode == 'live':
            log.warning("[CANLI] !!! GERCEK PARA KULLANILIYOR !!!")

        # Telegram bildirimi (sadece ilk baslatmada veya 1 saatten uzun aradan sonra)
        notifier = get_notifier()
        data_dir = os.path.dirname(os.environ.get('BOT_STATE_FILE', _DEFAULT_STATE))
        last_start_file = os.path.join(data_dir, '.last_start_notify')
        try:
            prev = self._previous_session_info(data_dir)
            self.last_restart_info = prev
            log.warning("[START] Onceki oturum: {0}".format(prev))
            log.warning("[START] Surec limitleri: {0} | kaynak: {1}".format(
                _resource_limits() or 'yok', _resource_snapshot()))
            hours = float(os.getenv('RESTART_NOTIFY_HOURS', '24'))
            # Rutin (hosting kaynakli) yeniden baslatmalar en fazla N saatte bir
            # bildirilir; cokme / beklenmeyen cikis HER ZAMAN bildirilir.
            should_notify = prev['kind'] in ('first', 'exit', 'crash')
            # Teshis verisi (RAM/CPU) ilk kez olustugunda bir kez bildir
            diag_flag = os.path.join(data_dir, '.restart_diag_sent')
            if prev.get('last_stats') and not os.path.isfile(diag_flag):
                should_notify = True
                try:
                    with open(diag_flag, 'w') as f:
                        f.write(str(time.time()))
                except OSError:
                    pass
            if not should_notify:
                last_ts = (os.path.getmtime(last_start_file)
                           if os.path.isfile(last_start_file) else 0)
                should_notify = (time.time() - last_ts) >= hours * 3600
            if should_notify:
                lines = ["<b>Bot {0} - {1}</b>".format(
                    'baslatildi' if prev['kind'] == 'first' else 'yeniden basladi',
                    self.mode.upper())]
                if prev['kind'] != 'first':
                    lines.append("Onceki oturum: {0} dk".format(prev.get('uptime_min', '?')))
                    lines.append("Sebep: {0}".format(prev['reason']))
                    lines.append("Son 24 saatte {0} yeniden baslatma".format(
                        prev.get('restarts_24h', 1)))
                    st = prev.get('last_stats') or {}
                    if st:
                        lines.append("Son durum: RAM {0} MB (tepe {1}), CPU {2} sn".format(
                            st.get('rss_mb', '?'), st.get('maxrss_mb', '?'),
                            st.get('cpu_s', '?')))
                limits = _resource_limits()
                if limits:
                    lines.append("Hosting limitleri: {0}".format(
                        ', '.join('{0}={1}'.format(k, v) for k, v in sorted(limits.items()))))
                lines.append("Dashboard: {0}".format(
                    os.getenv('DASHBOARD_URL', 'https://emrahkadi.com')))
                notifier.send("\n".join(lines))
                with open(last_start_file, 'w') as f:
                    f.write(str(time.time()))
        except Exception as e:
            log.warning("[START] Baslangic bildirimi hatasi: {0}".format(e))

        # Websocket besleyici
        if Config.WEBSOCKET_ENABLED:
            self.ws_feed.start()

        # Coklu sembol
        if Config.MULTI_SYMBOL_ENABLED:
            for sym in Config.TRADING_SYMBOLS:
                try:
                    ticker = self.exchange.get_ticker(sym)
                    if ticker and ticker.get('last'):
                        price = ticker['last']
                        info = self.analyzer.calculate_dynamic_grid(price)
                        self.multi_symbol.setup(sym, info['lower'], info['upper'],
                                                Config.GRID_LEVELS)
                        log.info("[MULTI] {0} grid kuruldu: {1:.0f}-{2:.0f}".format(
                            sym, info['lower'], info['upper']))
                except Exception as e:
                    log.warning("[MULTI] {0} kurulamadi: {1}".format(sym, e))

        self.started_at = datetime.now()
        self.running = True
        # Olum loglamasi icin baslangic zamanini kaydet
        try:
            with open('/tmp/bot_started_at', 'w') as f:
                f.write(str(time.time()))
        except Exception:
            pass
        # Ilk heartbeat - cron botu "ayakta" olarak gorun
        self._write_heartbeat()
        self._start_heartbeat_thread()
        # Dashboard'dan "Durdur" denmisse cron yeniden baslatsa bile
        # bot duraklatilmis kalir ("Baslat" gelene kadar islem acmaz).
        if os.path.exists(self._stop_flag_file()):
            self.paused = True
            state.update(paused=True, running=False)
            log.warning("[CONTROL] Dashboard durdurma bayragi var - bot "
                        "duraklatilmis basliyor (Baslat ile devam eder)")
        self._run_loop()

    def stop(self):
        """Botu durdur"""
        log.info("[STOP] Bot durduruluyor...")
        self.running = False
        state.update(running=False)

        # Telegram bildirimi
        notifier = get_notifier()
        stats = self.exchange.get_stats()
        notifier.notify_status("DURDURULDU", stats)

    def emergency_stop(self):
        """ACIL DURDURMA - tum emirleri iptal et"""
        log.warning("=" * 60)
        log.warning("[EMERGENCY STOP] ACIL DURDURMA baslatildi!")
        log.warning("=" * 60)

        self.running = False
        self.paused = True

        if hasattr(self.exchange, 'cancel_all_orders'):
            self.exchange.cancel_all_orders()

        # KRITIK: Onceden sadece emirler iptal ediliyordu; kaldiracli
        # pozisyonlar ACIK ve izlenmeden kaliyordu. Artik (varsayilan)
        # tum pozisyonlar reduceOnly ile kapatilir.
        closed_msg = ''
        if getattr(Config, 'EMERGENCY_CLOSE_POSITIONS', True):
            try:
                price = 0.0
                ticker = self.exchange.get_ticker(self.trading_symbol)
                if ticker:
                    price = float(ticker.get('last') or 0)
                n = self._close_all_levels(price, reason='EMERGENCY')
                trend = self._get_trend()
                if trend is not None and trend.pos and trend.close_now(price, reason='EMERGENCY'):
                    n += 1
                for xt in (self._get_trend_extras() if trend is not None else []):
                    try:
                        tk = xt.ex.get_ticker(xt.symbol)
                        xp = float((tk or {}).get('last') or 0) or float((xt.pos or {}).get('entry') or 0)
                        if xt.pos and xt.close_now(xp, reason='EMERGENCY'):
                            n += 1
                        xt.ex.flatten_position(xp or None)
                        xt.ex.cancel_stops()
                    except Exception as e:
                        log.error("[EMERGENCY STOP] {0} kapatma hatasi: {1}".format(xt.symbol, e))
                dca = self._get_dca()
                for _ in range(3 if dca is not None else 0):
                    n += dca.close_all('EMERGENCY')
                    if not dca.deals:
                        break
                    time.sleep(1)
                if self._is_live_futures():
                    self.futures.flatten_position(price or None)
                    self.futures.ensure_protective_stop(Config.PROTECTIVE_STOP_PCT)
                closed_msg = ' {0} pozisyon kapatildi.'.format(n)
                if dca is not None and dca.deals:
                    closed_msg += ' KAPATILAMAYAN: {0} - borsayi kontrol et!'.format(
                        ', '.join(x.split('/')[0] for x in dca.deals))
            except Exception as e:
                log.error("[EMERGENCY STOP] Pozisyon kapatma hatasi: {0}".format(e))
                closed_msg = ' POZISYON KAPATILAMADI - borsayi kontrol et!'

        state.update(running=False, paused=True)
        log.warning("[EMERGENCY STOP] Tum emirler iptal edildi, bot durduruldu." + closed_msg)

        # Telegram bildirimi
        notifier = get_notifier()
        notifier.send("ACIL DURDURMA!\nTum emirler iptal edildi." + closed_msg)

    def _make_trend(self, fut, symbol, state_key=None, label=None):
        return TrendTrader(
            fut, symbol, db=self.db,
            channel=Config.TREND_CHANNEL_BARS, atr_mult=Config.TREND_ATR_MULT,
            atr_period=Config.TREND_ATR_PERIOD, timeframe=Config.TREND_TIMEFRAME,
            fee_rate=self._taker_fee_rate(getattr(self, '_fee_status', None)),
            notify=lambda m: get_notifier().send(m),
            record_trade=lambda t: state.add_trade(
                {k: t[k] for k in ('time', 'side', 'price', 'amount', 'profit', 'reason', 'closed', 'symbol')
                 if k in t}),
            max_dd_pct=getattr(Config, 'TREND_MAX_DRAWDOWN_PCT', 35),
            daily_loss_pct=getattr(Config, 'TREND_DAILY_LOSS_PCT', 10),
            dd_pause_h=getattr(Config, 'TREND_DD_PAUSE_HOURS', 24),
            trail_minutes=getattr(Config, 'TREND_TRAIL_MINUTES', 60),
            breakeven_atr=getattr(Config, 'TREND_BREAKEVEN_ATR', 0),
            lock_pct=getattr(Config, 'TREND_LOCK_PCT', 0),
            lock_after_atr=getattr(Config, 'TREND_LOCK_AFTER_ATR', 2.0),
            take_profit_pct=getattr(Config, 'TREND_TAKE_PROFIT_PCT', 0),
            state_key=state_key, label=label)

    def _get_trend(self):
        """Trend modu aktifse motoru (gerekirse olusturup) dondurur."""
        if str(getattr(Config, 'TRADING_STRATEGY', 'grid')).lower() != 'trend':
            return None
        if not self._is_live_futures():
            return None
        tr = getattr(self, '_trend', None)
        if tr is None or tr.symbol != self.trading_symbol:
            tr = self._make_trend(self.futures, self.trading_symbol)
            self._trend = tr
            if not self._dca_enabled():
                log.info("[TREND] Trend modu aktif: {0} mum kanal, {1} ATR stop, {2}".format(
                    tr.channel, tr.k, tr.timeframe))
        return tr

    def _trend_extra_symbols(self):
        """Sepetteki ana coin disindaki semboller (TREND_SYMBOLS)."""
        main = str(getattr(self, 'trading_symbol', '') or '')
        out = []
        for sym in list(getattr(Config, 'TREND_SYMBOLS', None) or []):
            sym = str(sym or '')
            if sym and sym != main and sym not in out:
                out.append(sym)
        return out

    def _trend_coin_count(self):
        return 1 + len(self._trend_extra_symbols())

    def _get_trend_extras(self):
        """
        Ek coinlerin trend motorlari: her biri kendi FuturesExchange baglantisiyla
        (pozisyon, stop, kaldirac sembole baglidir). Baglanamayan coin 5 dk sonra
        yeniden denenir; diger coinleri etkilemez.
        """
        if self._get_trend() is None:
            return []
        if self._dca_enabled():
            return self._leftover_extras()
        extras = getattr(self, '_trend_extras', None)
        if extras is None:
            extras = self._trend_extras = {}
        retry = getattr(self, '_trend_extra_retry', None)
        if retry is None:
            retry = self._trend_extra_retry = {}
        out = []
        for sym in self._trend_extra_symbols():
            tr = extras.get(sym)
            if tr is None:
                if time.time() < retry.get(sym, 0):
                    continue
                try:
                    fut = FuturesExchange(sym)
                    fut.connect()
                    fut.set_watch_mode(bool(getattr(self, 'watch_mode', False)))
                except Exception as e:
                    retry[sym] = time.time() + 300
                    log.error("[TREND] {0} baglantisi kurulamadi (5 dk sonra tekrar): {1}".format(sym, e))
                    continue
                base = sym.split('/')[0]
                tr = self._make_trend(fut, sym, state_key='trend_position:' + sym, label=base)
                extras[sym] = tr
                log.info("[TREND] Ek coin aktif: {0}".format(sym))
            out.append(tr)
        return out

    # ------------------------------------------------------------------
    # DCA MODU (bot/dca_mode.py)
    # ------------------------------------------------------------------
    def _dca_enabled(self):
        """DCA botu calisiyor mu? Calisirken grid ve 1 saatlik trend kurali yeni islem ACMAZ."""
        return getattr(Config, 'DCA_ENABLED', False) is True and self._is_live_futures()

    def _get_feed(self):
        """Yuvarlak masanin haber/forum toplayicisi: ayri is parcacigi, surec basina bir tane.
        Kurulamazsa None; bot onsuz ayni sekilde calisir."""
        feed = getattr(self, '_feed', None)
        if feed is None and getattr(Config, 'COUNCIL_FEED_ENABLED', False) is True:
            try:
                feed = MarketFeed(Config.DCA_SYMBOLS, db=self.db)
                feed.start()
                self._feed = feed
            except Exception as e:
                log.error("[HABER] Toplayici baslatilamadi: {0}".format(e))
                return None
        return feed

    def _get_dca(self):
        """DCA motoru (gerekirse olusturulur); mod kapaliysa None."""
        if not self._dca_enabled():
            return None
        dca = getattr(self, '_dca', None)
        if dca is None:
            dca = self._dca = DcaBot(
                DcaBroker(self.futures, Config.DCA_SYMBOLS, leverage=Config.DCA_LEVERAGE),
                Config.DCA_SYMBOLS, db=self.db, notify=lambda m: get_notifier().send(m),
                record_trade=self._on_dca_trade,
                rsi_low=Config.DCA_RSI_LOW, rsi_high=Config.DCA_RSI_HIGH,
                extra_orders=Config.DCA_EXTRA_ORDERS, step_pct=Config.DCA_STEP_PCT,
                tp_pct=Config.DCA_TAKE_PROFIT_PCT, divisor=Config.DCA_DIVISOR,
                max_exposure=Config.DCA_MAX_EXPOSURE, stop_pct=Config.DCA_STOP_PCT,
                min_equity=Config.DCA_MIN_EQUITY,
                taker=self._taker_fee_rate(getattr(self, '_fee_status', None)), maker=Config.MAKER_FEE_RATE,
                feed=self._get_feed())
            log.info("[DCA] DCA modu aktif: {0} | acik islem {1}".format(
                ', '.join(x.split('/')[0] for x in dca.symbols), len(dca.deals)))
        return dca

    def _on_dca_trade(self, t):
        state.add_trade({k: t[k] for k in ('time', 'side', 'price', 'amount', 'profit', 'reason',
                                           'closed', 'symbol')})
        self._chart_trades_cache = (0.0, [])          # yeni ok grafikte hemen gorunsun
        if t.get('closed'):
            self.metrics.record_trade(t['profit'])

    def _leftover_extras(self):
        """DCA modunda: 1 saatlik kuraldan kalan ek coin pozisyonlari. Ortak baglantiyi
        kullanir; pozisyonu kapanan coin listeden cikar."""
        extras = getattr(self, '_trend_extras', None)
        if extras is None:
            extras = self._trend_extras = {}
            for sym in self._trend_extra_symbols():
                tr = self._make_trend(self._get_dca().br.fx(sym), sym, state_key='trend_position:' + sym,
                                      label=sym.split('/')[0])
                if tr.pos:
                    extras[sym] = tr
                    log.info("[DCA] {0}: 1 saatlik kuraldan kalan pozisyon kendi stopuyla kapanana kadar "
                             "yonetilecek".format(sym.split('/')[0]))
        for sym in [x for x, tr in extras.items() if not tr.pos]:
            del extras[sym]
        return list(extras.values())

    def _leftover_trends(self):
        """1 saatlik kuraldan kalan TUM acik pozisyonlar (ana coin dahil)."""
        main = self._get_trend()
        return ([main] if main is not None and main.pos else []) + self._get_trend_extras()

    def _dca_cycle(self, price, balance, allow_open):
        """DCA modunun bir dongusu. Eski kuralin pozisyonu olan coine DCA botu dokunmaz."""
        busy = []
        for tr in self._leftover_trends():
            try:
                px = price if tr.symbol == self.trading_symbol else (tr.ex.get_ticker(tr.symbol) or {}).get('last')
                if float(px or 0) > 0:
                    tr.last_price = float(px)
                    tr.step(tr.last_price, 0, allow_open=False)
            except Exception as e:
                log.error("[TREND] {0} dongu hatasi: {1}".format(tr.symbol, e))
                log.error(traceback.format_exc())
            if tr.pos:
                busy.append(tr.symbol)
        if self.risk.circuit_blocked():
            allow_open = False
        self._dca_blocked = not allow_open
        self._get_dca().step(balance.get('equity', balance.get('total', 0)), allow_open=allow_open, busy=busy)
        state.update(dca=self._safe_panel('dca', self._dca_status, default={}))

    def _dca_paused(self):
        """Bot duraklatilmisken pozisyonu buyutecek bekleyen emirler borsada kalmasin."""
        try:
            dca = self._get_dca()
            if dca is not None:
                dca.pause()
        except Exception as e:
            log.error("[DCA] Duraklatma hatasi: {0}".format(e))

    def _dca_status(self):
        dca = self._get_dca()
        if dca is None:
            return {'enabled': False}
        st = dca.status()
        st['blocked'] = bool(getattr(self, '_dca_blocked', False))     # guvenlik molasi: yeni islem yok
        st['fees'] = dict(getattr(self, '_fee_status', None) or {})
        st['old'] = []
        for tr in self._leftover_trends():
            px = getattr(tr, 'last_price', None)
            st['old'].append(dict(tr.status(px).get('position') or {}, symbol=tr.symbol, price=px))
        return st

    def _all_trends(self):
        main = self._get_trend()
        if main is None:
            return []
        return [main] + self._get_trend_extras()

    def _trend_size_block(self, fut, share, price):
        """Coinin Binance minimum emri payinin TREND_MIN_SIZE_TOLERANCE katini
        asiyorsa sebep metni, yoksa None. (Minimuma yukseltilen pozisyon kucuk
        bakiyede riski katlar.)"""
        try:
            min_n = float(fut.get_min_order_notional(price) or 0)
        except Exception:
            return None
        tol = float(getattr(Config, 'TREND_MIN_SIZE_TOLERANCE', 2.0) or 2.0)
        if min_n > 0 and share > 0 and min_n > share * tol:
            return 'Binance minimum emri ${0:.0f}, bu coinin payi ${1:.2f} - bakiye artinca acilir'.format(
                min_n, share)
        return None

    def _trend_step_coin(self, tr, fut, price, share, budget, allow_open):
        """Bir coinin trend adimi: pay, minimum ve kaldirac kontrolu + step."""
        reason = None
        notional = share
        if allow_open and not tr.pos:
            reason = self._trend_size_block(fut, share, price)
            if reason is None:
                try:
                    min_n = float(fut.get_min_order_notional(price) or 0)
                except Exception:
                    min_n = 0.0
                lev = self._ensure_trend_leverage(max(share, min_n), budget, fut=fut)
                if lev and budget > 0:
                    # Teminat bu coinin butcesine sigmazsa pozisyon kucultulur
                    notional = min(share, budget * 0.9 * lev)
        tr.size_block = reason
        # Sadece engel basladiginda bir kez logla (bakiye kurusu degisince tekrar etmesin)
        if reason and not getattr(tr, '_size_logged', False):
            tr.log.warning("[TREND] Yeni pozisyon acilmiyor: {0}".format(reason))
        tr._size_logged = bool(reason)
        tr.step(price, notional, allow_open=allow_open and reason is None)

    def _trend_stop_covers(self, liq_risk):
        """Trend pozisyonunun borsadaki stopu likidasyondan ONCE tetiklenecekse
        stop fiyatini, degilse 0 dondurur. (Long: stop likidasyonun en az %2
        ustunde; short: en az %2 altinda. Borsadaki pozisyon yonu ayni olmali.)"""
        try:
            trend = self._get_trend()
            pos = getattr(trend, 'pos', None) if trend is not None else None
            if not pos:
                return 0.0
            liq = (liq_risk or {}).get('liquidation') or {}
            lp = float(liq.get('liquidation_price') or 0)
            stop = float(pos.get('stop') or 0)
            side = str(pos.get('side') or '')
            if lp <= 0 or stop <= 0 or str(liq.get('side') or side) != side:
                return 0.0
            if side == 'long' and stop > lp * 1.02:
                return stop
            if side == 'short' and stop < lp * 0.98:
                return stop
        except Exception as e:
            log.debug("[TREND] Likidasyon/stop kontrolu: {0}".format(e))
        return 0.0

    def _trend_notional(self, price, balance=None):
        """
        Trend pozisyon buyuklugu (USDT) = bakiye x TREND_EXPOSURE.
        Para eklenince pozisyon da orantili buyur. TREND_NOTIONAL_USDT > 0
        ise sabit tutar kullanilir.
        """
        try:
            eq = float((balance or {}).get('equity') or (balance or {}).get('total') or 0)
        except (TypeError, ValueError):
            eq = 0.0
        fixed = float(getattr(Config, 'TREND_NOTIONAL_USDT', 0) or 0)
        n = fixed if fixed > 0 else eq * self._trend_exposure()
        return max(n, 0.0)

    def _trend_exposure(self):
        """
        Pozisyon = bakiye x N. N panelden secilir (data/trend_settings.json,
        her dongude okunur, yeniden baslatma gerekmez); yoksa TREND_EXPOSURE.
        """
        default = float(getattr(Config, 'TREND_EXPOSURE', 1.2) or 1.2)
        path = os.path.join(os.path.dirname(os.environ.get(
            'BOT_STATE_FILE', os.path.join('data', 'bot_state.json'))), 'trend_settings.json')
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return default
        cache = getattr(self, '_trend_cfg_cache', None)
        if cache and cache[0] == mtime:
            return cache[1]
        val = default
        try:
            with open(path, 'r', encoding='utf-8') as f:
                v = float((json.load(f) or {}).get('exposure'))
            if 0.5 <= v <= 5.0:
                val = v
        except Exception as e:
            log.warning("[TREND] trend_settings.json okunamadi: {0}".format(e))
        old = cache[1] if cache else None
        self._trend_cfg_cache = (mtime, val)
        if old is None or abs(old - val) > 1e-9:
            log.warning("[TREND] Pozisyon buyuklugu (panel): bakiye x {0}".format(val))
        return val

    def _ensure_trend_leverage(self, notional, equity, fut=None):
        """
        Pozisyonun teminati bakiyeye sigsin: gerekli kaldirac = pozisyon /
        (bakiye x 0.9). Mevcut kaldirac yetmiyorsa (pozisyon yokken) yukseltilir,
        TREND_MAX_LEVERAGE ile sinirli. Kaldirac DUSURULMEZ.
        """
        try:
            notional, equity = float(notional or 0), float(equity or 0)
        except (TypeError, ValueError):
            return None
        fut = fut if fut is not None else self.futures
        if notional <= 0 or equity <= 0 or fut is None:
            return None
        need = int(-(-notional // (equity * 0.9)))       # yukari yuvarla
        need = max(1, min(need, int(getattr(Config, 'TREND_MAX_LEVERAGE', 10) or 10)))
        cur = int(getattr(fut, 'leverage', 0) or 0)
        if cur >= need:
            return cur
        try:
            ok = fut.set_leverage(need, cap=int(getattr(Config, 'TREND_MAX_LEVERAGE', 10) or 10))
        except Exception as e:
            log.error("[TREND] Kaldirac {0}x yapilamadi: {1}".format(need, e))
            return cur
        if ok is not False:
            log.warning("[TREND] Binance kaldiraci {0}x -> {1}x (pozisyon ${2:.0f} / bakiye ${3:.2f})".format(
                cur, need, notional, equity))
            return need
        return cur

    def _trend_status(self):
        if self._dca_enabled():
            return {'enabled': False, 'strategy': 'dca'}
        tr = self._get_trend()
        if tr is None:
            return {'enabled': False, 'strategy': str(getattr(Config, 'TRADING_STRATEGY', 'grid'))}
        st = tr.status(getattr(self, '_last_price', None))
        st['waiting_grid'] = bool(self.grid_engine.get_open_levels())
        st['fees'] = dict(getattr(self, '_fee_status', None) or {})
        st['exposure'] = self._trend_exposure()
        st['leverage'] = int(getattr(self.futures, 'leverage', 0) or 0) if self.futures else None
        n = self._trend_coin_count()
        try:
            st['next_notional'] = round(self._trend_notional(
                None, {'equity': getattr(self, 'last_equity', 0)}) / n, 2)
        except Exception:
            st['next_notional'] = None
        st['coins'] = n
        st['size_block'] = getattr(tr, 'size_block', None)
        st['symbol'] = tr.symbol
        extras = []
        for xt in (getattr(self, '_trend_extras', None) or {}).values():
            try:
                xs = xt.status(getattr(xt, 'last_price', None))
                xs['symbol'] = xt.symbol
                xs['price'] = getattr(xt, 'last_price', None)
                xs['size_block'] = getattr(xt, 'size_block', None)
                xs['leverage'] = int(getattr(xt.ex, 'leverage', 0) or 0)
                extras.append(xs)
            except Exception as e:
                extras.append({'symbol': xt.symbol, 'error': str(e)[:120]})
        st['extras'] = extras
        return st

    @staticmethod
    def _taker_fee_rate(fee_status=None):
        """Gercek taker komisyonu: BNB ile odeme acik ve BNB varsa %10 indirimli."""
        base = float(getattr(Config, 'FUTURES_TAKER_FEE', 0.0005) or 0.0005)
        st = fee_status or {}
        if st.get('fee_burn') and float(st.get('bnb') or 0) > 0:
            return round(base * 0.9, 8)
        return base

    def _maybe_check_fees(self):
        """BNB ile komisyon ayarini ac / BNB bakiyesini oku (surec basina + 6 saatte bir)."""
        if not self._is_live_futures():
            return
        now = time.time()
        if now - getattr(self, '_fee_checked_at', 0) < 6 * 3600:
            return
        self._fee_checked_at = now
        fn = getattr(self.futures, 'ensure_bnb_fee_burn', None)
        if not callable(fn):
            return
        try:
            st = fn(enable=bool(getattr(Config, 'BNB_FEE_BURN', True)))
        except Exception as e:
            st = {'error': str(e)[:200]}
        st['checked_at'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
        st['taker_rate'] = self._taker_fee_rate(st)
        self._fee_status = st
        on = 'acik' if st.get('fee_burn') else 'kapali'
        if st.get('error'):
            log.warning("[FEE] BNB komisyon ayari okunamadi/acilamadi: {0}".format(st['error']))
        elif st.get('changed'):
            log.info("[FEE] BNB ile komisyon odeme ACILDI")
        if not st.get('error'):
            if float(st.get('bnb') or 0) > 0:
                log.info("[FEE] BNB ile komisyon {0} | futures cuzdaninda {1:.5f} BNB{2} | taker %{3:.3f}".format(
                    on, st['bnb'], ' (~${0})'.format(st['bnb_usdt']) if st.get('bnb_usdt') else '',
                    st['taker_rate'] * 100))
            else:
                log.warning("[FEE] BNB ile komisyon {0} ama futures cuzdaninda BNB YOK - "
                            "indirim uygulanmiyor (taker %{1:.3f})".format(on, st['taker_rate'] * 100))
        tr = getattr(self, '_trend', None)
        if tr is not None:
            tr.fee_rate = st['taker_rate']
        for xt in (getattr(self, '_trend_extras', None) or {}).values():
            xt.fee_rate = st['taker_rate']
        if getattr(self, '_dca', None) is not None:
            self._dca.taker = st['taker_rate']

    def _is_live_futures(self):
        """Emirler GERCEK futures hesabina mi gidiyor? (paper/demo degil)"""
        return (self.mode == 'live' and self.futures is not None and
                self.exchange is self.futures and not self.watch_mode)

    def _expected_net_position(self):
        """Botun grid kayitlarina gore net pozisyon (long +, short -)."""
        net = 0.0
        for lv in self.grid_engine.levels:
            if not lv.is_open or not lv.position:
                continue
            amt = abs(float(lv.position.get('amount') or 0))
            net += amt if lv.side == 'buy' else -amt
        return round(net, 8)

    def _close_all_levels(self, price, reason='CLOSE_ALL'):
        """Tum acik grid seviyelerini (guvenli) kapat. Kapanan sayisini doner."""
        closed = 0
        for lv in list(self.grid_engine.get_open_levels()):
            try:
                if self._execute_grid_close(lv, price or lv.price, force=True,
                                            reason=reason):
                    closed += 1
            except Exception as e:
                log.error("[CLOSE] Seviye {0} kapatma hatasi: {1}".format(lv.index, e))
        return closed

    def _maintain_protective_stop(self, price, force=False):
        """
        Borsa tarafi koruyucu stop'u periyodik olarak guncelle.
        Fiyat stop'u zaten gectiyse pozisyonlari hemen kapat.
        """
        if not self._is_live_futures() or not Config.PROTECTIVE_STOP_ENABLED:
            return
        now = time.time()
        if not force and now - getattr(self, '_last_stop_check', 0) < \
                Config.PROTECTIVE_STOP_CHECK_SECONDS:
            return
        self._last_stop_check = now
        try:
            res = self.futures.ensure_protective_stop(Config.PROTECTIVE_STOP_PCT)
        except Exception as e:
            log.error("[STOP] Koruyucu stop hatasi: {0}".format(e))
            return
        if res.get('status') == 'breached':
            log.error("[STOP] Fiyat koruyucu stop seviyesini gecti ({0:.2f} / {1:.2f}) "
                      "- pozisyonlar kapatiliyor".format(res.get('mark', 0),
                                                         res.get('target', 0)))
            self._close_all_levels(price, reason='PROTECTIVE_STOP')
            self.futures.flatten_position(price)
            self._grid_stop_until = now + Config.GRID_STOP_COOLDOWN_SECONDS
            self._log_event('risk', 'Koruyucu stop: pozisyonlar kapatildi')

    def _preflight_check(self):
        """Baslama oncesi guvenlik kontrolu"""
        errors = []
        warnings = []

        balance = self.exchange.get_balance()

        # TOPLAM VARLIK (equity): sadece USDT'ye bakmak yaniltici.
        # Bot BTC tutiyorsa o da varliktir. Ornegin bakiye 5 USDT +
        # 0.00036 BTC (~15.8 USDT) => toplam ~21 USDT.
        # Sadece USDT'ye bakan kontrol bu durumu "bakiye cok az" sayip
        # botu olduruyordu (ve borsadaki BTC hic kapanmiyordu).
        equity = balance['total']
        btc_qty = 0.0
        # KRITIK (futures): get_btc_balance() acik KONTRAT miktarini (short'ta
        # NEGATIF) dondurur; varlik degildir. Eskiden fiyatla carpilip eklenince
        # 20 USDT'lik hesap short acikken "-5 USDT" gorunuyor ve her
        # baslangicta "Toplam varlik cok az" HATASI yaziliyordu. Futures'ta
        # varlik marj cuzdanidir (balance['total']).
        if not self.futures:
            try:
                btc_qty = float(self.exchange.get_btc_balance() or 0)
                ticker = self.exchange.get_ticker(self.trading_symbol)
                btc_price = float(ticker['last']) if ticker else 0.0
                if btc_price > 0:
                    equity += btc_qty * btc_price
            except Exception:
                pass

        if not self.watch_mode:
            if equity < 20:
                errors.append("Toplam varlik cok az: {0:.2f} USDT "
                              "({1:.2f} USDT + {2:.6f} BTC)".format(
                                  equity, balance['total'], btc_qty))
            elif balance['total'] < 10 and btc_qty <= 0:
                warnings.append("Alim icin kullanilabilir USDT dusuk: {0:.2f}".format(
                    balance['total']))

            # Alim yapilacak kadar USDT yoksa bu bir HATA degil - bot
            # mevcut pozisyonlari kapatmaya devam edebilir. Sadece alim
            # engellenir. Botu tumden oldurmek, borsadaki BTC'nin
            # hic kapanmamasi demektir.
            if Config.ORDER_AMOUNT > balance['free']:
                warnings.append("Emir tutari bakiyeden yuksek: {0} > {1:.2f} "
                               "(alim yapilamaz, satis yapilabilir)".format(
                                   Config.ORDER_AMOUNT, balance['free']))
        else:
            log.info("[WATCH] Preflight bakiye kontrolu atlandi (0 USDT olsa bile izlenebilir)")

        if self.mode == 'live':
            if not Config.API_KEY or not Config.SECRET:
                errors.append("API anahtarlari eksik")

            if Config.ORDER_AMOUNT > 100:
                warnings.append("Canli modda emir tutari yuksek: {0} USDT".format(
                    Config.ORDER_AMOUNT))

            if Config.DAILY_LOSS_LIMIT > equity * 0.1:
                warnings.append("Gunluk kayip limiti varligin %10'unu asiyor: {0} USDT "
                                "(varlik {1:.2f})".format(
                                    Config.DAILY_LOSS_LIMIT, equity))

        if Config.DYNAMIC_GRID and self.grid_info['lower'] <= 0:
            warnings.append("Dinamik grid hesaplanamadi, sabit grid kullanilacak")

        for warn in warnings:
            log.warning("[UYARI] {0}".format(warn))

        for err in errors:
            log.error("[HATA] {0}".format(err))

        # main() bu listeyi kullanarak "fatal" mi "yumuşak" mi oldugunu
        # ayirt ediyor.
        self._preflight_errors = list(errors)

        return len(errors) == 0

    def _run_loop(self):
        """Ana çalışma döngüsü"""
        loop_delay = {'demo': 3, 'paper': 10, 'live': 15}.get(self.mode, 15)

        # Telegram komut dinleyiciyi baslat
        cmd_listener = get_command_listener()
        cmd_listener.set_bot(self)

        # Telegram polling ayri thread'de - anlik komut yaniti
        # (getUpdates sadece okuma yapar, thread-safe)
        tg_thread = threading.Thread(target=self._telegram_poll_loop,
                                     args=(cmd_listener,), daemon=True)
        tg_thread.start()
        log.info("[TG-CMD] Telegram komut dinleyici baslatildi (ayri thread)")

        # --- Planli devir ---
        # Hostinger sureci ~60 dk'da SIGKILL ile olduruyor (2026-12-20: 20/20
        # oturum 59-60 dk). BOT_MAX_UPTIME_MIN (start.sh: 55) dolunca bot
        # yeni surece devreder (_planned_handover). Devir basarisiz olursa
        # cron yine yeniden baslatir.

        self._restore_metrics()
        # Grafik isaretleri onbellegi: yeni islemde hemen yenilensin
        self._chart_trades_cache = (0.0, [])

        try:
            while self.running:
                # Hosting sureci ~60 dk'da SIGKILL ile olduruyor; olmeden once
                # iki dongu arasinda (temiz noktada) yeni surece devret.
                if self._planned_restart_due():
                    self._planned_handover()

                # Web dashboard kontrol komutlari (PHP -> data/bot_cmd.json)
                self._check_control_commands()

                # Gecmis grafikten egitim (arka planda, gerektiginde)
                self._maybe_start_training()
                self._maybe_start_backtest()
                self._maybe_daily_summary()

                if self.paused:
                    self._dca_paused()
                    time.sleep(loop_delay)
                    continue

                self.cycle_count += 1

                try:
                    self._cycle()
                    self.cycle_errors = 0
                    self.prom.inc('bot_cycles_total')
                except Exception as e:
                    # ONEMLI: Sadece mesaj yazmak teşhisi imkansiz kiliyor.
                    # KeyError gibi durumlarda HANGI satirdan geldi bilinmiyordu
                    # ve bot sessizce hic islem yapmadan döngü döngü hata veriyordu.
                    log.error("Dongu hatasi: {0}".format(e))
                    log.error("Dongu hatasi detay:\n{0}".format(
                        traceback.format_exc()))
                    self.cycle_errors += 1
                    self.prom.inc('bot_errors_total')
                    self.risk.record_error(e)
                    self.audit.log_error(e, {'context': 'main_loop',
                                            'traceback': traceback.format_exc()})

                # --- Memory monitoring (her 60 cycle ~ 5dk) ---
                if self.cycle_count % 60 == 0:
                    rss = _get_rss_mb()
                    if rss is not None:
                        uptime_min = int((time.time() - self.started_at.timestamp()) / 60) if self.started_at else 0
                        log.info("[MEM] RSS={0} MB | uptime={1} dk | cycles={2}".format(rss, uptime_min, self.cycle_count))
                        # 400 MB uyari, 500 MB self-restart
                        if rss > 500:
                            log.warning("[MEM] Bellek limiti asiminda ({0} MB) - temiz cikis".format(rss))
                            gc.collect()
                            self.running = False
                            break
                        elif rss > 400:
                            log.warning("[MEM] Bellek yuksek ({0} MB) - gc.collect()".format(rss))
                            gc.collect()

                # --- Heartbeat (start.sh cron bu dosyayi izleyerek
                #     botun ayakta oldugunu anlar) ---
                self._last_loop_progress = time.time()
                self._write_heartbeat()

                time.sleep(loop_delay)

        except KeyboardInterrupt:
            log.info("\n[KLAVYE] Kullanici tarafindan durduruldu")
        finally:
            self._print_final_stats()
            state.update(running=False)

    def _planned_restart_due(self):
        """BOT_MAX_UPTIME_MIN dolduysa True (0 / tanimsiz = kapali)."""
        try:
            limit = float(os.getenv('BOT_MAX_UPTIME_MIN', '0') or 0)
        except ValueError:
            return False
        if limit <= 0 or os.name != 'posix':
            return False
        return time.time() - _PROC_START >= limit * 60

    def _planned_handover(self):
        """
        Yeni bir bot sureci baslat, PID dosyasini ona devret ve cik.

        Paylasimli hosting (Hostinger) surecleri ~60 dk'da uyarisiz
        SIGKILL ile olduruyor; ardindan cron'un yeniden baslatmasina kadar
        ~5 dk bot yoktu (pozisyon yonetimi ve ogrenme duruyordu). Yeni
        surecin sayaci sifirdan baslar; kesinti yalnizca acilis suresidir.
        Pozisyonlara DOKUNULMAZ: yeni surec DB + borsa mutabakati ile devralir.
        """
        import subprocess
        uptime = int((time.time() - _PROC_START) / 60)
        log.warning("[RESTART] Planli devir ({0} dk) - yeni surec baslatiliyor".format(uptime))
        try:
            state.update(running=True)
        except Exception:
            pass
        out_path = os.getenv('BOT_OUTPUT_FILE') or os.devnull
        try:
            out = open(out_path, 'ab')
            env = dict(os.environ, BOT_HANDOVER_FROM=str(os.getpid()))
            child = subprocess.Popen(
                [sys.executable] + sys.argv, cwd=os.getcwd(), env=env,
                stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                start_new_session=True, close_fds=True)
        except Exception as e:
            # Devir basarisiz: calismaya devam et, hosting oldurunce cron baslatir
            log.error("[RESTART] Yeni surec baslatilamadi: {0}".format(e))
            os.environ['BOT_MAX_UPTIME_MIN'] = '0'
            return
        pid_file = os.getenv('BOT_PID_FILE')
        if pid_file:
            try:
                with open(pid_file, 'w') as f:
                    f.write(str(child.pid))
            except OSError as e:
                log.warning("[RESTART] PID dosyasi yazilamadi: {0}".format(e))
        _write_death_record('Planned restart (handover -> PID {0})'.format(child.pid),
                            None, uptime)
        log.warning("[RESTART] Devredildi -> PID {0}; eski surec cikiyor".format(child.pid))
        try:
            import logging
            logging.shutdown()
        except Exception:
            pass
        # atexit/Telegram "DURDURULDU" bildirimi CALISMAZ (her saat spam olurdu)
        os._exit(0)

    def _previous_session_info(self, data_dir):
        """
        Bir onceki bot oturumunun nasil bittigini tespit et.

        Kaynaklar:
          .restart_reason  - start.sh'in yeniden baslatma sebebi
          .last_death      - SIGTERM/atexit ile yazilan olum kaydi
          .session_start   - onceki oturumun baslangic zamani
          .heartbeat       - onceki oturumun son "canli" zamani
        Hicbir olum kaydi yoksa surec SINYALSIZ (SIGKILL) oldurulmustur;
        paylasimli hostingde bu genelde sunucunun surec limitidir.
        """
        def _read(name):
            p = os.path.join(data_dir, name)
            try:
                with open(p, 'r', encoding='utf-8') as f:
                    return f.read().strip()
            except Exception:
                return None

        now = time.time()
        start_txt = _read('.session_start')
        restart_reason = _read('.restart_reason') or ''
        death = None
        try:
            death = json.loads(_read('.last_death') or 'null')
        except Exception:
            death = None
        try:
            hb_ts = os.path.getmtime(os.path.join(data_dir, '.heartbeat'))
        except Exception:
            hb_ts = None
        hb_stats = {}
        for tok in (_read('.heartbeat') or '').split()[1:]:
            k, _, v = tok.partition('=')
            try:
                hb_stats[k] = float(v)
            except ValueError:
                pass

        info = {'kind': 'first', 'reason': 'ilk baslatma', 'restart_reason': restart_reason}
        if start_txt:
            try:
                prev_start = float(start_txt)
            except ValueError:
                prev_start = None
            end_ts = None
            if death and prev_start and float(death.get('ts', 0)) >= prev_start:
                end_ts = float(death['ts'])
                r = str(death.get('reason', ''))
                if 'Signal' in r:
                    info.update(kind='signal', reason='sinyal ile durduruldu ({0})'.format(r))
                elif 'Planned restart' in r:
                    info.update(kind='planned',
                                reason='planli devir (hosting 60 dk surec limiti oncesi)')
                else:
                    info.update(kind='exit', reason='bot kendi kapandi ({0})'.format(r))
            else:
                end_ts = hb_ts
                info.update(kind='killed',
                            reason='surec sinyalsiz olduruldu (SIGKILL) - buyuk ihtimalle '
                                   'hosting surec suresi limiti')
            if 'panel' in restart_reason or 'istek' in restart_reason:
                info.update(kind='manual', reason='panelden yeniden baslatma')
            if prev_start and end_ts:
                info['uptime_min'] = int(max(0, end_ts - prev_start) / 60)
            if hb_stats:
                info['last_stats'] = hb_stats

        # Son 24 saatteki yeniden baslatmalar
        hist_path = os.path.join(data_dir, '.restart_history')
        try:
            hist = json.loads(_read('.restart_history') or '[]')
        except Exception:
            hist = []
        hist = [t for t in hist if now - float(t) < 86400] + [now]
        info['restarts_24h'] = len(hist)
        try:
            os.makedirs(data_dir, exist_ok=True)
            with open(hist_path, 'w', encoding='utf-8') as f:
                json.dump(hist[-200:], f)
            with open(os.path.join(data_dir, '.session_start'), 'w', encoding='utf-8') as f:
                f.write(str(now))
            for name in ('.last_death', '.restart_reason'):
                p = os.path.join(data_dir, name)
                if os.path.isfile(p):
                    os.remove(p)
        except Exception:
            pass
        return info

    def _start_heartbeat_thread(self):
        """
        Heartbeat'i ayri thread'de yaz: tek bir uzun dongu (yavas ag,
        LLM cagrisi) cron'un botu "olu" sanip oldurmesine yol acmasin.
        Ana dongu 10 dk ilerlemezse heartbeat durur -> cron yeniden baslatir.
        """
        def _beat():
            while self.running:
                if time.time() - getattr(self, '_last_loop_progress', time.time()) < 600:
                    self._write_heartbeat()
                time.sleep(30)
        self._last_loop_progress = time.time()
        threading.Thread(target=_beat, daemon=True, name='heartbeat').start()

    def _write_heartbeat(self):
        """Heartbeat dosyasini guncelle.

        start.sh (cron) bu dosyanin mtime'ina bakarak botun ayakta
        oldugunu anlar. Bot oldugunde veya takildiginda dosya bayatlar,
        cron yeniden baslatir.
        """
        try:
            hb = os.path.join(os.path.dirname(
                os.environ.get('BOT_STATE_FILE', _DEFAULT_STATE)), '.heartbeat')
            snap = _resource_snapshot()
            with open(hb, 'w') as f:
                # Ilk alan zaman damgasi (geriye uyum); kalanlar teshis icin
                f.write(str(time.time()) + ''.join(
                    ' {0}={1}'.format(k, v) for k, v in sorted(snap.items())))
        except Exception:
            pass

    @staticmethod
    def _control_cmd_file():
        cmd_file = os.environ.get('BOT_CMD_FILE')
        if not cmd_file:
            cmd_file = os.path.join(os.path.dirname(
                os.path.dirname(os.path.abspath(__file__))),
                'data', 'bot_cmd.json')
        return cmd_file

    def _stop_flag_file(self):
        return os.path.join(os.path.dirname(self._control_cmd_file()),
                            '.bot_stopped')

    def _set_stop_flag(self, on, reason=''):
        path = self._stop_flag_file()
        try:
            if on:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump({'reason': reason, 'ts': time.time()}, f)
            elif os.path.exists(path):
                os.remove(path)
        except OSError as e:
            log.warning("[CONTROL] Durdurma bayragi yazilamadi: {0}".format(e))

    def _check_control_commands(self):
        """Web dashboard'dan gelen kontrol komutlarini isle

        PHP dashboard, data/bot_cmd.json dosyasina
        {"action": "start|pause|resume|stop|emergency", "ts": ...} yazar.

        - pause/stop: islem acmayi durdurur. Process ayakta kalir (cron'un
          yeniden baslatip islemlere devam etmesini onlemek icin); stop
          ayrica kalici bayrak yazar, yeniden baslatmada da duraklatilmis
          kalir.
        - start/resume: devam ettirir ve bayragi siler.
        - emergency: emirleri iptal eder, pozisyonlari kapatir, kalici durur.
        """
        cmd_file = self._control_cmd_file()
        try:
            with open(cmd_file, 'r', encoding='utf-8') as f:
                cmd = json.load(f)
        except (IOError, OSError, ValueError):
            return
        if not isinstance(cmd, dict):
            return

        action = cmd.get('action')
        if not action or cmd.get('_done'):
            return
        # Eski surumler _done=action yaziyordu; yeni komut her seferinde
        # yeni dosya (ts ile) olarak gelir, _done olmayan her komut islenir.

        cmd['_done'] = action
        cmd['_done_ts'] = time.time()
        try:
            with open(cmd_file, 'w', encoding='utf-8') as f:
                json.dump(cmd, f)
        except (IOError, OSError):
            pass

        if action == 'pause':
            self.paused = True
            state.update(paused=True, running=False)
            log.warning("[CONTROL] Dashboard: bot duraklatildi")
        elif action in ('resume', 'start'):
            self._set_stop_flag(False)
            self.paused = False
            state.update(paused=False, running=True)
            log.info("[CONTROL] Dashboard: bot devam ediyor ({0})".format(
                action))
        elif action == 'stop':
            self._set_stop_flag(True, 'dashboard stop')
            self.paused = True
            state.update(paused=True, running=False)
            log.warning("[CONTROL] Dashboard: bot durduruldu (Baslat ile "
                        "devam eder; acik pozisyon korumali stop ile kalir)")
        elif action == 'emergency':
            log.warning("[CONTROL] Dashboard: ACIL DURDURMA")
            self._set_stop_flag(True, 'dashboard emergency')
            self.emergency_stop()
            # Process'i ayakta tut: duraklatilmis bekler, "Baslat" ile doner
            self.running = True
            self.paused = True
            state.update(paused=True, running=False)
        else:
            log.warning("[CONTROL] Bilinmeyen komut: {0}".format(action))

    def _telegram_poll_loop(self, cmd_listener):
        """Telegram komut dinleme dongusu (ayri thread)"""
        while self.running:
            try:
                cmd_listener.poll_once()
            except Exception as e:
                log.warning("[TG-CMD] Poll hatasi: {0}".format(e))
            time.sleep(2)

    def _calc_trend(self, closes):
        """Kapanis fiyatlarindan trend yonu (MTF icin)"""
        try:
            if len(closes) < 21:
                return 'YATAY'
            ma9 = sum(closes[-9:]) / 9.0
            ma21 = sum(closes[-21:]) / 21.0
            if ma9 > ma21 * 1.001:
                return 'YUKSELEN'
            elif ma9 < ma21 * 0.999:
                return 'DUSEN'
            return 'YATAY'
        except Exception:
            return 'YATAY'

    def _sync_exchange_history(self):
        """
        BORSA islem gecmisini SQLite'a yaz ve dashboard'a yansit.

        HIBRIT MODEL:
          - SQLite kalici ve sorgulanabilir kaynak (restart'ta silinmez)
          - Dashboard state sadece GORUNUM katmani (goruntuleme)

        Botun kendi 'trades' listesi restart'ta silinirdi ve borsada
        gerceklesen emirler dashboard'da gorunmezdi.
        """
        if self.watch_mode or not hasattr(self.exchange, 'fetch_trade_history'):
            return
        try:
            trades = self.exchange.fetch_trade_history(self.trading_symbol, limit=50)
        except Exception as e:
            log.warning("[GECMIS] Borsa gecmisi alinamadi: {0}".format(e))
            return
        if not trades:
            self._publish_trades_to_state()     # ana coinde islem yoksa da diger coinlerinki gorunsun
            return

        rows = []
        for t in trades:
            try:
                ts = t.get('timestamp') or t.get('datetime')
                if ts is None:
                    continue
                if isinstance(ts, (int, float)):
                    ts_ms = int(ts) if ts > 1e11 else int(ts * 1000)
                    time_str = datetime.fromtimestamp(ts_ms / 1000.0).strftime('%H:%M:%S')
                else:
                    ts_ms = int(time.time() * 1000)
                    time_str = str(ts)
                side = (t.get('side') or '').lower()
                amount = float(t.get('amount') or 0)
                price = float(t.get('price') or 0)
                cost = float(t.get('cost') or (amount * price))
                fee_cost = 0.0
                fee_obj = t.get('fee') or {}
                if isinstance(fee_obj, dict):
                    fee_cost = float(fee_obj.get('cost') or 0)
                rows.append({
                    'exchange_id': str(t.get('order') or ''),
                    'ts': ts_ms,
                    'time_text': time_str,
                    'side': side,
                    'price': round_price(price),
                    'amount': round(amount, 6),
                    'cost': round(cost, 2),
                    'fee': round(fee_cost, 6),
                    'reason': 'EXCHANGE',
                    'raw': t,
                })
            except Exception:
                continue

        if not rows:
            return

        # SQLite'a yaz (idempotent - UNIQUE index sayesinde tekrar yazilmez)
        new_count = 0
        if self.db:
            for r in rows:
                try:
                    if self.db.upsert_exchange_trade(r):
                        new_count += 1
                except Exception:
                    pass
            # Senkronizasyon ilerlemesini kaydet
            try:
                last_ts = max(r['ts'] for r in rows)
                self.db.set_sync_state('last_exchange_ts', last_ts)
                self.db.set_sync_state('last_sync_at', datetime.now().isoformat())
            except Exception:
                pass

        # Dashboard gorunum katmanini DB uzerinden yeniden olustur
        self._publish_trades_to_state()

        if new_count:
            log.info("[GECMIS] Borsadan {0} islem okundu, {1} kayit DB'ye yazildi".format(
                len(rows), new_count))

    def _publish_trades_to_state(self):
        """
        SQLite'taki islemleri dashboard state'ine yaz (gorunum katmani).

        ONEMLI: Sadece veri DEGISTIGINDE yaz. Her dongude 50 satir
        yazmak disk ve PHP tarafinda gereksiz yuk yaratiyordu.
        """
        if not self.db:
            return
        try:
            rows = self.db.recent_trades(limit=50)
        except Exception:
            return
        if not rows:
            return
        out = []
        for r in rows:
            item = {
                'time': r.get('time'),
                'ts': r.get('ts'),
                'side': r.get('side'),
                'price': r.get('price'),
                'amount': r.get('amount'),
                'profit': r.get('profit', 0),
                'reason': r.get('reason'),
                'closed': r.get('closed', 0),
                'symbol': r.get('symbol') or '',
            }
            if r['source'] == 'binance':
                item['source'] = 'BINANCE'
            out.append(item)

        # Degisiklik kontrolu - sadece yeni islem varsa yaz
        signature = [(i['time'], i['side'], i['price'], i['amount'], i['closed'])
                     for i in out]
        if getattr(self, '_published_trade_sig', None) == signature:
            return
        self._published_trade_sig = signature
        state.update(trades=out)

    def _log_event(self, category, message, level_index=None, data=None):
        """Bot karar/olay gunlugune yaz (neden oyle yaptigini anlatir)"""
        if not self.db:
            return
        try:
            self.db.log_event(category, message, level_index, data)
        except Exception:
            pass

    def _cycle(self):
        """Tek döngü"""
        # 0. Manuel kapatma sentinel'i kontrol et (dashboard'dan gonderilen)
        # data/.close_positions dosyasi varsa tum acik pozisyonlari kapat.
        self._check_close_sentinel()

        # 1. Fiyat al
        ticker = self.exchange.get_ticker(self.trading_symbol)
        if not ticker:
            return

        price = ticker['last']
        self._last_price = price
        self._maybe_check_fees()
        balance = self.exchange.get_balance()

        # 1b. Borsa islem gecmisini senkronize et (her 10 dongude bir).
        # Kaynak olarak BORSA kullanildiginda gecmis restart'larda silinmez.
        if self.mode == 'live' and self.cycle_count % 10 == 0:
            self._sync_exchange_history()

        # 2. Analiz verisi tazele (canli modda her dongu, paper'da aralikli)
        # Sembol her zaman aktif trading sembolune bagli olmalidir.
        if self.mode == 'live':
            self.analyzer.fetch_analysis_data(self.trading_symbol)
        elif self.mode == 'paper' and self.cycle_count % 4 == 1:
            self.analyzer.fetch_analysis_data(self.trading_symbol)

        # 3. Grid guncelle - SADECE baslangicta veya buyuk degisiklikte
        # (cok sık guncelleme acik pozisyonlari bozuyor)
        if self.grid_info['lower'] == 0:
            self._update_grid(price)
            self._setup_grid_engine()
        elif self.cycle_count % 200 == 0:
            # 200 dongude bir kontrol et, degisim %15'ten buyukse guncelle
            old_info = dict(self.grid_info)
            old_lower = old_info.get('lower', 0)
            self._update_grid(price)
            change = (abs(self.grid_info['lower'] - old_lower) / old_lower) if old_lower > 0 else 1.0
            if change > 0.15:
                self._setup_grid_engine()
                log.info("[GRID] Grid yeniden kuruldu (%{0:.1f} degisim)".format(change * 100))
            else:
                # KRITIK: Grid yeniden KURULMADIYSA motorun kullandigi sinirlar
                # korunmali. Eskiden grid_info yeni (farkli) araligi gosteriyor,
                # grid stop-loss ve dashboard motorla uyumsuz sinirlari kullaniyordu.
                for k in ('lower', 'upper', 'levels', 'step_pct', 'level_count'):
                    if k in old_info:
                        self.grid_info[k] = old_info[k]

        # 4. Sinyal hesapla (grid pozisyonu ve seviyeleri ile)
        signal = self.analyzer.get_signal(
            price,
            grid_lower=self.grid_info.get('lower'),
            grid_upper=self.grid_info.get('upper'),
            grid_levels=self.grid_info.get('levels')
        )
        self.last_signal = signal

        # 4b. ML guven skoru - ogrenilen modelden guven al
        confidence = self.learner.get_confidence(signal, signal.get('position_pct'))
        if confidence is not None:
            signal['confidence'] = confidence

        # 4c. Adaptif parametreler - ogrenilen en iyi strateji
        params = self.adaptive.get_parameters()
        self.active_params = params
        signal['strategy'] = params['strategy']

        # 4c-bis. AUDIT - sinyal kaydi
        try:
            self.audit.log_signal(
                signal.get('signal', 'HOLD'),
                signal.get('confidence', 0),
                round_price(price),
                indicators={
                    'rsi': self.grid_info.get('rsi', 0),
                    'trend': self.grid_info.get('trend', '-'),
                    'atr': self.indicators.last_result.get('atr', 0),
                    'macd': self.indicators.last_result.get('macd', {}).get('cross', 'none')
                })
            self.prom.inc('bot_signals_total')
            self.prom.inc_labeled('bot_signal_total',
                                  signal.get('signal', 'HOLD'))
        except Exception:
            pass

        # 4d. ORDER BOOK - emir duvari analizi
        if Config.ORDERBOOK_ENABLED:
            try:
                self.last_orderbook = self.orderbook.analyze(
                    self.exchange, self.trading_symbol, price)
            except Exception:
                self.last_orderbook = None

        # 4e. WEBSOCKET - hizli fiyat (varsa)
        if Config.WEBSOCKET_ENABLED and self.ws_feed.connected:
            ws_price = self.ws_feed.get_price(self.trading_symbol)
            if ws_price:
                price = ws_price

        # 4f. INDIKATORLER - ATR/MACD/Bollinger/VWAP
        try:
            ohlcv = self.exchange.get_ohlcv(self.trading_symbol, Config.TRADING_TIMEFRAME, 100)
            self.indicators.calculate(ohlcv, price)
        except Exception as e:
            log.warning("[IND] Indikator hesaplanamadi: {0}".format(e))

        # 4g. MULTI-TIMEFRAME - sinyal birlestirme
        if Config.MTF_ENABLED:
            try:
                mtf_result = self.mtf.analyze(
                    self.exchange.get_ohlcv, self.trading_symbol,
                    self.analyzer.calculate_rsi, self._calc_trend)
                new_conf, note = self.mtf.boost_confidence(
                    confidence if confidence is not None else 50, mtf_result)
                if note:
                    confidence = new_conf
                    signal['confidence'] = confidence
                    log.info("[MTF] Guven {0} -> {1} ({2})".format(
                        signal.get('confidence', 0), confidence, note))
            except Exception as e:
                log.warning("[MTF] Analiz hatasi: {0}".format(e))

        # 4h. EQUITY / DRAWDOWN takibi
        try:
            if self.futures and self.exchange is self.futures:
                # Futures: marginBalance (gerceklesmemis K/Z dahil).
                # ESKI: total + kontrat x fiyat -> TUM notional bakiyeye
                # ekleniyordu (long'da sisirilmis zirve, short'ta sahte
                # dusus -> yanlis drawdown duraklamasi).
                equity = float(balance.get('equity', balance.get('total', 0)) or 0)
                # Gunluk zarar limiti acik pozisyon zararini da saysin
                self.risk.set_unrealized(float(balance.get('unrealized', 0) or 0))
            else:
                equity = balance['total'] + (self.exchange.get_btc_balance() * price)
                self.risk.set_unrealized(self._grid_unrealized(price))
            self.last_equity = equity
            self.risk.update_equity(equity)
        except Exception:
            pass

        # 4i. FUTURES - funding rate, open interest, liquidation guard
        futures_status = {}
        allow_open = True
        if self.futures:
            try:
                if Config.FUNDING_ENABLED:
                    self.futures.get_funding_rate()
                if Config.OPEN_INTEREST_ENABLED:
                    self.futures.get_open_interest()

                # Liquidation guard
                # KRITIK: Eski kod sadece "return" yapiyordu: pozisyon
                # KAPATILMIYOR, ustelik o dongudeki stop-loss/trailing
                # kontrolleri de ATLANIYORDU. Artik:
                #   mesafe < LIQUIDATION_BUFFER_PCT -> yeni acilis yok
                #   mesafe < LIQUIDATION_CLOSE_PCT  -> pozisyonlar KAPATILIR
                liq_risk = self.futures.check_liquidation_risk(price, quiet=True)
                covered = self._trend_stop_covers(liq_risk) if not liq_risk.get('safe', True) else 0.0
                if covered:
                    # Trend pozisyonunun borsadaki stopu likidasyondan ONCE
                    # tetiklenir: grid icin yazilmis koruma burada gereksiz
                    # (yeni acilisi/ters cevirmeyi engelliyor, sinir yuksekse
                    # pozisyonu stoptan once zorla kapatabiliyordu).
                    liq_risk = dict(liq_risk, safe=True, action='none')
                    key = (round(covered, 2), (liq_risk.get('liquidation') or {}).get('liquidation_price'))
                    if getattr(self, '_liq_cover_logged', None) != key:
                        self._liq_cover_logged = key
                        log.info("[TREND] Likidasyon ${0} ama borsadaki stop ${1:.2f} once tetiklenir - "
                                 "likidasyon korumasi devrede degil".format(key[1], covered))
                elif not liq_risk.get('safe', True):
                    log.error("[FUTURES] ⛔ {0} | {1}".format(
                        liq_risk.get('reason'), liq_risk.get('liquidation')))
                if not liq_risk.get('safe', True):
                    allow_open = False
                    self._open_block_reason = (
                        'Likidasyon mesafesi dusuk - yeni acilis yok (stoplar aktif)')
                    self.audit.log_risk_block('liquidation', liq_risk)
                    self.prom.inc('bot_risk_blocks_total')
                    dist = float((liq_risk.get('liquidation') or {}).get(
                        'distance_pct', 100) or 100)
                    if self._is_live_futures() and dist < Config.LIQUIDATION_CLOSE_PCT:
                        log.error("[FUTURES] Likidasyona {0:.2f}% kaldi (< {1}%) - "
                                  "POZISYONLAR KAPATILIYOR".format(
                                      dist, Config.LIQUIDATION_CLOSE_PCT))
                        self._close_all_levels(price, reason='LIQ_GUARD')
                        self.futures.flatten_position(price)
                        self._grid_stop_until = time.time() + Config.GRID_STOP_COOLDOWN_SECONDS
                        state.update(signal={**signal, 'signal': 'PAUSED',
                                             'reason': 'Liquidation korumasi: kapatildi'})
                        return

                futures_status = self.futures.get_status()
                if covered:
                    li = futures_status.get('liquidation')
                    if isinstance(li, dict):
                        futures_status['liquidation'] = dict(li, is_dangerous=False, covered_by_stop=round(covered, 2))
                    lr = futures_status.get('liquidation_risk')
                    if isinstance(lr, dict):
                        futures_status['liquidation_risk'] = dict(lr, safe=True, action='none',
                                                                  covered_by_stop=round(covered, 2))
                # Funding bias: pozitif = long'lar odiyor (short bias)
                fund = futures_status.get('funding') or {}
                fund_pct = float(fund.get('current_pct') or 0)
                self._funding_bias = max(-1.0, min(
                    1.0, fund_pct / max(Config.FUNDING_EXTREME_PCT, 0.0001)))
                futures_status['funding_bias'] = round(self._funding_bias, 4)
            except Exception as e:
                log.warning("[FUTURES] Dongu hatasi: {0}".format(e))

        # 4j. LLM PIYASA ANALIZI (periyodik)
        if Config.LLM_ENABLED:
            try:
                ctx = self.llm.build_context(
                    state.get(), self.indicators.get_status(),
                    self.last_orderbook, futures_status,
                    self.mtf.get_status())
                llm_result = self.llm.analyze(ctx)
                if llm_result:
                    # LLM sinyali guveni etkiler
                    llm_conf, _ = self.llm.boost_confidence(
                        confidence if confidence is not None else 50, llm_result)
                    if llm_result.get('signal') == 'HOLD' and llm_conf < 50:
                        signal['confidence'] = llm_conf
                    self.audit.log('llm_analysis', llm_result)
            except Exception as e:
                log.warning("[LLM] Entegrasyon hatasi: {0}".format(e))

        # 5. Dashboard guncelle
        stats = self.exchange.get_stats()
        # TEŞHİS: stats sözlüğünde beklenen anahtarları doğrula.
        # Eksik anahtar (örn. 'profit') hata veriyorsa burada yakalarız.
        if not isinstance(stats, dict):
            log.error("[DASH] stats dict degil: {0}".format(type(stats).__name__))
            stats = {}
        else:
            missing = [k for k in ('profit', 'profit_pct') if k not in stats]
            if missing and not getattr(self, '_warned_stats_keys', False):
                log.error("[DASH] stats eksik anahtarlar: {0} | mevcut: {1}".format(
                    missing, sorted(stats.keys())))
                self._warned_stats_keys = True
        self._update_grid_pnl(price)

        # Grid seviyelerini state'e ekle (Telegram komutlari icin)
        grid_levels_data = []
        for lvl in self.grid_engine.levels:
            pos = lvl.position or {}
            grid_levels_data.append({
                'index': lvl.index,
                'price': round_price(lvl.price),
                'side': lvl.side,
                'open': lvl.is_open,
                'pnl_pct': round(pos.get('pnl_pct', 0) or 0, 2),
                'entry_price': (round_price(pos['price'])
                                if pos.get('price') is not None else None),
                'tp_price': round_price(pos.get('tp_eff') or pos['tp']) if pos.get('tp') else None,
                'roi_stage': pos.get('roi_stage', 0) if pos else None,
                'tp_on_exchange': bool(pos.get('tp_order_id')) if pos else False,
                'entry_mode': pos.get('entry_mode') if pos else None,
                'stop_price': round_price(pos['stop']) if pos.get('stop') else None,
            })

        # Acik pozisyonlar (Telegram icin)
        positions_data = []
        for lvl in self.grid_engine.get_open_levels():
            pos = lvl.position or {}
            if not pos:
                continue
            positions_data.append({
                'side': lvl.side,
                'entry_price': (round(pos['price'], 2)
                                if pos.get('price') is not None else 0),
                'pnl_pct': round(pos.get('pnl_pct', 0) or 0, 2)
            })
        trend = self._get_trend()
        if trend is not None and trend.pos:
            tp = trend.status(price).get('position') or {}
            positions_data.append({
                'side': 'buy' if tp.get('side') == 'long' else 'sell',
                'entry_price': round(float(tp.get('entry') or 0), 2),
                'pnl_pct': tp.get('pnl_pct', 0),
                'stop': tp.get('stop'), 'amount': tp.get('amount'), 'mode': 'trend', 'symbol': trend.symbol,
            })
        for xt in (getattr(self, '_trend_extras', None) or {}).values():
            if not xt.pos:
                continue
            try:
                xp = xt.status(getattr(xt, 'last_price', None)).get('position') or {}
                positions_data.append({
                    'side': 'buy' if xp.get('side') == 'long' else 'sell',
                    'entry_price': round(float(xp.get('entry') or 0), 4),
                    'pnl_pct': xp.get('pnl_pct', 0), 'stop': xp.get('stop'),
                    'amount': xp.get('amount'), 'mode': 'trend', 'symbol': xt.symbol,
                })
            except Exception:
                pass
        for c in self._safe_panel('dca', self._dca_status, default={}).get('coins') or []:
            dl = c.get('deal')
            if dl:
                positions_data.append({
                    'side': 'buy' if dl['side'] == 'long' else 'sell', 'entry_price': dl['entry'],
                    'pnl_pct': dl['pnl_pct'] or 0, 'stop': dl['stop'], 'amount': dl['qty'], 'mode': 'dca',
                    'symbol': c['symbol'], 'tp': dl['tp']})

        risk_status = self.risk.get_status()
        # ONEMLI: Dashboard guncellemesi ASLA islem kararini engellememeli.
        # Bir panel/istatistik hatasi (orn. eksik 'profit' anahtari) tum donguyu
        # olduruyor ve bot hicbir emir gondermiyordu. Artik hata izole ediliyor:
        # en azindan fiyat + sinyal yazilir, karar verilir.
        try:
            self._publish_dashboard_state(price, balance, stats, signal,
                                          risk_status, grid_levels_data,
                                          positions_data, futures_status)
        except Exception as e:
            log.error("[DASH] Durum guncellemesi basarisiz (islem devam): {0}".format(e))
            log.error("[DASH] Detay:\n{0}".format(traceback.format_exc()))
            try:
                state.update(price=round_price(price),
                             balance=round(balance.get('total', 0), 2),
                             signal={**signal, 'trend': self.grid_info.get('trend', '-'),
                                     'rsi': self.grid_info.get('rsi', 0),
                                     'reason': signal.get('reason', '')},
                             confidence=signal.get('confidence', 0),
                             running=self.running)
            except Exception:
                pass

        # 5a. Yeni acilis engeli varsa panelde sebebini goster
        if not allow_open and getattr(self, '_open_block_reason', None):
            state.update(signal={**signal, 'signal': 'PAUSED',
                                 'reason': self._open_block_reason})
        self._open_block_reason = None

        # 5-D. DCA MODU: butun kararlar DCA botunda (grid ve 1 saatlik kural islem acmaz)
        if self._dca_enabled():
            self._dca_cycle(price, balance, allow_open)
            return

        # 5-T. TREND MODU: grid'den kalan pozisyon yoksa karar trend motorunda
        trend = self._get_trend()
        if trend is not None:
            # Trend modu kendi guvenlik kurallarini kullanir (grid'in %8 dusus
            # molasi / gunluk 2$ limiti trend takibinde normal dalgalanmada
            # kilitliyordu; cuzdan transferi de yanlis "dusus" saniliyordu).
            eq = float(balance.get('equity', balance.get('total', 0)) or 0)
            extras = self._get_trend_extras()
            # Bir coindeki guvenlik molasi (buyuk dusus) tum sepeti durdurur
            blocked = [t.block_reason(eq) for t in [trend] + extras]
            if self.risk.circuit_blocked() or any(blocked):
                allow_open = False
            # Bakiye coinlere esit bolunur: pay = bakiye x N / coin sayisi
            n = 1 + len(extras)
            share = self._trend_notional(price, balance) / n
            budget = eq / n if eq > 0 else 0.0
            if not self.grid_engine.get_open_levels():
                try:
                    self._trend_step_coin(trend, self.futures, price, share, budget, allow_open)
                except Exception as e:
                    log.error("[TREND] Dongu hatasi: {0}".format(e))
                    log.error(traceback.format_exc())
            for tr in extras:
                try:
                    tk = tr.ex.get_ticker(tr.symbol)
                    px = float((tk or {}).get('last') or 0)
                    if px <= 0:
                        continue
                    tr.last_price = px
                    self._trend_step_coin(tr, tr.ex, px, share, budget, allow_open)
                except Exception as e:
                    log.error("[TREND] {0} dongu hatasi: {1}".format(tr.symbol, e))
                    log.error(traceback.format_exc())
            if not self.grid_engine.get_open_levels():
                return
            # Grid'den kalan pozisyon: sadece kapanisini yonet, yeni grid acma
            if not getattr(self, '_trend_wait_logged', False):
                log.info("[TREND] Grid'den kalan pozisyon kapanana kadar trend modu bekliyor")
                self._trend_wait_logged = True
            allow_open = False

        # 5b. Borsa tarafi koruyucu stop
        self._maintain_protective_stop(price)
        # 5c. Borsa tarafi hedef (take-profit) emirleri
        self._maintain_tp_orders(price)

        # 6. Risk kontrolu
        # KRITIK: Eski kod burada "return" yapiyordu -> grid stop-loss,
        # trailing ve kapanislar _make_decision icinde oldugu icin risk
        # limiti dolunca (gunluk zarar, drawdown) TUM STOP'LAR devre disi
        # kaliyordu. Artik sadece YENI ACILIS engellenir.
        if not self.risk.can_trade():
            state.update(signal={**signal, 'signal': 'PAUSED',
                                 'reason': self.risk.block_reason() or 'Risk limiti'})
            allow_open = False

        # 7. Islem karari
        self._make_decision(price, signal, allow_open=allow_open)

    def _safe_panel(self, name, fn, default=None):
        """
        Tek bir dashboard panelini guvenli hesapla.

        ONEMLI: Bir panelin hatasi (eksik sozluk anahtari, None deger vb.)
        TUM donguyu oldurup botu islem yapamaz hale getiriyordu. Artik her
        panel izole: hata olursa o panel bos degerle gider, bot calismaya
        devam eder ve hata TEK SEFER loglanir (spam olmaz).
        """
        try:
            return fn()
        except Exception as e:
            key = '_panel_err_{0}'.format(name)
            if not getattr(self, key, False):
                log.error("[DASH] Panel '{0}' hatasi: {1} | {2}".format(
                    name, e, traceback.format_exc()))
                self._log_event('error', 'Panel hatasi: {0}'.format(name))
            setattr(self, key, True)
            return default if default is not None else {}

    def _publish_dashboard_state(self, price, balance, stats, signal,
                                 risk_status, grid_levels_data,
                                 positions_data, futures_status):
        """Dashboard state'ini tek yerde yaz (hata izolasyonu icin ayrildi)"""
        dca = self._safe_panel('dca', self._dca_status, default={})
        if dca.get('enabled'):
            # stats yalniz ANA coini bilir; DCA modunda hesaptaki tum pozisyonlar sayilir
            total = float(balance.get('total') or 0)
            stats = dict(stats, profit=dca['open_pnl'], daily_pnl=dca['day_pnl'], total_trades=dca['closed_total'],
                         profit_pct=dca['open_pnl'] / total * 100 if total > 0 else 0,
                         win_rate=round(100.0 * dca['won_total'] / dca['closed_total'], 1) if dca['closed_total'] else 0)
        payload = dict(
            dca=dca,
            price=round_price(price),
            balance=round(balance.get('total', 0), 2),
            permission_error=getattr(self.exchange, 'permission_error', None),
            profit=round(stats.get('profit', 0) or 0, 2),
            profit_pct=round(stats.get('profit_pct', 0) or 0, 2),
            daily_pnl=round(stats.get('daily_pnl', 0), 2),
            total_trades=stats.get('total_trades', 0),
            win_rate=stats.get('win_rate', 0),
            db_stats=self._safe_panel('db_stats',
                                      (lambda: self.db.stats(self.trading_symbol))
                                      if self.db else None,
                                      default={}),
            training=self._safe_panel('training', self._training_status, default={}),
            scanner=self._safe_panel('scanner', lambda: self.scan_report, default={}),
            backtest=self._safe_panel('backtest', self._backtest_status, default={}),
            side_block=self._safe_panel('side_block', self._side_block_status, default={}),
            regime=self._safe_panel('regime', self._regime_status, default={}),
            sim_live=self._safe_panel('sim_live', self._sim_live_status, default={}),
            trend=self._safe_panel('trend', self._trend_status, default={}),
            chart_trades=self._safe_panel('chart_trades', self._chart_trades, default=[]),
            db_events=self._safe_panel(
                'db_events',
                (lambda: [{'time': e.get('time_text'), 'category': e.get('category'),
                           'message': e.get('message')} for e in
                          self.db.recent_events(limit=25)]) if self.db else None,
                default=[]),
            metrics=self._safe_panel('metrics', self.metrics.get_status),
            orderbook=self._safe_panel('orderbook', self.orderbook.get_status),
            kelly=self._safe_panel('kelly', self.kelly.get_status),
            fifo=self._safe_panel('fifo', self.fifo.get_status),
            websocket=self._safe_panel('websocket', self.ws_feed.get_status),
            multi_symbol=self._safe_panel('multi_symbol',
                                          self.multi_symbol.get_status),
            indicators=self._safe_panel('indicators', self.indicators.get_status),
            mtf=self._safe_panel('mtf', self.mtf.get_status),
            slippage=self._safe_panel('slippage', self.slippage.get_status),
            positions_mgr=self._safe_panel('positions_mgr',
                                           self.position_mgr.get_status),
            audit=self._safe_panel('audit', self.audit.get_status),
            llm=self._safe_panel('llm', self.llm.get_status),
            futures=futures_status if self.futures else {'enabled': False},
            prometheus=self._safe_panel('prometheus', self.prom.get_status),
            equity=round(self.last_equity, 2),
            symbol=self.trading_symbol,
            grid=self.grid_info,
            grid_lower=self.grid_info.get('lower', 0),
            grid_upper=self.grid_info.get('upper', 0),
            grid_levels=grid_levels_data,
            positions=positions_data,
            signal={
                **signal,
                'trend': self.grid_info.get('trend', '-'),
                'volatility': self.grid_info.get('volatility', 0),
                'rsi': self.grid_info.get('rsi', 0),
                'reason': signal.get('reason', '')
            },
            confidence=signal.get('confidence', 0),
            active_strategy=signal.get('strategy', ''),
            risk=risk_status,
            daily_loss=risk_status.get('daily_loss', 0),
            daily_loss_limit=risk_status.get('daily_loss_limit', 25),
            daily_trades=risk_status.get('daily_trades', 0),
            max_daily_trades=risk_status.get('max_daily_trades', 20),
            consecutive_losses=risk_status.get('consecutive_losses', 0),
            max_consecutive_losses=risk_status.get('max_consecutive_losses', 3),
            can_trade=risk_status.get('can_trade', True),
            stats=stats,
            position=self.position,
            adaptive=self._safe_panel('adaptive', self.adaptive.get_status),
            learning=self._safe_panel('learning', self.learner.get_status),
            grid_engine=self._safe_panel(
                'grid_engine',
                (lambda: self.grid_engine.get_status()
                 if self.grid_engine.levels else {})),
            paused=self.paused,
            running=self.running
        )
        state.update(**payload)
        state.add_price(price)

    def _make_decision(self, price, signal, allow_open=True):
        """
        Multi-level grid karari.
        Her grid seviyesi bagimsiz - fiyat seviyeye dokununca acar, gecince kapanir.
        allow_open=False: sadece cikis/stop yonetimi (yeni pozisyon yok).
        """
        # Grid engine varsa multi-level mantik kullan
        if self.grid_engine and self.grid_engine.levels:
            self._grid_decision(price, signal, allow_open=allow_open)
            return

        # Eski tek-pozisyon mantigi (fallback)
        if self.position is None:
            if not allow_open:
                return
            # KRITIK (futures): Grid kurulamadiysa (orn. fiyat hassasiyeti
            # yuzunden alt/ust 0 cikti) bu yol her dongude kaldiracli
            # ALIS gonderiyordu (2026-12-20, 1000SHIB: 2 dk'da 5 emir).
            # Grid yokken futures'ta yeni pozisyon ACILMAZ.
            if self.futures:
                if not getattr(self, '_warned_no_grid', False):
                    log.warning("[GRID] Grid kurulamadi - futures'ta yeni pozisyon "
                                "acilmiyor (fiyat {0})".format(price))
                    self._log_event('block', 'Grid kurulamadi - yeni pozisyon yok',
                                    None, {'price': price})
                    self._warned_no_grid = True
                return
            sig_value = signal['signal']
            if sig_value in ('BUY', 'SELL'):
                allowed, confidence = self.learner.should_take_trade(
                    signal,
                    min_confidence=float(getattr(Config, 'MIN_CONFIDENCE', 55)),
                    grid_position_pct=signal.get('position_pct')
                )

                if confidence is not None:
                    signal['confidence'] = confidence

                if not allowed:
                    log.info("[ML] Guven dusuk ({0:.0f}%) - islem bekliyor: {1}".format(
                        confidence, sig_value))
                    return

            if sig_value == 'BUY':
                self._open_position('buy', price)
            elif sig_value == 'SELL':
                self._open_position('sell', price)
        else:
            self._check_exit(price)

    def _grid_decision(self, price, signal, allow_open=True):
        """Grid engine ile karar - coklu seviye yonetimi"""
        actions = self.grid_engine.update(price)

        # 0) GRID STOP-LOSS
        # Fiyat grid'in ALTINA (long'lar icin) veya USTUNE (short'lar icin)
        # GRID_STOP_LOSS_PCT kadar cikarsa tum pozisyonlar kapatilir.
        # KRITIK: Eskiden sadece asagi yon kontrol ediliyordu -> short
        # pozisyonlarin yukari yonde HIC stop-loss'u yoktu.
        # 2026-12-21: Stop artik GIRISE SABIT (grid_engine._ensure_targets).
        # Eskiden grid sinirina gore olculuyordu; grid her saat fiyatin
        # etrafina yeniden kuruldugu icin stop pozisyonla birlikte kayiyor
        # ve aleyhte giden pozisyon icin hic tetiklenmiyordu.
        stop_levels = self.grid_engine.stop_hits(price)
        if stop_levels:
            open_levels = self.grid_engine.get_open_levels()
            if open_levels:
                lv0 = stop_levels[0]
                log.warning("[GRID] STOP-LOSS tetiklendi! Seviye {0} ({1}) giris {2} stop {3} fiyat {4}".format(
                    lv0.index, 'SHORT' if lv0.side == 'sell' else 'LONG',
                    round_price(lv0.position.get('price')), round_price(lv0.position.get('stop')),
                    round_price(price)))
                self._close_all_levels(price, reason='GRID_STOP')
                # Stop dongusunu onle: bekleme suresi + grid'i yeni
                # fiyata gore yeniden kur. (Eskiden grid ayni kaliyordu,
                # bir sonraki dongude tum seviyeler tekrar aciliyor ve
                # tekrar stop oluyordu.)
                self._grid_stop_until = time.time() + Config.GRID_STOP_COOLDOWN_SECONDS
                try:
                    self._update_grid(price)
                    self._setup_grid_engine()
                except Exception as e:
                    log.warning("[GRID] Stop sonrasi grid yeniden kurulamadi: {0}".format(e))
                self._maintain_protective_stop(price, force=True)
                return

        if time.time() < getattr(self, '_grid_stop_until', 0):
            allow_open = False

        # 0b) EN UZUN TUTMA SURESI: fiyat ne hedefe ne stop'a gidip uzun sure
        # yatay kalirsa pozisyon teminati bagliyor. MAX_HOLD_HOURS dolunca
        # pozisyon piyasa fiyatindan kapatilir (0 = kapali).
        max_hold = float(self._trained('max_hold_h', getattr(Config, 'MAX_HOLD_HOURS', 0)) or 0)
        for level in self.grid_engine.held_too_long(max_hold):
            # Emir basarisiz olursa her dongude tekrar denemesin (60 sn ara)
            if time.time() - float(level.position.get('hold_try') or 0) < 60:
                continue
            level.position['hold_try'] = time.time()
            log.warning("[GRID] Seviye {0} {1:.0f} saattir acik - MAX_HOLD ile kapatiliyor @ {2}".format(
                level.index, max_hold, round_price(price)))
            self._execute_grid_close(level, price, reason='MAX_HOLD')

        # 1) TRAILING STOP - kârı takip et, kâr kilitle
        # Adaptif motorun sectigi profil trailing mesafesini ayarlar
        # (taban degerin %70-%130'u ile sinirli).
        if Config.TRAILING_ENABLED:
            sl_ratio, tp_ratio = self._adaptive_ratios()
            for level in self.grid_engine.get_open_levels():
                trail = self.grid_engine.update_trailing(
                    level, price,
                    trail_stop_pct=Config.TRAILING_STOP_PCT * sl_ratio,
                    activation_pct=Config.TRAILING_ACTIVATION_PCT * tp_ratio)

                if trail['stop_hit']:
                    log.info("[TRAIL] Seviye {0} trail stop tetiklendi @ {1:.2f}".format(
                        level.index, price))
                    self._execute_grid_close(level, price, reason='TRAIL')
                    continue

                # Multi-TP: kademeli kar alim
                if Config.MULTI_TP_ENABLED and trail['activated']:
                    hits = self.multi_tp.check(trail['unrealized_pct'])
                    for hit in hits:
                        log.info("[MULTI-TP] Seviye {0} TP{1} tetiklendi ({2:+.2f}%)".format(
                            level.index, hit['index'], hit['pct']))

        # 1b) PARTIAL CLOSE - kademeli kâr alma (gercek kismi emir)
        if Config.PARTIAL_CLOSE_ENABLED:
            open_lv = [lv for lv in self.grid_engine.get_open_levels() if lv.position]
            for lv in open_lv:
                self.position_mgr.sync_level(
                    lv.index, lv.position.get('price'),
                    abs(float(lv.position.get('amount') or 0)), lv.side)
            self.position_mgr.prune([lv.index for lv in open_lv])
            for level in open_lv:
                if not level.is_open:
                    continue
                triggers = self.position_mgr.check_partial_take_profit(
                    level.index, price)
                for pct, frac, amount, tp_idx in triggers:
                    log.info("[PARTIAL] Seviye {0} TP{1} ({2:+.2f}%) kismi kapatma: {3:.8f} BTC".format(
                        level.index, tp_idx, pct, amount))
                    res = self._execute_partial_close(
                        level, amount, price, reason='TP{0}'.format(tp_idx + 1))
                    self.position_mgr.mark_tp_hit(level.index, tp_idx)
                    if not level.is_open:
                        break
                    if res['success']:
                        self.audit.log('partial_close', {
                            'grid_level': level.index,
                            'tp_pct': pct,
                            'amount': round(amount, 8),
                            'price': round_price(price),
                            'remaining': round(res['remaining'], 8)
                        })
                        self.prom.inc('bot_partial_closes_total')

        # 2) Kapanacak pozisyonlar (grid seviyesi)
        for level in actions['to_close']:
            if level.is_open:
                # ONEMLI: close_position() ONCE cagriliyordu ve
                # position=None yapiyordu. Sonra _execute_grid_close
                # amount=0 ile emir gonderiyordu -> pozisyon kapanamiyordu.
                self._execute_grid_close(level, price)

        # 3) Acilacak pozisyonlar
        # ONEMLI: Bu dongude birden fazla seviye ayni anda tetiklenebilir.
        # can_open() her seviye icin ayri ayri calisir ve is_open bayragi
        # henuz set edilmedigi icin limit ASILIR (3 pozisyon acildi).
        # Bu yuzden dongu basinda kalan slot sayisini hesaplayip her
        # basarili acilistan sonra azaltiyoruz.
        if not allow_open:
            actions['to_open'] = []
        elif actions['to_open']:
            self._refresh_trend_filter()
            # Guclu trend / ani hareket: grid yeni pozisyon acmaz (stoplar ve hedefler calisir)
            if self._regime_blocks(price):
                actions['to_open'] = []

        max_positions = int(self._trained('max_positions', getattr(Config, 'MAX_GRID_POSITIONS', 2)))
        open_count = sum(1 for lv in self.grid_engine.levels if lv.is_open)
        remaining_slots = max(0, max_positions - open_count)
        self._grid_slots = remaining_slots

        if remaining_slots <= 0:
            if actions['to_open']:
                log.info("[GRID] Pozisyon limiti dolu ({0}/{1}) - yeni acilis yok".format(
                    open_count, max_positions))
                self._log_event('block', 'Pozisyon limiti dolu ({0}/{1})'.format(
                    open_count, max_positions), None,
                    {'open_count': open_count, 'max': max_positions})
            actions['to_open'] = []

        for level in actions['to_open']:
            if remaining_slots <= 0:
                log.info("[GRID] Pozisyon limiti ({0}) dolu - Seviye {1} atlandi".format(
                    max_positions, level.index))
                break
            # COOLDOWN: basarisiz/pending emirdan sonra ayni seviyeye
            # hemen tekrar emir gonderme. Yoksa bekleyen emirler birikir.
            if self._level_in_cooldown(level.index):
                continue
            if not self.grid_engine.can_open(level):
                continue
            # STOP SONRASI SOGUMA: stop olan yonde bir sure yeni islem yok
            if self._side_blocked(level.side):
                continue

            # KOMISYON KORUMASI - grid adimi komisyonu asmazsa islem zarar eder.
            # (Binance spot: 2 emir = %0.20; adim bunun altinda ZARAR yazar)
            step_ok, step_pct, required_pct = self.grid_engine.is_step_profitable()
            if not step_ok:
                if not getattr(self, '_warned_step', False):
                    log.warning("[GRID] Adim {0:.3f}% < komisyon+kar esigi {1:.3f}% "
                                "- islem acilmaz (zarar korumasi)".format(
                                    step_pct, required_pct))
                    self._log_event('block', 'Grid adimi karsiliksiz ({0:.3f}% < {1:.3f}%)'.format(
                        step_pct, required_pct), level.index,
                        {'step_pct': step_pct, 'required': required_pct})
                    self._warned_step = True
                continue
            self._warned_step = False

            # Risk kontrolu
            if not self.risk.can_trade():
                break

            balance = self.exchange.get_balance()

            # KELLY - pozisyon boyutu (bakiyeye gore otomatik olcekleme)
            order_amount = self.grid_engine.order_amount
            if Config.KELLY_ENABLED and not self.watch_mode:
                m = self.metrics
                amount_usdt, kinfo = self.kelly.size(
                    balance['free'],
                    m.win_rate,
                    m.avg_win,
                    m.avg_loss,
                    base_amount=self.grid_engine.order_amount)

                if amount_usdt <= 0:
                    continue

                order_amount = amount_usdt
                # ONEMLI: grid_engine.order_amount KALICI olarak degistirilirse
                # bakiye degistiginde tutar eski degerde kalir (Kelly her
                # dongude yeniden hesaplanmadigi surece). Bu dongude
                # kullanilan tutar yerel degiskende tutulur, grid engine
                # SADECE pozisyon acma icin gereken tutarla guncellenir.
                self.grid_engine.order_amount = amount_usdt
                log.info("[KELLY] Emir tutari: {0:.2f} USDT (kelly {1}, {2})".format(
                    amount_usdt, kinfo.get('reason', '-'), kinfo.get('kelly_fraction', 0)))
            else:
                if not self.risk.check_balance(order_amount, balance['free']):
                    break
                # Emrin gercek maliyeti MIN_NOTIONAL yuksekligine cikabilir
                # (tick size yuvarlamasi). Bakiye o durumda yetmez.
                # Rezerv: gercek tutar + %5 pay
                # KRITIK (futures): Gereken margin = emir notional / kaldirac.
                # Binance min notional (50 USDT) yuklenince gercek ihtiyac
                # order_amount'tan buyuk olur; eski kontrol yetersiz
                # kalirdi -> "insufficient margin" hatasi.
                required_margin = order_amount
                if self.futures:
                    lev = max(1, min(int(Config.LEVERAGE), Config.MAX_LEVERAGE))
                    try:
                        min_notional = float(
                            self.futures.get_min_order_notional(price) or 0)
                        if min_notional > 0:
                            required_margin = max(order_amount,
                                                  min_notional / lev)
                    except Exception:
                        pass
                required = required_margin * 1.05
                if balance['free'] < required:
                    # Tekrarlanan log spam'i onle - sadece bakiye degisince logla
                    if not getattr(self, '_warned_grid_balance', False) or \
                            abs(balance['free'] - getattr(self, '_grid_balance_free', 0)) > 0.5:
                        self._warned_grid_balance = True
                        self._grid_balance_free = balance['free']
                        log.warning("[GRID] Alim icin USDT yetersiz: {0:.2f} < {1:.2f} "
                                    "- Seviye {2} atlandi (bot calismaya devam eder)".format(
                                        balance['free'], required, level.index))
                    break

            # Pozisyon boyutu kontrolu
            amount = order_amount / price
            # KRITIK (futures): BTC limiti spot mantiginda. Futures'ta
            # kaldiracli pozisyonun gercek riski NOTIONAL'dir ve Binance
            # min gereksinimi 0.001 BTC'dir. BTC limiti ile kontrol
            # futures emirlerini ENGELLIYORDU -> notional ile kontrol.
            if self.futures:
                lev = max(1, min(int(getattr(Config, 'LEVERAGE', 1) or 1),
                                 Config.MAX_LEVERAGE))
                notional_check = amount * lev * price
            else:
                notional_check = None
            if not self.risk.check_position_size(amount, notional_check):
                continue

            # Grid engine'in TUTARINI taban degere geri al.
            # ONEMLI: Kelly tutari grid_engine.order_amount'a yazilinca
            # sonraki dongulerde de o tutar kullaniliyordu. Bakiye
            # degisse bile emir tutari eski kalirdi.
            base_order_amount = self.grid_engine.base_order_amount
            if base_order_amount and self.grid_engine.order_amount != base_order_amount:
                self.grid_engine.order_amount = base_order_amount

            # TOPLAM BTC kontrolu - level basina kontrol tek basina yeterli
            # degil. 3 seviye x 0.00012 = 0.00036 > MAX_POSITION_BTC (0.0002)
            # Bu yuzden acik pozisyonlarin toplami da kontrol edilir.
            #
            # ONEMLI (futures): Futures'ta BTC bakiyesi pozisyon buyuklugunu
            # TEMSIL ETMEZ. Kaldirac ile acilan pozisyonun gercek riski
            # notional (USD) tutaridir. Bu yuzden futures modunda BTC limiti
            # yerine NOTIONAL limiti uygulanir. Aksi halde:
            #   - 3x kaldirac ile 15 USDT margin -> 0.000326 BTC
            #   - MAX_POSITION_BTC 0.0003 -> ikinci seviye ENGELLENIR
            # Yani bot kaldirac kazanclarini kullanamaz ve hic islem yapamaz.
            is_futures = bool(self.futures)
            # KRITIK (spot): Limit, botun KENDI acik grid pozisyonlarina
            # uygulanir. Eskiden cuzdandaki TUM serbest BTC sayiliyordu:
            # hesapta MAX_POSITION_BTC'den (orn. 0.0002) fazla BTC varsa
            # (elle alinmis ya da eski islemden kalan) bot HIC alim
            # yapamiyordu ve sebep yalnizca "Toplam BTC limiti" logu idi.
            total_btc = 0.0 if is_futures else self._open_grid_btc()

            if is_futures:
                # Futures: notional (USD) limiti
                leverage = max(1, min(int(getattr(Config, 'LEVERAGE', 1) or 1),
                                      Config.MAX_LEVERAGE))
                # ONEMLI: Gercek emir notional'i = margin x kaldirac.
                # "amount" spot mantiginda order_amount/price olarak
                # hesaplandigi icin kaldiraci icermiyor. Burada
                # _execute_grid_open ile ayni formulu kullanmaliyiz
                # yoksa limit 3 kat underestimate edilir.
                real_amount = (order_amount * leverage) / price
                notional = real_amount * price

                # KRITIK: Binance minimum gereksinimleri (min notional 50
                # USDT / min amount 0.001 BTC) limit kontrolunden SONRA
                # uygulanir. Limit hesabinda da gercek emir notional'i
                # kullanilmali, aksi halde limit yanlis hesaplanir.
                adj = getattr(self.futures, 'adjust_amount_to_minimum', None)
                if callable(adj):
                    try:
                        min_amount, _note = adj(real_amount, price)
                        if min_amount > 0:
                            real_amount = min_amount
                            notional = real_amount * price
                    except Exception:
                        pass

                try:
                    open_notional = sum(
                        float(p.get('contracts') or 0) * price
                        for p in self.futures.get_positions())
                except Exception:
                    open_notional = 0.0
                cfg_max_usdt = float(getattr(Config, 'MAX_POSITION_USDT', 0) or 0)
                if cfg_max_usdt > 0:
                    max_notional = cfg_max_usdt
                else:
                    # ONEMLI: BTC tabanli limit (MAX_POSITION_BTC) alt
                    # coinlerde anlamsizdir. orn. MAX_POSITION_BTC=0.0002,
                    # ETH fiyati 1520 -> 0.0002 x 1520 x 3 = 0.91 USDT,
                    # ama ETH'nin Binance minimumu 21.34 USDT. Limit
                    # minimuma yukseltilse bile kullanici bakiyesi
                    # (orn. 20.94 USDT) bu notional'i kaldiramaz.
                    # Bu yuzden limit serbest bakiyeye gore belirlenir:
                    # en fazla free x kaldirac (marginin tamamini kullan).
                    try:
                        free_bal = float(balance.get('free') or 0)
                    except Exception:
                        free_bal = 0.0
                    if free_bal > 0:
                        max_notional = free_bal * leverage
                    else:
                        max_notional = (Config.MAX_POSITION * price * leverage)

                # KRITIK: Limit, Binance minimum notional'inin ALTINDA
                # olamaz. Aksi halde bot hicbir zaman emir gonderemez
                # (emir reddedilmeden limit kontrolunde engellenir).
                # Limit, en az bir minimum boy pozisyona izin vermeli.
                # get_min_order_notional() tick'e yuvarlanmis GERCEK
                # minimumu dondurur (0.002 BTC = ~91 USDT, 0.001 degil).
                try:
                    min_notional = float(
                        self.futures.get_min_order_notional(price) or 0)
                except Exception:
                    min_notional = 0.0
                if min_notional > 0 and max_notional < min_notional:
                    if cfg_max_usdt > 0:
                        # KRITIK: Kullanicinin ACIKCA belirledigi limit
                        # (MAX_POSITION_USDT) asla yukari esnetilmez.
                        # Eskiden limit sessizce minimuma yukseltiliyordu.
                        if not getattr(self, '_warned_cap_min', False):
                            log.warning("[GRID] MAX_POSITION_USDT ({0:.2f}) Binance minimumunun "
                                        "({1:.2f} USDT) altinda - islem acilmaz. Limiti "
                                        "yukseltin veya daha ucuz bir coin secin.".format(
                                            max_notional, min_notional))
                            self._warned_cap_min = True
                        continue
                    log.warning("[GRID] Notional limiti ({0:.2f}) Binance minimumunun "
                                "({1:.2f} USDT) altinda - limite yukseltildi".format(
                                    max_notional, min_notional))
                    max_notional = min_notional

                if open_notional + notional > max_notional:
                    log.warning("[GRID] Toplam notional limiti asildi: {0:.2f} + "
                                "{1:.2f} > {2:.2f} USDT - Seviye {3} atlandi".format(
                                    open_notional, notional, max_notional,
                                    level.index))
                    self._log_event('block', 'Toplam notional limiti asildi',
                                    level.index, {
                                        'open_notional': round(open_notional, 2),
                                        'notional': round(notional, 2),
                                        'max': round(max_notional, 2)})
                    continue
            elif total_btc + amount > Config.MAX_POSITION:
                log.warning("[GRID] Toplam BTC limiti asildi: {0:.6f} + {1:.6f} > {2:.6f} "
                            "- Seviye {3} atlandi".format(
                                total_btc, amount, Config.MAX_POSITION, level.index))
                self._log_event('block', 'Toplam BTC limiti asildi', level.index, {
                    'total_btc': total_btc, 'amount': amount,
                    'max': Config.MAX_POSITION})
                continue

            # FUNDING BIAS - futures modunda funding'e karsi yonu engelle
            if self.futures and Config.FUNDING_ENABLED:
                bias = self._funding_bias
                # Pozitif funding = long'lar odiyor -> long acmayi engelle
                # Negatif funding = short'lar odiyor -> short acmayi engelle
                if bias > 0.3 and level.side == 'buy':
                    log.info("[FUNDING-BIAS] Seviye {0} ALIS engellendi "
                            "(funding bias: {1:+.2f})".format(level.index, bias))
                    continue
                if bias < -0.3 and level.side == 'sell':
                    log.info("[FUNDING-BIAS] Seviye {0} SATIS engellendi "
                            "(funding bias: {1:+.2f})".format(level.index, bias))
                    continue

            # SLIPPAGE / SPREAD - emir gonderilmeden once kontrol
            if Config.SLIPPAGE_ENABLED:
                ticker = self.exchange.get_ticker(self.trading_symbol)
                ok, reason, sinfo = self.slippage.check_order(
                    ticker, intended_price=price, order_type='limit')
                if not ok:
                    log.warning("[SLIP] Seviye {0} engellendi: {1}".format(
                        level.index, reason))
                    self.audit.log_risk_block('slippage', {
                        'grid_level': level.index,
                        'reason': reason,
                        'info': sinfo
                    })
                    self.prom.inc('bot_orders_blocked_total')
                    self.prom.inc('bot_risk_blocks_total')
                    continue

            # ORDER BOOK - emir duvari sinyali.
            # Eskiden sadece SATIS duvari LONG'u engelliyordu, ALIS duvari
            # SHORT'u hic engellemiyordu -> bot yapisal olarak short'a
            # kayiyordu (canlida 2 gunde 43 long engeli, 0 short engeli).
            # Emir duvarlari kolayca konup cekilebildigi (spoofing) ve
            # gecmis veride test edilemedigi icin engel artik varsayilan
            # KAPALI; acilirsa iki yone de simetrik uygulanir.
            wall = self._orderbook_blocks(level.side)
            if wall:
                log.info("[OB] Guclu {0} duvari - {1} engellendi (L{2})".format(
                    wall, 'ALIS' if level.side == 'buy' else 'SATIS', level.index))
                continue

            # TREND FILTRESI - trende karsi yeni pozisyon acma
            if self.trend_filter is not None and not self.trend_filter.allows(level.side, price):
                key = (level.side, self.trend_filter.direction(price))
                if getattr(self, '_trend_block_logged', None) != key:
                    log.info("[TREND] {0} trend - yeni {1} acilmiyor (EMA {2:.2f})".format(
                        key[1], 'LONG' if level.side == 'buy' else 'SHORT',
                        self.trend_filter.ema))
                    self._trend_block_logged = key
                continue

            # ML guven kontrolu (her yeni seviye acilisinda).
            # Eskiden sadece analizor BUY/SELL derken calisiyordu; grid
            # acilislarinin cogu HOLD sinyalinde oldugu icin model
            # neredeyse hic kullanilmiyordu. Artik seviye yonuyle sorulur.
            entry_sig = self._entry_signal_for(level, signal)
            allowed, confidence = self.learner.should_take_trade(
                entry_sig,
                min_confidence=float(getattr(Config, 'MIN_CONFIDENCE', 55)),
                grid_position_pct=signal.get('position_pct')
            )
            if not allowed:
                log.info("[ML] Seviye {0} {1} atlandi - ogrenilen guven %{2}".format(
                    level.index, entry_sig['signal'], confidence))
                continue

            self._execute_grid_open(level, price)

    def _orderbook_blocks(self, side):
        """Emir duvari bu yondeki yeni acilisi engelliyorsa duvarin adi
        ('SATIS'/'ALIS'), yoksa None. Varsayilan kapali, acikken simetrik."""
        if not (getattr(Config, 'ORDERBOOK_ENABLED', False)
                and getattr(Config, 'ORDERBOOK_BLOCK_ENTRIES', False)):
            return None
        ob = getattr(self, 'last_orderbook', None) or {}
        try:
            strong = float(ob.get('strength', 0) or 0) > float(
                getattr(Config, 'ORDERBOOK_BLOCK_STRENGTH', 0.5))
        except (TypeError, ValueError):
            return None
        sig = ob.get('signal', 'NEUTRAL')
        if strong and sig == 'SELL' and side == 'buy':
            return 'SATIS'
        if strong and sig == 'BUY' and side == 'sell':
            return 'ALIS'
        return None

    def _execute_grid_open(self, level, price):
        """Grid seviyesinde pozisyon ac"""
        try:
            # Futures modunda kaldiracli pozisyon boyutlandirmasi
            leverage = 1
            if self.futures:
                leverage = max(1, min(int(Config.LEVERAGE), Config.MAX_LEVERAGE))
                # Margin = order_amount, notional = margin * kaldirac
                notional = self.grid_engine.order_amount * leverage
                amount = notional / price
                log.info("[FUTURES] Seviye {0} {1} @ {2:.2f} | margin {3} x {4}x = {5} notional".format(
                    level.index,
                    'ALIS' if level.side == 'buy' else 'SATIS',
                    price, self.grid_engine.order_amount, leverage, round(notional, 2)))

                # KRITIK: Binance BTCUSDT Futures minimum gereksinimleri:
                #   min amount 0.001 BTC, min notional 50 USDT
                # 5 USDT margin x 3x = 15 USDT (0.000326 BTC) emir
                # Binance tarafindan REDDEDILIRDI. Miktar burada
                # gereksinimlere gore yukleltilir.
                adj = getattr(self.futures, 'adjust_amount_to_minimum', None)
                if callable(adj):
                    new_amount, note = adj(amount, price)
                    if note:
                        log.warning("[FUTURES] Seviye {0} - {1}".format(
                            level.index, note))
                    if new_amount > 0:
                        amount = new_amount
            else:
                amount = self.grid_engine.order_amount / price

            # Watch modu - sadece log, emir gonderme
            if self.watch_mode:
                side_text = 'ALIS' if level.side == 'buy' else 'SATIS'
                log.info("[WATCH] Seviye {0} {1} @ {2:.2f} (emir GONDERILMEDI)".format(
                    level.index, side_text, price))
                # Pozisyonu sanal olarak ac (state guncelleme)
                self.grid_engine.open_position(level, price)
                self._snapshot_entry(level)
                level.position['time'] = datetime.now().strftime('%H:%M:%S')
                state.add_trade({
                    'time': datetime.now().strftime('%H:%M:%S'),
                    'side': level.side,
                    'price': round_price(price),
                    'amount': round(amount, 6),
                    'profit': 0,
                    'reason': 'WATCH_L{0}'.format(level.index)
                })
                self.risk.register_open()
                self.position_mgr.on_position_open(
                    level.index, price, amount, side=level.side)
                self.audit.log_order_open(
                    level.index, level.side, round_price(price),
                    round(amount, 8), mode='watch')
                self.prom.inc('bot_orders_sent_total')
                self.prom.inc_labeled('bot_order_type_total', 'watch')
                return

            # Limit emir gonderilmiyor - fiyat seviyeye dokundugu an piyasa emri
            # (gercek borsada limit emir de fiyat seviyeye gelince dolar,
            #  ama market emir slippage olmadan aninda gerceklesir)
            # SON KONTROL: bakiye (emir gonderilmeden once)
            # ONEMLI: Toplam BTC limiti kontrolu BIR USTTE (asil karar noktasinda)
            # yapiliyor. Burada TEKRAR yapilmamaliydi:
            #  - Futures'ta BTC limiti anlamsiz (notional kullanilir)
            #  - Buradaki kopya, limit asildiginda return ediyordu ama
            #    _cooldown_level CAGRILMIYORDU -> ayni seviye her dongude
            #    tekrar denenir -> MUKERRER EMIR gonderilirdi.
            bal_now = self.exchange.get_balance()
            # order_amount bu fonksiyonda tanimli degil (disaridan geliyor) -
            # grid engine'in gecerli tutarini kullan.
            eff_order_amount = self.grid_engine.order_amount

            # KRITIK (futures): Gereken margin = emir notional / kaldirac.
            # Binance minimum notional (tick'e yuvarlanmis gercek min)
            # yuklendiginde gercek margin ihtiyagi artar. Yetersiz
            # bakiye kontrolu gercek ihtiyacla yapilmali, aksi halde
            # emir gonderilir ve "insufficient margin" hatasi alinir.
            if self.futures:
                leverage = max(1, min(int(Config.LEVERAGE), Config.MAX_LEVERAGE))
                required_margin = (amount * price) / leverage
                try:
                    min_notional = float(
                        self.futures.get_min_order_notional(price) or 0)
                    if min_notional > 0:
                        required_margin = max(required_margin,
                                              min_notional / leverage)
                except Exception:
                    pass
            else:
                required_margin = eff_order_amount

            if bal_now['free'] < required_margin * 1.05:
                log.warning("[GRID] Alim icin USDT yetersiz (rezervli): {0:.2f} < {1:.2f} - "
                            "Seviye {2} atlandi".format(
                                bal_now['free'], required_margin * 1.05,
                                level.index))
                self._cooldown_level(level.index)
                return False

            # MUKERRER EMIR KORUMASI
            # ONEMLI: Emir gonderilmeden ONCE seviye kilitlenir.
            # Onceki kodda emir gonderiliyor, sonra pozisyon ataniyordu.
            # Arada bir istisna olursa (veya emir gonderilirken seviye
            # guncellenirse) ayni seviye icin IKINCI emir gonderilebiliyordu
            # (2026-12-18 22:11'de "Seviye 2 SATIS" iki kez loglandi).
            # Kilit, emir sonucu ne olursa olsun 60 sn boyunca seviyeyi
            # tekrar denemeyi engeller.
            #
            # AYRICA: Ayni seviye icin zaten bekleyen bir emir varsa
            # (cooldown aktif) YENI EMIR GONDERILMEZ.
            if self._level_in_cooldown(level.index):
                log.info("[GRID] Seviye {0} cooldown'da - tekrar emir gonderilmiyor".format(
                    level.index))
                return False
            self._cooldown_level(level.index)

            fill_mode = 'market'
            if (self._is_live_futures() and getattr(Config, 'MAKER_ENTRY_ENABLED', True)
                    and hasattr(self.exchange, 'maker_entry')):
                # LIMIT (maker) giris: komisyon %0.05 yerine %0.02
                order, fill_mode = self.exchange.maker_entry(
                    level.side, amount, price,
                    timeout=float(getattr(Config, 'MAKER_ENTRY_TIMEOUT_SEC', 20)),
                    fallback_market=bool(getattr(Config, 'MAKER_FALLBACK_MARKET', True)))
                if order is None and fill_mode == 'unfilled':
                    log.info("[MAKER] Seviye {0} limit giris dolmadi - atlandi".format(level.index))
                    return False
            else:
                order = self.exchange.create_order(
                    self.trading_symbol, level.side, amount, price, 'market')

            if order is None:
                # Emir gonderilemedi (dogrulama hatasi / yetki / bakiye).
                # ONEMLI: bu seviye 'to_open' listesinde kalir ve her
                # dongude tekrar denenirdi. Simdi seviye isaretlenir ve
                # kisa sure icin tekrar denenmez.
                log.warning("[GRID] Seviye {0} acilis emri gonderilemedi".format(
                    level.index))
                self.prom.inc('bot_orders_failed_total')
                self._log_event('error', 'Acilis emri gonderilemedi', level.index,
                                {'amount': amount, 'price': price})
                self._cooldown_level(level.index)
                return False

            status = (order.get('status') or '').lower()
            if status in ('open', 'pending', 'created', 'new'):
                # Limit emir henuz dolmadi - POZISYON ACILMAZ ve
                # ayni seviye icin her dongude yeni emir gonderilmez.
                log.warning("[GRID] Seviye {0} acilis emri bekliyor (status={1}) - "
                            "pozisyon acilmadi".format(level.index, status))
                self.prom.inc('bot_orders_blocked_total')
                self._log_event('block', 'Acilis emri bekliyor ({0})'.format(status),
                                level.index, {'amount': amount})
                self._cooldown_level(level.index)
                return False

            filled = float(order.get('filled') or 0)
            if status != 'filled' and filled <= 0:
                log.warning("[GRID] Seviye {0} acilis emri dolmadi (status={1}, "
                            "filled={2}) - pozisyon acilmadi".format(
                                level.index, status, filled))
                self.prom.inc('bot_orders_failed_total')
                self._cooldown_level(level.index)
                return False

            # --- EMIR BASARILI: pozisyonu ac ---
            # ONEMLI: Market emirlerde order['price'] None gelebilir
            # (gercek fiyat order['average'] icindedir). None ile
            # aritmetik yapmak hata veriyordu.
            fill_price = order.get('price') or order.get('average') or price or 0
            try:
                fill_price = float(fill_price)
            except (TypeError, ValueError):
                fill_price = float(price or 0)

            self.grid_engine.open_position(level, fill_price)
            self._snapshot_entry(level)
            # Emirde kullanilan GERCEK (yuvarlatilmis) miktar saklanir,
            # aksi halde kapatma emri farkli miktar yuzunden basarisiz olur
            filled_amount = float(order.get('amount') or 0) or amount
            # ONEMLI: level nesnesi UZERINDE yaz, index ile degil.
            # Grid rebuild sonrasi levels[index] farkli bir nesne olabilir ->
            # pozisyon yanlis seviyeye yazilir, level.position None kalir ve
            # ayni seviye her dongude TEKRAR emir gonderir (mukerrer emir).
            level.position['amount'] = filled_amount
            # Pozisyon slotu tuketildi - ayni dongude baska seviye acilmasin
            self._grid_slots = max(0, getattr(self, '_grid_slots', 1) - 1)
            level.position['time'] = datetime.now().strftime('%H:%M:%S')
            level.position['entry_mode'] = fill_mode
            # Hedefi hemen borsaya koy (bot dursa bile hedef calisir)
            self._last_tp_check = 0.0

            # FIFO - gercek borsa muhacebesi
            try:
                if level.side == 'buy':
                    self.fifo.add(fill_price, filled_amount,
                                  datetime.now().strftime('%H:%M:%S'))
                else:
                    self.fifo.add_short(fill_price, filled_amount,
                                        datetime.now().strftime('%H:%M:%S'))
            except Exception:
                pass

            side_text = 'ALIS' if level.side == 'buy' else 'SATIS'
            log.info("[GRID] Seviye {0} {1} @ {2:.2f} ({3})".format(
                level.index, side_text, fill_price, level.trades))

            # --- Kalici kayit: SQLite ---
            # Pozisyon ve islem kaydi DB'ye yazilir. Restart'ta
            # buradan geri yuklenir.
            if self.db:
                try:
                    self.db.open_position(level.index, level.side,
                                         fill_price, filled_amount,
                                         symbol=self.trading_symbol,
                                         entry_signal=(level.position or {}).get('entry_signal'))
                    self.db.add_bot_trade({
                        'symbol': self.trading_symbol,
                        'time': datetime.now().strftime('%H:%M:%S'),
                        'side': level.side,
                        'price': round_price(fill_price),
                        'amount': round(filled_amount, 8),
                        'cost': round(fill_price * filled_amount, 2),
                        'reason': 'GRID_L{0}'.format(level.index),
                        'closed': False,
                        'level_index': level.index,
                        'symbol': self.trading_symbol,
                    })
                    self._log_event('open',
                                    'Seviye {0} {1} @ {2:.2f}'.format(
                                        level.index, side_text, fill_price),
                                    level.index,
                                    {'amount': filled_amount,
                                     'price': fill_price})
                except Exception as e:
                    log.warning("[DB] Grid acilis kaydedilemedi: {0}".format(e))

            state.add_trade({
                'time': datetime.now().strftime('%H:%M:%S'),
                'side': level.side,
                'price': round_price(fill_price),
                'amount': round(filled_amount, 8),
                'profit': 0,
                'reason': 'GRID_L{0}'.format(level.index),
                'closed': False
            })
            # Gunluk islem sayacini ACILISTA artir. (Once sadece kapanista
            # artiriliyordu -> MAX_DAILY_TRADES hic uygulanmiyordu.)
            self.risk.register_open()
            self.position_mgr.on_position_open(
                level.index, fill_price, filled_amount, side=level.side)
            # ONEMLI: order['price'] None olabilir -> fill_price kullanilir
            self.audit.log_order_open(
                level.index, level.side, round_price(fill_price),
                round(filled_amount, 8), mode=self.mode)
            self.risk.record_success()
            self.prom.inc('bot_orders_sent_total')
            self.prom.inc_labeled('bot_order_type_total', self.mode)
            return True
        except Exception as e:
            log.error("Grid acma hatasi: {0}".format(e))
            self.risk.record_error(e)
            self.prom.inc('bot_orders_failed_total')
            self.audit.log_error(e, {'context': 'grid_open', 'level': level.index})
            return False

    def _cooldown_level(self, level_index):
        """
        Basarisiz/pending emirden sonra ayni seviyeye HEMEN tekrar emir
        gonderilmesini engelle.

        Sorun: emir 'open' (limit pending) dondugunde seviye 'to_open'
        listesinde kaliyordu ve her dongude yeni emir gonderiliyordu.
        Bekleyen emirler birikiyor, bakiye kilitleniyordu.
        """
        cooldown = 60.0
        try:
            cooldown = float(getattr(Config, 'GRID_LEVEL_COOLDOWN_SECONDS', 60.0))
        except Exception:
            pass
        if not hasattr(self, '_level_cooldown'):
            self._level_cooldown = {}
        self._level_cooldown[level_index] = time.time() + cooldown

    def _level_in_cooldown(self, level_index):
        """Seviye cooldown'da mi? (basarisiz/pending emir sonrasi)"""
        cd = getattr(self, '_level_cooldown', None)
        if not cd:
            return False
        until = cd.get(level_index)
        if not until:
            return False
        if time.time() < until:
            return True
        cd.pop(level_index, None)
        return False

    def _execute_partial_close(self, level, amount, price, reason='TP'):
        """
        Kismi kar alma - grid seviyesinin miktarini GERCEKTEN azaltir.

        KRITIK: Eski akista:
          - kismi emir Binance minimumuna YUKARI yuvarlaniyordu
            (0.0008 -> 0.002 = pozisyonun TAMAMI kapaniyordu),
          - grid seviyesi hala TAM miktari tutuyordu -> sonraki grid
            kapanisi borsada TERS pozisyon aciyordu,
          - dolmamis limit emir ('open') basarili sayiliyordu.
        """
        out = {'success': False, 'order': None,
               'remaining': float((level.position or {}).get('amount') or 0)}
        if not level.position:
            return out
        total = abs(float(level.position.get('amount') or 0))
        amount = min(abs(float(amount or 0)), total)
        if amount <= 0:
            return out

        if hasattr(self.exchange, 'close_position_order') and not self.watch_mode:
            try:
                req = self.exchange.get_min_order_requirements(price)
                min_amt = float(req.get('min_amount') or 0)
            except Exception:
                min_amt = 0.0
            amount = self.exchange._round_step(amount, price)
            if amount <= 0 or (min_amt > 0 and (amount < min_amt or
                                                total - amount < min_amt)):
                log.info("[PARTIAL] Seviye {0} {1}: kismi miktar Binance minimumunun altinda "
                         "- atlandi (tam kapanis grid'e birakildi)".format(level.index, reason))
                return out
            close_side = 'sell' if level.side == 'buy' else 'buy'
            res = self.exchange.close_position_order(
                close_side, amount, price,
                expected_net=self._expected_net_position())
            if res.get('already_flat'):
                # Borsada pozisyon yok -> seviyeyi tamamen kapat
                self._execute_grid_close(level, price, force=True, reason='PARTIAL_FLAT')
                out['remaining'] = 0.0
                return out
            if not res.get('ok'):
                return out
            closed = float(res.get('filled') or 0)
            out['order'] = res.get('order')
        elif self.watch_mode or not hasattr(self.exchange, 'create_order'):
            closed = amount
        else:
            side = 'sell' if level.side == 'buy' else 'buy'
            try:
                order = self.exchange.create_order(
                    self.trading_symbol, side, amount, price, 'market')
            except Exception as e:
                log.error("[PARTIAL] Kismi kapatma hatasi: {0}".format(e))
                return out
            if not order or (order.get('status') or '').lower() not in ('filled', 'closed'):
                return out
            closed = float(order.get('filled') or amount)
            out['order'] = order

        closed = min(closed, total)
        entry = float(level.position.get('price') or price)
        gross = ((price - entry) if level.side == 'buy' else (entry - price)) * closed
        fee_rate = float(getattr(Config, 'EXCHANGE_FEE_RATE', 0.001))
        net = gross - (entry + price) * closed * fee_rate
        level.profit += net
        remaining = round(total - closed, 8)
        level.position['amount'] = remaining
        if level.position.get('tp_order_id'):
            # Borsadaki hedef emri eski miktarda: bir sonraki kontrolde
            # iptal edilip kalan miktarla yeniden konur.
            level.position['tp_order_stage'] = -1
            self._last_tp_check = 0.0
        pm = self.position_mgr.positions.get(level.index)
        if pm:
            pm['remaining'] = remaining
        self.position_mgr.partial_close_count += 1
        log.info("[PARTIAL] Seviye {0} {1}: {2:.8f} kapatildi (net {3:+.2f}) - kalan {4:.8f}".format(
            level.index, reason, closed, net, remaining))
        # Islem gecmisine yaz (eskiden yazilmiyordu: panelde acilis 0.017
        # gorunurken pozisyon 0.011'di ve aradaki kapanis hic yoktu)
        trade = {
            'time': datetime.now().strftime('%H:%M:%S'),
            'side': level.side,
            'price': round_price(price),
            'amount': round(closed, 8),
            'cost': round(price * closed, 2),
            'profit': round(net, 4),
            'reason': 'PARTIAL_{0}'.format(reason),
            'closed': True,
            'level_index': level.index,
            'symbol': self.trading_symbol,
        }
        if self.db:
            try:
                self.db.add_bot_trade(trade)
            except Exception as e:
                log.warning("[DB] Kismi kapanis kaydedilemedi: {0}".format(e))
        state.add_trade({k: trade[k] for k in ('time', 'side', 'price', 'amount',
                                                'profit', 'reason', 'closed')})
        if self.db and remaining > 0:
            try:
                self.db.update_position_amount(level.index, remaining)
            except Exception:
                pass
        if remaining <= 0:
            self.grid_engine.commit_close(level, {'net': 0.0})
            self.position_mgr.on_position_close(level.index)
            if self.db:
                try:
                    self.db.close_position(level.index, price, net)
                except Exception:
                    pass
        out.update(success=True, remaining=remaining)
        return out

    def _clear_level_cooldown(self, level_index):
        """Seviye cooldown kaydini sil (pozisyon kapaninca)."""
        cd = getattr(self, '_level_cooldown', None)
        if cd:
            cd.pop(level_index, None)

    def _execute_grid_close(self, level, price, profit=None, force=False, reason=None,
                            prefilled=None):
        """
        Grid seviyesinde pozisyon kapat.

        GUVENLI AKIS (KRITIK):
            1. preview_close()  -> miktar + net kar HESAPLA (state degismez)
            2. emir gonder      -> amount = preview['amount']  (asla 0 degil)
            3. BASARILI ise      -> commit_close() (pozisyon kapatilir)
               BASARISIZ ise    -> pozisyon ACIK kalir, BTK borsada kalir

        ESKI KOD: once close_position() (position=None) sonra amount=0 ile
        emir gonderiyordu -> hicbir pozisyon kapanamiyordu.
        """
        try:
            # --- 0) BORSADAKI HEDEF EMRI ---
            # Bot kendisi kapatacaksa once borsadaki hedef emri iptal edilir
            # (yoksa sonradan yeni pozisyonu kapatabilir). Iptal aninda
            # dolmus cikarsa kapanis ONUN fiyatiyla kaydedilir.
            if not prefilled and (level.position or {}).get('tp_order_id'):
                tp_fill = self._cancel_tp_order(level)
                if tp_fill:
                    prefilled = tp_fill
                    reason = 'TP_EXCHANGE'
            if prefilled:
                price = float(prefilled.get('price') or price)

            # --- 1) MIKTAR ve NET KAR HESAPLA (state degismez) ---
            preview = self.grid_engine.preview_close(level, price)
            if not preview:
                log.warning("[GRID] Seviye {0} kapanis icin gecerli pozisyon yok".format(
                    level.index))
                return False

            amount = preview['amount']
            net_profit = preview['net']
            gross = preview['gross']
            fees = preview['fees']
            entry_price = preview['entry']

            if amount <= 0:
                log.error("[GRID] Seviye {0} kapanis miktari 0 - pozisyon bozuk, "
                          "atlandi".format(level.index))
                return False

            side_text = 'SATIS' if level.side == 'buy' else 'ALIS'
            reason_label = reason or ('GRID_STOP' if force else 'GRID_L{0}'.format(level.index))
            emoji = "+" if net_profit >= 0 else ""

            # --- Watch modu - emir gonderme ---
            if self.watch_mode:
                log.info("[WATCH] Seviye {0} {1} @ {2:.2f} | K/Z: {3}${4:.2f} "
                        "(emir GONDERILMEDI)".format(
                            level.index, side_text, price, emoji, net_profit))
                entry_snapshot = (level.position or {}).get('entry_signal')
                self.grid_engine.commit_close(level, preview)
                self.risk.record_trade(net_profit)
                self._register_stop_cooldown(level.side, reason_label, net_profit)
                self._learn(net_profit, entry_price, entry_snapshot, side=level.side)
                self._record_metrics(net_profit)
                state.add_trade({
                    'time': datetime.now().strftime('%H:%M:%S'),
                    'side': level.side,
                    'price': round_price(price),
                    'amount': round(amount, 6),
                    'profit': round(net_profit, 2),
                    'reason': reason_label,
                    'closed': True
                })
                self.position_mgr.on_position_close(level.index)
                self.audit.log_order_close(
                    level.index, level.side, round_price(price),
                    round(net_profit, 4), reason_label, mode='watch')
                self.prom.inc('bot_trades_total')
                self.prom.inc_labeled(
                    'bot_trade_result_total', 'win' if net_profit >= 0 else 'loss')
                return True

            # --- 2) EMIR GONDER ---
            order = None
            success = False
            if prefilled:
                # Borsadaki hedef emri zaten doldu - yeni emir YOK
                success = True
                log.info("[TP] Seviye {0} borsadaki hedef emriyle kapandi @ {1}".format(
                    level.index, round_price(price)))
            elif hasattr(self.exchange, 'close_position_order'):
                # FUTURES: guvenli kapatma (reduceOnly / net pozisyon kontrolu).
                # KRITIK: Eski kod close_short() basarisiz gorununce (orn.
                # timeout ama emir aslinda dolmus) IKINCI bir BUY market emri
                # gonderiyordu -> short pozisyon LONG'a donuyordu. Manuel
                # kapatma sonrasi da (borsa zaten duz iken) reduceOnly
                # olmayan emirler TERS pozisyon aciyordu.
                close_side = 'sell' if level.side == 'buy' else 'buy'
                res = self.exchange.close_position_order(
                    close_side, amount, price,
                    expected_net=self._expected_net_position())
                if res.get('already_flat'):
                    log.warning("[GRID] Seviye {0} borsada zaten kapali - yerel kayit "
                                "kapatiliyor (K/Z tahmini)".format(level.index))
                    success = True
                elif res.get('ok'):
                    success = True
                else:
                    order = res.get('order')
                    if (res.get('status') or '') in ('open', 'pending', 'created', 'new'):
                        log.warning("[GRID] Seviye {0} kapanis emri bekliyor".format(level.index))
                        return False
            elif level.side == 'sell':
                order = self.exchange.create_order(
                    self.trading_symbol, 'buy', amount, price, 'market')
            else:
                order = self.exchange.create_order(
                    self.trading_symbol, 'sell', amount, price, 'market')

            if order is not None and not success:
                status = (order.get('status') or '').lower()
                if status in ('filled', 'closed'):
                    success = True
                elif status in ('open', 'pending', 'created', 'new'):
                    # Limit emir henuz dolmadi - POZISYON KAPATILMAZ.
                    # Aksi halde her dongude ayni seviye icin yeni emir
                    # gonderilir ve bekleyen emirler birikir.
                    log.warning("[GRID] Seviye {0} kapanis emri bekliyor (status={1}) - "
                                "pozisyon ACIK kaldi".format(level.index, status))
                    self.prom.inc('bot_orders_blocked_total')
                    self._log_event('block',
                                    'Kapanis emri bekliyor ({0})'.format(status),
                                    level.index, {'amount': amount})
                    return False
                elif order.get('filled') is not None and order.get('filled') > 0:
                    success = True

            if not success:
                # EMIR BASARISIZ -> pozisyon ACIK kalir, BTC borsada kalir.
                # Onceki davranis: grid state "kapali" saniyordu ve BTC
                # sonsuza kadar takili kaliyordu.
                log.error("[GRID] Seviye {0} kapanis emri BASARISIZ - pozisyon ACIK "
                          "kaldi (BTC borsada). Miktar: {1:.8f}".format(
                              level.index, amount))
                self.prom.inc('bot_orders_failed_total')
                self._log_event('error', 'Kapanis emri basarisiz', level.index,
                                {'amount': amount, 'price': price})
                return False

            # --- 3) BASARILI: state'i guncelle ---
            entry_snapshot = (level.position or {}).get('entry_signal')
            self.grid_engine.commit_close(level, preview)
            # Cooldown'u temizle: kapanan seviye yeniden acilabilsin.
            # (Aksi halde acilis -> kapanis sonrasi seviye 90 sn bekler.)
            self._clear_level_cooldown(level.index)
            self.risk.record_trade(net_profit)
            self._register_stop_cooldown(level.side, reason_label, net_profit)
            self._learn(net_profit, entry_price, entry_snapshot, side=level.side)
            self._record_metrics(net_profit)

            log.info("[GRID] Seviye {0} {1} @ {2:.2f} | Brut {3}${4:.2f} "
                     "Komisyon ${5:.4f} Net {6}${7:.2f}{8}".format(
                         level.index, side_text, price, emoji, gross,
                         fees, emoji, net_profit,
                         ' [STOP]' if force else ''))

            # --- Kalici kayit: SQLite ---
            if self.db:
                try:
                    self.db.close_position(level.index, price, net_profit)
                    self.db.add_bot_trade({
                        'symbol': self.trading_symbol,
                        'time': datetime.now().strftime('%H:%M:%S'),
                        'side': level.side,
                        'price': round_price(price),
                        'amount': round(amount, 6),
                        'cost': round(price * amount, 2),
                        'profit': round(net_profit, 2),
                        'reason': reason_label,
                        'closed': True,
                        'level_index': level.index,
                    })
                    self._log_event('close',
                                    'Seviye {0} {1} @ {2:.2f} Net {3:+.2f}'.format(
                                        level.index, side_text, price, net_profit),
                                    level.index,
                                    {'net': net_profit, 'gross': gross,
                                     'fees': fees, 'price': price})
                except Exception as e:
                    log.warning("[DB] Grid kapanis kaydedilemedi: {0}".format(e))

            state.add_trade({
                'time': datetime.now().strftime('%H:%M:%S'),
                'side': level.side,
                'price': round_price(price),
                'amount': round(amount, 6),
                'profit': round(net_profit, 2),
                'reason': reason_label,
                'closed': True
            })
            self.position_mgr.on_position_close(level.index)
            self.audit.log_order_close(
                level.index, level.side, round_price(price),
                round(net_profit, 4), reason_label, mode=self.mode)
            self.risk.record_success()
            self.prom.inc('bot_trades_total')
            self.prom.inc_labeled(
                'bot_trade_result_total', 'win' if net_profit >= 0 else 'loss')
            return True

        except Exception as e:
            log.error("Grid kapatma hatasi: {0}".format(e))
            self.risk.record_error(e)
            self.prom.inc('bot_orders_failed_total')
            self.audit.log_error(e, {'context': 'grid_close', 'level': level.index})
            return False

    def _record_metrics(self, profit):
        """Metriklere kayit (Sharpe, Sortino, Calmar icin)"""
        try:
            balance = self.exchange.get_balance()
            self.metrics.record_trade(profit, balance.get('total'))
        except Exception:
            try:
                self.metrics.record_trade(profit)
            except Exception:
                pass

    @staticmethod
    def _order_filled(order):
        """Emir doldu mu? ccxt dolan emirleri 'closed' olarak dondurur.

        KRITIK: Eskiden sadece 'filled' kabul ediliyordu. Futures emri
        'closed' donunce pozisyon kaydedilmiyor, islem gecmisine
        yazilmiyor ve bir sonraki dongude AYNI emir tekrar gonderiliyordu.
        """
        if not order:
            return False
        status = (order.get('status') or '').lower()
        if status in ('filled', 'closed'):
            return True
        try:
            return float(order.get('filled') or 0) > 0
        except (TypeError, ValueError):
            return False

    def _open_position(self, side, price):
        """Pozisyon aç"""
        amount = Config.ORDER_AMOUNT / price

        # KRITIK (futures): BTC limiti yerine notional kontrolu
        # (Binance min amount 0.001 BTC > MAX_POSITION_BTC).
        if self.futures:
            lev = max(1, int(getattr(Config, 'LEVERAGE', 1) or 1))
            notional_check = amount * lev * price
        else:
            notional_check = None

        if not self.risk.check_position_size(amount, notional_check):
            return

        # TOPLAM BTC limiti (mevcut + yeni) - sadece spot icin gecerli
        # (cuzdandaki tum BTC degil, botun acik grid pozisyonlari)
        if not self.futures:
            total_btc = self._open_grid_btc()
            if not self.risk.check_total_btc(total_btc, amount):
                return

        balance = self.exchange.get_balance()
        if not self.risk.check_balance(Config.ORDER_AMOUNT, balance['free']):
            return

        order = self.exchange.create_order(self.trading_symbol, side, amount, price, 'limit')

        if self._order_filled(order):
            # ONEMLI: Market emirlerde order['price'] None gelebilir
            # (gercek fiyat order['average'] icindedir). None ile
            # aritmetik yapmak sonraki hesaplarda TypeError veriyordu.
            fill_price = order.get('price') or order.get('average') or price or 0
            try:
                fill_price = float(fill_price)
            except (TypeError, ValueError):
                fill_price = float(price or 0)
            filled_amount = float(order.get('amount') or 0) or amount

            self.position = {
                'side': side,
                'price': fill_price,
                'amount': filled_amount,
                'order_id': order.get('id'),
                'time': datetime.now().strftime('%H:%M:%S')
            }
            # Gunluk islem sayaci (legacy tek-pozisyon yolu)
            self.risk.register_open()
            log.info(f"📥 Pozisyon açıldı: {side.upper()} @ {round_price(fill_price)}")
            state.update(position=self.position)
            # Islem gecmisi (eskiden bu yolda hic yazilmiyordu)
            trade = {
                'time': self.position['time'],
                'side': side,
                'price': round_price(fill_price),
                'amount': round(filled_amount, 8),
                'profit': 0,
                'reason': 'SIGNAL',
                'closed': False,
            }
            state.add_trade(trade)
            if self.db:
                try:
                    self.db.add_bot_trade(dict(
                        trade, cost=round(fill_price * filled_amount, 4),
                        symbol=self.trading_symbol))
                except Exception as e:
                    log.warning("[DB] Acilis kaydedilemedi: {0}".format(e))

            # Telegram bildirimi
            notifier = get_notifier()
            notifier.notify_position(self.position)

    def _check_exit(self, price):
        """Çıkış kontrolü - adaptif TP/SL kullanır"""
        if not self.position:
            return

        entry_price = self.position['price']
        side = self.position['side']

        # Adaptif parametreler (yoksa config varsayilanlari)
        params = getattr(self, 'active_params', None)
        take_profit = params['take_profit'] if params else Config.TAKE_PROFIT_PCT
        stop_loss = params['stop_loss'] if params else Config.STOP_LOSS_PCT

        if side == 'buy':
            pnl_pct = ((price - entry_price) / entry_price) * 100
        else:
            pnl_pct = ((entry_price - price) / entry_price) * 100

        if pnl_pct >= take_profit:
            self._close_position(price, "TAKE_PROFIT")
        elif pnl_pct <= -stop_loss:
            self._close_position(price, "STOP_LOSS")
        else:
            # Kârı koru - TP'nin yarısına ulaşınca güvenceye al
            protect_level = take_profit * 0.5
            if pnl_pct >= protect_level and self.position.get('protected'):
                self._close_position(price, "PROTECT")
            elif pnl_pct >= protect_level:
                self.position['protected'] = True
                log.info("🛡️ Kâr koruma aktif: {0:.2f}% (TP: {1:.2f}%)".format(
                    pnl_pct, take_profit))

    def _close_position(self, price, reason):
        """Pozisyonu kapat"""
        if not self.position:
            return

        close_side = 'sell' if self.position['side'] == 'buy' else 'buy'
        amount = self.position['amount']
        entry_price = self.position['price']

        # Short pozisyonu demo exchange'de özel işlem gerektirir
        if self.position['side'] == 'sell' and hasattr(self.exchange, 'close_short'):
            success = self.exchange.close_short(amount, price)
            if success:
                profit = (entry_price - price) * amount
                self.risk.record_trade(profit)

                trade = {
                    'time': datetime.now().strftime('%H:%M:%S'),
                    'side': 'sell',
                    'price': round_price(price),
                    'amount': round(amount, 6),
                    'profit': round(profit, 2),
                    'reason': reason
                }
                state.add_trade(trade)

                emoji = "✅" if profit > 0 else "❌"
                log.info(f"{emoji} Kapatıldı: {reason} | Kâr: {profit:+.2f} USDT")

                self.position = None
                state.update(position=None, risk=self.risk.get_status())
            return

        order = self.exchange.create_order(self.trading_symbol, close_side, amount, price, 'limit')

        if self._order_filled(order):
            # ONEMLI: order['price'] None olabilir -> fill_price kullan
            fill_price = order.get('price') or order.get('average') or price or 0
            try:
                fill_price = float(fill_price)
            except (TypeError, ValueError):
                fill_price = float(price or 0)

            if self.position['side'] == 'buy':
                gross = (fill_price - entry_price) * amount
            else:
                gross = (entry_price - fill_price) * amount

            # KOMISYON: brut kar "kar" sanilmamali
            fee_rate = float(getattr(Config, 'EXCHANGE_FEE_RATE', 0.001))
            fees = (entry_price + fill_price) * amount * fee_rate
            profit = gross - fees

            self.risk.record_trade(profit)

            trade = {
                'time': datetime.now().strftime('%H:%M:%S'),
                'side': self.position['side'],
                'price': round_price(fill_price),
                'amount': round(amount, 6),
                'profit': round(profit, 2),
                'reason': reason,
                'closed': True
            }
            state.add_trade(trade)

            emoji = "✅" if profit > 0 else "❌"
            log.info(f"{emoji} Kapatıldı: {reason} | Kâr: {profit:+.2f} USDT")

            # Ogrenme motorlarini besle
            self._learn(profit, entry_price)

            # Telegram bildirimi
            notifier = get_notifier()
            notifier.notify_trade(trade)

            self.position = None
            state.update(position=None, risk=self.risk.get_status())

    def _refresh_trend_filter(self):
        """Trend EMA'sini mum verisinden (en fazla dakikada bir) yeniden hesapla."""
        if not getattr(Config, 'USE_TREND_FILTER', False):
            self.trend_filter = None
            return
        now = time.time()
        if self.trend_filter is not None and now - self._trend_refresh_ts < 60:
            return
        try:
            from bot.trend_filter import TrendFilter
            period = int(Config.TREND_EMA_PERIOD)
            ohlcv = self.exchange.get_ohlcv(self.trading_symbol, Config.TRADING_TIMEFRAME,
                                            min(1000, period * 3)) or []
            closes = [float(c[4]) for c in ohlcv if c and c[4]]
            if len(closes) < period:
                return
            tf = TrendFilter(period, Config.TREND_THRESHOLD_PCT)
            tf.seed(closes)
            self.trend_filter = tf
            self._trend_refresh_ts = now
        except Exception as e:
            log.warning("[TREND] Filtre guncellenemedi: {0}".format(e))

    def _open_grid_btc(self):
        """Botun acik grid seviyelerindeki toplam BTC miktari (mutlak)."""
        total = 0.0
        for lv in self.grid_engine.get_open_levels():
            try:
                total += abs(float((lv.position or {}).get('amount') or 0))
            except (TypeError, ValueError):
                continue
        return total

    def _grid_unrealized(self, price):
        """Acik grid seviyelerinin tahmini K/Z'si (spot/paper icin)."""
        total = 0.0
        for lv in self.grid_engine.get_open_levels():
            pos = lv.position or {}
            entry = float(pos.get('price') or 0)
            amt = abs(float(pos.get('amount') or 0))
            if entry <= 0:
                continue
            total += ((price - entry) if lv.side == 'buy' else (entry - price)) * amt
        return total

    def _adaptive_ratios(self):
        """Adaptif profilin taban degere orani (0.7 - 1.3 arasi)."""
        p = getattr(self, 'active_params', None) or {}
        try:
            base_sl = float(os.getenv('STOP_LOSS_PERCENT', '2.5'))
            base_tp = float(os.getenv('TAKE_PROFIT_PERCENT', '1.0'))
            sl = float(p.get('stop_loss') or base_sl) / base_sl if base_sl > 0 else 1.0
            tp = float(p.get('take_profit') or base_tp) / base_tp if base_tp > 0 else 1.0
        except (TypeError, ValueError):
            return 1.0, 1.0
        return max(0.7, min(1.3, sl)), max(0.7, min(1.3, tp))

    def _snapshot_entry(self, level):
        """
        Pozisyon ACILDIGI andaki piyasa durumunu sakla.
        KRITIK: Model eskiden KAPANIS anindaki sinyalle egitiliyordu ->
        "bu kosullarda acilan islem kazandi mi?" sorusunu degil, alakasiz
        bir anin durumunu ogreniyordu.
        """
        try:
            sig = dict(self.last_signal or {})
            snap = {
                'rsi': float(sig.get('rsi', self.grid_info.get('rsi', 50)) or 50),
                'trend': sig.get('trend', self.grid_info.get('trend', 'YATAY')),
                'volatility': float(sig.get('volatility',
                                            self.grid_info.get('volatility', 1)) or 1),
                'signal': 'BUY' if level.side == 'buy' else 'SELL',
                'position_pct': sig.get('position_pct'),
                'strategy': (getattr(self, 'active_params', None) or {}).get('strategy'),
            }
            if level.position is not None:
                level.position['entry_signal'] = snap
        except Exception:
            pass

    def _entry_signal_for(self, level, signal):
        """Acilis icin ogrenme modelinin gorecegi sinyal (yon = seviye yonu)"""
        sig = dict(signal or {})
        sig['signal'] = 'BUY' if level.side == 'buy' else 'SELL'
        sig.setdefault('rsi', self.grid_info.get('rsi', 50))
        sig.setdefault('trend', self.grid_info.get('trend', 'YATAY'))
        sig.setdefault('volatility', self.grid_info.get('volatility', 1))
        return sig

    # ------------------------------------------------------------------
    # STOP SONRASI YON SOGUMASI (Freqtrade "StoplossGuard" benzeri)
    # ------------------------------------------------------------------
    def _side_block_state(self):
        if getattr(self, '_side_block', None) is None:
            data = None
            if self.db:
                try:
                    data = self.db.get_sync_state('side_block')
                except Exception:
                    data = None
            self._side_block = data if isinstance(data, dict) else {}
        return self._side_block

    def _register_stop_cooldown(self, side, reason, net_profit):
        """Zararla biten STOP kapanisindan sonra o yonde STOP_COOLDOWN_MINUTES islem yok."""
        mins = float(self._trained('cooldown_min', getattr(Config, 'STOP_COOLDOWN_MINUTES', 120)) or 0)
        if mins <= 0 or side not in ('buy', 'sell') or net_profit >= 0:
            return
        if 'STOP' not in str(reason or '').upper():
            return
        st = self._side_block_state()
        st[side] = time.time() + mins * 60
        if self.db:
            try:
                self.db.set_sync_state('side_block', st)
            except Exception:
                pass
        log.warning("[SOGUMA] {0} stop oldu - {1:.0f} dk yeni {0} acilmayacak".format(
            'LONG' if side == 'buy' else 'SHORT', mins))
        self._log_event('block', '{0} stop sonrasi {1:.0f} dk soguma'.format(
            'LONG' if side == 'buy' else 'SHORT', mins), None, {'side': side, 'reason': reason})

    def _side_blocked(self, side):
        until = float(self._side_block_state().get(side) or 0)
        if until <= time.time():
            return False
        key = (side, int(until))
        if getattr(self, '_side_block_logged', None) != key:
            log.info("[SOGUMA] Yeni {0} acilmiyor - {1:.0f} dk kaldi".format(
                'LONG' if side == 'buy' else 'SHORT', (until - time.time()) / 60))
            self._side_block_logged = key
        return True

    def _side_block_status(self):
        now = time.time()
        return {k: round((float(v) - now) / 60, 1) for k, v in self._side_block_state().items()
                if float(v or 0) > now}

    # ------------------------------------------------------------------
    # BORSADAKI HEDEF (TAKE-PROFIT) EMIRLERI
    # ------------------------------------------------------------------
    def _cancel_tp_order(self, level):
        """Hedef emrini iptal et. Iptalden once dolduysa {'price': ort} doner."""
        pos = level.position or {}
        oid = pos.get('tp_order_id')
        if not oid:
            return None
        pos['tp_order_id'] = None
        try:
            self.exchange.cancel_order(oid, self.trading_symbol)
            st = self.exchange.order_state(oid)
        except Exception as e:
            log.warning("[TP] Hedef emri iptal/durum hatasi: {0}".format(e))
            return None
        if st and st.get('status') in ('closed', 'filled'):
            return {'price': float(st.get('average') or pos.get('tp_order_px') or 0) or None}
        return None

    def _maintain_tp_orders(self, price):
        """Acik pozisyonlarin hedef emirlerini borsada tut, dolanlari kaydet."""
        if not self._is_live_futures() or not getattr(Config, 'EXCHANGE_TP_ENABLED', True):
            return
        if not hasattr(self.exchange, 'place_tp_order'):
            return
        now = time.time()
        if now - getattr(self, '_last_tp_check', 0) < 20:
            return
        self._last_tp_check = now
        # Yeni surec: onceki surecin hedef emirleri kim oldugu bilinmez ->
        # temizle ve yeniden koy (yetim emir kalmasin).
        if not getattr(self, '_tp_synced', False):
            try:
                n = self.exchange.cancel_tp_orders()
                if n:
                    log.info("[TP] Onceki surecten {0} hedef emri temizlendi".format(n))
            except Exception as e:
                log.warning("[TP] Eski hedef emirleri temizlenemedi: {0}".format(e))
                return
            for lv in self.grid_engine.get_open_levels():
                lv.position['tp_order_id'] = None
            self._tp_synced = True

        for lv in list(self.grid_engine.get_open_levels()):
            pos = lv.position
            target, stage = self.grid_engine.roi_target(lv)
            if not target:
                continue
            oid = pos.get('tp_order_id')
            if oid:
                st = self.exchange.order_state(oid)
                if st is None:
                    continue
                if st['status'] in ('closed', 'filled'):
                    avg = float(st.get('average') or pos.get('tp_order_px') or target)
                    self._execute_grid_close(lv, avg, reason='TP_EXCHANGE', prefilled={'price': avg})
                    continue
                if st['status'] in ('canceled', 'cancelled', 'expired', 'rejected'):
                    pos['tp_order_id'] = None
                elif stage != pos.get('tp_order_stage'):
                    # Zamana bagli hedef kucludu -> emri yeni fiyata tasi
                    fill = self._cancel_tp_order(lv)
                    if fill:
                        self._execute_grid_close(lv, fill['price'] or target, reason='TP_EXCHANGE',
                                                 prefilled=fill)
                        continue
                else:
                    continue
            if now - float(pos.get('tp_try') or 0) < 60:
                continue
            pos['tp_try'] = now
            # Fiyat hedefi zaten gectiyse post-only reddedilir; bot kendisi kapatir
            if (lv.side == 'sell' and price <= target) or (lv.side == 'buy' and price >= target):
                continue
            close_side = 'buy' if lv.side == 'sell' else 'sell'
            new_id = self.exchange.place_tp_order(close_side, float(pos.get('amount') or 0), target)
            if new_id:
                pos['tp_order_id'] = new_id
                pos['tp_order_px'] = target
                pos['tp_order_stage'] = stage

    # ------------------------------------------------------------------
    # GECMIS GRAFIKTEN EGITIM
    # ------------------------------------------------------------------
    def _train_flag_file(self):
        return os.path.join(os.path.dirname(self._control_cmd_file()), '.train')

    def _maybe_start_training(self):
        """Gerekirse arka planda egitimi baslat (6 saatte bir / panelden)."""
        if not getattr(Config, 'HISTORY_TRAINING_ENABLED', True):
            return
        if self._train_thread is not None and self._train_thread.is_alive():
            return
        rep = self.training_report or {}
        # Saklanan raporun ayarini uygula (yeni surec / sembol ayni ise)
        if self.trained_params is None and rep.get('ok') and rep.get('symbol') == self.trading_symbol \
                and rep.get('apply') and getattr(Config, 'HISTORY_TRAINING_APPLY', True):
            ch = rep.get('chosen') or {}
            if ch.get('range_pct') and ch.get('levels'):
                self.trained_params = self._params_from_choice(ch)
                log.info("[EGITIM] Kayitli egitim ayari uygulaniyor: {0}".format(self.trained_params))
        forced = os.path.exists(self._train_flag_file())
        interval = float(getattr(Config, 'HISTORY_TRAINING_INTERVAL_HOURS', 6)) * 3600
        last = 0.0
        try:
            if rep.get('ran_at') and rep.get('symbol') == self.trading_symbol:
                last = datetime.fromisoformat(rep['ran_at']).timestamp()
        except (TypeError, ValueError):
            last = 0.0
        if not forced and time.time() - last < interval:
            return
        # Basarisiz denemeden sonra 15 dk bekle (ag hatasi dongusu olmasin)
        if not forced and time.time() - getattr(self, '_train_fail_ts', 0) < 900:
            return
        if forced:
            try:
                os.remove(self._train_flag_file())
            except OSError:
                pass
        self._train_thread = threading.Thread(target=self._training_worker, daemon=True,
                                              name='history-trainer')
        self._train_thread.start()

    def _sim_fee_rate(self):
        """Simulasyon komisyonu: maker giris + borsadaki hedef aciksa maker/taker ortalamasi."""
        taker = float(Config.EXCHANGE_FEE_RATE)
        if self.futures and getattr(Config, 'MAKER_ENTRY_ENABLED', True) \
                and getattr(Config, 'EXCHANGE_TP_ENABLED', True):
            maker = float(getattr(Config, 'MAKER_FEE_RATE', taker))
            return round(min(taker, (maker + taker) / 2), 6)
        return taker

    @staticmethod
    def _params_from_choice(ch):
        """Egitim raporundaki secimi canli ayarlara cevirir (risk alanlari opsiyonel)."""
        out = {'range_pct': float(ch['range_pct']), 'levels': int(ch['levels'])}
        for key in ('stop_pct', 'cooldown_min', 'max_hold_h', 'trend_pause_er'):
            if ch.get(key) is not None:
                out[key] = float(ch[key])
        if ch.get('max_positions'):
            out['max_positions'] = int(ch['max_positions'])
        return out

    def _trained(self, key, default):
        """Egitimin sectigi ayar; yoksa .env varsayilani."""
        val = (getattr(self, 'trained_params', None) or {}).get(key)
        return default if val is None else val

    def _training_worker(self):
        try:
            log.info("[EGITIM] Gecmis grafik analizi basladi ({0})".format(self.trading_symbol))
            self._trainer = HistoryTrainer(self.trading_symbol, futures=bool(self.futures),
                                           fee_rate=self._sim_fee_rate())
            # Karsilastirma tabani: kullanicinin .env ayari
            current = {'range_pct': float(Config.GRID_PERCENT_RANGE), 'levels': int(Config.GRID_LEVELS),
                       'stop_pct': float(getattr(Config, 'GRID_STOP_LOSS_PCT', 4.0)),
                       'cooldown_min': float(getattr(Config, 'STOP_COOLDOWN_MINUTES', 120) or 0),
                       'max_hold_h': float(getattr(Config, 'MAX_HOLD_HOURS', 24) or 0),
                       'trend_pause_er': float(getattr(Config, 'TREND_PAUSE_ER', 0) or 0),
                       'max_positions': int(getattr(Config, 'MAX_GRID_POSITIONS', 2))}
            report, samples = self._trainer.run(current)
            if not report.get('ok'):
                self._train_error = report.get('error')
                self._train_fail_ts = time.time()
                log.warning("[EGITIM] Basarisiz: {0}".format(self._train_error))
                return
            report['ml'] = self.learner.set_sim_samples(
                samples, {'ran_at': report['ran_at'], 'symbol': report['symbol'],
                          'lookback_days': report['lookback_days']})
            if report.get('apply') and getattr(Config, 'HISTORY_TRAINING_APPLY', True):
                self.trained_params = self._params_from_choice(report['chosen'])
            else:
                self.trained_params = None
            report['applied'] = self.trained_params is not None
            try:
                report['sim_vs_live'] = self._record_sim_vs_live(self._trainer, self.trained_params or current)
            except Exception as e:
                log.warning("[SIM-GERCEK] Karsilastirma yapilamadi: {0}".format(e))
            self.training_report = report
            self._train_error = None
            if self.db:
                try:
                    self.db.set_model_state('history_training', report)
                except Exception as e:
                    log.warning("[EGITIM] Rapor kaydedilemedi: {0}".format(e))
            self._log_event('training', 'Egitim: {0} gun, {1} kesit, secilen grid %{2} x {3} ({4})'.format(
                report['lookback_days'], len(report['segments']), report['chosen']['range_pct'],
                report['chosen']['levels'], report['apply_reason']), None, report['chosen'])
        except Exception as e:
            self._train_error = str(e)
            self._train_fail_ts = time.time()
            log.warning("[EGITIM] Hata: {0}".format(e))
        finally:
            self._trainer = None
        self._run_scanner()

    # ------------------------------------------------------------------
    # PIYASA DURUMU KORUMASI (trend durdurma / ani hareket) - bot/regime.py
    # ------------------------------------------------------------------
    def _regime_closes(self):
        """Tamamlanmis 15 dk kapanislari (60 sn onbellek)."""
        ts, closes = getattr(self, '_regime_cache', (0.0, []))
        if time.time() - ts < 60 and closes:
            return closes
        try:
            n = int(getattr(Config, 'TREND_PAUSE_LOOKBACK', 16)) + 4
            ohlcv = self.exchange.get_ohlcv(self.trading_symbol, '15m', n) or []
            closes = [float(c[4]) for c in ohlcv[:-1] if c and c[4]]   # son mum kapanmadi
        except Exception as e:
            log.warning("[REJIM] Mum verisi alinamadi: {0}".format(e))
            closes = closes or []
        self._regime_cache = (time.time(), closes)
        return closes

    def _regime_blocks(self, price):
        """True -> yeni acilis yok (guclu trend ya da ani hareket)."""
        now = time.time()
        er_min = float(self._trained('trend_pause_er', getattr(Config, 'TREND_PAUSE_ER', 0)) or 0)
        shock_pct = float(getattr(Config, 'SHOCK_PCT', 1.5) or 0)
        if er_min <= 0 and shock_pct <= 0:
            self._regime_state = {}
            return False
        if now < getattr(self, '_shock_until', 0):
            return True
        closes = self._regime_closes()
        if len(closes) < 2:
            return False
        g = regime_guard.check(closes, price, lookback=int(getattr(Config, 'TREND_PAUSE_LOOKBACK', 16)),
                               er_min=er_min, move_min=float(getattr(Config, 'TREND_PAUSE_MOVE_PCT', 1.5)),
                               shock_pct=shock_pct)
        g['er_min'] = er_min
        self._regime_state = g
        pause_min = float(getattr(Config, 'SHOCK_PAUSE_MINUTES', 30) or 0)
        if g['shock'] and pause_min > 0:
            self._shock_until = now + pause_min * 60
            log.warning("[REJIM] Ani hareket %{0:.2f} - {1:.0f} dk yeni acilis yok".format(g['jump_pct'], pause_min))
            return True
        if g['trend']:
            key = 'up' if g['move_pct'] > 0 else 'down'
            if getattr(self, '_regime_logged', None) != key:
                log.info("[REJIM] Guclu {0} trend (%{1:+.2f}, verim {2:.2f}) - grid yeni acilis yapmiyor".format(
                    'YUKARI' if key == 'up' else 'ASAGI', g['move_pct'], g['er']))
                self._regime_logged = key
            return True
        self._regime_logged = None
        return False

    def _regime_status(self):
        g = dict(getattr(self, '_regime_state', None) or {})
        left = getattr(self, '_shock_until', 0) - time.time()
        g['shock_left_min'] = round(left / 60, 1) if left > 0 else 0
        g['paused'] = ('shock' if left > 0 else ('trend' if g.get('trend') else None))
        g['move_min'] = float(getattr(Config, 'TREND_PAUSE_MOVE_PCT', 1.5))
        return g

    # ------------------------------------------------------------------
    # SIMULASYON <-> GERCEK karsilastirmasi ve GUNLUK OZET
    # ------------------------------------------------------------------
    def _live_window(self, from_ms, to_ms):
        """Pencerede kapanan canli islemler: islem basina net % toplami (simulasyonla ayni olcu)."""
        # DCA modunda birden cok coin islem gorur: hepsi sayilir
        sym = None if self._dca_enabled() else self.trading_symbol
        rows = self.db.closed_bot_trades_between(sym, from_ms, to_ms) if self.db else []
        pcts = []
        for r in rows:
            notional = r['price'] * r['amount']
            if notional > 0:
                pcts.append(r['profit'] / notional * 100)
        return {'live_net': round(sum(pcts), 3), 'live_trades': len(pcts),
                'live_usdt': round(sum(r['profit'] for r in rows), 4),
                'live_stops': sum(1 for r in rows if 'STOP' in r['reason'].upper()),
                'live_win_rate': round(sum(1 for p in pcts if p > 0) / len(pcts) * 100, 1) if pcts else 0.0}

    def _record_sim_vs_live(self, trainer, params):
        """Son egitim araligini aktif ayarla simule et, canliyla karsilastir, gecmise ekle."""
        hist = list(getattr(self, 'sim_live', None) or [])
        hours = float(getattr(Config, 'HISTORY_TRAINING_INTERVAL_HOURS', 6))
        if hist:
            gap_h = (time.time() * 1000 - hist[-1]['to_ts']) / 3600000.0
            hours = max(1.0, min(24.0, gap_h))
        chk = trainer.recent_check(params, hours=hours)
        if not chk:
            return None
        entry = dict(chk, **self._live_window(chk['from_ts'], chk['to_ts']))
        entry['hours'] = round(hours, 1)
        entry['params'] = {k: params.get(k) for k in ('range_pct', 'levels')}
        if hist and entry['from_ts'] < hist[-1]['to_ts']:
            entry['from_ts'] = hist[-1]['to_ts']
        hist.append(entry)
        self.sim_live = hist[-60:]
        if self.db:
            try:
                self.db.set_model_state('sim_vs_live', self.sim_live)
            except Exception:
                pass
        log.info("[SIM-GERCEK] Son {0:.0f} sa: simulasyon %{1:+.2f} ({2} islem) / gercek %{3:+.2f} ({4} islem)".format(
            hours, entry['sim_net'], entry['sim_trades'], entry['live_net'], entry['live_trades']))
        return entry

    def _sim_live_status(self):
        hist = list(getattr(self, 'sim_live', None) or [])
        if not hist:
            return {}
        tot = {k: round(sum(h.get(k) or 0 for h in hist), 3)
               for k in ('sim_net', 'live_net', 'sim_trades', 'live_trades', 'live_usdt')}
        tot['windows'] = len(hist)
        tot['hours'] = round(sum(h.get('hours') or 0 for h in hist), 1)
        return {'total': tot, 'recent': hist[-8:]}

    def _maybe_daily_summary(self):
        hour = int(getattr(Config, 'DAILY_SUMMARY_HOUR_UTC', 20))
        if hour < 0 or not self.db:
            return
        now = datetime.now(timezone.utc)
        if now.hour < hour:
            return
        today = now.strftime('%Y-%m-%d')
        if getattr(self, '_summary_sent_for', None) == today:
            return
        try:
            if self.db.get_sync_state('daily_summary_date') == today:
                self._summary_sent_for = today
                return
            # once isaretle: devir aninda iki surec ayni ozeti gondermesin
            self.db.set_sync_state('daily_summary_date', today)
            self._summary_sent_for = today
            msg = self._daily_summary_text()
            get_notifier().send(msg)
            log.info("[OZET] Gunluk ozet hazirlandi")
        except Exception as e:
            log.warning("[OZET] Gunluk ozet gonderilemedi: {0}".format(e))

    def _daily_summary_text(self):
        to_ms = int(time.time() * 1000)
        w = self._live_window(to_ms - 24 * 3600 * 1000, to_ms)
        snap = {}
        try:
            snap = state.get() or {}
        except Exception:
            snap = {}
        dca = self._dca_status() if self._dca_enabled() else None
        lines = ["<b>📊 Günlük Özet — {0}</b>".format(
            'DCA botu' if dca else self.trading_symbol.split(':')[0])]
        lines.append("Son 24 saat: <b>{0:+.2f} USDT</b> · {1} işlem · kazanma %{2:.0f} · {3} stop".format(
            w['live_usdt'], w['live_trades'], w['live_win_rate'], w['live_stops']))
        if snap.get('balance') is not None:
            lines.append("Bakiye: {0:.2f} USDT".format(float(snap.get('balance') or 0)))
        if dca:
            lines += ["Açık: {0} {1} · {2} emir · %{3:+.2f}".format(
                c['symbol'].split('/')[0], 'Long' if c['deal']['side'] == 'long' else 'Short',
                c['deal']['orders'], c['deal']['pnl_pct'] or 0) for c in dca['coins'] if c['deal']]
            return "\n".join(lines)
        open_lv = self.grid_engine.get_open_levels() if getattr(self, 'grid_engine', None) else []
        if open_lv:
            lines.append("Açık: " + ", ".join("{0} @ {1}".format(
                'Long' if lv.side == 'buy' else 'Short', round_price(lv.position.get('price'))) for lv in open_lv))
        tp = self.trained_params
        rep = self.training_report or {}
        if tp:
            lines.append("Eğitimin ayarı: grid %{0} × {1}, stop %{2}".format(
                tp.get('range_pct'), tp.get('levels'), tp.get('stop_pct', '-')))
        elif rep.get('apply_reason'):
            lines.append("Eğitim: {0}".format(rep['apply_reason']))
        sl = self._sim_live_status().get('total')
        if sl:
            lines.append("Simülasyon↔gerçek ({0:.0f} sa): %{1:+.2f} / %{2:+.2f}".format(
                sl['hours'], sl['sim_net'], sl['live_net']))
        sc = (self.scan_report or {}).get('coins') or []
        if sc:
            lines.append("Tarayıcı önerisi: " + ", ".join(
                "{0} ({1})".format(c['symbol'].split('/')[0], c['score']) for c in sc[:3]))
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # COIN TARAYICI (oneri) ve PANELDEN BACKTEST
    # ------------------------------------------------------------------
    def _run_scanner(self):
        if not getattr(Config, 'SCANNER_ENABLED', True):
            return
        try:
            self.scan_report = CoinScanner(futures=bool(self.futures)).scan(current_symbol=self.trading_symbol)
            if self.db:
                self.db.set_model_state('coin_scan', self.scan_report)
        except Exception as e:
            log.warning("[TARAMA] Hata: {0}".format(e))

    def _backtest_flag_file(self):
        return os.path.join(os.path.dirname(self._control_cmd_file()), '.backtest')

    def _maybe_start_backtest(self):
        path = self._backtest_flag_file()
        if not os.path.exists(path):
            return
        if self._bt_thread is not None and self._bt_thread.is_alive():
            return
        try:
            with open(path, 'r', encoding='utf-8') as f:
                req = json.load(f)
        except (OSError, ValueError):
            req = {}
        try:
            os.remove(path)
        except OSError:
            pass
        if not isinstance(req, dict):
            req = {}
        self._bt_thread = threading.Thread(target=self._backtest_worker, args=(req,), daemon=True,
                                           name='panel-backtest')
        self._bt_thread.start()

    def _backtest_worker(self, req):
        try:
            log.info("[BACKTEST] Panelden test istendi: {0}".format(req))
            fee = req.get('fee_rate')
            self._bt_trainer = HistoryTrainer(self.trading_symbol, futures=bool(self.futures),
                                              fee_rate=float(fee) if fee else self._sim_fee_rate())
            res = self._bt_trainer.backtest(req.get('days', 7), req)
            self.backtest_report = res
            if res.get('ok'):
                sm = res['summary']
                log.info("[BACKTEST] {0} gun: net %{1} / {2} islem / kazanma %{3} / max DD %{4}".format(
                    res['days'], sm['net_pct'], sm['trades'], sm['win_rate'], sm['max_dd']))
            else:
                log.warning("[BACKTEST] Basarisiz: {0}".format(res.get('error')))
            if self.db:
                self.db.set_model_state('panel_backtest', res)
        except Exception as e:
            self.backtest_report = {'ok': False, 'error': str(e)[:200],
                                    'ran_at': datetime.now().isoformat(timespec='seconds')}
            log.warning("[BACKTEST] Hata: {0}".format(e))
        finally:
            self._bt_trainer = None

    def _backtest_status(self):
        rep = dict(self.backtest_report or {})
        running = self._bt_thread is not None and self._bt_thread.is_alive()
        rep['running'] = running
        rep['progress'] = self._bt_trainer.progress if (running and self._bt_trainer) else ''
        return rep

    def _training_status(self):
        rep = dict(self.training_report or {})
        running = self._train_thread is not None and self._train_thread.is_alive()
        interval_h = float(getattr(Config, 'HISTORY_TRAINING_INTERVAL_HOURS', 6))
        nxt = None
        try:
            if rep.get('ran_at'):
                nxt = datetime.fromtimestamp(
                    datetime.fromisoformat(rep['ran_at']).timestamp() + interval_h * 3600
                ).isoformat(timespec='seconds')
        except (TypeError, ValueError):
            nxt = None
        rep.update({
            'enabled': bool(getattr(Config, 'HISTORY_TRAINING_ENABLED', True)),
            'auto_apply': bool(getattr(Config, 'HISTORY_TRAINING_APPLY', True)),
            'running': running,
            'progress': (self._trainer.progress if (running and self._trainer) else ''),
            'error': self._train_error,
            'active_params': self.trained_params,
            'env_params': {'range_pct': float(Config.GRID_PERCENT_RANGE), 'levels': int(Config.GRID_LEVELS),
                           'stop_pct': float(getattr(Config, 'GRID_STOP_LOSS_PCT', 4.0)),
                           'cooldown_min': float(getattr(Config, 'STOP_COOLDOWN_MINUTES', 120) or 0),
                           'max_hold_h': float(getattr(Config, 'MAX_HOLD_HOURS', 24) or 0),
                           'trend_pause_er': float(getattr(Config, 'TREND_PAUSE_ER', 0) or 0),
                           'max_positions': int(getattr(Config, 'MAX_GRID_POSITIONS', 2))},
            'interval_hours': interval_h,
            'next_run_at': nxt,
        })
        return rep

    def _chart_trades(self):
        """Grafik isaretleri: tam zaman damgali bot islemleri (60 sn onbellek)."""
        ts, data = self._chart_trades_cache
        if time.time() - ts < 60 and data:
            return data
        if not self.db:
            return []
        extras = list((getattr(self, '_trend_extras', None) or {}).keys())
        if self._dca_enabled():
            extras += list(Config.DCA_SYMBOLS) + self._trend_extra_symbols()
        if extras:
            # Coin sepeti: grafikte secilen coinin islemleri gosterilir (panel sembole gore suzer)
            keep = set([self.trading_symbol, ''] + extras)
            data = [t for t in self.db.chart_trades(None, limit=600) if (t.get('symbol') or '') in keep]
        else:
            data = self.db.chart_trades(self.trading_symbol, limit=300)
        self._chart_trades_cache = (time.time(), data)
        return data

    def _restore_metrics(self):
        """Performans metrikleri her saatlik yeniden baslatmada sifirlaniyordu."""
        if not self.db or getattr(self.metrics, 'total_trades', 0):
            return
        try:
            profits = self.db.closed_bot_profits(None if self._dca_enabled() else self.trading_symbol)
            for pr in profits:
                self.metrics.record_trade(pr)
            if profits:
                log.info("[METRIK] {0} kapanmis islem DB'den yuklendi".format(len(profits)))
        except Exception as e:
            log.warning("[METRIK] DB'den yuklenemedi: {0}".format(e))

    def _learn(self, profit, entry_price, entry_snapshot=None, side=None):
        """Ogrenme motorlarini besle - islem sonucu ile (ACILIS anindaki durum)"""
        try:
            signal = entry_snapshot
            if not signal:
                # Acilis bilgisi yok (eski kayit): yon MUTLAKA pozisyonun
                # yonu olmali. Eskiden kapanis anindaki analizor sinyali
                # kullaniliyordu -> short'lar "BUY" olarak ogreniliyordu.
                signal = dict(self.last_signal or {})
                if side in ('buy', 'sell'):
                    signal['signal'] = 'BUY' if side == 'buy' else 'SELL'
                signal['_fallback'] = True
            grid_pos = signal.get('position_pct')

            # ML modeli
            self.learner.record_trade(signal, entry_price, profit, grid_pos)

            # Adaptif motor: kazanc, islemin ACILDIGI stratejiye yazilir
            self.adaptive.record_trade(profit, strategy=signal.get('strategy'))
            new_strategy = self.adaptive.maybe_switch()

            if new_strategy:
                log.info("[ADAPTIVE] Yeni parametreler: TP {0}%, SL {1}%, Grid {2}%".format(
                    new_strategy['take_profit'],
                    new_strategy['stop_loss'],
                    new_strategy['grid_range']))
        except Exception as e:
            log.warning("Ogrenme hatasi: {0}".format(e))

    def _print_final_stats(self):
        """Final istatistikleri"""
        stats = self.exchange.get_stats()
        risk = self.risk.get_stats()

        log.info("")
        log.info("=" * 60)
        log.info("🏁 BOT SONUÇLARI")
        log.info("=" * 60)
        log.info(f"💰 Başlangıç: {stats['initial']:.2f} USDT")
        log.info(f"💰 Final: {stats['current']:.2f} USDT")
        log.info(f"📈 Toplam Kâr: {stats['profit']:+.2f} USDT ({stats['profit_pct']:+.2f}%)")
        log.info(f"🔢 Toplam İşlem: {stats['total_trades']}")
        log.info(f"🎯 Win Rate: {risk['win_rate']}")
        log.info(f"📊 Günlük Kâr: {risk['daily_profit']} | Günlük Kayıp: {risk['daily_loss']}")
        log.info("=" * 60)

        state.update(
            stats=stats,
            risk=self.risk.get_status(),
            profit=round(stats['profit'], 2),
            profit_pct=round(stats['profit_pct'], 2)
        )


def main():
    """Ana giriş"""
    parser = argparse.ArgumentParser(
        description='BTC Trading Bot',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Modlar:
  demo  -> Tamamen simule (API'siz, en guvenli)
  paper -> Gercek piyasa verisi + SANAL bakiye (para harcanmaz)
  live  -> GERCEK PARA (dikkatli!)

Ornekler:
  python run_bot.py --mode demo
  python run_bot.py --mode paper --port 5000
  python run_bot.py --mode live --yes
"""
    )
    parser.add_argument('--mode', choices=['demo', 'paper', 'live'], default='demo',
                        help='Calisma modu')
    parser.add_argument('--port', type=int, default=5000, help='Dashboard portu')
    parser.add_argument('--no-dashboard', action='store_true', help='Dashboard kapali')
    parser.add_argument('--yes', action='store_true',
                        help='Canli mod onayi (interaktif onay atlar)')
    parser.add_argument('--check', action='store_true',
                        help='Sadece pre-flight kontrol yap ve cik')
    parser.add_argument('--watch', action='store_true',
                        help='Sadece izleme modu - emir gondermez')
    args = parser.parse_args()

    mode_banner = {
        'demo': 'SIMULASYON - Para riski YOK',
        'paper': 'PAPER TRADING - Gercek fiyat, sanal para',
        'live': 'CANLI - GERCEK PARA KULLANILIR !!!',
    }

    print("""
    ╔══════════════════════════════════════════╗
    ║   🚀 BTC TRADING BOT                     ║
    ╚══════════════════════════════════════════╝
    """)

    # Canli mod onayi
    if args.mode == 'live' and not args.yes:
        print("=" * 60)
        print("  !!! DIKKAT: CANLI MOD !!!")
        print("  Bu mod GERCEK PARA ile calisir.")
        print("=" * 60)
        print("  Oncesinde su kontrolleri yapildigindan emin olun:")
        print("   [1] API anahtarinda PARA CEKME izni YOK")
        print("   [2] .env dosyasinda USE_TESTNET=false")
        print("   [3] Bakiye kontrol edildi")
        print("   [4] Onceki gun PAPER modda test edildi")
        print("")

        answer = input("  Devam edilsin mi? (evet/hayir): ").strip().lower()
        if answer not in ('evet', 'yes', 'e', 'y'):
            print("\n[IPTAL] Bot baslatilmadi.\n")
            return

    # Planli devirde: eski surec tamamen cikana kadar bekle (cift bot olmasin)
    _wait_for_predecessor()

    try:
        bot = TradingBot(mode=args.mode)
    except Exception as e:
        print("\n[HATA] Bot baslatilamadi: {0}\n".format(e))
        return

    # Watch modu - sadece izleme, emir gonderme
    # Oncelik sirasi: --watch bayragi > WATCH_MODE env degiskeni > .env dosyasi
    watch_env = os.getenv('WATCH_MODE', '').strip().lower()
    if watch_env == 'true':
        args.watch = True
    elif watch_env == 'false':
        args.watch = False
    else:
        # .env dosyasini dogrudan oku (dotenv yuklenmemis olabilir)
        try:
            with open('.env', 'r', encoding='utf-8') as fh:
                for line in fh:
                    if line.strip().startswith('WATCH_MODE='):
                        val = line.split('=', 1)[1].strip().strip('"').strip("'").lower()
                        if val == 'true':
                            args.watch = True
                        elif val == 'false':
                            args.watch = False
                        break
        except (IOError, OSError):
            pass

    if args.watch:
        bot.watch_mode = True
        if hasattr(bot.exchange, 'set_watch_mode'):
            bot.exchange.set_watch_mode(True)
        if hasattr(bot.risk, 'watch_mode'):
            bot.risk.watch_mode = True
        if getattr(bot, 'futures', None) is not None:
            bot.futures.set_watch_mode(True)
        log.info("[WATCH] Sadece izleme modu aktif - emir gonderilmeyecek")
        print("\n[WATCH] Sadece izleme modu - emir gonderilmeyecek\n")

    # Pre-flight kontrol
    print("\n[ONKONTROL] Guvenlik kontrolleri yapiliyor...")
    if not bot._preflight_check():
        # ONEMLI: Onkontrol basarisiz olsa bile canli modda botu TAMEN
        # oldurmek yanlisti. Bot, borsada ACIK pozisyonlari kapatmak icin
        # ayakta kalmalidir. Preflight hatasi:
        #   - API anahtari eksik  -> GERCEKTEN durmali
        #   - varlik yetersiz      -> sadece ALIM engellenmeli
        # Onceki davranis: her yeniden baslatmada bot olup borsadaki BTC
        # hic kapanmiyordu (sonsuz dongu).
        fatal = True
        for err in getattr(bot, '_preflight_errors', []):
            if 'anahtar' in err.lower():
                continue
            fatal = False
        if fatal and args.mode == 'live' and not args.watch:
            print("\n[HATA] Onkontrol basarisiz (kritik) - canli mod baslatilmadi.\n")
            return
        if args.mode == 'live' and not args.watch:
            print("\n[UYARI] Onkontrol uyarilari var - bot calismaya devam ediyor "
                  "(yalnizca alim kisitli).\n")
        elif args.watch:
            print("\n[WATCH] Onkontrol uyarilari var ama izleme modunda devam ediliyor.\n")
        else:
            print("\n[UYARI] Onkontrol uyarilari var, devam ediliyor.\n")

    if args.check:
        print("[BILGI] --check bayragi ile cikiliyor.\n")
        return

    if not args.no_dashboard and Config.DASHBOARD_ENABLED:
        # BOT_DASHBOARD=0 -> dashboard ayri surecte (start.sh) baslatilir
        if os.getenv('BOT_DASHBOARD', '1').strip() == '0':
            print("\n[*] Dashboard ayri surecte yonetiliyor (BOT_DASHBOARD=0)\n")
        else:
            start_dashboard(bot, port=args.port)
        log.addHandler(DashboardLogHandler())
        print("\n[*] Dashboard ac: http://127.0.0.1:{args.port}\n")

    print("[*] Mod: {0}\n".format(mode_banner[args.mode]))

    try:
        bot.start()
    except KeyboardInterrupt:
        bot.stop()
        print("\n[SON] Bot kapatildi!")


if __name__ == '__main__':
    main()
