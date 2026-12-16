"""
.env dosyasini guvenli sekilde Hostinger'a yukler.
Gizli anahtarlar GitHub'a ASLA girmez - dogrudan TUS ile sunucuya gider.
"""
import io
import json
import os
import sys
import zipfile
from urllib.parse import urlparse

import requests

API = 'https://developers.hostinger.com/api'
USERNAME = os.getenv('DEPLOY_USERNAME', 'u795517233')
DOMAIN = os.getenv('DEPLOY_DOMAIN', 'portfolioavcisi.com')

H = {
    'Authorization': 'Bearer ' + os.getenv('HOSTINGER_API_TOKEN', ''),
    'Accept': 'application/json',
    'Content-Type': 'application/json',
}


def get_upload_url():
    r = requests.post(
        API + '/hosting/v1/files/upload-urls',
        headers=H,
        json={'username': USERNAME, 'domain': DOMAIN},
        timeout=30)
    if r.status_code != 200:
        raise RuntimeError('Upload URL alinamadi: {0} {1}'.format(
            r.status_code, r.text[:200]))
    return r.json()


def tus_upload(url_info, filename, content):
    """TUS 1.0.0 ile tek dosya yukle"""
    base = url_info['url'].rstrip('/')
    auth = url_info.get('auth_key', '').strip()
    rest = url_info.get('rest_auth_key', '').strip()

    tgt = '{0}/{1}?override=true'.format(base, filename)

    hdrs = {
        'X-Auth': auth,
        'X-Auth-Rest': rest,
        'Tus-Resumable': '1.0.0',
        'Upload-Length': str(len(content)),
        'Upload-Offset': '0',
    }

    up = requests.post(tgt, headers=hdrs, timeout=300)
    print('TUS create: HTTP', up.status_code)
    if up.status_code not in (200, 201, 204):
        print(up.text[:300])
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
    env_path = os.getenv('ENV_FILE', '.env')
    if not os.path.exists(env_path):
        print('HATA: {0} bulunamadi'.format(env_path))
        return 1

    with open(env_path, 'r', encoding='utf-8') as f:
        env_content = f.read()

    # --- .env dosyasini tek basina yukle ---
    info = get_upload_url()
    ok = tus_upload(info, '.env', env_content.encode('utf-8'))
    if not ok:
        return 1

    # --- Kurulum komutunu calistir ---
    # NOT: Hostinger cron komutunda PIPE (|) ve REDIRECTION (<,>) kullanilamaz.
    # Bu yuzden script kendi icinde log yaziyor.
    print()
    print('Kurulum komutu calistiriliyor...')
    cmd = 'cd /home/{0}/domains/{1}/public_html && bash deploy/setup.sh'.format(
        USERNAME, DOMAIN)

    # Once mevcut cron job'lari temizle
    rj = requests.get(
        API + '/hosting/v1/accounts/{0}/cron-jobs'.format(USERNAME),
        headers=H, timeout=25)
    jobs = rj.json() if isinstance(rj.json(), list) else rj.json().get('data', [])
    for j in jobs:
        if 'setup.sh' in str(j.get('command', '')):
            requests.delete(
                API + '/hosting/v1/accounts/{0}/cron-jobs/{1}'.format(
                    USERNAME, j.get('uid')),
                headers=H, timeout=20)
            print('Eski cron silindi:', j.get('uid'))

    r = requests.post(
        API + '/hosting/v1/accounts/{0}/cron-jobs'.format(USERNAME),
        headers=H,
        json={'time': '*/2 * * * *', 'command': cmd},
        timeout=30)
    print('Cron olusturma: HTTP', r.status_code)
    print(r.text[:400])

    return 0


if __name__ == '__main__':
    sys.exit(main())
