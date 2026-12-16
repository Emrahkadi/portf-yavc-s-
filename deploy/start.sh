#!/bin/bash
# ============================================
# BTC Trading Bot - Tek komut kurulum
#
# GitHub'dan kodu cek -> bagimliliklari kur -> botu baslat
# Cron ile her 5 dakikada bir calisir (bot sagligi + otomatik yeniden baslatma)
#
# Kullanim: bash start.sh
# ============================================

APP_DIR="${BOT_APP_DIR:-/home/u795517233/btcbot}"
REPO_URL="${BOT_REPO_URL:-https://github.com/Emrahkadi/portf-yavc-s-.git}"
BRANCH="${BOT_BRANCH:-main}"
PUBLIC_DIR="/home/u795517233/domains/emrahkadi.com/public_html"
LOG="$PUBLIC_DIR/logs/start.log"

mkdir -p "$PUBLIC_DIR/logs" 2>/dev/null || true

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" >> "$LOG" 2>/dev/null || true
}

log "=== Kontrol ==="

# Bot kodu public_html/app icinde (Git dagitimi ile gelir)
if [ -f "$PUBLIC_DIR/app/run_bot.py" ]; then
    CODE_DIR="$PUBLIC_DIR/app"
    log "Kod dizini: $CODE_DIR"
else
    log "HATA: $CODE_DIR/run_bot.py bulunamadi - Git dagitimi yapilmali"
    exit 1
fi

# --- Python ---
PY=""
for p in python3.11 python3.10 python3.9 python3.8 python3 python; do
    if command -v "$p" >/dev/null 2>&1; then
        PY="$p"
        break
    fi
done
if [ -z "$PY" ]; then
    log "HATA: Python bulunamadi"
    exit 1
fi

USER_SITE=$($PY -c "import site; print(site.getusersitepackages())" 2>/dev/null)
if [ -n "$USER_SITE" ] && [ -d "$USER_SITE" ]; then
    export PYTHONPATH="$USER_SITE:$PYTHONPATH"
fi

# --- Bot calisiyor mu? ---
BOT_RUNNING=0
for pid_dir in /proc/[0-9]*; do
    CMD=$(tr '\0' '\n' < "$pid_dir/cmdline" 2>/dev/null | tr '\n' ' ')
    case "$CMD" in
        *python*run_bot.py*) BOT_RUNNING=1 ;;
    esac
done

if [ "$BOT_RUNNING" = "1" ]; then
    # Dashboard sagligi kontrol et
    CUR_PORT=$(cat "$PUBLIC_DIR/.port" 2>/dev/null || echo 5001)
    if $PY -c "
import urllib.request, sys
try:
    urllib.request.urlopen('http://127.0.0.1:$CUR_PORT/api/health', timeout=8).read()
    sys.exit(0)
except Exception:
    sys.exit(1)
" 2>/dev/null; then
        log "Bot saglikli (port $CUR_PORT) - cikis"
        exit 0
    fi
    log "Bot var ama dashboard sagliksiz - temizleniyor"
    # Tum bot/proxy/dashboard sureclerini oldur
    for pid_dir in /proc/[0-9]*; do
        PID="${pid_dir#/proc/}"
        CMD=$(tr '\0' '\n' < "$pid_dir/cmdline" 2>/dev/null | tr '\n' ' ')
        case "$CMD" in
            *run_bot.py*|*dashboard_server.py*|*proxy.py*)
                kill -9 "$PID" 2>/dev/null || true
                ;;
        esac
    done
    sleep 5
fi

log "Bot baslatiliyor"

# --- .env ---
if [ -f "$PUBLIC_DIR/.env" ]; then
    cp "$PUBLIC_DIR/.env" "$CODE_DIR/.env" 2>/dev/null || true
    chmod 600 "$CODE_DIR/.env" 2>/dev/null || true
    log ".env kopyalandi"
elif [ -f "$CODE_DIR/.env.example" ]; then
    cp "$CODE_DIR/.env.example" "$CODE_DIR/.env"
    log "UYARI: .env.example kullanildi - API anahtarlari eksik"
fi

# --- Bagimliliklar ---
if ! $PY -c "import ccxt, flask, numpy, pandas, dotenv, requests" 2>/dev/null; then
    log "Bagimliliklar kuruluyor..."
    $PY -m pip install --user -r "$CODE_DIR/requirements.txt" >> "$LOG" 2>&1
fi

# --- Bos port bul ---
port_busy() {
    local hexp=$(printf '%04X' "$1")
    grep -qi ":$hexp .* 0A " /proc/net/tcp 2>/dev/null && return 0
    grep -qi ":$hexp .* 0A " /proc/net/tcp6 2>/dev/null && return 0
    return 1
}

PORT=""
for p in 5001 5002 5003 5004 5005 5010 5020 5030 5040 5050 5060 5070 5080 5090; do
    if ! port_busy "$p"; then
        PORT="$p"
        break
    fi
done
if [ -z "$PORT" ]; then
    log "HATA: Bos port yok"
    exit 1
fi
log "Port: $PORT"
echo "$PORT" > "$PUBLIC_DIR/.port" 2>/dev/null || true

# --- Watch modu ---
WATCH_VALUE=$(grep "^WATCH_MODE=" "$CODE_DIR/.env" 2>/dev/null | cut -d= -f2 | tr -d '"' | tr -d "'" | tr -d ' \r' | head -1)
if [ "$WATCH_VALUE" = "false" ]; then
    WATCH_FLAG=""
else
    WATCH_FLAG="--watch"
    WATCH_VALUE="true"
fi
export WATCH_MODE="$WATCH_VALUE"
export BOT_STATE_FILE="/tmp/bot_state.json"
export BOT_DASHBOARD=0

# --- Botu baslat ---
cd "$CODE_DIR"
nohup $PY "$CODE_DIR/run_bot.py" --mode live --port "$PORT" --yes $WATCH_FLAG \
    > "$PUBLIC_DIR/logs/live_output.txt" 2>&1 &
BOT_PID=$!
echo $BOT_PID > "$PUBLIC_DIR/logs/bot.pid" 2>/dev/null || true
log "Bot PID: $BOT_PID (watch=$WATCH_VALUE)"

# --- Dashboard (ayri surec) ---
sleep 10
if [ -f "$CODE_DIR/dashboard_server.py" ]; then
    cd "$CODE_DIR"
    DASHBOARD_PORT="$PORT" BOT_STATE_FILE="/tmp/bot_state.json" \
        DASHBOARD_HOST="0.0.0.0" \
        nohup $PY "$CODE_DIR/dashboard_server.py" \
        > "$PUBLIC_DIR/logs/dashboard.log" 2>&1 &
    echo $! > "$PUBLIC_DIR/logs/dashboard.pid" 2>/dev/null || true
    log "Dashboard PID: $! (port $PORT)"
fi

# --- Saglik kontrolu ---
sleep 12
HEALTH_OUT=$($PY -c "
import urllib.request, sys
try:
    r = urllib.request.urlopen('http://127.0.0.1:$PORT/api/health', timeout=15)
    print('HTTP', r.status, r.read().decode()[:200])
    sys.exit(0)
except Exception as e:
    print('HATA:', type(e).__name__, e)
    sys.exit(1)
" 2>&1)
log "Saglik: $HEALTH_OUT"

if echo "$HEALTH_OUT" | grep -q "HTTP"; then
    log "BASARILI - http://emrahkadi.com"
else
    log "HATA: dashboard yanit vermiyor"
    tail -10 "$PUBLIC_DIR/logs/dashboard.log" >> "$LOG" 2>/dev/null || true
    exit 1
fi
