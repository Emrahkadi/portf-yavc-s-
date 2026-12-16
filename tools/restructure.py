#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Repo'yu Hostinger Git dagitim yapisina uygun hale getirir.

Hedef yapı:
    public_html/           <- Git repo koku (Hostinger otomatik dagitir)
      index.php            <- PHP reverse proxy
      .htaccess            <- yonlendirme + guvenlik
      app/                 <- bot kodu (web erisimine kapali)
        run_bot.py, bot/, dashboard/, ...
      deploy/, tools/, docs/  <- gelistirme dosyalari (web erisimine kapali)
"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
APP = os.path.join(ROOT, 'app')

MOVE_FILES = [
    'run_bot.py', 'main.py', 'demo_main.py', 'config.py', 'preflight.py',
    'selftest.py', 'dashboard_server.py', 'requirements.txt', '.env.example',
    'bot', 'dashboard', 'backtest',
]


def run(cmd):
    r = subprocess.run(cmd, cwd=ROOT, shell=True, capture_output=True,
                       text=True)
    return r.returncode == 0, r.stdout + r.stderr


def main():
    if not os.path.isdir(APP):
        os.makedirs(APP)
        print('app/ olusturuldu')

    for name in MOVE_FILES:
        src = os.path.join(ROOT, name)
        dst = os.path.join(APP, name)
        if not os.path.exists(src):
            print('  ATLANDI (yok): {0}'.format(name))
            continue
        if os.path.exists(dst):
            print('  ATLANDI (var): {0}'.format(name))
            continue
        ok, out = run('git mv "{0}" "app/{0}"'.format(name))
        print('  {0} -> app/{0} {1}'.format(name, 'OK' if ok else 'HATA'))
        if not ok:
            print(out[:300])

    print('\nSonuc yapisi:')
    for entry in sorted(os.listdir(ROOT)):
        p = os.path.join(ROOT, entry)
        if entry in ('.git', 'app'):
            continue
        kind = 'DIR ' if os.path.isdir(p) else 'FILE'
        print('  {0} {1}'.format(kind, entry))
    print('  DIR  app/')
    for entry in sorted(os.listdir(APP))[:30]:
        print('       app/{0}'.format(entry))


if __name__ == '__main__':
    main()
