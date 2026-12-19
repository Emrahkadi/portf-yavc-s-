"""
Backtest Framework - Walk-Forward + Monte Carlo

Profesyonel botlarda 3 seviye test:

1. BASIT BACKTEST
   Tarihsel veriyle strateji calistir, kâr/zarar olc.

2. WALK-FORWARD OPTIMIZATION
   Veriyi parcala bol. Ilk %60 ile parametre optimize et,
   %20 ile test et, %20 ile dogrula. Overfitting tespiti.

3. MONTE CARLO SIMULASYONU
   Islem sirasi karistir (shuffle) -> 1000 farkli sonuc.
   "En kotu senaryo" ve "medyan" bul -> risk profile cikar.

Girdi: ccxt ile cekilen OHLCV mum verisi
Cikti: detayli rapor + konsol tablosu
"""
import numpy as np



class BacktestFramework:
    """Grid stratejisi icin kapsamli backtest"""

    def __init__(self, initial_balance=10000.0, fee_rate=0.001, symbol='BTC/USDT'):
        self.initial_balance = initial_balance
        self.fee_rate = fee_rate
        self.symbol = symbol
        self.balance = initial_balance
        self.btc = 0.0
        self.trades = []
        self.equity = []
        self.peak = initial_balance

    # ==================================================================
    # 1) BASIT BACKTEST
    # ==================================================================
    def run_grid_backtest(self, ohlcv, levels=10, grid_pct=6.0,
                          order_amount=200, drop_pct=None, recovery=None,
                          leverage=1, stop_pct=4.0, max_positions=None,
                          spot=False, min_profit_pct=0.08,
                          trend_ema=0, trend_threshold_pct=0.5,
                          trailing=None):
        """
        GERCEK fiyat verisiyle grid backtest.

        KRITIK: Eski surum verilen mumlari YOK SAYIP yapay bir
        "once dus, sonra toparlan" fiyat yolu uretiyordu -> sonuc
        stratejiden bagimsiz ve hep iyimserdi. Ayrica kapanislar her
        seferinde SON islemin uzerine yaziliyordu.

        Bu surum canli botla AYNI GridEngine mantigini kullanir:
          - Seviyeler alt yarida ALIS, ust yarida SATIS (spot=False)
          - Kapanis: bir ust/alt seviyeye gelince
          - Grid stop-loss: fiyat araligin stop_pct disina cikarsa hepsi
            kapanir ve grid yeni fiyata gore yeniden kurulur
          - Komisyon: her bacakta notional x fee_rate
          - Adim komisyonu karsilamiyorsa islem acilmaz (canlidaki gibi)

        ohlcv: [[ts, open, high, low, close, volume], ...]
        order_amount: seviye basina MARGIN (USDT); notional = margin x kaldirac
        drop_pct / recovery: geriye donuk uyumluluk icin, kullanilmaz.
        """
        from bot.grid_engine import GridEngine

        self.balance = self.initial_balance
        self.btc = 0.0
        self.trades = []
        self.equity = []
        self.peak = self.initial_balance

        closes = [float(c[4]) for c in ohlcv if c and c[4]]
        if len(closes) < 10:
            return None

        leverage = max(1, int(leverage or 1))
        engine = GridEngine()
        engine.spot_mode = bool(spot)
        engine.fee_rate = self.fee_rate
        engine.min_profit_pct = float(min_profit_pct)
        engine.max_open_positions = int(max_positions or levels)
        engine.order_amount = float(order_amount) * leverage

        def build(center):
            lower = center * (1 - grid_pct / 200.0)
            upper = center * (1 + grid_pct / 200.0)
            engine.levels = []
            engine.setup(lower, upper, levels)
            return lower, upper

        lower, upper = build(closes[0])
        self.grid_rebuilds = 0
        self.stop_events = 0

        def close_level(lv, price, reason):
            pos = lv.position
            entry = float(pos['price'])
            amount = float(pos['amount'])
            gross = ((price - entry) if lv.side == 'buy' else (entry - price)) * amount
            fee = (entry + price) * amount * self.fee_rate
            net = gross - fee
            self.balance += net
            self.trades.append({
                'side': lv.side, 'entry': round(entry, 4), 'exit': round(price, 4),
                'amount': amount, 'gross': round(gross, 6), 'fee': round(fee, 6),
                'net': round(net, 6), 'profit': round(net, 6), 'reason': reason,
            })
            lv.position = None

        def margin_used():
            return sum(float(lv.position['price']) * float(lv.position['amount'])
                       for lv in engine.levels if lv.is_open) / leverage

        step_ok = engine.is_step_profitable()[0]
        from bot.trend_filter import TrendFilter
        tfilter = TrendFilter(trend_ema, trend_threshold_pct) if trend_ema else None
        self.filtered_opens = 0

        for price in closes:
            if tfilter:
                tfilter.update(price)
            # 1) Grid stop-loss (iki yonlu) + yeniden kurulum
            drop = (lower - price) / lower * 100
            rise = (price - upper) / upper * 100
            if drop >= stop_pct or rise >= stop_pct:
                if engine.get_open_levels():
                    self.stop_events += 1
                for lv in list(engine.get_open_levels()):
                    close_level(lv, price, 'GRID_STOP')
                lower, upper = build(price)
                self.grid_rebuilds += 1
                step_ok = engine.is_step_profitable()[0]

            actions = engine.update(price)

            # 1b) Trailing stop (canli botla ayni GridEngine.update_trailing)
            if trailing:
                for lv in list(engine.get_open_levels()):
                    t = engine.update_trailing(lv, price, trail_stop_pct=trailing[0],
                                               activation_pct=trailing[1])
                    if t['stop_hit']:
                        close_level(lv, price, 'TRAIL')

            # 2) Kapanislar
            for lv in actions['to_close']:
                if lv.is_open:
                    close_level(lv, price, 'GRID')

            # 3) Acilislar
            if step_ok:
                for lv in actions['to_open']:
                    if not engine.can_open(lv):
                        continue
                    if tfilter and not tfilter.allows(lv.side, price):
                        self.filtered_opens += 1
                        continue
                    notional = engine.order_amount
                    if self.balance - margin_used() < notional / leverage:
                        break
                    engine.open_position(lv, price)

            unreal = 0.0
            for lv in engine.get_open_levels():
                e = float(lv.position['price'])
                a = float(lv.position['amount'])
                unreal += ((price - e) if lv.side == 'buy' else (e - price)) * a
            eq = self.balance + unreal
            self.equity.append(eq)
            self.peak = max(self.peak, eq)

        # Donem sonu: acik pozisyonlar son fiyattan kapatilir
        for lv in list(engine.get_open_levels()):
            close_level(lv, closes[-1], 'END')

        rep = self._build_report()
        rep['grid_rebuilds'] = self.grid_rebuilds
        rep['filtered_opens'] = self.filtered_opens
        rep['stop_events'] = self.stop_events
        rep['step_profitable'] = step_ok
        rep['leverage'] = leverage
        rep['buy_hold_pct'] = round((closes[-1] / closes[0] - 1) * 100, 3)
        return rep

    # ==================================================================
    # 2) WALK-FORWARD OPTIMIZATION
    # ==================================================================
    def walk_forward(self, ohlcv, param_grid=None, splits=3):
        """
        Walk-forward analiz.
        Veriyi splits parcala bol, her birinde egit ve test et.
        """
        if param_grid is None:
            param_grid = {
                'levels': [8, 10, 12, 15],
                'grid_pct': [4.0, 6.0, 8.0],
                'order_amount': [50, 100, 200, 500]
            }

        n = len(ohlcv)
        if n < 60:
            return {'error': 'yetersiz veri ({0} mum)'.format(n)}

        chunk = n // splits
        results = []

        for s in range(splits):
            train_start = 0
            train_end = chunk * (s + 1)
            test_end = min(n, chunk * (s + 2))

            train_data = ohlcv[train_start:train_end]
            test_data = ohlcv[train_end:test_end] if test_end > train_end else None

            if test_data is None or len(test_data) < 10:
                continue

            # Egitim: en iyi parametreyi bul
            best_params = None
            best_profit = -float('inf')
            for levels in param_grid['levels']:
                for grid_pct in param_grid['grid_pct']:
                    for amount in param_grid['order_amount']:
                        rep = self.run_grid_backtest(
                            train_data, levels=levels, grid_pct=grid_pct,
                            order_amount=amount, drop_pct=0.5)
                        if rep and rep['net_profit'] > best_profit:
                            best_profit = rep['net_profit']
                            best_params = {
                                'levels': levels, 'grid_pct': grid_pct,
                                'order_amount': amount
                            }

            if not best_params:
                continue

            # Test: out-of-sample dogrulama
            test_rep = self.run_grid_backtest(
                test_data, drop_pct=0.5, **best_params)

            results.append({
                'split': s + 1,
                'train_size': len(train_data),
                'test_size': len(test_data),
                'params': best_params,
                'train_profit': round(best_profit, 2),
                'test_profit': round(test_rep['net_profit'], 2) if test_rep else 0,
                'test_roi': round(test_rep['roi_pct'], 3) if test_rep else 0,
                'efficiency': (round(test_rep['net_profit'] / best_profit * 100, 1)
                              if best_profit > 0 else 0)
            })

        avg_eff = np.mean([r['efficiency'] for r in results]) if results else 0

        return {
            'splits': results,
            'avg_efficiency': round(avg_eff, 1),
            'overfitting_risk': ('YUKSEK' if avg_eff < 40 else
                                'ORTA' if avg_eff < 70 else 'DUSUK'),
            'interpretation': self._interpret_walk_forward(avg_eff)
        }

    def _interpret_walk_forward(self, efficiency):
        if efficiency < 40:
            return ("Parametreler egitim verisine asiri uyum sagliyor "
                    "(overfitting). Gercek piyasada performans dusuk olabilir.")
        elif efficiency < 70:
            return "Kismi overfitting var. Daha genis/kaba parametre tavsiyesi edilir."
        return "Iyi: parametreler disarda da calisiyor, overfitting riski dusuk."

    # ==================================================================
    # 3) MONTE CARLO SIMULASYONU
    # ==================================================================
    def monte_carlo(self, trade_results, simulations=1000, seed=42):
        """
        Islem sirasi karistirip 1000 farkli sonuc hesapla.
        trade_results: [{'profit': float}, ...]
        """
        if not trade_results:
            return {'error': 'islem verisi yok'}

        profits = np.array([t['profit'] for t in trade_results], dtype=float)
        n = len(profits)
        rng = np.random.default_rng(seed)

        finals = []
        max_dds = []
        for _ in range(simulations):
            shuffled = rng.permutation(profits)
            equity = self.initial_balance
            peak = equity
            dd = 0.0
            for p in shuffled:
                equity += p
                peak = max(peak, equity)
                dd = max(dd, (peak - equity) / peak * 100)
            finals.append(equity)
            max_dds.append(dd)

        finals = np.array(finals)
        max_dds = np.array(max_dds)

        return {
            'simulations': simulations,
            'trades': n,
            'median_final': round(float(np.median(finals)), 2),
            'mean_final': round(float(np.mean(finals)), 2),
            'best_final': round(float(np.max(finals)), 2),
            'worst_final': round(float(np.min(finals)), 2),
            'p5_final': round(float(np.percentile(finals, 5)), 2),
            'p95_final': round(float(np.percentile(finals, 95)), 2),
            'median_max_dd': round(float(np.median(max_dds)), 2),
            'worst_max_dd': round(float(np.max(max_dds)), 2),
            'prob_profit': round(float(np.mean(finals > self.initial_balance) * 100), 1),
            'risk_of_ruin': round(float(np.mean(finals < self.initial_balance * 0.8) * 100), 1)
        }

    # ==================================================================
    def _build_report(self):
        """Rapor olustur"""
        gross = sum(t.get('gross', t['net']) for t in self.trades)
        fees = sum(t['fee'] for t in self.trades)
        closed = [t for t in self.trades if 'profit' in t]

        wins = [t for t in closed if t['profit'] > 0]
        losses = [t for t in closed if t['profit'] < 0]

        # Tum pozisyonlar run sonunda kapatildigi icin bakiye = son deger
        final_balance = self.balance
        net_profit = final_balance - self.initial_balance
        roi = (net_profit / self.initial_balance * 100) if self.initial_balance else 0

        max_dd = 0.0
        peak = self.initial_balance
        for eq in self.equity:
            peak = max(peak, eq)
            if peak > 0:
                max_dd = max(max_dd, (peak - eq) / peak * 100)

        return {
            'initial_balance': self.initial_balance,
            'final_balance': round(final_balance, 2),
            'net_profit': round(net_profit, 2),
            'gross_profit': round(gross, 2),
            'total_fees': round(fees, 2),
            'roi_pct': round(roi, 3),
            'total_trades': len(self.trades),
            'closed_trades': len(closed),
            'wins': len(wins),
            'losses': len(losses),
            'win_rate': round(len(wins) / len(closed) * 100, 1) if closed else 0,
            'avg_win': round(sum(t['profit'] for t in wins) / len(wins), 3) if wins else 0,
            'avg_loss': round(abs(sum(t['profit'] for t in losses) / len(losses)), 3) if losses else 0,
            'max_drawdown': round(max_dd, 2),
            'profit_factor': (round(sum(t['profit'] for t in wins) /
                                     max(abs(sum(t['profit'] for t in losses)), 0.0001), 2)
                              if closed else 0),
            'trades': self.trades
        }


def print_report(report, title='BACKTEST RAPORU'):
    """Konsol raporu"""
    print("")
    print("=" * 66)
    print("  {0}".format(title))
    print("=" * 66)
    print("  Baslangic bakiye : {0:>12,.2f} USDT".format(report['initial_balance']))
    print("  Bitis bakiyesi   : {0:>12,.2f} USDT".format(report['final_balance']))
    print("  NET KAR/ZARAR    : {0:>12,.2f} USDT".format(report['net_profit']))
    print("  ROI              : {0:>12,.3f} %".format(report['roi_pct']))
    print("  Komisyon         : {0:>12,.2f} USDT".format(report['total_fees']))
    print("-" * 66)
    print("  Islem sayisi     : {0:>12}".format(report['total_trades']))
    print("  Kapanan islem    : {0:>12}".format(report['closed_trades']))
    print("  Win Rate         : {0:>12,.1f} %".format(report['win_rate']))
    print("  Ort. kazanc      : {0:>12,.3f} USDT".format(report['avg_win']))
    print("  Ort. kayip       : {0:>12,.3f} USDT".format(report['avg_loss']))
    print("  Profit Factor    : {0:>12}".format(report['profit_factor']))
    print("  Max Drawdown     : {0:>12,.2f} %".format(report['max_drawdown']))
    print("=" * 66)
    print("")
