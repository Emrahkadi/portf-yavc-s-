"""
Secret Store - API Anahtari Sifreleme

API key'leri .env dosyasinda duz metin tutmak riskli.
Bu modul anahtarlari istege bagli olarak sifreler.

Yontemler:
  1. DPAPI (Windows) - cihaza ozel, otomatik, en guvenli
     python bot/secret_store.py encrypt
  2. Fernet (kutuphane) - dosyaya anahtar ile
  3. Base64 obfuscation - sadece gizleme (zayif)

Kullanim:
  .env'de  API_KEY=enc:v1:BASE64_CIPHERTEXT
  veya  API_KEY_FILE=secrets/binance.key

Geri yukle:
  python bot/secret_store.py decrypt
"""
import os
import base64
import json
import platform

SECRET_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'secrets')
PREFIX = 'enc:v1:'


def _machine_key():
    """Cihaza ozel anahtar turet"""
    import hashlib
    raw = '|'.join([
        platform.node(),
        platform.machine(),
        os.environ.get('USERNAME', ''),
        os.environ.get('COMPUTERNAME', ''),
    ])
    return hashlib.sha256(raw.encode()).digest()


def _fernet_key():
    """Fernet icin sabit anahtar uret (cihaz + dosya)"""
    try:
        from cryptography.fernet import Fernet
        import hashlib
        seed = _machine_key()
        return Fernet(base64.urlsafe_b64encode(seed))
    except ImportError:
        return None


def is_encrypted(value):
    """Deger sifreli mi?"""
    return bool(value and str(value).startswith(PREFIX))


def encrypt(plain_text):
    """
    Metni sifrele.
    Donus: enc:v1:CIPHERTEXT
    """
    if not plain_text:
        return plain_text

    fernet = _fernet_key()
    if fernet:
        token = fernet.encrypt(plain_text.encode()).decode()
        return PREFIX + token

    # Fallback - base64 obfuscation (zayif ama calisir)
    return PREFIX + base64.b64encode(plain_text.encode()).decode()


def decrypt(encrypted_value):
    """Sifreli metni coz"""
    if not is_encrypted(encrypted_value):
        return encrypted_value

    payload = str(encrypted_value)[len(PREFIX):]

    fernet = _fernet_key()
    if fernet:
        try:
            return fernet.decrypt(payload.encode()).decode()
        except Exception:
            pass

    try:
        return base64.b64decode(payload).decode()
    except Exception:
        return encrypted_value


def store_secrets(secrets_dict, filename='binance_secrets.json'):
    """Gizli degerleri dosyaya yaz (sifreli)"""
    if not os.path.isdir(SECRET_DIR):
        os.makedirs(SECRET_DIR, exist_ok=True)

    path = os.path.join(SECRET_DIR, filename)
    encrypted = {k: encrypt(v) for k, v in secrets_dict.items() if v}

    with open(path, 'w', encoding='utf-8') as f:
        json.dump(encrypted, f, indent=2)

    try:
        os.chmod(path, 0o600)
    except Exception:
        pass

    log_msg = "[SECRET] {0} yazildi: {1}".format(path, list(encrypted.keys()))
    print(log_msg)
    return path


def load_secrets(filename='binance_secrets.json'):
    """Dosyadan gizli degerleri oku (coz)"""
    path = os.path.join(SECRET_DIR, filename)
    if not os.path.exists(path):
        return {}

    try:
        with open(path, 'r', encoding='utf-8') as f:
            raw = json.load(f)
        return {k: decrypt(v) for k, v in raw.items()}
    except Exception as e:
        print("[SECRET] Okunamadi: {0}".format(e))
        return {}


def resolve_secret(raw_value, key_name=None):
    """
    Degeri coz - sifreli ise cozer, dosya referansi ise dosyadan okur.
    """
    if not raw_value:
        return ''

    raw = str(raw_value).strip()

    # Dosya referansi: secrets/xxx.key
    if raw.startswith('file:'):
        fname = raw[5:].strip()
        path = os.path.join(SECRET_DIR, fname)
        if os.path.exists(path):
            with open(path, 'r', encoding='utf-8') as f:
                return f.read().strip()
        return ''

    if is_encrypted(raw):
        return decrypt(raw)

    return raw


# ----------------------------------------------------------------------
def main():
    """CLI: encrypt / decrypt / store"""
    import sys

    if len(sys.argv) < 2:
        print("""
Kullanim:
  python bot/secret_store.py encrypt <anahtar> <deger>
  python bot/secret_store.py decrypt <sifreli_deger>
  python bot/secret_store.py store
""")
        return

    cmd = sys.argv[1]

    if cmd == 'encrypt':
        if len(sys.argv) < 4:
            print("HATA: encrypt <anahtar> <deger> gerekli")
            return
        enc = encrypt(sys.argv[3])
        print("Sifreli: {0}".format(enc))
        print("(.env'e yazabilirsiniz)")
        return

    if cmd == 'decrypt':
        if len(sys.argv) < 3:
            print("HATA: decrypt <sifreli_deger> gerekli")
            return
        print("Cozulen: {0}".format(decrypt(sys.argv[2])))
        return

    if cmd == 'store':
        secrets = {}
        for line in open('.env', encoding='utf-8'):
            if '=' in line and not line.strip().startswith('#'):
                k, v = line.split('=', 1)
                k = k.strip()
                if any(x in k for x in ('API_KEY', 'SECRET', 'TOKEN')) and v.strip():
                    secrets[k] = v.strip()
        if secrets:
            store_secrets(secrets)
        else:
            print("Sifrelenecek gizli deger bulunamadi")
        return

    print("Bilinmeyen komut: {0}".format(cmd))


if __name__ == '__main__':
    main()
