# 🚀 BTC Grid Trading Bot

**Para kazanma odaklı, otomatik Bitcoin alım-satım botu + canlı dashboard.**

AI destekli (RSI + Trend + Dinamik Grid) strateji kullanarak BTC/USDT paritesinde düzenli kâr elde etmeyi hedefler.

---

## ⚠️ ÖNEMLİ UYARI

> **Hiçbir bot günlük kâr garantisi vermez.** Kripto piyasası volatildir, kayıp riski her zaman vardır. Sadece kaybetmeyi göze aldığın parayı kullan.

---

## 🧪 Backtest (gerçek veri) ve varsayılan strateji

```bash
cd app
python backtest/run_backtest.py --symbol BTC/USDT:USDT --days 60 --margin 10 --leverage 3 --balance 100
```

Backtest, canlı botla **aynı** `GridEngine` kodunu gerçek Binance mumlarıyla çalıştırır (API anahtarı gerekmez).
Varsayılanlar 180 günlük BTCUSDT 15m verisinin üç ayrı 60 günlük döneminde test edildi:

| Ayar | Dönem 1 (BTC +%24) | Dönem 2 (+%5) | Dönem 3 (−%42) |
|---|---|---|---|
| 8 seviye / %6 / stop %4 + trend filtresi (**varsayılan**) | +%9.5 (DD %7.7) | +%18.3 (DD %6.2) | +%6.8 (DD %20.5) |
| Aynısı, trend filtresi yok | −%0.2 | +%24.2 | −%17.0 |
| Eski varsayılan (%1.2 aralık / 10 seviye) | işlem yok | işlem yok | işlem yok |

(100 USDT bakiye, seviye başı 10 USDT margin, 3x kaldıraç, %0.05 komisyon.)
**Geçmiş sonuçlar gelecekteki kazancı garanti etmez.** Binance minimum emir büyüklüğü küçük
hesaplarda gerçek pozisyonu backtest'tekinden büyük yapabilir.

Önemli ayarlar: `USE_TREND_FILTER`, `TREND_EMA_PERIOD`, `GRID_MIN_RANGE_PCT`, `PROTECTIVE_STOP_PCT`,
`LIQUIDATION_CLOSE_PCT`, `CONSECUTIVE_LOSS_PAUSE_MINUTES`, `EMERGENCY_CLOSE_POSITIONS` (bkz. `.env.example`).

---

## 🖥️ Dashboard (NEREDE İZLE?

**Canlı:** https://emrahkadi.com

Giriş gerekir — kullanıcı adı ve şifre `.env` dosyasında `DASHBOARD_USER` /
`DASHBOARD_PASS` olarak tanımlıdır (`.env` repoya girmez).

Yerel geliştirme:

```
http://127.0.0.1:5000
```

**Dashboard'da görebileceklerin:**

| Bölüm | İçerik |
|---|---|
| **Fiyat** | Güncel BTC fiyatı + grafik |
| **Bakiye** | Anlık bakiye, başlangıçla karşılaştırma |
| **Kâr / Zarar** | Gerçek zamanlı kâr durumu |
| **Win Rate** | Kazanan işlem oranı + günlük işlem sayısı |
| **Sinyal** | BUY / SELL / HOLD + RSI + Trend |
| **Pozisyon** | Açık pozisyon detayı |
| **Risk Yönetimi** | Kayıp limiti, işlem limiti, ardışık kayıp çubukları |
| **Grid Ayarları** | Dinamik grid aralığı, seviye sayısı, volatilite |
| **İşlem Geçmişi** | Tüm alım-satım kayıtları + kâr/zarar |
| **Canlı Log** | Saniyede güncellenen bot logları |

**Butonlar:** ▶ Başlat · ⏸ Duraklat · ⏹ Durdur

---

## 🚀 Hızlı Başlangıç

### 1. Kurulum
```bash
cd c:\Users\PIT 170\btc-trading-bot
python -m pip install -r requirements.txt
python -m pip install flask
```

### 2. `.env` Oluştur
```bash
Copy-Item .env.example .env
```

### 3. Pre-flight Kontrol (HER ZAMAN ÇALIŞTIR)
```bash
python preflight.py
```
Binance bağlantısını, API anahtarını, bakiyeyi, risk ayarlarını kontrol eder.
**Hata varsa canlı moda geçme!**

### 4. Mod Seç

| Mod | Komut | Ne Yapar | Risk |
|---|---|---|---|
| **demo** | `python run_bot.py --mode demo` | Tamamen simülasyon | ❌ Risk yok |
| **paper** | `python run_bot.py --mode paper` | **Gerçek fiyat** + sanal para | ❌ Risk yok |
| **live** | `python run_bot.py --mode live` | Gerçek para | ⚠️ **GERÇEK PARA** |

Tarayıcıda aç: **http://127.0.0.1:5000**

### 5. Canlı Moda Geçiş (4 Aşama)

```
1. DEMO   → Kodun çalıştığını doğrula          (5 dakika)
2. PAPER  → Gerçek fiyatla strateji test et     (1-2 hafta)
3. TESTNET→ Binance testnet API ile test et     (1 hafta)
4. LIVE   → Gerçek para, KÜÇÜK tutar ile        (sürekli izle)
```

**Her aşamayı atlamadan!** Her aşamada dashboard'dan izle.

---

## 🛡️ Canlı Mod Güvenlik Katmanı

| Koruma | Açıklama |
|---|---|
| **İnteraktif onay** | `live` modda başlatmadan önce sorar (`--yes` ile atlanır) |
| **Pre-flight kontrol** | Bakiye/limit/bağlantı doğrulanır, hata varsa başlamaz |
| **Precision kontrolü** | Miktar/fiyat lot yapısına yuvarlanır |
| **Min emir kontrolü** | Binance'in 5 USDT / min BTC kuralı uygulanır |
| **Bakiye kontrolü** | Emir gönderilmeden önce yeterlilik doğrulanır |
| **Restart mutabakatı** | Bot açılışında açık emirler iptal edilir |
| **🚨 ACİL DURDURMA** | Dashboard'daki buton tüm emirleri iptal eder |

### Dashboard Butonları
| Buton | Etki |
|---|---|
| ▶ Başlat | Botu çalıştırır |
| ⏸ Duraklat | Duraklatır (pozisyon korunur) |
| ⏹ Durdur | Botu kapatır |
| 🚨 ACİL DURDUR | **Tüm emirleri iptal eder** + botu durdurur |

---

## 🧠 Strateji (3 Katmanlı)

### Katman 1: Dinamik Grid
- Volatiliteye göre otomatik grid aralığı hesaplanır
- **Düşen trendde** grid aşağı kayar (al fırsatı)
- **Yükselen trendde** grid yukarı kayar (sat fırsatı)
- Grid seviyeleri her 30 saniyede güncellenir

### Katman 2: Trend Tespiti
- MA(9) vs MA(21) karşılaştırması
- 21 mumluk %1 değişim filtresi
- Sonuç: `YUKSELEN` / `DUSEN` / `YATAY`

### Katman 3: RSI Sinyalleri
- RSI(14) hesaplanır
- `< 30` → Aşırı satım → **AL**
- `> 70` → Aşırı alım → **SAT**
- Grid konumu ile birleştirilir (birleşik sinyal)

---

## 🛡️ Risk Yönetimi (Otomatik)

| Koruma | Varsayılan | Açıklama |
|---|---|---|
| **Stop-Loss** | %2.5 | Pozisyon zararda otomatik kapanır |
| **Take-Profit** | %1.2 | Kâr hedefinde otomatik kapanır |
| **Kâr Koruma** | %0.8 | Küçük kârda pozisyon güvenliğe alınır |
| **Günlük Kayıp Limiti** | 25 USDT | Aşılırsa bot durur |
| **Günlük İşlem Limiti** | 20 | Aşılırsa bot durur |
| **Ardışık Kayıp** | 3 | 3 üst üste zararda durur |
| **Max Pozisyon** | 0.02 BTC | Limit aşılırsa işlem yapılmaz |
| **Bakiye Kontrolü** | ✓ | Yetersiz bakiyede emir gönderilmez |

---

## 📁 Proje Yapısı

```
btc-trading-bot/
├── run_bot.py              # ⭐ Ana giriş noktası (dashboard entegrasyonlu)
├── demo_main.py            # Eski demo bot
├── main.py                 # Gerçek borsa botu (eski)
├── config.py               # Ayarlar (.env'den okur)
├── requirements.txt
├── .env.example            # API anahtarı şablonu
│
├── bot/
│   ├── market_analyzer.py  # 🧠 AI: RSI, trend, dinamik grid
│   ├── risk_manager.py     # 🛡️ Risk kuralları
│   ├── demo_exchange.py    # 🎮 API'siz simülasyon borsası
│   ├── exchange.py         # 🔗 Binance API bağlantısı
│   ├── strategy.py         # Grid hesaplama
│   └── logger.py           # Renkli loglama
│
├── dashboard/
│   └── server.py           # 📊 Flask dashboard + REST API
│
├── backtest/
│   └── backtester.py       # 🧪 Geçmiş veriyle test
│
└── logs/                   # Günlük log dosyaları
```

---

## ⚙️ Ayarlar (`.env`)

```env
# Mod
USE_TESTNET=true

# Grid
DYNAMIC_GRID=true
GRID_PERCENT_RANGE=6.0
GRID_LEVELS=10
ORDER_AMOUNT_USDT=50

# Risk
STOP_LOSS_PERCENT=2.5
TAKE_PROFIT_PERCENT=1.2
DAILY_LOSS_LIMIT_USDT=25
MAX_DAILY_TRADES=20
MAX_CONSECUTIVE_LOSSES=3

# AI
RSI_PERIOD=14
RSI_OVERSOLD=30
RSI_OVERBOUGHT=70
TRADING_TIMEFRAME=15m
```

---

## 🔌 Dashboard API

| Endpoint | Açıklama |
|---|---|
| `GET /` | Dashboard arayüzü |
| `GET /api/status` | Anlık bot durumu (JSON) |
| `GET /api/trades` | İşlem geçmişi |
| `GET /api/logs` | Son loglar |
| `POST /api/control/start` | Botu başlat |
| `POST /api/control/pause` | Duraklat |
| `POST /api/control/stop` | Durdur |

---

## 📈 Demo Mod Nasıl Çalışır?

Demo mod **gerçekçi bir simülasyondur**:
- Rastgele yürüyüş fiyat modeli (ort. %0.35 standart sapma)
- 100 mumluk geçmiş veri üretimi (analiz için)
- Limit emir %0.5 yakınlıkta gerçekleşir
- Slippage simülasyonu
- Gerçek borsa mantığıyla aynı risk kuralları

---

## 🔑 Gerçek Hesaba Geçiş

1. **Binance API anahtarı al** (Gelişmiş API izni olmadan başla!)
2. `.env.example` → `.env` olarak kopyala
3. Anahtarları yapıştır, `USE_TESTNET=true` ile başla
4. **En az 1 hafta testnet** çalıştır, kârlılığı doğrula
5. `USE_TESTNET=false` ile gerçek hesaba geç (küçük sermaye ile!)

> ⚠️ API anahtarına **para çekme izni verme**. Sadece işlem izni yeterli.

---

## 📝 Yapılacaklar (Sıradaki Aşamalar)

- [ ] Multi-timeframe analiz (5m + 1h + 4h)
- [ ] Trailing stop-loss
- [ ] Telegram bildirimleri
- [ ] Veritabanı ile kalıcı işlem geçmişi
- [ ] Backtest sonuçları için web arayüzü

---

## 📝 Lisans

MIT — Kendi riskinle kullan.

---

**Son Güncelleme:** 2026-12-15
