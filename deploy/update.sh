#!/bin/bash
# ============================================
# Bot Update Scripti
# GitHub'dan yeni kodu cek, degisiklik varsa yeniden baslat
# ============================================
APP_DIR="${BOT_APP_DIR:-/home/u795517233/btcbot}"
REPO_URL="${BOT_REPO_URL:-https://github.com/Emrahkadi/portf-yavc-s-.git}"
BRANCH="${BOT_BRANCH:-main}"
LOG_DIR="$APP_DIR/logs"
UPDATE_LOG="$LOG_DIR/update.log"

mkdir -p "$LOG_DIR" 2>/dev/null || true

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" >> "$UPDATE_LOG" 2>/dev/null || true
}

cd "$APP_DIR" 2>/dev/null || {
    log("HATA: $APP_DIR bulunamadi")
    exit 1
}

# Git yoksa kurulum degil, sadece uygulama guncellemesi yapamayiz
if ! command -v git >/dev/null 2>&1; then
    log("HATA: git bulunamadi")
    exit 1
fi

# Repo yoksa ilk kurulumu tetikle
if [ ! -d "$APP_DIR/.git" ]; then
    log("Repo yok - ilk kurulum tetikleniyor")
    bash "$APP_DIR/install.sh" 2>/dev/null || true
    exit 0
fi

# --- .env korumasi (git pull .env'i silebilir) ---
ENV_BACKUP=""
if [ -f "$APP_DIR/.env" ]; then
    ENV_BACKUP=$(mktemp)
    cp "$APP_DIR/.env" "$ENV_BACKUP"
    log(".env yedeklendi")
fi

# --- .env korumasi (git pull .env'i silebilir) ---
ENV_BACKUP=""
if [ -f "$APP_DIR/.env" ]; then
    ENV_BACKUP=$(mktemp)
    cp "$APP_DIR/.env" "$ENV_BACKUP"
    log(".env yedeklendi")
fi

# --- Git pull ---
git fetch origin "$BRANCH" --quiet 2>>"$UPDATE_LOG"
BEFORE=$(git rev-parse HEAD 2>/dev/null)
git reset --hard "origin/$BRANCH" >>"$UPDATE_LOG" 2>&1
AFTER=$(git rev-parse HEAD 2>/dev/null)

# .env'i geri koy
if [ -n "$ENV_BACKUP" ]; then
    cp "$ENV_BACKUP" "$APP_DIR/.env"
    chmod 600 "$APP_DIR/.env"
    rm -f "$ENV_BACKUP"
fi

if [ "$BEFORE" = "$AFTER" ]; then
    log("Kod degismedi ($AFTER) - yeniden baslatma yok")
    exit 0
fi

log("Kod guncellendi: $BEFORE -> $AFTER")

# --- Degisiklik varsa yeniden baslat ---
if pgrep -f "run_bot.py" > /dev/null 2>&1; then
    log("Bot durduruluyor...")
    pkill -f "run_bot.py" 2>/dev/null || true
    sleep 3
fi

cd "$APP_DIR" || exit 1
bash "$APP_DIR/deploy/setup.sh" >>"$UPDATE_LOG" 2>&1
log("Guncelleme + yeniden baslatma tamamlandi")
