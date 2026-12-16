"""
Tam Deploy - tek komutta:
1. Repo -> ZIP (setup.sh dahil)
2. TUS ile site.zip yukle
3. Cron olustur: unzip + setup
4. Kurulumu izle
"""
import io
import os
import sys
import time
import zipfile
from urllib.parse import urlparse

import requests

API = 'https://developers.hostinger.com/api'
USERNAME = os.getenv('DEPLOY_USERNAME', 'u795517233')
DOMAIN = os.getenv('DEPLOY_DOMAIN', 'portfolioavcisi.com')
PUBLIC_DIR = '/home/{0}/domains/{1}/public_html'.format(USERNAME, DOMAIN)
REPO_ZIP = ('https://codeload.github.com/Emrahkadi/portf-yavc-s-/zip/'
            'refs/heads/main')

H = {
    'Authorization': 'Bearer ' + os.getenv('HOSTINGER_API_TOKEN', ''),
    'Accept': 'application/json',
    'Content-Type': 'application/json',
}


def api(method, path, **kw):
    return requests.request(method, API + path, headers=H, timeout=90, **kw)


def log(msg):
    print(msg, flush=True)


# ----------------------------------------------------------------------
def build_zip():
    """Repo'yu indir, public_html dosyalarini + setup.sh'i yerlestir, ZIP'le"""
    log('[1/5] Repo indiriliyor...')
    r = requests.get(REPO_ZIP, timeout=180)
    r.raise_for_status()

    src = zipfile.ZipFile(io.BytesIO(r.content))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as out:
        for item in src.namelist():
            if item.endswith('/'):
                continue
            name = item.split('/', 1)[1] if '/' in item else item
            if not name:
                continue
            root = name.split('/')[0]
            if root in ('__pycache__', '.git', 'logs', 'data',
                        'monitoring/prometheus/data', 'public_html'):
                continue
            out.writestr(name, src.read(item))

        # public_html dosyalari (index.php + .htaccess) ayri yukleniyor,
        # ZIP'te olsa da public_html icinde tutalim
        for name in src.namelist():
            if name.endswith('public_html/index.php') or \
               name.endswith('public_html/.htaccess'):
                out.writestr(name.split('public_html/', 1)[1], src.read(name))

    src.close()
    data = buf.getvalue()
    log('      ZIP hazir: {0} byte'.format(len(data)))
    return data


def tus_upload(info, filename, data):
    """TUS 1.0.0 ile tek dosya yukle"""
    base = info['url'].rstrip('/')
    auth = (info.get('auth_key') or '').strip()
    rest = (info.get('rest_auth_key') or '').strip()
    tgt = '{0}/{1}?override=true'.format(base, filename)

    hdrs = {
        'X-Auth': auth,
        'X-Auth-Rest': rest,
        'Tus-Resumable': '1.0.0',
        'Upload-Length': str(len(data)),
        'Upload-Offset': '0',
    }

    up = requests.post(tgt, headers=hdrs, timeout=300)
    if up.status_code not in (200, 201, 204):
        log('      TUS create HATA: {0} {1}'.format(up.status_code, up.text[:200]))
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
            log('      Chunk HATA: {0}'.format(rr.status_code))
            return False
        pos += len(chunk)
        no = rr.headers.get('Upload-Offset')
        if no:
            pos = int(no)

    log('      {0} yuklendi ({1} byte)'.format(filename, pos))
    return True


def get_upload_info():
    """Upload URL + anahtarlar al"""
    r = api('POST', '/hosting/v1/files/upload-urls',
            json={'username': USERNAME, 'domain': DOMAIN})
    if r.status_code != 200:
        log('      HATA: upload URL {0} {1}'.format(r.status_code, r.text[:200]))
        return None
    return r.json()


def upload_zip(zip_bytes):
    """TUS ile site.zip yukle"""
    log('[2/5] Upload URL aliniyor...')
    info = get_upload_info()
    if not info:
        return False
    return tus_upload(info, 'site.zip', zip_bytes)


def upload_env():
    """Gizli .env dosyasini yukle"""
    log('[3/5] .env yukleniyor...')
    with open('.env', 'rb') as f:
        content = f.read()
    info = get_upload_info()
    if not info:
        return False
    return tus_upload(info, '.env', content)


def setup_cron():
    """Iki cron olustur:
    1) install  -> tek seferlik kurulum (her 2 dk)
    2) watchdog -> bot calismiyorsa yeniden baslat (her 5 dk)
    """
    log('[4/6] Cron olusturuluyor...')

    # Eski cron'lari sil
    rj = api('GET', '/hosting/v1/accounts/{0}/cron-jobs'.format(USERNAME))
    d = rj.json()
    jobs = d if isinstance(d, list) else d.get('data', [])
    for j in jobs:
        api('DELETE', '/hosting/v1/accounts/{0}/cron-jobs/{1}'.format(
            USERNAME, j.get('uid')))
        log('      Eski cron silindi: {0}'.format(j.get('uid')))

    # 1) INSTALL - tek seferlik kurulum (kodu /btcbot'a tasir)
    install_cmd = 'bash {0}/install.sh'.format(PUBLIC_DIR)
    r = api('POST', '/hosting/v1/accounts/{0}/cron-jobs'.format(USERNAME),
            json={'time': '*/2 * * * *', 'command': install_cmd})
    if r.status_code not in (200, 201):
        log('      HATA install cron: {0} {1}'.format(r.status_code, r.text[:250]))
        return None, None
    install_uid = r.json().get('uid')
    log('      install cron: {0}'.format(install_uid))

    # 2) WATCHDOG - bot olurse yeniden baslat
    # Kod /btcbot'a tasindigi icin watchdog da orada
    watchdog_cmd = 'bash /home/{0}/btcbot/deploy/watchdog.sh'.format(USERNAME)
    r2 = api('POST', '/hosting/v1/accounts/{0}/cron-jobs'.format(USERNAME),
             json={'time': '*/5 * * * *', 'command': watchdog_cmd})
    watchdog_uid = r2.json().get('uid') if r2.status_code in (200, 201) else None
    log('      watchdog cron: {0}'.format(watchdog_uid))
    log('      install cmd : {0}'.format(install_cmd))
    log('      watchdog cmd: {0}'.format(watchdog_cmd))

    return install_uid, watchdog_uid


def watch(uid, max_iter=20):
    """Kurulumu izle"""
    log('[5/5] Kurulum izleniyor...')
    for i in range(max_iter):
        time.sleep(10)
        r = api('GET', '/hosting/v1/accounts/{0}/cron-jobs/{1}/output'.format(
            USERNAME, uid))
        out = ''
        if r.status_code == 200:
            d = r.json()
            if isinstance(d, dict) and 'data' in d:
                d = d['data']
            out = d.get('output', '') if isinstance(d, dict) else str(d)

        # Dosya kontrolu
        rf = api('GET', '/hosting/v1/accounts/{0}/domains/{1}/files?path=/'.format(
            USERNAME, DOMAIN))
        files = []
        if rf.status_code == 200:
            files = [f.get('name') for f in rf.json().get('items', [])]

        log('      [{0:>2}] dosya={1} | output={2} satir'.format(
            i + 1, len(files),
            len(out.strip()) if out else 0))

        if out.strip():
            log('')
            log('=' * 68)
            log('CRON OUTPUT')
            log('=' * 68)
            log(out[-3000:])
            log('')
            break

        if 'run_bot.py' in files and 'venv' in str(files):
            log('      Kurulum ilerliyor...')

    # Dosya listesi
    rf = api('GET', '/hosting/v1/accounts/{0}/domains/{1}/files?path=/'.format(
        USERNAME, DOMAIN))
    if rf.status_code == 200:
        items = rf.json().get('items', [])
        log('')
        log('Sunucu dosyalari ({0}):'.format(len(items)))
        for it in items[:25]:
            log('  - {0:<12} {1:<30} {2}'.format(
                it.get('type'), it.get('name'), it.get('size_bytes', '')))
    return True


def main():
    log('=' * 68)
    log('TAM DEPLOY - {0}'.format(DOMAIN))
    log('=' * 68)

    z = build_zip()
    if not upload_zip(z):
        return 1
    if not upload_env():
        return 1

    # install.sh ve watchdog.sh'i public_html'e ayri yukle
    # (tavuk-yumurta sorunu: scriptler ZIP'in icinde ama ZIP'i acan da o)
    log('[4/6] Scriptler yukleniyor...')
    scripts = [
        ('deploy/install.sh', 'install.sh'),
        ('deploy/watchdog.sh', 'watchdog.sh'),
        ('deploy/update.sh', 'update.sh'),
        ('public_html/index.php', 'index.php'),
        ('public_html/.htaccess', '.htaccess'),
        ('public_html/proxy.py', 'proxy.py'),
    ]
    for src, dst in scripts:
        try:
            with open(src, 'rb') as f:
                data = f.read()
        except IOError:
            log('      ATLANDI (yok): {0}'.format(src))
            continue
        info = get_upload_info()
        if not info:
            return 1
        if not tus_upload(info, dst, data):
            return 1

    install_uid, watchdog_uid = setup_cron()
    if not install_uid:
        return 1
    watch(install_uid)
    return 0


if __name__ == '__main__':
    sys.exit(main())
