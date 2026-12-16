#!/bin/bash
# ============================================
# Bot Watchdog - bot calismiyorsa yeniden baslatir
# Cron ile her 5 dakikada bir calisir
# ============================================
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="$APP_DIR/logs"
PID_FILE="$APP_DIR/.bot.pid"
WATCH_LOG="$LOG_DIR/watchdog.log"

mkdir -p "$LOG_DIR"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" >> "$WATCH_LOG"
}

# Bot zaten calisiyor mu?
if pgrep -f "run_bot.py" > /dev/null 2>&1; then
    log("Bot calisiyor - bir sey yapmaya gerek yok")
    exit 0
fi

log("Bot calismiyor - yeniden baslatiliyor...")

cd "$APP_DIR" || exit 1

# Python yolu
PY=""
if [ -f "$APP_DIR/venv/bin/python" ]; then
    PY="$APP_DIR/venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
    PY="python3"
else
    PY="python"
fi

# Watch modu belirle
WATCH_FLAG="--watch"
if grep -q "^WATCH_MODE=false" "$APP_DIR/.env" 2>/dev/null; then
    WATCH_FLAG=""
fi

nohup $PY "$APP_DIR/run_bot.py" --mode live --port 5000 --yes $WATCH_FLAG \
    > "$LOG_DIR/live_output.txt" 2>&1 &

NEW_PID=$!
echo $NEW_PID > "$PID_FILE"
log("Yeni PID: $NEW_PID")

sleep 10

if pgrep -f "run_bot.py" > /dev/null 2>&1; then
    log("Bot basarili ile yeniden baslatildi")
else
    log("HATA: Bot baslatilamadi!")
    tail -20 "$LOG_DIR/live_output.txt" >> "$WATCH_LOG" 2>/dev/null
fi
