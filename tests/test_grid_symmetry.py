# -*- coding: utf-8 -*-
"""
2026-12-21: Bot 2 gun boyunca SADECE short acti (10/10 islem GRID_L2).

- Orta seviye 'sell' sayiliyordu ve grid her saat fiyatin etrafina
  ortalandigi icin fiyat hep onun yanindaydi -> artik orta seviye NOTR.
- Kar hedefi ve stop grid'e (komsu seviye / grid siniri) bagliydi; grid
  yeniden kurulunca kayiyordu -> artik GIRISE SABIT.
- MAX_HOLD_HOURS: uzun sure acik kalan pozisyon kapatilir.
"""
import time
import unittest
from unittest.mock import patch

from config import Config
from bot.grid_engine import GridEngine


def _engine(lower, upper, levels=5, spot=False):
    eng = GridEngine()
    eng.spot_mode = spot
    eng.fee_rate = 0.001
    with patch('bot.grid_engine.log'):
        eng.setup(lower, upper, levels)
    return eng


class TestSymmetricSides(unittest.TestCase):

    def test_odd_levels_middle_is_neutral(self):
        eng = _engine(1454.19, 1498.49, 5)
        self.assertEqual([lv.side for lv in eng.levels],
                         ['buy', 'buy', 'none', 'sell', 'sell'])

    def test_even_levels_have_no_neutral(self):
        eng = _engine(1454.0, 1498.0, 6)
        sides = [lv.side for lv in eng.levels]
        self.assertEqual(sides.count('buy'), 3)
        self.assertEqual(sides.count('sell'), 3)

    def test_spot_all_buy(self):
        eng = _engine(1454.0, 1498.0, 5, spot=True)
        self.assertTrue(all(lv.side == 'buy' for lv in eng.levels))

    def test_middle_never_opens(self):
        eng = _engine(1454.19, 1498.49, 5)
        mid = eng.levels[2]
        for px in (mid.price - 3, mid.price + 3, mid.price, mid.price - 3, mid.price + 3):
            self.assertNotIn(mid, eng.update(px)['to_open'])

    def test_price_drop_opens_long(self):
        """Ortadan bir adim asagi inince LONG acilir (eskiden hep short)."""
        eng = _engine(1454.19, 1498.49, 5)
        mid = eng.levels[2].price
        eng.update(mid)
        acts = eng.update(eng.levels[1].price - 0.5)
        self.assertEqual([lv.side for lv in acts['to_open']], ['buy'])

    def test_price_rise_opens_short(self):
        eng = _engine(1454.19, 1498.49, 5)
        mid = eng.levels[2].price
        eng.update(mid)
        acts = eng.update(eng.levels[3].price + 0.5)
        self.assertEqual([lv.side for lv in acts['to_open']], ['sell'])

    def test_neutral_level_restores_side_after_close(self):
        """Geri yukleme orta seviyeye short baglarsa, kapaninca notr'e doner."""
        eng = _engine(1454.19, 1498.49, 5)
        mid = eng.levels[2]
        mid.side = 'sell'
        eng.open_position(mid, 1477.0)
        preview = eng.preview_close(mid, 1460.0)
        eng.commit_close(mid, preview)
        self.assertEqual(mid.side, 'none')


class TestAnchoredTargets(unittest.TestCase):

    def test_tp_and_stop_anchored_to_entry(self):
        eng = _engine(1454.19, 1498.49, 5)
        lv = eng.levels[3]
        eng.open_position(lv, 1488.0)
        step = eng.step
        self.assertAlmostEqual(lv.position['tp'], 1488.0 - step, places=6)
        self.assertGreater(lv.position['stop'], 1488.0 * 1.04)

    def test_regrid_does_not_move_targets(self):
        """Grid fiyatla yukari kaydi: short'un hedefi/stop'u yerinde kalir."""
        eng = _engine(1454.19, 1498.49, 5)
        lv = eng.levels[3]
        eng.open_position(lv, 1488.0)
        tp, stop = lv.position['tp'], lv.position['stop']
        with patch('bot.grid_engine.log'):
            eng.setup(1500.0, 1545.0, 5)       # grid yeniden ortalandi
        opened = eng.get_open_levels()
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0].side, 'sell')
        self.assertEqual(opened[0].position['tp'], tp)
        self.assertEqual(opened[0].position['stop'], stop)
        # Eskiden hedef komsu seviye (~1511) olurdu ve 1500'de kar sanip kapatirdi
        self.assertEqual(eng.update(1500.0)['to_close'], [])
        self.assertIn(opened[0], eng.update(tp - 0.01)['to_close'])

    def test_stop_hits_uses_entry_not_grid(self):
        eng = _engine(1454.19, 1498.49, 5)
        lv = eng.levels[3]
        eng.open_position(lv, 1488.0)
        stop = lv.position['stop']
        with patch('bot.grid_engine.log'):
            eng.setup(1540.0, 1585.0, 5)       # grid fiyatin pesinden yukari
        self.assertEqual(eng.stop_hits(stop - 1), [])
        self.assertEqual(len(eng.stop_hits(stop + 0.01)), 1)

    def test_long_targets(self):
        eng = _engine(1454.19, 1498.49, 5)
        lv = eng.levels[1]
        eng.open_position(lv, 1465.0)
        self.assertAlmostEqual(lv.position['tp'], 1465.0 + eng.step, places=6)
        self.assertLess(lv.position['stop'], 1465.0 * 0.96)
        self.assertEqual(len(eng.stop_hits(lv.position['stop'] - 0.01)), 1)


class TestMaxHold(unittest.TestCase):

    def test_held_too_long(self):
        eng = _engine(1454.19, 1498.49, 5)
        lv = eng.levels[3]
        eng.open_position(lv, 1488.0)
        now = time.time()
        self.assertEqual(eng.held_too_long(24, now=now + 23 * 3600), [])
        self.assertEqual(eng.held_too_long(24, now=now + 24 * 3600 + 1), [lv])
        self.assertEqual(eng.held_too_long(0, now=now + 999 * 3600), [])

    def test_config_default(self):
        self.assertEqual(float(Config.MAX_HOLD_HOURS), 24.0)


if __name__ == '__main__':
    unittest.main()
