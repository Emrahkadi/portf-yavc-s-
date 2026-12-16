"""
Ana giriş noktası - Botu başlat
"""
from bot.trader import Trader


def main():
    """Botu başlat"""
    print("""
    ╔══════════════════════════════════════╗
    ║   🚀 BTC GRID TRADING BOT            ║
    ║   Para Kazanma Odaklı Sistem         ║
    ╚══════════════════════════════════════╝
    """)

    trader = Trader()

    try:
        trader.start()
    except KeyboardInterrupt:
        trader.stop()
        print("\n👋 Bot kapatıldı. Görüşürüz!")


if __name__ == "__main__":
    main()
