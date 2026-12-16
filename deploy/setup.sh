#!/bin/bash
# ============================================
# BTC Trading Bot - Sunucu Kurulum Scripti
# Hostinger Shared Hosting (CloudLinux) icin
# ============================================
set -e

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$APP_DIR/venv"
LOG_DIR="$APP_DIR/logs"
DATA_DIR="$APP_DIR/data"

echo "=============================================="
echo "BTC Trading Bot - Kurulum"
echo "Dizin: $APP_DIR"
echo "=============================================="

mkdir -p "$LOG_DIR" "$DATA_DIR" "$DATA_DIR/audit"

# --- Python versiyonu ---
echo ""
echo "[1/6] Python kontrolu..."
PYTHON_BIN=""
for p in python3.11 python3.10 python3.9 python3.8 python3 python; do
    if command -v "$p" >/dev/null 2>&1; then
        VER=$($p --version 2>&1 | awk '{print $2}')
        MAJOR=$(echo $VER | cut -d. -f1)
        MINOR=$(echo $VER | cut -d. -f2)
        if [ "$MAJOR" -eq 3 ] && [ "$MINOR" -ge 8 ]; then
            PYTHON_BIN="$p"
            echo "  Bulundu: $p ($VER)"
            break
        fi
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    echo "  HATA: Python 3.8+ bulunamadi!"
    exit 1
fi

# --- Arsiv ac (site.zip GitHub'dan yuklenen kod) ---
if [ -f "$APP_DIR/site.zip" ]; then
    echo ""
    echo "[1b/6] site.zip aciliyor..."
    $PYTHON_BIN -c "
import zipfile, os, sys
target = '$APP_DIR'
try:
    with zipfile.ZipFile(os.path.join(target, 'site.zip')) as z:
        z.extractall(target)
    print('  acildi')
except Exception as e:
    print('  HATA:', e)
    sys.exit(1)
"
    chmod +x "$APP_DIR"/deploy/*.sh 2>/dev/null || true
    chmod +x "$APP_DIR"/setup.sh 2>/dev/null || true
else
    echo "  site.zip yok - kod zaten yerinde"
fi

# --- Virtual environment ---
echo ""
echo "[2/6] Virtual environment..."
if [ ! -d "$VENV_DIR" ]; then
    $PYTHON_BIN -m venv "$VENV_DIR" 2>&1 | tail -3 || {
        echo "  venv olusturulamadi, sistem python kullanilacak"
        VENV_DIR=""
    }
fi

if [ -n "$VENV_DIR" ] && [ -f "$VENV_DIR/bin/pip" ]; then
    PIP="$VENV_DIR/bin/pip"
    PY="$VENV_DIR/bin/python"
    echo "  venv: $VENV_DIR"
else
    PIP="$PYTHON_BIN -m pip"
    PY="$PYTHON_BIN"
    echo "  sistem python kullanilacak"
fi

# --- Bagimliliklar ---
echo ""
echo "[3/6] Bagimliliklar kuruluyor..."
$PIP install --upgrade pip --quiet 2>&1 | tail -2 || true
$PIP install -r "$APP_DIR/requirements.txt" --quiet 2>&1 | tail -5 || {
    echo "  Ana kurulum basarisiz, tek tek deneniyor..."
    for pkg in ccxt python-dotenv colorama flask numpy pandas requests; do
        $PIP install "$pkg" --quiet 2>&1 | tail -1
    done
}

# --- .env kontrolu ---
echo ""
echo "[4/6] Yapilandirma..."
if [ ! -f "$APP_DIR/.env" ]; then
    if [ -f "$APP_DIR/.env.example" ]; then
        cp "$APP_DIR/.env.example" "$APP_DIR/.env"
        echo "  .env.example -> .env kopyalandi"
    fi
    echo "  DIKKAT: .env icinde API anahtarlari ayarlanmali!"
else
    echo "  .env mevcut"
fi

# .env'de gerekli ayarlar var mi kontrol et
MISSING=""
for key in BINANCE_API_KEY BINANCE_SECRET TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID; do
    VAL=$(grep "^$key=" "$APP_DIR/.env" 2>/dev/null | cut -d= -f2- | tr -d '"' | tr -d "'" | xargs)
    if [ -z "$VAL" ]; then
        MISSING="$MISSING $key"
    fi
done
if [ -n "$MISSING" ]; then
    echo "  UYARI: .env icinde eksik anahtarlar:$MISSING"
    echo "  Bot yine baslayacak ama borsa baglantisi calismaz."
else
    echo "  Tum API anahtarlari mevcut"
fi

# --- Dizin izinleri ---
echo ""
echo "[5/6] Izinler..."
chmod -R 755 "$APP_DIR" 2>/dev/null || true
chmod -R 777 "$DATA_DIR" "$LOG_DIR" 2>/dev/null || true
chmod 600 "$APP_DIR/.env" 2>/dev/null || true
chmod +x "$APP_DIR"/*.sh 2>/dev/null || true

# --- Bot baslat ---
echo ""
echo "[6/6] Bot baslatiliyor..."
cd "$APP_DIR"

# Eski surecleri durdur
if command -v pkill >/dev/null 2>&1; then
    pkill -f "run_bot.py" 2>/dev/null || true
    sleep 2
fi

# Mod: .env'den TEK_SECIM
# WATCH_MODE varsa onu kullan, yoksa izleme modunda basla (guvenli)
if grep -q "^WATCH_MODE=true" "$APP_DIR/.env" 2>/dev/null; then
    WATCH_FLAG="--watch"
elif grep -q "^WATCH_MODE=false" "$APP_DIR/.env" 2>/dev/null; then
    WATCH_FLAG=""
else
    WATCH_FLAG="--watch"
fi

echo "  Mod: ${WATCH_FLAG:-CANLI ISLEM}"
echo "  Log: $LOG_DIR/live_output.txt"

nohup $PY "$APP_DIR/run_bot.py" --mode live --port 5000 --yes $WATCH_FLAG \
    > "$LOG_DIR/live_output.txt" 2>&1 &

BOT_PID=$!
echo $BOT_PID > "$APP_DIR/.bot.pid"
echo "  PID: $BOT_PID"

sleep 12

# --- Saglik kontrolu ---
echo ""
echo "Saglik kontrolu..."
if curl -s --max-time 10 http://127.0.0.1:5000/api/health > /dev/null 2>&1; then
    echo "  Dashboard: http://127.0.0.1:5000"
    echo "  Health   : http://127.0.0.1:5000/api/health"
    curl -s --max-time 10 http://127.0.0.1:5000/api/health | head -c 400
    echo ""
    echo ""
    echo "  BASARILI!"
else
    echo "  Bot yanit vermiyor. Loglar:"
    tail -30 "$LOG_DIR/live_output.txt" 2>/dev/null || echo "  (log yok)"
    exit 1
fi

echo "=============================================="
echo "Kurulum tamamlandi"
echo "=============================================="
