"""
Canlı Dashboard - Tarayıcıda botu izle
Flask ile basit REST API + HTML arayüz
"""
import threading
import json
import logging
import os
import sys
import time
import urllib.request
from datetime import datetime

try:
    from flask import Flask, jsonify, render_template_string, request, Response
    FLASK_AVAILABLE = True
except ImportError:
    FLASK_AVAILABLE = False

try:
    from bot.logger import log
except ImportError:  # pragma: no cover
    log = logging.getLogger('dashboard')


def _default_state_file() -> str:
    """State dosyasinin varsayilan yolu.

    Shared hosting'de PHP dashboard ayni dosyayi okumali; bu yuzden
    bot kodunun bir ust dizinindeki data/ klasoru kullanilir
    (public_html/data/bot_state.json).
    """
    env = os.getenv('BOT_STATE_FILE')
    if env:
        return env
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, 'data', 'bot_state.json')


class DashboardState:
    """Botun paylaştığı global durum"""

    def __init__(self):
        self.data = {
            'running': False,
            'paused': False,
            'mode': 'DEMO',
            'price': 0,
            'balance': 0,
            'initial_balance': 10000,
            'profit': 0,
            'profit_pct': 0,
            'daily_pnl': 0,
            'daily_loss': 0,
            'daily_loss_limit': 25,
            'daily_trades': 0,
            'max_daily_trades': 20,
            'consecutive_losses': 0,
            'max_consecutive_losses': 3,
            'can_trade': True,
            'position': None,
            'positions': [],
            'grid': {'lower': 0, 'upper': 0, 'levels': []},
            'grid_lower': 0,
            'grid_upper': 0,
            'grid_levels': [],
            'risk': {},
            'signal': '',
            'confidence': 0,
            'active_strategy': '',
            'trades': [],
            'logs': [],
            'price_history': [],
            'stats': {},
            'adaptive': {},
            'learning': {},
            'updated_at': datetime.now().isoformat()
        }
        self.lock = threading.Lock()
        self._load_existing()

    def _load_existing(self):
        """
        Var olan state dosyasini yukle (bot yeniden basladiginda).

        ONEMLI: Bot her restart'ta bu sinifi yeniden olusturuyordu ve
        trades/logs/price_history listeleri sifirdan basliyordu. Bu yuzden
        islem gecmisi her restart'ta SILINIYORDU (dashboard "Henuz islem
        yok" gosteriyordu).

        Bu metot, dosyada daha once yazilmis veriyi yukler; yeni veriler
        ustune yazilir.
        """
        try:
            path = os.getenv('BOT_STATE_FILE') or _default_state_file()
            if not path or not os.path.isfile(path):
                return
            with open(path, 'r', encoding='utf-8') as f:
                saved = json.load(f)
            if not isinstance(saved, dict):
                return
            with self.lock:
                for k, v in saved.items():
                    # Listeleri MUTLAK koru (yoksa eski veri kaybolur)
                    if isinstance(v, list) and isinstance(self.data.get(k), list):
                        self.data[k] = v
                    else:
                        self.data[k] = v
        except (IOError, OSError, ValueError, TypeError):
            pass

    def update(self, **kwargs):
        """Durumu güncelle"""
        with self.lock:
            self.data.update(kwargs)
            self.data['updated_at'] = datetime.now().isoformat()
            self._write_file()

    def _write_file(self):
        """State'i dosyaya yaz (ayri dashboard sureci okusun)"""
        try:
            path = os.getenv('BOT_STATE_FILE') or _default_state_file()
            tmp = path + '.tmp'
            d = os.path.dirname(path)
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(self.data, f, ensure_ascii=False, default=str)
            os.replace(tmp, path)
        except (IOError, OSError, TypeError, ValueError):
            pass

    def add_trade(self, trade):
        """İşlem ekle"""
        trade = dict(trade)
        trade.setdefault('ts', int(time.time() * 1000))
        with self.lock:
            self.data['trades'].insert(0, trade)
            self.data['trades'] = self.data['trades'][:50]
            self._write_file()

    def add_log(self, message, level='INFO'):
        """Log ekle"""
        with self.lock:
            self.data['logs'].insert(0, {
                'time': datetime.now().strftime('%H:%M:%S'),
                'level': level,
                'message': message
            })
            self.data['logs'] = self.data['logs'][:100]
            # ONEMLI: Loglar sadece bellekte kalirsa PHP dashboard
            # (dosyadan okur) loglari GOREMEZ. Bot crash'inde de kaybolur.
            # Burada dosyaya yaziyoruz.
            self._write_file()

    def add_price(self, price):
        """Fiyat gecmisi ekle"""
        with self.lock:
            self.data['price_history'].append({
                'time': datetime.now().strftime('%H:%M:%S'),
                'price': round(price, 2)
            })
            self.data['price_history'] = self.data['price_history'][-120:]
            self._write_file()

    def get(self):
        """Durumu al - once dosyadan oku (ayri dashboard sureci icin)"""
        path = os.getenv('BOT_STATE_FILE') or _default_state_file()
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            with self.lock:
                self.data.update(data)
                return json.loads(json.dumps(self.data))
        except (IOError, OSError, ValueError):
            with self.lock:
                return json.loads(json.dumps(self.data))


class DashboardLogHandler(logging.Handler):
    """Python loglarini dashboard'a aktarir"""

    def emit(self, record):
        try:
            msg = record.getMessage()
            # ANSI renk kodlarini temizle
            import re
            msg = re.sub(r'\x1b\[[0-9;]*m', '', msg)
            state.add_log(msg, record.levelname)
        except Exception:
            pass


# Global state
state = DashboardState()


def control_request_allowed(req):
    """
    /api/control/* icin yetki kontrolu.

    KRITIK: Bu uc nokta onceden kimlik dogrulamasiz ve 0.0.0.0 uzerinde
    aciktı: agdaki herkes ya da kullanicinin ziyaret ettigi herhangi bir
    site (basit cross-site POST) botu durdurabilir / acil durdurma
    tetikleyebilirdi.
      - Farkli Origin'den gelen istekler reddedilir (CSRF).
      - DASHBOARD_CONTROL_TOKEN tanimliysa X-Bot-Token (veya
        X-CSRF-Token) basligi bu degerle eslesmeli.
      - Token yoksa sadece localhost'tan gelen istekler kabul edilir.
    """
    import hmac
    from urllib.parse import urlparse
    origin = req.headers.get('Origin') or ''
    if origin:
        if urlparse(origin).netloc != req.host:
            return False
    token = os.environ.get('DASHBOARD_CONTROL_TOKEN', '')
    if token:
        given = req.headers.get('X-Bot-Token') or req.headers.get('X-CSRF-Token') or ''
        return hmac.compare_digest(given, token)
    return (req.remote_addr or '') in ('127.0.0.1', '::1', 'localhost')


def create_app(bot_ref=None):
    """Flask uygulaması oluştur"""
    if not FLASK_AVAILABLE:
        print("[HATA] Flask kurulu degil. 'pip install flask' komutunu calistirin.")
        return None

    app = Flask(__name__, static_folder='static', static_url_path='/static')

    @app.route('/')
    def index():
        """Ana sayfa - dashboard"""
        return render_template_string(HTML_TEMPLATE)

    @app.route('/api/status')
    def api_status():
        """Durum API"""
        return jsonify(state.get())

    @app.route('/api/trades')
    def api_trades():
        """İşlem geçmişi"""
        return jsonify(state.get()['trades'])

    @app.route('/api/logs')
    def api_logs():
        """Loglar"""
        return jsonify(state.get()['logs'])

    @app.route('/api/health')
    def api_health():
        """Health check - bot sagligi (Docker/K8s/monitor icin)"""
        from datetime import datetime as _dt
        d = state.get()
        risk = d.get('risk') or {}
        now = _dt.now()

        started = d.get('started_at')
        uptime_sec = 0
        if started:
            try:
                if isinstance(started, str):
                    started = _dt.fromisoformat(started)
                uptime_sec = int((now - started).total_seconds())
            except Exception:
                uptime_sec = 0

        # Saglik kontrolleri
        checks = {
            'bot_running': bool(d.get('running')),
            'api_reachable': True,
            'no_circuit_open': not risk.get('circuit_open', False),
            'no_drawdown_pause': not risk.get('drawdown_paused', False),
            'exchange_connected': d.get('price', 0) > 0,
            'fresh_data': True,
        }

        last_update = d.get('price_time')
        if last_update:
            try:
                if isinstance(last_update, str):
                    last_update = _dt.fromisoformat(last_update)
                age = (now - last_update).total_seconds()
                checks['fresh_data'] = age < 300  # 5 dakikadan eski degil
            except Exception:
                pass

        healthy = all(checks.values())

        return jsonify({
            'status': 'healthy' if healthy else 'degraded',
            'timestamp': now.isoformat(),
            'uptime_seconds': uptime_sec,
            'checks': checks,
            'price': d.get('price'),
            'balance': d.get('balance'),
            'profit': d.get('profit'),
            'trades': d.get('total_trades'),
            'mode': d.get('mode'),
            'watch_mode': d.get('watch_mode', False),
            'current_drawdown': risk.get('current_drawdown', 0),
            'circuit_open': risk.get('circuit_open', False)
        }), (200 if healthy else 503)

    @app.route('/api/audit')
    def api_audit():
        """Audit trail - karar gecmisi"""
        if bot_ref and hasattr(bot_ref, 'audit'):
            return jsonify(bot_ref.audit.read_today(limit=100))
        return jsonify([])

    @app.route('/metrics')
    def metrics_endpoint():
        """Prometheus metrikleri"""
        if bot_ref and hasattr(bot_ref, 'prom'):
            try:
                bot_ref.prom.update_from_state(state.get())
                body = bot_ref.prom.render()
                return Response(body, mimetype='text/plain; version=0.0.4')
            except Exception as e:
                return Response('# metrics error: {0}\n'.format(e),
                                mimetype='text/plain; version=0.0.4')
        return Response('# bot yok\n', mimetype='text/plain; version=0.0.4')

    @app.route('/api/control/<action>', methods=['POST'])
    def api_control(action):
        """Bot kontrol (baslat/durdur/acil durdurma)"""
        if not control_request_allowed(request):
            return jsonify({'error': 'yetkisiz'}), 403
        if bot_ref:
            if action == 'start':
                bot_ref.running = True
                bot_ref.paused = False
                state.update(running=True, paused=False)
            elif action == 'stop':
                bot_ref.running = False
                bot_ref.paused = False
                state.update(running=False, paused=False)
            elif action == 'pause':
                bot_ref.paused = True
                state.update(paused=True)
            elif action == 'resume':
                bot_ref.paused = False
                state.update(paused=False)
            elif action == 'emergency':
                # ACIL DURDURMA - tum emirleri iptal et
                if hasattr(bot_ref, 'emergency_stop'):
                    bot_ref.emergency_stop()
                else:
                    bot_ref.running = False
                    bot_ref.paused = True
                state.update(running=False, paused=True)
        return jsonify({'status': action, 'ok': True})

    return app


def start_dashboard(bot_ref=None, port=5000):
    """Dashboard'u ayrı SUREC olarak baslat

    Shared hosting'de thread'ler olur (bot calisirken dashboard olur).
    Bu yuzden dashboard_server.py ayri process olarak calistirilir.
    State paylasimi /tmp/bot_state.json dosyasi ile yapilir.
    """
    if not FLASK_AVAILABLE:
        print("[UYARI] Flask yok - dashboard devre disi")
        return None

    import subprocess
    import sys as _sys

    host = os.getenv('DASHBOARD_HOST', '127.0.0.1')
    state_file = _default_state_file()

    # dashboard_server.py yolunu bul (repo kokunden)
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = os.path.join(base_dir, 'dashboard_server.py')
    if not os.path.isfile(script):
        script = os.path.join(os.getcwd(), 'dashboard_server.py')
    if not os.path.isfile(script):
        # Geri dus: thread modu
        log.warning("[DASHBOARD] dashboard_server.py bulunamadi - thread modu")
        return _start_dashboard_thread(bot_ref, port, host)

    # Eski dashboard sureclerini oldur (sadece Linux'ta /proc vardir)
    if sys.platform != 'win32':
        try:
            for pid_dir in os.listdir('/proc'):
                if not pid_dir.isdigit():
                    continue
                try:
                    with open('/proc/{0}/cmdline'.format(pid_dir), 'rb') as f:
                        cmd = f.read().decode('utf-8', errors='ignore')
                    if 'dashboard_server.py' in cmd:
                        os.kill(int(pid_dir), 9)
                except (IOError, OSError, ValueError):
                    pass
        except (FileNotFoundError, OSError):
            pass

    # Yeni dashboard surecini baslat
    env = os.environ.copy()
    env['DASHBOARD_PORT'] = str(port)
    env['DASHBOARD_HOST'] = host
    env['BOT_STATE_FILE'] = state_file

    log_dir = os.path.join(os.getcwd(), 'logs')
    try:
        os.makedirs(log_dir, exist_ok=True)
    except OSError:
        log_dir = '/tmp'
    log_file = os.path.join(log_dir, 'dashboard.log')

    try:
        logf = open(log_file, 'a')
        proc = subprocess.Popen(
            [_sys.executable, script],
            env=env,
            stdout=logf,
            stderr=logf,
            start_new_session=True,
        )
        logf.close()
    except (IOError, OSError) as e:
        log.error("[DASHBOARD] Surec baslatilamadi: %s", e)
        return _start_dashboard_thread(bot_ref, port, host)

    # Port dosyasina yaz
    try:
        with open('.port', 'w') as fh:
            fh.write(str(port))
    except (IOError, OSError):
        pass

    # Ayağa kalkmasini bekle
    for _ in range(60):
        time.sleep(0.25)
        try:
            urllib.request.urlopen(
                'http://127.0.0.1:{0}/api/health'.format(port), timeout=1)
            break
        except Exception:
            continue

    print("[*] Dashboard: http://127.0.0.1:{0} (PID {1})".format(port, proc.pid))
    return None  # app baska surecte


def _start_dashboard_thread(bot_ref, port, host):
    """Yedek: dashboard'u thread icinde baslat"""
    app = create_app(bot_ref)

    def run():
        try:
            app.run(host=host, port=port, debug=False, use_reloader=False,
                    threaded=True)
        except OSError as e:
            log.error("[DASHBOARD] Baslatilamadi: %s", e)

    thread = threading.Thread(target=run, daemon=True, name='dashboard')
    thread.start()
    time.sleep(1)
    print("[*] Dashboard: http://127.0.0.1:{0}".format(port))
    return app


HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>BTC Trading Bot - Dashboard</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.0/chart.umd.min.js"></script>
<script src="/static/app.js"></script>
<style>
    * { margin: 0; padding: 0; box-sizing: border-box; }
    body {
        font-family: 'Segoe UI', system-ui, sans-serif;
        background: #0d1117; color: #e6edf3; padding: 20px;
    }
    .header {
        display: flex; justify-content: space-between; align-items: center;
        margin-bottom: 20px; flex-wrap: wrap; gap: 10px;
    }
    h1 { font-size: 22px; }
    .badge {
        padding: 5px 12px; border-radius: 20px; font-size: 12px; font-weight: bold;
        background: #238636; color: white;
    }
    .badge.stopped { background: #6e7681; }
    .mode { background: #1f6feb; }
    .grid { display: grid; gap: 15px; }
    .cards { grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); margin-bottom: 15px; }
    .cols { grid-template-columns: 2fr 1fr; }
    @media (max-width: 900px) { .cols { grid-template-columns: 1fr; } }
    .card {
        background: #161b22; border: 1px solid #30363d; border-radius: 10px; padding: 15px;
    }
    .card h3 {
        font-size: 11px; text-transform: uppercase; color: #8b949e;
        margin-bottom: 8px; letter-spacing: 0.5px;
    }
    .value { font-size: 24px; font-weight: bold; }
    .profit { color: #3fb950; }
    .loss { color: #f85149; }
    .muted { color: #8b949e; font-size: 12px; }
    canvas { max-height: 300px; }
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    th, td { padding: 7px 10px; text-align: left; border-bottom: 1px solid #21262d; }
    th { color: #8b949e; font-size: 11px; text-transform: uppercase; }
    .scroll { max-height: 320px; overflow-y: auto; }
    .log-item {
        display: flex; gap: 10px; padding: 5px 8px; border-left: 2px solid #30363d;
        font-size: 12px; font-family: 'Consolas', monospace;
    }
    .log-ERROR { border-color: #f85149; }
    .log-WARNING { border-color: #d29922; }
    .log-info { border-color: #3fb950; }
    .log-time { color: #6e7681; }
    .btn {
        padding: 8px 16px; border: none; border-radius: 6px; cursor: pointer;
        font-size: 13px; font-weight: bold; color: white; margin-left: 5px;
    }
    .btn-start { background: #238636; }
    .btn-stop { background: #da3633; }
    .btn-pause { background: #9e6a03; }
    .btn-emergency { background: #6e2b8b; }
    .learn-row { display: flex; justify-content: space-between; font-size: 12px; margin-bottom: 6px; }
    .learn-badge { padding: 2px 8px; border-radius: 10px; font-size: 11px; background: #1f6feb; color: white; }
    .learn-badge.active { background: #238636; }
    .learn-badge.dim { background: #21262d; color: #8b949e; }
    .conf-bar { height: 5px; background: #21262d; border-radius: 3px; overflow: hidden; margin: 4px 0 10px; }
    .conf-bar div { height: 100%; background: #3fb950; }
    .conf-bar.warn div { background: #d29922; }
    .conf-bar.danger div { background: #f85149; }
    .toast {
        position: fixed; top: 20px; right: 20px; padding: 12px 20px;
        border-radius: 6px; color: white; font-weight: bold; z-index: 9999;
        opacity: 0; transform: translateX(100px); transition: all 0.3s;
        box-shadow: 0 4px 12px rgba(0,0,0,0.3);
    }
    .toast.show { opacity: 1; transform: translateX(0); }
    .toast-success { background: #238636; }
    .toast-error { background: #da3633; }
    .toast-info { background: #1f6feb; }

    .mode-paper { background: #9e6a03; }
    .mode-live { background: #da3633; }
    .signal-buy { color: #3fb950; }
    .signal-sell { color: #f85149; }
    .signal-hold { color: #8b949e; }
    .progress { height: 6px; background: #21262d; border-radius: 3px; overflow: hidden; margin-top: 6px; }
    .progress div { height: 100%; background: #3fb950; }
    .progress.warn div { background: #d29922; }
    .progress.danger div { background: #f85149; }
</style>
</head>
<body>
<div class="header">
    <h1>BTC Trading Bot <span class="badge mode" id="mode">DEMO</span> <span class="badge" id="watchBadge" style="display:none">👁 İZLEME MODU</span></h1>
    <div>
        <span class="badge" id="status">Başlatılıyor...</span>
        <button class="btn btn-start" onclick="control('start')">▶ Başlat</button>
        <button class="btn btn-pause" onclick="control('pause')">⏸ Duraklat</button>
        <button class="btn btn-stop" onclick="control('stop')">⏹ Durdur</button>
        <button class="btn btn-emergency" onclick="emergency()">🚨 ACİL DURDUR</button>
    </div>
</div>

<div class="grid cards">
    <div class="card">
        <h3>Fiyat</h3>
        <div class="value" id="price">-</div>
        <div class="muted" id="priceTime">-</div>
    </div>
    <div class="card">
        <h3>Bakiye</h3>
        <div class="value" id="balance">-</div>
        <div class="muted" id="balanceSub">-</div>
    </div>
    <div class="card">
        <h3>Kâr / Zarar</h3>
        <div class="value" id="profit">-</div>
        <div class="muted" id="profitPct">-</div>
    </div>
    <div class="card">
        <h3>Win Rate</h3>
        <div class="value" id="winrate">-</div>
        <div class="muted" id="tradesCount">0 işlem</div>
    </div>
    <div class="card">
        <h3>Sinyal</h3>
        <div class="value" id="signal">-</div>
        <div class="muted" id="signalReason">-</div>
    </div>
    <div class="card">
        <h3>Pozisyon</h3>
        <div class="value" id="position">-</div>
        <div class="muted" id="positionDetail">-</div>
    </div>
</div>

<div class="grid cols">
    <div class="grid">
        <div class="card">
            <h3>Fiyat Grafiği</h3>
            <canvas id="priceChart"></canvas>
        </div>
        <div class="card">
            <h3>İşlem Geçmişi</h3>
            <div class="scroll">
                <table>
                    <thead><tr><th>Zaman</th><th>Yön</th><th>Fiyat</th><th>Sonuç</th><th>Kâr</th></tr></thead>
                    <tbody id="tradesBody"><tr><td colspan="5" class="muted">Henüz işlem yok</td></tr></tbody>
                </table>
            </div>
        </div>
    </div>

    <div class="grid">
        <div class="card">
            <h3>Risk Yönetimi</h3>
            <div id="riskBox" class="muted">Yükleniyor...</div>
        </div>
        <div class="card">
            <h3>Grid Ayarları</h3>
            <div id="gridBox" class="muted">Yükleniyor...</div>
        </div>
        <div class="card">
            <h3>Öğrenme Durumu</h3>
            <div id="learningBox" class="muted">Yükleniyor...</div>
        </div>
        <div class="card">
            <h3>Performans Metrikleri</h3>
            <div id="metricsBox" class="muted">Yükleniyor...</div>
        </div>
        <div class="card">
            <h3>Order Book &amp; Trailing</h3>
            <div id="obBox" class="muted">Yükleniyor...</div>
        </div>
        <div class="card">
            <h3>Kelly &amp; FIFO</h3>
            <div id="kellyBox" class="muted">Yükleniyor...</div>
        </div>
        <div class="card">
            <h3>Risk Koruması</h3>
            <div id="guardBox" class="muted">Yükleniyor...</div>
        </div>
        <div class="card">
            <h3>Teknik Göstergeler</h3>
            <div id="indBox" class="muted">Yükleniyor...</div>
        </div>
        <div class="card">
            <h3>Futures &amp; Funding</h3>
            <div id="futBox" class="muted">Yükleniyor...</div>
        </div>
        <div class="card">
            <h3>AI Piyasa Analizi</h3>
            <div id="llmBox" class="muted">Yükleniyor...</div>
        </div>
        <div class="card">
            <h3>Canlı Log</h3>
            <div class="scroll" id="logBox"></div>
        </div>
    </div>
</div>


</body>
</html>
"""
