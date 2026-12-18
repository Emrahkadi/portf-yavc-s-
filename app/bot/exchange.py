"""
Binance Exchange - Canli mod
Guvenlik oncelikli: precision, minimum emir kontrolu, pozisyon mutabakat
"""
import math
import time

import ccxt

from config import Config
from bot.logger import log


class ExchangeError(Exception):
    """Borsa hatasi"""


class Exchange:
    """Binance borsa baglantisi (canli + testnet)"""

    def __init__(self):
        self.exchange = None
        self.symbol = Config.SYMBOL
        self.precision = None
        self.min_cost = 5.0
        self.min_amount = 0.00001
        # Binance exchangeInfo'dan okunan gercek tick size'lar
        self.amount_step = None
        self.price_step = None
        self.watch_mode = False
        self._last_price = 0
        # Binance -2015 (yetki/IP) hatasi durumunda emir gonderimini
        # durdururuz: ayni hatayi saniyede bir kez tekrarlamak Binance
        # IP ban riski yaratir ve gerekirse islem yapilamaz.
        # Yetki kullanici tarafindan acildiginda bot otomatik devam etsin
        # diye 60 saniyede bir TEK deneme yapilir.
        self.permission_error = None
        self._perm_error_logged = False
        self._perm_retry_at = 0.0
        self.connect()

    def connect(self):
        """Borsaya baglan"""
        try:
            config = {
                'apiKey': Config.API_KEY,
                'secret': Config.SECRET,
                'enableRateLimit': True,
                'options': {
                    'defaultType': 'spot',
                    'adjustForTimeDifference': True,
                }
            }

            # Binance TR kontrolu
            use_tr = getattr(Config, 'USE_BINANCE_TR', False)

            if use_tr:
                # Binance TR (Turkce platform) - ccxt binance sinifini kullan
                # ama URL'leri Binance TR'ye yonlendir
                self.exchange = ccxt.binance(config)
                self.exchange.urls['api']['public'] = 'https://api.binance.tr'
                self.exchange.urls['api']['private'] = 'https://api.binance.tr'
                self.exchange.urls['api']['v3'] = 'https://api.binance.tr'
                self.exchange.urls['api']['sapi'] = 'https://api.binance.tr'
                self.exchange.urls['www'] = 'https://www.binance.tr'
                log.info("[BINANCE TR] Turkce platforma baglanildi (api.binance.tr)")
            else:
                self.exchange = ccxt.binance(config)

            if Config.USE_TESTNET:
                # Yeni Binance Demo Trading endpoint'leri
                # Eski testnet (testnet.binancefuture.com) artik kullanilmiyor
                self.exchange.urls['api']['public'] = 'https://demo-api.binance.com'
                self.exchange.urls['api']['private'] = 'https://demo-api.binance.com'
                self.exchange.urls['api']['v3'] = 'https://demo-api.binance.com'
                self.exchange.urls['api']['sapi'] = 'https://demo-api.binance.com'
                log.info("[DEMO] Yeni Binance Demo Trading modunda baglandi")
            else:
                log.warning("[CANLI] GERCEK HESAP modunda baglandi!")

            self.exchange.load_markets()
            self._load_precision()

            balance = self.get_balance()
            log.info("[BKIYE] {0:.2f} USDT".format(balance['total']))

            if not Config.USE_TESTNET:
                log.info("[OK] Baglanti basarili. Emirlere sadece kucuk tutar ile basla.")

        except ccxt.AuthenticationError as e:
            log.error("[HATA] API anahtari gecersiz: {0}".format(e))
            raise ExchangeError("API anahtari gecersiz")
        except ccxt.NetworkError as e:
            log.error("[HATA] Internet baglantisi sorunu: {0}".format(e))
            raise ExchangeError("Ag hatasi")
        except Exception as e:
            log.error("[HATA] Baglanti basarisiz: {0}".format(e))
            raise

    def _load_precision(self):
        """Lot/fiyat hassasiyet bilgisi"""
        try:
            market = self.exchange.market(self.symbol)
            self.precision = market['precision']
            limits = market.get('limits', {})

            self.min_cost = limits.get('cost', {}).get('min') or 5.0
            self.min_amount = limits.get('amount', {}).get('min') or 0.00001

            # GERCEK tick size'i Binance'in exchangeInfo filtresinden oku.
            # ccxt surumleri farkli precision formatlari donduruyor
            # (float 1e-05 veya int TICK_SIZE 5) -> her ikisi de hata
            # yazabiliyor. Kaynak: market['info']['filters'] LOT_SIZE.
            self.amount_step = self._read_tick_size(market, 'LOT_SIZE', 'stepSize')
            self.price_step = self._read_tick_size(market, 'PRICE_FILTER', 'tickSize')

            # Minimum emir tutari (NOTIONAL filtresi) - authoritative
            notional = self._read_min_notional(market)
            if notional:
                self.min_cost = notional

            log.info("[PRECISION] Miktar adimi: {0} ({1} basamak) | Fiyat adimi: {2} | "
                     "Min: {3} BTC / {4} USDT".format(
                         self.amount_step,
                         self._decimals_from_step(self.amount_step),
                         self.price_step,
                         self.min_amount,
                         self.min_cost))

        except Exception as e:
            log.warning("[UYARI] Precision alinamadi, varsayilan kullanilacak: {0}".format(e))
            self.amount_step = None
            self.price_step = None

    @staticmethod
    def _read_tick_size(market, filter_name, key):
        """
        Binance exchangeInfo filtresinden tick size oku.
        ccxt filtreleri market['filters'] veya market['info']['filters']
        icinde tutar - ikisine de bak.
        """
        try:
            sources = []
            if market.get('filters'):
                sources.append(market['filters'])
            info = market.get('info') or {}
            if isinstance(info, dict) and info.get('filters'):
                sources.append(info['filters'])
            for src in sources:
                for flt in src:
                    if flt.get('filterType') == filter_name:
                        val = flt.get(key)
                        if val is not None:
                            return float(val)
        except Exception:
            pass
        return None

    @staticmethod
    def _read_min_notional(market):
        """NOTIONAL / MIN_NOTIONAL filtresinden minimum tutari oku"""
        try:
            sources = []
            if market.get('filters'):
                sources.append(market['filters'])
            info = market.get('info') or {}
            if isinstance(info, dict) and info.get('filters'):
                sources.append(info['filters'])
            for src in sources:
                for flt in src:
                    ftype = flt.get('filterType')
                    if ftype in ('NOTIONAL', 'MIN_NOTIONAL'):
                        val = flt.get('minNotional')
                        if val is not None:
                            return float(val)
        except Exception:
            pass
        return None

    @staticmethod
    def _decimals_from_step(step):
        """Tick size -> ondalik basamak (1e-05 -> 5)"""
        if not step:
            return 8
        try:
            value = float(step)
        except (TypeError, ValueError):
            return 8
        if value <= 0 or value >= 1:
            return 8
        return max(0, int(round(-math.log10(value))))

    @staticmethod
    def _decimals(precision):
        """
        ccxt precision -> ondalik basamak (yedek yontem).
        ccxt 4.x float tick size doner (1e-05 -> 5 basamak).
        Eski surumlerde int (TICK_SIZE) doner (8 - tick).
        """
        if precision is None:
            return 8
        if isinstance(precision, int):
            return max(0, 8 - precision)
        # Float tick size: 1e-05 -> 5, 1e-08 -> 8, 0.01 -> 2
        try:
            value = float(precision)
        except (TypeError, ValueError):
            return 8
        if value <= 0 or value >= 1:
            return 8
        return max(0, int(round(-math.log10(value))))

    def _round_amount(self, amount):
        """Miktar hassasiyetine yuvarla (tick size'a gore)"""
        # Once ccxt'in kendi yuvarlamasini dene
        try:
            rounded = float(self.exchange.amount_to_precision(self.symbol, amount))
        except Exception:
            rounded = None
        # ccxt yanlis yuvarladiysa (eski surum) kendi tick size'imizi kullan
        if rounded is not None and self.amount_step:
            if abs(rounded - self._floor_to_step(amount, self.amount_step)) > 1e-12:
                rounded = self._floor_to_step(amount, self.amount_step)
        if rounded is None:
            if self.amount_step:
                rounded = self._floor_to_step(amount, self.amount_step)
            else:
                decimals = self._decimals(self.precision['amount'])
                rounded = float("{0:.{1}f}".format(amount, decimals))
        return rounded

    @staticmethod
    def _floor_to_step(value, step):
        """Degeri tick size'a ASAGI yuvarla"""
        if not step or step <= 0:
            return value
        return float("{0:.{1}f}".format(
            math.floor(value / step + 1e-9) * step,
            max(0, int(round(-math.log10(step))))))

    @staticmethod
    def _ceil_to_step(value, step):
        """Degeri tick size'a YUKARI yuvarla"""
        if not step or step <= 0:
            return value
        return float("{0:.{1}f}".format(
            math.ceil(value / step - 1e-9) * step,
            max(0, int(round(-math.log10(step))))))

    def _round_price(self, price):
        """Fiyat hassasiyetine yuvarla (tick size'a gore)"""
        try:
            rounded = float(self.exchange.price_to_precision(self.symbol, price))
        except Exception:
            rounded = None
        if rounded is None:
            if self.price_step:
                rounded = self._floor_to_step(price, self.price_step)
            else:
                decimals = self._decimals(self.precision['price'])
                rounded = float("{0:.{1}f}".format(price, decimals))
        return rounded

    def _round_amount_up(self, amount):
        """
        Miktarı tick size'a YUKARI yuvarla (asagi yuvarlama tutari
        minimumun altina dusuruyor).
        """
        if self.amount_step:
            return self._ceil_to_step(amount, self.amount_step)
        if not self.precision:
            return amount
        decimals = self._decimals(self.precision['amount'])
        factor = 10 ** decimals
        return float("{0:.{1}f}".format(math.ceil(amount * factor) / factor,
                                       decimals))

    def get_balance(self):
        """USDT bakiyesi"""
        try:
            balance = self.exchange.fetch_balance()
            free = float(balance['USDT']['free'])
            used = float(balance['USDT']['used'])
            return {'free': free, 'used': used, 'total': free + used}
        except Exception as e:
            log.error("[HATA] Bakiye alinamadi: {0}".format(e))
            return {'free': 0, 'used': 0, 'total': 0}

    def get_stats(self):
        """Istatistikler (paper/demo ile uyumlu)"""
        try:
            balance = self.get_balance()
            ticker = self.get_ticker()
            price = ticker['last'] if ticker else 0
            btc = self.get_btc_balance()

            # Baslangic bakiyesi (gercek hesapta bilinmiyor, 0 olarak isaretle)
            initial = balance['total'] + (btc * price if price > 0 else 0)
            profit = 0  # Gercek hesapta P/Z takibi yok
            profit_pct = 0

            return {
                'balance': balance,
                'btc': btc,
                'price': price,
                'initial': initial,
                'profit': profit,
                'profit_pct': profit_pct,
                'total_trades': 0,
                'win_rate': 0,
                'daily_pnl': 0
            }
        except Exception as e:
            log.error("[HATA] Stats alinamadi: {0}".format(e))
            return {
                'balance': {'free': 0, 'used': 0, 'total': 0},
                'btc': 0,
                'price': 0,
                'initial': 0,
                'profit': 0,
                'profit_pct': 0,
                'total_trades': 0,
                'win_rate': 0,
                'daily_pnl': 0
            }

    def get_btc_balance(self):
        """BTC bakiyesi"""
        try:
            balance = self.exchange.fetch_balance()
            return float(balance.get('BTC', {}).get('free', 0))
        except Exception:
            return 0.0

    def set_watch_mode(self, enabled=True):
        """Watch modu - emir gondermeden dogrula"""
        self.watch_mode = enabled
        if enabled:
            log.info("[WATCH] Bakiye kontrolu atlandi (izleme modu)")
        else:
            log.info("[WATCH] Bakiye kontrolu aktif (canli mod)")

    def get_ticker(self, symbol=None):
        """Guncel fiyat"""
        symbol = symbol or self.symbol
        try:
            ticker = self.exchange.fetch_ticker(symbol)
            return {
                'bid': ticker['bid'],
                'ask': ticker['ask'],
                'last': ticker['last'],
                'volume': ticker.get('quoteVolume', 0)
            }
        except Exception as e:
            log.error("[HATA] Ticker alinamadi: {0}".format(e))
            return None

    def get_ohlcv(self, symbol, timeframe='15m', limit=100):
        """Mum verisi"""
        try:
            return self.exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
        except Exception as e:
            log.error("[HATA] OHLCV alinamadi: {0}".format(e))
            return []

    def fetch_order_book(self, symbol=None, limit=20):
        """Emir defteri (order book)"""
        symbol = symbol or self.symbol
        try:
            return self.exchange.fetch_order_book(symbol, limit=limit)
        except Exception as e:
            log.warning("[OB] Order book alinamadi: {0}".format(e))
            return None

    def validate_order(self, symbol, side, amount, price):
        """Emir gecerlilik kontrolu - gondermeden once"""
        errors = []

        rounded_amount = self._round_amount(amount)
        rounded_price = self._round_price(price) if price else price

        # Watch modu - bakiye/miktar kontrolleri atlanir (emir gonderilmeyecek)
        if getattr(self, 'watch_mode', False):
            return errors, rounded_amount, rounded_price

        if rounded_amount < self.min_amount:
            errors.append("Miktar {0} minimum {1} altinda".format(rounded_amount, self.min_amount))

        ref_price = rounded_price or self.get_ticker(symbol)['last']

        # MIN_NOTIONAL: tick size yuvarlamasi tutari minimumun altina dusurebilir.
        # Bu durumda miktar minimum tutari saglayacak sekilde YUKARI yuvarlanir.
        cost = rounded_amount * ref_price
        if cost < self.min_cost and ref_price > 0:
            needed = self.min_cost / ref_price
            adjusted = self._round_amount_up(needed)
            if adjusted * ref_price >= self.min_cost:
                log.info("[EMIR] Tutar {0:.2f} -> {1:.2f} USDT (MIN_NOTIONAL icin "
                         "miktar {2:.8f} -> {3:.8f})".format(
                             cost, adjusted * ref_price, rounded_amount, adjusted))
                rounded_amount = adjusted
                cost = adjusted * ref_price
            else:
                errors.append("Emir tutari {0:.2f} USDT minimum {1} altinda".format(
                    cost, self.min_cost))

        balance = self.get_balance()
        if side == 'buy' and balance['free'] < cost * 1.005:
            # Ayni mesaj her dongude tekrarlanmasin - sadece ilk kez ve
            # bakiye belirgin degistiginde logla (spam ve log dosyasi buyumesi).
            btc_bal = self.get_btc_balance()
            equity = balance['total'] + (btc_bal * ref_price if ref_price > 0 else 0)
            if not getattr(self, '_warned_low_balance', False) or \
                    abs(equity - getattr(self, '_low_balance_equity', 0)) > 1.0:
                self._warned_low_balance = True
                self._low_balance_equity = equity
                log.warning("[BKIYE] Alim icin yetersiz USDT: {0:.2f} < {1:.2f} "
                            "(toplam varlik {2:.2f} USDT). Bot calismaya devam eder, "
                            "satis yapabilir.".format(
                                balance['free'], cost * 1.005, equity))
            errors.append("Bakiye yetersiz: {0:.2f} < {1:.2f}".format(
                balance['free'], cost * 1.005))

        if side == 'sell':
            btc_available = self.get_btc_balance()
            if btc_available < rounded_amount:
                errors.append("BTC yetersiz: {0:.6f} < {1:.6f}".format(
                    btc_available, rounded_amount))

        return errors, rounded_amount, rounded_price

    def create_order(self, symbol, side, amount, price=None, type='limit'):
        """Emir olustur - guvenlik kontrolleri ile"""
        # Yetki hatasi varsa emir gonderme (Binance IP ban riski)
        if self.permission_error:
            # 60 saniyede bir tek deneme: kullanici yetkiyi acmis olabilir.
            now = time.time()
            if now >= self._perm_retry_at:
                self._perm_retry_at = now + 60.0
                self.permission_error = None   # bir kez daha dene
                log.info("[BKIYE] Binance emir yetkisi yeniden deneniyor...")
            else:
                return None
        try:
            errors, rounded_amount, rounded_price = self.validate_order(
                symbol, side, amount, price or 0)

            if errors:
                for err in errors:
                    log.error("[REDDED] {0}".format(err))
                return None

            if type == 'limit' and rounded_price:
                order = self.exchange.create_limit_order(
                    symbol, side, rounded_amount, rounded_price)
            else:
                order = self.exchange.create_market_order(symbol, side, rounded_amount)

            log.info("[EMIR] {0} {1:.6f} BTC @ {2} [{3}] id={4}".format(
                side.upper(), rounded_amount,
                rounded_price if rounded_price else 'market',
                order.get('status'), order.get('id')))

            return order

        except ccxt.InsufficientFunds as e:
            log.error("[HATA] Yetersiz bakiye: {0}".format(e))
            return None
        except ccxt.InvalidOrder as e:
            log.error("[HATA] Gecersiz emir: {0}".format(e))
            return None
        except ccxt.NetworkError as e:
            # ccxt, Binance'in -2015 yetki hatasini DDoSProtection olarak
            # siniflandirir ve DDoSProtection, NetworkError'in ALT SINIFIDIR.
            # Bu yuzden NetworkError blogundan once -2015 kontrolu yapilir.
            if self._handle_permission_error(e):
                return None
            log.error("[HATA] Ag hatasi: {0}".format(e))
            return None
        except Exception as e:
            if self._handle_permission_error(e):
                return None
            log.error("[HATA] Emir hatasi: {0}".format(e))
            return None

    def _handle_permission_error(self, exc):
        """
        Binance -2015 (Invalid API-key, IP, or permissions) tespiti.

        ccxt bu hatayi AuthenticationError, DDoSProtection veya NetworkError
        olarak siniflandirabilir. Hata metninde '-2015' gecerse bu, bakiye
        OK ama ISLEM YETKISI eksik (Binance panelinde
        "Enable Spot & Margin Trading" kapali) demektir.

        Bu durumda emir gonderimi durdurulur: ayni hatanin tekrar tekrar
        atilmasi Binance tarafinda IP ban riski yaratir.
        """
        msg = str(exc)
        if '-2015' not in msg and '2015' not in msg:
            return False
        self.permission_error = msg
        self._perm_retry_at = time.time() + 60.0
        if not self._perm_error_logged:
            self._perm_error_logged = True
            log.error(
                "[HATA] Binance -2015: API anahtari ISLEM YETKISINE sahip degil "
                "(bakiye okunabiliyor, emir gonderilemiyor). "
                "Binance panelinde 'Enable Spot & Margin Trading' acik olmali. "
                "Emir gonderimi durduruldu (60 sn'de bir tek deneme yapilacak).")
            # Telegram'a da bildir
            try:
                from bot.telegram import get_notifier
                get_notifier().send(
                    "<b>Binance API yetki hatasi (-2015)</b>\n"
                    "Bakiye okunabiliyor ama emir gonderilemiyor.\n\n"
                    "Binance panelinde API anahtarini ac:\n"
                    "<b>Enable Spot &amp; Margin Trading</b> -> KAPALI\n\n"
                    "Bot 60 saniyede bir yeniden deneyecek.")
            except Exception:
                pass
        return True

    def cancel_order(self, order_id, symbol=None):
        """Emir iptal"""
        symbol = symbol or self.symbol
        try:
            self.exchange.cancel_order(order_id, symbol)
            log.info("[IPTAL] Emir iptal: {0}".format(order_id))
            return True
        except Exception as e:
            log.error("[HATA] Iptal hatasi: {0}".format(e))
            return False

    def get_open_orders(self, symbol=None):
        """Acik emirler"""
        symbol = symbol or self.symbol
        try:
            return self.exchange.fetch_open_orders(symbol)
        except Exception as e:
            log.error("[HATA] Acik emirler alinamadi: {0}".format(e))
            return []

    def fetch_trade_history(self, symbol=None, limit=50):
        """
        Borsadaki GERCEK islem gecmisini getir.

        Neden bu onemli: botun kendi ic hafizasi restart'ta silinir ve
        borsada olan emirler dashboard'da gorunmez. Kaynak olarak
        BORSA kullanilirsa gecmis her zaman dogru ve kalicidir.
        """
        symbol = symbol or self.symbol
        try:
            trades = self.exchange.fetch_my_trades(symbol, limit)
        except Exception as e:
            log.error("[HATA] Islem gecmisi alinamadi: {0}".format(e))
            return []
        return trades or []

    def fetch_order_history(self, symbol=None, limit=50):
        """Borsadaki emir gecmisi (dolu/iptal) - fiyat + toplam tutar"""
        symbol = symbol or self.symbol
        try:
            orders = self.exchange.fetch_my_orders(symbol, limit)
        except Exception as e:
            log.error("[HATA] Emir gecmisi alinamadi: {0}".format(e))
            return []
        return orders or []

    def cancel_all_orders(self, symbol=None):
        """Tum acik emirleri iptal - EMERGENCY STOP"""
        symbol = symbol or self.symbol
        try:
            orders = self.get_open_orders(symbol)
            count = 0
            for order in orders:
                if self.cancel_order(order['id'], symbol):
                    count += 1
            log.warning("[EMERGENCY] {0} emir iptal edildi".format(count))
            return count
        except Exception as e:
            log.error("[HATA] Toplu iptal hatasi: {0}".format(e))
            return 0

    def sync_position(self):
        """Restart sonrasi pozisyon mutabakati - acik emirleri temizle"""
        try:
            open_orders = self.get_open_orders()
            if open_orders:
                log.warning("[MUTABAKAT] {0} acik emir bulundu, iptal ediliyor".format(
                    len(open_orders)))
                for order in open_orders:
                    self.cancel_order(order['id'])

            btc_balance = self.get_btc_balance()
            log.info("[MUTABAKAT] BTC bakiyesi: {0:.6f}".format(btc_balance))

            return {
                'open_orders_cancelled': len(open_orders),
                'btc_balance': btc_balance,
                'usdt_balance': self.get_balance()['free']
            }
        except Exception as e:
            log.error("[HATA] Mutabakat hatasi: {0}".format(e))
            return {'open_orders_cancelled': 0, 'btc_balance': 0, 'usdt_balance': 0}
