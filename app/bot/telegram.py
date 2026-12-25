"""
Telegram Bildirim + Komut Servisi
- Bot olaylarini (islem, hata, durum) Telegram'a gonderir
- Telegram'dan gelen komutlari (/kar, /islemler, /durum) yanitlar
Kurulum: @BotFather'dan bot al, TELEGRAM_BOT_TOKEN ve TELEGRAM_CHAT_ID .env'e yaz
"""
import os
import threading
import time

import requests

from bot.logger import log


def fmt_num(value, decimals=2):
    """Sayiyi formatla"""
    try:
        return '{0:,.{1}f}'.format(float(value), decimals)
    except (ValueError, TypeError):
        return str(value)


def _price(v):
    """Fiyat metni: 100 ve ustu 2 hane, altinda 6 anlamli basamak (DOGE 0.05078)."""
    v = float(v or 0)
    return '{0:,.2f}'.format(v) if v >= 100 else '{0:.6g}'.format(v)


def _coin(row):
    """'SOL ' (sembolu olmayan eski kayitlarda bos)."""
    base = str(row.get('symbol') or '').split('/')[0]
    return base + ' ' if base else ''


class TelegramNotifier:
    """Telegram bildirim gonderici"""

    def __init__(self, token=None, chat_id=None):
        self.token = token or os.getenv('TELEGRAM_BOT_TOKEN', '')
        self.chat_id = chat_id or os.getenv('TELEGRAM_CHAT_ID', '')
        self.enabled = bool(self.token and self.chat_id)
        self.last_send = 0
        self.min_interval = 1.0  # saniye - rate limit
        self._lock = threading.Lock()

        if self.enabled:
            log.info("[TG] Telegram bildirim aktif")
            # Eskiden HER baslangicta kosulsuz mesaj gidiyordu (yeniden
            # baslatmalarda spam). Baslangic bildirimini artik bot,
            # sebebiyle birlikte ve kisitlamali olarak gonderiyor.
            if os.getenv('TELEGRAM_STARTUP_TEST', 'false').lower() == 'true':
                self._send_test()
        else:
            log.info("[TG] Telegram devre disi (token/chat_id eksik)")

    def _send_test(self):
        """Baslangic testi"""
        try:
            dashboard = os.getenv('DASHBOARD_URL', 'https://emrahkadi.com')
            self.send("BTC Trading Bot baslatildi!\n\nDashboard: {0}\n\nKomutlar icin /yardim yazin.".format(dashboard))
        except Exception as e:
            log.warning("[TG] Test mesaji gonderilemedi: {0}".format(e))

    def send(self, message, silent=False):
        """Mesaj gonder (thread-safe, rate-limited)"""
        if not self.enabled:
            return False

        # Rate limit - kisa bekleme ile blokla (mesaji atma, gonder)
        with self._lock:
            now = time.time()
            elapsed = now - self.last_send
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
            self.last_send = time.time()

        try:
            url = "https://api.telegram.org/bot{0}/sendMessage".format(self.token)
            payload = {
                'chat_id': self.chat_id,
                'text': message,
                'parse_mode': 'HTML',
                'disable_notification': silent
            }
            response = requests.post(url, json=payload, timeout=5)
            if response.status_code == 200:
                log.info("[TG] Mesaj gonderildi ({0} karakter)".format(len(message)))
                return True
            else:
                log.warning("[TG] Gonderim hatasi: {0}".format(response.text[:100]))
                return False
        except Exception as e:
            log.warning("[TG] Baglanti hatasi: {0}".format(e))
            return False

    def notify_trade(self, trade):
        """Islem bildirimi"""
        side_emoji = "ALIS" if trade['side'] == 'buy' else "SATIS"
        profit = trade.get('profit', 0)
        profit_emoji = "+" if profit >= 0 else ""

        msg = (
            "<b>{0}</b> @ ${1:,.2f}\n"
            "Miktar: {2:.6f} BTC\n"
            "Sonuc: {3}\n"
            "K/Z: <b>{4}${5:.2f}</b>"
        ).format(
            side_emoji,
            trade['price'],
            trade['amount'],
            trade.get('reason', '-'),
            profit_emoji,
            profit
        )
        self.send(msg)

    def notify_position(self, position):
        """Pozisyon acildi bildirimi"""
        side_emoji = "ALIS" if position['side'] == 'buy' else "SATIS"
        msg = (
            "<b>Pozisyon acildi: {0}</b>\n"
            "Fiyat: ${1:,.2f}\n"
            "Miktar: {2:.6f} BTC"
        ).format(side_emoji, position['price'], position['amount'])
        self.send(msg)

    def notify_status(self, status, stats=None):
        """Durum degisikligi"""
        msg = "<b>Bot durumu: {0}</b>".format(status)
        if stats:
            msg += "\nBakiye: ${0:,.2f}".format(stats.get('current', 0))
            msg += "\nK/Z: {0}${1:.2f}".format(
                '+' if stats.get('profit', 0) >= 0 else '',
                stats.get('profit', 0)
            )
        self.send(msg)

    def notify_error(self, error_msg):
        """Hata bildirimi"""
        msg = "<b>HATA:</b>\n{0}".format(error_msg[:500])
        self.send(msg)

    def notify_daily_summary(self, stats):
        """Gunluk ozet"""
        msg = (
            "<b>Gunluk Ozet</b>\n"
            "Islem: {0}\n"
            "K/Z: {1}${2:.2f}\n"
            "Win Rate: {3:.1f}%"
        ).format(
            stats.get('total_trades', 0),
            '+' if stats.get('profit', 0) >= 0 else '',
            stats.get('profit', 0),
            stats.get('win_rate', 0)
        )
        self.send(msg)


class TelegramCommandListener:
    """Telegram'dan gelen komutlari dinler ve yanitlar"""

    def __init__(self, notifier, bot_ref=None):
        self.notifier = notifier
        self.bot_ref = bot_ref  # TradingBot instance
        self.token = notifier.token
        self.chat_id = notifier.chat_id
        self.enabled = notifier.enabled
        self.running = False
        self.thread = None
        self.last_update_id = 0
        self.poll_interval = 2.0  # saniye
        self._init_update_id()  # Mevcut en yuksek update_id'yi al

    def _init_update_id(self):
        """Baslangicta mevcut en yuksek update_id'yi al (eski mesajlari atla)"""
        try:
            url = "https://api.telegram.org/bot{0}/getUpdates".format(self.token)
            response = requests.get(url, params={'timeout': 1}, timeout=5)
            if response.status_code == 200:
                data = response.json()
                results = data.get('result', [])
                if results:
                    self.last_update_id = max(u['update_id'] for u in results)
                    log.info("[TG-CMD] Baslangic update_id: {0} ({1} eski mesaj atlandi)".format(
                        self.last_update_id, len(results)))
        except Exception as e:
            log.warning("[TG-CMD] Init update_id hatasi: {0}".format(e))

    def set_bot(self, bot_ref):
        """Bot referansini sonradan ata"""
        self.bot_ref = bot_ref

    def start(self):
        """Dinlemeyi baslat (arka plan thread)"""
        if not self.enabled:
            log.info("[TG-CMD] Komut dinleme devre disi")
            return
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(target=self._poll_loop, daemon=True)
        self.thread.start()
        log.info("[TG-CMD] Komut dinleme basladi (/yardim)")

    def stop(self):
        """Dinlemeyi durdur"""
        self.running = False

    def _poll_loop(self):
        """Ana polling dongusu"""
        poll_count = 0
        while self.running:
            try:
                updates = self._get_updates()
                poll_count += 1
                if updates:
                    log.info("[TG-CMD] {0} yeni update alindi (poll #{1})".format(len(updates), poll_count))
                for update in updates:
                    self._handle_update(update)
            except Exception as e:
                log.warning("[TG-CMD] Poll hatasi: {0}".format(e))
            time.sleep(self.poll_interval)

    def poll_once(self):
        """Tek seferlik poll - ana donguden cagrilmak uzere"""
        try:
            updates = self._get_updates()
            log.info("[TG-CMD] poll_once: {0} mesaj (last_id={1})".format(len(updates), self.last_update_id))
            for update in updates:
                self._handle_update(update)
            return len(updates)
        except Exception as e:
            log.warning("[TG-CMD] Poll hatasi: {0}".format(e))
            return 0

    def _get_updates(self):
        """Telegram'dan yeni mesajlari al"""
        try:
            url = "https://api.telegram.org/bot{0}/getUpdates".format(self.token)
            params = {
                'offset': self.last_update_id + 1,
                'timeout': 1,
                'allowed_updates': ['message']
            }
            response = requests.get(url, params=params, timeout=10)
            if response.status_code != 200:
                log.warning("[TG-CMD] getUpdates HTTP {0}".format(response.status_code))
                return []
            data = response.json()
            if not data.get('ok'):
                log.warning("[TG-CMD] getUpdates not ok: {0}".format(data))
                return []
            results = data.get('result', [])
            if results:
                log.info("[TG-CMD] getUpdates: {0} mesaj, offset={1}".format(len(results), self.last_update_id + 1))
                for u in results:
                    log.info("[TG-CMD] RAW: {0}".format(u))
            return results
        except Exception as e:
            log.warning("[TG-CMD] getUpdates exception: {0}".format(e))
            return []

    def _handle_update(self, update):
        """Gelen mesaji isle"""
        try:
            self.last_update_id = update['update_id']
            message = update.get('message', {})
            text = message.get('text', '').strip()
            chat_id = str(message.get('chat', {}).get('id', ''))

            log.info("[TG-CMD] Mesaj alindi: chat={0} text={1}".format(chat_id, text[:50]))

            # Sadece bizim chat_id'den gelen mesajlari kabul et
            if chat_id != str(self.chat_id):
                log.info("[TG-CMD] Farkli chat_id, yoksayildi: {0} != {1}".format(chat_id, self.chat_id))
                return

            if not text or not text.startswith('/'):
                return

            command = text.split()[0].lower().split('@')[0]
            log.info("[TG-CMD] Komut islendi: {0}".format(command))
            self._dispatch(command)
        except Exception as e:
            log.warning("[TG-CMD] Handle hatasi: {0}".format(e))

    def _dispatch(self, command):
        """Komutu ilgili handler'a yonlendir"""
        handlers = {
            '/kar': self._cmd_profit,
            '/k': self._cmd_profit,
            '/islemler': self._cmd_trades,
            '/i': self._cmd_trades,
            '/durum': self._cmd_status,
            '/d': self._cmd_status,
            '/pozisyon': self._cmd_positions,
            '/p': self._cmd_positions,
            '/fiyat': self._cmd_price,
            '/f': self._cmd_price,
            '/yardim': self._cmd_help,
            '/y': self._cmd_help,
            '/help': self._cmd_help,
            '/start': self._cmd_help,
            '/grid': self._cmd_grid,
            '/g': self._cmd_grid,
            '/risk': self._cmd_risk,
            '/r': self._cmd_risk,
            '/metrikler': self._cmd_metrics,
            '/metrik': self._cmd_metrics,
            '/m': self._cmd_metrics,
            '/kelly': self._cmd_kelly,
            '/orderbook': self._cmd_orderbook,
            '/ob': self._cmd_orderbook,
            '/trailing': self._cmd_trailing,
            '/trail': self._cmd_trailing,
            '/koruma': self._cmd_guard,
            '/gosterge': self._cmd_indicators,
            '/ind': self._cmd_indicators,
            '/health': self._cmd_health,
            '/futures': self._cmd_futures,
            '/f': self._cmd_futures,
            '/ai': self._cmd_llm,
            '/analiz': self._cmd_llm,
        }
        handler = handlers.get(command)
        if handler:
            try:
                handler()
            except Exception as e:
                self.notifier.send("Hata: {0}".format(e))
        else:
            self.notifier.send("Bilinmeyen komut: {0}\n\n/yardim yazin".format(command))

    def _get_state(self):
        """Bot durumunu guvenli sekilde al"""
        # Global state'i dashboard.server'dan al
        try:
            from dashboard.server import state
            return state
        except Exception:
            return None

    def _cmd_profit(self):
        """/kar - Anlik kar/zarar"""
        state = self._get_state()
        if not state:
            self.notifier.send("Bot henuz hazir degil")
            return

        d = state.data
        dca = d.get('dca') or {}
        if dca.get('enabled'):
            self.notifier.send(
                "<b>KAR / ZARAR</b> (DCA botu)\n\n"
                "Bugun kapanan: <b>{0:+.2f}$</b> ({1} islem)\n"
                "Toplam kapanan: {2:+.2f}$ ({3} islem, {4} karli)\n"
                "Su an acik: {5:+.2f}$\n"
                "Bakiye: {6:.2f}$".format(
                    dca.get('day_pnl', 0), dca.get('day_closed', 0), dca.get('pnl_total', 0),
                    dca.get('closed_total', 0), dca.get('won_total', 0), dca.get('open_pnl', 0),
                    d.get('balance', 0)))
            return
        profit = d.get('profit', 0)
        balance = d.get('balance', 0)
        initial = d.get('initial_balance', 10000)
        total_trades = d.get('total_trades', 0)
        win_rate = d.get('win_rate', 0)
        daily_pnl = d.get('daily_pnl', 0)

        profit_pct = (profit / initial * 100) if initial > 0 else 0
        emoji = "+" if profit >= 0 else ""

        msg = (
            "<b>ANLIK K/Z</b>\n\n"
            "Toplam K/Z: <b>{0}${1:.2f}</b> ({2}%)\n"
            "Bakiye: ${3:,.2f}\n"
            "Baslangic: ${4:,.2f}\n"
            "Gunluk K/Z: ${5:.2f}\n"
            "Toplam Islem: {6}\n"
            "Win Rate: {7:.1f}%"
        ).format(emoji, profit, profit_pct, balance, initial, daily_pnl, total_trades, win_rate)
        self.notifier.send(msg)

    def _cmd_trades(self):
        """/islemler - Son islemler"""
        state = self._get_state()
        if not state:
            self.notifier.send("Bot henuz hazir degil")
            return

        trades = state.data.get('trades', [])[:10]      # en yeni once
        if not trades:
            self.notifier.send("Henuz islem yok")
            return

        lines = ["<b>SON ISLEMLER</b>\n"]
        total_profit = 0
        for t in trades:
            # ONEMLI: Eski kayitlarda price/time None olabilir (market
            # emirlerde order['price'] None geliyordu). ".format" None
            # uzerinde cagrilinca hata veriyordu ve komut komple
            # basarisiz oluyordu.
            try:
                # side = pozisyonun yonu: kapanista borsadaki emir bunun tersidir
                side = "ALIS" if (t.get('side') == 'buy') != bool(t.get('closed')) else "SATIS"
                profit = float(t.get('profit') or 0)
                total_profit += profit
                emoji = "+" if profit >= 0 else ""

                t_price = t.get('price')
                t_price = float(t_price) if t_price is not None else 0.0
                t_time = str(t.get('time') or '')
                t_time = t_time[-8:-3] if len(t_time) >= 5 else t_time

                lines.append("{0} {1}{2} @ ${3}{4}".format(
                    t_time, _coin(t), side, _price(t_price),
                    " | {0}${1:.2f}".format(emoji, profit) if t.get('closed') or profit else ''))
            except Exception:
                continue

        total_emoji = "+" if total_profit >= 0 else ""
        lines.append("\n<b>Son 10 toplam: {0}${1:.2f}</b>".format(total_emoji, total_profit))
        self.notifier.send("\n".join(lines))

    def _cmd_status(self):
        """/durum - Bot durumu"""
        state = self._get_state()
        if not state:
            self.notifier.send("Bot henuz hazir degil")
            return

        d = state.data
        running = d.get('running', False)
        paused = d.get('paused', False)
        if running and not paused:
            status = "Calisiyor"
        elif paused:
            status = "Duraklatildi"
        else:
            status = "Durdu"
        mode = d.get('mode', '-')

        sig = d.get('signal', {})
        sig_text = sig.get('signal', '-') if isinstance(sig, dict) else (sig or '-')

        msg = (
            "<b>BOT DURUMU</b>\n\n"
            "Durum: <b>{0}</b>\n"
            "Mod: {1}\n"
            "Fiyat: ${2:,.2f}\n"
            "Sinyal: {3}\n"
            "Guven: {4}%\n"
            "Aktif Strateji: {5}"
        ).format(
            status,
            mode,
            d.get('price', 0),
            sig_text,
            d.get('confidence', 0) or 0,
            d.get('active_strategy', '-') or '-'
        )
        self.notifier.send(msg)

    def _cmd_positions(self):
        """/pozisyon - Acik pozisyonlar"""
        state = self._get_state()
        if not state:
            self.notifier.send("Bot henuz hazir degil")
            return

        positions = state.data.get('positions', [])
        if not positions:
            self.notifier.send("Acik pozisyon yok")
            return

        lines = ["<b>ACIK POZISYONLAR</b>\n"]
        for p in positions:
            lines.append("{0}{1} @ ${2} | {3:+.2f}%{4}".format(
                _coin(p), "LONG" if p.get('side') == 'buy' else "SHORT", _price(p.get('entry_price')),
                float(p.get('pnl_pct') or 0), " | hedef ${0}".format(_price(p['tp'])) if p.get('tp') else ''))
        dca = state.data.get('dca') or {}
        if dca.get('enabled'):
            lines.append("\nToplam pozisyon: {0:.2f}$ / en fazla {1:.2f}$\nAcik kar/zarar: <b>{2:+.2f}$</b>".format(
                dca.get('total_notional', 0), dca.get('cap_usd', 0), dca.get('open_pnl', 0)))
        self.notifier.send("\n".join(lines))

    def _cmd_price(self):
        """/fiyat - Guncel fiyat"""
        state = self._get_state()
        if not state:
            self.notifier.send("Bot henuz hazir degil")
            return

        d = state.data
        dca = d.get('dca') or {}
        if dca.get('enabled'):
            self.notifier.send("<b>FIYATLAR</b> (trend yonu)\n\n" + "\n".join(
                "{0}{1} {2}".format(_coin(c), '$' + _price(c['price']) if c.get('price') else 'fiyat yok',
                                    {1: '▲', -1: '▼'}.get(c.get('dir'), '-')) for c in dca.get('coins') or []))
            return
        msg = (
            "<b>{3}</b>\n\n"
            "Fiyat: <b>${0:,.2f}</b>\n"
            "Grid Alt: ${1:,.2f}\n"
            "Grid Ust: ${2:,.2f}"
        ).format(d.get('price', 0), d.get('grid_lower', 0), d.get('grid_upper', 0),
                 str(d.get('symbol') or 'BTC/USDT').split(':')[0])
        self.notifier.send(msg)

    def _cmd_grid(self):
        """/grid - Grid seviyeleri"""
        state = self._get_state()
        if not state:
            self.notifier.send("Bot henuz hazir degil")
            return

        levels = state.data.get('grid_levels', [])
        if not levels:
            self.notifier.send("Grid henuz kurulmadi")
            return

        lines = ["<b>GRID SEVIYELERI</b>\n"]
        for lvl in levels:
            side = "AL" if lvl['side'] == 'buy' else "SAT"
            status = "ACIK" if lvl['open'] else "beklemede"
            pnl = lvl.get('pnl_pct', 0)
            pnl_str = " {0}{1:.2f}%".format("+" if pnl >= 0 else "", pnl) if lvl['open'] else ""
            lines.append("L{0} {1} ${2:,.0f} | {3}{4}".format(lvl['index'], side, lvl['price'], status, pnl_str))

        self.notifier.send("\n".join(lines))

    def _cmd_risk(self):
        """/risk - Risk yonetimi"""
        state = self._get_state()
        if not state:
            self.notifier.send("Bot henuz hazir degil")
            return

        d = state.data
        msg = (
            "<b>RISK YONETIMI</b>\n\n"
            "Gunluk Kayip: ${0:.2f} / ${1:.2f}\n"
            "Gunluk Islem: {2} / {3}\n"
            "Ardisik Kayip: {4} / {5}\n"
            "Durum: {6}"
        ).format(
            d.get('daily_loss', 0),
            d.get('daily_loss_limit', 25),
            d.get('daily_trades', 0),
            d.get('max_daily_trades', 20),
            d.get('consecutive_losses', 0),
            d.get('max_consecutive_losses', 3),
            "Islem yapabilir" if d.get('can_trade', True) else "DURDU"
        )
        self.notifier.send(msg)

    def _cmd_help(self):
        """/yardim - Komut listesi"""
        msg = (
            "<b>BOT KOMUTLARI</b>\n\n"
            "/kar - Anlik kar/zarar\n"
            "/islemler - Son 10 islem\n"
            "/durum - Bot durumu\n"
            "/pozisyon - Acik pozisyonlar\n"
            "/fiyat - Guncel BTC fiyati\n"
            "/grid - Grid seviyeleri\n"
            "/risk - Risk yonetimi\n"
            "/metrikler - Sharpe/Sortino/Calmar\n"
            "/kelly - Pozisyon boyutlandirma\n"
            "/orderbook - Emir defteri sinyali\n"
            "/trailing - Trailing stop durumu\n"
            "/koruma - Drawdown/circuit breaker\n"
            "/gosterge - ATR/MACD/Bollinger\n"
            "/health - Bot saglik durumu\n"
            "/futures - Kaldirac/funding/OI\n"
            "/ai - AI piyasa analizi\n"
            "/yardim - Bu mesaj"
        )
        self.notifier.send(msg)

    def _cmd_guard(self):
        """/koruma - Risk koruma katmani"""
        d = self._get_state()
        if not d:
            self.notifier.send("Bot henuz hazir degil")
            return

        r = d.data.get('risk', {})
        sl = d.data.get('slippage', {})

        cb = r.get('circuit_open', False)
        dd_paused = r.get('drawdown_paused', False)

        msg = (
            "<b>RISK KORUMASI</b>\n\n"
            "Max Drawdown: <b>-{0}%</b> / -{1}%\n"
            "Equity Tepe: ${2}\n"
            "Circuit Breaker: {3}\n"
            "Son hatalar: {4}\n\n"
            "Spread: {5}% (limit {6}%)\n"
            "Engellenen emir: {7}\n\n"
            "Durum: {8}"
        ).format(
            fmt_num(r.get('current_drawdown', 0), 2),
            fmt_num(r.get('max_drawdown_limit', 15), 1),
            fmt_num(r.get('equity_peak', 0), 2),
            '<b>AÇIK</b>' if cb else 'Kapalı',
            r.get('recent_errors', 0),
            fmt_num(sl.get('last_spread_pct', 0), 3),
            fmt_num(sl.get('max_spread_pct', 0), 2),
            sl.get('blocked_count', 0),
            '⛔ DURAKLATILDI' if (cb or dd_paused) else '✅ Islem yapabilir'
        )
        self.notifier.send(msg)

    def _cmd_indicators(self):
        """/gosterge - Teknik gostergeler"""
        d = self._get_state()
        if not d:
            self.notifier.send("Bot henuz hazir degil")
            return

        ind = d.data.get('indicators', {})
        if not ind or not ind.get('atr'):
            self.notifier.send("Gostergeler henuz hesaplanmadi")
            return

        bb = ind.get('bollinger', {})
        mac = ind.get('macd', {})
        mtf = d.data.get('mtf', {})

        msg = (
            "<b>TEKNIK GOSTERGELER</b>\n\n"
            "ATR(14): ${0} ({1}%)\n"
            "MACD: {2} | Sinyal: {3}\n"
            "MACD capraz: {4}\n"
            "BB ust/alt: ${5} / ${6}\n"
            "BB %B: {7} | Bant: {8}%\n"
            "VWAP: ${9} ({10}%)"
        ).format(
            fmt_num(ind.get('atr', 0), 2), fmt_num(ind.get('atr_pct', 0), 2),
            fmt_num(mac.get('macd', 0), 2), fmt_num(mac.get('signal', 0), 2),
            mac.get('cross', 'none'),
            fmt_num(bb.get('upper', 0), 0), fmt_num(bb.get('lower', 0), 0),
            fmt_num(bb.get('percent_b', 0), 2), fmt_num(bb.get('bandwidth', 0), 2),
            fmt_num(ind.get('vwap', 0), 2), fmt_num(ind.get('vwap_diff_pct', 0), 2)
        )

        if mtf.get('enabled') and mtf.get('timeframes'):
            msg += "\n\n<b>MTF:</b> {0} ({1}%) | AL {2} / SAT {3}".format(
                mtf.get('consensus', 'NEUTRAL'),
                fmt_num(mtf.get('confidence', 0), 0),
                mtf.get('votes_buy', 0), mtf.get('votes_sell', 0))

        sigs = ind.get('signals') or []
        if sigs:
            msg += "\n\n• " + "\n• ".join(sigs[:4])

        self.notifier.send(msg)

    def _cmd_health(self):
        """/health - Bot saglik durumu"""
        d = self._get_state()
        if not d:
            self.notifier.send("Bot henuz hazir degil")
            return

        running = d.data.get('running', False)
        paused = d.data.get('paused', False)
        price = d.data.get('price', 0)
        r = d.data.get('risk', {})
        mode = d.data.get('mode', '-')
        watch = d.data.get('watch_mode', False)

        items = [
            ('Bot', 'Calisiyor' if running else 'Durdu'),
            ('Mod', mode + (' (IZLEME)' if watch else '')),
            ('Duraklatildi', 'Evet' if paused else 'Hayir'),
            ('Fiyat', '$' + fmt_num(price, 2)),
            ('Bakiye', '$' + fmt_num(d.data.get('balance', 0), 2)),
            ('Drawdown', '-' + fmt_num(r.get('current_drawdown', 0), 2) + '%'),
            ('Circuit', 'ACIK' if r.get('circuit_open') else 'Kapali'),
            ('Islem', str(d.data.get('total_trades', 0)))
        ]

        ok = running and price > 0 and not r.get('circuit_open')

        msg = ("<b>" + ("✅ SAGLIKLI" if ok else "⚠️ KONTROL GEREKLI") + "</b>\n\n")
        for k, v in items:
            msg += "{0}: {1}\n".format(k, v)

        self.notifier.send(msg)

    def _cmd_futures(self):
        """/futures - Futures, funding, open interest"""
        d = self._get_state()
        if not d:
            self.notifier.send("Bot henuz hazir degil")
            return

        fu = d.data.get('futures', {})
        if not fu or not fu.get('enabled'):
            self.notifier.send(
                "⚠️ Futures modu KAPALI.\n\n"
                "Acmak icin .env dosyasinda:\n"
                "FUTURES_ENABLED=true\n"
                "LEVERAGE=1\n"
                "MAX_LEVERAGE=3\n\n"
                "⚠️ Kaldiracli islem yüksek risklidir.")

        liq = fu.get('liquidation', {})
        fund = fu.get('funding', {})
        oi = fu.get('open_interest', {})
        risk = fu.get('liquidation_risk', {})

        msg = (
            "<b>FUTURES</b>\n\n"
            "Sembol: {0}\n"
            "Kaldirac: {1}x / {2}x\n"
            "Margin: {3}\n"
            "Equity: ${4}\n"
            "Pozisyon: {5}\n\n"
            "Funding: {6}% ({7})\n"
            "Open Interest: {8} ({9})\n"
            "Liq. mesafe: {10}%\n\n"
            "{11}"
        ).format(
            fu.get('symbol', '-'),
            fu.get('leverage', 1), fu.get('max_leverage', 3),
            fu.get('margin_mode', '-'),
            fmt_num(fu.get('equity', 0), 2),
            fu.get('open_positions', 0),
            fmt_num(fund.get('current_pct', 0), 4),
            fund.get('direction', '-'),
            fmt_num(oi.get('open_interest', 0), 2),
            oi.get('trend', '-'),
            fmt_num(liq.get('distance_pct', 100), 2),
            ('⛔ ' + risk.get('reason', 'Tehlike')) if not risk.get('safe', True) else '✅ Guvenli'
        )
        self.notifier.send(msg)

    def _cmd_llm(self):
        """/ai - LLM piyasa analizi"""
        d = self._get_state()
        if not d:
            self.notifier.send("Bot henuz hazir degil")
            return

        lm = d.data.get('llm', {})
        if not lm or not lm.get('enabled'):
            self.notifier.send(
                "⚠️ LLM analizi KAPALI.\n\n"
                "Acmak icin .env dosyasinda:\n"
                "LLM_ENABLED=true\n"
                "LLM_PROVIDER=openai\n"
                "LLM_API_KEY=sk-...\n"
                "LLM_MODEL=gpt-4o-mini")
            return

        an = lm.get('analysis') or {}
        if not an:
            self.notifier.send("AI analizi henuz tamamlanmadi.\n"
                               "Bir sonraki dongude sonuc gelir.")
            return

        risks = '\n'.join('• ' + r for r in (an.get('risks') or []))

        msg = (
            "<b>AI PIYASA ANALIZI</b>\n\n"
            "Sinyal: <b>{0}</b> (guc {1}%)\n"
            "Model: {2}\n\n"
            "{3}\n\n"
            "{4}"
        ).format(
            an.get('signal', '-'),
            fmt_num(an.get('confidence', 0), 0),
            an.get('model', '-'),
            an.get('reasoning', '-'),
            ('Riskler:\n' + risks) if risks else ''
        )

        if an.get('suggested_order_usdt'):
            msg += "\n\nOnerilen emir: ${0}".format(
                fmt_num(an['suggested_order_usdt'], 0))

        self.notifier.send(msg)

    def _cmd_metrics(self):
        """/metrikler - Performans metrikleri"""
        d = self._get_state()
        if not d:
            self.notifier.send("Bot henuz hazir degil")
            return

        m = d.data.get('metrics', {})
        if not m or not m.get('total_trades'):
            self.notifier.send("Henuz yeterli islem verisi yok")
            return

        def cls(v, good=1, bad=0):
            return 'profit' if v >= good else ('loss' if v < bad else 'warn')

        msg = (
            "<b>PERFORMANS METRIKLERI</b>\n\n"
            "Islem: {0} | Win Rate: {1}%\n"
            "Sharpe: <b>{2}</b> | Sortino: {3}\n"
            "Calmar: {4} | Max DD: -{5}%\n"
            "Profit Factor: {6}\n"
            "Expectancy: ${7}\n"
            "Ort. Kazanc: ${8} | Ort. Kayip: -${9}\n"
            "Toplam K/Z: {10}${11}"
        ).format(
            m.get('total_trades', 0), fmt_num(m.get('win_rate', 0), 1),
            fmt_num(m.get('sharpe', 0), 2), fmt_num(m.get('sortino', 0), 2),
            fmt_num(m.get('calmar', 0), 2), fmt_num(m.get('max_drawdown', 0), 2),
            fmt_num(m.get('profit_factor', 0), 2), fmt_num(m.get('expectancy', 0), 3),
            fmt_num(m.get('avg_win', 0), 2), fmt_num(m.get('avg_loss', 0), 2),
            '+' if m.get('total_profit', 0) >= 0 else '', fmt_num(m.get('total_profit', 0), 2)
        )
        self.notifier.send(msg)

    def _cmd_kelly(self):
        """/kelly - Pozisyon boyutlandirma"""
        d = self._get_state()
        if not d:
            self.notifier.send("Bot henuz hazir degil")
            return

        k = d.data.get('kelly', {})
        f = d.data.get('fifo', {})
        if not k:
            self.notifier.send("Kelly motoru kapali")
            return

        msg = (
            "<b>KELLY & FIFO</b>\n\n"
            "Kelly carpani: {0}x\n"
            "Son emir tutari: ${1}\n"
            "Max cap: %{2}\n"
            "FIFO lot: {3} | BTC: {4}\n"
            "Ort. giris: ${5}"
        ).format(
            fmt_num(k.get('fraction', 0), 2), fmt_num(k.get('last_size', 0), 2),
            fmt_num(k.get('max_cap_pct', 0) * 100, 0),
            f.get('lot_count', 0), fmt_num(f.get('total_btc', 0), 6),
            fmt_num(f.get('avg_price', 0), 2)
        )
        self.notifier.send(msg)

    def _cmd_orderbook(self):
        """/orderbook - Emir defteri sinyali"""
        d = self._get_state()
        if not d:
            self.notifier.send("Bot henuz hazir degil")
            return

        ob = d.data.get('orderbook', {})
        ge = d.data.get('grid_engine', {})

        if not ob or not ob.get('analyzed'):
            self.notifier.send("Order book analizi bekleniyor...")
            return

        msg = (
            "<b>ORDER BOOK</b>\n\n"
            "Sinyal: <b>{0}</b> (guc: %{1})\n"
            "Imbalance: {2}\n"
            "Alis hacmi: {3} | Satis: {4}\n"
            "Spread: {5}%\n"
            "Trailing aktif: {6} / {7}"
        ).format(
            ob.get('signal', '-'), fmt_num(ob.get('strength', 0) * 100, 0),
            fmt_num(ob.get('imbalance', 0), 3),
            fmt_num(ob.get('bid_volume', 0), 3), fmt_num(ob.get('ask_volume', 0), 3),
            fmt_num(ob.get('spread_pct', 0), 3),
            ge.get('trailing_active', 0), ge.get('open_positions', 0)
        )
        self.notifier.send(msg)

    def _cmd_trailing(self):
        """/trailing - Trailing stop durumu"""
        d = self._get_state()
        if not d:
            self.notifier.send("Bot henuz hazir degil")
            return

        ge = d.data.get('grid_engine', {})
        levels = ge.get('levels', [])
        open_lv = [l for l in levels if l.get('open')]

        if not open_lv:
            self.notifier.send("Acik pozisyon yok")
            return

        lines = ["<b>TRAILING DURUMU</b>\n"]
        for l in open_lv:
            pnl = l.get('pnl_pct') or 0
            emoji = '+' if pnl >= 0 else ''
            lines.append(
                "L{0} {1} @ ${2} | {3}{4:.2f}%".format(
                    l.get('index'), 'AL' if l.get('side') == 'buy' else 'SAT',
                    fmt_num(l.get('entry_price', 0), 2), emoji, pnl)
            )
        lines.append("\nAktif trailing: {0}".format(ge.get('trailing_active', 0)))
        self.notifier.send("\n".join(lines))


# Global instance
notifier = None
command_listener = None


def init_notifier():
    """Global notifier olustur"""
    global notifier, command_listener
    notifier = TelegramNotifier()
    command_listener = TelegramCommandListener(notifier)
    return notifier


def get_notifier():
    """Notifier'i al (yoksa olustur)"""
    if notifier is None:
        init_notifier()
    return notifier


def get_command_listener():
    """Command listener'i al"""
    if command_listener is None:
        init_notifier()
    return command_listener
