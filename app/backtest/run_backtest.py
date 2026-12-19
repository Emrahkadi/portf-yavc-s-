#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gercek Binance mum verisiyle grid backtest (API anahtari GEREKMEZ).

Ornek:
    python backtest/run_backtest.py --symbol BTC/USDT:USDT --timeframe 15m --days 30 \
        --levels 10 --grid-pct 6 --margin 10 --leverage 3

Canli botla ayni GridEngine mantigini kullanir. Sonuc, gecmis
performanstir; gelecekteki kazanci GARANTI ETMEZ.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backtest.framework import BacktestFramework, print_report  # noqa: E402


def fetch_ohlcv(symbol, timeframe, days):
    import ccxt
    ex = ccxt.binance({'enableRateLimit': True,
                       'options': {'defaultType': 'future' if ':' in symbol else 'spot'}})
    since = ex.milliseconds() - int(days * 86400 * 1000)
    out = []
    while True:
        batch = ex.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
        if not batch:
            break
        out.extend(batch)
        since = batch[-1][0] + 1
        if len(batch) < 1000 or since >= ex.milliseconds():
            break
        time.sleep(ex.rateLimit / 1000.0)
    return out


def main():
    ap = argparse.ArgumentParser(description='Grid backtest (gercek veri)')
    ap.add_argument('--symbol', default='BTC/USDT:USDT')
    ap.add_argument('--timeframe', default='15m')
    ap.add_argument('--days', type=float, default=30)
    ap.add_argument('--levels', type=int, default=8)
    ap.add_argument('--grid-pct', type=float, default=6.0, help='toplam grid genisligi %%')
    ap.add_argument('--margin', type=float, default=10.0, help='seviye basina margin USDT')
    ap.add_argument('--leverage', type=int, default=1)
    ap.add_argument('--balance', type=float, default=100.0)
    ap.add_argument('--fee', type=float, default=None,
                    help='komisyon orani (varsayilan: futures 0.0005, spot 0.001)')
    ap.add_argument('--stop-pct', type=float, default=4.0)
    ap.add_argument('--max-positions', type=int, default=5)
    ap.add_argument('--spot', action='store_true', help='sadece long (spot)')
    ap.add_argument('--trend-ema', type=int, default=96, help='0 = trend filtresi kapali')
    ap.add_argument('--trend-th', type=float, default=0.5)
    ap.add_argument('--trail', type=float, default=0.0, help='trailing stop %% (0 = kapali, canli varsayilan)')
    ap.add_argument('--trail-act', type=float, default=0.3)
    ap.add_argument('--walk-forward', action='store_true')
    args = ap.parse_args()

    fee = args.fee if args.fee is not None else (0.001 if args.spot else 0.0005)
    print("Veri indiriliyor: {0} {1} son {2} gun...".format(
        args.symbol, args.timeframe, args.days))
    ohlcv = fetch_ohlcv(args.symbol, args.timeframe, args.days)
    print("{0} mum alindi".format(len(ohlcv)))

    bt = BacktestFramework(initial_balance=args.balance, fee_rate=fee, symbol=args.symbol)
    rep = bt.run_grid_backtest(ohlcv, levels=args.levels, grid_pct=args.grid_pct,
                               order_amount=args.margin, leverage=args.leverage,
                               stop_pct=args.stop_pct, max_positions=args.max_positions,
                               spot=args.spot, trend_ema=args.trend_ema,
                               trend_threshold_pct=args.trend_th,
                               trailing=(args.trail, args.trail_act) if args.trail > 0 else None)
    if not rep:
        print("Yetersiz veri")
        return 1
    print_report(rep, 'GRID BACKTEST - {0}'.format(args.symbol))
    print("Grid yeniden kurulum: {0} | Stop olaylari: {1} | Al-tut: %{2}".format(
        rep['grid_rebuilds'], rep['stop_events'], rep['buy_hold_pct']))
    if not rep['step_profitable']:
        print("UYARI: grid adimi komisyon + min kari karsilamiyor -> islem acilmadi. "
              "--levels azaltin veya --grid-pct artirin.")

    if args.walk_forward:
        wf = bt.walk_forward(ohlcv, param_grid={
            'levels': [6, 8, 10, 14], 'grid_pct': [3.0, 4.0, 6.0, 8.0],
            'order_amount': [args.margin]}, splits=3)
        print("Walk-forward verimlilik: %{0} | overfitting: {1}".format(
            wf.get('avg_efficiency'), wf.get('overfitting_risk')))
        print(wf.get('interpretation', ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
