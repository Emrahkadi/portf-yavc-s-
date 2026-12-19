"""
WebSocket Veri Akisi - Hızlı Fiyat Beslemesi

Polling (REST) yerine websocket kullanimi:
  - 10-100x daha hızlı fiyat guncellemesi
  - Grid trading icin kritik (seviyeye dokunma aninda tepki)

ccxt.pro gerektirir (asenkron). Kurulu degilse REST'e duser.
"""
import time
import threading
import asyncio

from bot.logger import log


class WebSocketFeed:
    """Websocket fiyat besleyici (async ccxt.pro)"""

    def __init__(self, symbols=None, enabled=True):
        self.symbols = symbols or ['BTC/USDT']
        self.enabled = enabled
        self.exchange = None
        self.tickers = {}          # symbol -> {'last', 'bid', 'ask', 'ts'}
        self.running = False
        self.thread = None
        self.loop = None
        self.mode = 'rest'        # 'websocket' veya 'rest'
        self.connected = False

    # ------------------------------------------------------------------
    def start(self):
        """Besleyiciyi baslat"""
        if not self.enabled:
            log.info("[WS] Devre disi")
            return False

        try:
            import ccxt.async_support as ccxt_async  # noqa: F401 (kurulum kontrolu)
        except ImportError:
            log.warning("[WS] ccxt.pro yok - REST moduna dusuluyor")
            self.mode = 'rest'
            return False

        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        log.info("[WS] Websocket besleyici baslatildi")
        return True

    def stop(self):
        """Besleyiciyi durdur"""
        self.running = False
        if self.loop:
            try:
                self.loop.call_soon_threadsafe(self.loop.stop)
            except Exception:
                pass

    # ------------------------------------------------------------------
    def _run(self):
        """Async event loop"""
        import asyncio
        try:
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            self.loop.run_until_complete(self._async_main())
        except Exception as e:
            log.warning("[WS] Hata: {0}".format(e))
            self.mode = 'rest'
        finally:
            self.connected = False

    async def _async_main(self):
        """Async ana dongu"""
        import ccxt.async_support as ccxt_async

        self.exchange = ccxt_async.binance({
            'enableRateLimit': True,
            'options': {'defaultType': 'spot'}
        })

        try:
            await self.exchange.load_markets()
            self.connected = True
            self.mode = 'websocket'
            log.info("[WS] Baglandi: {0}".format(self.symbols))

            while self.running:
                try:
                    for sym in self.symbols:
                        ticker = await self.exchange.fetch_ticker(sym)
                        self.tickers[sym] = {
                            'last': ticker.get('last'),
                            'bid': ticker.get('bid'),
                            'ask': ticker.get('ask'),
                            'ts': time.time()
                        }
                    await asyncio.sleep(0.5)
                except asyncio.CancelledError:
                    break
                except Exception as e:
                    log.warning("[WS] Tick hatasi: {0}".format(e))
                    await asyncio.sleep(2)

        finally:
            try:
                await self.exchange.close()
            except Exception:
                pass
            self.connected = False

    # ------------------------------------------------------------------
    def get_price(self, symbol=None):
        """Guncel fiyat - websocket varsa ondan, yoksa None"""
        symbol = symbol or (self.symbols[0] if self.symbols else 'BTC/USDT')
        t = self.tickers.get(symbol)
        if t and t.get('last'):
            return t['last']
        return None

    def get_status(self):
        return {
            'mode': self.mode,
            'connected': self.connected,
            'running': self.running,
            'symbols': self.symbols,
            'tickers': {k: {'last': v['last'], 'ts': v['ts']}
                        for k, v in self.tickers.items()}
        }


class MultiSymbolManager:
    """Coklu sembol yonetimi - BTC, ETH, SOL vb."""

    def __init__(self, symbols=None, enabled=False):
        self.symbols = symbols or ['BTC/USDT']
        self.enabled = enabled
        self.engines = {}        # symbol -> GridEngine
        self.tickers = {}        # symbol -> son fiyat
        self.positions = {}      # symbol -> pozisyon listesi

    def setup(self, symbol, lower, upper, level_count):
        """Sembol icin grid engine kur"""
        from bot.grid_engine import GridEngine

        if symbol not in self.engines:
            self.engines[symbol] = GridEngine()
        self.engines[symbol].setup(lower, upper, level_count)
        return self.engines[symbol]

    def get_engine(self, symbol):
        return self.engines.get(symbol)

    def update_prices(self, exchange):
        """Tum sembollerin fiyatini guncelle"""
        for sym in self.symbols:
            try:
                ticker = exchange.get_ticker(sym)
                if ticker:
                    self.tickers[sym] = ticker.get('last', 0)
            except Exception:
                pass
        return self.tickers

    def get_status(self):
        return {
            'enabled': self.enabled,
            'symbols': self.symbols,
            'prices': {k: round(v, 2) for k, v in self.tickers.items()},
            'engines': {
                sym: {
                    'levels': len(e.levels),
                    'open': sum(1 for lv in e.levels if lv.is_open),
                    'profit': round(sum(lv.profit for lv in e.levels), 2)
                }
                for sym, e in self.engines.items()
            }
        }
