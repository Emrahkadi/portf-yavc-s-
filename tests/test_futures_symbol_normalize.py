# -*- coding: utf-8 -*-
"""
REGRESSION: Panel .env'ye "BNBUSDT/USDT:USDT" yaziyordu.

ccxt bu sembolu tanimadigi icin bot 2026-12-20 boyunca her dongude
"binance does not have market symbol BNBUSDT/USDT:USDT" hatasi verdi ve
hic islem acamadi. Config artik sembolu ccxt formatina getirir.
"""
import os
import subprocess
import sys
import unittest

import config
from config import normalize_futures_symbol


class TestNormalizeFuturesSymbol(unittest.TestCase):

    def test_broken_panel_symbol(self):
        self.assertEqual(normalize_futures_symbol('BNBUSDT/USDT:USDT'),
                         'BNB/USDT:USDT')

    def test_variants(self):
        for raw in ('BNBUSDT', 'bnb/usdt', 'BNB/USDT:USDT', ' BNB/USDT:USDT '):
            self.assertEqual(normalize_futures_symbol(raw), 'BNB/USDT:USDT', raw)
        self.assertEqual(normalize_futures_symbol('1000PEPEUSDT'),
                         '1000PEPE/USDT:USDT')

    def test_non_usdt_untouched(self):
        self.assertEqual(normalize_futures_symbol('BTC/USDC:USDC'),
                         'BTC/USDC:USDC')
        self.assertEqual(normalize_futures_symbol(''), '')

    def test_config_applies_normalization(self):
        """Config, .env'deki bozuk sembolu duzeltir (ayri surecte)."""
        app_dir = os.path.dirname(os.path.abspath(config.__file__))
        env = dict(os.environ,
                   FUTURES_SYMBOL='BNBUSDT/USDT:USDT',
                   FUTURES_SYMBOLS='ETHUSDT/USDT:USDT, SOL/USDT:USDT')
        code = ('import dotenv; dotenv.load_dotenv = lambda *a, **k: False\n'
                'from config import Config as C\n'
                'print(C.FUTURES_SYMBOL + "|" + ",".join(C.FUTURES_SYMBOLS))')
        out = subprocess.run([sys.executable, '-c', code], cwd=app_dir,
                             env=env, capture_output=True, text=True,
                             timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip().splitlines()[-1],
                         'BNB/USDT:USDT|ETH/USDT:USDT,SOL/USDT:USDT')

if __name__ == '__main__':
    unittest.main()
