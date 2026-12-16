<?php
/**
 * ============================================
 * BTC Trading Bot - Kimlik Dogrulama & Guvenlik
 * ============================================
 * Tek kullanicili session tabanli giris sistemi.
 *
 * Kullanici bilgileri public_html/.env dosyasinda (DASHBOARD_USER /
 * DASHBOARD_PASS) tutulur; .env repoya girmez.
 *
 * Guvenlik katmanlari:
 *   - Oturum cookie'si: HttpOnly + SameSite=Lax + Secure (HTTPS)
 *   - CSRF token (hash_equals ile dogrulanir)
 *   - Oturum sabitleme (session fixation) korumasi
 *   - IP bazli hiz sinirlama (rate limiting) - dosya tabanli
 *   - Kaba kuvvet korumasi (artan bekleme)
 *   - Mutlak oturum suresi + boskalma zaman asimi
 *   - Guvenlik header'lari (CSP, HSTS, X-Frame-Options, ...)
 *   - Girdi dogrulama ve hata mesajlarinin genellenmesi
 * ============================================
 */

declare(strict_types=1);

// --- Oturum ayarlari (giris sayfasindan ONCE cagrilmalidir) ---
if (session_status() === PHP_SESSION_NONE) {
    $https = (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off')
        || (($_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '') === 'https')
        || (($_SERVER['SERVER_PORT'] ?? '') === '443');

    session_set_cookie_params([
        'lifetime' => 0,
        'path'     => '/',
        'domain'   => '',
        'secure'   => $https,
        'httponly' => true,
        'samesite' => 'Lax',
    ]);
    session_name('BTCBOT_SESSID');
    session_start();
}

// ============================================================
// Guvenlik header'lari
// ============================================================
/**
 * Guvenlik header'larini gonderir (CSP dahil).
 */
function auth_send_security_headers(): void
{
    if (headers_sent()) {
        return;
    }

    // Content Security Policy
    // - 'unsafe-inline' script icin gerekli (app.js icinde style atamalari var)
    //   ama daha guvenli olan: nonce kullanmak. Simdilik icin strict-dynamic
    //   yerine inline izin verilip disaridan sadece kendi domainimize izin verilir.
    $csp = implode('; ', [
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "media-src 'self' blob:",
        "font-src 'self' data:",
        "connect-src 'self'",
        "frame-ancestors 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "object-src 'none'",
    ]);

    header('Content-Security-Policy: ' . $csp);
    header('X-Content-Type-Options: nosniff');
    header('X-Frame-Options: DENY');
    header('Referrer-Policy: strict-origin-when-cross-origin');
    header('Permissions-Policy: geolocation=(), microphone=(), camera=(), payment=(), usb=()');
    header('Cross-Origin-Opener-Policy: same-origin');
    header('Cross-Origin-Resource-Policy: same-origin');
    header_remove('X-Powered-By');

    if ((!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off')
        || (($_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '') === 'https')) {
        header('Strict-Transport-Security: max-age=31536000; includeSubDomains');
    }
}

/**
 * Guvenlik header'larini hemen gonder.
 */
auth_send_security_headers();

// ============================================================
// IP ve kucuk dosya tabanli hiz sinirlama
// ============================================================
const AUTH_RATE_DIR   = __DIR__ . '/../data/ratelimit';
const AUTH_MAX_LOGIN  = 8;     // 5 dakika icinde izin verilen basarisiz giris
const AUTH_WINDOW     = 300;   // pencere (saniye)
const AUTH_MAX_REQ    = 120;   // 1 dakikada izin verilen istek
const AUTH_REQ_WINDOW = 60;

/**
 * Istemci IP adresi (proxy arkasinda olabilir).
 */
function auth_client_ip(): string
{
    $ip = $_SERVER['REMOTE_ADDR'] ?? '0.0.0.0';
    // Bilinen proxy header'larini guvenilir kabul etme (sahte olabilir)
    return substr((string) $ip, 0, 45);
}

/**
 * Rate limit dosyasini temizler (eski kayitlari siler).
 */
function auth_rate_cleanup(string $file): void
{
    if (!is_readable($file)) {
        return;
    }
    $now = time();
    $keep = [];
    foreach (explode("\n", (string) @file_get_contents($file)) as $line) {
        $line = trim($line);
        if ($line === '') {
            continue;
        }
        $parts = explode(':', $line);
        if (count($parts) < 2) {
            continue;
        }
        $ts = (int) $parts[0];
        if ($now - $ts < 600) {
            $keep[] = $line;
        }
    }
    @file_put_contents($file, implode("\n", $keep), LOCK_EX);
}

/**
 * Rate limit kontrolu. @return bool true = gecersiz, false = gecersiz
 */
function auth_rate_check(string $bucket, int $max, int $window): bool
{
    if (!is_dir(AUTH_RATE_DIR)) {
        @mkdir(AUTH_RATE_DIR, 0775, true);
    }
    $key = hash('sha256', $bucket . '|' . auth_client_ip());
    $file = AUTH_RATE_DIR . '/' . substr($key, 0, 24) . '.txt';

    auth_rate_cleanup($file);

    $now = time();
    $hits = [];
    if (is_readable($file)) {
        foreach (explode("\n", (string) @file_get_contents($file)) as $line) {
            $line = trim($line);
            if ($line === '') {
                continue;
            }
            $parts = explode(':', $line);
            if (count($parts) < 2) {
                continue;
            }
            $ts = (int) $parts[0];
            if ($now - $ts < $window) {
                $hits[] = $ts . ':' . $parts[1];
            }
        }
    }

    if (count($hits) >= $max) {
        return true;
    }

    $hits[] = $now . ':1';
    @file_put_contents($file, implode("\n", $hits), LOCK_EX);
    return false;
}

/**
 * Rate limit sayacini sifirlar (basarili giris sonrasi).
 */
function auth_rate_reset(string $bucket): void
{
    $key = hash('sha256', $bucket . '|' . auth_client_ip());
    $file = AUTH_RATE_DIR . '/' . substr($key, 0, 24) . '.txt';
    @unlink($file);
}

// --- Kullanici bilgileri ---
// Kaynak: public_html/.env (gitignored, sadece sunucuda)
// Not: .env dosyasi .htaccess ile web erisimine kapalidir,
// ancak PHP sunucu tarafi dosya okuyabilir.
const AUTH_ENV_FILE = __DIR__ . '/../.env';

/**
 * .env dosyasindan belirtilen anahtari okur.
 * parse_ini_file() kullanilmaz; sifre gibi karakterlerde hata verir.
 * @return string
 */
function auth_env_value(string $key): string
{
    static $values = null;

    if ($values === null) {
        $values = [];
        if (is_readable(AUTH_ENV_FILE)) {
            $fh = @fopen(AUTH_ENV_FILE, 'r');
            if ($fh) {
                while (($line = fgets($fh)) !== false) {
                    $line = trim($line);
                    if ($line === '' || $line[0] === '#') {
                        continue;
                    }
                    $pos = strpos($line, '=');
                    if ($pos === false) {
                        continue;
                    }
                    $k = trim(substr($line, 0, $pos));
                    $v = trim(substr($line, $pos + 1));
                    // Tırnak temizleme
                    if (strlen($v) >= 2) {
                        $first = $v[0];
                        $last = $v[strlen($v) - 1];
                        if (($first === '"' && $last === '"') || ($first === "'" && $last === "'")) {
                            $v = substr($v, 1, -1);
                        }
                    }
                    $values[$k] = $v;
                }
                fclose($fh);
            }
        }
    }

    return isset($values[$key]) ? (string) $values[$key] : '';
}

/**
 * Kullanici bilgilerini yukler.
 * @return array{username:string, password:string}|null
 */
function auth_load_credentials(): ?array
{
    $username = auth_env_value('DASHBOARD_USER');
    $password = auth_env_value('DASHBOARD_PASS');

    if ($username === '' || $password === '') {
        return null;
    }
    return ['username' => $username, 'password' => $password];
}

/**
 * Sifreyi bcrypt hash'ine cevirir (salt rastgele - her cagirmada farkli
 * olabilir, password_verify yine dogru sonucu verir).
 */
function auth_password_hash(string $password): string
{
    return password_hash($password, PASSWORD_BCRYPT);
}

/**
 * Oturum yasam döngüsü kontrolu.
 *   - Mutlak sure (ABSOLUTE_TIMEOUT) - 8 saat
 *   - Boskalma zaman asimi (IDLE_TIMEOUT) - 30 dakika
 *   - IP degistiyse oturumu reddet (session hijacking)
 */
function auth_check_session(): void
{
    if (empty($_SESSION['auth_user'])) {
        return;
    }

    $now = time();

    // IP degisikligi (oturum caldirma korumasi)
    $sessionIp = $_SESSION['auth_ip'] ?? '';
    if ($sessionIp !== '' && !hash_equals($sessionIp, auth_client_ip())) {
        auth_logout();
        return;
    }

    // Mutlak sure
    $since = (int) ($_SESSION['auth_since'] ?? 0);
    if ($since > 0 && ($now - $since) > 28800) {   // 8 saat
        auth_logout();
        return;
    }

    // Boskalma zaman asimi
    $last = (int) ($_SESSION['auth_last_seen'] ?? $since);
    if ($last > 0 && ($now - $last) > 1800) {    // 30 dakika
        auth_logout();
        return;
    }

    $_SESSION['auth_last_seen'] = $now;
}

/**
 * Kullanici zaten giris yapti mi?
 */
function auth_is_logged_in(): bool
{
    auth_check_session();
    return !empty($_SESSION['auth_user']);
}

/**
 * CSRF token uretir (session basina).
 */
function auth_csrf_token(): string
{
    if (empty($_SESSION['csrf_token'])) {
        $_SESSION['csrf_token'] = bin2hex(random_bytes(32));
    }
    return $_SESSION['csrf_token'];
}

/**
 * Gelen CSRF tokenini dogrular.
 */
function auth_verify_csrf(?string $token): bool
{
    return !empty($_SESSION['csrf_token'])
        && is_string($token)
        && hash_equals($_SESSION['csrf_token'], $token);
}

/**
 * Basarisiz giris sayacini artirir.
 */
function auth_register_failure(): void
{
    $_SESSION['login_failures'] = (int) ($_SESSION['login_failures'] ?? 0) + 1;
    $_SESSION['login_last_fail'] = time();
}

/**
 * Basarisiz giris sonrasi beklenecek sure (sn).
 */
function auth_lockout_seconds(): int
{
    $failures = (int) ($_SESSION['login_failures'] ?? 0);
    if ($failures < 3) {
        return 0;
    }
    // 3 hatadan sonra her denemede 2 sn artan bekleme (max 60 sn)
    return min(60, ($failures - 2) * 2);
}

/**
 * Kullanici adi + sifre ile giris yaptirir.
 * @return bool
 */
function auth_login(string $username, string $password): bool
{
    // IP bazli hiz sinirlama (kaba kuvvet)
    if (auth_rate_check('login', AUTH_MAX_LOGIN, AUTH_WINDOW)) {
        return false;
    }

    $creds = auth_load_credentials();
    if ($creds === null) {
        return false;
    }

    // Uzunluk kontrolleri (istemeden gelen devasa girdileri ele)
    if (strlen($username) > 64 || strlen($password) > 256) {
        auth_register_failure();
        return false;
    }

    // Kullanici adi karsilastirmasi (sabit zamanli)
    $userOk = hash_equals($creds['username'], $username);

    // Sifre karsilastirmasi (sabit zamanli)
    $passOk = hash_equals($creds['password'], $password);

    if ($userOk && $passOk) {
        // Oturumu yenile (session fixation korumasi)
        session_regenerate_id(true);
        $_SESSION['auth_user'] = $creds['username'];
        $_SESSION['auth_since'] = time();
        $_SESSION['auth_last_seen'] = time();
        $_SESSION['auth_ip'] = auth_client_ip();
        $_SESSION['auth_ua'] = substr((string) ($_SERVER['HTTP_USER_AGENT'] ?? ''), 0, 200);
        unset($_SESSION['login_failures'], $_SESSION['login_last_fail']);
        auth_csrf_token();
        auth_rate_reset('login');
        return true;
    }

    auth_register_failure();
    return false;
}

/**
 * Oturumu kapatir.
 */
function auth_logout(): void
{
    $_SESSION = [];
    if (ini_get('session.use_cookies')) {
        $p = session_get_cookie_params();
        setcookie(session_name(), '', [
            'expires'  => time() - 42000,
            'path'     => $p['path'],
            'domain'   => $p['domain'],
            'secure'   => $p['secure'],
            'httponly' => $p['httponly'],
            'samesite' => $p['samesite'],
        ]);
    }
    session_destroy();
}

/**
 * Giriş zorunlu degilse sayfayi yonlendirir.
 */
function auth_require_login(): void
{
    if (!auth_is_logged_in()) {
        $target = $_SERVER['REQUEST_URI'] ?? '/';
        header('Location: /login.php?next=' . urlencode($target));
        exit;
    }
}

/**
 * API istekleri icin: giriyorsa 401 JSON doner.
 */
function auth_require_api(): void
{
    if (!auth_is_logged_in()) {
        http_response_code(401);
        header('Content-Type: application/json; charset=utf-8');
        echo json_encode(['error' => 'Yetkisiz - giris gerekli']);
        exit;
    }
}
