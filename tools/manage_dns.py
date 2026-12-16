#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DNS kayitlarini yonetir (Hostinger DNS API)"""
import json
import os
import sys
import requests

TOKEN = os.environ.get('HOSTINGER_API_TOKEN', '')
API = 'https://developers.hostinger.com/api'
H = {'Authorization': 'Bearer ' + TOKEN, 'Accept': 'application/json'}
PUNY = 'xn--portfyavcs-icb62eb.com'
HOSTING_IP = '82.198.227.108'


def api(method, path, **kw):
    try:
        return requests.request(method, API + path, headers=H, timeout=60, **kw)
    except Exception as e:
        print('  EXC {0}: {1}'.format(path, e))
        return None


def show():
    r = api('GET', '/dns/v1/zones/{0}'.format(PUNY))
    print('\n=== DNS KAYITLARI ===')
    if not r or r.status_code != 200:
        print('  HATA {0}'.format(r.status_code if r else 'ERR'))
        return []
    out = []
    for zone in r.json():
        for rec in zone.get('records', []):
            for c in rec.get('records', []):
                print('  {0:8} {1:12} -> {2}  (ttl={3})'.format(
                    rec.get('type'), rec.get('name'), c.get('content'),
                    rec.get('ttl')))
                out.append((rec.get('type'), rec.get('name'),
                            c.get('content'), rec.get('ttl')))
    return out


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'show'
    records = show()
    if cmd != 'fix':
        return

    print('\n=== DUZELTME ===')
    # 1) Mevcut A kaydini guncelle
    for rtype, name, content, ttl in records:
        if rtype == 'A' and name == '@' and content != HOSTING_IP:
            body = {'name': '@', 'type': 'A', 'content': content,
                    'new_content': HOSTING_IP, 'ttl': 300}
            r = api('PATCH', '/dns/v1/zones/{0}/records'.format(PUNY), json=body)
            print('  PATCH A @ : {0} -> {1}  [{2}]'.format(
                content, HOSTING_IP, r.status_code if r else 'ERR'))
            if r and r.status_code != 200:
                print('    {0}'.format(r.text[:250]))

    # 2) A kaydi yoksa ekle
    if not any(r[0] == 'A' and r[1] == '@' and r[2] == HOSTING_IP
               for r in show()):
        body = {'name': '@', 'type': 'A', 'content': HOSTING_IP, 'ttl': 300}
        r = api('POST', '/dns/v1/zones/{0}/records'.format(PUNY), json=body)
        print('  POST A @  : {0}  [{1}]'.format(
            HOSTING_IP, r.status_code if r else 'ERR'))

    # 3) www CNAME
    if not any(r[0] == 'CNAME' and r[1] == 'www' for r in show()):
        body = {'name': 'www', 'type': 'CNAME',
                'content': PUNY + '.', 'ttl': 300}
        r = api('POST', '/dns/v1/zones/{0}/records'.format(PUNY), json=body)
        print('  POST www   : {0}  [{1}]'.format(
            PUNY + '.', r.status_code if r else 'ERR'))

    show()


if __name__ == '__main__':
    main()
