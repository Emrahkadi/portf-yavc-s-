"""
LLM Piyasa Analizi
OpenAI / Anthropic / Ollama ile gunluk piyasa ozeti + strateji onerisi.
Anahtarsiz calisir (LLM_ENABLED=false ise hic cagri yapmaz).
"""
import json
import re
import time
import threading

from config import Config
from bot.logger import log


class LLMAnalyzer:
    """
    Piyasa durumunu LLM'e analiz ettirir.
    Ciktilar: signal (BUY/SELL/HOLD), confidence, reasoning, risks
    """

    def __init__(self):
        self.enabled = Config.LLM_ENABLED
        self.provider = Config.LLM_PROVIDER
        self.model = Config.LLM_MODEL
        self.base_url = Config.LLM_BASE_URL
        self.api_key = Config.LLM_API_KEY
        self.last_analysis = {}
        self.last_run = 0
        self.error_count = 0
        self.lock = threading.Lock()
        self.cache = {}

        if self.enabled and not self.api_key and self.provider != 'ollama':
            log.warning("[LLM] API anahtari yok - LLM analizi devre disi")
            self.enabled = False

        if self.enabled:
            log.info("[LLM] Aktif: {0} / {1} | her {2} dk".format(
                self.provider, self.model, Config.LLM_INTERVAL_MINUTES))

    # ------------------------------------------------------------------
    def _build_prompt(self, context):
        """LLM icin istem olustur"""
        return (
            "Sen deneyimli bir kripto para trader'isin. Asagidaki piyasa "
            "verilerini analiz et ve JSON formatinda yanit ver.\n\n"
            "PIYASA VERILERI:\n"
            "{ctx}\n\n"
            "ANALIZ KURALLARI:\n"
            "1. Sinyal secenekleri: BUY, SELL, HOLD\n"
            "2. confidence: 0-100 arasi (sinyal ne kadar guclu)\n"
            "3. reasoning: 2-3 cumle, hangi gostergelere baktigini ve neden "
            "o karari verdigini anlat\n"
            "4. risks: 1-3 kisa risk maddesi (string listesi)\n"
            "5. suggested_grid_pct: grid araligi yuzdesi (1-15 arasi oner)\n"
            "6. suggested_order_usdt: onerilen emir tutari (5-500 USDT)\n\n"
            "ONEMLI: Sadece gecerli JSON dondur. Markdown code block kullanma. "
            "Gerekce gercek piyasa verisine dayansin, uydurma.\n\n"
            "JSON FORMATI:\n"
            '{{"signal": "BUY|SELL|HOLD", "confidence": 0-100, '
            '"reasoning": "...", "risks": ["..."], '
            '"suggested_grid_pct": 0-10, "suggested_order_usdt": 0-500}}'
        ).format(ctx=json.dumps(context, ensure_ascii=False, indent=2))

    # ------------------------------------------------------------------
    def build_context(self, state_data, indicators=None, orderbook=None,
                      futures=None, mtf=None):
        """Analiz icin piyasa baglami olustur"""
        if not state_data:
            return {}

        risk = state_data.get('risk') or {}
        metrics = state_data.get('metrics') or {}
        signal = state_data.get('signal') or {}
        grid = state_data.get('grid') or {}
        ind = indicators or state_data.get('indicators') or {}

        ctx = {
            'symbol': state_data.get('symbol', 'BTC/USDT'),
            'price': state_data.get('price'),
            'balance': state_data.get('balance'),
            'profit_pct': state_data.get('profit_pct'),
            'total_trades': state_data.get('total_trades'),
            'win_rate': state_data.get('win_rate'),
            'technical_signal': signal.get('signal') if isinstance(signal, dict) else None,
            'rsi': signal.get('rsi') if isinstance(signal, dict) else None,
            'trend': grid.get('trend'),
            'volatility_pct': grid.get('volatility'),
            'grid_range': [grid.get('lower'), grid.get('upper')],
            'grid_levels': len(grid.get('levels') or []),
            'indicators': {
                'atr': ind.get('atr'),
                'atr_pct': ind.get('atr_pct'),
                'macd': (ind.get('macd') or {}).get('macd'),
                'macd_signal': (ind.get('macd') or {}).get('signal'),
                'macd_cross': (ind.get('macd') or {}).get('cross'),
                'bb_percent_b': (ind.get('bollinger') or {}).get('percent_b'),
                'bb_bandwidth': (ind.get('bollinger') or {}).get('bandwidth'),
                'vwap': ind.get('vwap'),
                'vwap_diff_pct': ind.get('vwap_diff_pct')
            },
            'orderbook': {
                'signal': (orderbook or {}).get('signal'),
                'imbalance': (orderbook or {}).get('imbalance'),
                'bid_volume': (orderbook or {}).get('bid_volume'),
                'ask_volume': (orderbook or {}).get('ask_volume')
            },
            'risk': {
                'current_drawdown_pct': risk.get('current_drawdown'),
                'daily_loss': risk.get('daily_loss'),
                'daily_trades': risk.get('daily_trades'),
                'consecutive_losses': risk.get('consecutive_losses')
            },
            'performance': {
                'sharpe': metrics.get('sharpe'),
                'profit_factor': metrics.get('profit_factor'),
                'max_drawdown': metrics.get('max_drawdown')
            }
        }

        if mtf and mtf.get('enabled'):
            ctx['multi_timeframe'] = {
                'consensus': mtf.get('consensus'),
                'confidence': mtf.get('confidence'),
                'votes_buy': mtf.get('votes_buy'),
                'votes_sell': mtf.get('votes_sell')
            }

        if futures and futures.get('enabled'):
            ctx['futures'] = {
                'leverage': futures.get('leverage'),
                'funding_rate_pct': futures.get('funding', {}).get('current_pct'),
                'funding_direction': futures.get('funding', {}).get('direction'),
                'open_interest': futures.get('open_interest', {}).get('open_interest'),
                'oi_trend': futures.get('open_interest', {}).get('trend'),
                'liquidation_distance_pct': futures.get('liquidation', {}).get('distance_pct')
            }

        return ctx

    # ------------------------------------------------------------------
    def analyze(self, context, force=False):
        """
        Piyasayi analiz ettir.
        Returns: dict
        """
        if not self.enabled:
            return {}

        with self.lock:
            # Rate limit / cache
            elapsed = time.time() - self.last_run
            if not force and self.last_run and elapsed < (Config.LLM_INTERVAL_MINUTES * 60):
                remaining = int((Config.LLM_INTERVAL_MINUTES * 60) - elapsed)
                return self.last_analysis

            if not context:
                return {}

            try:
                prompt = self._build_prompt(context)
                raw = self._call_llm(prompt)

                if not raw:
                    return self.last_analysis

                parsed = self._parse_response(raw)
                if parsed:
                    self.last_analysis = parsed
                    self.last_run = time.time()
                    self.error_count = 0
                    log.info("[LLM] Analiz: {0} (guc {1}%) - {2}".format(
                        parsed.get('signal', '?'),
                        parsed.get('confidence', 0),
                        (parsed.get('reasoning') or '')[:80]))
                    return parsed

            except Exception as e:
                self.error_count += 1
                log.warning("[LLM] Analiz hatasi: {0}".format(e))
                return self.last_analysis

        return self.last_analysis

    # ------------------------------------------------------------------
    def _call_llm(self, prompt):
        """LLM saglayicisini cagir"""
        try:
            if self.provider == 'anthropic':
                return self._call_anthropic(prompt)
            elif self.provider == 'ollama':
                return self._call_ollama(prompt)
            return self._call_openai(prompt)
        except Exception as e:
            log.warning("[LLM] API hatasi: {0}".format(e))
            return None

    def _call_openai(self, prompt):
        """OpenAI uyumlu API"""
        import requests

        base = self.base_url or 'https://api.openai.com/v1'
        url = '{0}/chat/completions'.format(base.rstrip('/'))

        payload = {
            'model': self.model,
            'messages': [
                {'role': 'system',
                 'content': 'Sen deneyimli bir kripto para trader\'sin. '
                            'Sadece JSON formatinda yanit ver.'},
                {'role': 'user', 'content': prompt}
            ],
            'temperature': Config.LLM_TEMPERATURE,
            'max_tokens': Config.LLM_MAX_TOKENS,
            'response_format': {'type': 'json_object'}
        }

        headers = {
            'Authorization': 'Bearer {0}'.format(self.api_key),
            'Content-Type': 'application/json'
        }

        r = requests.post(url, json=payload, headers=headers,
                          timeout=Config.LLM_TIMEOUT)
        if r.status_code != 200:
            log.warning("[LLM] HTTP {0}: {1}".format(
                r.status_code, r.text[:200]))
            return None

        data = r.json()
        return data['choices'][0]['message']['content']

    def _call_anthropic(self, prompt):
        """Anthropic Claude API"""
        import requests

        base = self.base_url or 'https://api.anthropic.com/v1'
        url = '{0}/messages'.format(base.rstrip('/'))

        payload = {
            'model': self.model,
            'max_tokens': Config.LLM_MAX_TOKENS,
            'temperature': Config.LLM_TEMPERATURE,
            'messages': [{'role': 'user', 'content': prompt}]
        }

        headers = {
            'x-api-key': self.api_key,
            'anthropic-version': '2023-06-01',
            'Content-Type': 'application/json'
        }

        r = requests.post(url, json=payload, headers=headers,
                          timeout=Config.LLM_TIMEOUT)
        if r.status_code != 200:
            log.warning("[LLM] HTTP {0}: {1}".format(
                r.status_code, r.text[:200]))
            return None

        data = r.json()
        parts = data.get('content', [])
        return ''.join(p.get('text', '') for p in parts if p.get('type') == 'text')

    def _call_ollama(self, prompt):
        """Yerel Ollama"""
        import requests

        base = self.base_url or 'http://localhost:11434'
        url = '{0}/api/generate'.format(base.rstrip('/'))

        payload = {
            'model': self.model,
            'prompt': prompt,
            'stream': False,
            'format': 'json',
            'options': {'temperature': Config.LLM_TEMPERATURE}
        }

        r = requests.post(url, json=payload, timeout=Config.LLM_TIMEOUT * 4)
        if r.status_code != 200:
            log.warning("[LLM] HTTP {0}: {1}".format(
                r.status_code, r.text[:200]))
            return None

        return r.json().get('response', '')

    # ------------------------------------------------------------------
    def _parse_response(self, raw):
        """LLM yanitini JSON'a cevir"""
        if not raw:
            return None

        text = raw.strip()

        # Markdown code block temizle
        text = re.sub(r'^```(?:json)?\s*', '', text)
        text = re.sub(r'\s*```$', '', text)

        # Ilk { ... } blogunu bul
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match:
            text = match.group(0)

        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            log.warning("[LLM] JSON parse hatasi: {0}".format(raw[:200]))
            return None

        # Normalize
        signal = str(data.get('signal', 'HOLD')).upper().strip()
        if signal not in ('BUY', 'SELL', 'HOLD'):
            signal = 'HOLD'

        try:
            confidence = float(data.get('confidence', 0))
        except (TypeError, ValueError):
            confidence = 0.0
        confidence = max(0.0, min(100.0, confidence))

        risks = data.get('risks', [])
        if isinstance(risks, str):
            risks = [risks]
        if not isinstance(risks, list):
            risks = []

        result = {
            'signal': signal,
            'confidence': round(confidence, 1),
            'reasoning': str(data.get('reasoning', ''))[:800],
            'risks': [str(r)[:200] for r in risks[:5]],
            'suggested_grid_pct': _safe_float(data.get('suggested_grid_pct')),
            'suggested_order_usdt': _safe_float(data.get('suggested_order_usdt')),
            'timestamp': time.time(),
            'model': self.model,
            'provider': self.provider
        }

        # Gerekce zorunlu - yoksa guveni dusur
        if not result['reasoning']:
            result['confidence'] = round(result['confidence'] * 0.5, 1)

        return result

    # ------------------------------------------------------------------
    def boost_confidence(self, base_confidence, llm_result):
        """
        LLM analizi guveni etkiler mi?
        - LLM HOLD ise guveni dusurur
        - LLM mevcut sinyali destekliyorsa artirir
        Returns: (new_confidence, note)
        """
        if not self.enabled or not llm_result:
            return base_confidence, ''

        llm_conf = llm_result.get('confidence', 0)
        if llm_conf < Config.LLM_MIN_CONFIDENCE:
            return base_confidence, ''

        llm_signal = llm_result.get('signal', 'HOLD')
        llm_dir = 1 if llm_signal == 'BUY' else (-1 if llm_signal == 'SELL' else 0)

        return base_confidence, llm_dir

    def get_status(self):
        """Dashboard icin"""
        return {
            'enabled': self.enabled,
            'provider': self.provider,
            'model': self.model,
            'interval_minutes': Config.LLM_INTERVAL_MINUTES,
            'error_count': self.error_count,
            'last_run': self.last_run,
            'seconds_since_run': round(time.time() - self.last_run, 1)
                              if self.last_run else None,
            'analysis': self.last_analysis
        }


def _safe_float(val, default=0.0):
    try:
        f = float(val)
        if f != f or f in (float('inf'), float('-inf')):
            return default
        return f
    except (TypeError, ValueError):
        return default
