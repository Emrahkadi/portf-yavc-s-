# -*- coding: utf-8 -*-
"""Dashboard kontrol komutlari (data/bot_cmd.json) testleri."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, 'app'))

import run_bot  # noqa: E402


class TestControlCommands(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cmd = os.path.join(self.tmp, 'bot_cmd.json')
        self.env = patch.dict(os.environ, {'BOT_CMD_FILE': self.cmd})
        self.env.start()
        self.bot = run_bot.TradingBot.__new__(run_bot.TradingBot)
        self.bot.running = True
        self.bot.paused = False
        self.emerg = 0

        def fake_emergency():
            self.emerg += 1
            self.bot.running = False
            self.bot.paused = True
        self.bot.emergency_stop = fake_emergency

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _send(self, action, ts=1):
        with open(self.cmd, 'w', encoding='utf-8') as f:
            json.dump({'action': action, 'ts': ts}, f)
        self.bot._check_control_commands()

    def _flag(self):
        return os.path.exists(os.path.join(self.tmp, '.bot_stopped'))

    def test_stop_keeps_process_and_persists(self):
        self._send('stop')
        self.assertTrue(self.bot.running)
        self.assertTrue(self.bot.paused)
        self.assertTrue(self._flag())

    def test_start_after_stop_resumes(self):
        self._send('stop', 1)
        self._send('start', 2)
        self.assertFalse(self.bot.paused)
        self.assertFalse(self._flag())

    def test_command_processed_once(self):
        self._send('pause')
        self.bot.paused = False
        self.bot._check_control_commands()  # ayni dosya tekrar okunur
        self.assertFalse(self.bot.paused)

    def test_same_action_twice_is_processed(self):
        self._send('pause', 1)
        self._send('resume', 2)
        self._send('pause', 3)
        self.assertTrue(self.bot.paused)

    def test_emergency_stays_alive_and_paused(self):
        self._send('emergency')
        self.assertEqual(self.emerg, 1)
        self.assertTrue(self.bot.running)
        self.assertTrue(self.bot.paused)
        self.assertTrue(self._flag())


if __name__ == '__main__':
    unittest.main()
