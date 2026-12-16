"""
Multi-Timeframe Confluence
Farkli zaman dilimlerindeki sinyalleri birlestirerek guven artirir.
15m + 1h + 4h ayni yonu gosteriyorsa sinyal guclenir.
"""
from config import Config
from bot.logger import log


class MTFAnalyzer:
    """Coklu zaman dilimi sinyal birlestirici"""

    def __init__(self, timeframes=None, min_consensus=None,
                 min_confidence=None):
        self.timeframes = timeframes or Config.MTF_TIMEFRAMES
        self.min_consensus = (min_consensus if min_consensus is not None
                              else Config.MTF_MIN_CONSENSUS)
        self.min_confidence = (min_confidence if min_confidence is not None
                               else Config.MTF_MIN_CONFIDENCE)
        self.enabled = Config.MTF_ENABLED
        self.last_result = {
            'enabled': self.enabled,
            'timeframes': {},
            'consensus': 'NEUTRAL',
            'votes_buy': 0,
            'votes_sell': 0,
            'confidence': 0,
            'agree': False
        }

    # ------------------------------------------------------------------
    def analyze(self, fetch_ohlcv_fn, symbol, rsi_calc_fn, trend_calc_fn):
        """
        Her zaman dilimi icin sinyal hesapla ve birlestir.

        Args:
            fetch_ohlcv_fn: (symbol, timeframe, limit) -> ohlcv listesi
            symbol: islem cifti
            rsi_calc_fn: (closes, period) -> rsi
            trend_calc_fn: (closes) -> 'YUKSELEN'|'DUSEN'|'YATAY'

        Returns: dict
        """
        if not self.enabled:
            return self.last_result

        tf_signals = {}

        for tf in self.timeframes:
            try:
                ohlcv = fetch_ohlcv_fn(symbol, tf, 60)
                if not ohlcv or len(ohlcv) < 5:
                    continue

                closes = [c[4] for c in ohlcv]
                rsi = rsi_calc_fn(closes, Config.RSI_PERIOD)
                trend = trend_calc_fn(closes)
                price = closes[-1]

                # Sinyal mantigi
                if rsi < Config.RSI_OVERSOLD and trend == 'DUSEN':
                    sig = 'BUY'
                elif rsi > Config.RSI_OVERBOUGHT and trend == 'YUKSELEN':
                    sig = 'SELL'
                elif trend == 'DUSEN':
                    sig = 'BUY'
                elif trend == 'YUKSELEN':
                    sig = 'SELL'
                else:
                    sig = 'NEUTRAL'

                # Guven skoru
                if sig == 'BUY':
                    conf = min(100, 50 + (Config.RSI_OVERSOLD - rsi) * 1.5)
                elif sig == 'SELL':
                    conf = min(100, 50 + (rsi - Config.RSI_OVERBOUGHT) * 1.5)
                else:
                    conf = 30
                conf = max(0, min(100, round(conf, 1)))

                tf_signals[tf] = {
                    'signal': sig,
                    'rsi': round(rsi, 1),
                    'trend': trend,
                    'confidence': conf,
                    'price': round(price, 2)
                }

            except Exception as e:
                log.warning("[MTF] {0} analizi basarisiz: {1}".format(tf, e))

        if not tf_signals:
            self.last_result = {
                'enabled': self.enabled,
                'timeframes': {},
                'consensus': 'NEUTRAL',
                'votes_buy': 0,
                'votes_sell': 0,
                'confidence': 0,
                'agree': False
            }
            return self.last_result

        votes_buy = sum(1 for v in tf_signals.values() if v['signal'] == 'BUY')
        votes_sell = sum(1 for v in tf_signals.values() if v['signal'] == 'SELL')
        total = len(tf_signals)

        # Consensus
        if votes_buy >= self.min_consensus and votes_buy > votes_sell:
            consensus = 'BUY'
        elif votes_sell >= self.min_consensus and votes_sell > votes_buy:
            consensus = 'SELL'
        else:
            consensus = 'NEUTRAL'

        # Guven: consensus yonundeki oylarin ortalamasi
        if consensus == 'BUY':
            conf_list = [v['confidence'] for v in tf_signals.values()
                         if v['signal'] == 'BUY']
        elif consensus == 'SELL':
            conf_list = [v['confidence'] for v in tf_signals.values()
                         if v['signal'] == 'SELL']
        else:
            conf_list = [v['confidence'] for v in tf_signals.values()]

        confidence = round(sum(conf_list) / len(conf_list), 1) if conf_list else 0

        # Tum TF ayni yon degilse guveni dusur
        agree = (votes_buy == total or votes_sell == total)
        if not agree and consensus != 'NEUTRAL':
            confidence = round(confidence * 0.75, 1)

        result = {
            'enabled': self.enabled,
            'timeframes': tf_signals,
            'consensus': consensus,
            'votes_buy': votes_buy,
            'votes_sell': votes_sell,
            'confidence': confidence,
            'agree': agree
        }

        self.last_result = result
        log.info("[MTF] Consensus: {0} (guc {1}%) | BUY {2} / SELL {3} / TF {4}".format(
            consensus, confidence, votes_buy, votes_sell, total))

        return result

    # ------------------------------------------------------------------
    def boost_confidence(self, base_confidence, mtf_result):
        """
        MTF consensus uyumluysa guveni artir, degilse dusur.
        Returns: (new_confidence, note)
        """
        if not self.enabled or not mtf_result or not mtf_result.get('timeframes'):
            return base_confidence, ''

        consensus = mtf_result.get('consensus', 'NEUTRAL')
        if consensus == 'NEUTRAL':
            return base_confidence, ''

        mtf_conf = mtf_result.get('confidence', 0)
        if mtf_conf < self.min_confidence:
            return base_confidence, ''

        # Uyumlu: +%15, uyumsuz: -%20
        if consensus == 'BUY':
            # Fiyat sinyali BUY ise uyumlu
            return round(min(100, base_confidence + 15), 1), 'MTF uyum (BUY)'
        return round(max(0, base_confidence - 20), 1), 'MTF uyumsuz (SELL)'

    def get_status(self):
        """Dashboard icin"""
        return dict(self.last_result)
