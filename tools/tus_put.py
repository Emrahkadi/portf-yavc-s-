"""
TUS 1.0.0 ile tek/çok dosya yükleyici (Hostinger shared hosting).

Kullanım:
    python tools/tus_put.py <yerel_dosya> [hedef_yol ...]
    python tools/tus_put.py --json '[{"local":"a.php","target":"a.php"}]'
"""
import json
import os
import sys
from urllib.parse import urlparse

import requests

API = 'https://developers.hostinger.com/api'
USERNAME = os.getenv('DEPLOY_USERNAME', 'u795517233')
DOMAIN = os.getenv('DEPLOY_DOMAIN', 'emrahkadi.com')

H = {
    'Authorization': 'Bearer ' + os.getenv('HOSTINGER_API_TOKEN', ''),
    'Accept': 'application/json',
    'Content-Type': 'application/json',
}


def log(msg):
    print(msg, flush=True)


def get_upload_info():
    r = requests.post(
        API + '/hosting/v1/files/upload-urls',
        headers=H,
        json={'username': USERNAME, 'domain': DOMAIN},
        timeout=90,
    )
    if r.status_code != 200:
        log('HATA: upload URL {0} {1}'.format(r.status_code, r.text[:300]))
        return None
    return r.json()


def tus_upload(info, target, data):
    base = info['url'].rstrip('/')
    auth = (info.get('auth_key') or '').strip()
    rest = (info.get('rest_auth_key') or '').strip()
    tgt = '{0}/{1}?override=true'.format(base, target.lstrip('/'))

    hdrs = {
        'X-Auth': auth,
        'X-Auth-Rest': rest,
        'Tus-Resumable': '1.0.0',
        'Upload-Length': str(len(data)),
        'Upload-Offset': '0',
    }

    up = requests.post(tgt, headers=hdrs, timeout=300)
    if up.status_code not in (200, 201, 204):
        log('  TUS create HATA: {0} {1}'.format(up.status_code, up.text[:200]))
        return False

    location = up.headers.get('Location') or tgt
    if location.startswith('/'):
        p = urlparse(tgt)
        location = '{0}://{1}{2}'.format(p.scheme, p.netloc, location)

    CHUNK = 256 * 1024
    pos = 0
    while pos < len(data):
        chunk = data[pos:pos + CHUNK]
        ph = dict(hdrs)
        ph['Upload-Offset'] = str(pos)
        ph['Content-Type'] = 'application/offset+octet-stream'
        rr = requests.patch(location, headers=ph, data=chunk, timeout=300)
        if rr.status_code not in (200, 204):
            log('  Chunk HATA: {0}'.format(rr.status_code))
            return False
        pos += len(chunk)
        no = rr.headers.get('Upload-Offset')
        if no:
            pos = int(no)

    log('  OK {0} ({1} byte)'.format(target, pos))
    return True


def main():
    if len(sys.argv) < 2:
        log(__doc__)
        sys.exit(1)

    if sys.argv[1] == '--json':
        jobs = json.loads(sys.argv[2])
    else:
        jobs = []
        local = sys.argv[1]
        targets = sys.argv[2:] or [os.path.basename(local)]
        for t in targets:
            jobs.append({'local': local, 'target': t})

    info = get_upload_info()
    if not info:
        sys.exit(2)

    ok = True
    for job in jobs:
        local = job['local']
        target = job['target']
        with open(local, 'rb') as fh:
            data = fh.read()
        log('Yukleniyor: {0} -> {1}'.format(local, target))
        if not tus_upload(info, target, data):
            ok = False

    log('TAMAM' if ok else 'HATA VAR')
    sys.exit(0 if ok else 3)


if __name__ == '__main__':
    main()
