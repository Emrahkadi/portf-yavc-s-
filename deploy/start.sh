#!/bin/bash
# ============================================
# BTC Trading Bot - Baslatma scripti
#
# Hostinger shared hosting'de Python dashboard'a reverse proxy
# calismiyor (loopback izolasyonu). Dashboard tamamen PHP tarafindan
# sunulur; bu script sadece botu baslatir/denetler.
#
# Cron ile her 3 dakikada bir calisir:
#   - Bot calisiyor ve state dosyasi tazeyse -> cikis
#   - Bot yoksa veya state guncellenmiyorsa -> yeniden baslat
# ============================================

PUBLIC_DIR="/home/u795517233/domains/emrahkadi.com/public_html"
CODE_DIR="$PUBLIC_DIR/app"
LOG="$PUBLIC_DIR/logs/start.log"
STATE_FILE="$PUBLIC_DIR/data/bot_state.json"

mkdir -p "$PUBLIC_DIR/logs" "$PUBLIC_DIR/data" 2>/dev/null || true

# Cron jobunun stdout'unu kapat - script kendi log dosyasina yazar,
# aksi halde cron "calisiyor" durumunda takilir.
exec > /dev/null 2>&1

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" >> "$LOG" 2>/dev/null || true
}

log "=== Kontrol ==="

# --- Kod kontrolu ---
if [ ! -f "$CODE_DIR/run_bot.py" ]; then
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
    # Zorla yeniden baslatma istegi (data/.restart sentinel dosyasi)
    FORCE_RESTART=0
    if [ -f "$PUBLIC_DIR/data/.restart" ]; then
        FORCE_RESTART=1
        log "Zorla yeniden baslatma istegi algilandi"
    fi

    # State dosyasi taze mi? (bot yaziyor mu = saglikli)
    if [ "$FORCE_RESTART" = "0" ] && [ -f "$STATE_FILE" ]; then
        MTIME=$(stat -c %Y "$STATE_FILE" 2>/dev/null || echo 0)
        NOW=$(date +%s)
        AGE=$((NOW - MTIME))
        if [ "$AGE" -lt 180 ]; then
            log "Bot calisiyor ve state taze (${AGE}s) - cikis"
            exit 0
        fi
        log "Bot var ama state bayat (${AGE}s) - yeniden baslatiliyor"
    else
        log "Bot var ama yeniden baslatma tetiklendi - yeniden baslatiliyor"
    fi

    # Eski surecleri temizle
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

# --- Sentinel dosyasini temizle ---
rm -f "$PUBLIC_DIR/data/.restart" 2>/dev/null || true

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

# --- Watch modu ---
WATCH_VALUE=$(grep "^WATCH_MODE=" "$CODE_DIR/.env" 2>/dev/null | cut -d= -f2 | tr -d '"' | tr -d "'" | tr -d ' \r' | head -1)
if [ "$WATCH_VALUE" = "false" ]; then
    WATCH_FLAG=""
else
    WATCH_FLAG="--watch"
    WATCH_VALUE="true"
fi
export WATCH_MODE="$WATCH_VALUE"
export BOT_STATE_FILE="$STATE_FILE"
export BOT_DASHBOARD=0
export DASHBOARD_URL="https://emrahkadi.com"

# --- Kimlik dogrulama (giriş) ---
# DASHBOARD_USER / DASHBOARD_PASS .env icinde tutulur (gitignored).
# Buradan bcrypt hash'i uretilip inc/credentials.php dosyasina yazilir.
DASH_USER=$(sed -n 's/^DASHBOARD_USER=//p' "$CODE_DIR/.env" 2>/dev/null | head -1 | sed 's/^"//; s/"$//; s/^'"'"'//; s/'"'"'$//')
DASH_PASS=$(sed -n 's/^DASHBOARD_PASS=//p' "$CODE_DIR/.env" 2>/dev/null | head -1 | sed 's/^"//; s/"$//; s/^'"'"'//; s/'"'"'$//')

if [ -n "$DASH_USER" ] && [ -n "$DASH_PASS" ]; then
    CREDS_FILE="$PUBLIC_DIR/inc/credentials.php"
    mkdir -p "$PUBLIC_DIR/inc" 2>/dev/null || true

    # Mevcut hash, sifre ile dogrulanabiliyor mu?
    NEED_CREATE=1
    if [ -f "$CREDS_FILE" ]; then
        if php -r '
            $c = @include $argv[1];
            if (!is_array($c) || !isset($c["username"], $c["password_hash"])) { exit(1); }
            if (!hash_equals((string)$c["username"], $argv[2])) { exit(1); }
            exit(password_verify($argv[3], (string)$c["password_hash"]) ? 0 : 1);
        ' "$CREDS_FILE" "$DASH_USER" "$DASH_PASS" >/dev/null 2>&1; then
            NEED_CREATE=0
        fi
    fi

    if [ "$NEED_CREATE" = "1" ]; then
        php -r '
            $u = $argv[1]; $p = $argv[2]; $out = $argv[3];
            $h = password_hash($p, PASSWORD_BCRYPT);
            if ($h === false) { exit(1); }
            $php = "<?php\n"
                 . "// Otomatik uretilmistir - start.sh tarafindan guncellenir.\n"
                 . "return [\n"
                 . "    '"'"'username'"'"' => " . var_export($u, true) . ",\n"
                 . "    '"'"'password_hash'"'"' => " . var_export($h, true) . ",\n"
                 . "];\n";
            if (file_put_contents($out, $php) === false) { exit(1); }
            @chmod($out, 0640);
            exit(0);
        ' "$DASH_USER" "$DASH_PASS" "$CREDS_FILE" >/dev/null 2>&1
        if [ $? -eq 0 ]; then
            log "Kimlik bilgisi guncellendi (kullanici: $DASH_USER)"
        else
            log "HATA: credentials.php yazilamadi"
        fi
    fi
else
    log "UYARI: .env icinde DASHBOARD_USER / DASHBOARD_PASS yok - giris sistemi calismaz"
fi

# --- Botu baslat ---
# setsid + </dev/null ile tamamen ayrilir; aksi halde cron jobu
# "calisiyor" durumunda takilir ve bir daha tetiklenmez.
cd "$CODE_DIR"
setsid nohup $PY "$CODE_DIR/run_bot.py" --mode live --port 5001 --yes $WATCH_FLAG \
    < /dev/null > "$PUBLIC_DIR/logs/live_output.txt" 2>&1 &
BOT_PID=$!
echo $BOT_PID > "$PUBLIC_DIR/logs/bot.pid" 2>/dev/null || true
log "Bot PID: $BOT_PID (watch=$WATCH_VALUE)"

# --- State dosyasi olustu mu? (PHP dashboard bunu okuyor) ---
sleep 25
if [ -f "$STATE_FILE" ]; then
    SIZE=$(stat -c %s "$STATE_FILE" 2>/dev/null || echo 0)
    log "State dosyasi hazir: $STATE_FILE ($SIZE byte)"
    log "BASARILI - http://emrahkadi.com"
else
    log "UYARI: state dosyasi henuz olusmadi"
    log "HATA: bot baslatilamiyor - logs/live_output.txt bak"
    tail -15 "$PUBLIC_DIR/logs/live_output.txt" >> "$LOG" 2>/dev/null || true
    exit 1
fi
