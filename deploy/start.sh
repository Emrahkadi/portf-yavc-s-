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
PID_FILE="$PUBLIC_DIR/logs/bot.pid"
HEARTBEAT_FILE="$PUBLIC_DIR/data/.heartbeat"

mkdir -p "$PUBLIC_DIR/logs" "$PUBLIC_DIR/data" 2>/dev/null || true

# Cron jobunun stdout/stderr'ini kapat - script kendi log dosyasina yazar.
# AYRICA ek dosya tanitilicilarini (fd 3+) de kapat: cron runner'in
# "bitis" pipe'u fd 3 uzerinden gelir ve script onu devralirsa
# cron jobu "calisiyor" durumunda KALICI olarak takilir.
exec > /dev/null 2>&1 3>&- 4>&- 5>&- 6>&- 7>&- 8>&-

# --- Es zamanli calisma kilidi ---
# Ayni anda iki cron instance'i birbirine bot oldurmesin.
# flock KULLANILMAZ: flock bir dosya taniticisi (fd) acar ve bu fd
# bot process'ine devredilir. Bot oldugu surece kilit tutulur ve
# cron bir daha calisamaz (2026-12-18'de yaptigimiz hatayi tekrarlamamak icin).
# Bunun yerine PID tabanli kilit: /proc kontrolu ile canlilik testi.
LOCK_PID_FILE="$PUBLIC_DIR/logs/.start.pid"
if [ -f "$LOCK_PID_FILE" ]; then
    LOCK_PID=$(cat "$LOCK_PID_FILE" 2>/dev/null | tr -dc '0-9')
    if [ -n "$LOCK_PID" ] && [ -d "/proc/$LOCK_PID" ]; then
        # Baska bir instance calisiyor - cikis
        exit 0
    fi
    # Olu kilit (process olu) - temizle ve devam et
    rm -f "$LOCK_PID_FILE" 2>/dev/null || true
fi
echo $$ > "$LOCK_PID_FILE" 2>/dev/null || true
trap 'rm -f "$LOCK_PID_FILE" 2>/dev/null || true' EXIT

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" >> "$LOG" 2>/dev/null || true
}

# --- Telegram uyarisi ---
# 2026-12-25'te sunucudan Python kaldirilinca bot 29 saat kimse fark etmeden durdu.
# Bot baslatilamazsa ya da uzun sure sessiz kaldiysa Telegram'a yazilir (en fazla
# 3 saatte bir); bot yeniden saglikli calisinca bir kez "duzeldi" mesaji gider.
# Token .env'den okunur, kayda yazilmaz.
TG_DAMGA="$PUBLIC_DIR/data/.tg_uyari"
tg_yaz() {
    local env_file tok chat
    for env_file in "$PUBLIC_DIR/.env" "$CODE_DIR/.env"; do
        [ -f "$env_file" ] && break
    done
    tok=$(sed -n 's/^TELEGRAM_BOT_TOKEN=//p' "$env_file" 2>/dev/null | head -1 | tr -d "\"' \r")
    chat=$(sed -n 's/^TELEGRAM_CHAT_ID=//p' "$env_file" 2>/dev/null | head -1 | tr -d "\"' \r")
    if [ -z "$tok" ] || [ -z "$chat" ] || ! command -v curl >/dev/null 2>&1; then
        return 1
    fi
    curl -sf -m 15 -o /dev/null "https://api.telegram.org/bot$tok/sendMessage" \
        --data-urlencode "chat_id=$chat" --data-urlencode "text=$1"
}
saat_tr() {
    TZ=UTC-3 date '+%d.%m %H:%M'    # Istanbul saati (UTC+3), tz verisi gerekmez
}
tg_uyari() {
    local simdi son
    simdi=$(date +%s)
    son=$(cat "$TG_DAMGA" 2>/dev/null | tr -dc '0-9')
    if [ -n "$son" ] && [ $((simdi - son)) -lt 10800 ]; then
        return 0
    fi
    if tg_yaz "$1"; then
        echo "$simdi" > "$TG_DAMGA" 2>/dev/null || true
        log "Telegram uyarisi gonderildi"
    else
        log "Telegram uyarisi gonderilemedi (token/chat id ya da curl yok)"
    fi
}
tg_duzeldi() {
    [ -f "$TG_DAMGA" ] || return 0
    rm -f "$TG_DAMGA" 2>/dev/null || true
    if tg_yaz "✅ Bot yeniden çalışıyor ($(saat_tr) İstanbul)."; then
        log "Telegram: bot duzeldi mesaji gonderildi"
    fi
}

# Script versiyonu - deploy'un gerceklesip gerceklesmedigini anlamak icin
SCRIPT_VERSION="v10-telegram-uyari-20261226"

log "=== Kontrol ($SCRIPT_VERSION) ==="
log "Script yolu: $0 | Kod: $CODE_DIR | PID: $(date +%s)"

# --- Kod kontrolu ---
if [ ! -f "$CODE_DIR/run_bot.py" ]; then
    log "HATA: $CODE_DIR/run_bot.py bulunamadi - Git dagitimi yapilmali"
    tg_uyari "⚠️ Bot çalışmıyor: sunucuda bot kodu bulunamadı (app/run_bot.py). Yeni işlem açılmıyor. ($(saat_tr) İstanbul)"
    exit 1
fi

# --- Python ---
# 2026-12-25 01:37 UTC: sunucuda /usr/bin/python3.9 kaldirildi, PATH'te Python
# kalmadi; bot o andan beri baslatilamiyordu. Once PATH, sonra bilinen kurulum
# yerleri (CloudLinux alt-python, /usr/local, kullanici kurulumu) denenir.
PY=""
for p in python3.11 python3.10 python3.9 python3.8 python3 python; do
    if command -v "$p" >/dev/null 2>&1; then
        PY="$p"
        break
    fi
done
py_uygun() {
    [ -x "$1" ] && "$1" -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >/dev/null 2>&1
}
if [ -z "$PY" ]; then
    for v in 3.11 3.10 3.9 3.12 3.8 3.13; do
        n="${v/./}"
        for p in "/opt/alt/python$n/bin/python$v" "/opt/alt/python$n/bin/python3" "/usr/local/bin/python$v" \
                 "/usr/bin/python$v" "$HOME/.local/bin/python$v" "/opt/python$n/bin/python$v" "/opt/python/$v/bin/python$v"; do
            if py_uygun "$p"; then
                PY="$p"
                break 2
            fi
        done
    done
fi
if [ -z "$PY" ]; then
    for p in /usr/local/bin/python3 /usr/bin/python3 /usr/libexec/platform-python "$HOME/.local/bin/python3"; do
        if py_uygun "$p"; then
            PY="$p"
            break
        fi
    done
fi
if [ -z "$PY" ]; then
    log "HATA: Python bulunamadi (PATH=$PATH)"
    log "Adaylar: $(ls -d /opt/alt/python* /usr/local/bin/python* /usr/bin/python* /usr/libexec/platform-python* /opt/python* "$HOME"/.local/bin/python* 2>&1 | tr '\n' ' ' | cut -c1-700)"
    log "Sistem: $(uname -srm 2>&1) | $(grep -h '^PRETTY_NAME=' /etc/os-release 2>/dev/null)"
    tg_uyari "⚠️ Bot çalışmıyor: sunucuda Python bulunamadı, bot başlatılamıyor. Yeni işlem açılmıyor. Ayrıntı: logs/start.log ($(saat_tr) İstanbul)"
    exit 1
fi
log "Python: $PY ($("$PY" -V 2>&1))"

USER_SITE=$($PY -c "import site; print(site.getusersitepackages())" 2>/dev/null)
if [ -n "$USER_SITE" ] && [ -d "$USER_SITE" ]; then
    export PYTHONPATH="$USER_SITE:$PYTHONPATH"
fi

# --- Bot calisiyor mu? ---
# Guvenilir yontem: PID dosyasindaki process gercekten ayakta mi?
# (/proc taramasi shared hosting'de yaniltici sonuc veriyordu)
BOT_RUNNING=0
RESTART_REASON="bot calismiyordu"
if [ -f "$PID_FILE" ]; then
    BOT_PID=$(cat "$PID_FILE" 2>/dev/null | tr -dc '0-9')
    if [ -n "$BOT_PID" ] && [ -d "/proc/$BOT_PID" ]; then
        BOT_RUNNING=1
        log "Bot calisiyor (PID $BOT_PID)"
    else
        log "PID dosyasinda eski PID ($BOT_PID) - bot dead"
        RESTART_REASON="onceki surec olu (PID $BOT_PID)"
    fi
fi

# Yedek: /proc taramasi (PID dosyasi yoksa)
if [ "$BOT_RUNNING" = "0" ] && [ ! -f "$PID_FILE" ]; then
    for pid_dir in /proc/[0-9]*; do
        CMD=$(tr '\0' '\n' < "$pid_dir/cmdline" 2>/dev/null | tr '\n' ' ')
        case "$CMD" in
            *python*run_bot.py*) BOT_RUNNING=1; log "Bot /proc ile bulundu" ;;
        esac
    done
fi

if [ "$BOT_RUNNING" = "1" ]; then
    # Zorla yeniden baslatma istegi (data/.restart sentinel dosyasi)
    FORCE_RESTART=0
    if [ -f "$PUBLIC_DIR/data/.restart" ]; then
        FORCE_RESTART=1
        log "Zorla yeniden baslatma istegi algilandi"
    fi

    # Sentinel eskiyse (60 dk'dan eski) yoksay - takilmis bir istegi
    # sonsuza kadar tekrar tetiklemeyelim
    if [ "$FORCE_RESTART" = "1" ]; then
        SENTINEL_MTIME=$(stat -c %Y "$PUBLIC_DIR/data/.restart" 2>/dev/null || echo 0)
        SENTINEL_NOW=$(date +%s)
        SENTINEL_AGE=$((SENTINEL_NOW - SENTINEL_MTIME))
        if [ "$SENTINEL_AGE" -gt 3600 ]; then
            log "Eski yeniden baslatma istegi (${SENTINEL_AGE}s) - yoksayiliyor"
            FORCE_RESTART=0
        fi
    fi

    # Heartbeat taze mi? (bot yaziyor mu = saglikli)
    # Once heartbeat yoksa state'e bak (geriye donuk uyum)
    CHECK_FILE="$HEARTBEAT_FILE"
    if [ ! -f "$CHECK_FILE" ]; then
        CHECK_FILE="$STATE_FILE"
    fi

    if [ "$FORCE_RESTART" = "0" ] && [ -f "$CHECK_FILE" ]; then
        MTIME=$(stat -c %Y "$CHECK_FILE" 2>/dev/null || echo 0)
        NOW=$(date +%s)
        AGE=$((NOW - MTIME))
        if [ "$AGE" -lt 300 ]; then
            log "Bot calisiyor ve heartbeat taze (${AGE}s) - cikis"
            tg_duzeldi
            exit 0
        fi
        log "Bot var ama heartbeat bayat (${AGE}s) - yeniden baslatiliyor"
        RESTART_REASON="heartbeat bayat (${AGE}s)"
    else
        log "Bot var ama yeniden baslatma tetiklendi - yeniden baslatiliyor"
        RESTART_REASON="panelden yeniden baslatma istegi"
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

# --- Tek kopya garantisi ---
# PID dosyasi bayatsa ama baska bir run_bot.py hala calisiyorsa iki bot
# ayni hesapta islem yapar. Baslatmadan once artakalanlar temizlenir.
for pid_dir in /proc/[0-9]*; do
    PID="${pid_dir#/proc/}"
    [ "$PID" = "$$" ] && continue
    CMD=$(tr '\0' '\n' < "$pid_dir/cmdline" 2>/dev/null | tr '\n' ' ')
    case "$CMD" in
        *python*run_bot.py*)
            log "Artakalan bot sureci olduruluyor (PID $PID)"
            kill -9 "$PID" 2>/dev/null || true
            ;;
    esac
done

# --- Uzun sessizlik: onceki baslatmalar da tutmadiysa haber ver ---
# Planli devirde ve tek bir cokmede bot 5 dakikadan kisa sessiz kalir; 15 dakikayi
# gectiyse bot bir suredir calismiyordu demektir.
SON_YAZIM=$(stat -c %Y "$HEARTBEAT_FILE" 2>/dev/null || stat -c %Y "$STATE_FILE" 2>/dev/null || echo 0)
SESSIZ=$(( $(date +%s) - SON_YAZIM ))
if [ "$SON_YAZIM" -gt 0 ] && [ "$SESSIZ" -gt 900 ]; then
    log "Bot $((SESSIZ / 60)) dakikadir sessizdi"
    tg_uyari "⚠️ Bot $((SESSIZ / 60)) dakikadır çalışmıyordu; şimdi yeniden başlatılıyor. Bu sürede yeni işlem açılmadı. ($(saat_tr) İstanbul)"
fi

# --- Sentinel dosyasini temizle ---
rm -f "$PUBLIC_DIR/data/.restart" 2>/dev/null || true
# Botun Telegram'a "neden yeniden basladi" yazabilmesi icin sebep kaydedilir
echo "$RESTART_REASON" > "$PUBLIC_DIR/data/.restart_reason" 2>/dev/null || true
log "Yeniden baslatma sebebi: $RESTART_REASON"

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
# Planli devir: hosting sureci ~60 dk'da SIGKILL ile olduruyor. Bot 55. dk'da
# kendi yerine yeni surec baslatir, PID dosyasini ona yazar ve cikar.
export BOT_MAX_UPTIME_MIN="${BOT_MAX_UPTIME_MIN:-55}"
export BOT_PID_FILE="$PID_FILE"
export BOT_OUTPUT_FILE="$PUBLIC_DIR/logs/live_output.txt"
export BOT_STATE_FILE="$STATE_FILE"
export BOT_DASHBOARD=0
export DASHBOARD_URL="https://emrahkadi.com"

# --- Kimlik dogrulama (giriş) ---
# Giriş bilgileri .env icinde tutulur (gitignored).
# inc/auth.php bu dosyayi sunucu tarafi okur; cron'a bagimli degildir.
DASH_USER=$(sed -n 's/^DASHBOARD_USER=//p' "$CODE_DIR/.env" 2>/dev/null | head -1)
if [ -n "$DASH_USER" ]; then
    log "Giris sistemi hazir (kullanici: $DASH_USER)"
else
    log "UYARI: .env icinde DASHBOARD_USER yok - giris sistemi calismaz"
fi

# --- Botu baslat ---
# setsid + nohup + </dev/null yetmez: cron runner'in ek dosya
# tanitilicilarini (fd 3, 4, 5...) bot miras alir, "bitis" pipe'u
# kapanmaz ve cron jobu "calisiyor" durumunda KALICI olarak takilir.
# Cozum: fd 3 ve uzeri tum taniticilar kapatilir (3>&- 4>&- 5>&-).
# ONEMLI: fd 3 ve uzeri tum taniticilar kapatilir.
cd "$CODE_DIR"
setsid nohup $PY "$CODE_DIR/run_bot.py" --mode live --port 5001 --yes $WATCH_FLAG \
    < /dev/null > "$PUBLIC_DIR/logs/live_output.txt" 2>&1 3>&- 4>&- 5>&- 6>&- 7>&- 8>&- &
BOT_PID=$!
disown $BOT_PID 2>/dev/null || true
echo $BOT_PID > "$PUBLIC_DIR/logs/bot.pid" 2>/dev/null || true
log "Bot PID: $BOT_PID (watch=$WATCH_VALUE)"

# --- State dosyasi olustu mu? (PHP dashboard bunu okuyor) ---
# Kisa araliklarla kontrol - cron'un uzun sure bloklanmasini onler
WAITED=0
while [ "$WAITED" -lt 40 ]; do
    if [ -f "$STATE_FILE" ]; then
        SIZE=$(stat -c %s "$STATE_FILE" 2>/dev/null || echo 0)
        log "State dosyasi hazir: $STATE_FILE ($SIZE byte)"
        log "BASARILI - http://emrahkadi.com"
        exit 0
    fi
    sleep 1
    WAITED=$((WAITED + 1))
done

log "UYARI: state dosyasi 40 saniyede olusmadi"
log "HATA: bot baslatilamiyor - logs/live_output.txt bak"
tail -15 "$PUBLIC_DIR/logs/live_output.txt" >> "$LOG" 2>/dev/null || true
tg_uyari "⚠️ Bot başlatılamadı (40 saniyede durum dosyası oluşmadı). Yeni işlem açılmıyor. Ayrıntı: logs/live_output.txt ($(saat_tr) İstanbul)"
exit 1
