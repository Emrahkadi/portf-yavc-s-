#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Sunucudaki public_html klasorunu temizler (sadece izinli dosyalar kalir)

Hostinger Git deployu eski dosyalari silmez. Bu arac:
  - public_html icindeki her seyi listeler
  - izinli olmayan dosyalari siler
  - izinli: index.php, .htaccess, app/, logs/, .env, .port

Kullanim:
  python tools/clean_server.py            # sadece listele (dry-run)
  python tools/clean_server.py --apply    # sil
"""
import os
import sys
import requests

TOKEN = os.environ.get('HOSTINGER_API_TOKEN', '')
USERNAME = os.environ.get('HOSTINGER_USERNAME', 'u795517233')
DOMAIN = os.environ.get('DEPLOY_DOMAIN', 'emrahkadi.com')
API = 'https://developers.hostinger.com/api'
H = {'Authorization': 'Bearer ' + TOKEN, 'Accept': 'application/json'}

# public_html kokunde kalmasina izin verilen ogeler
ALLOWED_TOP = {'index.php', '.htaccess', 'app', 'logs', '.env', '.port',
               '.proxyport', 'proxy.py', 'deploy'}


def api(method, path, **kw):
    return requests.request(method, API + path, headers=H, timeout=90, **kw)


def list_files(path='/'):
    r = api('GET', '/hosting/v1/accounts/{0}/domains/{1}/files'.format(
        USERNAME, DOMAIN), params={'path': path})
    if r.status_code != 200:
        return None
    d = r.json()
    return d.get('items', [])


def delete(path):
    r = api('DELETE', '/hosting/v1/accounts/{0}/domains/{1}/files'.format(
        USERNAME, DOMAIN), json={'paths': [path]})
    return r.status_code


def main():
    apply = '--apply' in sys.argv

    print('=== public_html kok icerigi ===')
    items = list_files('/')
    if items is None:
        print('  ALINAMADI')
        return 1

    to_delete = []
    for it in items:
        name = it.get('name')
        kind = it.get('type', 'file')
        size = it.get('size_bytes')
        keep = name in ALLOWED_TOP
        flag = 'KALIR' if keep else 'SILINIR'
        print('  {0:8} {1:35} {2}'.format(kind, name, flag))
        if not keep:
            to_delete.append('/' + name)

    if not to_delete:
        print('\nTemizlik gerekmiyor.')
        return 0

    if not apply:
        print('\n{0} dosya silinecek. Uygulamak icin: --apply'.format(
            len(to_delete)))
        return 0

    print('\nSiliniyor...')
    ok = 0
    for p in to_delete:
        st = delete(p)
        print('  {0} -> HTTP {1}'.format(p, st))
        if st in (200, 204):
            ok += 1

    print('\n{0}/{1} silindi'.format(ok, len(to_delete)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
