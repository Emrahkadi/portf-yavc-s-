# -*- coding: utf-8 -*-
"""Telegram komutlari: /pozisyon, /islemler ve /grid satirlari hic bicimlenmiyordu."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))

from bot.telegram import TelegramCommandListener

DOGE, SOL = 'DOGE/USDT:USDT', 'SOL/USDT:USDT'
DCA = {'enabled': True, 'day_pnl': 0.12, 'day_closed': 1, 'pnl_total': 1.5, 'closed_total': 9, 'won_total': 8,
       'open_pnl': -0.4, 'total_notional': 25.5, 'cap_usd': 91.0,
       'coins': [{'symbol': SOL, 'price': 62.31, 'dir': 1}, {'symbol': DOGE, 'price': 0.05078, 'dir': -1},
                 {'symbol': 'ADA/USDT:USDT', 'price': None, 'dir': None}]}


def answer(command, **data):
    sent = []
    cmd = TelegramCommandListener.__new__(TelegramCommandListener)
    cmd.notifier = types.SimpleNamespace(send=sent.append)
    cmd._get_state = lambda: types.SimpleNamespace(data=data)
    getattr(cmd, command)()
    assert len(sent) == 1
    return sent[0]


class TestTelegramCommands(unittest.TestCase):

    def test_positions_with_coin_cheap_price_and_target(self):
        text = answer('_cmd_positions', dca=DCA, positions=[
            {'side': 'buy', 'entry_price': 0.05078, 'pnl_pct': -1.25, 'symbol': DOGE, 'tp': 0.0517956, 'mode': 'dca'},
            {'side': 'sell', 'entry_price': 1744.03, 'pnl_pct': 2, 'symbol': 'ETH/USDT:USDT', 'mode': 'trend'}])
        self.assertIn('DOGE LONG @ $0.05078 | -1.25% | hedef $0.0517956', text)
        self.assertIn('ETH SHORT @ $1,744.03 | +2.00%', text)
        self.assertIn('25.50$ / en fazla 91.00$', text)
        self.assertIn('-0.40$', text)

    def test_positions_of_old_modes_have_no_symbol(self):
        text = answer('_cmd_positions', positions=[{'side': 'buy', 'entry_price': 87000, 'pnl_pct': None}])
        self.assertIn('LONG @ $87,000.00 | +0.00%', text)
        self.assertNotIn('Toplam pozisyon', text)

    def test_trades_newest_first_and_real_order_side(self):
        rows = [{'time': '12:00:05', 'side': 'buy', 'price': 0.0518, 'profit': 0.09, 'closed': True, 'symbol': DOGE},
                {'time': '11:00:05', 'side': 'buy', 'price': 0.05078, 'profit': 0, 'closed': False, 'symbol': DOGE}]
        text = answer('_cmd_trades', trades=rows + [{'time': 'x', 'side': 'sell', 'price': None}] * 30)
        lines = text.split('\n')
        self.assertEqual(lines[2], '12:00 DOGE SATIS @ $0.0518 | +$0.09')
        self.assertEqual(lines[3], '11:00 DOGE ALIS @ $0.05078')
        self.assertIn('Son 10 toplam: +$0.09', text)
        self.assertNotIn('{', text)

    def test_profit_and_prices_in_dca_mode(self):
        text = answer('_cmd_profit', dca=DCA, balance=90.98)
        for part in ('+0.12$', '+1.50$', '9 islem, 8 karli', '-0.40$', '90.98$'):
            self.assertIn(part, text)
        text = answer('_cmd_price', dca=DCA)
        self.assertIn('SOL $62.31 ▲', text)
        self.assertIn('DOGE $0.05078 ▼', text)
        self.assertIn('ADA fiyat yok -', text)

    def test_price_and_grid_without_dca(self):
        self.assertIn('<b>ETH/USDT</b>', answer('_cmd_price', symbol='ETH/USDT:USDT', price=1744.0))
        text = answer('_cmd_grid', grid_levels=[
            {'index': 1, 'side': 'buy', 'open': True, 'pnl_pct': 0.5, 'price': 1700}])
        self.assertIn('L1 AL $1,700 | ACIK +0.50%', text)


if __name__ == '__main__':
    unittest.main()
