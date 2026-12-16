#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Sunucudaki log dosyalarini indir ve yazdirir"""
import os
import sys
import requests

TOKEN = os.environ.get('HOSTINGER_API_TOKEN', '')
USERNAME = os.environ.get('HOSTINGER_USERNAME', 'u795517233')
DOMAIN = os.environ.get('DEPLOY_DOMAIN', 'portfolioavcisi.com')
API = 'https://developers.hostinger.com/api'
H = {'Authorization': 'Bearer ' + TOKEN, 'Accept': 'application/json'}


def main():
    paths = sys.argv[1:] or [
        '/logs/setup_run.log',
        '/logs/live_output.txt',
        '/logs/watchdog.log',
    ]
    for path in paths:
        print('\n' + '=' * 66)
        print(path)
        print('=' * 66)
        try:
            r = requests.get(
                API + '/hosting/v1/accounts/{0}/domains/{1}/files/content'.format(
                    USERNAME, DOMAIN),
                headers=H, params={'path': path}, timeout=60)
        except Exception as e:
            print('  EXC', e)
            continue

        if r.status_code != 200:
            print('  HATA {0} {1}'.format(r.status_code, r.text[:200]))
            continue

        # content base64 veya utf-16 olabilir
        try:
            raw = r.content
            if raw[:2] == b'\xff\xfe' or raw[:2] == b'\xfe\xff':
                text = raw.decode('utf-16', errors='replace')
            else:
                text = raw.decode('utf-8', errors='replace')
        except Exception:
            text = r.text

        # UTF-16 BOM ile bozulmus metni duzelt (ÔòöÔòÉÔ -> box karakterleri)
        try:
            text2 = text.encode('latin-1', errors='ignore').decode('utf-8', errors='ignore')
            if text2.count('\ufffd') < text.count('\ufffd') and len(text2) > 0:
                text = text2
        except Exception:
            pass

        lines = text.splitlines()
        limit = 120
        if len(lines) > limit:
            print('  ... ({0} satir, son {1} gosteriliyor)'.format(len(lines), limit))
            lines = lines[-limit:]
        for ln in lines:
            print('  ' + ln)


if __name__ == '__main__':
    main()
