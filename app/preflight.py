"""
Pre-flight Kontrol - Canli moda gecmeden once her seyi dogrula
Kullanim: python preflight.py
"""
import os
import sys

from dotenv import load_dotenv

load_dotenv()

GREEN = '\033[92m'
YELLOW = '\033[93m'
RED = '\033[91m'
BLUE = '\033[94m'
RESET = '\033[0m'

results = []


def check(name, passed, detail='', warning=False):
    """Kontrol sonucunu kaydet"""
    results.append((name, passed, detail, warning))

    if warning:
        icon, color = '[!]', YELLOW
    elif passed:
        icon, color = '[OK]', GREEN
    else:
        icon, color = '[X]', RED

    print("{0}{1} {2}{3}".format(color, icon, name, RESET))
    if detail:
        print("      {0}".format(detail))


def main():
    """Tüm kontrolleri çalıştır"""
    print("""
    ╔══════════════════════════════════════════╗
    ║   🔍 PRE-FLIGHT KONTROL                  ║
    ║   Canli moda gecmeden once calistirin    ║
    ╚══════════════════════════════════════════╝
    """)

    # 1. .env dosyasi
    env_exists = os.path.exists('.env')
    check(".env dosyasi mevcut", env_exists,
          "Olustur: copy .env.example .env" if not env_exists else "")

    # 2. API anahtarlari - placeholder olmayan ilk degeri al
    placeholder_key = 'your_real_api_key_here'
    placeholder_secret = 'your_real_secret_here'

    api_key = ''
    for var in ['BINANCE_API_KEY_TESTNET', 'BINANCE_API_KEY']:
        val = os.getenv(var, '')
        if val and val != placeholder_key:
            api_key = val
            break

    secret = ''
    for var in ['BINANCE_SECRET_TESTNET', 'BINANCE_SECRET']:
        val = os.getenv(var, '')
        if val and val != placeholder_secret:
            secret = val
            break

    has_key = bool(api_key)
    has_secret = bool(secret)

    check("API anahtari tanimli", has_key)
    check("API secret tanimli", has_secret)

    if has_key:
        check("API anahtari gercek", len(api_key) > 20,
              "Uzunluk: {0} karakter".format(len(api_key)))

    # 3. Testnet durumu
    use_testnet = os.getenv('USE_TESTNET', 'true').lower() == 'true'
    check("USE_TESTNET ayari", True,
          "TESTNET aktif (guvenli)" if use_testnet else "!!! CANLI MOD - GERCEK PARA !!!",
          warning=not use_testnet)

    # 4. Risk ayarlari
    order_amount = float(os.getenv('ORDER_AMOUNT_USDT', '50'))
    daily_loss = float(os.getenv('DAILY_LOSS_LIMIT_USDT', '25'))
    stop_loss = float(os.getenv('STOP_LOSS_PERCENT', '2.5'))
    max_pos = float(os.getenv('MAX_POSITION_BTC', '0.02'))

    check("Emir tutari makul", order_amount <= 100,
          "{0} USDT".format(order_amount),
          warning=order_amount > 50)

    check("Gunluk kayip limiti", daily_loss > 0,
          "{0} USDT".format(daily_loss))

    check("Stop-loss tanimli", 0 < stop_loss <= 10,
          "%{0}".format(stop_loss))

    check("Max pozisyon limiti", max_pos > 0,
          "{0} BTC".format(max_pos))

    # 5. Ayarlar
    dynamic = os.getenv('DYNAMIC_GRID', 'true').lower() == 'true'
    check("Dinamik grid aktif", dynamic,
          "Grid otomatik ayarlanir" if dynamic else "Sabit grid kullanilir")

    # 6. Baglanti testi
    print("\n{0}--- Borsa baglanti testi ---{1}\n".format(BLUE, RESET))
    try:
        import ccxt

        exchange = ccxt.binance({'enableRateLimit': True})
        exchange.load_markets()
        ticker = exchange.fetch_ticker('BTC/USDT')
        check("Binance baglantisi", True,
              "BTC/USDT = {0:.2f} USDT".format(ticker['last']))

        # Market bilgisi
        market = exchange.market('BTC/USDT')
        min_cost = market.get('limits', {}).get('cost', {}).get('min', 5)
        min_amount = market.get('limits', {}).get('amount', {}).get('min', 0.00001)

        check("Minimum emir tutari", order_amount >= min_cost,
              "Binance min: {0} USDT | Bot: {1} USDT".format(min_cost, order_amount),
              warning=order_amount < min_cost)

        check("Minimum miktar uygun", (order_amount / ticker['last']) >= min_amount,
              "Gereken: {0:.6f} BTC | Min: {1}".format(
                  order_amount / ticker['last'], min_amount))

    except Exception as e:
        check("Binance baglantisi", False, str(e))

    # 7. Bakiye testi (API key varsa)
    if has_key and has_secret:
        print("\n{0}--- Bakiye testi ---{1}\n".format(BLUE, RESET))
        try:
            import ccxt

            if use_testnet:
                cfg = {
                    'apiKey': os.getenv('BINANCE_API_KEY_TESTNET', ''),
                    'secret': os.getenv('BINANCE_SECRET_TESTNET', ''),
                }
                exchange = ccxt.binance(cfg)
                exchange.set_sandbox_mode(True)
                label = "TESTNET"
            else:
                cfg = {
                    'apiKey': api_key,
                    'secret': secret,
                }
                exchange = ccxt.binance(cfg)
                label = "CANLI"

            exchange.load_markets()
            balance = exchange.fetch_balance()
            free = float(balance['USDT']['free'])
            total = float(balance['USDT']['total'])

            check("{0} bakiye okundu".format(label), True,
                  "Serbest: {0:.2f} | Toplam: {1:.2f} USDT".format(free, total))

            check("Bakiye emir tutari icin yeterli", free >= order_amount,
                  "Gereken: {0} USDT".format(order_amount),
                  warning=free < order_amount)

            check("Gunluk kayip limiti bakiyeye uygun", daily_loss <= total * 0.15,
                  "Limit: {0} USDT | Bakiyenin %{1:.1f}i".format(
                      daily_loss, (daily_loss / total * 100) if total else 0),
                  warning=daily_loss > total * 0.15)

        except Exception as e:
            check("Bakiye okunamadi", False, str(e))

    # 8. Dosya kontrolu
    print("\n{0}--- Dosya kontrolu ---{1}\n".format(BLUE, RESET))
    required_files = [
        'run_bot.py', 'config.py',
        'bot/exchange.py', 'bot/demo_exchange.py', 'bot/paper_exchange.py',
        'bot/market_analyzer.py', 'bot/risk_manager.py', 'bot/strategy.py',
        'dashboard/server.py',
    ]
    for filepath in required_files:
        exists = os.path.exists(filepath)
        check(filepath, exists)

    # Ozet
    print("\n" + "=" * 60)
    passed = sum(1 for _, p, _, _ in results if p)
    failed = sum(1 for _, p, _, w in results if not p and not w)
    warnings = sum(1 for _, _, _, w in results if w)

    print("SONUC: {0} basarili, {1} uyari, {2} hata".format(passed, warnings, failed))
    print("=" * 60)

    if failed > 0:
        print("\n{0}[HATA] {1} kontrol basarisiz. Canli moda gecme!{2}\n".format(
            RED, failed, RESET))
        return 1
    elif warnings > 0:
        print("\n{0}[UYARI] {1} uyari var. Gozden gecir.{2}\n".format(
            YELLOW, warnings, RESET))
        return 0
    else:
        print("\n{0}[OK] Tum kontroller basarili.{1}\n".format(GREEN, RESET))
        return 0


if __name__ == '__main__':
    sys.exit(main())
