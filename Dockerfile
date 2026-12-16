FROM python:3.12-slim

# Calisma dizini (bot kodu app/ altinda)
WORKDIR /app/app

# Sistem bagimliliklari (numpy/pandas derlemesi icin)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential curl \
    && rm -rf /var/lib/apt/lists/*

# Python bagimliliklari
COPY app/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Uygulama dosyalari
COPY app/ .

# Veri dizinleri
RUN mkdir -p /app/data/audit /app/logs

# Saglik kontrolu
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -f http://localhost:5000/api/health || exit 1

EXPOSE 5000

# Izleme modunda baslar (gercek emir yok)
# Gercek islem icin: docker run -e WATCH_MODE=false ...
CMD ["python", "run_bot.py", "--mode", "live", "--port", "5000", "--yes", "--watch"]
