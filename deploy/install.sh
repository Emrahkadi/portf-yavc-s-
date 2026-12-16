#!/bin/bash
# ============================================
# Tek seferlik kurulum + bot baslatma
# Cron tarafindan her 2 dakikada bir CALIMAZ
# ============================================
set -e

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
LOG_DIR="$APP_DIR/logs"
DATA_DIR="$APP_DIR/data"
SETUP_LOG="$LOG_DIR/setup_run.log"

mkdir -p "$LOG_DIR" "$DATA_DIR" "$DATA_DIR/audit"

# Tum cikti log'a yaz (Hostinger cron'da redirection yasak)
exec > "$SETUP_LOG" 2>&1

echo "=============================================="
echo "BTC Trading Bot - Kurulum  $(date '+%Y-%m-%d %H:%M:%S')"
echo "=============================================="

# --- Python ---
PYTHON_BIN=""
for p in python3.11 python3.10 python3.9 python3.8 python3 python; do
    if command -v "$p" >/dev/null 2>&1; then
        VER=$($p --version 2>&1 | awk '{print $2}')
        MAJOR=$(echo $VER | cut -d. -f1)
        MINOR=$(echo $VER | cut -d. -f2)
        if [ "$MAJOR" -eq 3 ] && [ "$MINOR" -ge 8 ]; then
            PYTHON_BIN="$p"
            echo "[1/6] Python: $p ($VER)"
            break
        fi
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    echo "[HATA] Python 3.8+ bulunamadi!"
    exit 1
fi

# --- site.zip ac ---
if [ -f "$APP_DIR/site.zip" ]; then
    echo "[1b/6] site.zip aciliyor..."
    $PYTHON_BIN -c "
import zipfile, os, sys
target = '$APP_DIR'
with zipfile.ZipFile(os.path.join(target, 'site.zip')) as z:
    z.extractall(target)
print('  acildi')
" || { echo "[HATA] site.zip acilamadi"; exit 1; }
    chmod +x "$APP_DIR"/deploy/*.sh 2>/dev/null || true
    chmod +x "$APP_DIR"/*.sh 2>/dev/null || true
else
    echo "[1b/6] site.zip yok - kod zaten yerinde"
fi

# --- Virtual environment ---
echo "[2/6] Virtual environment..."
VENV_DIR="$APP_DIR/venv"
if [ ! -x "$VENV_DIR/bin/python" ]; then
    rm -rf "$VENV_DIR" 2>/dev/null || true
    $PYTHON_BIN -m venv --copies "$VENV_DIR" 2>&1 | tail -3 || true
fi

if [ -x "$VENV_DIR/bin/python" ] && [ -f "$VENV_DIR/bin/pip" ]; then
    PIP="$VENV_DIR/bin/pip"
    PY="$VENV_DIR/bin/python"
    echo "  venv: $VENV_DIR"
else
    rm -rf "$VENV_DIR" 2>/dev/null || true
    PIP="$PYTHON_BIN -m pip"
    PY="$PYTHON_BIN"
    echo "  sistem python kullanilacak"
fi

# --- Bagimliliklar ---
echo "[3/6] Bagimliliklar..."
$PIP install --user --upgrade pip --quiet 2>&1 | tail -2 || true
$PIP install --user -r "$APP_DIR/requirements.txt" --quiet 2>&1 | tail -5 || {
    echo "  Ana kurulum basarisiz, tek tek deneniyor..."
    for pkg in ccxt python-dotenv colorama flask numpy pandas requests; do
        $PIP install --user "$pkg" --quiet 2>&1 | tail -1
    done
}

# --- .env ---
echo "[4/6] Yapilandirma..."
if [ ! -f "$APP_DIR/.env" ]; then
    cp "$APP_DIR/.env.example" "$APP_DIR/.env" 2>/dev/null || true
    echo "  .env.example kopyalandi - API anahtarlari ayarlanmali"
else
    echo "  .env mevcut"
fi

MISSING=""
for key in BINANCE_API_KEY BINANCE_SECRET TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID; do
    VAL=$(grep "^$key=" "$APP_DIR/.env" 2>/dev/null | cut -d= -f2- | tr -d '"' | tr -d "'" | xargs)
    if [ -z "$VAL" ]; then
        MISSING="$MISSING $key"
    fi
done
if [ -n "$MISSING" ]; then
    echo "  UYARI: eksik anahtarlar:$MISSING"
else
    echo "  Tum API anahtarlari mevcut"
fi

# --- Izinler ---
echo "[5/6] Izinler..."
chmod -R 755 "$APP_DIR" 2>/dev/null || true
chmod -R 777 "$DATA_DIR" "$LOG_DIR" 2>/dev/null || true
chmod 600 "$APP_DIR/.env" 2>/dev/null || true

# --- Eski surecleri durdur (port cakismasi onlemi) ---
echo "[6/6] Bot baslatiliyor..."
if command -v pkill >/dev/null 2>&1; then
    pkill -f "run_bot.py" 2>/dev/null || true
    sleep 3
fi

# Watch modu: .env'deki WATCH_MODE degerine gore
WATCH_VALUE=$(grep "^WATCH_MODE=" "$APP_DIR/.env" 2>/dev/null | cut -d= -f2 | tr -d '"' | tr -d "'" | tr -d ' \r' | head -1)
if [ "$WATCH_VALUE" = "false" ]; then
    WATCH_FLAG=""
else
    # .env'de yoksa guvenli tarafta kal (izleme modu)
    WATCH_FLAG="--watch"
    WATCH_VALUE="true"
fi
export WATCH_MODE="$WATCH_VALUE"

echo "  WATCH_MODE=$WATCH_VALUE  bayrak=${WATCH_FLAG:-yok}"
echo "  Mod: ${WATCH_FLAG:-CANLI ISLEM}"
echo "  Log: $LOG_DIR/live_output.txt"

cd "$APP_DIR"
nohup $PY "$APP_DIR/run_bot.py" --mode live --port 5000 --yes $WATCH_FLAG \
    > "$LOG_DIR/live_output.txt" 2>&1 &

BOT_PID=$!
echo $BOT_PID > "$APP_DIR/.bot.pid"
echo "  PID: $BOT_PID"

sleep 15

# --- Saglik kontrolu ---
echo ""
echo "Saglik kontrolu..."
if curl -s --max-time 10 http://127.0.0.1:5000/api/health > /dev/null 2>&1; then
    echo "  Dashboard: http://127.0.0.1:5000"
    curl -s --max-time 10 http://127.0.0.1:5000/api/health | head -c 500
    echo ""
    echo ""
    echo "BASARILI!"
else
    echo "  Bot yanit vermiyor. Son loglar:"
    tail -40 "$LOG_DIR/live_output.txt" 2>/dev/null || echo "  (log yok)"
    exit 1
fi

echo "=============================================="
echo "Kurulum tamamlandi  $(date '+%Y-%m-%d %H:%M:%S')"
echo "=============================================="
