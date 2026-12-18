<?php
/**
 * ============================================
 * BTC Trading Bot - PHP Dashboard Gateway
 * ============================================
 * Hostinger shared hosting'de Python runtime'in loopback'i izole
 * oldugu icin (bind OK ama connect refused) Python dashboard'a
 * reverse proxy calismiyor. Bu yuzden dashboard tamamen PHP ile
 * sunulur: bot state JSON dosyasini okur ve API olarak servis eder.
 *
 * Endpoint'ler:
 *   /                 -> HTML dashboard
 *   /static/app.js    -> frontend JS
 *   /api/status       -> bot durumu (frontend bunu kullanir)
 *   /api/health       -> saglik kontrolu
 *   /api/state        -> tam state
 *   /api/metrics      -> metrikler
 *   /api/audit        -> audit kayitlari
 *   /api/risk         -> risk durumu
 *   /api/positions    -> pozisyonlar
 *   /api/trades       -> islemler
 *   /api/logs         -> loglar
 *   /metrics          -> Prometheus metrik formati
 *   /api/control/*    -> POST pause/resume/stop/emergency
 * ============================================
 */

declare(strict_types=1);

// --- Performans: Output buffering (gzip + cache icin) ---
if (!ob_get_level()) {
    ob_start('ob_gzhandler');  // Otomatik gzip sikistirma
}

// --- Performans: Zaman damgasi ---
$req_start = microtime(true);

// --- Kimlik dogrulama ---
require __DIR__ . '/inc/auth.php';

// --- Yapilandirma ---
const STATE_FILE = __DIR__ . '/data/bot_state.json';
const CMD_FILE   = __DIR__ . '/data/bot_cmd.json';
// Frontend dosyalari public_html/assets/ altinda (web erisimi acik)
// Not: app/ dizini .htaccess ile 404'e yonlendirildigi icin statik
// dosyalar burada tutulur.
const WEB_DIR    = __DIR__ . '/assets';
const MAX_AGE    = 15; // saniye (stale state toleransi)

$path = (string) parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH);
$path = '/' . trim(rawurldecode($path), '/');
if ($path === '//') {
    $path = '/';
}
$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';

// --- Guvenlik: User-Agent kontrolu (bot/saldiri tespiti) ---
$suspicious_ua = false;
$ua = strtolower((string) ($_SERVER['HTTP_USER_AGENT'] ?? ''));
$blocked_uas = ['sqlmap', 'nikto', 'nmap', 'masscan', 'zgrab', 'censys',
                'semrush', 'ahrefsbot', 'mj12bot', 'dotbot'];
foreach ($blocked_uas as $bad) {
    if (strpos($ua, $bad) !== false) {
        $suspicious_ua = true;
        break;
    }
}
// Bos veya cok kisa User-Agent (bot olabilir)
if (strlen($ua) < 10 && !in_array($path, ['/api/health', '/api/csrf'], true)) {
    $suspicious_ua = true;
}
if ($suspicious_ua) {
    auth_log_event('suspicious_ua', ['ua' => substr($ua, 0, 100)]);
    http_response_code(403);
    exit('Forbidden');
}

// --- Guvenlik: SQL injection / XSS pattern tespiti ---
$suspicious_patterns = [
    'union select', 'union+select', 'or 1=1', 'or+1%3d1',
    '<script', 'javascript:', 'onerror=', 'onload=',
    '../', '..\\', '/etc/passwd', 'php://input',
    'eval(', 'exec(', 'system(',
];
$path_lower = strtolower($path);
foreach ($suspicious_patterns as $pattern) {
    if (strpos($path_lower, $pattern) !== false) {
        auth_log_event('suspicious_pattern', ['pattern' => $pattern, 'path' => $path]);
        http_response_code(400);
        exit('Bad Request');
    }
}

// --- Guvenlik: hassas dosyalari engelle ---
const BLOCKED_FILES = ['.env', '.git', 'credentials', 'secret', '.key', '.port', 'proxy.py'];
foreach (BLOCKED_FILES as $needle) {
    if (stripos($path, $needle) !== false) {
        http_response_code(404);
        exit('Not Found');
    }
}
const BLOCKED_DIRS = ['/app', '/bot', '/tools', '/deploy', '/docs', '/data',
                      '/logs', '/venv', '/monitoring', '/__pycache__', '/inc',
                      '/ratelimit'];
foreach (BLOCKED_DIRS as $dir) {
    if (strpos($path, $dir) === 0) {
        http_response_code(404);
        exit('Not Found');
    }
}

// --- Giris kontrolu ---
// API istekleri JSON 401 doner, sayfa istekleri login sayfasina gider
if (strpos($path, '/api/') === 0 || $path === '/metrics') {
    // Burst korumasi (3 saniyede max 10 istek - DDoS/bot korumasi)
    // Auth'dan ONCE calisir - botlar auth gecemeden engellenir
    if (auth_burst_check()) {
        http_response_code(429);
        header('Content-Type: application/json; charset=utf-8');
        header('Retry-After: 1');
        echo json_encode(['error' => 'Cok hizli istek - yavaslayin']);
        exit;
    }
    // Genel istek hiz sinirlama (IP bazli)
    if (auth_rate_check('api', AUTH_MAX_REQ, AUTH_REQ_WINDOW)) {
        http_response_code(429);
        header('Content-Type: application/json; charset=utf-8');
        header('Retry-After: 60');
        echo json_encode(['error' => 'Cok fazla istek - biraz bekleyin']);
        exit;
    }
    auth_require_api();
} else {
    // Sayfa istekleri icin de burst korumasi
    if (auth_burst_check()) {
        http_response_code(429);
        header('Retry-After: 1');
        exit('Too Many Requests');
    }
    auth_require_login();
}

// --- Yazma istekleri icin CSRF korumasi ---
$isWrite = ($method === 'POST' || $method === 'PUT' || $method === 'DELETE'
            || $method === 'PATCH');
if ($isWrite && strpos($path, '/api/') === 0) {
    // Agir islem limiti (POST/PUT/DELETE/PATCH)
    if (auth_heavy_check()) {
        http_response_code(429);
        header('Content-Type: application/json; charset=utf-8');
        header('Retry-After: 300');
        echo json_encode(['error' => 'Cok fazla yazma istegi - 5 dk bekleyin']);
        exit;
    }
    $token = $_SERVER['HTTP_X_CSRF_TOKEN'] ?? ($_POST['csrf'] ?? null);
    if (!auth_verify_csrf(is_string($token) ? $token : null)) {
        auth_log_event('csrf_fail', ['path' => $path, 'method' => $method]);
        http_response_code(403);
        header('Content-Type: application/json; charset=utf-8');
        echo json_encode(['error' => 'Guvenlik dogrulama basarisiz - sayfayi yenileyin']);
        exit;
    }
    // Basarili POST sonrasi CSRF token'i yenile (replay korumasi)
    auth_csrf_rotate();
}

/**
 * Bot state dosyasini oku (2 sn onbellek ile).
 * @return array
 */
function read_state(): array
{
    static $cache = null;
    static $cacheTime = 0;
    static $cacheMtime = 0;

    $now = time();
    $mtime = is_readable(STATE_FILE) ? @filemtime(STATE_FILE) : 0;

    // Onbellek gecerli VE dosya degismemis
    if ($cache !== null && ($now - $cacheTime) < 2 && $mtime === $cacheMtime) {
        return $cache;
    }

    $data = [];
    if (is_readable(STATE_FILE)) {
        $raw = @file_get_contents(STATE_FILE);
        if ($raw !== false && $raw !== '') {
            $decoded = json_decode($raw, true);
            if (is_array($decoded)) {
                $data = $decoded;
            }
        }
    }
    $cache = $data;
    $cacheTime = $now;
    $cacheMtime = $mtime;
    return $data;
}

/**
 * JSON dondur (cache + gzip destekli).
 */
function json_out($payload, int $status = 200): void
{
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store, no-cache, must-revalidate');
    header('X-Content-Type-Options: nosniff');
    header('X-Frame-Options: DENY');
    // JSON_PRETTY_PARTIAL_OUTPUT yerine sadece gerekli alanlar
    echo json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}

/**
 * State tazelik bilgisi.
 */
function state_meta(): array
{
    $state = read_state();
    $updated = $state['updated_at'] ?? null;
    $age = null;
    if ($updated) {
        try {
            $ts = new DateTime($updated);
            $age = time() - $ts->getTimestamp();
        } catch (Throwable $e) {
            $age = null;
        }
    }
    $mtime = is_readable(STATE_FILE) ? @filemtime(STATE_FILE) : false;

    return [
        'state'     => $state,
        'age'      => $age,
        'mtime'    => $mtime,
        'exists'   => is_readable(STATE_FILE),
        'file_age' => $mtime ? (time() - $mtime) : null,
    ];
}

// ============================================================
// API endpoint'leri
// ============================================================

// --- /api/health ---
if ($path === '/api/health') {
    $m = state_meta();
    $s = $m['state'];
    $running = !empty($s['running']);
    $fresh = $m['file_age'] !== null && $m['file_age'] <= MAX_AGE * 4;
    json_out([
        'status'     => $running ? 'healthy' : 'starting',
        'mode'       => $s['mode'] ?? 'unknown',
        'watch_mode' => $s['watch_mode'] ?? true,
        'price'      => $s['price'] ?? 0,
        'balance'    => $s['balance'] ?? 0,
        'profit'     => $s['profit'] ?? 0,
        'updated_at' => $s['updated_at'] ?? null,
        'uptime'     => $s['uptime'] ?? 0,
        'state_age'  => $m['age'],
        'fresh'      => $fresh,
        'server_time' => time(),
        'php_version' => PHP_VERSION,
        'memory_mb'   => round(memory_get_usage(true) / 1048576, 2),
        'req_time_ms' => round((microtime(true) - $req_start) * 1000, 2),
    ]);
}

// --- /api/binance/check (Binance API anahtari yetki teşhisi) ---
// Sadece GET. Anahtari LOGLAR/JSONA sIZDIRMAZ - sadece prefix ve sunucu IP'si.
if ($path === '/api/binance/check') {
    $out = [];
    $env_file = __DIR__ . '/.env';
    if (!is_file($env_file)) {
        json_out(['error' => '.env bulunamadi'], 500);
    }
    $raw = (string)@file_get_contents($env_file);

    $pick = function (string $key) use (&$raw): string {
        if (preg_match('/^' . preg_quote($key, '/') . '=(.*)$/m', $raw, $m)) {
            return trim(trim($m[1]), "\"' \t\r\n");
        }
        return '';
    };

    $api_key = $pick('BINANCE_API_KEY');
    $secret  = $pick('BINANCE_SECRET');
    $testnet = strtolower($pick('USE_TESTNET')) === 'true';

    $out['has_key']     = $api_key !== '';
    $out['has_secret']  = $secret !== '';
    $out['key_prefix']  = $api_key !== '' ? substr($api_key, 0, 8) : '';
    $out['key_len']     = strlen($api_key);
    $out['use_testnet'] = $testnet;

    // Sunucu dis IP'si (Binance IP whitelist icin gerekli)
    $out['server_ip'] = trim((string)@file_get_contents('https://api.ipify.org'));

    if ($api_key === '' || $secret === '') {
        json_out($out);
    }

    $base = $testnet ? 'https://demo-api.binance.com' : 'https://api.binance.com';

    // 1) apiRestrictions - IP whitelist + yetki raporu
    $ch = curl_init($base . '/sapi/v1/account/apiRestrictions');
    curl_setopt_array($ch, [
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_TIMEOUT        => 15,
        CURLOPT_HTTPHEADER     => ['X-MBX-APIKEY: ' . $api_key],
    ]);
    $resp = curl_exec($ch);
    $code = (int)curl_getinfo($ch, CURLINFO_HTTP_CODE);
    curl_close($ch);
    $out['restrictions_http'] = $code;
    $decoded = json_decode((string)$resp, true);
    if (is_array($decoded)) {
        $out['restrictions'] = $decoded;
    } else {
        $out['restrictions_raw'] = substr((string)$resp, 0, 400);
    }

    // 2) Sunucu IP'si Binance'in gördugu IP ile ayni mi? (spot test order)
    // NOT: PERCENT_PRICE_BY_SIDE filtresi fiyatin piyasadan %5-15 uzerinde
    // olmamasi icin gercek piyasa fiyatini kullanmaliyiz.
    // ONEMLI: file_get_contents JSON dondurunce
    //   {"symbol":"BTCUSDT","price":"44000.00"}
    // (float) cast'i HER ZAMAN 0 verir (string'den once sayiya cikarilmaz).
    // Bu yuzden 40000 fallback'i hep kullaniliyordu ve order/test
    // yanlis sekilde "Filter failure: NOTIONAL" donuyordu.
    $px = 0.0;
    $px_raw = @file_get_contents(
        'https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT');
    if ($px_raw !== false && $px_raw !== '') {
        $px_json = json_decode((string)$px_raw, true);
        if (is_array($px_json) && isset($px_json['price'])) {
            $px = (float)$px_json['price'];
        } else {
            $px = (float)trim((string)$px_raw);
        }
    }
    if ($px <= 0) {
        // curl ile dene
        $ch_px = curl_init('https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT');
        curl_setopt_array($ch_px, [
            CURLOPT_RETURNTRANSFER => true,
            CURLOPT_TIMEOUT        => 10,
        ]);
        $px_raw2 = curl_exec($ch_px);
        curl_close($ch_px);
        if ($px_raw2 !== false) {
            $px_json2 = json_decode((string)$px_raw2, true);
            if (is_array($px_json2) && isset($px_json2['price'])) {
                $px = (float)$px_json2['price'];
            }
        }
    }
    if ($px <= 0) { $px = 0.0; }
    $out['market_price'] = $px;
    $out['market_price_source'] = ($px > 0) ? 'live' : 'unavailable';
    $ts  = (int)round(microtime(true) * 1000);
    if ($px > 0) {
        $test_price = number_format(round($px, 2), 2, '.', '');
        $q2  = "symbol=BTCUSDT&side=BUY&type=LIMIT&timeInForce=GTC&quantity=0.00012&price=$test_price&recvWindow=5000&timestamp=$ts";
        $sig = hash_hmac('sha256', $q2, $secret);
        $ch2 = curl_init($base . '/api/v3/order/test');
        curl_setopt_array($ch2, [
            CURLOPT_RETURNTRANSFER => true,
            CURLOPT_POST           => true,
            CURLOPT_TIMEOUT        => 15,
            CURLOPT_POSTFIELDS     => $q2 . '&signature=' . $sig,
            CURLOPT_HTTPHEADER     => ['X-MBX-APIKEY: ' . $api_key],
        ]);
        $resp2 = curl_exec($ch2);
        $code2 = (int)curl_getinfo($ch2, CURLINFO_HTTP_CODE);
        curl_close($ch2);
        $out['order_test_http'] = $code2;
        $decoded2 = json_decode((string)$resp2, true);
        $out['order_test'] = is_array($decoded2) ? $decoded2 : substr((string)$resp2, 0, 400);
    } else {
        // Fiyat alinamadi - order/test anlamli olmaz (yanlis fiyat ile
        // PERCENT_PRICE_BY_SIDE filtresine takilir ve hatali sonuc verir).
        $out['order_test_http'] = 0;
        $out['order_test'] = 'market price alinamadi - test atlandi';
    }

    // 3) Imzali hesap sorgusu - fetch_balance'in yaptigi istek
    $ts3 = (int)round(microtime(true) * 1000);
    $q3  = "recvWindow=5000&timestamp=$ts3";
    $sig3 = hash_hmac('sha256', $q3, $secret);
    $ch3 = curl_init($base . '/api/v3/account?' . $q3 . '&signature=' . $sig3);
    curl_setopt_array($ch3, [
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_TIMEOUT        => 15,
        CURLOPT_HTTPHEADER     => ['X-MBX-APIKEY: ' . $api_key],
    ]);
    $resp3 = curl_exec($ch3);
    $code3 = (int)curl_getinfo($ch3, CURLINFO_HTTP_CODE);
    curl_close($ch3);
    $out['account_http'] = $code3;
    $d3 = json_decode((string)$resp3, true);
    if (is_array($d3) && isset($d3['balances'])) {
        $out['account_ok'] = true;
        $out['account_usdt'] = '0';
        $out['account_btc'] = '0';
        foreach ($d3['balances'] as $b) {
            if (($b['asset'] ?? '') === 'USDT') { $out['account_usdt'] = $b['free']; }
            if (($b['asset'] ?? '') === 'BTC')  { $out['account_btc']  = $b['free']; }
        }
    } else {
        $out['account_ok'] = false;
        $out['account_err'] = is_array($d3) ? $d3 : substr((string)$resp3, 0, 400);
    }

    // 4) Sunucu dis IP'si (Binance API ile dogrula)
    $out['binance_sees_ip'] = trim((string)@file_get_contents('https://api.binance.com/sapi/v1/ping'));

    // 5) Ayni anahtarla Binance TR'yi dene - anahtar TR'ye ait olabilir
    $ts5 = (int)round(microtime(true) * 1000);
    $q5  = "recvWindow=5000&timestamp=$ts5";
    $sig5 = hash_hmac('sha256', $q5, $secret);
    $ch5 = curl_init('https://api.binance.tr/api/v3/account?' . $q5 . '&signature=' . $sig5);
    curl_setopt_array($ch5, [
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_TIMEOUT        => 15,
        CURLOPT_HTTPHEADER     => ['X-MBX-APIKEY: ' . $api_key],
    ]);
    $resp5 = curl_exec($ch5);
    $code5 = (int)curl_getinfo($ch5, CURLINFO_HTTP_CODE);
    curl_close($ch5);
    $out['tr_account_http'] = $code5;
    $d5 = json_decode((string)$resp5, true);
    if (is_array($d5) && isset($d5['balances'])) {
        $out['tr_account_ok'] = true;
        $out['tr_usdt'] = '0';
        foreach ($d5['balances'] as $b) {
            if (($b['asset'] ?? '') === 'USDT') { $out['tr_usdt'] = $b['free']; }
        }
    } else {
        $out['tr_account_ok'] = false;
        $out['tr_account_err'] = is_array($d5) ? $d5 : substr((string)$resp5, 0, 300);
    }

    // 6) Binance TR ile emir testi
    $ts6 = (int)round(microtime(true) * 1000);
    $q6  = "symbol=BTCUSDT&side=BUY&type=LIMIT&timeInForce=GTC&quantity=0.00001&price=100&recvWindow=5000&timestamp=$ts6";
    $sig6 = hash_hmac('sha256', $q6, $secret);
    $ch6 = curl_init('https://api.binance.tr/api/v3/order/test');
    curl_setopt_array($ch6, [
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_POST           => true,
        CURLOPT_TIMEOUT        => 15,
        CURLOPT_POSTFIELDS     => $q6 . '&signature=' . $sig6,
        CURLOPT_HTTPHEADER     => ['X-MBX-APIKEY: ' . $api_key],
    ]);
    $resp6 = curl_exec($ch6);
    $code6 = (int)curl_getinfo($ch6, CURLINFO_HTTP_CODE);
    curl_close($ch6);
    $out['tr_order_test_http'] = $code6;
    $d6 = json_decode((string)$resp6, true);
    $out['tr_order_test'] = is_array($d6) ? $d6 : substr((string)$resp6, 0, 300);

    json_out($out);
}

// --- /api/diagnostics (bot saglik teşhisi) ---
if ($path === '/api/diagnostics') {
    $out = [];

    // Bot PID dosyasi
    $pid_file = __DIR__ . '/logs/bot.pid';
    $out['pid_file_exists'] = is_file($pid_file);
    if (is_file($pid_file)) {
        $out['pid'] = trim((string)@file_get_contents($pid_file));
    }

    // Restart sentinel
    $restart_file = dirname(CMD_FILE) . '/.restart';
    $out['restart_sentinel'] = is_file($restart_file);
    if (is_file($restart_file)) {
        $out['restart_mtime'] = @filemtime($restart_file);
        $out['restart_age'] = time() - (int)@filemtime($restart_file);
    }

    // start.log son satirlari
    $start_log = __DIR__ . '/logs/start.log';
    $out['start_log_exists'] = is_file($start_log);
    if (is_file($start_log)) {
        $lines = @file($start_log);
        $out['start_log_tail'] = array_slice($lines, -40);
    }

    // Bot PID canli mi? (/proc kontrolu)
    if (is_file($pid_file)) {
        $pid = (int)trim((string)@file_get_contents($pid_file));
        $out['pid_alive'] = $pid > 0 && is_dir('/proc/' . $pid);
        $out['pid_start_time'] = @filemtime($pid_file);
    }

    // Heartbeat dosyasi (bot ayakta mi?)
    $hb_file = dirname(CMD_FILE) . '/.heartbeat';
    $out['heartbeat_exists'] = is_file($hb_file);
    if (is_file($hb_file)) {
        $out['heartbeat_age'] = time() - (int)@filemtime($hb_file);
        $out['heartbeat_content'] = trim((string)@file_get_contents($hb_file));
    }

    // start.sh kontrolu (LF satir sonu + icerik)
    $sh_file = __DIR__ . '/deploy/start.sh';
    $out['start_sh_exists'] = is_file($sh_file);
    if (is_file($sh_file)) {
        $sh_raw = @file_get_contents($sh_file);
        $out['start_sh_crlf'] = substr_count($sh_raw, "\r\n");
        $out['start_sh_has_heartbeat'] = (strpos($sh_raw, 'HEARTBEAT_FILE') !== false);
        $out['start_sh_mtime'] = @filemtime($sh_file);
        $out['start_sh_size'] = strlen($sh_raw);
        // Bash terafinda hata olur mu? (ilk 3 satir)
        $out['start_sh_head'] = array_slice(@file($sh_file), 0, 3);
    }

    // Bot death log (SIGTERM/SIGKILL kaydi)
    $death_log = __DIR__ . '/logs/bot_death.log';
    $out['death_log_exists'] = is_file($death_log);
    if (is_file($death_log)) {
        $lines = @file($death_log);
        $out['death_log_tail'] = array_slice($lines, -20);
    }

    // tmp death log
    $tmp_death = '/tmp/bot_death.log';
    if (is_readable($tmp_death)) {
        $lines = @file($tmp_death);
        $out['tmp_death_log_tail'] = array_slice($lines, -20);
    }

    // Bot log son satirlari (live_output.txt)
    $live_log = __DIR__ . '/logs/live_output.txt';
    $out['live_log_exists'] = is_file($live_log);
    if (is_file($live_log)) {
        $lines = @file($live_log);
        $out['live_log_tail'] = array_slice($lines, -30);
    }

    // .env kontrolu (sadece izin verilen anahtarlar)
    $env_file = __DIR__ . '/.env';
    if (is_file($env_file)) {
        $raw = file_get_contents($env_file);
        $cfg = [];
        foreach (['WATCH_MODE', 'MAX_POSITION_BTC', 'MAX_GRID_POSITIONS',
                  'DAILY_LOSS_LIMIT_USDT', 'MAX_DAILY_TRADES',
                  'TAKE_PROFIT_PERCENT', 'STOP_LOSS_PERCENT',
                  'MAX_DRAWDOWN_PERCENT', 'ORDER_AMOUNT_USDT',
                  'USE_BINANCE_TR', 'USE_TESTNET', 'SYMBOL'] as $k) {
            if (preg_match('/^' . preg_quote($k, '/') . '=(.*)$/m', $raw, $m)) {
                $cfg[$k] = trim($m[1]);
            }
        }
        $out['env'] = $cfg;
        $out['env_mtime'] = @filemtime($env_file);
    }

    json_out($out);
}

// --- /api/security (guvenlik monitoring) ---
if ($path === '/api/security') {
    // Son 24 saatteki guvenlik olaylari
    $events = [];
    $log_file = __DIR__ . '/data/audit/security.log';
    if (is_readable($log_file)) {
        $lines = array_slice(file($log_file), -100);
        $cutoff = time() - 86400;
        foreach (array_reverse($lines) as $line) {
            $e = @json_decode(trim($line), true);
            if ($e && ($e['ts'] ?? 0) >= $cutoff) {
                $events[] = $e;
            }
        }
    }
    // Olay sayilari
    $counts = [];
    foreach ($events as $e) {
        $type = $e['type'] ?? 'unknown';
        $counts[$type] = ($counts[$type] ?? 0) + 1;
    }
    json_out([
        'events_24h' => count($events),
        'by_type' => $counts,
        'recent' => array_slice($events, 0, 20),
        'rate_limit_dir' => is_dir(__DIR__ . '/data/ratelimit'),
        'audit_dir' => is_dir(__DIR__ . '/data/audit'),
    ]);
}

// --- /api/csrf (POST korumasi icin token) ---
if ($path === '/api/csrf') {
    json_out(['token' => auth_csrf_token()]);
}

// --- /api/status (frontend'in kullandigi endpoint) ---
if ($path === '/api/status') {
    $m = state_meta();
    $s = $m['state'];
    $defaults = [
        'mode' => 'DEMO', 'running' => false, 'paused' => false,
        'watch_mode' => true, 'price' => 0, 'balance' => 0,
        'initial_balance' => 10000, 'profit' => 0, 'profit_pct' => 0,
        'signal' => '', 'position' => null,
        'grid' => ['lower' => 0, 'upper' => 0, 'levels' => []],
        'trades' => [], 'logs' => [], 'price_history' => [], 'risk' => [],
        'metrics' => [], 'updated_at' => null,
    ];
    $out = array_merge($defaults, $s);
    $out['server_time'] = time();
    $out['state_age'] = $m['age'];

    // --- Risk ayarlari (.env'den) - dashboard formunu doldurmak icin ---
    $env_file = __DIR__ . '/.env';
    if (is_file($env_file)) {
        $env_raw = file_get_contents($env_file);
        $risk_cfg = [];
        foreach ([
            'WATCH_MODE', 'ORDER_AMOUNT_USDT', 'MAX_POSITION_BTC',
            'MAX_POSITION_USDT',
            'DAILY_LOSS_LIMIT_USDT', 'MAX_DAILY_TRADES', 'MAX_CONSECUTIVE_LOSSES',
            'MAX_GRID_POSITIONS', 'TAKE_PROFIT_PERCENT', 'STOP_LOSS_PERCENT',
            'MAX_DRAWDOWN_PERCENT', 'TRAILING_ENABLED', 'KELLY_ENABLED',
            'FUTURES_ENABLED', 'LEVERAGE', 'MARGIN_MODE', 'MIN_CONFIDENCE',
            'GRID_LEVELS', 'GRID_PERCENT_RANGE', 'GRID_MIN_PROFIT_PCT',
            'EXCHANGE_FEE_RATE',
        ] as $k) {
            if (preg_match('/^' . preg_quote($k, '/') . '=(.*)$/m', $env_raw, $mch)) {
                $v = trim($mch[1]);
                if ($v === 'true') {
                    $v = true;
                } elseif ($v === 'false') {
                    $v = false;
                } elseif (is_numeric($v)) {
                    $v = (strpos($v, '.') !== false) ? (float)$v : (int)$v;
                }
                $risk_cfg[$k] = $v;
            }
        }
        $out['risk_config'] = $risk_cfg;
    }

    json_out($out);
}

// --- /api/state ---
if ($path === '/api/state') {
    json_out(read_state());
}

// --- /api/metrics ---
if ($path === '/api/metrics') {
    $s = read_state();
    json_out($s['metrics'] ?? []);
}

// --- /api/audit ---
if ($path === '/api/audit') {
    $s = read_state();
    json_out($s['audit'] ?? []);
}

// --- /api/risk ---
if ($path === '/api/risk') {
    $s = read_state();
    json_out($s['risk'] ?? []);
}

// --- /api/positions ---
if ($path === '/api/positions') {
    $s = read_state();
    json_out($s['positions'] ?? []);
}

// --- /api/bot/restart (POST) - botu yeniden baslat ---
if ($path === '/api/bot/restart') {
    if ($method !== 'POST') {
        json_out(['error' => 'POST gerekli'], 405);
    }
    $dir = dirname(CMD_FILE);
    if (!is_dir($dir)) {
        @mkdir($dir, 0775, true);
    }
    @file_put_contents($dir . '/.restart', (string) time(), LOCK_EX);
    json_out([
        'ok' => true,
        'restart_requested' => true,
        'note' => 'Cron job bir sonraki kontrolunde botu yeniden baslatacak (max 3 dk)'
    ]);
}

// --- /api/trades ---
if ($path === '/api/trades') {
    $s = read_state();
    json_out($s['trades'] ?? []);
}

// --- /api/logs ---
if ($path === '/api/logs') {
    $s = read_state();
    json_out($s['logs'] ?? []);
}

// --- /metrics (Prometheus) ---
if ($path === '/metrics') {
    $s = read_state();
    $num = function ($key, $default = 0) {
        $v = $s[$key] ?? $default;
        return is_numeric($v) ? (float) $v : (float) $default;
    };
    $lines = [];
    $lines[] = '# HELP bot_price_usdt Current BTC price in USDT';
    $lines[] = '# TYPE bot_price_usdt gauge';
    $lines[] = 'bot_price_usdt ' . $num('price');
    $lines[] = '# HELP bot_balance_usdt Account balance in USDT';
    $lines[] = '# TYPE bot_balance_usdt gauge';
    $lines[] = 'bot_balance_usdt ' . $num('balance');
    $lines[] = '# HELP bot_profit_usdt Total profit in USDT';
    $lines[] = '# TYPE bot_profit_usdt gauge';
    $lines[] = 'bot_profit_usdt ' . $num('profit');
    $lines[] = '# HELP bot_running Bot running status';
    $lines[] = '# TYPE bot_running gauge';
    $lines[] = 'bot_running ' . (!empty($s['running']) ? 1 : 0);
    $lines[] = '# HELP bot_watch_mode Watch mode active';
    $lines[] = '# TYPE bot_watch_mode gauge';
    $lines[] = 'bot_watch_mode ' . (!empty($s['watch_mode']) ? 1 : 0);
    $metrics = $s['metrics'] ?? [];
    if (is_array($metrics)) {
        foreach ($metrics as $k => $v) {
            if (is_numeric($v)) {
                $lines[] = 'bot_' . $k . ' ' . $v;
            }
        }
    }
    http_response_code(200);
    header('Content-Type: text/plain; charset=utf-8');
    echo implode("\n", $lines) . "\n";
    exit;
}

// --- /api/control/<action> (POST) ---
if (strpos($path, '/api/control/') === 0) {
    if ($method !== 'POST') {
        json_out(['error' => 'POST gerekli'], 405);
    }
    $action = substr($path, strlen('/api/control/'));
    $allowed = ['pause', 'resume', 'stop', 'start', 'emergency'];
    if (!in_array($action, $allowed, true)) {
        json_out(['error' => 'gecersiz komut'], 400);
    }
    $dir = dirname(CMD_FILE);
    if (!is_dir($dir)) {
        @mkdir($dir, 0775, true);
    }
    $payload = json_encode(['action' => $action, 'ts' => time()]);
    if (@file_put_contents(CMD_FILE, $payload, LOCK_EX) === false) {
        json_out(['error' => 'komut dosyasi yazilamadi'], 500);
    }
    json_out(['status' => $action, 'ok' => true]);
}

// --- /api/restart (POST) - botu yeniden baslat ---
if ($path === '/api/restart') {
    if ($method !== 'POST') {
        json_out(['error' => 'POST gerekli'], 405);
    }
    $dir = dirname(CMD_FILE);
    if (!is_dir($dir)) {
        @mkdir($dir, 0775, true);
    }
    // start.sh bu sentinel dosyasini gorunce botu yeniden baslatir
    if (@file_put_contents($dir . '/.restart', (string) time(), LOCK_EX) === false) {
        json_out(['error' => 'restart istegi yazilamadi'], 500);
    }
    json_out(['status' => 'restart', 'ok' => true]);
}

// --- /api/futures/state (GET) - futures canli durum ---
if ($path === '/api/futures/state') {
    $state = read_state();
    $futures = isset($state['futures']) ? $state['futures'] : [];
    json_out([
        'enabled' => !empty($futures['enabled']),
        'leverage' => isset($futures['leverage']) ? (int)$futures['leverage'] : 1,
        'margin_mode' => isset($futures['margin_mode']) ? $futures['margin_mode'] : 'cross',
        'funding' => isset($futures['funding']) ? $futures['funding'] : null,
        'open_interest' => isset($futures['open_interest']) ? $futures['open_interest'] : null,
        'positions' => isset($futures['positions']) ? $futures['positions'] : [],
        'liquidation' => isset($futures['liquidation']) ? $futures['liquidation'] : null,
        'balance' => isset($futures['balance']) ? $futures['balance'] : null,
        'funding_bias' => isset($futures['funding_bias']) ? (float)$futures['funding_bias'] : 0,
        'updated_at' => isset($futures['updated_at']) ? $futures['updated_at'] : null
    ]);
}

// --- /api/risk/config (POST) - risk ayarlarini degistir (whitelist) ---
if ($path === '/api/risk/config') {
    if ($method !== 'POST') {
        json_out(['error' => 'POST gerekli'], 405);
    }
    $body = json_decode(file_get_contents('php://input'), true);
    if (!is_array($body)) {
        json_out(['error' => 'JSON body gerekli'], 400);
    }

    // Sadece izin verilen risk anahtarlari
    $allowed = [
        'WATCH_MODE'                  => 'bool',
        'ORDER_AMOUNT_USDT'           => 'float',
        'MAX_POSITION_BTC'            => 'float',
        'MAX_POSITION_USDT'           => 'float',
        'DAILY_LOSS_LIMIT_USDT'       => 'float',
        'MAX_DAILY_TRADES'            => 'int',
        'MAX_CONSECUTIVE_LOSSES'      => 'int',
        'MAX_GRID_POSITIONS'          => 'int',
        'TAKE_PROFIT_PERCENT'         => 'float',
        'STOP_LOSS_PERCENT'           => 'float',
        'MAX_DRAWDOWN_PERCENT'        => 'float',
        'TRAILING_ENABLED'            => 'bool',
        'TRAILING_STOP_PERCENT'       => 'float',
        'KELLY_ENABLED'               => 'bool',
        'FUTURES_ENABLED'             => 'bool',
        'LEVERAGE'                    => 'int',
        'MARGIN_MODE'                 => 'enum:cros,isolated',
        'MIN_CONFIDENCE'              => 'float',
        'GRID_LEVELS'                 => 'int',
        'GRID_PERCENT_RANGE'          => 'float',
        'GRID_MIN_PROFIT_PCT'         => 'float',
        'EXCHANGE_FEE_RATE'           => 'float',
    ];

    $env_file = __DIR__ . '/.env';
    if (!is_file($env_file)) {
        json_out(['error' => '.env bulunamadi'], 500);
    }
    $env_content = file_get_contents($env_file);
    $updated = [];

    foreach ($body as $key => $value) {
        $key = strtoupper((string)$key);
        if (!isset($allowed[$key])) {
            continue; // bilinmeyen anahtar yok sayilir
        }
        $rule = $allowed[$key];

        if ($rule === 'bool') {
            if (!in_array($value, [true, false, 'true', 'false', 1, 0, '1', '0'], true)) {
                json_out(['error' => $key . ' boolean olmali'], 400);
            }
            $new_val = in_array($value, [true, 'true', 1, '1'], true) ? 'true' : 'false';
        } elseif ($rule === 'float') {
            if (!is_numeric($value)) {
                json_out(['error' => $key . ' sayi olmali'], 400);
            }
            $new_val = (string)(float)$value;
        } elseif ($rule === 'int') {
            if (!is_numeric($value)) {
                json_out(['error' => $key . ' sayi olmali'], 400);
            }
            $new_val = (string)(int)$value;
        } else { // enum
            $new_val = (string)$value;
            if (!in_array($new_val, ['cross', 'isolated'], true)) {
                json_out(['error' => $key . ' cross veya isolated olmali'], 400);
            }
        }

        // Guvenlik sinirlari
        if ($key === 'ORDER_AMOUNT_USDT' && $new_val < 1) {
            json_out(['error' => 'ORDER_AMOUNT_USDT en az 1 olmali'], 400);
        }
        if ($key === 'LEVERAGE' && ($new_val < 1 || $new_val > 5)) {
            json_out(['error' => 'LEVERAGE 1-5 araliginda olmali'], 400);
        }
        if ($key === 'MAX_POSITION_BTC' && $new_val > 0.01) {
            json_out(['error' => 'MAX_POSITION_BTC en fazla 0.01 olmali'], 400);
        }
        if ($key === 'MAX_POSITION_USDT' && $new_val < 0) {
            json_out(['error' => 'MAX_POSITION_USDT 0 veya pozitif olmali'], 400);
        }
        if ($key === 'MAX_DAILY_TRADES' && ($new_val < 1 || $new_val > 50)) {
            json_out(['error' => 'MAX_DAILY_TRADES 1-50 araliginda olmali'], 400);
        }
        if ($key === 'MIN_CONFIDENCE' && ($new_val < 0 || $new_val > 100)) {
            json_out(['error' => 'MIN_CONFIDENCE 0-100 araliginda olmali'], 400);
        }
        if ($key === 'MAX_CONSECUTIVE_LOSSES' && ($new_val < 1 || $new_val > 20)) {
            json_out(['error' => 'MAX_CONSECUTIVE_LOSSES 1-20 araliginda olmali'], 400);
        }
        if ($key === 'GRID_LEVELS' && ($new_val < 3 || $new_val > 20)) {
            json_out(['error' => 'GRID_LEVELS 3-20 araliginda olmali'], 400);
        }
        if ($key === 'GRID_PERCENT_RANGE' && ($new_val < 0.3 || $new_val > 20)) {
            json_out(['error' => 'GRID_PERCENT_RANGE 0.3-20 araliginda olmali'], 400);
        }
        if ($key === 'GRID_MIN_PROFIT_PCT' && ($new_val < 0 || $new_val > 5)) {
            json_out(['error' => 'GRID_MIN_PROFIT_PCT 0-5 araliginda olmali'], 400);
        }
        if ($key === 'EXCHANGE_FEE_RATE' && ($new_val < 0 || $new_val > 0.01)) {
            json_out(['error' => 'EXCHANGE_FEE_RATE 0-0.01 araliginda olmali'], 400);
        }

        // Degeri .env icinde guncelle (yoksa ekle)
        if (preg_match('/^' . preg_quote($key, '/') . '=.*$/m', $env_content)) {
            $env_content = preg_replace(
                '/^' . preg_quote($key, '/') . '=.*$/m',
                $key . '=' . $new_val,
                $env_content
            );
        } else {
            $env_content .= "\n" . $key . '=' . $new_val . "\n";
        }
        $updated[$key] = $new_val;
    }

    if (empty($updated)) {
        json_out(['error' => 'gecerli ayar gonderilmedi'], 400);
    }

    if (@file_put_contents($env_file, $env_content, LOCK_EX) === false) {
        json_out(['error' => '.env yazilamadi'], 500);
    }

    // Botu yeniden baslat (yeni ayarlar aktif olsun)
    $dir = dirname(CMD_FILE);
    if (!is_dir($dir)) {
        @mkdir($dir, 0775, true);
    }
    @file_put_contents($dir . '/.restart', (string) time(), LOCK_EX);

    json_out([
        'ok' => true,
        'updated' => $updated,
        'restart_required' => true,
    ]);
}

// --- /api/futures/config (POST) - futures ayarlarini degistir ---
if ($path === '/api/futures/config') {
    if ($method !== 'POST') {
        json_out(['error' => 'POST gerekli'], 405);
    }
    $body = json_decode(file_get_contents('php://input'), true);
    if (!is_array($body)) {
        json_out(['error' => 'JSON body gerekli'], 400);
    }

    $enabled = isset($body['enabled']) ? (bool)$body['enabled'] : null;
    $leverage = isset($body['leverage']) ? (int)$body['leverage'] : null;
    $margin_mode = isset($body['margin_mode']) ? (string)$body['margin_mode'] : null;

    // Dogrulama
    if ($leverage !== null && ($leverage < 1 || $leverage > 5)) {
        json_out(['error' => 'kaldirac 1-5 araliginda olmali'], 400);
    }
    if ($margin_mode !== null && !in_array($margin_mode, ['cross', 'isolated'], true)) {
        json_out(['error' => 'margin_mode cross veya isolated olmali'], 400);
    }

    // .env dosyasini guncelle
    $env_file = __DIR__ . '/.env';
    if (!is_file($env_file)) {
        json_out(['error' => '.env bulunamadi'], 500);
    }
    $env_content = file_get_contents($env_file);

    if ($enabled !== null) {
        $env_content = preg_replace(
            '/^FUTURES_ENABLED=.*$/m',
            'FUTURES_ENABLED=' . ($enabled ? 'true' : 'false'),
            $env_content
        );
    }
    if ($leverage !== null) {
        $env_content = preg_replace(
            '/^LEVERAGE=.*$/m',
            'LEVERAGE=' . $leverage,
            $env_content
        );
    }
    if ($margin_mode !== null) {
        $env_content = preg_replace(
            '/^MARGIN_MODE=.*$/m',
            'MARGIN_MODE=' . $margin_mode,
            $env_content
        );
    }

    if (@file_put_contents($env_file, $env_content, LOCK_EX) === false) {
        json_out(['error' => '.env yazilamadi'], 500);
    }

    // Bot komut dosyasina restart sinyali yaz (yeni ayarlar aktif olsun)
    $dir = dirname(CMD_FILE);
    if (!is_dir($dir)) {
        @mkdir($dir, 0775, true);
    }
    @file_put_contents($dir . '/.restart', (string) time(), LOCK_EX);

    json_out([
        'ok' => true,
        'enabled' => $enabled,
        'leverage' => $leverage,
        'margin_mode' => $margin_mode,
        'restart_required' => true,
        'message' => 'Ayarlar guncellendi. Bot yeniden baslatilacak.'
    ]);
}

// ============================================================
// Static dosyalar
// ============================================================

// --- /assets/* (statik dosyalar) ---
// Apache /assets/ dizinini dogrudan servis eder; burada yalnizca
// /static/... eski yollar icin geriye donuk uyumluluk var.
if (strpos($path, '/assets/') === 0) {
    $rel = substr($path, strlen('/assets/'));

    // === Guclendirilmis path traversal korumasi ===
    // 1. Bos yol kontrolu
    if ($rel === '' || $rel === '/' || $rel === '.') {
        http_response_code(404);
        exit('Not Found');
    }
    // 2. .. kontrolu (herhangi bir pozisyonda)
    if (strpos($rel, '..') !== false) {
        auth_log_event('path_traversal', ['path' => $path]);
        http_response_code(404);
        exit('Not Found');
    }
    // 3. Backslash ve null byte kontrolu
    if (strpos($rel, '\\') !== false || strpos($rel, "\0") !== false) {
        auth_log_event('path_traversal', ['path' => $path, 'reason' => 'backslash_or_null']);
        http_response_code(404);
        exit('Not Found');
    }
    // 4. Sembolik link kontrolu (symlink attack)
    $file = WEB_DIR . '/' . $rel;
    $real = realpath($file);
    $base = realpath(WEB_DIR);
    if ($real === false || $base === false || strpos($real, $base) !== 0) {
        http_response_code(404);
        exit('Not Found');
    }
    // 5. Dosya varlik ve okunabilirlik
    if (!is_file($real) || !is_readable($real)) {
        http_response_code(404);
        exit('Not Found');
    }

    $ext = strtolower(pathinfo($real, PATHINFO_EXTENSION));
    $types = [
        'js'    => 'application/javascript; charset=utf-8',
        'css'   => 'text/css; charset=utf-8',
        'svg'   => 'image/svg+xml; charset=utf-8',
        'mp4'   => 'video/mp4',
        'webm'  => 'video/webm',
        'ogv'   => 'video/ogg',
        'jpg'   => 'image/jpeg',
        'jpeg'  => 'image/jpeg',
        'png'   => 'image/png',
        'webp'  => 'image/webp',
        'ico'   => 'image/x-icon',
        'woff'  => 'font/woff',
        'woff2' => 'font/woff2',
    ];
    if (!isset($types[$ext])) {
        http_response_code(404);
        exit('Not Found');
    }

    // === Performans: Cache headers ===
    // JS/CSS: her deploy'da degisebilir -> kisa cache
    // Medya: buyuk dosyalar -> uzun cache
    $cacheTime = in_array($ext, ['js', 'css'], true) ? 300 : 604800; // 5dk vs 7gun

    header('Content-Type: ' . $types[$ext]);
    header('Content-Length: ' . filesize($real));
    header('Accept-Ranges: bytes');
    header('Cache-Control: public, max-age=' . $cacheTime);
    header('X-Content-Type-Options: nosniff');
    // ETag ile conditional request (304 Not Modified)
    $etag = '"' . md5_file($real) . '"';
    header('ETag: ' . $etag);
    $ifNoneMatch = $_SERVER['HTTP_IF_NONE_MATCH'] ?? '';
    if ($ifNoneMatch === $etag) {
        http_response_code(304);
        exit;
    }
    readfile($real);
    exit;
}

// --- /static/app.js (eski yol - geriye donuk uyumluluk) ---
if ($path === '/static/app.js') {
    $file = WEB_DIR . '/app.js';
    if (is_readable($file)) {
        header('Content-Type: application/javascript; charset=utf-8');
        header('Cache-Control: no-cache');
        readfile($file);
        exit;
    }
    http_response_code(404);
    header('Content-Type: application/javascript; charset=utf-8');
    echo '/* app.js bulunamadi */';
    exit;
}

// --- /static/chart.umd.min.js (yerel Chart.js) ---
if ($path === '/static/chart.umd.min.js') {
    $file = WEB_DIR . '/chart.umd.min.js';
    if (is_readable($file)) {
        header('Content-Type: application/javascript; charset=utf-8');
        header('Cache-Control: public, max-age=604800');
        readfile($file);
        exit;
    }
    http_response_code(404);
    exit;
}

// --- /static/conqueror.svg (poster / fallback) ---
if ($path === '/static/conqueror.svg') {
    $file = WEB_DIR . '/conqueror.svg';
    if (is_readable($file)) {
        header('Content-Type: image/svg+xml; charset=utf-8');
        header('Cache-Control: public, max-age=604800');
        readfile($file);
        exit;
    }
    http_response_code(404);
    exit;
}

// --- /static/media/* (video vb) ---
if (strpos($path, '/static/media/') === 0) {
    $rel = substr($path, strlen('/static/media/'));
    // Path traversal engeli
    if ($rel === '' || strpos($rel, '..') !== false || strpos($rel, '/') !== false) {
        http_response_code(404);
        exit('Not Found');
    }
    $file = WEB_DIR . '/media/' . $rel;
    if (!is_readable($file)) {
        http_response_code(404);
        exit('Not Found');
    }
    $ext = strtolower(pathinfo($file, PATHINFO_EXTENSION));
    $types = [
        'mp4'  => 'video/mp4',
        'webm' => 'video/webm',
        'ogv'  => 'video/ogg',
        'jpg'  => 'image/jpeg',
        'jpeg' => 'image/jpeg',
        'png'  => 'image/png',
        'webp' => 'image/webp',
    ];
    if (!isset($types[$ext])) {
        http_response_code(404);
        exit('Not Found');
    }
    header('Content-Type: ' . $types[$ext]);
    header('Content-Length: ' . filesize($file));
    header('Accept-Ranges: bytes');
    header('Cache-Control: public, max-age=604800');
    readfile($file);
    exit;
}

// --- / (HTML dashboard) ---
if ($path === '/' || $path === '/index.html') {
    $file = WEB_DIR . '/index.html';
    if (is_readable($file)) {
        header('Content-Type: text/html; charset=utf-8');
        header('Cache-Control: no-cache');
        readfile($file);
        exit;
    }
    http_response_code(503);
    header('Content-Type: text/html; charset=utf-8');
    echo '<!DOCTYPE html><html><head><meta charset="utf-8">'
       . '<title>BTC Trading Bot</title></head><body '
       . 'style="font-family:sans-serif;background:#0d1117;color:#c9d1d9;padding:60px">'
       . '<h1>BTC Trading Bot</h1>'
       . '<p>Dashboard dosyalari bulunamadi (<code>app/dashboard/</code>).</p>'
       . '</body></html>';
    exit;
}

http_response_code(404);
header('Content-Type: text/plain; charset=utf-8');
echo 'Not Found';
