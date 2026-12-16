<?php
/**
 * ============================================
 * BTC Trading Bot - Kimlik Dogrulama
 * ============================================
 * Tek kullanicili basit session tabanli giris sistemi.
 *
 * Kullanici bilgileri inc/credentials.php dosyasinda tutulur:
 *   - Kullanici adi
 *   - password_hash() ile uretilmis sifre hash'i
 *
 * Guvenlik:
 *   - Sifreler asla duz metin saklanmaz (password_verify)
 *   - Oturum cookie'si HttpOnly + SameSite=Lax + Secure (HTTPS)
 *   - CSRF token ile form istekleri korunur
 *   - Basarisiz giris denemelerinde kisa surelik bekleme (brute force)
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

// --- Kullanici bilgileri ---
const AUTH_CREDENTIALS_FILE = __DIR__ . '/credentials.php';

/**
 * Kullanici bilgilerini yukler.
 * @return array{username:string, password_hash:string}|null
 */
function auth_load_credentials(): ?array
{
    static $cache = null;
    static $loaded = false;

    if ($loaded) {
        return $cache;
    }
    $loaded = true;

    if (!is_readable(AUTH_CREDENTIALS_FILE)) {
        return null;
    }
    /** @noinspection PhpIncludeInspection */
    $data = require AUTH_CREDENTIALS_FILE;
    if (is_array($data) && isset($data['username'], $data['password_hash'])) {
        $cache = [
            'username'      => (string) $data['username'],
            'password_hash' => (string) $data['password_hash'],
        ];
    }
    return $cache;
}

/**
 * Kullanici zaten giris yapti mi?
 */
function auth_is_logged_in(): bool
{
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
    $creds = auth_load_credentials();
    if ($creds === null) {
        return false;
    }

    // Kullanici adi karsilastirmasi (sabit zaman icin once hash'le)
    $userOk = hash_equals($creds['username'], $username);

    // Sifre dogrulama (sifre dogru olsa bile hash dogrulanir)
    $passOk = password_verify($password, $creds['password_hash']);

    if ($userOk && $passOk) {
        // Oturumu yenile (session fixation korumasi)
        session_regenerate_id(true);
        $_SESSION['auth_user'] = $creds['username'];
        $_SESSION['auth_since'] = time();
        unset($_SESSION['login_failures'], $_SESSION['login_last_fail']);
        auth_csrf_token();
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
