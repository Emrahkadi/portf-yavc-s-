#!/bin/bash
# ============================================
# BTC Trading Bot - Sunucu Kurulum Scripti
#
# Yapi:
#   /home/u795517233/btcbot/            -> bot kodu (DIŞARIDA, web'den erisilemez)
#   /home/u795517233/domains/<domain>/public_html/ -> sadece index.php + .htaccess
#
# Bu script public_html icinde bulunur, kodu guvenli dizine tasir.
# ============================================
set -e

PUBLIC_DIR="$(cd "$(dirname "$0")" && pwd)"
# .../domains/<domain>/public_html -> ... (3 seviye yukarı = /home/u795517233)
ACCOUNT_HOME="$(dirname "$(dirname "$(dirname "$PUBLIC_DIR")")")"
APP_DIR="$ACCOUNT_HOME/btcbot"
LOG_DIR="$APP_DIR/logs"
DATA_DIR="$APP_DIR/data"
PUBLIC_LOGS="$PUBLIC_DIR/logs"
SETUP_LOG="$PUBLIC_LOGS/setup_run.log"

mkdir -p "$APP_DIR" "$LOG_DIR" "$DATA_DIR" "$DATA_DIR/audit" "$PUBLIC_LOGS" 2>/dev/null || true

# Tum cikti log'a (Hostinger cron'da redirection yasak)
exec > "$SETUP_LOG" 2>&1

echo "=============================================="
echo "BTC Trading Bot - Kurulum  $(date '+%Y-%m-%d %H:%M:%S')"
echo "Public : $PUBLIC_DIR"
echo "App    : $APP_DIR"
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
            echo "[1/7] Python: $p ($VER)"
            break
        fi
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    echo "[HATA] Python 3.8+ bulunamadi!"
    exit 1
fi

# --- site.zip ac ---
if [ -f "$PUBLIC_DIR/site.zip" ]; then
    echo "[2/7] site.zip aciliyor..."
    $PYTHON_BIN -c "
import zipfile, os
with zipfile.ZipFile(os.path.join('$PUBLIC_DIR', 'site.zip')) as z:
    z.extractall('$APP_DIR')
print('  acildi')
" || { echo "[HATA] site.zip acilamadi"; exit 1; }
    chmod +x "$APP_DIR"/deploy/*.sh 2>/dev/null || true
    chmod +x "$APP_DIR"/*.sh 2>/dev/null || true
else
    echo "[2/7] site.zip yok - kod zaten yerinde"
fi

# --- public_html'i temizle (sadece index.php + .htaccess + logs kalsin) ---
echo "[3/7] public_html temizleniyor..."
for item in "$PUBLIC_DIR"/* "$PUBLIC_DIR"/.[!.]*; do
    BASE=$(basename "$item")
    case "$BASE" in
        index.php|.htaccess|site.zip|.env|logs) continue ;;
    esac
    rm -rf "$item" 2>/dev/null || true
done
mkdir -p "$PUBLIC_LOGS" 2>/dev/null || true
echo "  public_html: $(ls -A "$PUBLIC_DIR" 2>/dev/null | tr '\n' ' ')"

# --- .env app dizinine tasin ---
if [ -f "$PUBLIC_DIR/.env" ]; then
    cp "$PUBLIC_DIR/.env" "$APP_DIR/.env"
    chmod 600 "$APP_DIR/.env"
    rm -f "$PUBLIC_DIR/.env"
    echo "  .env -> $APP_DIR/.env tasindi"
fi
if [ ! -f "$APP_DIR/.env" ] && [ -f "$APP_DIR/.env.example" ]; then
    cp "$APP_DIR/.env.example" "$APP_DIR/.env"
    chmod 600 "$APP_DIR/.env"
    echo "  .env.example kopyalandi"
fi

# --- Virtual environment ---
echo "[4/7] Virtual environment..."
VENV_DIR="$APP_DIR/venv"
if [ ! -x "$VENV_DIR/bin/python" ]; then
    rm -rf "$VENV_DIR" 2>/dev/null || true
    # ensurepip yoksa --without-pip ile dene
    $PYTHON_BIN -m venv --copies "$VENV_DIR" 2>&1 | tail -2 || true
    if [ ! -x "$VENV_DIR/bin/python" ]; then
        rm -rf "$VENV_DIR" 2>/dev/null || true
        $PYTHON_BIN -m venv --without-pip --copies "$VENV_DIR" 2>&1 | tail -2 || true
    fi
fi

PIP_USER=""
if [ -x "$VENV_DIR/bin/python" ] && [ -f "$VENV_DIR/bin/pip" ]; then
    PIP="$VENV_DIR/bin/pip"
    PY="$VENV_DIR/bin/python"
    echo "  venv: $VENV_DIR"
elif [ -x "$VENV_DIR/bin/python" ]; then
    # venv var ama pip yok -> sistem pip ile venv'e kur
    PIP="$PYTHON_BIN -m pip"
    PY="$VENV_DIR/bin/python"
    echo "  venv (pip sistemden): $VENV_DIR"
else
    rm -rf "$VENV_DIR" 2>/dev/null || true
    PIP="$PYTHON_BIN -m pip"
    PY="$PYTHON_BIN"
    PIP_USER="--user"
    echo "  sistem python kullanilacak (--user)"
fi

# --- Bagimliliklar ---
echo "[5/7] Bagimliliklar..."
echo "  pip: $PIP (user='$PIP_USER')"
$PIP install $PIP_USER --upgrade pip 2>&1 | tail -3 || true
echo "  requirements.txt kuruluyor..."
$PIP install $PIP_USER -r "$APP_DIR/requirements.txt" 2>&1 | tail -15 || true

# Kurulum dogrulamasi
echo "  dogrulama:"
$PY -c "import ccxt, flask, numpy, pandas, dotenv, requests; print('    OK ccxt', ccxt.__version__, '| flask', flask.__version__, '| numpy', numpy.__version__, '| pandas', pandas.__version__)" 2>&1 | tail -6
echo "  pip freeze (ilk 20):"
$PIP freeze 2>&1 | head -20

# --- .env kontrolu ---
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
chmod -R 755 "$APP_DIR" 2>/dev/null || true
chmod -R 777 "$DATA_DIR" "$LOG_DIR" 2>/dev/null || true
chmod 600 "$APP_DIR/.env" 2>/dev/null || true

# --- Eski surecleri durdur ---
echo "[6/7] Bot baslatiliyor..."
if [ -f "$APP_DIR/.bot.pid" ]; then
    OLD_PID=$(cat "$APP_DIR/.bot.pid" 2>/dev/null)
    if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
        echo "  Eski PID $OLD_PID durduruluyor..."
        kill "$OLD_PID" 2>/dev/null || true
        sleep 2
        kill -9 "$OLD_PID" 2>/dev/null || true
    fi
fi
for pid in $(ps -eo pid,args 2>/dev/null | grep "[r]un_bot.py" | awk '{print $1}'); do
    echo "  PID $pid durduruluyor..."
    kill "$pid" 2>/dev/null || true
done
sleep 3
for pid in $(ps -eo pid,args 2>/dev/null | grep "[r]un_bot.py" | awk '{print $1}'); do
    kill -9 "$pid" 2>/dev/null || true
done
sleep 2

# Watch modu
WATCH_VALUE=$(grep "^WATCH_MODE=" "$APP_DIR/.env" 2>/dev/null | cut -d= -f2 | tr -d '"' | tr -d "'" | tr -d ' \r' | head -1)
if [ "$WATCH_VALUE" = "false" ]; then
    WATCH_FLAG=""
else
    WATCH_FLAG="--watch"
    WATCH_VALUE="true"
fi
export WATCH_MODE="$WATCH_VALUE"

echo "  WATCH_MODE=$WATCH_VALUE  bayrak=${WATCH_FLAG:-yok}"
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
echo "[7/7] Saglik kontrolu..."
if curl -s --max-time 10 http://127.0.0.1:5000/api/health > /dev/null 2>&1; then
    echo "  Dashboard: http://127.0.0.1:5000"
    curl -s --max-time 10 http://127.0.0.1:5000/api/health | head -c 500
    echo ""
    echo ""
    echo "BASARILI!"
else
    echo "  Bot yanit vermiyor. Son loglar:"
    tail -40 "$LOG_DIR/live_output.txt" 2>/dev/null || echo "  (log yok)"
    cp "$LOG_DIR/live_output.txt" "$PUBLIC_LOGS/live_output.txt" 2>/dev/null || true
    exit 1
fi

echo "=============================================="
echo "Kurulum tamamlandi  $(date '+%Y-%m-%d %H:%M:%S')"
echo "=============================================="

# Loglari public_html'e kopyala (API ile okunabilir olsun)
cp "$LOG_DIR/live_output.txt" "$PUBLIC_LOGS/live_output.txt" 2>/dev/null || true
cp "$LOG_DIR/watchdog.log" "$PUBLIC_LOGS/watchdog.log" 2>/dev/null || true
