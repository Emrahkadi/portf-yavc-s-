# -*- coding: utf-8 -*-
"""
Hostinger sureci ~60 dk'da SIGKILL ile olduruyor (2026-12-20: 20/20 oturum
59-60 dk); cron yeniden baslatana kadar ~5 dk bot yoktu. Bot artik
BOT_MAX_UPTIME_MIN dolunca kendi yerine yeni surec baslatip cikar.
"""
import json
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import run_bot
from run_bot import TradingBot


class TestPlannedRestartDue(unittest.TestCase):

    def _due(self, limit, age_min, osname='posix'):
        bot = TradingBot.__new__(TradingBot)
        env = {'BOT_MAX_UPTIME_MIN': limit}
        with patch.dict(os.environ, env), \
                patch.object(run_bot, '_PROC_START', time.time() - age_min * 60), \
                patch.object(run_bot.os, 'name', osname):
            return bot._planned_restart_due()

    def test_disabled_by_default(self):
        self.assertFalse(self._due('0', 120))
        self.assertFalse(self._due('', 120))

    def test_due_after_limit(self):
        self.assertFalse(self._due('55', 54))
        self.assertTrue(self._due('55', 55.5))

    def test_never_on_windows(self):
        self.assertFalse(self._due('55', 120, osname='nt'))


class TestHandover(unittest.TestCase):

    def test_spawns_child_writes_pid_and_exits(self):
        bot = TradingBot.__new__(TradingBot)
        tmp = tempfile.mkdtemp()
        pid_file = os.path.join(tmp, 'bot.pid')
        child = MagicMock(pid=4242)
        env = {'BOT_PID_FILE': pid_file,
               'BOT_OUTPUT_FILE': os.path.join(tmp, 'out.txt'),
               'BOT_STATE_FILE': os.path.join(tmp, 'bot_state.json')}
        with patch.dict(os.environ, env), \
                patch('subprocess.Popen', return_value=child) as popen, \
                patch.object(run_bot.os, '_exit', side_effect=SystemExit) as ex, \
                patch('run_bot.log'), patch('run_bot.state'):
            with self.assertRaises(SystemExit):
                bot._planned_handover()
        ex.assert_called_once_with(0)
        kwargs = popen.call_args[1]
        self.assertTrue(kwargs['start_new_session'])
        self.assertEqual(kwargs['env']['BOT_HANDOVER_FROM'], str(os.getpid()))
        with open(pid_file) as f:
            self.assertEqual(f.read(), '4242')
        with open(os.path.join(tmp, '.last_death'), encoding='utf-8') as f:
            self.assertIn('Planned restart', json.load(f)['reason'])

    def test_spawn_failure_keeps_running(self):
        bot = TradingBot.__new__(TradingBot)
        with patch.dict(os.environ, {'BOT_MAX_UPTIME_MIN': '55'}), \
                patch('subprocess.Popen', side_effect=OSError('nope')), \
                patch.object(run_bot.os, '_exit') as ex, \
                patch('run_bot.log'), patch('run_bot.state'):
            bot._planned_handover()
            self.assertEqual(os.environ['BOT_MAX_UPTIME_MIN'], '0')
        ex.assert_not_called()


class TestSessionInfoPlanned(unittest.TestCase):

    def test_planned_kind_not_notified_as_crash(self):
        bot = TradingBot.__new__(TradingBot)
        d = tempfile.mkdtemp()
        start = time.time() - 3300
        with open(os.path.join(d, '.session_start'), 'w') as f:
            f.write(str(start))
        with open(os.path.join(d, '.last_death'), 'w') as f:
            json.dump({'reason': 'Planned restart (handover -> PID 1)',
                       'ts': time.time()}, f)
        info = bot._previous_session_info(d)
        self.assertEqual(info['kind'], 'planned')


class TestWaitForPredecessor(unittest.TestCase):

    def test_no_env_returns_immediately(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('BOT_HANDOVER_FROM', None)
            t = time.time()
            run_bot._wait_for_predecessor(timeout=5)
            self.assertLess(time.time() - t, 1)

    def test_waits_until_dead(self):
        alive = iter([True, True, False, False])
        with patch.dict(os.environ, {'BOT_HANDOVER_FROM': '999'}), \
                patch.object(run_bot, '_pid_alive', side_effect=lambda p: next(alive)), \
                patch.object(run_bot.time, 'sleep') as sl, \
                patch.object(run_bot.os, 'kill') as kill:
            run_bot._wait_for_predecessor(timeout=5)
        self.assertEqual(sl.call_count, 2)
        kill.assert_not_called()


if __name__ == '__main__':
    unittest.main()
