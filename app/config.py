"""
Konfigürasyon yönetimi - .env dosyasından ayarları yükler
"""
import os
from dotenv import load_dotenv

load_dotenv()



def normalize_futures_symbol(sym):
    """Futures sembolunu ccxt perpetual formatina getirir: "BNB/USDT:USDT".

    Panelin eski surumu Binance'in tam sembolune (BNBUSDT) bir de
    "/USDT:USDT" ekleyip .env'ye "BNBUSDT/USDT:USDT" yaziyordu. ccxt bu
    sembolu tanimadigi icin fiyat/pozisyon/emir cagrilarinin HEPSI hata
    veriyor ve bot hic islem acamiyordu. Kabul edilen bicimler:
    "BNB/USDT:USDT", "BNB/USDT", "BNBUSDT", "BNBUSDT/USDT:USDT".
    """
    s = (sym or '').strip().upper()
    if not s:
        return s
    pair = s.split(':', 1)[0]
    if '/' in pair and pair.split('/', 1)[1] != 'USDT':
        return s  # USDT disi (orn. USDC) - dokunma
    base = pair.split('/', 1)[0]
    if base.endswith('USDT') and len(base) > 4:
        base = base[:-4]
    return '{0}/USDT:USDT'.format(base) if base else s


class Config:
    """Bot ayarları"""

    # API anahtarları
    USE_TESTNET = os.getenv("USE_TESTNET", "true").lower() == "true"
    USE_BINANCE_TR = os.getenv("USE_BINANCE_TR", "false").lower() == "true"

    if USE_TESTNET:
        API_KEY = os.getenv("BINANCE_API_KEY_TESTNET", "")
        SECRET = os.getenv("BINANCE_SECRET_TESTNET", "")
    else:
        API_KEY = os.getenv("BINANCE_API_KEY", "")
        SECRET = os.getenv("BINANCE_SECRET", "")

    # İşlem ayarları
    SYMBOL = os.getenv("TRADING_SYMBOL", "BTC/USDT")
    GRID_LOWER = float(os.getenv("GRID_LOWER_PRICE", "44000"))
    GRID_UPPER = float(os.getenv("GRID_UPPER_PRICE", "50000"))
    # Varsayilanlar 180 gunluk BTCUSDT 15m backtest'ine gore secildi
    # (8 seviye / %6 aralik / %4 stop + trend filtresi). Bkz. backtest/run_backtest.py
    GRID_LEVELS = int(os.getenv("GRID_LEVELS", "8"))
    ORDER_AMOUNT = float(os.getenv("ORDER_AMOUNT_USDT", "50"))

    # Multi-level grid motoru (her seviyede bagimsiz pozisyon)
    MAX_GRID_POSITIONS = int(os.getenv("MAX_GRID_POSITIONS", "5"))
    GRID_MIN_PROFIT_PCT = float(os.getenv("GRID_MIN_PROFIT_PCT", "0.08"))
    GRID_STOP_LOSS_PCT = float(os.getenv("GRID_STOP_LOSS_PCT", "4.0"))
    # Grid pozisyonu en fazla bu kadar saat acik kalir; dolunca piyasa
    # fiyatindan kapatilir. 0 = sinirsiz.
    MAX_HOLD_HOURS = float(os.getenv("MAX_HOLD_HOURS", "24"))

    # --- Gecmis grafikten egitim (bot/history_trainer.py) ---
    # Bot gecmis grafigi parcalara bolup grid ayarlarini simule eder;
    # en iyi ayari uygular ve ogrenme modelini bu islemlerle egitir.
    HISTORY_TRAINING_ENABLED = os.getenv("HISTORY_TRAINING_ENABLED", "true").lower() == "true"
    HISTORY_TRAINING_APPLY = os.getenv("HISTORY_TRAINING_APPLY", "true").lower() == "true"
    HISTORY_TRAINING_INTERVAL_HOURS = float(os.getenv("HISTORY_TRAINING_INTERVAL_HOURS", "6"))
    HISTORY_MIN_DAYS = int(os.getenv("HISTORY_MIN_DAYS", "14"))
    HISTORY_MAX_DAYS = int(os.getenv("HISTORY_MAX_DAYS", "30"))
    HISTORY_SEGMENT_HOURS = float(os.getenv("HISTORY_SEGMENT_HOURS", "12"))
    HISTORY_MIN_TRADES = int(os.getenv("HISTORY_MIN_TRADES", "40"))

    # --- Diger botlardan alinan ozellikler (2026-12-21) ---
    # Limit (maker) giris: post-only emir, dolmazsa piyasa emri.
    MAKER_ENTRY_ENABLED = os.getenv("MAKER_ENTRY_ENABLED", "true").lower() == "true"
    MAKER_ENTRY_TIMEOUT_SEC = float(os.getenv("MAKER_ENTRY_TIMEOUT_SEC", "20"))
    MAKER_FALLBACK_MARKET = os.getenv("MAKER_FALLBACK_MARKET", "true").lower() == "true"
    # Hedef emri borsada (reduceOnly limit) - bot kapaliyken de calisir.
    EXCHANGE_TP_ENABLED = os.getenv("EXCHANGE_TP_ENABLED", "true").lower() == "true"
    # Zamana bagli hedef: "saat:oran" - oran 1 = tam adim, 0 = basa bas.
    ROI_TABLE = os.getenv("ROI_TABLE", "0:1,4:0.6,8:0.35,16:0")
    # Zararla biten stop sonrasi ayni yonde bu kadar dakika yeni islem yok.
    STOP_COOLDOWN_MINUTES = float(os.getenv("STOP_COOLDOWN_MINUTES", "120"))
    # Binance USDT-M maker komisyonu (post-only emirler). Egitim simulasyonu
    # maker giris/hedef aciksa maker ile taker'in ortalamasini kullanir
    # (stop ve sure dolumu kapanislari piyasa emridir).
    MAKER_FEE_RATE = float(os.getenv("MAKER_FEE_RATE", "0.0002"))
    # Trend durdurma: son TREND_PAUSE_LOOKBACK x 15dk'da fiyat >= MOVE_PCT
    # hareket ettiyse ve hareket "duz" ise (verimlilik >= ER) yeni acilis yok.
    # Egitim ER esigini (0 = kapali) kendisi secer.
    TREND_PAUSE_ER = float(os.getenv("TREND_PAUSE_ER", "0"))
    TREND_PAUSE_MOVE_PCT = float(os.getenv("TREND_PAUSE_MOVE_PCT", "1.5"))
    TREND_PAUSE_LOOKBACK = int(os.getenv("TREND_PAUSE_LOOKBACK", "16"))
    # Ani hareket: tek 15dk mumda >= SHOCK_PCT -> SHOCK_PAUSE_MINUTES yeni acilis yok.
    SHOCK_PCT = float(os.getenv("SHOCK_PCT", "1.5"))
    SHOCK_PAUSE_MINUTES = float(os.getenv("SHOCK_PAUSE_MINUTES", "30"))
    # Gunluk Telegram ozeti (UTC saat; 20 = Turkiye 23:00). -1 = kapali.
    DAILY_SUMMARY_HOUR_UTC = int(os.getenv("DAILY_SUMMARY_HOUR_UTC", "20"))
    # Coin tarayici (grid icin uygun coin onerileri).
    SCANNER_ENABLED = os.getenv("SCANNER_ENABLED", "true").lower() == "true"
    SCANNER_TOP_N = int(os.getenv("SCANNER_TOP_N", "40"))
    # Borsa komisyonu (Binance spot taker %0.10). 2 emir = %0.20.
    # Grid adimi bu esigin + MIN_PROFIT altinda kalirsa islem zarar eder.
    EXCHANGE_FEE_RATE = float(os.getenv("EXCHANGE_FEE_RATE", "0.001"))

    # Seviye bekleme suresi: basarisiz/pending bir emirden sonra ayni
    # grid seviyesine tekrar emir gonderilmez. Yoksa bekleyen emirler
    # birikir ve bakiye kilitlenir.
    GRID_LEVEL_COOLDOWN_SECONDS = float(os.getenv("GRID_LEVEL_COOLDOWN_SECONDS", "90"))

    # Dinamik grid
    DYNAMIC_GRID = os.getenv("DYNAMIC_GRID", "true").lower() == "true"
    GRID_PERCENT_RANGE = float(os.getenv("GRID_PERCENT_RANGE", "6.0"))
    # Grid toplam araligi bunun altina inmez. Dar grid (%1-2) backtest'te
    # komisyon + stop dongusu yuzunden hizla zarar ettirdi.
    GRID_MIN_RANGE_PCT = float(os.getenv("GRID_MIN_RANGE_PCT", "3.0"))
    VOLATILITY_LOOKBACK = int(os.getenv("VOLATILITY_LOOKBACK", "24"))

    # Risk yönetimi
    STOP_LOSS_PCT = float(os.getenv("STOP_LOSS_PERCENT", "2.5"))
    MAX_POSITION = float(os.getenv("MAX_POSITION_BTC", "0.02"))    # Futures icin toplam NOTIONAL (USD) limiti.
    # BTC limiti futures'ta anlamsizdir: kaldirac ile acilan pozisyonun
    # gercek riski notional tutaridir. 0 = limit yok (sadece MAX_GRID_POSITIONS).
    MAX_POSITION_USDT = float(os.getenv("MAX_POSITION_USDT", "0"))
    DAILY_LOSS_LIMIT = float(os.getenv("DAILY_LOSS_LIMIT_USDT", "25"))
    MAX_DAILY_TRADES = int(os.getenv("MAX_DAILY_TRADES", "20"))
    MAX_CONSECUTIVE_LOSSES = int(os.getenv("MAX_CONSECUTIVE_LOSSES", "3"))
    # Ardisik zarar limitine ulasinca verilecek mola (dk). Sonra sayac sifirlanir.
    CONSECUTIVE_LOSS_PAUSE_MINUTES = float(os.getenv("CONSECUTIVE_LOSS_PAUSE_MINUTES", "120"))

    # Kâr hedefi
    TAKE_PROFIT_PCT = float(os.getenv("TAKE_PROFIT_PERCENT", "1.2"))

    # AI stratejisi
    USE_TREND_FILTER = os.getenv("USE_TREND_FILTER", "true").lower() == "true"
    # Trend filtresi: fiyat EMA'nin threshold% altinda ve EMA dusuyorsa
    # yeni LONG acilmaz (tersi icin SHORT). 96 x 15m = 1 gun.
    TREND_EMA_PERIOD = int(os.getenv("TREND_EMA_PERIOD", "96"))
    TREND_THRESHOLD_PCT = float(os.getenv("TREND_THRESHOLD_PCT", "0.5"))
    TRADING_TIMEFRAME = os.getenv("TRADING_TIMEFRAME", "15m")
    RSI_PERIOD = int(os.getenv("RSI_PERIOD", "14"))
    RSI_OVERSOLD = int(os.getenv("RSI_OVERSOLD", "30"))
    RSI_OVERBOUGHT = int(os.getenv("RSI_OVERBOUGHT", "70"))

    # Adaptif ogrenme (bandit tabanli)
    ADAPTIVE_ENABLED = os.getenv("ADAPTIVE_ENABLED", "true").lower() == "true"
    ADAPTIVE_EXPLORATION = float(os.getenv("ADAPTIVE_EXPLORATION", "0.15"))

    # Online ML (perceptron benzeri)
    LEARNING_ENABLED = os.getenv("LEARNING_ENABLED", "true").lower() == "true"
    LEARNING_RATE = float(os.getenv("LEARNING_RATE", "0.01"))
    MIN_CONFIDENCE = float(os.getenv("MIN_CONFIDENCE", "55"))

    # Dashboard
    DASHBOARD_PORT = int(os.getenv("DASHBOARD_PORT", "5000"))
    DASHBOARD_ENABLED = os.getenv("DASHBOARD_ENABLED", "true").lower() == "true"

    # ---- Trailing stop / take-profit ----
    # Varsayilan KAPALI: backtest'te trailing grid kazancini her donemde dusurdu
    # (pozisyonlari bir sonraki seviyeye ulasmadan kapatiyor).
    TRAILING_ENABLED = os.getenv("TRAILING_ENABLED", "false").lower() == "true"
    TRAILING_STOP_PCT = float(os.getenv("TRAILING_STOP_PERCENT", "1.0"))
    TRAILING_ACTIVATION_PCT = float(os.getenv("TRAILING_ACTIVATION_PERCENT", "0.3"))
    # Trail stop en kotu ihtimalle komisyon + bu kadar NET kar kilitler (%).
    TRAILING_MIN_PROFIT_PCT = float(os.getenv("TRAILING_MIN_PROFIT_PERCENT", "0.15"))
    MULTI_TP_ENABLED = os.getenv("MULTI_TP_ENABLED", "false").lower() == "true"

    # ---- Kelly criterion (pozisyon boyutlandirma) ----
    KELLY_ENABLED = os.getenv("KELLY_ENABLED", "false").lower() == "true"
    KELLY_FRACTION = float(os.getenv("KELLY_FRACTION", "0.25"))
    KELLY_MAX_CAP_PCT = float(os.getenv("KELLY_MAX_CAP_PCT", "0.15"))
    KELLY_MIN_AMOUNT = float(os.getenv("KELLY_MIN_AMOUNT", "5.0"))

    # ---- Order book analizi ----
    ORDERBOOK_ENABLED = os.getenv("ORDERBOOK_ENABLED", "true").lower() == "true"
    ORDERBOOK_DEPTH = int(os.getenv("ORDERBOOK_DEPTH", "20"))
    ORDERBOOK_IMBALANCE_THRESHOLD = float(os.getenv("ORDERBOOK_IMBALANCE_THRESHOLD", "0.2"))
    # --- STRATEJI: 'trend' (kanal kirilimi + ATR iz suren stop) veya 'grid' ---
    # 1 yillik testte grid tum ayarlarda zarar etti, trend kurali karda kaldi.
    TRADING_STRATEGY = os.getenv("TRADING_STRATEGY", "trend").strip().lower()
    TREND_CHANNEL_BARS = int(os.getenv("TREND_CHANNEL_BARS", "20"))
    # Stop mesafesi (ATR kati). 2.5 + 15 dk guncelleme: 1 yillik 15dk testte
    # 3 coin ort. +%35 (2.0 + saatlik: +%24.5); her k'da 15 dk saatlikten iyi.
    TREND_ATR_MULT = float(os.getenv("TREND_ATR_MULT", "2.5"))
    # Iz suren stop saat icinde de bu kadar dakikada bir (kapanan alt-mumla)
    # yukari cekilir. 60 = sadece saatlik mum kapanisinda.
    TREND_TRAIL_MINUTES = int(os.getenv("TREND_TRAIL_MINUTES", "15"))
    # Fiyat girisin bu kadar ATR ilerisine gelince stop basabasa (giris +
    # komisyon) cekilir. 0 = kapali. Testte kazanci degistirmiyor (2 ATR),
    # karli islemin zarara donmesini engelliyor; 1-1.5 ATR kazanci dusuruyor.
    TREND_BREAKEVEN_ATR = float(os.getenv("TREND_BREAKEVEN_ATR", "2.0"))
    # Kar kilidi: kar (15dk kapanisa gore) LOCK_AFTER x ATR'yi gecince stop en az
    # giris + LOCK_PCT x kar olur (%50 = giris ile fiyatin ortasi). 1 yillik test:
    # ETH/BTC/SOL ort +%53.5 (kilitsiz +%35.4, iki yarida ve 3 coinde de iyi);
    # ayar secilirken bakilmayan 6 coinde -%3.8 (kilitsiz -%8.8, 5/6 coinde iyi).
    # Kilidi hemen (her karda) koymak: -%48 / -%58. 0 = kapali.
    TREND_LOCK_PCT = float(os.getenv("TREND_LOCK_PCT", "0.5"))
    TREND_LOCK_AFTER_ATR = float(os.getenv("TREND_LOCK_AFTER_ATR", "2.25"))
    # Kar hedefi: fiyat girisin bu yuzdesi kadar kara gelince pozisyon kapanir.
    # 1 yillik test: %8 hedef ETH/BTC/SOL ort +%62.3 (hedefsiz +%53.5), iki yarida
    # ve 3 coinde de iyi; bakilmayan 6 coinde +%7.8 (hedefsiz -%3.8). %3/%5 kotu.
    # 0 = kapali.
    TREND_TAKE_PROFIT_PCT = float(os.getenv("TREND_TAKE_PROFIT_PCT", "8"))
    TREND_ATR_PERIOD = int(os.getenv("TREND_ATR_PERIOD", "14"))
    TREND_TIMEFRAME = os.getenv("TREND_TIMEFRAME", "1h")
    # Pozisyon buyuklugu (notional, USDT). 0 = grid emir buyuklugu x kaldirac.
    # Bakiyenin TREND_MAX_EXPOSURE katini asmaz (~1x efektif risk).
    TREND_NOTIONAL_USDT = float(os.getenv("TREND_NOTIONAL_USDT", "0"))
    # Pozisyon = bakiye x TREND_EXPOSURE (para eklenince pozisyon da buyur).
    # 1.2 = 21$ bakiyede ~25$ pozisyon. Test (ETH 1 yil): 1x +%29 (dusus %18),
    # 2x +%38 (%34), 3x +%24 (%48), 5x -%35 (%79).
    TREND_EXPOSURE = float(os.getenv("TREND_EXPOSURE", "1.2"))
    TREND_MAX_LEVERAGE = int(os.getenv("TREND_MAX_LEVERAGE", "10"))
    # Coin sepeti: ana coin (FUTURES_SYMBOL) + buradaki digerleri ayni kuralla
    # ayni anda islenir, pozisyon buyuklugu coin sayisina bolunur.
    # 1 yillik test (komisyon dahil): sadece BTC +%52, gunde 0.9 islem, islemsiz
    # gun 100/365; BTC+ETH+SOL +%58.5, gunde 2.5 islem, islemsiz gun 41/365.
    # Bos = sadece ana coin.
    TREND_SYMBOLS = [normalize_futures_symbol(s) for s in
                     os.getenv("TREND_SYMBOLS", "BTC/USDT:USDT,ETH/USDT:USDT,SOL/USDT:USDT").split(",")
                     if s.strip()]
    # Bir coinin Binance minimum emri kendi payinin bu katindan buyukse o coin
    # islem acmaz (kucuk bakiyede pozisyon minimuma sisip riski katlamasin).
    TREND_MIN_SIZE_TOLERANCE = float(os.getenv("TREND_MIN_SIZE_TOLERANCE", "2.0"))
    # Guvenlik (islem K/Z'sinden): toplam dusus limiti -> mola; gunluk zarar limiti
    TREND_MAX_DRAWDOWN_PCT = float(os.getenv("TREND_MAX_DRAWDOWN_PCT", "35"))
    TREND_DD_PAUSE_HOURS = float(os.getenv("TREND_DD_PAUSE_HOURS", "24"))
    # Gunluk islem zarari bakiyenin bu yuzdesine ulasinca gun sonuna (UTC) kadar
    # yeni pozisyon yok. 0 = kapali (kullanici istegi: zarardan sonra durmasin).
    # Buyuk dusus korumasi (TREND_MAX_DRAWDOWN_PCT) acik kalir.
    TREND_DAILY_LOSS_PCT = float(os.getenv("TREND_DAILY_LOSS_PCT", "0"))
    # --- DCA BOTU (bot/dca_mode.py) ---
    # Grafik trendinin yonunde kisa geri cekilmede alir, fiyat ters gittikce esit
    # ekler, ortalamanin %2 ilerisinde hepsini kapatir. Acikken TRADING_STRATEGY'ye
    # BAKILMAZ: 1 saatlik trend kurali yeni islem acmaz, ondan kalan pozisyonlar
    # kendi stopuyla kapanana kadar yonetilir. Eski kurala donus: DCA_ENABLED=false
    DCA_ENABLED = os.getenv("DCA_ENABLED", "true").strip().lower() == "true"
    # 2026-12-28 kullanici onayiyla ETH 7. coin (Binance'te en kucuk emri 20$; emirleri 20$ olur).
    # Gercek kodla 16 pencere, tasfiye dahil, pencere 1-15: kotu/tipik/iyi 69/123/268$
    # (6 coinle 61/94/257$); zararli pencere 6/15 (ayni), en kotu dusus %73 (%72);
    # 16 pencerenin 11'inde, son 6'sinin hepsinde 6 coinden iyi. Geri almak: DCA_SYMBOLS=SOL,BNB,XRP,DOGE,ADA,AVAX
    DCA_SYMBOLS = [normalize_futures_symbol(s) for s in
                   os.getenv("DCA_SYMBOLS", "SOL,BNB,XRP,DOGE,ADA,AVAX,ETH").split(",") if s.strip()]
    # Giris esigi: yukari trendde RSI bunun altina inince LONG, asagi trendde
    # ustune cikinca SHORT. 2026-12-26 kullanici onayiyla 35/65'ten 40/60'a
    # (daha sik islem; testte en kotu dusus %27'den %46'ya cikti). 2026-12-28 kullanicinin
    # secimiyle 42/58'e. Gercek kodla 7 coin, 3 kat, 16 pencere, tasfiye dahil: kotu/tipik/iyi
    # 60/117/546$ (40/60: 49/121/619$); zararli 6/16 ve en kotu dusus %83 (ikisi de ayni);
    # tasfiye yok; gunde 4,7 kapanan islem (4,5). 45/55 16 pencerenin 2'sinde, 48/52 1'inde
    # hesabi sifirladi. Geri almak icin sunucu .env: DCA_RSI_LOW=40, DCA_RSI_HIGH=60
    DCA_RSI_LOW = float(os.getenv("DCA_RSI_LOW", "42"))
    DCA_RSI_HIGH = float(os.getenv("DCA_RSI_HIGH", "58"))
    DCA_EXTRA_ORDERS = int(os.getenv("DCA_EXTRA_ORDERS", "5"))
    DCA_STEP_PCT = float(os.getenv("DCA_STEP_PCT", "4"))
    DCA_TAKE_PROFIT_PCT = float(os.getenv("DCA_TAKE_PROFIT_PCT", "2"))
    # Bir emrin tutari = bakiye / DCA_DIVISOR (Binance'in en kucuk emrinden kucuk olmaz)
    # Tum pozisyonlarin toplami bakiyenin DCA_MAX_EXPOSURE katini asacaksa yeni emir verilmez.
    # 2026-12-27 kullanici onayiyla once bakiye/18 ve 1 kattan bakiye/12 ve 1,5 kata, ayni gun
    # kullanicinin secimiyle bakiye/7,2 ve 2,5 kata (Binance kaldiraci 5x, asagida); 2026-12-28
    # kullanicinin secimiyle ("daha riskli") bakiye/6 ve 3 kata.
    # Gercek kodla 7 coin (ETH dahil), 16 pencere, Binance tasfiyesi dahil: kotu/tipik/iyi
    # 49/121/619$, ortalama 235$ (2,5 katta 70/125/443$, 210,5$); zararli pencere 6/16 (ayni),
    # tipik dusus %61, en kotu %83 (2,5 katta %73); tasfiye olmadi. 30 gunluk donemlerin %3,6'sinda
    # bakiye yariya indi (2,5 katta %1). 3,6 kat 16 pencerenin 2'sinde, 5 kat 7'sinde hesabi sifirladi.
    # Geri almak icin sunucu .env: DCA_DIVISOR=7.2, DCA_MAX_EXPOSURE=2.5
    DCA_DIVISOR = float(os.getenv("DCA_DIVISOR", "6"))
    DCA_MAX_EXPOSURE = float(os.getenv("DCA_MAX_EXPOSURE", "3"))
    # Acil stop ilk fiyattan bu kadar uzakta borsada durur (bot/sunucu olurse diye).
    # Testte %25-40 sonucu belirgin kotulestirdi, %50 degistirmedi.
    DCA_STOP_PCT = float(os.getenv("DCA_STOP_PCT", "50"))
    DCA_MIN_EQUITY = float(os.getenv("DCA_MIN_EQUITY", "15"))
    # Binance'teki kaldirac ayari yalniz teminat icindir; pozisyonu buyutmez (pozisyonu
    # DCA_MAX_EXPOSURE sinirlar). 2026-12-27 kullanici onayiyla 3x'ten 5x'e; 2026-12-28 kullanicinin
    # secimiyle 10x'e: ayni pozisyon icin Binance yarisi kadar teminat ayirir. Cross teminatta tasfiye
    # noktasi kaldiraca degil pozisyonlarin toplamina bagli; testin sonucu degismez.
    # Coin basina yeni islemin ilk emrinden once ayarlanir. Geri almak: DCA_LEVERAGE=5
    DCA_LEVERAGE = int(os.getenv("DCA_LEVERAGE", "10"))
    # Yuvarlak masa (bot/council.py) giris kararini her zaman verir. Bu anahtar yalniz
    # haber/forum toplayicisini (bot/market_feed.py) kapatir; islemleri etkilemez.
    COUNCIL_FEED_ENABLED = os.getenv("COUNCIL_FEED_ENABLED", "true").strip().lower() == "true"
    # Komisyon: Binance USDⓈ-M normal hesap taker %0.05. BNB ile odeme
    # acikken ve futures cuzdaninda BNB varken %10 indirimli (%0.045).
    FUTURES_TAKER_FEE = float(os.getenv("FUTURES_TAKER_FEE", "0.0005"))
    BNB_FEE_BURN = os.getenv("BNB_FEE_BURN", "true").lower() == "true"
    # Emir duvari yeni acilisi engellesin mi (simetrik). Varsayilan kapali:
    # tek tarafli engel botu short'a kaydiriyordu.
    ORDERBOOK_BLOCK_ENTRIES = os.getenv("ORDERBOOK_BLOCK_ENTRIES", "false").lower() == "true"
    ORDERBOOK_BLOCK_STRENGTH = float(os.getenv("ORDERBOOK_BLOCK_STRENGTH", "0.5"))

    # ---- Websocket ----
    WEBSOCKET_ENABLED = os.getenv("WEBSOCKET_ENABLED", "false").lower() == "true"

    # ---- Coklu sembol ----
    MULTI_SYMBOL_ENABLED = os.getenv("MULTI_SYMBOL_ENABLED", "false").lower() == "true"
    TRADING_SYMBOLS = os.getenv("TRADING_SYMBOLS", "BTC/USDT").split(",")

    # ---- Metrikler ----
    METRICS_ENABLED = os.getenv("METRICS_ENABLED", "true").lower() == "true"
    RISK_FREE_RATE = float(os.getenv("RISK_FREE_RATE", "0.0"))

    # ---- API key sifreleme ----
    SECRET_ENCRYPTION_ENABLED = os.getenv("SECRET_ENCRYPTION_ENABLED", "false").lower() == "true"

    # ---- Max drawdown limiti (enforce) ----
    MAX_DRAWDOWN_PCT = float(os.getenv("MAX_DRAWDOWN_PERCENT", "15"))
    DRAWDOWN_PAUSE_MINUTES = int(os.getenv("DRAWDOWN_PAUSE_MINUTES", "60"))
    EQUITY_PEAK_TRACKING = os.getenv("EQUITY_PEAK_TRACKING", "true").lower() == "true"

    # ---- Slippage / spread korumasi ----
    SLIPPAGE_ENABLED = os.getenv("SLIPPAGE_ENABLED", "true").lower() == "true"
    MAX_SLIPPAGE_PCT = float(os.getenv("MAX_SLIPPAGE_PERCENT", "0.15"))
    MAX_SPREAD_PCT = float(os.getenv("MAX_SPREAD_PERCENT", "0.25"))

    # ---- Circuit breaker ----
    CIRCUIT_BREAKER_ENABLED = os.getenv("CIRCUIT_BREAKER_ENABLED", "true").lower() == "true"
    CB_ERROR_THRESHOLD = int(os.getenv("CB_ERROR_THRESHOLD", "5"))
    CB_WINDOW_SECONDS = int(os.getenv("CB_WINDOW_SECONDS", "300"))
    CB_COOLDOWN_SECONDS = int(os.getenv("CB_COOLDOWN_SECONDS", "300"))

    # ---- OCO / partial close ----
    OCO_ENABLED = os.getenv("OCO_ENABLED", "true").lower() == "true"
    # Varsayilan KAPALI: backtest'te dogrulanmadi; kucuk hesapta Binance min lot
    # nedeniyle zaten cogu zaman uygulanamaz.
    PARTIAL_CLOSE_ENABLED = os.getenv("PARTIAL_CLOSE_ENABLED", "false").lower() == "true"
    PARTIAL_CLOSE_LEVELS = os.getenv("PARTIAL_CLOSE_LEVELS", "1.0:0.4,2.0:0.35,3.5:0.25")

    # ---- indikatorler ----
    ATR_ENABLED = os.getenv("ATR_ENABLED", "true").lower() == "true"
    ATR_PERIOD = int(os.getenv("ATR_PERIOD", "14"))
    MACD_ENABLED = os.getenv("MACD_ENABLED", "true").lower() == "true"
    MACD_FAST = int(os.getenv("MACD_FAST", "12"))
    MACD_SLOW = int(os.getenv("MACD_SLOW", "26"))
    MACD_SIGNAL = int(os.getenv("MACD_SIGNAL", "9"))
    BOLLINGER_ENABLED = os.getenv("BOLLINGER_ENABLED", "true").lower() == "true"
    BOLLINGER_PERIOD = int(os.getenv("BOLLINGER_PERIOD", "20"))
    BOLLINGER_STD = float(os.getenv("BOLLINGER_STD", "2.0"))
    VWAP_ENABLED = os.getenv("VWAP_ENABLED", "true").lower() == "true"

    # ---- Multi-timeframe confluence ----
    MTF_ENABLED = os.getenv("MTF_ENABLED", "false").lower() == "true"
    MTF_TIMEFRAMES = os.getenv("MTF_TIMEFRAMES", "15m,1h,4h").split(",")
    MTF_MIN_CONSENSUS = int(os.getenv("MTF_MIN_CONSENSUS", "2"))
    MTF_MIN_CONFIDENCE = float(os.getenv("MTF_MIN_CONFIDENCE", "60"))

    # ---- Audit trail ----
    AUDIT_ENABLED = os.getenv("AUDIT_ENABLED", "true").lower() == "true"
    AUDIT_DIR = os.getenv("AUDIT_DIR", "data/audit")
    HEALTH_ENABLED = os.getenv("HEALTH_ENABLED", "true").lower() == "true"

    # ---- Prometheus / Grafana ----
    PROMETHEUS_ENABLED = os.getenv("PROMETHEUS_ENABLED", "true").lower() == "true"
    PROMETHEUS_PORT = int(os.getenv("PROMETHEUS_PORT", "5000"))
    GRAFANA_ENABLED = os.getenv("GRAFANA_ENABLED", "false").lower() == "true"
    GRAFANA_URL = os.getenv("GRAFANA_URL", "http://localhost:3000")
    GRAFANA_API_KEY = os.getenv("GRAFANA_API_KEY", "")

    # ---- Binance Futures (kaldiracli) ----
    FUTURES_ENABLED = os.getenv("FUTURES_ENABLED", "false").lower() == "true"
    FUTURES_SYMBOL = normalize_futures_symbol(
        os.getenv("FUTURES_SYMBOL", "BTC/USDT:USDT"))
    # Coin secimi: dashboard'dan secilen sembol listesi (virgulle ayrilir).
    # Her biri ccxt perpetual formatinda olmali, orn. "ETH/USDT:USDT".
    # BOS string ise Binance'in PERPETUAL sembol listesinden otomatik
    # secilir (fiyat/balancesa gore uygun olanlar).
    FUTURES_SYMBOLS = [normalize_futures_symbol(s) for s in
                        os.getenv("FUTURES_SYMBOLS", "").split(",")
                        if s.strip()]
    LEVERAGE = int(os.getenv("LEVERAGE", "1"))
    MAX_LEVERAGE = int(os.getenv("MAX_LEVERAGE", "3"))
    MARGIN_MODE = os.getenv("MARGIN_MODE", "cross")          # cross | isolated
    ISOLATED_MARGIN_PCT = float(os.getenv("ISOLATED_MARGIN_PCT", "10"))
    # Likidasyona mesafe bunun altindaysa YENI acilis yapilmaz. 30 cok yuksekti:
    # 3x kaldiracta ilk pozisyondan sonra mesafe ~%30'a dusuyor ve bot bir daha
    # hic islem acamiyordu. Koruyucu stop (%6) ve zorla kapatma (%10) ayrica var.
    LIQUIDATION_BUFFER_PCT = float(os.getenv("LIQUIDATION_BUFFER_PCT", "15"))
    MIN_MARGIN_USDT = float(os.getenv("MIN_MARGIN_USDT", "10"))

    # ---- Pozisyon guvenligi (futures) ----
    # Likidasyona mesafe bu yuzdenin ALTINA inerse pozisyonlar ZORLA kapatilir.
    # (LIQUIDATION_BUFFER_PCT altinda sadece yeni acilis engellenir.)
    LIQUIDATION_CLOSE_PCT = float(os.getenv("LIQUIDATION_CLOSE_PCT", "10"))
    # Borsa tarafi koruyucu STOP_MARKET (bot cokse bile calisir).
    # Ortalama giris fiyatindan yuzde mesafe.
    PROTECTIVE_STOP_ENABLED = os.getenv("PROTECTIVE_STOP_ENABLED", "true").lower() == "true"
    PROTECTIVE_STOP_PCT = float(os.getenv("PROTECTIVE_STOP_PCT", "6.0"))
    PROTECTIVE_STOP_CHECK_SECONDS = float(os.getenv("PROTECTIVE_STOP_CHECK_SECONDS", "30"))
    # Grid stop-loss sonrasi yeni acilis yapilmayacak sure (stop dongusunu onler)
    GRID_STOP_COOLDOWN_SECONDS = float(os.getenv("GRID_STOP_COOLDOWN_SECONDS", "1800"))
    # Acil durdurmada acik pozisyonlari da kapat
    EMERGENCY_CLOSE_POSITIONS = os.getenv("EMERGENCY_CLOSE_POSITIONS", "true").lower() == "true"

    # ---- Funding Rate / Open Interest ----
    FUNDING_ENABLED = os.getenv("FUNDING_ENABLED", "true").lower() == "true"
    FUNDING_EXTREME_PCT = float(os.getenv("FUNDING_EXTREME_PERCENT", "0.05"))
    FUNDING_LOOKBACK = int(os.getenv("FUNDING_LOOKBACK", "8"))
    OPEN_INTEREST_ENABLED = os.getenv("OPEN_INTEREST_ENABLED", "true").lower() == "true"

    # ---- LLM piyasa analizi ----
    LLM_ENABLED = os.getenv("LLM_ENABLED", "false").lower() == "true"
    LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai")       # openai | anthropic | ollama
    LLM_API_KEY = os.getenv("LLM_API_KEY", "")
    LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
    LLM_BASE_URL = os.getenv("LLM_BASE_URL", "")
    LLM_INTERVAL_MINUTES = int(os.getenv("LLM_INTERVAL_MINUTES", "60"))
    LLM_TIMEOUT = int(os.getenv("LLM_TIMEOUT", "30"))
    LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "1200"))
    LLM_MIN_CONFIDENCE = float(os.getenv("LLM_MIN_CONFIDENCE", "60"))
    LLM_CACHE_TTL = int(os.getenv("LLM_CACHE_TTL", "3600"))
    LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.3"))

    @classmethod
    def validate(cls):
        """Ayarları kontrol et"""
        errors = []

        # Demo modda API key gerekmez
        if not cls.USE_TESTNET and (not cls.API_KEY or not cls.SECRET):
            errors.append("API anahtarları eksik! .env dosyasını kontrol et.")

        if cls.GRID_LOWER >= cls.GRID_UPPER:
            errors.append("GRID_LOWER, GRID_UPPER'dan küçük olmalı!")

        if cls.GRID_LEVELS < 2:
            errors.append("GRID_LEVELS en az 2 olmalı!")

        # Binance MIN_NOTIONAL = 5 USDT. Altinda emir gonderilemez.
        # Miktar bu degerin uzerine otomatik yukseltilir, gonderilemez degil.
        if cls.ORDER_AMOUNT < 5:
            errors.append("ORDER_AMOUNT_USDT en az 5 olmalı (Binance minimum)!")

        if errors:
            for e in errors:
                print(f"[HATA] {e}")
            return False
        return True


# Test
if __name__ == "__main__":
    if Config.validate():
        print("✅ Konfigürasyon geçerli")
        print(f"📊 Mod: {'TESTNET' if Config.USE_TESTNET else 'GERÇEK'}")
        print(f"💱 Sembol: {Config.SYMBOL}")
        print(f"📈 Grid: {Config.GRID_LOWER} - {Config.GRID_UPPER} ({Config.GRID_LEVELS} seviye)")
