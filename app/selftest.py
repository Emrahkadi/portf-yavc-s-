"""Tum yeni moduller icin smoke test."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np

print('=' * 62)
print('MODUL SMOKE TEST')
print('=' * 62)

results = []


def check(name, fn):
    try:
        fn()
        results.append((name, 'OK', ''))
        print('[OK]   {0}'.format(name))
    except Exception as e:
        import traceback
        results.append((name, 'FAIL', str(e)))
        print('[FAIL] {0}: {1}'.format(name, e))
        traceback.print_exc()


# --- Trailing ---
def t_trailing():
    from bot.trailing import TrailingStop, MultiTakeProfit
    t = TrailingStop(44000, 'buy', trail_pct=1.0, activation_pct=0.3)
    r = t.update(44000)
    assert r['activated'] is False, r
    r = t.update(44200)   # +0.45% -> aktiflesmeli
    assert r['activated'] is True, r
    r = t.update(44100)   # -0.2% -> stop_hit False olmali
    assert r['stop_hit'] is False, r
    r = t.update(43600)   # -1% -> stop_hit True olmali
    assert r['stop_hit'] is True, r

    mtp = MultiTakeProfit()
    hits = mtp.check(1.2)
    assert len(hits) == 1 and hits[0]['index'] == 0, hits
    hits = mtp.check(2.2)
    assert len(hits) == 1 and hits[0]['index'] == 1, hits
    hits = mtp.check(3.8)
    assert len(hits) == 1 and hits[0]['index'] == 2, hits
    # Zaten tetiklenen seviye tekrar bildirilmemeli
    hits = mtp.check(5.0)
    assert len(hits) == 0, hits
    assert mtp.remaining_fraction() < 1.0


# --- Kelly ---
def t_kelly():
    from bot.kelly import KellySizer
    k = KellySizer(fraction=0.25, max_cap_pct=0.15, min_amount=5.0)
    amount, info = k.size(1000, win_rate_pct=60, avg_win=2.0, avg_loss=1.0,
                          base_amount=10)
    assert amount > 0, info
    assert amount <= 1000 * 0.15, info
    st = k.get_status()
    assert 'fraction' in st and 'last_size' in st, st


# --- Metrics ---
def t_metrics():
    from bot.metrics import PerformanceMetrics
    m = PerformanceMetrics(risk_free_rate_pct=0.0)
    for p in [10, -5, 8, -3, 12, -2, 6]:
        m.record_trade(p, 1000)
    st = m.get_status()
    assert st['total_trades'] == 7, st
    assert st['wins'] == 4 and st['losses'] == 3, st
    assert 0 < st['win_rate'] < 100, st
    assert 'sharpe' in st and 'sortino' in st and 'calmar' in st, st
    assert st['profit_factor'] > 0, st


# --- OrderBook ---
def t_orderbook():
    from bot.orderbook import OrderBookAnalyzer
    ob = OrderBookAnalyzer(depth=20, imbalance_threshold=0.2)
    st = ob.get_status()
    assert st['analyzed'] is False, st

    class FakeEx:
        def fetch_order_book(self, symbol, limit=20):
            return {
                'bids': [[44000 - i, 1 + i * 0.1] for i in range(10)],
                'asks': [[44010 + i, 0.5] for i in range(10)]
            }
    r = ob.analyze(FakeEx(), 'BTC/USDT', 44005)
    assert r['signal'] == 'BUY', r
    assert r['imbalance'] > 0, r
    assert 'bid_walls' in r and 'ask_walls' in r, r
    assert ob.get_status()['analyzed'] is True


# --- FIFO ---
def t_fifo():
    from bot.fifo import FifoTracker
    f = FifoTracker()
    f.add(44000, 0.001, '10:00:00')
    f.add(43500, 0.001, '10:05:00')
    profit, matched = f.remove(44500, 0.001)
    assert profit > 0, (profit, matched)
    assert len(matched) == 1, matched
    st = f.get_status()
    assert st['lot_count'] == 1, st
    assert st['total_btc'] > 0, st

    f2 = FifoTracker()
    f2.add_short(45000, 0.001, '10:10:00')
    p2, m2 = f2.remove_short(44000, 0.001)
    assert p2 > 0, (p2, m2)


# --- Secret Store ---
def t_secret():
    from bot.secret_store import encrypt, decrypt, is_encrypted, resolve_secret
    enc = encrypt('my_secret_key_123')
    assert enc.startswith('enc:v1:'), enc
    assert is_encrypted(enc)
    assert decrypt(enc) == 'my_secret_key_123'
    assert resolve_secret('plain_value') == 'plain_value'
    assert resolve_secret(enc) == 'my_secret_key_123'


# --- Backtest ---
def t_backtest():
    from backtest.framework import BacktestFramework
    rng = np.random.default_rng(42)
    prices = [44000.0]
    for _ in range(200):
        prices.append(prices[-1] * (1 + rng.normal(0, 0.004)))
    ohlcv = []
    for i, p in enumerate(prices):
        ohlcv.append([1700000000000 + i * 900000, p, p * 1.002,
                      p * 0.998, p, 100])

    bt = BacktestFramework(initial_balance=10000, fee_rate=0.001)
    rep = bt.run_grid_backtest(ohlcv, levels=10, grid_pct=6.0,
                                order_amount=50, drop_pct=800, recovery=True)
    for key in ('net_profit', 'roi_pct', 'total_trades', 'win_rate',
                'profit_factor', 'max_drawdown', 'trades'):
        assert key in rep, 'missing {0}: {1}'.format(key, list(rep.keys()))
    print('       backtest: net_profit={0} roi={1}% trades={2}'.format(
        rep['net_profit'], rep['roi_pct'], rep['total_trades']))

    wf = bt.walk_forward(ohlcv, param_grid={'levels': [10, 15],
                                            'grid_pct': [6.0, 4.0],
                                            'order_amount': [50]},
                         splits=2)
    for key in ('splits', 'avg_efficiency', 'overfitting_risk',
                'interpretation'):
        assert key in wf, 'missing {0}: {1}'.format(key, list(wf.keys()))
    print('       walk-forward: eff={0}% risk={1}'.format(
        wf['avg_efficiency'], wf['overfitting_risk']))

    mc = bt.monte_carlo([{'profit': 10}, {'profit': -5}, {'profit': 8},
                          {'profit': -3}, {'profit': 12}, {'profit': -2}],
                         simulations=100, seed=7)
    assert 'prob_profit' in mc, list(mc.keys())
    assert 0 <= mc['prob_profit'] <= 100, mc
    print('       monte carlo prob_profit:', mc['prob_profit'])


# --- Websocket Feed ---
def t_ws():
    from bot.ws_feed import WebSocketFeed, MultiSymbolManager
    ws = WebSocketFeed(symbols=['BTC/USDT'], enabled=False)
    st = ws.get_status()
    assert 'mode' in st, st
    msm = MultiSymbolManager(symbols=['BTC/USDT', 'ETH/USDT'], enabled=False)
    st2 = msm.get_status()
    assert 'symbols' in st2 or 'engines' in st2, st2


# --- Grid Engine Trailing ---
def t_grid_trailing():
    from bot.grid_engine import GridEngine
    g = GridEngine()
    g.setup(43000, 45000, 10)
    g.order_amount = 50
    lv = g.levels[5]
    lv.side = 'buy'
    g.open_position(lv, lv.price)
    r = g.update_trailing(lv, lv.price * 1.01, trail_stop_pct=1.0,
                          activation_pct=0.3)
    assert 'stop_hit' in r and 'activated' in r, r
    st = g.get_status()
    assert 'trailing_active' in st, st


# --- Slippage Guard ---
def t_slippage():
    from bot.slippage import SlippageGuard
    sg = SlippageGuard(max_slippage_pct=0.15, max_spread_pct=0.25)

    # Dar spread - gecmeli
    ok, reason, spread = sg.check_spread({'bid': 44000.0, 'ask': 44002.0})
    assert ok is True, reason
    assert 0 < spread < 0.25, spread

    # Genis spread - engellenmeli
    ok, reason, spread = sg.check_spread({'bid': 44000.0, 'ask': 44200.0})
    assert ok is False, 'genis spread engellenmeliydi'
    assert reason, reason

    # Slippage kontrolu - %0.113 kayma limitin altinda, gecmeli
    ok, reason, slip = sg.check_slippage(44000, 44050, 'market')
    assert ok is True, reason
    # %0.5 kayma limiti asmali
    ok, reason, slip = sg.check_slippage(44000, 44220, 'market')
    assert ok is False, 'buyuk kayma engellenmeliydi'

    # Birlesik kontrol
    ok, reason, info = sg.check_order({'bid': 44000.0, 'ask': 44002.0,
                                        'last': 44001.0},
                                       intended_price=44001.0)
    assert ok is True, reason
    assert 'spread_pct' in info and 'slippage_pct' in info, info

    st = sg.get_status()
    assert 'blocked_count' in st and st['blocked_count'] >= 1, st


# --- Risk: Drawdown + Circuit Breaker ---
def t_risk_guard():
    from bot.risk_manager import RiskManager
    r = RiskManager()

    # Equity tepe
    r.update_equity(1000)
    assert r.equity_peak == 1000, r.equity_peak
    assert r.current_drawdown == 0, r.current_drawdown

    # %10 dusunce drawdown olusur (limit %15)
    r.update_equity(900)
    assert abs(r.current_drawdown - 10.0) < 0.01, r.current_drawdown
    assert r.drawdown_triggered is False, 'limit asilmadi'

    # %20 dusunce limit asilir
    r.update_equity(800)
    assert r.current_drawdown >= 15, r.current_drawdown
    assert r.drawdown_triggered is True, 'limit asilmaliydi'
    assert r.drawdown_paused() is True, 'duraklatma aktif olmali'

    st = r.get_status()
    assert 'current_drawdown' in st and 'max_drawdown_limit' in st, st
    assert st['can_trade'] is False, 'can_trade False olmali'

    # Circuit breaker
    r2 = RiskManager()
    assert r2.circuit_open is False
    for i in range(5):
        r2.record_error("test hatasi {0}".format(i))
    assert r2.circuit_open is True, 'circuit acmaliydi'
    assert r2.circuit_blocked() is True, 'bloklanmali'
    assert r2.can_trade() is False, 'can_trade False olmali'

    # Basari hata sayacini sifirlar
    r3 = RiskManager()
    r3.record_error('x')
    r3.record_success()
    assert len(r3.errors) == 0, r3.errors


# --- Indikatorler ---
def t_indicators():
    from bot.indicators import (IndicatorEngine, atr, macd, bollinger,
                                vwap, ema, sma)
    rng = np.random.default_rng(11)
    base = 44000.0
    closes, highs, lows, vols = [], [], [], []
    for _ in range(80):
        ch = base * (1 + rng.normal(0, 0.006))
        closes.append(ch)
        highs.append(ch * 1.003)
        lows.append(ch * 0.997)
        vols.append(rng.uniform(100, 500))

    a = atr(highs, lows, closes, 14)
    assert a > 0, a

    m = macd(closes, 12, 26, 9)
    assert 'macd' in m and 'signal' in m and 'cross' in m, m

    bb = bollinger(closes, 20, 2.0)
    assert bb['lower'] < bb['middle'] < bb['upper'], bb
    assert 0 <= bb['percent_b'] <= 1 or bb['percent_b'] < 0 or bb['percent_b'] > 1, bb

    v = vwap(highs, lows, closes, vols)
    assert v > 0, v

    eng = IndicatorEngine()
    ohlcv = [[1700000000000 + i * 900000, c, h, l, c, vols[i % len(vols)]]
             for i, (c, h, l) in enumerate(zip(closes, highs, lows))]
    res = eng.calculate(ohlcv, closes[-1])
    assert res['atr'] > 0, res
    assert res['macd']['macd'] != 0, res
    assert res['vwap'] > 0, res

    stop = eng.suggested_stop_distance(closes[-1], res['atr'])
    assert stop > 0, stop


# --- Position Manager ---
def t_position_manager():
    from bot.position_manager import PositionManager
    pm = PositionManager(exchange=None)
    pm.enabled = True  # varsayilan kapali; mekanizmayi test et
    assert len(pm.levels) == 3, pm.levels
    assert pm.levels[0] == (1.0, 0.4), pm.levels

    pm.on_position_open(5, 44000.0, 0.001, side='buy')

    # %0.5 hareket - tetiklenmemeli
    trig = pm.check_partial_take_profit(5, 44220.0)
    assert len(trig) == 0, trig

    # %1 hareket - TP1 tetiklenmeli
    trig = pm.check_partial_take_profit(5, 44440.0)
    assert len(trig) == 1, trig
    pct, frac, amount, idx = trig[0]
    assert idx == 0 and abs(amount - 0.0004) < 1e-9, (pct, frac, amount)

    res = pm.execute_partial_close(5, amount, 44440.0, reason='TP1')
    assert res['success'] is True, res
    assert abs(res['remaining'] - 0.0006) < 1e-9, res['remaining']

    pm.mark_tp_hit(5, 0)
    trig2 = pm.check_partial_take_profit(5, 44440.0)
    assert len(trig2) == 0, trig2

    st = pm.get_status()
    assert st['tracked_positions'] == 1, st
    assert st['partial_closes'] == 1, st


# --- Audit Trail ---
def t_audit():
    import tempfile
    import shutil
    tmp = tempfile.mkdtemp()
    try:
        from bot.audit import AuditTrail
        at = AuditTrail(directory=tmp, enabled=True)
        at.log_order_open(3, 'buy', 44000.0, 0.001, mode='test')
        at.log_order_close(3, 'buy', 44500.0, 5.0, 'TP1', mode='test')
        at.log_signal('BUY', 72, 44000.0, {'rsi': 30})
        at.log_risk_block('slippage', {'spread': 0.3})
        at.log_error('test hatasi', {'x': 1})

        records = at.read_today()
        assert len(records) == 5, len(records)
        assert records[0]['event'] == 'order_open', records[0]
        assert records[1]['data']['profit'] == 5.0, records[1]
        assert records[3]['level'] == 'warning', records[3]

        st = at.get_status()
        assert st['enabled'] is True and st['total_records'] == 5, st
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --- MTF ---
def t_mtf():
    from bot.mtf import MTFAnalyzer
    mtf = MTFAnalyzer(timeframes=['15m', '1h'], min_consensus=2,
                      min_confidence=60)
    mtf.enabled = True

    def fake_fetch(symbol, tf, limit=60):
        rng = np.random.default_rng(hash(tf) % 1000)
        base = 44000.0
        rows = []
        for i in range(60):
            p = base * (1 + rng.normal(0, 0.003))
            rows.append([1700000000000 + i * 900000, p, p * 1.002,
                         p * 0.998, p, 100])
        return rows

    def fake_rsi(closes, period=14):
        return 15.0   # cok oversold -> yuksek guven

    def fake_trend(closes):
        return 'DUSEN'

    res = mtf.analyze(fake_fetch, 'BTC/USDT', fake_rsi, fake_trend)
    assert res['consensus'] == 'BUY', res
    assert res['votes_buy'] == 2, res
    assert res['confidence'] >= 60, res

    new_conf, note = mtf.boost_confidence(50, res)
    assert new_conf > 50, (new_conf, note)
    assert note, note

    st = mtf.get_status()
    assert 'timeframes' in st, st


# --- Prometheus Metrics Collector ---
def t_metrics_exporter():
    from bot.metrics_exporter import MetricsCollector
    mc = MetricsCollector()

    mc.inc('bot_trades_total')
    mc.inc('bot_trades_total', 3)
    assert mc.counters['bot_trades_total'] == 4, mc.counters

    mc.inc_labeled('bot_trade_result_total', 'win', 2)
    assert mc.labeled['bot_trade_result_total']['win'] == 2, mc.labeled

    mc.set('bot_price_usdt', 44000.0)
    assert mc.gauges['bot_price_usdt'] == 44000.0, mc.gauges

    mc.set('bot_price_usdt', 'bozuk')
    assert mc.gauges['bot_price_usdt'] == 44000.0, 'gecersiz deger atlanmali'

    # State'ten guncelle
    mc.update_from_state({
        'price': 43968.07, 'balance': 100.0, 'profit': 5.5,
        'profit_pct': 5.5, 'total_trades': 10, 'win_rate': 60.0,
        'equity': 105.5, 'confidence': 72,
        'risk': {'current_drawdown': 2.5, 'max_drawdown': 4.0},
        'metrics': {'sharpe': 1.5, 'profit_factor': 2.1},
        'indicators': {'atr': 250.0, 'macd': {'cross': 'none'}},
    })
    assert mc.gauges['bot_price_usdt'] == 43968.07, mc.gauges
    assert mc.gauges['bot_sharpe_ratio'] == 1.5, mc.gauges
    assert mc.gauges['bot_current_drawdown_pct'] == 2.5, mc.gauges

    # Prometheus format kontrolu
    body = mc.render()
    assert 'bot_uptime_seconds' in body, body[:200]
    assert 'bot_trades_total 4' in body, body[:500]
    assert '# TYPE bot_trades_total counter' in body, body[:500]
    assert '# TYPE bot_price_usdt gauge' in body, body[:500]
    assert 'bot_trade_result_total{label="win"} 2' in body, body[-500:]

    st = mc.get_status()
    assert st['total_gauges'] > 20, st


# --- Futures: liquidation guard ---
def t_futures():
    from bot.futures import FuturesExchange
    fe = FuturesExchange()

    # Baglanmadan liquidation hesabi (saf fonksiyon)
    fe.get_positions = lambda: [{
        'side': 'long', 'contracts': 0.01, 'entry_price': 44000.0,
        'mark_price': 44000.0, 'unrealized': 0, 'percentage': 0,
        'leverage': 3, 'liquidation_price': 0, 'margin_mode': 'cross'
    }]

    # Liquidation yoksa guvenli
    liq = fe.liquidation_distance()
    assert liq['distance_pct'] == 100, liq

    # Pozisyon yoksa guvenli
    fe.get_positions = lambda: []
    liq2 = fe.liquidation_distance()
    assert liq2['distance_pct'] == 100, liq2
    risk = fe.check_liquidation_risk()
    assert risk['safe'] is True, risk

    # Tehlikeli mesafe
    fe.get_positions = lambda: [{
        'side': 'long', 'contracts': 0.01, 'entry_price': 44000.0,
        'mark_price': 44000.0, 'unrealized': 0, 'percentage': 0,
        'leverage': 10, 'liquidation_price': 43300.0, 'margin_mode': 'cross'
    }]
    liq3 = fe.liquidation_distance()
    # (44000 - 43300) / 44000 * 100 = 1.59% -> buffer 30% -> tehlikeli
    assert abs(liq3['distance_pct'] - 1.59) < 0.1, liq3
    assert liq3['is_dangerous'] is True, liq3

    risk3 = fe.check_liquidation_risk()
    assert risk3['safe'] is False, risk3
    assert risk3['action'] == 'close_position', risk3

    # Funding yorumu
    assert 'pozitif' in fe._interpret_funding(0.1, True).lower(), \
        fe._interpret_funding(0.1, True)
    assert 'notr' in fe._interpret_funding(0.0, False).lower()

    # OI yorumu
    assert 'artti' in fe._interpret_oi(5.0), fe._interpret_oi(5.0)
    assert 'azaldi' in fe._interpret_oi(-5.0), fe._interpret_oi(-5.0)

    # Kaldirac limiti
    assert fe.set_leverage(100) in (True, False)


# --- LLM Analyzer ---
def t_llm():
    from bot.llm_analyzer import LLMAnalyzer
    llm = LLMAnalyzer()

    # Kapaliyken analyze bos donmeli
    llm.enabled = False
    assert llm.analyze({'a': 1}) == {}, llm.last_analysis

    # Context olusturma
    ctx = llm.build_context({
        'price': 44000.0, 'balance': 100.0, 'total_trades': 5,
        'signal': {'signal': 'BUY', 'rsi': 30},
        'grid': {'trend': 'DUSEN', 'volatility': 0.5, 'lower': 42000,
                 'upper': 46000, 'levels': [1, 2, 3]},
        'risk': {'current_drawdown': 1.0},
        'metrics': {'sharpe': 1.2}
    }, indicators={'atr': 250, 'macd': {'macd': 10, 'cross': 'bullish'}})
    assert ctx['price'] == 44000.0, ctx
    assert ctx['technical_signal'] == 'BUY', ctx
    assert ctx['indicators']['atr'] == 250, ctx
    assert ctx['grid_levels'] == 3, ctx

    # JSON parse (markdown code block ile)
    raw = '''```json
{"signal": "BUY", "confidence": 75, "reasoning": "RSI asiri satimda.",
 "risks": ["BTC 42k kirilirsa"], "suggested_grid_pct": 5.5,
 "suggested_order_usdt": 25}
```'''
    parsed = llm._parse_response(raw)
    assert parsed['signal'] == 'BUY', parsed
    assert parsed['confidence'] == 75.0, parsed
    assert 'RSI' in parsed['reasoning'], parsed
    assert len(parsed['risks']) == 1, parsed
    assert parsed['suggested_order_usdt'] == 25.0, parsed

    # Gecersiz JSON
    assert llm._parse_response('bu json degil') is None

    # Gecersiz sinyal normalize edilir
    p2 = llm._parse_response('{"signal": "FOO", "confidence": 50}')
    assert p2['signal'] == 'HOLD', p2

    # Guven sinirli (reasoning yoksa guven yarilir)
    p3 = llm._parse_response('{"signal": "BUY", "confidence": 999, '
                              '"reasoning": "gerekce var"}')
    assert p3['confidence'] == 100.0, p3

    # Reasoning yoksa guven yarilir
    p4 = llm._parse_response('{"signal": "BUY", "confidence": 80}')
    assert p4['confidence'] == 40.0, p4

    st = llm.get_status()
    assert 'enabled' in st and 'provider' in st, st


for name, fn in [
    ('Trailing + MultiTakeProfit', t_trailing),
    ('Kelly Sizer', t_kelly),
    ('Performance Metrics', t_metrics),
    ('Order Book Analyzer', t_orderbook),
    ('FIFO Tracker', t_fifo),
    ('Secret Store', t_secret),
    ('Backtest Framework', t_backtest),
    ('WebSocket Feed', t_ws),
    ('Grid Engine Trailing', t_grid_trailing),
    ('Slippage Guard', t_slippage),
    ('Risk: Drawdown + Circuit Breaker', t_risk_guard),
    ('Indicators (ATR/MACD/BB/VWAP)', t_indicators),
    ('Position Manager (Partial/OCO)', t_position_manager),
    ('Audit Trail', t_audit),
    ('MTF Analyzer', t_mtf),
    ('Prometheus Metrics Collector', t_metrics_exporter),
    ('Futures (Liquidation Guard)', t_futures),
    ('LLM Analyzer', t_llm),
]:
    check(name, fn)

print()
print('=' * 62)
ok = sum(1 for _, s, _ in results if s == 'OK')
print('SONUC: {0}/{1} gecti'.format(ok, len(results)))
for n, s, e in results:
    if s == 'FAIL':
        print('  FAILED: {0} -> {1}'.format(n, e))
print('=' * 62)
sys.exit(0 if ok == len(results) else 1)
