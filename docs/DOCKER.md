# Docker + Prometheus + Grafana Kurulumu

## 1. Gereksinimler

Docker Desktop kurulu olmalı:
https://www.docker.com/products/docker-desktop/

Kontrol:
```bash
docker --version
docker compose version
```

## 2. Hızlı Başlatma

```bash
cd "c:\Users\PIT 170\btc-trading-bot"

# .env dosyan hazır olmalı (API anahtarları, Telegram token vs.)
# Docker Compose ile tüm stack'i başlat
docker compose up -d

# Loglar
docker compose logs -f bot

# Durdur
docker compose down

# Durdur + verileri sil
docker compose down -v
```

## 3. Servisler

| Servis | URL | Açıklama |
|---|---|---|
| **Bot + Dashboard** | http://localhost:5000 | Ana uygulama |
| **Prometheus** | http://localhost:9090 | Metrik toplama |
| **Grafana** | http://localhost:3000 | Görselleştirme |

Grafana giriş: `admin` / `admin` (ilk girişten sonra şifreyi değiştir)

## 4. Önemli: İzleme Modu

`docker-compose.yml` bot'u **izleme modunda** başlatır — gerçek emir gönderilmez.

Gerçek işlem yapmak için:
```bash
# docker-compose.yml içinde CMD satırını düzenle:
#   CMD ["python", "run_bot.py", "--mode", "live", "--port", "5000", "--yes"]
# veya override dosyası oluştur:
docker-compose.override.yml
```

```yaml
services:
  bot:
    command: ["python", "run_bot.py", "--mode", "live", "--port", "5000", "--yes"]
```

> ⚠️ **UYARI**: Gerçek emirler açmak için 3 şart sağlanmalı:
> 1. Bakiye hesapta mevcut
> 2. API anahtarı sadece "Spot & Margin Trading" yetkili (para çekme yok)
> 3. En az 1 hafta izleme modunda test edilmiş

## 5. Prometheus Sorguları

Grafana → Explore → Prometheus:

```promql
# Anlık fiyat
bot_price_usdt

# Toplam K/Z
bot_profit_usdt

# Sharpe ratio
bot_sharpe_ratio

# Maksimum drawdown
bot_max_drawdown_pct

# İşlem hızı (sn)
rate(bot_trades_total[5m])

# Hata oranı
rate(bot_errors_total[5m])

# Drawdown limitine yaklaşma
bot_current_drawdown_pct / 15 * 100
```

## 6. Alarm Kurulumu (Prometheus)

`monitoring/prometheus/alerts.yml` oluşturup `prometheus.yml`'ye ekle:

```yaml
rule_files:
  - "alerts.yml"
```

```yaml
groups:
  - name: btc-bot
    rules:
      - alert: BotDown
        expr: up{job="btc-trading-bot"} == 0
        for: 1m
        annotations:
          summary: "Bot metrikleri toplanmiyor!"

      - alert: HighDrawdown
        expr: bot_current_drawdown_pct > 10
        for: 5m
        annotations:
          summary: "Drawdown %10 uzerinde"

      - alert: CircuitBreakerOpen
        expr: bot_circuit_breaker_trips_total > 0
        annotations:
          summary: "Circuit breaker tetiklendi"

      - alert: HighErrorRate
        expr: rate(bot_errors_total[5m]) > 0.1
        for: 2m
        annotations:
          summary: "Hata orani yuksek"
```

## 7. Sadece Prometheus (Grafana'sız)

```bash
docker compose up -d bot prometheus
```

## 8. Sorun Giderme

**Port dolu:**
```yaml
ports:
  - "5001:5000"   # dashboard
```

**Binance API hatası:**
```bash
docker compose logs bot | grep HATA
```

**Metrikler boş:**
```bash
curl http://localhost:5000/metrics
```

**Grafana panel yok:**
- `docker compose restart grafana`
- Provisioning logları: `docker compose logs grafana`

**Container sürekli restart:**
```bash
docker compose logs --tail 50 bot
```

## 9. Performans Notları

- Prometheus: 30 gün veri saklar (`--storage.tsdb.retention.time=30d`)
- Scrape aralığı: 10 saniye (bot), 15 saniye (varsayılan)
- Grafana refresh: 10 saniye
- Bot CPU: %1-3 (idle), %10-20 (işlem anı)
- RAM: ~150 MB (bot), ~512 MB (Grafana), ~256 MB (Prometheus)
