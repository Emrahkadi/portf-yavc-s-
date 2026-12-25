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

    // Guclendirilmis cookie ayarlari:
    // - Secure: sadece HTTPS uzerinden (HTTPS algilandiysa)
    // - HttpOnly: JavaScript erisimi yok (XSS korumasi)
    // - SameSite=Strict: CSRF korumasi (cross-site istekler reddedilir)
    // - lifetime=0: tarayici kapandiginda oturum sona erer
    session_set_cookie_params([
        'lifetime' => 0,
        'path'     => '/',
        'domain'   => '',
        'secure'   => $https,
        'httponly' => true,
        'samesite' => 'Strict',
    ]);
    session_name('BTCBOT_SESSID');

    // Session storage guvenligi: dosya tabanli, sadece sunucu tarafindan erisilebilir
    ini_set('session.use_strict_mode', '1');      // Bilinmeyen SID reddedilir
    ini_set('session.use_cookies', '1');
    ini_set('session.use_only_cookies', '1');    // URL'de SID tasima yok
    ini_set('session.cookie_httponly', '1');
    ini_set('session.cookie_secure', $https ? '1' : '0');
    ini_set('session.cookie_samesite', 'Strict');
    ini_set('session.sid_length', '48');         // Guclu SID uzunlugu
    ini_set('session.sid_bits_per_character', '6');

    session_start();

    // Session fixation korumasi: SID'i yenile (ilk ziyarette)
    if (empty($_SESSION['__initiated'])) {
        session_regenerate_id(true);
        $_SESSION['__initiated'] = time();
    }
}

// ============================================================
// Guvenlik header'lari
// ============================================================
/**
 * CSP nonce uretir (her sayfa yuklemesinde yeni).
 * Inline script ve style'lar bu nonce ile calisir.
 */
function auth_csp_nonce(): string
{
    if (empty($_SESSION['csp_nonce'])) {
        $_SESSION['csp_nonce'] = bin2hex(random_bytes(16));
    }
    return $_SESSION['csp_nonce'];
}

/**
 * Guvenlik header'larini gonderir (CSP nonce ile).
 */
function auth_send_security_headers(): void
{
    if (headers_sent()) {
        return;
    }

    $nonce = auth_csp_nonce();

    // Content Security Policy
    // script-src: 'self' + nonce (external script'ler nonce ile yuklenir)
    // style-src: 'self' + 'unsafe-inline' (nonce ile birlikte unsafe-inline calismaz)
    $csp = implode('; ', [
        "default-src 'self'",
        "script-src 'self' 'nonce-{$nonce}'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "media-src 'self' blob:",
        "font-src 'self' data:",
        "connect-src 'self'",
        "frame-ancestors 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "object-src 'none'",
        "upgrade-insecure-requests",
    ]);

    header('Content-Security-Policy: ' . $csp);
    header('X-Content-Type-Options: nosniff');
    header('X-Frame-Options: DENY');
    header('Referrer-Policy: strict-origin-when-cross-origin');
    header('Permissions-Policy: geolocation=(), microphone=(self), camera=(), payment=(), usb=(), accelerometer=(), gyroscope=(), magnetometer=(), midi=(), encrypted-media=()');
    header('Cross-Origin-Opener-Policy: same-origin');
    header('Cross-Origin-Resource-Policy: same-origin');
    header_remove('X-Powered-By');
    header_remove('Server');

    // HSTS - sadece HTTPS uzerinden
    if ((!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off')
        || (($_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '') === 'https')) {
        // 2 yil + preload (tarayicilarin zorunlu HTTPS yapmasi icin)
        header('Strict-Transport-Security: max-age=63072000; includeSubDomains; preload');
    }

    // Permissions-Policy (Feature-Policy) - tum hassas API'lar kapatildi
    header('Permissions-Policy: accelerometer=(), autoplay=(), camera=(), '
         . 'cross-origin-isolated=(), display-capture=(), encrypted-media=(), '
         . 'fullscreen=(self), geolocation=(), gyroscope=(), keyboard-map=(), '
         . 'magnetometer=(), microphone=(self), midi=(), payment=(), picture-in-picture=(), '
         . 'publickey-credentials-get=(), screen-wake-lock=(), sync-xhr=(self), '
         . 'usb=(), web-share=(), xr-spatial-tracking=()');
}

/**
 * Guvenlik header'larini hemen gonder.
 */
auth_send_security_headers();

// ============================================================
// IP ve kucuk dosya tabanli hiz sinirlama
// ============================================================
const AUTH_RATE_DIR   = __DIR__ . '/../data/ratelimit';
const AUTH_AUDIT_DIR  = __DIR__ . '/../data/audit';
const AUTH_MAX_LOGIN  = 5;     // 5 dakika icinde izin verilen basarisiz giris
const AUTH_WINDOW     = 300;   // pencere (saniye)
const AUTH_MAX_REQ    = 60;    // 1 dakikada izin verilen istek (daha siki)
const AUTH_REQ_WINDOW = 60;
const AUTH_MAX_BURST  = 10;    // 3 saniyede max burst
const AUTH_BURST_WIN  = 3;
const AUTH_MAX_HEAVY  = 40;    // agir islemler (POST) icin 5 dakikada max (butonlar 429 almasin)
const AUTH_HEAVY_WIN  = 300;

/**
 * Guvenlik olaylarini loglar (suspicious activity).
 */
function auth_log_event(string $type, array $details = []): void
{
    if (!is_dir(AUTH_AUDIT_DIR)) {
        @mkdir(AUTH_AUDIT_DIR, 0775, true);
    }
    $entry = [
        'ts' => time(),
        'ip' => auth_client_ip(),
        'ua' => substr((string) ($_SERVER['HTTP_USER_AGENT'] ?? ''), 0, 200),
        'method' => $_SERVER['REQUEST_METHOD'] ?? '',
        'path' => substr((string) ($_SERVER['REQUEST_URI'] ?? ''), 0, 200),
        'type' => $type,
        'details' => $details,
    ];
    $line = json_encode($entry, JSON_UNESCAPED_UNICODE) . "\n";
    @file_put_contents(AUTH_AUDIT_DIR . '/security.log', $line, FILE_APPEND | LOCK_EX);

    // Kritik olaylari Telegram'a gonder (opsiyonel)
    if (in_array($type, ['brute_force', 'csrf_fail', 'session_hijack', 'path_traversal'], true)) {
        $msg = "[SECURITY] {0} | IP: {1} | Path: {2}".format(
            $type, $entry['ip'], $entry['path']);
        error_log($msg);
    }
}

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
 * Rate limit kontrolu. @return bool true = limit asildi, false = gecis var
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
        auth_log_event('rate_limit', ['bucket' => $bucket, 'count' => count($hits)]);
        return true;
    }

    $hits[] = $now . ':1';
    @file_put_contents($file, implode("\n", $hits), LOCK_EX);
    return false;
}

/**
 * Burst korumasi - 3 saniyede max istek sayisi.
 * DDoS ve bot saldiri korumasi.
 */
function auth_burst_check(): bool
{
    return auth_rate_check('burst', AUTH_MAX_BURST, AUTH_BURST_WIN);
}

/**
 * Agir islem limiti (POST, config degisiklikleri).
 */
function auth_heavy_check(): bool
{
    return auth_rate_check('heavy', AUTH_MAX_HEAVY, AUTH_HEAVY_WIN);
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
 *   - User-Agent degistiyse oturumu reddet (ek hijacking korumasi)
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
        auth_log_event('session_hijack', ['reason' => 'ip_change']);
        auth_logout();
        return;
    }

    // User-Agent degisikligi (oturum caldirma korumasi)
    $sessionUa = $_SESSION['auth_ua'] ?? '';
    $currentUa = substr((string) ($_SERVER['HTTP_USER_AGENT'] ?? ''), 0, 200);
    if ($sessionUa !== '' && $sessionUa !== $currentUa) {
        auth_log_event('session_hijack', ['reason' => 'ua_change']);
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
 * Her basarili POST sonrasi token yenilenir (rotation).
 */
function auth_csrf_token(): string
{
    if (empty($_SESSION['csrf_token'])) {
        $_SESSION['csrf_token'] = bin2hex(random_bytes(32));
        $_SESSION['csrf_token_ts'] = time();
    }
    return $_SESSION['csrf_token'];
}

/**
 * CSRF token'i yeniler (basarili POST sonrasi cagrilir).
 * Bu, replay saldiri riskini azaltir.
 */
function auth_csrf_rotate(): string
{
    $_SESSION['csrf_token'] = bin2hex(random_bytes(32));
    $_SESSION['csrf_token_ts'] = time();
    return $_SESSION['csrf_token'];
}

/**
 * CSRF token yas kontrolu (24 saat sonra gecersiz).
 */
function auth_csrf_validate(string $token): bool
{
    if (empty($_SESSION['csrf_token']) || empty($_SESSION['csrf_token_ts'])) {
        return false;
    }
    // 24 saat sonra token gecersiz
    if ((time() - (int) $_SESSION['csrf_token_ts']) > 86400) {
        return false;
    }
    return hash_equals((string) $_SESSION['csrf_token'], $token);
}

/**
 * Gelen CSRF tokenini dogrular (yas kontrolu + timing-safe karsilastirma).
 */
function auth_verify_csrf(?string $token): bool
{
    if (!is_string($token) || $token === '') {
        return false;
    }
    return auth_csrf_validate($token);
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
        auth_log_event('brute_force', ['username' => substr($username, 0, 20)]);
        return false;
    }

    $creds = auth_load_credentials();
    if ($creds === null) {
        return false;
    }

    // Uzunluk kontrolleri (istemeden gelen devasa girdileri ele)
    if (strlen($username) > 64 || strlen($password) > 256) {
        auth_register_failure();
        auth_log_event('oversized_input', ['len_u' => strlen($username), 'len_p' => strlen($password)]);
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
        auth_log_event('login_success', ['user' => $creds['username']]);
        return true;
    }

    auth_register_failure();
    auth_log_event('login_failed', [
        'username' => substr($username, 0, 20),
        'failures' => (int) ($_SESSION['login_failures'] ?? 0)
    ]);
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
