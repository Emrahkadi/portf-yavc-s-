# -*- coding: utf-8 -*-
"""
2026-12-21 gecesi canli loglarinda gorulen 3 sorun:

1. Trail stop 3 islemi brut +$0.04-0.06 / komisyon ~$0.05 ile NET ~0
   kapatti (taban "giris + komisyon + %0.02" idi).
2. Grid her yeniden baslatmada mevcut fiyatin etrafinda kuruldugu icin
   orta seviye aninda "dokunulmus" sayildi; 3 islem devirden saniyeler
   sonra acildi.
3. Futures short acikken on kontrol kontrati varlik sanip "-5 USDT"
   hesapladi ve her baslangicta "Toplam varlik cok az" HATASI yazdi.
"""
import unittest
from unittest.mock import MagicMock, patch

from config import Config
from bot.grid_engine import GridEngine
from run_bot import TradingBot


def _engine(lower, upper, levels=5, spot=False):
    eng = GridEngine()
    eng.spot_mode = spot
    eng.fee_rate = 0.001
    with patch('bot.grid_engine.log'):
        eng.setup(lower, upper, levels)
    return eng


class TestTrailingLocksNetProfit(unittest.TestCase):

    def test_short_trail_floor_leaves_net_profit(self):
        eng = _engine(1515.0, 1561.0)
        lv = [l for l in eng.levels if l.side == 'sell'][0]
        entry = 1538.13
        eng.open_position(lv, entry)
        with patch.object(Config, 'TRAILING_MIN_PROFIT_PCT', 0.15):
            # %0.5 lehte hareket -> trail aktif
            eng.update_trailing(lv, entry * 0.995, 1.0, 0.3)
            res = eng.update_trailing(lv, entry * 0.995, 1.0, 0.3)
        self.assertTrue(res['activated'])
        stop = lv.position['trailing_stop']
        gross_pct = (entry - stop) / entry * 100
        net_pct = gross_pct - 0.001 * 2 * 100
        self.assertGreaterEqual(net_pct, 0.15 - 1e-9)

    def test_does_not_activate_below_floor(self):
        eng = _engine(1515.0, 1561.0)
        lv = [l for l in eng.levels if l.side == 'buy'][0]
        eng.open_position(lv, 1500.0)
        with patch.object(Config, 'TRAILING_MIN_PROFIT_PCT', 0.15):
            # %0.3 lehte: komisyon (0.2) + 0.15 + 0.05 tamponun altinda
            res = eng.update_trailing(lv, 1500.0 * 1.003, 1.0, 0.3)
        self.assertFalse(res['activated'])
        self.assertFalse(res['stop_hit'])


class TestNoInstantOpenAfterSetup(unittest.TestCase):

    def test_mid_level_not_opened_on_first_tick(self):
        """Grid fiyatin etrafinda kuruldu: ilk tick'te hicbir sey acilmaz."""
        eng = _engine(1478.0, 1523.0)
        mid = eng.levels[2]
        self.assertEqual(mid.side, 'sell')
        acts = eng.update(mid.price + 0.01)   # tam orta seviyede/ustunde
        self.assertEqual(acts['to_open'], [])

    def test_opens_after_price_comes_back_to_level(self):
        eng = _engine(1478.0, 1523.0)
        mid = eng.levels[2]
        eng.update(mid.price + 0.01)          # kurulus: aninda yok
        eng.update(mid.price - 5.0)           # fiyat asagida -> seviye kurulur
        acts = eng.update(mid.price + 0.5)    # geri geldi -> ac
        self.assertIn(mid, acts['to_open'])

    def test_far_levels_armed_immediately_and_retry(self):
        """Uzaktaki seviye hemen kurulur; engellenen giris sonraki
        dongulerde tekrar denenir (davranis korunur)."""
        eng = _engine(1478.0, 1523.0)
        low = eng.levels[0]                   # buy
        eng.update(1500.0)
        self.assertTrue(low.armed)
        self.assertIn(low, eng.update(low.price - 1)['to_open'])
        self.assertIn(low, eng.update(low.price - 2)['to_open'])

    def test_spot_mode_same_rule(self):
        eng = _engine(1478.0, 1523.0, spot=True)
        top_buy = eng.levels[-1]
        self.assertEqual(eng.update(top_buy.price - 0.01)['to_open'].count(top_buy), 0)


class TestPreflightFuturesEquity(unittest.TestCase):

    def test_short_contracts_not_counted_as_negative_assets(self):
        bot = TradingBot.__new__(TradingBot)
        bot.watch_mode = False
        bot.mode = 'live'
        bot.futures = MagicMock()
        bot.exchange = MagicMock()
        bot.exchange.get_balance.return_value = {'total': 20.57, 'free': 11.5}
        bot.exchange.get_btc_balance.return_value = -0.017   # ETH short
        bot.exchange.get_ticker.return_value = {'last': 1500.0}
        bot.trading_symbol = 'ETH/USDT:USDT'
        bot.grid_info = {'lower': 1478.0}
        with patch('run_bot.log') as lg, \
                patch.object(Config, 'API_KEY', 'k'), \
                patch.object(Config, 'SECRET', 's'), \
                patch.object(Config, 'DAILY_LOSS_LIMIT', 2.0), \
                patch.object(Config, 'ORDER_AMOUNT', 8.5):
            ok = bot._preflight_check()
        self.assertTrue(ok, bot._preflight_errors)
        msgs = ' '.join(str(c) for c in lg.warning.call_args_list)
        self.assertNotIn('Gunluk kayip limiti', msgs)


if __name__ == '__main__':
    unittest.main()
