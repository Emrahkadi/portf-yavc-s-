#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Sunucu durumunu kontrol eder: dosyalar, cron, loglar"""
import json
import os
import requests

TOKEN = os.environ.get('HOSTINGER_API_TOKEN', '')
USERNAME = os.environ.get('HOSTINGER_USERNAME', 'u795517233')
DOMAIN = os.environ.get('DEPLOY_DOMAIN', 'portfolioavcisi.com')
API = 'https://developers.hostinger.com/api'
H = {'Authorization': 'Bearer ' + TOKEN, 'Accept': 'application/json'}


def api(method, path, **kw):
    return requests.request(method, API + path, headers=H, timeout=60, **kw)


def list_files(path='/'):
    r = api('GET', '/hosting/v1/accounts/{0}/domains/{1}/files'.format(USERNAME, DOMAIN),
            params={'path': path})
    if r.status_code != 200:
        print('  HATA {0} {1}'.format(r.status_code, r.text[:200]))
        return None
    d = r.json()
    return d.get('items', d.get('data', [])) if isinstance(d, dict) else d


def show_logs():
    for path in ('/logs/live_output.txt', '/logs/setup_run.log',
                 '/live_output.txt', '/setup_run.log'):
        r = api('GET', '/hosting/v1/accounts/{0}/domains/{1}/files/content'.format(USERNAME, DOMAIN),
                params={'path': path})
        print('\n=== {0} ==='.format(path))
        if r.status_code == 200:
            try:
                print(r.json().get('content', '')[:4000])
            except Exception:
                print(r.text[:4000])
        else:
            print('  yok ({0})'.format(r.status_code))


def show_cron():
    r = api('GET', '/hosting/v1/accounts/{0}/cron-jobs'.format(USERNAME))
    print('\n=== CRON ===')
    if r.status_code != 200:
        print(r.text[:300])
        return
    d = r.json()
    jobs = d if isinstance(d, list) else d.get('data', [])
    for j in jobs:
        print('  uid={0} time={1} status={2}'.format(
            j.get('uid'), j.get('time'), j.get('status')))
        print('  cmd={0}'.format(j.get('command')))
        out = j.get('output')
        print('  out={0}'.format(str(out)[:2000] if out else '(bos)'))


def show_cron_detail(uid):
    r = api('GET', '/hosting/v1/accounts/{0}/cron-jobs/{1}'.format(USERNAME, uid))
    print('\n=== CRON DETAY {0} ==='.format(uid))
    if r.status_code == 200:
        print(json.dumps(r.json(), indent=2, ensure_ascii=False)[:3000])
    else:
        print('  HATA {0} {1}'.format(r.status_code, r.text[:300]))


def main():
    print('=== DOSYALAR (kok) ===')
    files = list_files('/')
    if files:
        for f in files:
            t = f.get('type', 'file')
            print('  {0:10} {1:30} {2}'.format(t, f.get('name'), f.get('size')))

    print('\n=== DOSYALAR (/logs) ===')
    logs = list_files('/logs')
    if logs:
        for f in logs:
            print('  {0:10} {1:30} {2}'.format(
                f.get('type', 'file'), f.get('name'), f.get('size')))

    show_cron()
    show_logs()


if __name__ == '__main__':
    main()
