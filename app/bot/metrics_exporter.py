"""
Prometheus Metrik Toplayici
/metrics endpoint'i icin Prometheus formatinda metrik uretir.
Harici bagimlilik yok - sadece standart kutuphane.
"""
import threading
import time

from bot.logger import log


class MetricsCollector:
    """
    Bot metriklerini toplar ve Prometheus text formatinda sunar.
    Varsayilan registry (global) kullanmaz - bot tek process oldugu icin
    sadece kendi metriklerini yonetir.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.started_at = time.time()
        self.started_wall = time.time()

        # Sayaclar
        self.counters = {
            'bot_trades_total': 0,
            'bot_trades_win_total': 0,
            'bot_trades_loss_total': 0,
            'bot_orders_sent_total': 0,
            'bot_orders_failed_total': 0,
            'bot_orders_blocked_total': 0,
            'bot_partial_closes_total': 0,
            'bot_errors_total': 0,
            'bot_cycles_total': 0,
            'bot_signals_total': 0,
            'bot_risk_blocks_total': 0,
            'bot_circuit_breaker_trips_total': 0,
            'bot_drawdown_pauses_total': 0,
            'bot_telegram_messages_total': 0,
            'bot_api_calls_total': 0,
        }

        # Gauge'lar (anlik degerler)
        self.gauges = {
            'bot_price_usdt': 0.0,
            'bot_balance_usdt': 0.0,
            'bot_equity_usdt': 0.0,
            'bot_profit_usdt': 0.0,
            'bot_profit_pct': 0.0,
            'bot_daily_pnl_usdt': 0.0,
            'bot_win_rate_pct': 0.0,
            'bot_sharpe_ratio': 0.0,
            'bot_sortino_ratio': 0.0,
            'bot_calmar_ratio': 0.0,
            'bot_profit_factor': 0.0,
            'bot_expectancy_usdt': 0.0,
            'bot_max_drawdown_pct': 0.0,
            'bot_current_drawdown_pct': 0.0,
            'bot_open_positions': 0,
            'bot_grid_positions': 0,
            'bot_confidence_pct': 0.0,
            'bot_rsi': 0.0,
            'bot_atr': 0.0,
            'bot_vwap': 0.0,
            'bot_orderbook_imbalance': 0.0,
            'bot_spread_pct': 0.0,
            'bot_leverage': 1.0,
            'bot_funding_rate_pct': 0.0,
            'bot_open_interest_btc': 0.0,
            'bot_liquidation_distance_pct': 0.0,
            'bot_market_regime': 0.0,
            'bot_llm_confidence_pct': 0.0,
        }

        # Etiketli metrikler
        self.labeled = {
            'bot_trade_result_total': {},      # {result: value}
            'bot_signal_total': {},            # {signal: value}
            'bot_order_type_total': {},        # {type: value}
            'bot_log_level_total': {},         # {level: value}
        }

    # ------------------------------------------------------------------
    def inc(self, name, amount=1):
        """Sayac artir"""
        with self.lock:
            if name in self.counters:
                self.counters[name] += amount

    def inc_labeled(self, name, label, amount=1):
        """Etiketli sayac artir"""
        with self.lock:
            self.labeled.setdefault(name, {})
            self.labeled[name][label] = self.labeled[name].get(label, 0) + amount

    def set(self, name, value):
        """Gauge set et"""
        with self.lock:
            if name in self.gauges:
                try:
                    self.gauges[name] = float(value)
                except (TypeError, ValueError):
                    pass

    def set_many(self, values):
        """Coklu gauge set"""
        with self.lock:
            for k, v in values.items():
                if k in self.gauges:
                    try:
                        self.gauges[k] = float(v)
                    except (TypeError, ValueError):
                        pass

    # ------------------------------------------------------------------
    def update_from_state(self, state_data):
        """Dashboard state'inden gauge'leri guncelle"""
        if not state_data:
            return

        risk = state_data.get('risk') or {}
        metrics = state_data.get('metrics') or {}
        ind = state_data.get('indicators') or {}
        ob = state_data.get('orderbook') or {}
        sl = state_data.get('slippage') or {}
        signal = state_data.get('signal') or {}
        grid_engine = state_data.get('grid_engine') or {}

        macd = ind.get('macd') or {}
        mtf = state_data.get('mtf') or {}
        futures = state_data.get('futures') or {}
        llm = state_data.get('llm') or {}

        pf = metrics.get('profit_factor', 0)
        if pf == 'inf':
            pf = 999

        self.set_many({
            'bot_price_usdt': state_data.get('price', 0),
            'bot_balance_usdt': state_data.get('balance', 0),
            'bot_equity_usdt': state_data.get('equity', 0),
            'bot_profit_usdt': state_data.get('profit', 0),
            'bot_profit_pct': state_data.get('profit_pct', 0),
            'bot_daily_pnl_usdt': state_data.get('daily_pnl', 0),
            'bot_win_rate_pct': state_data.get('win_rate', 0),
            'bot_sharpe_ratio': metrics.get('sharpe', 0),
            'bot_sortino_ratio': metrics.get('sortino', 0),
            'bot_calmar_ratio': metrics.get('calmar', 0),
            'bot_profit_factor': pf,
            'bot_expectancy_usdt': metrics.get('expectancy', 0),
            'bot_max_drawdown_pct': risk.get('max_drawdown', 0),
            'bot_current_drawdown_pct': risk.get('current_drawdown', 0),
            'bot_open_positions': grid_engine.get('open_positions', 0),
            'bot_confidence_pct': state_data.get('confidence', 0),
            'bot_rsi': (signal.get('rsi') if isinstance(signal, dict) else 0) or 0,
            'bot_atr': ind.get('atr', 0),
            'bot_vwap': ind.get('vwap', 0),
            'bot_orderbook_imbalance': ob.get('imbalance', 0),
            'bot_spread_pct': sl.get('last_spread_pct', 0),
            'bot_leverage': futures.get('leverage', 1),
            'bot_funding_rate_pct': futures.get('funding_rate_pct', 0),
            'bot_open_interest_btc': futures.get('open_interest', 0),
            'bot_liquidation_distance_pct': futures.get('liquidation_distance_pct', 100),
            'bot_llm_confidence_pct': llm.get('confidence', 0),
        })

        # MTF consensus -> regime gauge (-1 sell, 0 neutral, 1 buy)
        if mtf.get('enabled'):
            consensus = mtf.get('consensus', 'NEUTRAL')
            regime = 1.0 if consensus == 'BUY' else (-1.0 if consensus == 'SELL' else 0.0)
            self.set('bot_market_regime', regime)

    # ------------------------------------------------------------------
    def render(self):
        """Prometheus text formatinda metrikleri uret"""
        with self.lock:
            counters = dict(self.counters)
            gauges = dict(self.gauges)
            labeled = {k: dict(v) for k, v in self.labeled.items()}

        lines = []
        uptime = time.time() - self.started_at

        # --- Yardimci metrikler ---
        lines.append('# HELP bot_uptime_seconds Bot calisma suresi (saniye)')
        lines.append('# TYPE bot_uptime_seconds gauge')
        lines.append('bot_uptime_seconds {0:.2f}'.format(uptime))

        # --- Sayaclar ---
        for name, value in sorted(counters.items()):
            metric = name
            help_text = name.replace('_total', '') + ' toplami'
            lines.append('# HELP {0} {1}'.format(metric, help_text))
            lines.append('# TYPE {0} counter'.format(metric))
            lines.append('{0} {1}'.format(metric, value))

        # --- Gauge'lar ---
        for name, value in sorted(gauges.items()):
            lines.append('# HELP {0} {1}'.format(name, name.replace('_', ' ')))
            lines.append('# TYPE {0} gauge'.format(name))
            lines.append('{0} {1}'.format(name, value))

        # --- Etiketli metrikler ---
        for name, items in sorted(labeled.items()):
            if not items:
                continue
            lines.append('# HELP {0} {1}'.format(name, name.replace('_', ' ')))
            lines.append('# TYPE {0} counter'.format(name))
            for label, value in sorted(items.items()):
                lines.append('{0}{{label="{1}"}} {2}'.format(name, label, value))

        return '\n'.join(lines) + '\n'

    # ------------------------------------------------------------------
    def get_status(self):
        """Dashboard icin ozet"""
        with self.lock:
            return {
                'uptime_seconds': round(time.time() - self.started_at, 1),
                'counters': dict(self.counters),
                'total_counters': len(self.counters),
                'total_gauges': len(self.gauges),
                'endpoint': '/metrics'
            }

    def reset(self):
        """Sayaclari sifirla (test icin)"""
        with self.lock:
            for k in self.counters:
                self.counters[k] = 0
            for k in self.labeled:
                self.labeled[k] = {}
