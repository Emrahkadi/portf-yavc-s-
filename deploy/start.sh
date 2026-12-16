#!/bin/bash
# ============================================
# BTC Trading Bot - Tek Komut Baslatma
#
# GitHub'dan kodu cek, kur, baslat.
# Cron ile her 5 dakikada bir calisir (watchdog).
#
# Kullanim:  bash start.sh
# ============================================

APP_DIR="${BOT_APP_DIR:-/home/u795517233/btcbot}"
REPO_URL="${BOT_REPO_URL:-https://github.com/Emrahkadi/portf-yavc-s-.git}"
BRANCH="${BOT_BRANCH:-main}"
PUBLIC_DIR="/home/u795517233/domains/emrahkadi.com/public_html"
LOG_DIR="$APP_DIR/logs"
DATA_DIR="$APP_DIR/data"
LOG="$PUBLIC_DIR/logs/start.log"

# Log dizini public_html'de (her zaman yazilabilir)
mkdir -p "$PUBLIC_DIR/logs" 2>/dev/null || true
mkdir -p "$LOG_DIR" "$DATA_DIR" "$DATA_DIR/audit" 2>/dev/null || true

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" >> "$LOG" 2>/dev/null || true
}

log "=== Baslatma kontrolu ==="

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

# --- Bot zaten calisiyor mu? (/proc ile tara) ---
RUNNING=0
RUNNING_PIDS=""
for pid_dir in /proc/[0-9]*; do
    PID="${pid_dir#/proc/}"
    CMD=$(tr '\0' '\n' < "$pid_dir/cmdline" 2>/dev/null | tr '\n' ' ')
    # Gercek python + run_bot.py
    case "$CMD" in
        *python*run_bot.py*)
            RUNNING=$((RUNNING + 1))
            RUNNING_PIDS="$RUNNING_PIDS $PID"
            ;;
    esac
done

if [ "$RUNNING" -gt 0 ]; then
    # Bot calisiyor ama dashboard sagligi kontrol edilsin
    BOT_PORT=$(cat "$PUBLIC_DIR/.port" 2>/dev/null || echo 5000)
    HEALTH_OK=$($PY -c "
import urllib.request, sys
try:
    urllib.request.urlopen('http://127.0.0.1:$BOT_PORT/api/health', timeout=5).read()
    sys.exit(0)
except Exception:
    sys.exit(1)
" 2>/dev/null; echo $?)
    if [ "$HEALTH_OK" = "0" ]; then
        log "Bot saglikli (port $BOT_PORT) - degisiklik yok, cikis"
        exit 0
    fi
    log "Bot calisiyor ama dashboard YANIT VERMIYOR (PID:$RUNNING_PIDS) - yeniden baslatilacak"
    for pid in $RUNNING_PIDS; do
        kill "$pid" 2>/dev/null || true
    done
    sleep 3
    for pid in $RUNNING_PIDS; do
        kill -9 "$pid" 2>/dev/null || true
    done
    sleep 5
fi

# Tum python sureclerini oldur (run_bot.py + dashboard.server + proxy.py)
# Flask thread'i ayri PID'de olabilir
for pid_dir in /proc/[0-9]*; do
    PID="${pid_dir#/proc/}"
    CMD=$(tr '\0' '\n' < "$pid_dir/cmdline" 2>/dev/null | tr '\n' ' ')
    case "$CMD" in
        *run_bot.py*|*dashboard.server*|*proxy.py*)
            kill -9 "$PID" 2>/dev/null || true
            ;;
    esac
done
sleep 5

# Portu tutan surecleri bul ve oldur (5000-5090, 8080-8090)
for port in 5000 5001 5002 5003 5004 5005 5010 5020 5030 5040 5050 5060 5070 5080 5090 8080 8081 8082 8090; do
    hexp=$(printf '%04X' "$port")
    # /proc/net/tcp'den bu portu dinleyen PID'leri bul
    for pid_dir in /proc/[0-9]*; do
        PID="${pid_dir#/proc/}"
        # PID'nin fd'leri arasinda bu socket var mi?
        for fd in "$pid_dir"/fd/*; do
            if [ -L "$fd" ]; then
                target=$(readlink "$fd" 2>/dev/null)
                case "$target" in
                    socket:*)
                        # Inode numarasini al
                        inode="${target#socket:[}"
                        inode="${inode%]}"
                        # /proc/net/tcp'de bu inode'u ara
                        if grep -q ":$hexp .* $inode " /proc/net/tcp 2>/dev/null; then
                            kill -9 "$PID" 2>/dev/null || true
                        fi
                        ;;
                esac
            fi
        done
    done
done
sleep 3

log "Bot calismiyor - kurulum basliyor"

# --- 1) Repo yoksa klonla ---
if [ ! -d "$APP_DIR/.git" ]; then
    log "Repo klonlaniyor: $REPO_URL"
    rm -rf "$APP_DIR" 2>/dev/null || true
    mkdir -p "$APP_DIR" 2>/dev/null || true
    cd "$APP_DIR" || exit 1
    git clone --depth 1 --branch "$BRANCH" "$REPO_URL" . >> "$LOG" 2>&1 || {
        log "HATA: git clone basarisiz"
        exit 1
    }
    log "Repo klonlandi"
fi

# --- 2) Kodu guncelle ---
cd "$APP_DIR" || exit 1
git fetch origin "$BRANCH" --quiet >> "$LOG" 2>&1
BEFORE=$(git rev-parse HEAD 2>/dev/null)
git reset --hard "origin/$BRANCH" >> "$LOG" 2>&1
AFTER=$(git rev-parse HEAD 2>/dev/null)
log "Kod: ${BEFORE:0:8} -> ${AFTER:0:8}"

# --- 3) .env yonetimi ---
# public_html/.env deploy sirasinda yuklenir (gizli anahtarlar)
# GitHub'da .env yok (gitignore), o yuzden public_html'den kopyalanir
if [ -f "$PUBLIC_DIR/.env" ]; then
    cp "$PUBLIC_DIR/.env" "$APP_DIR/.env" 2>/dev/null || true
    chmod 600 "$APP_DIR/.env" 2>/dev/null || true
    log ".env public_html'den kopyalandi"
elif [ -f "$APP_DIR/.env" ]; then
    log ".env mevcut (korundu)"
elif [ -f "$APP_DIR/.env.example" ]; then
    cp "$APP_DIR/.env.example" "$APP_DIR/.env"
    chmod 600 "$APP_DIR/.env" 2>/dev/null || true
    log "UYARI: .env.example kullanildi - API anahtarlari eksik!"
fi

# --- 4) Bagimliliklar (eksikse kur) ---
if ! $PY -c "import ccxt, flask, numpy, pandas, dotenv" 2>/dev/null; then
    log "Bagimliliklar kuruluyor..."
    $PY -m pip install --user -r "$APP_DIR/requirements.txt" >> "$LOG" 2>&1
fi

# --- 5) Bos port bul ---
# /proc/net/tcp + /proc/net/tcp6 hex port kontrolu
port_busy() {
    local hexp
    hexp=$(printf '%04X' "$1")
    # LISTEN durumu 0A
    if grep -qi ":$hexp .* 0A " /proc/net/tcp 2>/dev/null; then
        return 0
    fi
    if grep -qi ":$hexp .* 0A " /proc/net/tcp6 2>/dev/null; then
        return 0
    fi
    if command -v ss >/dev/null 2>&1; then
        ss -ltn 2>/dev/null | grep -q ":$1[[:space:]]"
        return $?
    fi
    return 1
}

PORT=""
# 5000'i atla (eski Flask thread'leri TIME_WAIT'te tutar)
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
echo "$PORT" > "$APP_DIR/.bot.port" 2>/dev/null || true

# --- 6) Botu baslat ---
WATCH_VALUE=$(grep "^WATCH_MODE=" "$APP_DIR/.env" 2>/dev/null | cut -d= -f2 | tr -d '"' | tr -d "'" | tr -d ' \r' | head -1)
if [ "$WATCH_VALUE" = "false" ]; then
    WATCH_FLAG=""
else
    WATCH_FLAG="--watch"
    WATCH_VALUE="true"
fi
export WATCH_MODE="$WATCH_VALUE"

cd "$APP_DIR"
# BOT_DASHBOARD=0 -> dashboard ayri surecte start.sh tarafindan baslatilir
export BOT_STATE_FILE="/tmp/bot_state.json"
export BOT_DASHBOARD=0
nohup $PY "$APP_DIR/run_bot.py" --mode live --port "$PORT" --yes $WATCH_FLAG \
    > "$PUBLIC_DIR/logs/live_output.txt" 2>&1 &
BOT_PID=$!
echo $BOT_PID > "$APP_DIR/.bot.pid" 2>/dev/null || true
echo $BOT_PID > "$PUBLIC_DIR/logs/bot.pid" 2>/dev/null || true
log "Bot PID: $BOT_PID (watch=$WATCH_VALUE)"

# --- 6b) Dashboard (ayri surec) ---
sleep 8
if [ -f "$APP_DIR/dashboard_server.py" ]; then
    # Eski dashboard sureclerini oldur
    for pid_dir in /proc/[0-9]*; do
        PID="${pid_dir#/proc/}"
        CMD=$(tr '\0' '\n' < "$pid_dir/cmdline" 2>/dev/null | tr '\n' ' ')
        case "$CMD" in
            *dashboard_server.py*) kill -9 "$PID" 2>/dev/null || true ;;
        esac
    done
    sleep 1
    cd "$APP_DIR"
    DASHBOARD_PORT="$PORT" BOT_STATE_FILE="/tmp/bot_state.json" \
        DASHBOARD_HOST="0.0.0.0" \
        nohup $PY "$APP_DIR/dashboard_server.py" \
        > "$PUBLIC_DIR/logs/dashboard.log" 2>&1 &
    DASH_PID=$!
    echo $DASH_PID > "$PUBLIC_DIR/logs/dashboard.pid" 2>/dev/null || true
    log "Dashboard PID: $DASH_PID (port $PORT)"
    sleep 4
fi

sleep 12

# --- 7) Proxy ---
PROXY_PORT=""
for p in 8080 8081 8082 8090; do
    if ! port_busy "$p"; then
        PROXY_PORT="$p"
        break
    fi
done
if [ -n "$PROXY_PORT" ] && [ -f "$PUBLIC_DIR/proxy.py" ]; then
    cd "$PUBLIC_DIR"
    nohup $PY "$PUBLIC_DIR/proxy.py" --port "$PROXY_PORT" --target "$PORT" \
        > "$PUBLIC_DIR/logs/proxy.log" 2>&1 &
    echo $! > "$APP_DIR/.proxy.pid" 2>/dev/null || true
    echo $! > "$PUBLIC_DIR/logs/proxy.pid" 2>/dev/null || true
    echo "$PROXY_PORT" > "$PUBLIC_DIR/.proxyport" 2>/dev/null || true
    log "Proxy PID: $! (port $PROXY_PORT -> $PORT)"
fi

# --- 8) Saglik kontrolu ---
HEALTH="http://127.0.0.1:$PORT/api/health"
if $PY -c "
import urllib.request, sys
try:
    urllib.request.urlopen('$HEALTH', timeout=10).read()
    sys.exit(0)
except Exception:
    sys.exit(1)
" 2>/dev/null; then
    log "SAGLIK OK - dashboard http://127.0.0.1:$PORT"
else
    log "HATA: Bot yanit vermiyor"
    tail -20 "$PUBLIC_DIR/logs/live_output.txt" >> "$LOG" 2>/dev/null || true
    exit 1
fi
