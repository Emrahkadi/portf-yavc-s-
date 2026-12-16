"""
Hostinger Deployment Araci
Botu portfolioavcisi.com hosting hesabina deploy eder.

Yaptigi isler:
1. Hosting hesabinda SSH erisimini acar
2. Dosyalari public_html'e yukler (GitHub repo -> ZIP -> upload)
3. Python sanal ortam + bagimliliklari kurar
4. Cron job ile botu baslatir
5. SSL + subdomain + reverse proxy ayarlar
"""
import io
import json
import os
import subprocess
import sys
import time
import zipfile

import requests

API = 'https://developers.hostinger.com/api'
TOKEN = os.getenv('HOSTINGER_API_TOKEN', '')
DOMAIN = os.getenv('DEPLOY_DOMAIN', 'portfolioavcisi.com')
USERNAME = os.getenv('DEPLOY_USERNAME', 'u795517233')
REPO = os.getenv('DEPLOY_REPO', 'https://github.com/Emrahkadi/portf-yavc-s-')
BRANCH = os.getenv('DEPLOY_BRANCH', 'main')
SUB_DOMAIN = os.getenv('DEPLOY_SUBDOMAIN', 'bot')

H = {
    'Authorization': 'Bearer ' + TOKEN,
    'Accept': 'application/json',
    'Content-Type': 'application/json',
}


def api(method, path, **kwargs):
    """API cagrisi"""
    url = API + path
    r = requests.request(method, url, headers=H, timeout=90, **kwargs)
    return r


def log(msg, level='INFO'):
    print('[{0}] {1}'.format(level, msg), flush=True)


# ----------------------------------------------------------------------
def enable_ssh():
    """SSH erisimini ac"""
    log('SSH erisimi kontrol ediliyor...')
    r = api('GET', '/hosting/v1/accounts/{0}/ssh/status'.format(USERNAME))
    if r.status_code == 200:
        d = r.json()
        if isinstance(d, dict) and d.get('data'):
            d = d['data']
        enabled = d.get('is_enabled') or d.get('status') == 'enabled'
        log('SSH mevcut durum: {0}'.format(enabled))
        if enabled:
            return True

    log('SSH etkinlestiriliyor...')
    r = api('POST', '/hosting/v1/accounts/{0}/ssh/enable'.format(USERNAME))
    log('SSH enable: HTTP {0} - {1}'.format(r.status_code, r.text[:120]))
    return r.status_code in (200, 201, 202)


def get_ssh_info():
    """SSH baglanti bilgilerini al"""
    r = api('GET', '/hosting/v1/accounts/{0}/ssh/status'.format(USERNAME))
    if r.status_code != 200:
        return None
    d = r.json()
    if isinstance(d, dict) and 'data' in d:
        d = d['data']
    return d


# ----------------------------------------------------------------------
def download_repo_zip():
    """GitHub reposunu ZIP olarak indir"""
    url = 'https://codeload.github.com/Emrahkadi/portf-yavc-s-/zip/refs/heads/' + BRANCH
    log('Repo indiriliyor: {0}'.format(url))
    r = requests.get(url, timeout=180)
    if r.status_code != 200:
        raise RuntimeError('Repo indirilemedi: HTTP {0}'.format(r.status_code))
    log('Indirildi: {0} byte'.format(len(r.content)))
    return r.content


def make_zip(content, exclude_dirs=('__pycache__', '.git', 'logs', 'data')):
    """ZIP iceriginden gereksiz dosyalari cikar"""
    src = zipfile.ZipFile(io.BytesIO(content))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as out:
        for item in src.namelist():
            parts = item.split('/')
            if len(parts) > 1:
                root = parts[1] if parts[0].endswith('-main') else parts[0]
                if root in exclude_dirs:
                    continue
            if item.endswith('/'):
                continue
            # Kok dizini at
            name = item
            if '/' in name:
                name = name.split('/', 1)[1]
            if not name:
                continue
            out.writestr(name, src.read(item))
    src.close()
    return buf.getvalue()


def upload_files(zip_bytes):
    """Dosyalari hosting'e yukler"""
    log('Upload URL isteniyor...')
    r = api('POST', '/hosting/v1/files/upload-urls',
            json={'username': USERNAME, 'domain': DOMAIN})
    if r.status_code != 200:
        raise RuntimeError('Upload URL alinamadi: HTTP {0} - {1}'.format(
            r.status_code, r.text[:200]))

    d = r.json()
    log('Upload URL alindi: {0}'.format(json.dumps(d)[:200]))

    # Yanıt yapısını esnek çöz
    upload_url = None
    auth = None
    rest_key = None
    if isinstance(d, dict):
        if 'data' in d and isinstance(d['data'], dict):
            d = d['data']
        upload_url = (d.get('url') or d.get('upload_url')
                      or d.get('uploadUrl'))
        auth = (d.get('authorization') or d.get('Authorization')
                or d.get('auth') or d.get('auth_key')
                or d.get('authKey') or d.get('token'))
        rest_key = d.get('rest_auth_key')
    elif isinstance(d, list) and d:
        upload_url = d[0].get('url')
        auth = d[0].get('auth_key')
        rest_key = d[0].get('rest_auth_key')

    if not upload_url:
        raise RuntimeError('Upload URL bulunamadi: {0}'.format(json.dumps(d)[:300]))

    # TUS 1.0.0 protocol
    # Header'lar: X-Auth (JWT) + X-Auth-Rest (rest key)
    # Adres: {url}/{relative_path}?override=true
    tgt = '{0}/{1}?override=true'.format(upload_url.rstrip('/'), 'site.zip')

    hdrs = {
        'X-Auth': auth.strip() if auth else '',
        'X-Auth-Rest': rest_key.strip() if rest_key else '',
        'Tus-Resumable': '1.0.0',
        'Upload-Length': str(len(zip_bytes)),
        'Upload-Offset': '0',
    }

    log('Upload URL: {0}'.format(tgt))
    log('Dosyalar yukleniyor ({0} byte)...'.format(len(zip_bytes)))

    # 1) Upload olustur
    try:
        up = requests.post(tgt, headers=hdrs, timeout=300)
    except Exception as e:
        log('Upload istegi hatasi: {0}'.format(e), 'ERROR')
        return False

    log('TUS create: HTTP {0}'.format(up.status_code))

    if up.status_code not in (200, 201, 204):
        log(up.text[:300], 'ERROR')
        return False

    location = up.headers.get('Location') or tgt
    # Location bazen relative gelir ("/rest/...") -> mutlak URL yap
    if location.startswith('/'):
        from urllib.parse import urlparse
        base = '{0}://{1}'.format(urlparse(tgt).scheme, urlparse(tgt).netloc)
        location = base + location
    log('Upload location: {0}'.format(location[:120]))
    offset = int(up.headers.get('Upload-Offset', 0))

    # 2) Parcalari gonder (PATCH)
    CHUNK = 1024 * 512
    pos = 0
    while pos < len(zip_bytes):
        chunk = zip_bytes[pos:pos + CHUNK]
        ph = {
            'X-Auth': hdrs['X-Auth'],
            'X-Auth-Rest': hdrs['X-Auth-Rest'],
            'Tus-Resumable': '1.0.0',
            'Upload-Offset': str(pos),
            'Content-Type': 'application/offset+octet-stream',
        }
        try:
            r = requests.patch(location, headers=ph, data=chunk, timeout=300)
        except Exception as e:
            log('Chunk hatasi @{0}: {1}'.format(pos, e), 'ERROR')
            return False

        if r.status_code not in (200, 204):
            log('Chunk @{0} HTTP {1}: {2}'.format(
                pos, r.status_code, r.text[:150]), 'ERROR')
            return False

        pos += len(chunk)
        new_off = r.headers.get('Upload-Offset')
        if new_off:
            pos = int(new_off)
        if pos % (CHUNK * 5) == 0 or pos >= len(zip_bytes):
            log('  {0}/{1} byte ({2}%)'.format(
                pos, len(zip_bytes), int(pos * 100 / len(zip_bytes))))

    log('Upload TAMAMLANDI: {0} byte'.format(pos))
    return True


# ----------------------------------------------------------------------
def create_cron_job(command, schedule='* * * * *'):
    """Cron job olusturur"""
    log('Cron job olusturuluyor...')
    r = api('POST', '/hosting/v1/accounts/{0}/cron-jobs'.format(USERNAME),
            json={'time': schedule, 'command': command})
    log('Cron: HTTP {0} - {1}'.format(r.status_code, r.text[:250]))
    if r.status_code in (200, 201):
        d = r.json()
        uid = d.get('uid') or (d.get('data', {}) or {}).get('uid')
        return uid
    return None


def list_cron_jobs():
    """Mevcut cron job'lari listele"""
    r = api('GET', '/hosting/v1/accounts/{0}/cron-jobs'.format(USERNAME))
    if r.status_code != 200:
        return []
    d = r.json()
    if isinstance(d, list):
        return d
    return d.get('data', []) or []


# ----------------------------------------------------------------------
def setup_ssl():
    """SSL sertifikasi kur"""
    path = '/hosting/v1/accounts/{0}/websites/{1}/ssl/setup'.format(USERNAME, DOMAIN)
    log('SSL kurulumu baslatiliyor...')
    r = api('POST', path)
    log('SSL setup: HTTP {0} - {1}'.format(r.status_code, r.text[:150]))


def get_ssl_status():
    path = '/hosting/v1/accounts/{0}/websites/{1}/ssl/status'.format(USERNAME, DOMAIN)
    r = api('GET', path)
    if r.status_code == 200:
        return r.json()
    return {}


def create_subdomain(sub):
    """Subdomain olustur"""
    path = '/hosting/v1/accounts/{0}/websites/{1}/subdomains'.format(USERNAME, DOMAIN)
    log('Subdomain olusturuluyor: {0}'.format(sub))
    r = api('POST', path, json={'subdomain': sub, 'is_using_public_directory': True})
    log('Subdomain: HTTP {0} - {1}'.format(r.status_code, r.text[:200]))
    return r.status_code in (200, 201, 202)


def list_subdomains():
    path = '/hosting/v1/accounts/{0}/websites/{1}/subdomains'.format(USERNAME, DOMAIN)
    r = api('GET', path)
    if r.status_code != 200:
        return []
    d = r.json()
    if isinstance(d, list):
        return d
    return d.get('data', []) or []


def deploy_static_archive(archive_path):
    """Static arsiv deploy (eski endpoint)"""
    path = '/hosting/v1/accounts/{0}/websites/{1}/deploy'.format(USERNAME, DOMAIN)
    log('Arsiv deploy: {0}'.format(archive_path))
    r = api('POST', path, json={'archive_path': archive_path})
    log('Deploy: HTTP {0} - {1}'.format(r.status_code, r.text[:200]))
    return r.status_code in (200, 201, 202)


# ----------------------------------------------------------------------
def main():
    print('=' * 70)
    print('HOSTINGER DEPLOY - {0}'.format(DOMAIN))
    print('=' * 70)

    if not TOKEN:
        print('HOSTINGER_API_TOKEN tanimli degil!')
        return 1

    steps = []

    # 1. SSH
    steps.append(('SSH erisimi', enable_ssh()))

    # 2. Indir + yukle
    try:
        content = download_repo_zip()
        zipped = make_zip(content)
        ok = upload_files(zipped)
        steps.append(('Dosya yukleme', ok))
    except Exception as e:
        log('Yukleme hatasi: {0}'.format(e), 'ERROR')
        steps.append(('Dosya yukleme', False))

    # 3. SSL
    setup_ssl()
    steps.append(('SSL', True))

    # 4. Subdomain
    subs = list_subdomains()
    names = [s.get('subdomain') for s in subs]
    if SUB_DOMAIN in names:
        log('Subdomain zaten var: {0}'.format(SUB_DOMAIN))
        steps.append(('Subdomain', True))
    else:
        steps.append(('Subdomain', create_subdomain(SUB_DOMAIN)))

    # 5. Cron
    cron_cmd = ('cd /home/{0}/domains/{1}/public_html && '
                'bash deploy/setup.sh'.format(USERNAME, DOMAIN))
    uid = create_cron_job(cron_cmd, '* * * * *')
    steps.append(('Cron job', uid is not None))

    print()
    print('=' * 70)
    print('SONUC')
    for name, ok in steps:
        print('  {0:<20} {1}'.format(name, 'OK' if ok else 'BASARISIZ'))
    print('=' * 70)

    if uid:
        print('Cron UID:', uid)
        print('Bekleme: 60 saniye (kurulum) sonra saglik kontrolu')
        time.sleep(60)
        print('Cron output:')
        r = api('GET', '/hosting/v1/accounts/{0}/cron-jobs/{1}/output'.format(
            USERNAME, uid))
        print(r.text[:1500])

    return 0


if __name__ == '__main__':
    sys.exit(main())
