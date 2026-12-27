"""
Binance Futures - kaldiracli islem, funding rate, open interest
SPOT'DAN AYRI: kaldirac, margin mode, liquidation riski.
"""
import time

import ccxt

from config import Config
from bot.logger import log


class FuturesExchange:
    """
    Binance USDT-M Futures baglantisi.
    - Kaldirac ayari (cross / isolated)
    - Funding rate takibi
    - Open interest
    - Liquidation guard
    """

    def __init__(self, symbol=None):
        self.symbol = symbol or Config.FUTURES_SYMBOL
        self.exchange = None
        self.leverage = min(Config.LEVERAGE, Config.MAX_LEVERAGE)
        self.margin_mode = Config.MARGIN_MODE
        self.watch_mode = False
        self._last_price = 0.0
        self._funding_cache = None
        self._oi_cache = None
        self._cache_ts = 0

    # ------------------------------------------------------------------
    def connect(self):
        """Futures'a baglan"""
        try:
            config = {
                'apiKey': Config.API_KEY,
                'secret': Config.SECRET,
                'enableRateLimit': True,
                'options': {
                    'defaultType': 'future',
                    'adjustForTimeDifference': True,
                }
            }

            self.exchange = ccxt.binance(config)

            if Config.USE_TESTNET:
                # KRITIK: Eski kod urls['api']['fapi'] anahtarini
                # degistiriyordu. ccxt futures cagrilarini 'fapiPublic' /
                # 'fapiPrivate' uzerinden yapar -> override HIC ETKILI
                # DEGILDI ve istekler GERCEK fapi.binance.com'a gidiyordu.
                # ccxt'nin resmi demo modu tum futures URL'lerini
                # demo-fapi.binance.com'a yonlendirir.
                self.exchange.enable_demo_trading(True)
                log.info("[FUTURES-DEMO] Demo Futures baglandi ({0})".format(
                    self.exchange.urls['api'].get('fapiPrivate', '?')))
            else:
                log.warning("[FUTURES] GERCEK KALDIRACLI HESAP - dikkatli!")

            self.exchange.load_markets()
            if self._dca_owned():
                # Bu coin DCA botunun: teminati (cross) ve kaldiraci DcaBroker.prepare() kurar.
                # Burada LEVERAGE/MARGIN_MODE'a (3x, isolated) cekmek her yeniden baslamada
                # acik DCA isleminin kaldiracini degistirirdi.
                self.margin_mode = 'cross'
                self.leverage = int(getattr(Config, 'DCA_LEVERAGE', self.leverage) or self.leverage)
                self._sync_leverage_from_position()
                log.info("[FUTURES] {0} DCA botunun coini: kaldirac ve teminat DCA'ya birakildi".format(
                    self.symbol))
            else:
                if not self.set_leverage(self.leverage):
                    # Acik isolated pozisyonda kaldirac dusurulemez (-4161): gercek
                    # degeri pozisyondan oku (panel/log yanlis kaldirac gostermesin)
                    self._sync_leverage_from_position()
                self.set_margin_mode(self.margin_mode)

            log.info("[FUTURES] Baglandi: {0} | kaldirac {1}x | {2}".format(
                self.symbol, self.leverage, self.margin_mode))
            return True

        except ccxt.AuthenticationError as e:
            log.error("[FUTURES] API anahtari gecersiz: {0}".format(e))
            raise
        except Exception as e:
            log.error("[FUTURES] Baglanti hatasi: {0}".format(e))
            raise

    def _dca_owned(self):
        """DCA modu acikken bu sembol DCA botunun listesindeyse True."""
        try:
            return (getattr(Config, 'DCA_ENABLED', False) is True
                    and self.symbol in list(getattr(Config, 'DCA_SYMBOLS', None) or []))
        except Exception:
            return False

    # ------------------------------------------------------------------
    def set_leverage(self, leverage, cap=None):
        """Kaldirac ayarla (limitler dahilinde). cap: ust sinir (varsayilan MAX_LEVERAGE)."""
        leverage = max(1, min(int(leverage), int(cap or Config.MAX_LEVERAGE)))
        try:
            self.exchange.set_leverage(leverage, self.symbol)
            self.leverage = leverage
            log.info("[FUTURES] Kaldirac: {0}x".format(leverage))
            return True
        except Exception as e:
            log.error("[FUTURES] Kaldirac ayarlanamadi: {0}".format(e))
            return False

    def _sync_leverage_from_position(self):
        try:
            for p in self.get_positions() or []:
                lv = int(float(p.get('leverage') or 0))
                if lv > 0:
                    self.leverage = lv
                    log.info("[FUTURES] Acik pozisyonun kaldiraci: {0}x".format(lv))
                    return lv
        except Exception as e:
            log.debug("[FUTURES] Pozisyon kaldiraci okunamadi: {0}".format(e))
        return 0

    def set_margin_mode(self, mode):
        """Margin modu ayarla (cross | isolated)"""
        try:
            self.exchange.set_margin_mode(mode, self.symbol)
            self.margin_mode = mode
            log.info("[FUTURES] Margin modu: {0}".format(mode))
            return True
        except Exception as e:
            # "No need to change margin type" gibi hatalar normal
            log.info("[FUTURES] Margin modu ayarlanamadi ({0}) - mevcut mod: {1}".format(
                e, self.margin_mode))
            return False

    # ------------------------------------------------------------------
    def get_balance(self):
        """Futures bakiyesi"""
        try:
            bal = self.exchange.fetch_balance()
            total = bal.get('total', {})
            free = bal.get('free', {})

            usdt_total = float(total.get('USDT', 0) or 0)
            usdt_free = float(free.get('USDT', 0) or 0)

            # KRITIK: ccxt (fapi v3 account) 'total' = marginBalance,
            # yani gerceklesmemis K/Z ZATEN DAHIL. Eski kod
            # abs(unrealized) ekliyordu -> zarar KAR gibi sayiliyor ve
            # equity cift sayiliyordu (drawdown korumasi yaniliyordu).
            positions = self.get_positions()
            unrealized = sum(float(p.get('unrealized', 0) or 0) for p in positions)

            return {
                'total': usdt_total,
                'free': usdt_free,
                'used': usdt_total - usdt_free,
                'unrealized': round(unrealized, 4),
                'wallet': round(usdt_total - unrealized, 4),
                'equity': round(usdt_total, 4),
                'assets': total
            }
        except Exception as e:
            log.error("[FUTURES] Bakiye hatasi: {0}".format(e))
            return {'total': 0, 'free': 0, 'used': 0, 'unrealized': 0,
                    'equity': 0, 'assets': {}}

    def get_positions(self, strict=False):
        """
        Acik pozisyonlar.

        strict=True: API hatasinda [] DONMEZ, hata firlatir.
        KRITIK: Mutabakat ve kapatma kararlari strict kullanmali. Gecici
        bir API hatasi "borsada pozisyon yok" sanilip grid/DB kayitlari
        siliniyordu -> gercek pozisyon korumasiz (stop'suz) kaliyordu.
        """
        try:
            positions = self.exchange.fetch_positions([self.symbol])
            out = []
            for p in positions:
                contracts = float(p.get('contracts') or 0)
                if contracts <= 0:
                    continue
                entry = float(p.get('entryPrice') or 0)
                mark = float(p.get('markPrice') or 0)
                out.append({
                    'side': 'long' if p.get('side') == 'long' else 'short',
                    'contracts': contracts,
                    'entry_price': entry,
                    'mark_price': mark,
                    'unrealized': float(p.get('unrealizedPnl') or 0),
                    'percentage': float(p.get('percentage') or 0),
                    'leverage': int(p.get('leverage') or self.leverage),
                    'liquidation_price': float(p.get('liquidationPrice') or 0),
                    'margin_mode': p.get('marginMode', self.margin_mode)
                })
            return out
        except Exception as e:
            log.error("[FUTURES] Pozisyon hatasi: {0}".format(e))
            if strict:
                raise
            return []

    def get_net_position(self):
        """
        Borsadaki NET pozisyon (isaretli kontrat): long > 0, short < 0.
        One-way modda bir sembolde tek net pozisyon vardir.
        API hatasinda None doner (bilinmiyor != sifir).
        """
        try:
            positions = self.get_positions(strict=True)
        except Exception:
            return None
        net = 0.0
        for p in positions:
            c = float(p.get('contracts') or 0)
            net += c if p.get('side') == 'long' else -c
        return round(net, 8)

    def get_btc_balance(self):
        """
        BTC bakiyesi (kontrat miktari).

        KRITIK: Bu metot spot Exchange'te var ama FuturesExchange'te
        YOKDU -> "_reconcile_open_positions" futures modunda
        "get_btc_balance" AttributeError'i atiyordu ve mutabakat hic
        calismiyordu (borsadaki pozisyon hic kapanmiyordu).
        """
        try:
            positions = self.get_positions()
            total = 0.0
            for p in positions:
                contracts = float(p.get('contracts') or 0)
                if contracts <= 0:
                    continue
                # Long pozisyon pozitif, short pozisyon negatif
                if p.get('side') == 'short':
                    total -= contracts
                else:
                    total += contracts
            return total
        except Exception as e:
            log.error("[FUTURES] BTC bakiyesi hatasi: {0}".format(e))
            return 0.0

    def get_min_order_requirements(self, price=None):
        """
        Binance Futures minimum emir gereksinimleri.

        KRITIK (2026-12-18): BTCUSDT Futures'ta Binance minimum
        gereksinimleri uygular:
            - min amount  : 0.001 BTC  (tick/adim 0.001)
            - min notional: 50 USDT
        Grid botu 5 USDT margin x 3x = 15 USDT notional (0.000326 BTC)
        gonderiyordu -> emir Binance tarafindan REDDEDILIYORDU
        ("Quantity 0.000326 less than minimum 0.001").

        Bu metot gereksinimleri dondurur; run_bot emri gondermeden
        once kontrol edip gerekirse miktari yukseltir.
        """
        out = {'min_amount': 0.0, 'min_notional': 0.0,
               'amount_precision': None, 'price_precision': None,
               'precision_mode': None}
        try:
            market = self.exchange.market(self.symbol)
        except Exception as e:
            log.warning("[FUTURES] Market bilgisi alinamadi ({0})".format(e))
            return out
        try:
            limits = market.get('limits') or {}
            amount_lim = (limits.get('amount') or {}).get('min')
            cost_lim = (limits.get('cost') or {}).get('min')
            if amount_lim is not None:
                out['min_amount'] = float(amount_lim)
            if cost_lim is not None:
                out['min_notional'] = float(cost_lim)
            precision = market.get('precision') or {}
            out['amount_precision'] = precision.get('amount')
            out['price_precision'] = precision.get('price')
            out['precision_mode'] = getattr(self.exchange, 'precisionMode', None)

            # KRITIK: Binance market limitinde min amount bazen None
            # gelir; gercek alt sinir PRECISION'dan turer.
            # precision = 0.001 -> en kucuk gonderilebilir miktar 0.001
            if not out['min_amount']:
                p = out['amount_precision']
                if isinstance(p, (int, float)) and p > 0:
                    out['min_amount'] = float(p)
                elif isinstance(p, str):
                    # TICK_SIZE modunda precision string olur ("0.001")
                    try:
                        out['min_amount'] = float(p)
                    except ValueError:
                        pass
        except Exception as e:
            log.warning("[FUTURES] Minimum emir gereksinimleri alinamadi: {0}".format(e))
        return out

    def get_min_order_notional(self, price=None):
        """
        Gercek minimum emir notional'i (tick'e yuvarlanmis).

        Binance min notional 50 USDT'dir. Ancak TICK_SIZE (0.001 BTC)
        nedeniyle 50/45782 = 0.001092 BTC gonderilemez -> 0.002 BTC'ye
        yuvarlanir = 91.5 USDT. Bu GERCEK minimumdur.

        Bakiye ve limit kontrolleri bu deger kullanmali.
        """
        price = float(price or 0)
        if price <= 0:
            return 0.0
        req = self.get_min_order_requirements(price)
        min_amount = float(req.get('min_amount') or 0)
        min_notional = float(req.get('min_notional') or 0)

        amount = 0.0
        if min_amount > 0:
            amount = min_amount
        if min_notional > 0:
            amount = max(amount, min_notional / price)

        if amount <= 0:
            return 0.0

        # Tick'e yukari yuvarla
        precision = req.get('amount_precision')
        # ccxt precisionMode sayisal: TICK_SIZE=4, DECIMAL_PLACES=2
        # Guvenilir olmadigi icin DEGERDEN tespit:
        #   precision < 1  -> adim degeri (0.001)
        #   precision >= 1 -> basamak sayisi (3)
        try:
            p_val = float(precision) if precision is not None else None
        except (TypeError, ValueError):
            p_val = None
        is_decimal_places = (p_val is not None and p_val >= 1)
        if p_val is not None and not is_decimal_places and p_val > 0:
            try:
                import math
                amount = math.ceil(amount / p_val) * p_val
                amount = round(amount, 8)
            except (TypeError, ValueError):
                pass

        return round(amount * price, 4)

    def adjust_amount_to_minimum(self, amount, price=None):
        """
        Miktari Binance minimum gereksinimlerine gore yukseltir.

        returns: (yeni_miktar, uygulama_mesaji)
        Yeni miktar 0 ise emir gonderilmemelidir.
        """
        req = self.get_min_order_requirements(price)
        min_amount = req.get('min_amount') or 0.0
        min_notional = req.get('min_notional') or 0.0

        try:
            amount = float(amount or 0)
        except (TypeError, ValueError):
            return 0.0, "Gecersiz miktar"
        if price is None or price <= 0:
            return amount, ""
        price = float(price)

        new_amount = amount
        notes = []

        # 1) Minimum miktar
        if min_amount > 0 and new_amount < min_amount:
            notes.append("min amount {0} -> {1}".format(
                round(new_amount, 6), min_amount))
            new_amount = min_amount

        # 2) Minimum notional
        if min_notional > 0:
            needed = min_notional / price
            if new_amount < needed:
                notes.append("min notional {0} USDT -> {1} BTC".format(
                    min_notional, round(needed, 6)))
                new_amount = needed

        # 3) Adim (tick) duzeltmesi
        # KRITIK: ccxt precisionMode'a gore yorumlanir:
        #   TICK_SIZE     -> precision = adim degeri (0.001) -> yukarı yuvarla
        #   DECIMAL_PLACES-> precision = ondalik basamak sayisi (3) -> 3 basamaga yuvarla
        #
        # AMA precisionMode her iki ccxt surumunde de guvenilir degil
        # (4.2.20 farkli davranabiliyor). Bu yuzden DEGERDEN tespit
        # ediyoruz: precision < 1 ise ADIM degeri, >= 1 ise BASAMAK
        # sayisidir. BTCUSDT icin 0.001 -> adim.
        precision = req.get('amount_precision')
        mode = req.get('precision_mode')
        is_decimal_places = False
        try:
            p_val = float(precision) if precision is not None else None
        except (TypeError, ValueError):
            p_val = None

        if p_val is not None:
            if p_val >= 1:
                # Ondalik basamak sayisi (3 -> 0.001 yuvarla)
                is_decimal_places = True
                try:
                    new_amount = round(new_amount, int(p_val))
                except (TypeError, ValueError):
                    pass
            else:
                # Adim degeri (0.001 -> yukarı yuvarla)
                try:
                    step = p_val
                    if step > 0:
                        import math
                        new_amount = math.ceil(new_amount / step) * step
                        new_amount = round(new_amount, 8)
                except (TypeError, ValueError):
                    pass
        elif mode == 2 or mode == 'DECIMAL_PLACES':
            is_decimal_places = True

        if new_amount <= 0:
            return 0.0, "Gecersiz miktar"

        # 4) Son guvenlik: ccxt'in kendi hassasiyet kontrolunden gecir.
        #
        # KRITIK: ccxt surumleri arasinda davranis farki var.
        #   ccxt 4.5.x : amount_to_precision(0.002) -> '0.002' (tick'e uygun)
        #   ccxt 4.2.20: amount_to_precision(0.002) -> '0.001' (ASAGI yuvarlar!)
        # Sunucudaki ccxt 4.2.20 asagi yuvarladigi icin 0.002 BTC ->
        # 0.001 BTC (45.8 USDT) -> Binance "-4164 notional must be no
        # smaller than 50" ile REDDEDER.
        #
        # Bu yuzden ccxt'in yuvarlama sonucu sadece TICK'e uygunsa ve
        # notional'i koruyorsa kullanilir. Aksi halde KENDI tick
        # hesabimiz (yukarida yapilan) gecerlidir.
        try:
            rounded = self.exchange.amount_to_precision(self.symbol, new_amount)
            r_val = float(rounded)
            step_f = 0.0
            if p_val is not None and not is_decimal_places:
                step_f = p_val
            # ccxt sonucu yalnizca TICK'e uygunsa ve notional'i
            # koruyorsa kabul edilir.
            tick_ok = (step_f <= 0 or
                       abs((r_val / step_f) - round(r_val / step_f)) < 1e-6)
            notional_ok = (min_notional <= 0 or r_val * price >= min_notional)
            if 0 < r_val and tick_ok and notional_ok:
                new_amount = r_val
            elif r_val < new_amount:
                # ccxt asagi yuvarladi -> kendi hesabimizi koruyoruz
                log.warning("[FUTURES] ccxt miktari asagi yuvarladi "
                            "({0} < {1}) - tick hesabi korunuyor".format(
                                r_val, new_amount))
        except Exception:
            pass

        # 5) KRITIK: Yuvarlama sonrasi notional TEKRAR kontrol edilir.
        # ccxt TICK_SIZE modunda AAsagi yuvarlar: 0.001093 -> 0.001
        # (= 45.76 USDT) -> Binance "-4164 notional must be no smaller
        # than 50" ile REDDEDER.
        if min_notional > 0 and price > 0:
            step_f = 0.0
            if p_val is not None and not is_decimal_places:
                step_f = p_val
            guard = 0
            while (new_amount * price < min_notional and step_f > 0
                   and guard < 100):
                new_amount = round(new_amount + step_f, 8)
                guard += 1
            if new_amount * price < min_notional:
                new_amount = round(min_notional / price + 1e-9, 8)
            if guard:
                notes.append("notional icin +{0} tick".format(guard))

        if new_amount <= 0:
            return 0.0, "Gecersiz miktar"

        msg = ""
        if notes:
            msg = "Miktar Binance minimumuna yuklendi ({0})".format('; '.join(notes))
            log.warning("[FUTURES] {0}".format(msg))
        return new_amount, msg

    def close_short(self, amount, price=None):
        """
        Short pozisyonu kapat (BUY emir).

        run_bot.py grid kapanisinda "close_short" varsa onu kullanir.
        FuturesExchange'te bu metot YOKDU -> short pozisyonlar hic
        kapanamiyordu.
        """
        res = self.close_position_order('buy', amount, price)
        return bool(res.get('ok'))

    def _round_step(self, amount, price=None):
        """Miktari adim (tick) boyutuna EN YAKIN degere yuvarla."""
        try:
            req = self.get_min_order_requirements(price)
            step = float(req.get('amount_precision') or 0)
        except Exception:
            step = 0.0
        if 0 < step < 1:
            return round(round(float(amount) / step) * step, 8)
        return round(float(amount), 8)

    def close_position_order(self, close_side, amount, price=None,
                             expected_net=None):
        """
        GUVENLI kapatma emri (grid seviyesi / kismi / manuel).

        close_side: 'sell' (long kapat) veya 'buy' (short kapat)
        expected_net: botun kendi hesabina gore borsadaki net pozisyon
                      (long +, short -). Karisik grid (ayni anda long ve
                      short seviyeler) icin gerekir.

        KURALLAR (one-way mod):
          1. Emir borsadaki net pozisyonu AZALTIYORSA -> reduceOnly=True,
             miktar net pozisyonla sinirli. Asla ters pozisyon acamaz.
          2. Net pozisyon bilinmiyorsa (API hatasi) -> reduceOnly=True.
          3. Emir net pozisyonu BUYUTECEKSE: bu sadece karisik gridde ve
             bot hesabi borsa ile ESLESIYORSA mesrudur. Eslesmiyorsa
             (pozisyon disaridan kapatilmis: manuel / stop / likidasyon)
             EMIR GONDERILMEZ -> 'already_flat' doner.
          4. Kapatma emirleri Binance minimumuna YUKARI yuvarlanmaz
             (reduceOnly emirler min notional'dan muaftir).

        Returns: dict {ok, filled, status, reduce_only, already_flat, order}
        """
        out = {'ok': False, 'filled': 0.0, 'status': None,
               'reduce_only': True, 'already_flat': False, 'order': None}
        try:
            amount = abs(float(amount or 0))
        except (TypeError, ValueError):
            amount = 0.0
        if amount <= 0 or close_side not in ('buy', 'sell'):
            log.error("[FUTURES] Gecersiz kapatma: {0} {1}".format(close_side, amount))
            return out

        if self.watch_mode:
            out.update(ok=True, filled=amount, status='filled')
            return out

        net = self.get_net_position()
        reduces = net is not None and (
            (close_side == 'sell' and net > 0) or
            (close_side == 'buy' and net < 0))

        if net is None:
            qty = amount
            reduce_only = True
            log.warning("[FUTURES] Net pozisyon okunamadi - kapatma reduceOnly gonderiliyor")
        elif reduces:
            qty = min(amount, abs(net))
            reduce_only = True
        else:
            tol = max(amount * 0.05, 1e-8)
            in_sync = (expected_net is not None and
                       abs(float(net) - float(expected_net)) <= tol)
            if not in_sync:
                log.warning("[FUTURES] Kapatma atlandi: borsada {0} yonunde pozisyon yok "
                            "(net={1}, bot={2}) - pozisyon zaten kapanmis".format(
                                'long' if close_side == 'sell' else 'short',
                                net, expected_net))
                out.update(ok=True, already_flat=True, status='already_flat')
                return out
            qty = amount
            reduce_only = False

        qty = self._round_step(qty, price)
        if qty <= 0:
            out.update(ok=True, already_flat=True, status='already_flat')
            return out

        params = {'reduceOnly': True} if reduce_only else {}
        try:
            order = self.create_order(self.symbol, close_side, qty, price,
                                      'market', params)
        except Exception as e:
            log.error("[FUTURES] Kapatma emri hatasi: {0}".format(e))
            out['status'] = 'error'
            return out

        status = (order.get('status') or '').lower() if order else ''
        try:
            filled = float((order or {}).get('filled') or 0)
        except (TypeError, ValueError):
            filled = 0.0
        if status in ('filled', 'closed') and filled <= 0:
            filled = qty
        out.update(order=order, status=status, filled=filled,
                   reduce_only=reduce_only, ok=filled > 0)
        if out['ok']:
            log.info("[FUTURES] Kapatildi: {0} {1:.8f}{2}".format(
                close_side, filled, ' (reduceOnly)' if reduce_only else ''))
        return out

    def flatten_position(self, price=None):
        """Borsadaki TUM net pozisyonu reduceOnly market ile kapat."""
        net = self.get_net_position()
        if not net:
            return {'ok': net == 0, 'filled': 0.0, 'already_flat': net == 0}
        side = 'sell' if net > 0 else 'buy'
        return self.close_position_order(side, abs(net), price)

    # ------------------------------------------------------------------
    # Borsa tarafi koruyucu stop (bot cokse / dursa bile calisir)
    # ------------------------------------------------------------------
    # Binance 2025-12'den beri STOP_MARKET gibi kosullu emirleri eski
    # /fapi/v1/order ucunda REDDEDIYOR (-4120 "Please use the Algo Order
    # API"). Koruyucu stop artik /fapi/v1/algoOrder ile konur.
    _ALGO_PATHS = {'AlgoOrder': 'algoOrder', 'OpenAlgoOrders': 'openAlgoOrders',
                   'FeeBurn': 'feeBurn'}

    def _market_id(self):
        try:
            return self.exchange.market(self.symbol)['id']
        except Exception:
            return self.symbol.split(':')[0].replace('/', '')

    def _algo_request(self, method, name, params):
        """Binance Algo Order API cagrisi (ccxt implicit ya da imzali HTTP)."""
        fn = getattr(self.exchange, 'fapiPrivate{0}{1}'.format(
            method.capitalize(), name), None)
        if callable(fn):
            return fn(params)
        # Eski ccxt: uc tanimli degil -> imzali istegi kendimiz atariz
        import hashlib
        import hmac
        import requests
        from urllib.parse import urlencode
        try:
            base = self.exchange.urls['api']['fapiPrivate'].rstrip('/')
        except Exception:
            base = 'https://fapi.binance.com/fapi/v1'
        q = dict(params)
        q['timestamp'] = int(time.time() * 1000)
        q['recvWindow'] = 10000
        query = urlencode(q)
        sig = hmac.new(str(self.exchange.secret).encode(), query.encode(),
                       hashlib.sha256).hexdigest()
        url = '{0}/{1}?{2}&signature={3}'.format(
            base, self._ALGO_PATHS[name], query, sig)
        resp = requests.request(method.upper(), url, timeout=15,
                                headers={'X-MBX-APIKEY': str(self.exchange.apiKey)})
        if resp.status_code >= 400:
            raise RuntimeError('binance {0}'.format(resp.text[:300]))
        return resp.json()

    def _open_algo_stops(self):
        """Algo API'deki acik kosullu stop emirleri (None = okunamadi)."""
        try:
            data = self._algo_request('get', 'OpenAlgoOrders',
                                      {'symbol': self._market_id()})
        except Exception as e:
            log.warning("[STOP] Acik algo emirleri okunamadi: {0}".format(e))
            return None
        if isinstance(data, dict):
            data = data.get('orders') or data.get('data') or []
        out = []
        for o in data if isinstance(data, list) else []:
            if not isinstance(o, dict):
                continue
            otype = str(o.get('orderType') or o.get('type') or '').lower()
            if 'stop' not in otype:
                continue
            try:
                trig = float(o.get('triggerPrice') or 0)
            except (TypeError, ValueError):
                trig = 0.0
            out.append({'id': o.get('algoId'), 'side': str(o.get('side') or '').lower(),
                        'trigger': trig, 'kind': 'algo'})
        return out

    def _cancel_stop(self, st):
        if st.get('kind') == 'algo':
            try:
                self._algo_request('delete', 'AlgoOrder', {'algoId': st['id']})
            except Exception as e:
                log.warning("[STOP] Algo stop iptal hatasi: {0}".format(e))
        else:
            self.cancel_order(st['id'], self.symbol, {'trigger': True})

    def _open_protective_stops(self):
        """Bu semboldeki acik stop emirleri (eski uc + Algo API)."""
        algo = self._open_algo_stops()
        if algo is None:
            return None
        try:
            orders = self.exchange.fetch_open_orders(
                self.symbol, None, None, {'trigger': True})
        except Exception as e:
            log.warning("[STOP] Acik stop emirleri okunamadi: {0}".format(e))
            orders = []
        out = list(algo)
        # ccxt 4.5+: trigger=True da Algo API'yi okur. Ayni stop iki kez listelenirse
        # ikincisi "fazla" sanilip GERCEK stop iptal edilirdi -> numaradan ayikla.
        seen = {str(a['id']) for a in algo}
        for o in orders or []:
            if str(o.get('id')) in seen:
                continue
            info = o.get('info') or {}
            otype = str(o.get('type') or info.get('orderType') or
                        info.get('type') or '').lower()
            if 'stop' not in otype:
                continue
            trig = (o.get('triggerPrice') or o.get('stopPrice') or
                    info.get('triggerPrice') or info.get('stopPrice'))
            try:
                trig = float(trig)
            except (TypeError, ValueError):
                trig = 0.0
            out.append({'id': o.get('id'), 'side': o.get('side'),
                        'trigger': trig, 'kind': 'legacy'})
        return out

    def ensure_protective_stop(self, stop_pct):
        """
        Borsada acik pozisyon varsa ona bagli bir STOP_MARKET
        (closePosition=True, MARK_PRICE) emri oldugundan emin ol.

        KRITIK: Onceden borsa tarafinda hic stop yoktu. Bot durdugunda,
        coktugunde, risk limiti doldugunda veya internet koptugunda
        kaldiracli pozisyon likidasyona kadar korumasiz kaliyordu.

        Returns: dict {status: 'ok'|'placed'|'flat'|'breached'|'error'}
          'breached' -> fiyat zaten stop seviyesinin otesinde: cagiran
                        pozisyonu HEMEN kapatmali.
        """
        if self.watch_mode or stop_pct <= 0:
            return {'status': 'skipped'}
        try:
            positions = self.get_positions(strict=True)
        except Exception:
            return {'status': 'error'}

        stops = self._open_protective_stops()
        if stops is None:
            return {'status': 'error'}

        if not positions:
            for st in stops:
                self._cancel_stop(st)
            return {'status': 'flat', 'cancelled': len(stops)}

        pos = positions[0]
        is_long = pos.get('side') == 'long'
        entry = float(pos.get('entry_price') or 0)
        mark = float(pos.get('mark_price') or 0) or entry
        liq = float(pos.get('liquidation_price') or 0)
        if entry <= 0:
            return {'status': 'error'}

        if is_long:
            target = entry * (1 - stop_pct / 100.0)
            if liq > 0 and target <= liq:
                target = liq + (entry - liq) * 0.5
        else:
            target = entry * (1 + stop_pct / 100.0)
            if liq > 0 and target >= liq:
                target = liq - (liq - entry) * 0.5
        close_side = 'sell' if is_long else 'buy'

        if (is_long and mark <= target) or (not is_long and mark >= target):
            return {'status': 'breached', 'target': target, 'mark': mark}

        keep = None
        for st in stops:
            if (keep is None and st['side'] == close_side and st['trigger'] > 0 and
                    abs(st['trigger'] - target) / target < 0.002):
                keep = st
            else:
                self._cancel_stop(st)
        if keep:
            return {'status': 'ok', 'target': keep['trigger']}

        try:
            stop_px = float(self.exchange.price_to_precision(self.symbol, target))
        except Exception:
            stop_px = float('{0:.8g}'.format(target))
        try:
            self._algo_request('post', 'AlgoOrder', {
                'algoType': 'CONDITIONAL', 'symbol': self._market_id(),
                'side': close_side.upper(), 'type': 'STOP_MARKET',
                'triggerPrice': str(stop_px), 'closePosition': 'true',
                'workingType': 'MARK_PRICE'})
            log.warning("[STOP] Borsa tarafi koruyucu stop (algo): {0} @ {1} "
                        "(giris {2}, %{3})".format(
                            close_side.upper(), stop_px, entry, stop_pct))
            return {'status': 'placed', 'target': stop_px}
        except Exception as algo_err:
            # Yedek: eski uc (testnet / eski hesap tipleri)
            try:
                self.exchange.create_order(
                    self.symbol, 'STOP_MARKET', close_side, None, None,
                    {'stopPrice': stop_px, 'closePosition': True,
                     'workingType': 'MARK_PRICE'})
                log.warning("[STOP] Borsa tarafi koruyucu stop: {0} @ {1} "
                            "(giris {2}, %{3})".format(
                                close_side.upper(), stop_px, entry, stop_pct))
                return {'status': 'placed', 'target': stop_px}
            except Exception as e:
                log.error("[STOP] Koruyucu stop KONULAMADI: algo={0} | eski={1}".format(
                    algo_err, e))
                return {'status': 'error', 'error': str(e)}

    def ensure_stop_at(self, close_side, trigger):
        """
        Borsada belirli fiyatta tek bir STOP_MARKET (closePosition) emri
        olmasini sagla (trend modunun iz suren stopu). Farkli fiyattaki /
        yondeki stoplar iptal edilir. Pozisyon yoksa tum stoplar silinir.
        Returns: {status: 'ok'|'placed'|'flat'|'breached'|'error'|'skipped'}
        """
        if self.watch_mode:
            return {'status': 'skipped'}
        try:
            trigger = float(trigger or 0)
        except (TypeError, ValueError):
            trigger = 0.0
        if trigger <= 0 or close_side not in ('buy', 'sell'):
            return {'status': 'error'}
        try:
            positions = self.get_positions(strict=True)
        except Exception:
            return {'status': 'error'}
        stops = self._open_protective_stops()
        if stops is None:
            return {'status': 'error'}
        if not positions:
            for st in stops:
                self._cancel_stop(st)
            return {'status': 'flat', 'cancelled': len(stops)}
        pos = positions[0]
        mark = float(pos.get('mark_price') or 0) or float(pos.get('entry_price') or 0)
        if mark > 0 and ((close_side == 'sell' and mark <= trigger) or
                         (close_side == 'buy' and mark >= trigger)):
            return {'status': 'breached', 'target': trigger, 'mark': mark}
        keep = None
        for st in stops:
            if (keep is None and st['side'] == close_side and st['trigger'] > 0 and
                    abs(st['trigger'] - trigger) / trigger < 0.0005):
                keep = st
            else:
                self._cancel_stop(st)
        if keep:
            return {'status': 'ok', 'target': keep['trigger']}
        try:
            stop_px = float(self.exchange.price_to_precision(self.symbol, trigger))
        except Exception:
            stop_px = float('{0:.8g}'.format(trigger))
        try:
            self._algo_request('post', 'AlgoOrder', {
                'algoType': 'CONDITIONAL', 'symbol': self._market_id(),
                'side': close_side.upper(), 'type': 'STOP_MARKET',
                'triggerPrice': str(stop_px), 'closePosition': 'true',
                'workingType': 'MARK_PRICE'})
            log.info("[TREND] Borsada stop: {0} @ {1}".format(close_side.upper(), stop_px))
            return {'status': 'placed', 'target': stop_px}
        except Exception as e:
            log.error("[TREND] Stop KONULAMADI: {0}".format(e))
            return {'status': 'error', 'error': str(e)}

    def ensure_bnb_fee_burn(self, enable=True):
        """
        Vadeli islem komisyonunu BNB ile odeme ayari (%10 indirim).

        Ayar kapaliysa (enable=True iken) acilir; futures cuzdanindaki BNB
        bakiyesi okunur. Indirim SADECE USDⓈ-M futures cuzdaninda BNB varken
        uygulanir; BNB bitince Binance komisyonu otomatik USDT'den keser
        (islem aksamaz).
        Returns: {fee_burn, bnb, bnb_usdt, changed, error}
        """
        out = {'fee_burn': None, 'bnb': 0.0, 'bnb_usdt': None, 'changed': False, 'error': None}
        if self.watch_mode:
            out['error'] = 'izleme modu'
            return out
        try:
            st = self._algo_request('get', 'FeeBurn', {})
            cur = st.get('feeBurn') if isinstance(st, dict) else None
            if isinstance(cur, str):
                cur = cur.strip().lower() == 'true'
            if enable and cur is not True:
                self._algo_request('post', 'FeeBurn', {'feeBurn': 'true'})
                out['changed'] = True
                cur = True
            out['fee_burn'] = bool(cur)
        except Exception as e:
            out['error'] = str(e)[:200]
        try:
            bal = self.exchange.fetch_balance()
            out['bnb'] = float((bal.get('total') or {}).get('BNB') or 0)
        except Exception:
            pass
        if out['bnb'] > 0:
            try:
                t = self.exchange.fetch_ticker('BNB/USDT:USDT')
                out['bnb_usdt'] = round(out['bnb'] * float(t.get('last') or 0), 2)
            except Exception:
                pass
        return out

    def cancel_stops(self):
        """Bu semboldeki tum kosullu stop emirlerini iptal et."""
        stops = self._open_protective_stops() or []
        for st in stops:
            self._cancel_stop(st)
        return len(stops)

    # ------------------------------------------------------------------
    def get_ticker(self, symbol=None):
        """Fiyat"""
        symbol = symbol or self.symbol
        try:
            t = self.exchange.fetch_ticker(symbol)
            return {
                'bid': t.get('bid'),
                'ask': t.get('ask'),
                'last': t.get('last'),
                'volume': t.get('quoteVolume', 0)
            }
        except Exception as e:
            log.error("[FUTURES] Ticker hatasi: {0}".format(e))
            return None

    def get_ohlcv(self, symbol, timeframe='15m', limit=100):
        """Mum verisi"""
        try:
            return self.exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
        except Exception as e:
            log.error("[FUTURES] OHLCV hatasi: {0}".format(e))
            return []

    def fetch_order_book(self, symbol=None, limit=20):
        """Emir defteri"""
        symbol = symbol or self.symbol
        try:
            return self.exchange.fetch_order_book(symbol, limit=limit)
        except Exception as e:
            log.warning("[FUTURES] Order book hatasi: {0}".format(e))
            return None

    # ------------------------------------------------------------------
    # Funding Rate & Open Interest
    # ------------------------------------------------------------------
    def get_funding_rate(self):
        """
        Guncel funding rate + gecmis.
        Pozitif = long'lar odiyor (short'lar kazaniyor).
        Returns: dict
        """
        try:
            # Son kapanmis funding oranlari
            rates = self.exchange.fetch_funding_rate_history(
                self.symbol, limit=Config.FUNDING_LOOKBACK)

            history = []
            for r in rates or []:
                rate = float(r.get('fundingRate') or 0)
                history.append({
                    'rate_pct': round(rate * 100, 6),
                    'timestamp': r.get('timestamp'),
                    'datetime': r.get('datetime')
                })

            if not history:
                return {'current_pct': 0.0, 'history': [], 'extreme': False}

            current = history[-1]['rate_pct']
            avg = sum(h['rate_pct'] for h in history) / len(history)

            # 8 saatlik funding: pozitif = long'lar odiyor
            extreme = abs(current) >= Config.FUNDING_EXTREME_PCT

            self._funding_cache = {
                'current_pct': current,
                'avg_pct': round(avg, 6),
                'history': history,
                'extreme': extreme,
                'direction': 'long_pays' if current > 0 else (
                    'short_pays' if current < 0 else 'neutral'),
                'interpretation': self._interpret_funding(current, extreme),
                'timestamp': time.time()
            }
            return self._funding_cache

        except Exception as e:
            log.warning("[FUTURES] Funding rate hatasi: {0}".format(e))
            return {'current_pct': 0.0, 'history': [], 'extreme': False,
                    'error': str(e)}

    def _interpret_funding(self, rate_pct, extreme):
        """Funding yorumu"""
        if rate_pct >= Config.FUNDING_EXTREME_PCT:
            return ("Cok pozitif: Long'lar odiyor, short tarafi cazip. "
                    "Contrarian long faydali.")
        if rate_pct <= -Config.FUNDING_EXTREME_PCT:
            return ("Cok negatif: Short'lar odiyor, long tarafi cazip. "
                    "Contrarian short faydali.")
        if rate_pct > 0:
            return 'Hafif pozitif - long tarafi bir miktar odiyor.'
        if rate_pct < 0:
            return 'Hafif negatif - short tarafi bir miktar odiyor.'
        return 'Notr - funding dengede.'

    def get_open_interest(self):
        """
        Open interest (acik pozisyon toplami).
        Artan OI = yeni para giriyor (trend dogrulanir)
        Dusen OI = para cikiyor
        """
        try:
            oi = self.exchange.fetch_open_interest(self.symbol)

            current = float(oi.get('openInterestAmount') or oi.get('openInterest') or 0)

            # Basit trend: son 2 veriyi karsilastir
            change_pct = 0.0
            try:
                oi_history = self.exchange.fetch_open_interest_history(
                    self.symbol, limit=Config.FUNDING_LOOKBACK)
                if oi_history and len(oi_history) >= 2:
                    prev = float(oi_history[-2].get('openInterestAmount')
                                  or oi_history[-2].get('openInterest') or 0)
                    if prev > 0:
                        change_pct = round((current - prev) / prev * 100, 3)
            except Exception:
                pass

            self._oi_cache = {
                'open_interest': round(current, 4),
                'change_pct': change_pct,
                'trend': 'rising' if change_pct > 1 else (
                    'falling' if change_pct < -1 else 'stable'),
                'interpretation': self._interpret_oi(change_pct),
                'timestamp': time.time()
            }
            return self._oi_cache

        except Exception as e:
            log.warning("[FUTURES] Open interest hatasi: {0}".format(e))
            return {'open_interest': 0, 'change_pct': 0, 'trend': 'unknown'}

    def _interpret_oi(self, change_pct):
        """Open interest yorumu"""
        if change_pct > 3:
            return ('OI belirgin artti - yeni para giriyor, trend dogrulanabilir.')
        if change_pct < -3:
            return ('OI belirgin azaldi - para cikiyor, hareket zayiflayabilir.')
        return 'OI stabil - belirgin para akisi yok.'

    # ------------------------------------------------------------------
    # Liquidation Guard
    # ------------------------------------------------------------------
    def liquidation_distance(self, position=None):
        """
        Liquidation fiyatina kalan mesafe (%).
        Returns: dict {distance_pct, liquidation_price, is_dangerous, entry, side}
        """
        if position is None:
            positions = self.get_positions()
            if not positions:
                return {'distance_pct': 100, 'liquidation_price': 0,
                        'is_dangerous': False, 'entry': 0, 'side': 'none'}
            position = positions[0]

        liq = position.get('liquidation_price', 0)
        entry = position.get('entry_price', 0)
        mark = position.get('mark_price', 0)

        if not liq or not mark or mark <= 0:
            return {'distance_pct': 100, 'liquidation_price': liq,
                    'is_dangerous': False, 'entry': entry, 'side': position.get('side', 'none')}

        distance = abs(mark - liq) / mark * 100
        buffer = Config.LIQUIDATION_BUFFER_PCT

        return {
            'distance_pct': round(distance, 2),
            'liquidation_price': round(liq, 2),
            'entry_price': round(entry, 2),
            'mark_price': round(mark, 2),
            'side': position.get('side', 'none'),
            'leverage': position.get('leverage', self.leverage),
            'is_dangerous': distance < buffer,
            'buffer_pct': buffer
        }

    def check_liquidation_risk(self, price=None, quiet=False):
        """
        Liquidation riski kontrolu.
        Tehlikeliyse pozisyonu kapatmayi oner.
        Returns: dict
        """
        liq_info = self.liquidation_distance()

        result = {
            'safe': True,
            'reason': '',
            'liquidation': liq_info,
            'action': 'none'
        }

        if not liq_info or liq_info['distance_pct'] >= 100:
            return result

        if liq_info['is_dangerous']:
            result['safe'] = False
            result['reason'] = ('Liquidation fiyatina sadece {0}% mesafe '
                                '(buffer {1}%)'.format(
                                    liq_info['distance_pct'],
                                    liq_info['buffer_pct']))
            result['action'] = 'close_position'
            if not quiet:
                log.error("[FUTURES] ⛔ {0} | {1}".format(
                    result['reason'], liq_info))
        else:
            result['reason'] = 'Liquidation mesafesi guvenli ({0}%)'.format(
                liq_info['distance_pct'])

        return result

    # ------------------------------------------------------------------
    # Emirler
    # ------------------------------------------------------------------
    def create_order(self, symbol, side, amount, price=None, type='limit',
                     params=None):
        """Emir gonder"""
        if self.watch_mode:
            log.info("[FUTURES-WATCH] Emir gonderilmedi: {0} {1} {2}".format(
                side, amount, symbol))
            return {'id': 'watch', 'status': 'filled', 'price': price,
                    'amount': amount, 'filled': amount}

        params = dict(params or {})
        # KRITIK: Kapatma (reduceOnly) emirleri minimuma YUKARI
        # yuvarlanmamali. Aksi halde 0.0008'lik kismi kapatma 0.002'ye
        # cikip pozisyonun TAMAMINI kapatiyordu. Binance reduceOnly
        # emirleri min notional kontrolunden muaf tutar.
        if params.get('reduceOnly') or params.get('closePosition'):
            try:
                order = self.exchange.create_order(
                    symbol, type, side, self._round_step(amount, price),
                    price, params)
                log.info("[FUTURES] Emir (reduceOnly): {0} {1} {2} -> {3}".format(
                    side, amount, symbol, order.get('status')))
                return order
            except Exception as e:
                log.error("[FUTURES] Emir hatasi (reduceOnly): {0}".format(e))
                raise

        # KRITIK: Miktar TICK'e YUKARI yuvarlanir ve ccxt'e string
        # olarak gecirilir.
        # ccxt 4.2.20 amount_to_precision TICK_SIZE modunda ASAGI
        # yuvarlar: 0.002 -> 0.001 (45.8 USDT) -> Binance reddi
        # ("-4164 notional must be no smaller than 50").
        # ccxt'e onceden yuvarlanmis DEGER vererek bu sorun
        # tamamen ortadan kaldiriyoruz.
        try:
            req = self.get_min_order_requirements(price)
            precision = req.get('amount_precision')
            try:
                p_val = float(precision) if precision is not None else None
            except (TypeError, ValueError):
                p_val = None
            if p_val is not None and p_val < 1 and p_val > 0:
                import math
                rounded = math.ceil(float(amount) / p_val) * p_val
                rounded = round(rounded, 8)
                if rounded > 0 and rounded != float(amount):
                    log.info("[FUTURES] Miktar tick'e yuklendi: {0} -> {1}".format(
                        amount, rounded))
                    amount = rounded

                # Notional kontrolu - tick'e yuvarlamadan SONRA.
                # 0.001 BTC tick kati ama 45.9 USDT < min 50 USDT ->
                # bir tick daha eklenir (0.002 BTC).
                min_notional = float(req.get('min_notional') or 0)
                if min_notional > 0 and price:
                    guard = 0
                    while (float(amount) * float(price) < min_notional
                           and guard < 100):
                        amount = round(float(amount) + p_val, 8)
                        guard += 1
                    if guard:
                        log.info("[FUTURES] Notional icin +{0} tick: {1}".format(
                            guard, amount))

                amount = str(amount)
        except Exception:
            pass

        try:
            # KRITIK: ccxt 4.x imzasi:
            #   create_order(symbol, type, side, amount, price, params)
            # ESKI KOD: create_order(symbol, side, amount, price, type, params)
            # -> "type" yerine "side" gidiyordu, "side" yerine "amount"
            #    gidiyordu -> ccxt amount'a .upper() diyordu ->
            #    AttributeError: 'float' object has no attribute 'upper'
            #    -> HICBIR EMIR BORSAYA ULASMIYORDU.
            order = self.exchange.create_order(symbol, type, side, amount,
                                               price, params)
            log.info("[FUTURES] Emir: {0} {1} {2} @ {3} -> {4}".format(
                side, amount, symbol, price, order.get('status')))
            return order
        except Exception as e:
            log.error("[FUTURES] Emir hatasi: {0}".format(e))
            raise

    # ------------------------------------------------------------------
    # MAKER (limit) emirleri - komisyon: maker %0.02 / taker %0.05
    # ------------------------------------------------------------------
    _DONE = ('closed', 'filled')
    _DEAD = ('canceled', 'cancelled', 'expired', 'rejected')

    def best_bid_ask(self):
        ob = self.exchange.fetch_order_book(self.symbol, limit=5) or {}
        bids = ob.get('bids') or []
        asks = ob.get('asks') or []
        return (float(bids[0][0]) if bids else None, float(asks[0][0]) if asks else None)

    def _px(self, price):
        try:
            return float(self.exchange.price_to_precision(self.symbol, price))
        except Exception:
            return float('{0:.8g}'.format(price))

    def order_state(self, order_id):
        """Emir durumu: {'status','filled','average','amount'} veya None (okunamadi)."""
        if not order_id or self.watch_mode:
            return None
        try:
            o = self.exchange.fetch_order(order_id, self.symbol)
        except Exception as e:
            msg = str(e)
            if '-2013' in msg or 'does not exist' in msg.lower():
                return {'status': 'canceled', 'filled': 0.0, 'average': None, 'amount': 0.0}
            log.warning("[MAKER] Emir durumu okunamadi ({0}): {1}".format(order_id, e))
            return None
        return {'status': str(o.get('status') or '').lower(),
                'filled': float(o.get('filled') or 0),
                'average': o.get('average') or o.get('price'),
                'amount': float(o.get('amount') or 0),
                'order': o}

    def maker_entry(self, side, amount, ref_price, timeout=20, poll=2.0, fallback_market=True):
        """
        Post-only (GTX) limit giris: emir defterinin en iyi fiyatina konur,
        `timeout` sn icinde dolmazsa iptal edilir. Kismi dolum kabul edilir.
        Dolmazsa fallback_market=True ise piyasa emri gonderilir.

        Donus: (order|None, mod)  mod: 'maker' | 'partial' | 'market' | 'unfilled'
        """
        if self.watch_mode:
            return self.create_order(self.symbol, side, amount, ref_price, 'market'), 'watch'
        try:
            bid, ask = self.best_bid_ask()
        except Exception as e:
            log.warning("[MAKER] Emir defteri okunamadi: {0}".format(e))
            bid = ask = None
        px = bid if side == 'buy' else ask
        last = None
        if px:
            px = self._px(px)
            try:
                o = self.create_order(self.symbol, side, amount, px, 'limit',
                                      {'timeInForce': 'GTX'})
            except Exception as e:
                log.warning("[MAKER] Limit emir reddedildi: {0}".format(e))
                o = None
            if o and o.get('id'):
                oid = o['id']
                last = {'status': str(o.get('status') or '').lower(),
                        'filled': float(o.get('filled') or 0), 'order': o}
                deadline = time.time() + max(1.0, float(timeout))
                while last['status'] not in self._DONE + self._DEAD and time.time() < deadline:
                    time.sleep(poll)
                    st = self.order_state(oid)
                    if st:
                        last = st
                if last['status'] not in self._DONE + self._DEAD:
                    self.cancel_order(oid, self.symbol)
                    st = self.order_state(oid)
                    if st:
                        last = st
                filled = float(last.get('filled') or 0)
                order = dict(last.get('order') or o)
                if last['status'] in self._DONE:
                    order.setdefault('price', last.get('average') or px)
                    log.info("[MAKER] Limit giris doldu: {0} {1} @ {2}".format(side, order.get('filled'), px))
                    return order, 'maker'
                if filled > 0:
                    order.update(status='closed', amount=filled, filled=filled,
                                 price=last.get('average') or px)
                    log.info("[MAKER] Limit giris KISMEN doldu: {0} {1} @ {2}".format(side, filled, px))
                    return order, 'partial'
                log.info("[MAKER] Limit giris {0} sn'de dolmadi ({1})".format(timeout, last['status']))
        if not fallback_market:
            return None, 'unfilled'
        return self.create_order(self.symbol, side, amount, ref_price, 'market'), 'market'

    def place_tp_order(self, close_side, amount, price):
        """
        Borsada duran hedef (take-profit) emri: reduceOnly + post-only limit.
        reduceOnly -> asla yeni pozisyon acamaz. Fiyat zaten hedefi gectiyse
        (post-only reddi) None doner; bot hedefi kendisi kapatir.
        """
        if self.watch_mode or amount <= 0 or not price:
            return None
        try:
            o = self.create_order(self.symbol, close_side, amount, self._px(price), 'limit',
                                  {'reduceOnly': True, 'timeInForce': 'GTX'})
        except Exception as e:
            log.warning("[TP] Hedef emri konulamadi: {0}".format(e))
            return None
        st = str((o or {}).get('status') or '').lower()
        if not o or not o.get('id') or st in self._DEAD:
            return None
        log.info("[TP] Borsada hedef emri: {0} {1} @ {2}".format(close_side.upper(), amount, self._px(price)))
        return o['id']

    def cancel_tp_orders(self):
        """Bu semboldeki tum reduceOnly LIMIT emirleri iptal et (stop'lara dokunmaz)."""
        if self.watch_mode:
            return 0
        try:
            orders = self.exchange.fetch_open_orders(self.symbol)
        except Exception as e:
            log.warning("[TP] Acik emirler okunamadi: {0}".format(e))
            return 0
        n = 0
        for o in orders or []:
            info = o.get('info') or {}
            otype = str(o.get('type') or info.get('type') or '').lower()
            ro = o.get('reduceOnly')
            if ro is None:
                ro = str(info.get('reduceOnly')).lower() == 'true'
            if otype == 'limit' and ro:
                if self.cancel_order(o.get('id'), self.symbol) is not False:
                    n += 1
        return n

    def cancel_order(self, order_id, symbol=None, params=None):
        """Emir iptal"""
        if self.watch_mode:
            return True
        try:
            return self.exchange.cancel_order(order_id, symbol or self.symbol,
                                              params or {})
        except Exception as e:
            log.warning("[FUTURES] Iptal hatasi: {0}".format(e))
            return False

    def cancel_all_orders(self, symbol=None):
        """Tum emirleri iptal"""
        if self.watch_mode:
            return True
        try:
            return self.exchange.cancel_all_orders(symbol or self.symbol)
        except Exception as e:
            log.warning("[FUTURES] Toplu iptal hatasi: {0}".format(e))
            return False

    def set_watch_mode(self, enabled=True):
        """Izleme modu"""
        self.watch_mode = enabled
        if enabled:
            log.info("[FUTURES] Izleme modu - emir gonderilmeyecek")

    # ------------------------------------------------------------------
    def get_stats(self):
        """
        Dashboard icin ozet.

        ONEMLI: Bu sozluk spot Exchange.get_stats() ile UYUMLU OLMALI.
        run_bot.py "stats['profit']" ve "stats['profit_pct']" anahtarlarini
        zorunlu okuyor. Futures sozlugunde bu anahtarlar eksikti ->
        KeyError: 'profit' -> state.update() patliyordu -> bot HICBIR
        ISLEM YAPAMAZ hale geliyordu (islem karari hic olusturulmuyordu).
        """
        bal = self.get_balance()
        liq = self.liquidation_distance()
        funding = self._funding_cache or {}
        oi = self._oi_cache or {}

        # P/Z takibi: futures'ta baslangic bakiyesi bilinmiyor.
        # Equity = toplam bakiye + unrealized P/L.
        total = float(bal.get('total') or 0)
        unrealized = float(bal.get('unrealized') or 0)
        profit = round(unrealized, 4)
        profit_pct = round((profit / total * 100), 2) if total > 0 else 0

        ticker = self.get_ticker() or {}
        last_price = float(ticker.get('last') or 0)

        return {
            # --- Spot uyumluluk anahtarlari (ZORUNLU) ---
            'balance': {'free': bal['free'], 'used': bal.get('used', 0),
                        'total': total},
            'btc': self.get_btc_balance(),
            'price': last_price,
            'initial': total,
            'profit': profit,
            'profit_pct': profit_pct,
            'total_trades': 0,
            'win_rate': 0,
            'daily_pnl': profit,
            # --- Futures ozel alanlar ---
            'total': bal['total'],
            'free': bal['free'],
            'equity': bal['equity'],
            'unrealized': bal['unrealized'],
            'leverage': self.leverage,
            'margin_mode': self.margin_mode,
            'symbol': self.symbol,
            'positions': len(self.get_positions()),
            'liquidation_distance_pct': liq.get('distance_pct', 100),
            'liquidation_price': liq.get('liquidation_price', 0),
            'funding_rate_pct': funding.get('current_pct', 0),
            'funding_direction': funding.get('direction', 'neutral'),
            'open_interest': oi.get('open_interest', 0),
            'oi_change_pct': oi.get('change_pct', 0),
            'oi_trend': oi.get('trend', 'unknown')
        }

    def get_status(self):
        """Dashboard icin detayli durum"""
        bal = self.get_balance()
        positions = self.get_positions()
        liq = self.liquidation_distance()
        # Dongudeki likidasyon korumasi zaten logluyor -> burada sessiz
        risk = self.check_liquidation_risk(quiet=True)

        return {
            'enabled': True,
            'symbol': self.symbol,
            'leverage': self.leverage,
            'max_leverage': Config.MAX_LEVERAGE,
            'margin_mode': self.margin_mode,
            'isolated_margin_pct': Config.ISOLATED_MARGIN_PCT,
            'balance': bal['total'],
            'free': bal['free'],
            'equity': bal['equity'],
            'unrealized_pnl': bal['unrealized'],
            'open_positions': len(positions),
            'positions': positions,
            'liquidation': liq,
            'liquidation_risk': risk,
            'funding': self._funding_cache or {},
            'open_interest': self._oi_cache or {},
            'watch_mode': self.watch_mode
        }
