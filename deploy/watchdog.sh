#!/bin/bash
# ============================================
# Bot Watchdog - bot calismiyorsa yeniden baslatir
# Cron ile her 5 dakikada bir calisir
# ============================================
APP_DIR="${BOT_APP_DIR:-/home/u795517233/btcbot}"
LOG_DIR="$APP_DIR/logs"
PID_FILE="$APP_DIR/.bot.pid"
WATCH_LOG="$LOG_DIR/watchdog.log"
PUBLIC_LOGS="/home/u795517233/domains/emrahkadi.com/public_html/logs"

mkdir -p "$LOG_DIR"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" >> "$WATCH_LOG"
}

# Bot zaten calisiyor mu? (pgrep yoksa ps ile)
RUNNING=$(ps -eo args 2>/dev/null | grep -c "[r]un_bot.py")
if [ "$RUNNING" -gt 0 ]; then
    log("Bot calisiyor ($RUNNING instance) - bir sey yapmaya gerek yok")
    exit 0
fi

# Port 5000 baska bir surec tarafindan mi kullaniliyor?
if command -v ss >/dev/null 2>&1; then
    PORT_USER=$(ss -lptn 'sport = :5000' 2>/dev/null | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2)
    if [ -n "$PORT_USER" ]; then
        log("UYARI: Port 5000 PID $PORT_USER tarafindan kullaniliyor ama run_bot.py degil")
    fi
fi

log("Bot calismiyor - yeniden baslatiliyor...")

cd "$APP_DIR" || exit 1

# Python yolu (sistem python - shared hosting'de vensurepip sorunlu)
PY=""
for p in python3.11 python3.10 python3.9 python3.8 python3 python; do
    if command -v "$p" >/dev/null 2>&1; then
        PY="$p"
        break
    fi
done
if [ -z "$PY" ]; then
    log("HATA: Python bulunamadi")
    exit 1
fi

# User site-packages yolu
USER_SITE=$($PY -c "import site; print(site.getusersitepackages())" 2>/dev/null)
if [ -n "$USER_SITE" ] && [ -d "$USER_SITE" ]; then
    export PYTHONPATH="$USER_SITE:$PYTHONPATH"
fi

# Watch modu belirle
WATCH_VALUE=$(grep "^WATCH_MODE=" "$APP_DIR/.env" 2>/dev/null | cut -d= -f2 | tr -d '"' | tr -d "'" | tr -d ' \r' | head -1)
if [ "$WATCH_VALUE" = "false" ]; then
    WATCH_FLAG=""
else
    WATCH_FLAG="--watch"
    WATCH_VALUE="true"
fi
export WATCH_MODE="$WATCH_VALUE"

nohup $PY "$APP_DIR/run_bot.py" --mode live --port 5000 --yes $WATCH_FLAG \
    > "$LOG_DIR/live_output.txt" 2>&1 &

NEW_PID=$!
echo $NEW_PID > "$PID_FILE"
log("Yeni PID: $NEW_PID")

sleep 10

if [ "$(ps -eo args 2>/dev/null | grep -c "[r]un_bot.py")" -gt 0 ]; then
    log("Bot basarili ile yeniden baslatildi")
else
    log("HATA: Bot baslatilamadi!")
    tail -20 "$LOG_DIR/live_output.txt" >> "$WATCH_LOG" 2>/dev/null
fi

# Logu public_html'e kopyala (API ile okunabilir olsun)
mkdir -p "$PUBLIC_LOGS" 2>/dev/null || true
cp "$WATCH_LOG" "$PUBLIC_LOGS/watchdog.log" 2>/dev/null || true
cp "$LOG_DIR/live_output.txt" "$PUBLIC_LOGS/live_output.txt" 2>/dev/null || true

# Proxy de calismiyorsa yeniden baslat
PROXY_PID_FILE="$APP_DIR/.proxy.pid"
PROXY_RUNNING=0
if [ -f "$PROXY_PID_FILE" ]; then
    PPID_VALUE=$(cat "$PROXY_PID_FILE" 2>/dev/null)
    if [ -n "$PPID_VALUE" ] && kill -0 "$PPID_VALUE" 2>/dev/null; then
        PROXY_RUNNING=1
    fi
fi
if [ "$PROXY_RUNNING" = "0" ]; then
    log("Proxy calismiyor - yeniden baslatiliyor")
    PORT=$(cat "$APP_DIR/.bot.port" 2>/dev/null || echo 5000)
    cd /home/u795517233/domains/emrahkadi.com/public_html 2>/dev/null || true
    nohup $PY proxy.py --port 8080 --target "$PORT" \
        > "$LOG_DIR/proxy.log" 2>&1 &
    echo $! > "$PROXY_PID_FILE"
    log("Proxy PID: $!")
fi
