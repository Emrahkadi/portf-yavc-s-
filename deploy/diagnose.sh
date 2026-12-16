#!/bin/bash
# ============================================
# Bot Teşhis - tek komutla her şeyi kontrol et
# Cron ile calistirilir, cikti API'den okunur
# ============================================
APP_DIR="/home/u795517233/btcbot"
PUBLIC_DIR="/home/u795517233/domains/emrahkadi.com/public_html"

echo "========== TEHIS $(date '+%H:%M:%S') =========="

echo ""
echo "--- 1) SURECLER ---"
for pid_dir in /proc/[0-9]*; do
    PID="${pid_dir#/proc/}"
    CMD=$(tr '\0' ' ' < "$pid_dir/cmdline" 2>/dev/null)
    case "$CMD" in
        *run_bot.py*|*dashboard_server.py*|*proxy.py*)
            echo "  PID $PID: $CMD" ;;
    esac
done

echo ""
echo "--- 2) PORTLAR (/proc/net/tcp) ---"
for f in /proc/net/tcp /proc/net/tcp6; do
    [ -f "$f" ] || continue
    while read -r line; do
        set -- $line
        [ "$2" = "local_address" ] && continue
        [ -z "$2" ] && continue
        port_hex=$(echo "$2" | cut -d: -f2)
        state=$(echo "$4" | cut -d: -f2)
        port_dec=$((16#$port_hex))
        case "$port_dec" in
            5000|5001|5002|5050|8080|8081) echo "  port $port_dec state=$state" ;;
        esac
    done < "$f"
done

echo ""
echo "--- 3) STATE DOSYASI ---"
if [ -f /tmp/bot_state.json ]; then
    echo "  VAR, boyut: $(stat -c%s /tmp/bot_state.json 2>/dev/null)"
    head -c 300 /tmp/bot_state.json
    echo ""
else
    echo "  YOK (/tmp/bot_state.json)"
fi

echo ""
echo "--- 4) PYTHON urllib 127.0.0.1:5001 ---"
python3 -c "
import urllib.request, sys
try:
    r = urllib.request.urlopen('http://127.0.0.1:5001/api/health', timeout=10)
    print('  OK HTTP', r.status, r.read().decode()[:200])
except Exception as e:
    print('  HATA:', type(e).__name__, e)
" 2>&1

echo ""
echo "--- 5) PYTHON urllib 127.0.0.1:8080 (proxy) ---"
python3 -c "
import urllib.request, sys
try:
    r = urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=10)
    print('  OK HTTP', r.status, r.read().decode()[:200])
except Exception as e:
    print('  HATA:', type(e).__name__, e)
" 2>&1

echo ""
echo "--- 6) curl var mi ---"
command -v curl >/dev/null 2>&1 && echo "  curl: VAR" || echo "  curl: YOK"

echo ""
echo "--- 7) PHP allow_url_fopen ---"
cat > /tmp/t.php <<'PHPEOF'
<?php
echo "  allow_url_fopen: " . (ini_get('allow_url_fopen') ? 'ON' : 'OFF') . "\n";
echo "  disable_functions: " . ini_get('disable_functions') . "\n";
$r = @file_get_contents('http://127.0.0.1:5001/api/health');
echo "  file_get_contents: " . ($r === false ? 'FAIL' : 'OK ' . substr($r,0,120)) . "\n";
PHPEOF
php /tmp/t.php 2>&1 | head -20

echo ""
echo "--- 8) PUBLIC URL ---"
python3 -c "
import urllib.request, sys
for u in ['http://emrahkadi.com/','http://emrahkadi.com/api/health']:
    try:
        r = urllib.request.urlopen(u, timeout=15)
        print('  ', u, '->', r.status, r.read()[:150])
    except Exception as e:
        print('  ', u, '-> HATA', type(e).__name__, e)
" 2>&1

echo ""
echo "--- 9) DASHBOARD LOG (son) ---"
tail -12 "$PUBLIC_DIR/logs/dashboard.log" 2>/dev/null || echo "  yok"

echo ""
echo "--- 10) PHP ERROR LOG ---"
tail -12 "$PUBLIC_DIR/error_log" 2>/dev/null || echo "  yok"

echo ""
echo "========== BITIS =========="
