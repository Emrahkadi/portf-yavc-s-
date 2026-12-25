"""
SQLite veri katmani - kalici ve sorgulanabilir bot durumu.

MIMARI KARAR (hibrit model):
--------------------------------
Binance  = PARA DEFTERI (defter). Degistirilemez, dis kaynak.
           Emirler, bakiyeler, pozisyonlar. Bot bunu ASLA yazmaz,
           sadece OKUR ve kendi kayitlariyla ESLESTIRIR.

SQLite   = BOT KARAR GECMISI + IC DURUM.
           Botun ic kararlari (hangi grid seviyesi, neden, hangi
           sinyal, ogrenme agirliklari, risk sayaclari) Binance'de
           YOKTUR. Bunlar burada kalici olarak saklanir.

Neden sadece Binance yetmez:
  - Binance hangi grid seviyesinin acildigini bilmez
  - Emrin neden gonderildigini (GRID_L2, TRAIL, STOP_LOSS) bilmez
  - Ogrenme modeli, strateji agirliklari, risk sayaclari disarida
  - Binance API'si gecikmeli ve 429 rate-limit uygular

Neden sadece SQLite yetmez:
  - Para hareketi icin tek dogrulanabilir kaynak Binance'dir
  - Botun kayitlari kayip/eksik olabilir (restart, crash)
  - "Defter" ile "analitik" ayrimi saglikli bir tasarimdir

Dosya: app/data/bot.db (gitignore'da - runtime verisi)
"""
import os
import json
import sqlite3
import threading
import time
from datetime import datetime

try:
    from bot.logger import log
except ImportError:  # pragma: no cover
    import logging
    log = logging.getLogger('database')


def _default_db_path():
    """Veritabani dosya yolu"""
    env = os.getenv('BOT_DB_FILE')
    if env:
        return env
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, 'data', 'bot.db')


# ---------------------------------------------------------------------------
# SEMA
# ---------------------------------------------------------------------------
# trades        : Borsa islemleri (Binance'den senkronize) + bot kararlari
# positions     : Grid pozisyonlari (hangi seviye, ne zaman, ne kadar)
# bot_events    : Botun karar ve olay gunlugu (aciklama, engelleme, hata)
# risk_counters : Gunluk/ardisik risk sayaclari
# model_state   : Ogrenme modeli + adaptif strateji durumu (key-value)
# sync_state    : Binance senkronizasyon durumu (son okunan trade id)

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    version     INTEGER PRIMARY KEY,
    applied_at  TEXT NOT NULL
);

-- Borsa + bot islemleri (tek tablo, kaynak alani ile ayrilir)
CREATE TABLE IF NOT EXISTS trades (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    source        TEXT NOT NULL DEFAULT 'bot',   -- 'binance' | 'bot'
    exchange_id   TEXT,                         -- borsa order/trade id
    ts            INTEGER NOT NULL,             -- unix timestamp (ms)
    time_text     TEXT NOT NULL,                -- HH:MM:SS (gosterim)
    side          TEXT NOT NULL,                -- 'buy' | 'sell'
    price         REAL NOT NULL DEFAULT 0,
    amount        REAL NOT NULL DEFAULT 0,
    cost          REAL NOT NULL DEFAULT 0,      -- price * amount
    fee           REAL NOT NULL DEFAULT 0,
    profit        REAL NOT NULL DEFAULT 0,      -- net kar (bot kapanislarinda)
    profit_pct    REAL NOT NULL DEFAULT 0,
    reason        TEXT,                         -- GRID_L2, TRAIL, STOP_LOSS...
    closed        INTEGER NOT NULL DEFAULT 0,   -- 0=acik, 1=kapali
    level_index   INTEGER,                      -- grid seviye no
    raw           TEXT,                         -- orijinal borsa kaydi (JSON)
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trades_ts ON trades(ts DESC);
CREATE INDEX IF NOT EXISTS idx_trades_source ON trades(source, ts DESC);
-- ONEMLI: Bu index "partial" OLAMAZ. SQLite'ta partial index
-- (WHERE clause) ON CONFLICT(exchange_id) ile hedeflenemez ve
-- "ON CONFLICT clause does not match any PRIMARY KEY or UNIQUE
-- constraint" hatasi verir -> borsa kayitlari hic yazilamaz.
-- NOT: SQLite UNIQUE index'te birden fazla NULL serbesttir, bu yuzden
-- exchange_id NULL olan bot kayitlari birbirini engellemez.
CREATE UNIQUE INDEX IF NOT EXISTS idx_trades_exchange_id
    ON trades(exchange_id);

-- Grid pozisyonlari (restart sonrasi mutabakat icin)
CREATE TABLE IF NOT EXISTS positions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    level_index   INTEGER NOT NULL,
    side          TEXT NOT NULL,
    entry_price   REAL NOT NULL,
    amount        REAL NOT NULL,
    opened_ts     INTEGER NOT NULL,
    opened_at     TEXT NOT NULL,
    closed_ts     INTEGER,
    closed_at     TEXT,
    close_price   REAL,
    profit        REAL,
    status        TEXT NOT NULL DEFAULT 'open',  -- open | closed | reconciled
    note          TEXT
);
CREATE INDEX IF NOT EXISTS idx_positions_status ON positions(status);
-- ONEMLI: Partial index SQLite'ta ON CONFLICT ile hedeflenemez.
-- Bunun yerine acik pozisyon benzersizligi kod tarafinda
-- (open_position) elle korunur.
CREATE INDEX IF NOT EXISTS idx_positions_open_level
    ON positions(level_index) WHERE status != 'closed';

-- Bot olay gunlugu (karar, engelleme, hata) - neden oyle yaptigini anlatir
CREATE TABLE IF NOT EXISTS bot_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            INTEGER NOT NULL,
    time_text     TEXT NOT NULL,
    category      TEXT NOT NULL,   -- open | close | block | error | info | warn
    level_index   INTEGER,
    message       TEXT NOT NULL,
    data          TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON bot_events(ts DESC);
CREATE INDEX IF NOT EXISTS idx_events_cat ON bot_events(category, ts DESC);

-- Risk sayaclari (gunluk sifirlanabilir)
CREATE TABLE IF NOT EXISTS risk_counters (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    counter_date      TEXT NOT NULL UNIQUE,   -- YYYY-MM-DD
    daily_trades      INTEGER NOT NULL DEFAULT 0,
    daily_loss        REAL NOT NULL DEFAULT 0,
    daily_pnl         REAL NOT NULL DEFAULT 0,
    consecutive_losses INTEGER NOT NULL DEFAULT 0,
    total_trades      INTEGER NOT NULL DEFAULT 0,
    total_profit      REAL NOT NULL DEFAULT 0,
    wins              INTEGER NOT NULL DEFAULT 0,
    losses            INTEGER NOT NULL DEFAULT 0,
    updated_at        TEXT NOT NULL
);

-- Ogrenme / adaptif model durumu (key-value blob)
CREATE TABLE IF NOT EXISTS model_state (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

-- Binance senkronizasyon ilerlemesi
CREATE TABLE IF NOT EXISTS sync_state (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
"""


# ---------------------------------------------------------------------------
# VERITABANI SINIFI
# ---------------------------------------------------------------------------
class Database:
    """
    SQLite veritabani erisimi.

    Thread-safe: botun ana dongusu + Telegram listener thread'i + dashboard
    ayni anda yazar. Tek bir lock ile serilestirilir.
    """

    def __init__(self, path=None):
        self.path = path or _default_db_path()
        self.lock = threading.RLock()
        self.conn = None
        self._open()

    # ---------------- Baglanti ----------------
    def _open(self):
        try:
            d = os.path.dirname(self.path)
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            self.conn = sqlite3.connect(self.path, timeout=15,
                                        check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            # WAL: okuma ve yazma birbirini bloklamaz -> dashboard
            # sorgulari botu yavaslatmaz.
            self.conn.execute('PRAGMA journal_mode=WAL')
            self.conn.execute('PRAGMA synchronous=NORMAL')
            self.conn.execute('PRAGMA busy_timeout=15000')
            self._migrate()
        except Exception as e:
            log.error("[DB] Veritabani acilamadi: {0}".format(e))
            self.conn = None

    def _migrate(self):
        with self.lock:
            self.conn.executescript(SCHEMA)
            self._fix_legacy_indexes()
            self._add_missing_columns()
            row = self.conn.execute(
                'SELECT version FROM schema_meta LIMIT 1').fetchone()
            if row is None:
                self.conn.execute(
                    'INSERT INTO schema_meta (version, applied_at) VALUES (?, ?)',
                    (SCHEMA_VERSION, datetime.now().isoformat()))
            self.conn.commit()

    def _add_missing_columns(self):
        """
        Eksik kolonlari ekle (ALTER TABLE).

        ONEMLI (2026-12-19): positions tablosuna 'symbol' kolonu eklendi.
        Coin secimi ile sembol degistiginde DB'deki eski pozisyonlar
        YENI sembolun pozisyonlari gibi gorunuyordu -> mutabakat yanlis
        seviyeye bagliyordu. symbol kolonu ile pozisyonun ait oldugu
        sembol saklanir ve eski pozisyonlar filtrelenir.
        """
        additions = [
            ('positions', 'symbol', "TEXT DEFAULT ''"),
            ('trades', 'symbol', "TEXT DEFAULT ''"),
            # Acilis anindaki piyasa durumu (JSON) - ogrenme modeli icin.
            # Saatlik yeniden baslatmada kayboluyordu (2026-12-21).
            ('positions', 'entry_signal', "TEXT"),
        ]
        for table, column, decl in additions:
            try:
                cols = self.conn.execute(
                    'PRAGMA table_info({0})'.format(table)).fetchall()
                names = [c['name'] for c in cols]
                if column in names:
                    continue
                self.conn.execute(
                    'ALTER TABLE {0} ADD COLUMN {1} {2}'.format(
                        table, column, decl))
                log.info("[DB] {0}.{1} kolonu eklendi".format(table, column))
            except sqlite3.Error as e:
                log.warning("[DB] Kolon eklenemedi {0}.{1}: {2}".format(
                    table, column, e))

    def _fix_legacy_indexes(self):
        """
        ESKI (hatali) partial index'leri duzelt.

        v1 semasinda partial unique index'ler kullanilmisdi:
            CREATE UNIQUE INDEX ... ON trades(exchange_id) WHERE exchange_id IS NOT NULL
        SQLite'ta partial index ON CONFLICT ile hedeflenemedigi icin
        "ON CONFLICT clause does not match any PRIMARY KEY or UNIQUE
        constraint" hatasi veriyordu -> borsa kayitlari hic yazilamiyordu.
        """
        try:
            rows = self.conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='index'").fetchall()
            for r in rows:
                name = r['name']
                sql = (r['sql'] or '').upper()
                if name == 'idx_trades_exchange_id' and 'WHERE' in sql:
                    self.conn.execute('DROP INDEX IF EXISTS idx_trades_exchange_id')
                    self.conn.execute(
                        'CREATE UNIQUE INDEX IF NOT EXISTS idx_trades_exchange_id '
                        'ON trades(exchange_id)')
            # Bos/partially dolu veriden sonra tekrar dene
            self.conn.execute(
                'CREATE UNIQUE INDEX IF NOT EXISTS idx_trades_exchange_id '
                'ON trades(exchange_id)')
        except sqlite3.Error as e:
            log.warning("[DB] Index duzeltmesi basarisiz: {0}".format(e))

    def close(self):
        with self.lock:
            try:
                if self.conn:
                    self.conn.commit()
                    self.conn.close()
            except Exception:
                pass
            self.conn = None

    def _execute(self, sql, params=()):
        with self.lock:
            if not self.conn:
                return None
            try:
                cur = self.conn.execute(sql, params)
                self.conn.commit()
                return cur
            except sqlite3.Error as e:
                log.error("[DB] Sorgu hatasi: {0} | {1}".format(sql[:80], e))
                return None

    def _query(self, sql, params=()):
        with self.lock:
            if not self.conn:
                return []
            try:
                return self.conn.execute(sql, params).fetchall()
            except sqlite3.Error as e:
                log.error("[DB] Sorgu hatasi: {0} | {1}".format(sql[:80], e))
                return []

    # ---------------- ISLEM (TRADE) KAYITLARI ----------------
    def upsert_exchange_trade(self, trade):
        """
        Borsa islemini yaz (idempotent - ayni trade tekrar gelirse guncellenir).

        Kaynak: Binance. Bu kayit botun karari DEGILDIR - para hareketi
        oldugu icin bot tarafindan degistirilemez.

        'closed' bayragi: SATIS = kapali (1), ALIS = acik (0).
        Boylece dashboard'da borsa kayitlari dogru rozetlenir.
        """
        exchange_id = str(trade.get('exchange_id') or '')
        if not exchange_id:
            return False
        ts = int(trade.get('ts') or 0)
        side = trade.get('side') or 'buy'
        closed = 1 if side == 'sell' else 0
        cur = self._execute(
            """INSERT INTO trades
               (source, exchange_id, ts, time_text, side, price, amount,
                cost, fee, reason, closed, raw, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(exchange_id) DO UPDATE SET
                 price=excluded.price, amount=excluded.amount,
                 cost=excluded.cost, fee=excluded.fee""",
            ('binance', exchange_id, ts,
             trade.get('time_text') or '', side,
             float(trade.get('price') or 0), float(trade.get('amount') or 0),
             float(trade.get('cost') or 0), float(trade.get('fee') or 0),
             trade.get('reason') or 'EXCHANGE', closed,
             json.dumps(trade.get('raw'), ensure_ascii=False, default=str),
             datetime.now().isoformat()))
        return cur is not None

    def add_bot_trade(self, trade):
        """Bot karari ile acilan/kapanan pozisyon kaydi"""
        ts = int(time.time() * 1000)
        return self._execute(
            """INSERT INTO trades
               (source, ts, time_text, side, price, amount, cost, profit,
                profit_pct, reason, closed, level_index, created_at, symbol)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ('bot', ts, trade.get('time') or '', trade.get('side') or 'buy',
             float(trade.get('price') or 0), float(trade.get('amount') or 0),
             float(trade.get('cost') or 0), float(trade.get('profit') or 0),
             float(trade.get('profit_pct') or 0), trade.get('reason') or '',
             1 if trade.get('closed') else 0, trade.get('level_index'),
             datetime.now().isoformat(), trade.get('symbol') or '')) is not None

    def recent_trades(self, limit=50, source=None):
        """
        Son islemler (en yeni once).

        ONEMLI: Ayni borsa isleminin IKI kaydi olabilir:
          - 'binance' kaydi (Binance'den senkronize, para hareketi)
          - 'bot' kaydi   (botun karari, ayni seviye/miktar)
        Dashboard'da cift gostermemek icin once 'bot' kayitlari tercih
        edilir; ayni is icin 'binance' kaydi elenir (birlesik gosterim).
        """
        if source:
            rows = self._query(
                """SELECT * FROM trades WHERE source=? ORDER BY ts DESC LIMIT ?""",
                (source, limit))
        else:
            rows = self._query(
                'SELECT * FROM trades ORDER BY ts DESC LIMIT ?', (limit,))

        # Bot kayitlari tercih edilir: ayni zaman damgali borsa kaydi atlanir
        bot_rows = [r for r in rows if r['source'] == 'bot']
        bot_keys = set()
        for r in bot_rows:
            bot_keys.add((r['time_text'], r['side'], round(r['price'], 2),
                          round(r['amount'], 6)))

        out = []
        for r in rows:
            if r['source'] == 'binance':
                key = (r['time_text'], r['side'], round(r['price'], 2),
                       round(r['amount'], 6))
                if key in bot_keys:
                    # Bot kaydi zaten var - borsa kaydini gosterme
                    continue
            out.append({
                'time': r['time_text'],
                'side': r['side'],
                'price': r['price'],
                'amount': r['amount'],
                'cost': r['cost'],
                'fee': r['fee'],
                'profit': r['profit'],
                'profit_pct': r['profit_pct'],
                'reason': r['reason'],
                'closed': bool(r['closed']),
                'source': r['source'],
                'level_index': r['level_index'],
                'ts': r['ts'],
                'symbol': r['symbol'] or '',
            })
        return out

    def chart_trades(self, symbol=None, limit=300):
        """Grafik isaretleri icin bot islemleri (tam zaman damgasi ile)."""
        if symbol:
            rows = self._query(
                "SELECT ts, side, price, amount, profit, reason, closed, symbol FROM trades "
                "WHERE source='bot' AND (symbol=? OR symbol='' OR symbol IS NULL) "
                "ORDER BY ts DESC LIMIT ?", (symbol, limit))
        else:
            rows = self._query(
                "SELECT ts, side, price, amount, profit, reason, closed, symbol FROM trades "
                "WHERE source='bot' ORDER BY ts DESC LIMIT ?", (limit,))
        return [{'ts': int(r['ts']), 'side': r['side'], 'price': r['price'],
                 'amount': r['amount'], 'profit': r['profit'], 'reason': r['reason'],
                 'closed': bool(r['closed']), 'symbol': r['symbol'] or ''} for r in rows]

    def closed_bot_profits(self, symbol=None, limit=2000):
        """Kapanan bot islemlerinin net kari (eskiden yeniye) - metrikler icin."""
        if symbol:
            rows = self._query(
                "SELECT profit FROM trades WHERE source='bot' AND closed=1 "
                "AND (symbol=? OR symbol='' OR symbol IS NULL) ORDER BY ts DESC LIMIT ?",
                (symbol, limit))
        else:
            rows = self._query(
                "SELECT profit FROM trades WHERE source='bot' AND closed=1 "
                "ORDER BY ts DESC LIMIT ?", (limit,))
        return [float(r['profit'] or 0) for r in reversed(rows)]

    def closed_bot_trades_between(self, symbol, from_ms, to_ms):
        """[from_ms, to_ms] arasinda kapanan bot islemleri (simulasyon karsilastirmasi / ozet).
        symbol=None: tum coinler."""
        rows = self._query(
            "SELECT ts, side, price, amount, profit, reason FROM trades WHERE source='bot' AND closed=1 "
            "AND (? OR symbol=? OR symbol='' OR symbol IS NULL) AND ts>=? AND ts<=? ORDER BY ts",
            (1 if symbol is None else 0, symbol or '', int(from_ms), int(to_ms)))
        return [{'ts': int(r['ts']), 'side': r['side'], 'price': float(r['price'] or 0),
                 'amount': float(r['amount'] or 0), 'profit': float(r['profit'] or 0),
                 'reason': r['reason'] or ''} for r in rows]

    def count_trades(self):
        row = self._query('SELECT COUNT(*) AS c FROM trades')
        return row[0]['c'] if row else 0

    # ---------------- POZISYONLAR ----------------
    def open_position(self, level_index, side, price, amount, ts=None, status='open',
                      symbol='', entry_signal=None):
        """Grid pozisyonu ac (DB'ye yaz)"""
        ts = ts or int(time.time() * 1000)
        sig_json = None
        if entry_signal:
            try:
                sig_json = json.dumps(entry_signal, default=str)
            except (TypeError, ValueError):
                sig_json = None
        # Ayni seviyede acik pozisyon varsa once kapat
        self._execute(
            "UPDATE positions SET status='closed', closed_ts=?, closed_at=?, "
            "close_price=?, note='superseded' WHERE level_index=? AND status!='closed'",
            (ts, datetime.now().isoformat(), price, level_index))
        return self._execute(
            """INSERT INTO positions
               (level_index, side, entry_price, amount, opened_ts, opened_at, status, symbol,
                entry_signal)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (level_index, side, price, amount, ts,
             datetime.now().isoformat(), status, symbol or '', sig_json)) is not None

    def close_position(self, level_index, price, profit, ts=None):
        """Grid pozisyonu kapat"""
        ts = ts or int(time.time() * 1000)
        return self._execute(
            """UPDATE positions SET status='closed', closed_ts=?, closed_at=?,
               close_price=?, profit=? WHERE level_index=? AND status!='closed'""",
            (ts, datetime.now().isoformat(), price, profit, level_index)) is not None

    def update_position_amount(self, level_index, amount):
        """Kismi kapanis sonrasi acik pozisyonun kalan miktarini yaz"""
        return self._execute(
            "UPDATE positions SET amount=? WHERE level_index=? AND status!='closed'",
            (abs(float(amount)), level_index)) is not None

    def reassign_position(self, position_id, level_index, side=None):
        """
        Geri yuklenen pozisyonu yeni grid seviyesine bagla.
        Grid yeniden kuruldugunda seviye indeksi degisir; DB satiri eski
        indekste kalirsa kapanista close_position() satiri bulamaz ve
        kayit sonsuza kadar 'acik' kalir.
        """
        if position_id is None:
            return False
        if side:
            return self._execute(
                "UPDATE positions SET level_index=?, side=? WHERE id=?",
                (level_index, side, position_id)) is not None
        return self._execute(
            "UPDATE positions SET level_index=? WHERE id=?",
            (level_index, position_id)) is not None

    def open_positions(self, symbol=None):
        """
        Acik pozisyonlar.

        ONEMLI (2026-12-19): Coin secimi ile sembol degistiginde DB'deki
        eski pozisyonlar (eski coin) YENI sembolun pozisyonlari gibi
        gorunuyordu -> mutabakat yanlis seviyeye bagliyordu ve bot
        olmayan bir pozisyonu kapatmaya calisiyordu. Simdi symbol
        parametresi ile filtrelenebilir.
        """
        if symbol:
            rows = self._query(
                "SELECT * FROM positions WHERE status!='closed' "
                "AND (symbol=? OR symbol='') ORDER BY opened_ts DESC",
                (symbol,))
        else:
            rows = self._query(
                "SELECT * FROM positions WHERE status!='closed' "
                "ORDER BY opened_ts DESC")
        return [dict(r) for r in rows]

    # ---------------- OLAY GUNLUGU ----------------
    def log_event(self, category, message, level_index=None, data=None):
        """Bot karar/olay gunlugu"""
        ts = int(time.time() * 1000)
        return self._execute(
            """INSERT INTO bot_events (ts, time_text, category, level_index, message, data)
               VALUES (?,?,?,?,?,?)""",
            (ts, datetime.now().strftime('%H:%M:%S'), category, level_index,
             str(message)[:500],
             json.dumps(data, ensure_ascii=False, default=str) if data else None)
        ) is not None

    def recent_events(self, limit=100, category=None):
        if category:
            rows = self._query(
                'SELECT * FROM bot_events WHERE category=? ORDER BY ts DESC LIMIT ?',
                (category, limit))
        else:
            rows = self._query(
                'SELECT * FROM bot_events ORDER BY ts DESC LIMIT ?', (limit,))
        return [dict(r) for r in rows]

    # ---------------- RISK SAYACLARI ----------------
    def get_risk_counters(self, day=None):
        """Gunluk risk sayaclarini getir"""
        day = day or datetime.now().strftime('%Y-%m-%d')
        rows = self._query(
            'SELECT * FROM risk_counters WHERE counter_date=?', (day,))
        if rows:
            return dict(rows[0])
        return {
            'counter_date': day, 'daily_trades': 0, 'daily_loss': 0.0,
            'daily_pnl': 0.0, 'consecutive_losses': 0, 'total_trades': 0,
            'total_profit': 0.0, 'wins': 0, 'losses': 0,
        }

    def save_risk_counters(self, counters):
        """Risk sayaclarini yaz (gunluk sifirlama dahil)"""
        day = counters.get('counter_date') or datetime.now().strftime('%Y-%m-%d')
        self._execute(
            """INSERT INTO risk_counters
               (counter_date, daily_trades, daily_loss, daily_pnl,
                consecutive_losses, total_trades, total_profit, wins, losses,
                updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(counter_date) DO UPDATE SET
                 daily_trades=excluded.daily_trades,
                 daily_loss=excluded.daily_loss,
                 daily_pnl=excluded.daily_pnl,
                 consecutive_losses=excluded.consecutive_losses,
                 total_trades=excluded.total_trades,
                 total_profit=excluded.total_profit,
                 wins=excluded.wins, losses=excluded.losses,
                 updated_at=excluded.updated_at""",
            (day, int(counters.get('daily_trades', 0)),
             float(counters.get('daily_loss', 0)),
             float(counters.get('daily_pnl', 0)),
             int(counters.get('consecutive_losses', 0)),
             int(counters.get('total_trades', 0)),
             float(counters.get('total_profit', 0)),
             int(counters.get('wins', 0)), int(counters.get('losses', 0)),
             datetime.now().isoformat()))
        return True

    # ---------------- MODEL DURUMU ----------------
    def set_model_state(self, key, value):
        """Ogrenme/adaptif model durumunu sakla"""
        return self._execute(
            """INSERT INTO model_state (key, value, updated_at) VALUES (?,?,?)
               ON CONFLICT(key) DO UPDATE SET
                 value=excluded.value, updated_at=excluded.updated_at""",
            (key, json.dumps(value, ensure_ascii=False, default=str),
             datetime.now().isoformat())) is not None

    def get_model_state(self, key, default=None):
        rows = self._query('SELECT value FROM model_state WHERE key=?', (key,))
        if not rows:
            return default
        try:
            return json.loads(rows[0]['value'])
        except (ValueError, TypeError):
            return default

    # ---------------- SYNC DURUMU ----------------
    def set_sync_state(self, key, value):
        return self._execute(
            """INSERT INTO sync_state (key, value, updated_at) VALUES (?,?,?)
               ON CONFLICT(key) DO UPDATE SET
                 value=excluded.value, updated_at=excluded.updated_at""",
            (key, json.dumps(value, ensure_ascii=False, default=str),
             datetime.now().isoformat())) is not None

    def get_sync_state(self, key, default=None):
        rows = self._query('SELECT value FROM sync_state WHERE key=?', (key,))
        if not rows:
            return default
        try:
            return json.loads(rows[0]['value'])
        except (ValueError, TypeError):
            return default

    # ---------------- ISTATISTIK ----------------
    def stats(self, symbol=None):
        """
        Genel veritabani istatistikleri (dashboard icin).

        ONEMLI: Coin secimi ile sembol degistiginde eski coin'in
        pozisyonlari sayilmasin -> sembol filtresi.
        """
        out = {}
        row = self._query('SELECT COUNT(*) c FROM trades')
        out['trades'] = row[0]['c'] if row else 0
        row = self._query("SELECT COUNT(*) c FROM trades WHERE source='binance'")
        out['exchange_trades'] = row[0]['c'] if row else 0
        if symbol:
            row = self._query(
                "SELECT COUNT(*) c FROM positions WHERE status!='closed' "
                "AND (symbol=? OR symbol='')", (symbol,))
        else:
            row = self._query(
                "SELECT COUNT(*) c FROM positions WHERE status!='closed'")
        out['open_positions'] = row[0]['c'] if row else 0
        row = self._query('SELECT COUNT(*) c FROM bot_events')
        out['events'] = row[0]['c'] if row else 0
        row = self._query(
            'SELECT COALESCE(SUM(profit),0) s FROM trades WHERE closed=1')
        out['total_profit'] = round(row[0]['s'], 2) if row else 0
        return out


# ---------------------------------------------------------------------------
# GLOBAL ORNEK
# ---------------------------------------------------------------------------
_db = None
_db_lock = threading.Lock()


def get_db():
    """Global veritabani ornegini dondur (thread-safe, lazy init)"""
    global _db
    if _db is None:
        with _db_lock:
            if _db is None:
                _db = Database()
                try:
                    log.info("[DB] Veritabani hazir: {0}".format(_db.path))
                except Exception:
                    pass
    return _db
