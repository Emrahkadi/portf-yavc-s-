#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BTC Trading Bot - Dashboard (ayrı süreç)

Bot sürecinden bağımsız çalışır. State, bot sürecinin yazdığı
/tmp/bot_state.json dosyasından okunur.

Shared hosting'de thread'ler öldüğü için dashboard ayrı process olarak
başlatılır. Böylece bot çökse bile dashboard ayakta kalır.

Çalıştırma:
    DASHBOARD_PORT=5000 BOT_STATE_FILE=/tmp/bot_state.json python3 dashboard_server.py
"""
import json
import os
import sys
import time
import urllib.request

# --- Yapılandırma ---
STATE_FILE = os.environ.get('BOT_STATE_FILE', '/tmp/bot_state.json')
PORT = int(os.environ.get('DASHBOARD_PORT', '5000'))
# Varsayilan SADECE localhost. Disariya acmak icin DASHBOARD_HOST=0.0.0.0
# ve DASHBOARD_CONTROL_TOKEN birlikte ayarlanmali.
HOST = os.environ.get('DASHBOARD_HOST', '127.0.0.1')
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Frontend dosyalari public_html/assets/ altinda (web erisimi acik)
ASSETS_DIR = os.path.join(os.path.dirname(BASE_DIR), 'assets')
TEMPLATE = os.path.join(ASSETS_DIR, 'index.html')

try:
    from flask import Flask, jsonify, render_template_string, request, Response
except ImportError:
    print('[HATA] Flask yuklu degil. pip install flask')
    sys.exit(1)

app = Flask(__name__, static_folder=None)

# --- State okuma ---
_last_state = {}


def load_state():
    """Bot state'ini dosyadan oku"""
    global _last_state
    try:
        with open(STATE_FILE, 'r', encoding='utf-8') as f:
            _last_state = json.load(f)
    except (IOError, OSError, ValueError):
        pass
    return _last_state


def read_template():
    try:
        with open(TEMPLATE, 'r', encoding='utf-8') as f:
            return f.read()
    except (IOError, OSError):
        return ('<!DOCTYPE html><html><head><meta charset="utf-8">'
                '<title>BTC Trading Bot</title></head><body '
                'style="font-family:sans-serif;background:#0d1117;color:#c9d1d9;'
                'padding:40px"><h1>BTC Trading Bot</h1>'
                '<p>Dashboard yukleniyor...</p></body></html>')


# --- Rotalar ---
@app.route('/')
def index():
    return Response(read_template(), mimetype='text/html')


@app.route('/static/app.js')
def app_js():
    path = os.path.join(ASSETS_DIR, 'app.js')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return Response(f.read(), mimetype='application/javascript')
    except (IOError, OSError):
        return Response('/* app.js bulunamadi */',
                        mimetype='application/javascript')


@app.route('/api/health')
def health():
    s = load_state()
    running = bool(s.get('running'))
    return jsonify({
        'status': 'healthy' if running else 'starting',
        'mode': s.get('mode', 'unknown'),
        'watch_mode': s.get('watch_mode', True),
        'price': s.get('price', 0),
        'balance': s.get('balance', 0),
        'profit': s.get('profit', 0),
        'updated_at': s.get('updated_at'),
        'uptime': s.get('uptime', 0),
    })


@app.route('/api/state')
def api_state():
    return jsonify(load_state())


@app.route('/api/metrics')
def api_metrics():
    return jsonify(load_state().get('metrics', {}))


@app.route('/api/audit')
def api_audit():
    return jsonify(load_state().get('audit', []))


@app.route('/api/risk')
def api_risk():
    return jsonify(load_state().get('risk', {}))


@app.route('/api/positions')
def api_positions():
    return jsonify(load_state().get('positions', []))


@app.route('/api/trades')
def api_trades():
    return jsonify(load_state().get('trades', []))


@app.route('/api/logs')
def api_logs():
    return jsonify(load_state().get('logs', []))


@app.route('/metrics')
def prometheus():
    """Prometheus metrik formatı"""
    s = load_state()
    lines = []

    def num(key, default=0):
        v = s.get(key, default)
        try:
            return float(v)
        except (TypeError, ValueError):
            return default

    lines.append('# HELP bot_price_usdt Current BTC price in USDT')
    lines.append('# TYPE bot_price_usdt gauge')
    lines.append('bot_price_usdt {0}'.format(num('price')))

    lines.append('# HELP bot_balance_usdt Account balance in USDT')
    lines.append('# TYPE bot_balance_usdt gauge')
    lines.append('bot_balance_usdt {0}'.format(num('balance')))

    lines.append('# HELP bot_profit_usdt Total profit in USDT')
    lines.append('# TYPE bot_profit_usdt gauge')
    lines.append('bot_profit_usdt {0}'.format(num('profit')))

    lines.append('# HELP bot_running Bot running status')
    lines.append('# TYPE bot_running gauge')
    lines.append('bot_running {0}'.format(1 if s.get('running') else 0))

    lines.append('# HELP bot_watch_mode Watch mode active')
    lines.append('# TYPE bot_watch_mode gauge')
    lines.append('bot_watch_mode {0}'.format(1 if s.get('watch_mode') else 0))

    # Ek metrikler
    metrics = s.get('metrics', {})
    if isinstance(metrics, dict):
        for k, v in metrics.items():
            if isinstance(v, (int, float)):
                lines.append('bot_{0} {1}'.format(k, v))

    return Response('\n'.join(lines) + '\n', mimetype='text/plain')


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


@app.route('/api/control/<action>', methods=['POST'])
def control(action):
    """Kontrol komutlari (pause/resume)"""
    if not control_request_allowed(request):
        return jsonify({'error': 'yetkisiz'}), 403
    cmd_file = os.environ.get('BOT_CMD_FILE', '/tmp/bot_cmd.json')
    if action not in ('pause', 'resume', 'stop'):
        return jsonify({'error': 'gecersiz komut'}), 400
    try:
        with open(cmd_file, 'w', encoding='utf-8') as f:
            json.dump({'action': action, 'ts': time.time()}, f)
    except (IOError, OSError) as e:
        return jsonify({'error': str(e)}), 500
    return jsonify({'status': action, 'ok': True})


if __name__ == '__main__':
    print('[DASHBOARD] {0}:{1} baslatiliyor...'.format(HOST, PORT))
    print('[DASHBOARD] State dosyasi: {0}'.format(STATE_FILE))
    try:
        app.run(host=HOST, port=PORT, debug=False, use_reloader=False,
                threaded=True)
    except OSError as e:
        print('[HATA] Port {0} kullanilamiyor: {1}'.format(PORT, e))
        sys.exit(1)
    except Exception as e:
        print('[HATA] Beklenmeyen: {0}'.format(e))
        sys.exit(1)
