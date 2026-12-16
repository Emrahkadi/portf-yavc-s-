#!/bin/bash
# Sunucu teşhisi: Flask neden dinlenmiyor / PHP neden 502 aliyor?
P=/home/u795517233/domains/emrahkadi.com/public_html
LOG="$P/logs/diag.log"
export PUBLIC_DIR="$P"
exec >> "$LOG" 2>&1

echo ""
echo "===================== DIAG $(date '+%F %T') ====================="
echo "--- kim / saat ---"
id 2>&1; hostname 2>&1; date 2>&1
echo "--- python surumu ---"
python3.9 -V 2>&1
echo "--- flask surumu ---"
python3.9 -c "import flask,werkzeug;print('flask',flask.__version__,'werkzeug',werkzeug.__version__)" 2>&1
echo "--- bot/dashboard surecleri ---"
for d in /proc/[0-9]*; do
  c=$(tr '\0' ' ' < "$d/cmdline" 2>/dev/null)
  case "$c" in
    *run_bot.py*|*dashboard_server.py*|*proxy.py*) echo "${d#/proc/}: $c" ;;
  esac
done
echo "--- LISTEN portlari ---"
python3.9 - <<'PY'
for f in ('/proc/net/tcp', '/proc/net/tcp6'):
    print('##', f)
    try:
        for line in open(f).readlines()[1:]:
            p = line.split()
            if p[3] == '0A':
                print('   LISTEN', int(p[1].split(':')[1], 16))
    except Exception as e:
        print('   ERR', e)
PY
echo "--- bind + connect testi (ayni surecte) ---"
python3.9 - <<'PY'
import socket, threading, time
for port in (5000, 5001, 5500, 8080):
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(('0.0.0.0', port)); s.listen(5)
        res = []
        def cl():
            c = socket.socket(); c.settimeout(3)
            try:
                c.connect(('127.0.0.1', port)); res.append('OK')
            except Exception as e:
                res.append('FAIL ' + type(e).__name__)
            finally:
                c.close()
        t = threading.Thread(target=cl); t.start(); t.join()
        print(port, 'BIND ok, connect ->', res[0] if res else 'timeout')
    except Exception as e:
        print(port, 'BIND FAIL', type(e).__name__, e)
    finally:
        s.close()
PY
echo "--- http.server arka plan (5500) ---"
python3.9 - <<'PY'
import subprocess, sys, time, urllib.request, os
env = dict(os.environ)
p = subprocess.Popen([sys.executable, '-m', 'http.server', '5500', '--bind', '0.0.0.0'],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
time.sleep(4)
try:
    r = urllib.request.urlopen('http://127.0.0.1:5500/', timeout=8)
    print('http.server OK', r.status)
except Exception as e:
    print('http.server FAIL', type(e).__name__, e)
p.kill()
PY
echo "--- .port ---"; cat "$P/.port" 2>/dev/null; echo
echo "--- php -> port testi ---"
php -r '
$dir = getenv("PUBLIC_DIR");
$p = trim((string)@file_get_contents($dir . "/.port"));
echo "port=[$p]\n";
$c = @file_get_contents("http://127.0.0.1:$p/api/health");
$e = error_get_last();
echo "fetch=", ($c === false ? "FALSE" : "OK"), " err=", ($e["message"] ?? "none"), "\n";
if ($c !== false) { echo substr($c, 0, 200), "\n"; }
' 2>&1 | head -20
echo "--- php ini ---"
php -r 'echo "php=", PHP_VERSION, " allow_url_fopen=", var_export(ini_get("allow_url_fopen"), true),
  " disable_functions=", ini_get("disable_functions"), "\n";' 2>&1
echo "--- firewall ---"
iptables -L -n 2>&1 | head -12
echo "--- ulimit ---"
ulimit -a 2>&1
echo "--- /tmp erisimi (php) ---"
php -r 'echo @file_get_contents("/tmp/bot_state.json") ? "state OK" : "state YOK", "\n";'
echo "--- public_html listesi ---"
ls -1 "$P" 2>/dev/null | head -60
echo "--- app listesi ---"
ls -1 "$P/app" 2>/dev/null | head -40
echo "--- GERCEK dashboard_server.py testi ---"
cd "$P/app" 2>/dev/null || true
DASHBOARD_PORT=5099 BOT_STATE_FILE=/tmp/bot_state.json DASHBOARD_HOST=127.0.0.1 \
  nohup python3.9 "$P/app/dashboard_server.py" > /tmp/dash_test.log 2>&1 &
DPID=$!
echo "test dashboard pid=$DPID"
sleep 8
echo "-- dash_test.log --"
cat /tmp/dash_test.log 2>/dev/null | head -20
echo "-- LISTEN 5099? --"
python3.9 - <<'PY'
for f in ('/proc/net/tcp', '/proc/net/tcp6'):
    try:
        for line in open(f).readlines()[1:]:
            p = line.split()
            if p[3] == '0A' and int(p[1].split(':')[1], 16) == 5099:
                print('   5099 LISTEN', f)
    except Exception as e:
        print('   ERR', e)
PY
echo "-- 127.0.0.1:5099 fetch --"
python3.9 - <<'PY'
import urllib.request
try:
    r = urllib.request.urlopen('http://127.0.0.1:5099/api/health', timeout=8)
    print('OK', r.status, r.read()[:200])
except Exception as e:
    print('FAIL', type(e).__name__, e)
PY
echo "-- surec hâlâ yasiyor mu --"
if [ -d "/proc/$DPID" ]; then echo "PID $DPID AYAKTA"; else echo "PID $DPID OLDU"; fi
echo "-- 0.0.0.0 ile dene --"
DASHBOARD_PORT=5098 BOT_STATE_FILE=/tmp/bot_state.json DASHBOARD_HOST=0.0.0.0 \
  nohup python3.9 "$P/app/dashboard_server.py" > /tmp/dash_test2.log 2>&1 &
DPID2=$!
sleep 8
cat /tmp/dash_test2.log 2>/dev/null | head -15
python3.9 - <<'PY'
import urllib.request
try:
    r = urllib.request.urlopen('http://127.0.0.1:5098/api/health', timeout=8)
    print('0.0.0.0 testi OK', r.status, r.read()[:200])
except Exception as e:
    print('0.0.0.0 testi FAIL', type(e).__name__, e)
PY
if [ -d "/proc/$DPID2" ]; then echo "PID $DPID2 AYAKTA"; else echo "PID $DPID2 OLDU"; fi
echo "===== DIAG BITTI ====="