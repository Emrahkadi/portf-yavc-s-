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

# --- Python ortami ---
# Shared hosting'de venv/ensurepip sorunlu. En guvenli yol:
# sistem python + --user pip (paketler ~/.local'a kurulur, python bulur)
echo "[4/7] Python ortami..."
VENV_DIR="$APP_DIR/venv"
rm -rf "$VENV_DIR" 2>/dev/null || true

PY="$PYTHON_BIN"
PIP="$PYTHON_BIN -m pip"
PIP_USER="--user"

# User site-packages yolunu acikca belirt (shared hosting'de bazen otomatik eklenmez)
USER_SITE="$($PY -c "import site; print(site.getusersitepackages())" 2>/dev/null)"
if [ -n "$USER_SITE" ] && [ -d "$USER_SITE" ]; then
    export PYTHONPATH="$USER_SITE:$PYTHONPATH"
    echo "  PYTHONPATH: $USER_SITE"
fi

echo "  python: $PY ($($PY --version 2>&1))"
echo "  pip   : $PIP"

# --- Bagimliliklar ---
echo "[5/7] Bagimliliklar..."
$PIP install $PIP_USER --upgrade pip 2>&1 | tail -2 || true
echo "  requirements.txt kuruluyor..."
$PIP install $PIP_USER -r "$APP_DIR/requirements.txt" 2>&1 | tail -8 || true

# Kurulum dogrulamasi - AYNI python ile import testi
echo "  dogrulama ($PY):"
$PY -c "import ccxt, flask, numpy, pandas, dotenv, requests; print('    OK ccxt', ccxt.__version__, '| flask', flask.__version__, '| numpy', numpy.__version__, '| pandas', pandas.__version__)" 2>&1 | tail -6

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
# PID dosyasindan
if [ -f "$APP_DIR/.bot.pid" ]; then
    OLD_PID=$(cat "$APP_DIR/.bot.pid" 2>/dev/null)
    if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
        echo "  Eski PID $OLD_PID durduruluyor..."
        kill "$OLD_PID" 2>/dev/null || true
        sleep 2
        kill -9 "$OLD_PID" 2>/dev/null || true
    fi
fi

# Tum run_bot.py sureclerini durdur (ps her olmayabilir, /proc ile tara)
STOPPED=0
for pid_dir in /proc/[0-9]*; do
    PID="${pid_dir#/proc/}"
    CMD=$(tr '\0' ' ' < "$pid_dir/cmdline" 2>/dev/null)
    case "$CMD" in
        *run_bot.py*)
            echo "  PID $PID durduruluyor..."
            kill "$PID" 2>/dev/null || true
            STOPPED=$((STOPPED + 1))
            ;;
    esac
done
sleep 3
for pid_dir in /proc/[0-9]*; do
    PID="${pid_dir#/proc/}"
    CMD=$(tr '\0' ' ' < "$pid_dir/cmdline" 2>/dev/null)
    case "$CMD" in
        *run_bot.py*)
            echo "  PID $PID zorla durduruluyor..."
            kill -9 "$PID" 2>/dev/null || true
            ;;
    esac
done
sleep 3
echo "  Durdurulan surec: $STOPPED"

# --- Bos port bul (5000-5099) ---
# Eski instance portu tutuyor olabilir. Ilk bos portu sec.
port_busy() {
    if command -v ss >/dev/null 2>&1; then
        ss -ltn 2>/dev/null | grep -q ":$1 "
        return $?
    fi
    # /proc/net/tcp: port hex karsiligi
    local hexp=$(printf '%04X' "$1")
    grep -qi ":$hexp " /proc/net/tcp 2>/dev/null
}

PORT=""
for p in 5000 5001 5002 5010 5020 5030 5040 5050 5060 5070 5080 5090; do
    if ! port_busy "$p"; then
        PORT="$p"
        break
    fi
done
if [ -z "$PORT" ]; then
    echo "  HATA: Bos port bulunamadi (5000-5090)"
    exit 1
fi
echo "  Secilen port: $PORT"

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
echo "  Port: $PORT"
echo "  Log: $LOG_DIR/live_output.txt"

cd "$APP_DIR"
nohup $PY "$APP_DIR/run_bot.py" --mode live --port "$PORT" --yes $WATCH_FLAG \
    > "$LOG_DIR/live_output.txt" 2>&1 &

BOT_PID=$!
echo $BOT_PID > "$APP_DIR/.bot.pid"
echo "$PORT" > "$APP_DIR/.bot.port"
echo "$PORT" > "$PUBLIC_LOGS/../.port"
echo "  PID: $BOT_PID"

# --- Reverse proxy (Python) ---
# Shared hosting'de mod_proxy ve PHP allow_url_fopen kapali olabilir.
# Bu yuzden Python proxy'yi de calistiririz.
PROXY_PORT=8080
for p in 8080 8081 8082 8090; do
    if ! port_busy "$p"; then
        PROXY_PORT="$p"
        break
    fi
done
PROXY_PID_FILE="$APP_DIR/.proxy.pid"
if [ -f "$PROXY_PID_FILE" ]; then
    OLD_PROXY=$(cat "$PROXY_PID_FILE" 2>/dev/null)
    if [ -n "$OLD_PROXY" ] && kill -0 "$OLD_PROXY" 2>/dev/null; then
        kill -9 "$OLD_PROXY" 2>/dev/null || true
    fi
fi
cd "$PUBLIC_DIR"
nohup $PY "$PUBLIC_DIR/proxy.py" --port "$PROXY_PORT" --target "$PORT" \
    > "$LOG_DIR/proxy.log" 2>&1 &
PROXY_PID=$!
echo $PROXY_PID > "$PROXY_PID_FILE"
echo "$PROXY_PORT" > "$PUBLIC_DIR/.proxyport"
sleep 2
echo "  Proxy: 0.0.0.0:$PROXY_PORT -> 127.0.0.1:$PORT (PID $PROXY_PID)"

sleep 15

# --- Saglik kontrolu ---
echo ""
echo "[7/7] Saglik kontrolu..."
HEALTH_URL="http://127.0.0.1:$PORT/api/health"

# curl yoksa python ile kontrol et
if command -v curl >/dev/null 2>&1; then
    HEALTH_OK=0
    curl -s --max-time 10 "$HEALTH_URL" > /dev/null 2>&1 && HEALTH_OK=1
    HEALTH_BODY=$(curl -s --max-time 10 "$HEALTH_URL" 2>/dev/null | head -c 500)
else
    echo "  curl yok - python ile kontrol ediliyor"
    HEALTH_OK=$($PY -c "
import urllib.request, sys
try:
    urllib.request.urlopen('$HEALTH_URL', timeout=10).read()
    sys.exit(0)
except Exception:
    sys.exit(1)
" 2>/dev/null; echo $?)
    HEALTH_BODY=$($PY -c "
import urllib.request
try:
    print(urllib.request.urlopen('$HEALTH_URL', timeout=10).read().decode()[:500])
except Exception as e:
    print('HATA:', e)
" 2>/dev/null)
fi

if [ "$HEALTH_OK" = "1" ]; then
    echo "  Dashboard: http://127.0.0.1:$PORT"
    echo "  Health: $HEALTH_BODY"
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
