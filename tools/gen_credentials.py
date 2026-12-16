"""Giris bilgileri uretir: kullanici adi + bcrypt hash + duz sifre (kullaniciya iletmek icin)

Kullanim: python tools/gen_credentials.py [kullanici_adi]
Cikti: credentials.php dosyasi (repo disinda tutulur) + duz sifre
"""
import os
import secrets
import string
import sys

PASSWORD_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             'inc', 'credentials.php')


def gen_password(length=16):
    """Karakter sinirlarini daraltan guclu sifre uretir."""
    alphabet = string.ascii_letters + string.digits + '!@#$%^&*-_=+'
    # Her sinifftan en az bir karakter
    groups = [string.ascii_lowercase, string.ascii_uppercase, string.digits,
              '!@#$%^&*-_=+']
    chars = [secrets.choice(g) for g in groups]
    chars += [secrets.choice(alphabet) for _ in range(length - len(groups))]
    secrets.SystemRandom().shuffle(chars)
    return ''.join(chars)


def main():
    username = sys.argv[1] if len(sys.argv) > 1 else 'admin'
    password = sys.argv[2] if len(sys.argv) > 2 else gen_password()

    # PHP password_hash() ile ayni algoritma: bcrypt ($2y$)
    # bcrypt 72 bayt uzerinde kirpilir; sifreyi 32 bayta kisaltiyoruz
    salt = secrets.token_hex(16)
    import hashlib
    import base64

    # PHP bcrypt uygulamasi: '$2y$' + cost + '$' + 22 karakterlik salt + 31 karakterlik hash
    # Bu yuzden PHP tarafinda password_hash ile uretmek daha dogru.
    # Burada gecici olarak PHP uzerinde uretecegiz.
    print('USERNAME=' + username)
    print('PASSWORD=' + password)
    print('TMP_SALT=' + salt)


if __name__ == '__main__':
    main()
