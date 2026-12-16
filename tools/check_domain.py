#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Domain / DNS / SSL / Website durum denetimi"""
import json
import os
import requests

TOKEN = os.environ.get('HOSTINGER_API_TOKEN', '')
USERNAME = os.environ.get('HOSTINGER_USERNAME', 'u795517233')
DOMAIN = os.environ.get('DEPLOY_DOMAIN', 'portfolioavcisi.com')
API = 'https://developers.hostinger.com/api'
H = {'Authorization': 'Bearer ' + TOKEN, 'Accept': 'application/json'}


def api(method, path, **kw):
    try:
        return requests.request(method, API + path, headers=H, timeout=60, **kw)
    except Exception as e:
        print('  EXC {0}: {1}'.format(path, e))
        return None


def section(title):
    print('\n' + '=' * 62)
    print(title)
    print('=' * 62)


def main():
    section('1) DOMAIN DETAYI')
    r = api('GET', '/domains/v1/portfolio/{0}'.format(DOMAIN))
    if r and r.status_code == 200:
        d = r.json()
        for k in ('domain', 'domain_name', 'status', 'expires_at', 'is_expired',
                  'is_locked', 'created_at', 'tld', 'extension', 'name_servers',
                  'status_details'):
            if k in d:
                print('  {0:18} = {1}'.format(k, d[k]))
        print('  (tum anahtarlar): {0}'.format(list(d.keys())))
    elif r:
        print('  HATA {0}: {1}'.format(r.status_code, r.text[:300]))

    section('2) NAMESERVER')
    r = api('GET', '/domains/v1/portfolio/{0}/nameservers'.format(DOMAIN))
    if r and r.status_code == 200:
        print('  {0}'.format(json.dumps(r.json(), ensure_ascii=False)[:800]))
    elif r:
        print('  HATA {0}: {1}'.format(r.status_code, r.text[:300]))

    section('3) DNS ZONE KAYITLARI')
    r = api('GET', '/dns/v1/zones/{0}/records'.format(DOMAIN))
    if r and r.status_code == 200:
        d = r.json()
        recs = d.get('records', d.get('data', d)) if isinstance(d, dict) else d
        if isinstance(recs, list):
            for rec in recs:
                print('  {0:6} {1:25} -> {2}  ttl={3}'.format(
                    rec.get('type'), rec.get('name'), rec.get('content'),
                    rec.get('ttl')))
        else:
            print('  {0}'.format(json.dumps(d, ensure_ascii=False)[:900]))
    elif r:
        print('  HATA {0}: {1}'.format(r.status_code, r.text[:400]))

    section('4) WEBSITES')
    r = api('GET', '/hosting/v1/websites')
    if r and r.status_code == 200:
        d = r.json()
        items = d.get('data', d.get('items', d)) if isinstance(d, dict) else d
        if isinstance(items, list):
            for it in items:
                print('  {0}'.format(json.dumps(it, ensure_ascii=False)[:400]))
        else:
            print('  {0}'.format(json.dumps(d, ensure_ascii=False)[:600]))
    elif r:
        print('  HATA {0}: {1}'.format(r.status_code, r.text[:300]))

    section('5) HOSTING IP / VDS')
    for ep in ('/hosting/v1/accounts/{0}/datacenters'.format(USERNAME),
               '/hosting/v1/accounts/{0}/vds'.format(USERNAME)):
        r = api('GET', ep)
        if r and r.status_code == 200:
            print('  {0}'.format(ep))
            print('    {0}'.format(json.dumps(r.json(), ensure_ascii=False)[:700]))
        else:
            print('  {0} -> {1}'.format(ep, r.status_code if r else 'ERR'))

    section('6) SSL')
    r = api('GET', '/hosting/v1/accounts/{0}/domains/{1}/ssl'.format(USERNAME, DOMAIN))
    if r and r.status_code == 200:
        print('  {0}'.format(json.dumps(r.json(), ensure_ascii=False)[:900]))
    elif r:
        print('  HATA {0}: {1}'.format(r.status_code, r.text[:300]))

    section('7) SUNUCU DOSYALARI (kok)')
    r = api('GET', '/hosting/v1/accounts/{0}/domains/{1}/files?path=/'.format(
        USERNAME, DOMAIN))
    if r and r.status_code == 200:
        items = r.json().get('items', [])
        names = [i.get('name') for i in items]
        print('  toplam: {0}'.format(len(names)))
        for key in ('run_bot.py', 'install.sh', 'watchdog.sh', 'setup.sh',
                    '.env', '.htaccess', 'site.zip', 'logs', 'bot',
                    'dashboard', 'venv', 'requirements.txt', 'config.py'):
            print('  {0:22} {1}'.format(key, 'VAR' if key in names else '-'))
    elif r:
        print('  HATA {0}: {1}'.format(r.status_code, r.text[:300]))


if __name__ == '__main__':
    main()
