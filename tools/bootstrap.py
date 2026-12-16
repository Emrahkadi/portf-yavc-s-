"""
Bootstrap: setup.sh dosyasini dogrudan yukler ve cron ile calistirir.
site.zip icinde setup.sh da var ama cron once extract edemez,
bu yuzden setup.sh ayrica yuklenir.
"""
import os
import sys
import time
from urllib.parse import urlparse

import requests

API = 'https://developers.hostinger.com/api'
USERNAME = os.getenv('DEPLOY_USERNAME', 'u795517233')
DOMAIN = os.getenv('DEPLOY_DOMAIN', 'portfolioavcisi.com')
PUBLIC_DIR = '/home/{0}/domains/{1}/public_html'.format(USERNAME, DOMAIN)

H = {
    'Authorization': 'Bearer ' + os.getenv('HOSTINGER_API_TOKEN', ''),
    'Accept': 'application/json',
    'Content-Type': 'application/json',
}


def api(method, path, **kw):
    return requests.request(method, API + path, headers=H, timeout=60, **kw)


def get_upload_url():
    r = api('POST', '/hosting/v1/files/upload-urls',
            json={'username': USERNAME, 'domain': DOMAIN})
    r.raise_for_status()
    return r.json()


def tus_upload(info, filename, content):
    base = info['url'].rstrip('/')
    auth = (info.get('auth_key') or '').strip()
    rest = (info.get('rest_auth_key') or '').strip()
    tgt = '{0}/{1}?override=true'.format(base, filename)

    hdrs = {
        'X-Auth': auth,
        'X-Auth-Rest': rest,
        'Tus-Resumable': '1.0.0',
        'Upload-Length': str(len(content)),
        'Upload-Offset': '0',
    }
    up = requests.post(tgt, headers=hdrs, timeout=300)
    if up.status_code not in (200, 201, 204):
        print('TUS create basarisiz:', up.status_code, up.text[:200])
        return False

    location = up.headers.get('Location') or tgt
    if location.startswith('/'):
        p = urlparse(tgt)
        location = '{0}://{1}{2}'.format(p.scheme, p.netloc, location)

    CHUNK = 512 * 1024
    pos = 0
    while pos < len(content):
        chunk = content[pos:pos + CHUNK]
        ph = {
            'X-Auth': auth,
            'X-Auth-Rest': rest,
            'Tus-Resumable': '1.0.0',
            'Upload-Offset': str(pos),
            'Content-Type': 'application/offset+octet-stream',
        }
        r = requests.patch(location, headers=ph, data=chunk, timeout=300)
        if r.status_code not in (200, 204):
            print('Chunk hatasi:', r.status_code, r.text[:200])
            return False
        pos += len(chunk)
        no = r.headers.get('Upload-Offset')
        if no:
            pos = int(no)

    print('Yuklendi: {0} ({1} byte)'.format(filename, pos))
    return True


def main():
    # 1) setup.sh yukle
    with open('deploy/setup.sh', 'rb') as f:
        script = f.read()

    info = get_upload_url()
    print('setup.sh yukleniyor...')
    if not tus_upload(info, 'setup.sh', script):
        return 1

    # 2) Eski cron'lari temizle
    rj = api('GET', '/hosting/v1/accounts/{0}/cron-jobs'.format(USERNAME))
    jobs = rj.json() if isinstance(rj.json(), list) else rj.json().get('data', [])
    for j in jobs:
        api('DELETE', '/hosting/v1/accounts/{0}/cron-jobs/{1}'.format(
            USERNAME, j.get('uid')))
        print('Eski cron silindi:', j.get('uid'))

    # 3) Cron olustur (redirection yok!)
    cmd = 'cd {0} && bash setup.sh'.format(PUBLIC_DIR)
    r = api('POST', '/hosting/v1/accounts/{0}/cron-jobs'.format(USERNAME),
            json={'time': '*/2 * * * *', 'command': cmd})
    print('Cron:', r.status_code, r.text[:250])

    if r.status_code not in (200, 201):
        return 1

    uid = r.json().get('uid')
    print()
    print('Cron UID:', uid)
    print('Bekleniyor (max 150 sn)...')

    # 4) Bekle ve kontrol et
    for i in range(15):
        time.sleep(10)
        rr = api('GET', '/hosting/v1/accounts/{0}/cron-jobs/{1}/output'.format(
            USERNAME, uid))
        out = ''
        if rr.status_code == 200:
            d = rr.json()
            if isinstance(d, dict) and 'data' in d:
                d = d['data']
            if isinstance(d, dict):
                out = str(d.get('output', ''))
            else:
                out = str(d)
        if out.strip():
            print()
            print('=' * 60)
            print('CRON OUTPUT (iterasyon {0})'.format(i + 1))
            print('=' * 60)
            print(out[-3000:])
            break
        print('  ... bekleniyor ({0}/15)'.format(i + 1))

    # 5) Dosya kontrolu
    print()
    r = api('GET', '/hosting/v1/accounts/{0}/domains/{1}/files?path=/'.format(
        USERNAME, DOMAIN))
    if r.status_code == 200:
        items = r.json().get('items', [])
        print('Sunucu dosyalari ({0}):'.format(len(items)))
        for it in items[:20]:
            print('  -', it.get('type'), it.get('name'), it.get('size_bytes', ''))

    return 0


if __name__ == '__main__':
    sys.exit(main())
