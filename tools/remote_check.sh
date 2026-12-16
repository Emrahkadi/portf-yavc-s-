#!/bin/bash
P=/home/u795517233/domains/emrahkadi.com/public_html
echo "=== PORT FILE ==="
cat "$P/.port" 2>/dev/null || echo "yok"
echo "=== LISTENING PORTS ==="
awk 'NR>1 {split($2,a,":"); print strtonum("0x" a[2]), $4}' /proc/net/tcp 2>/dev/null | sort -n | uniq
echo "=== TCP6 ==="
awk 'NR>1 {split($2,a,":"); print strtonum("0x" a[2]), $4}' /proc/net/tcp6 2>/dev/null | sort -n | uniq
echo "=== PROCESSES ==="
for p in /proc/[0-9]*; do
  c=$(tr '\0' ' ' < "$p/cmdline" 2>/dev/null)
  case "$c" in
    *run_bot.py*|*dashboard_server.py*|*proxy.py*) echo "PID ${p#/proc/}: $c" ;;
  esac
done
echo "=== CURL TEST ==="
PORT=$(cat "$P/.port" 2>/dev/null)
echo "port=$PORT"
python3.9 -c "
import urllib.request
try:
    r=urllib.request.urlopen('http://127.0.0.1:$PORT/api/health',timeout=8)
    print('OK',r.status,r.read()[:300])
except Exception as e:
    print('FAIL',type(e).__name__,e)
" 2>&1
echo "=== DASHBOARD LOG TAIL ==="
tail -20 "$P/logs/dashboard.log" 2>/dev/null
echo "=== FILE LIST ==="
ls -la "$P" 2>/dev/null | head -30
