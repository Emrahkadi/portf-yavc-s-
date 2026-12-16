#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BTC Trading Bot - Reverse Proxy (PHP alternatifi)

PHP'de allow_url_fopen kapaliysa veya mod_proxy yoksa calisir.
Public HTTP -> Flask dashboard (127.0.0.1:PORT)

Kullanim:
    python3 proxy.py --port 8080 --target 5000
"""
import argparse
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TARGET_PORT = 5000

ALLOWED_PREFIXES = ('/', '/api', '/metrics')
BLOCKED_PREFIXES = ('/data', '/logs', '/venv', '/__pycache__',
                    '/bot', '/tools', '/deploy')


class ProxyHandler(BaseHTTPRequestHandler):
    server_version = 'BotProxy/1.0'
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        sys.stderr.write('[proxy] %s - %s\n' % (
            self.address_string(), fmt % args))

    def _is_allowed(self):
        path = self.path.split('?')[0]
        for b in BLOCKED_PREFIXES:
            if path.startswith(b):
                return False
        for a in ALLOWED_PREFIXES:
            if path == a or path.startswith(a + '/') or path.startswith(a + '?'):
                return True
        return False

    def _proxy(self):
        if not self._is_allowed():
            self.send_error(404, 'Not Found')
            return

        url = 'http://127.0.0.1:{0}{1}'.format(TARGET_PORT, self.path)

        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length) if length else None

        req = urllib.request.Request(url, data=body, method=self.command)
        for h in ('Content-Type', 'Accept', 'User-Agent'):
            v = self.headers.get(h)
            if v:
                req.add_header(h, v)

        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = resp.read()
                self.send_response(resp.status)
                ct = resp.headers.get('Content-Type')
                if ct:
                    self.send_header('Content-Type', ct)
                self.send_header('Content-Length', str(len(data)))
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('X-Frame-Options', 'SAMEORIGIN')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(data)
        except urllib.error.HTTPError as e:
            data = e.read()
            self.send_response(e.code)
            self.send_header('Content-Type', e.headers.get(
                'Content-Type', 'application/json'))
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except Exception as e:
            msg = ('<!DOCTYPE html><html><head><meta charset="utf-8">'
                   '<title>Bot Baslatiliyor</title></head><body '
                   'style="font-family:sans-serif;text-align:center;'
                   'padding:60px;background:#0d1117;color:#c9d1d9">'
                   '<h1>BTC Trading Bot</h1><p>Bot baslatiliyor, '
                   'birkac saniye sonra yenileyin.</p>'
                   '<p style="font-size:12px;color:#6e7681">%s</p>'
                   '</body></html>' % str(e)[:200])
            data = msg.encode('utf-8')
            self.send_response(502)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    do_GET = _proxy
    do_POST = _proxy
    do_HEAD = _proxy
    do_OPTIONS = _proxy


def main():
    global TARGET_PORT

    p = argparse.ArgumentParser()
    p.add_argument('--port', type=int, default=8080, help='Proxy portu')
    p.add_argument('--target', type=int, default=0, help='Flask portu')
    args = p.parse_args()

    # .port dosyasindan hedef portu oku
    port_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.port')
    if args.target:
        TARGET_PORT = args.target
    elif os.path.isfile(port_file):
        try:
            TARGET_PORT = int(open(port_file).read().strip())
        except (IOError, ValueError):
            pass
    else:
        # /btcbot/.bot.port
        alt = '/home/u795517233/btcbot/.bot.port'
        if os.path.isfile(alt):
            try:
                TARGET_PORT = int(open(alt).read().strip())
            except (IOError, ValueError):
                pass

    srv = ThreadingHTTPServer(('0.0.0.0', args.port), ProxyHandler)
    print('[proxy] {0} -> 127.0.0.1:{1}'.format(args.port, TARGET_PORT))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
