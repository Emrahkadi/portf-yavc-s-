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

/**
 * Populer coin siralamasi (dashboard dropdown'unda one cikanlar).
 * Binance'de 500+ perpetual var; kullaniciya en likit olanlar
 * gosterilmeli (dusuk hacimli coinlerde slippage yasar).
 */
const POPULAR_COINS = array(
    'BTC' => 1, 'ETH' => 2, 'SOL' => 3, 'BNB' => 4, 'XRP' => 5,
    'ADA' => 6, 'DOGE' => 7, 'AVAX' => 8, 'LINK' => 9, 'DOT' => 10,
    'LTC' => 11, 'TRX' => 12, 'NEAR' => 13, 'ATOM' => 14, 'APT' => 15,
    'ARB' => 16, 'OP' => 17, 'SUI' => 18, 'INJ' => 19, 'FIL' => 20,
    'ICP' => 21, 'ETC' => 22, 'UNI' => 23, 'AAVE' => 24, 'IMX' => 25,
    'WIF' => 26, 'PEPE' => 27, 'SHIB' => 28, 'TIA' => 29, 'SEI' => 30,
);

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
    // Sesli okuma (/api/masa/ses) bir cevapta 6 istege cikar; tur yorumu (/api/masa/yorum) sayfa acikken her 15 dakikada
    // kendiliginden gider. Ikisi de agir islem sayacina girmez ve jetonu yenilemez; yoksa paneldeki dugmeler (Durdur dahil)
    // 429 alabilir ya da ellerindeki jeton eskiyebilir. Kendi sinirlari route'larinda.
    $sesIstegi = ($path === '/api/masa/ses' || $path === '/api/masa/yorum');
    // Agir islem limiti (POST/PUT/DELETE/PATCH)
    if (!$sesIstegi && auth_heavy_check()) {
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
    if (!$sesIstegi) {
        auth_csrf_rotate();
    }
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

/**
 * .env dosyasini ATOMIK olarak yaz.
 *
 * ONEMLI (2026-12-19): Once dogrudan file_put_contents ile yaziliyordu.
 * Dashboard 5 sn'de bir polling yaptigi icin, form POST'lari sirasinda
 * .env yarim kalmis halde okunabiliyor ve parse hatasi -> HTTP 500
 * donuyordu. Cozum: gecici dosyaya yaz, sonra rename() ile yerine koy.
 * rename() ayni dosya sisteminde atomiktir -> okuyucular ya eski ya
 * yeni dosyayi gorur, yarim dosyayi asla.
 *
 * @param string $file     Hedef dosya yolu
 * @param string $content  Yazilacak icerik
 * @return bool
 */
function write_env_atomic(string $file, string $content): bool
{
    $dir = dirname($file);
    if (!is_dir($dir)) {
        @mkdir($dir, 0775, true);
    }
    $tmp = $file . '.tmp.' . getmypid() . '.' . mt_rand(1000, 9999);
    if (@file_put_contents($tmp, $content, LOCK_EX) === false) {
        @unlink($tmp);
        return false;
    }
    // Izni koru (orijinal dosya 0644 ise)
    @chmod($tmp, 0644);
    if (!@rename($tmp, $file)) {
        @unlink($tmp);
        return false;
    }
    // PHP'nin stat cache'ini temizle
    clearstatcache(true, $file);
    return true;
}

/**
 * .env dosyasindan tek bir anahtar degeri oku.
 *
 * ONEMLI: Statik cache kullanilir ama POST isteklerinde .env
 * DEGISTIRILIR. Cache temizlenmezse yeni yazilan LEVERAGE degeri
 * okunamaz (eski deger doner) ve "kaldiraci degistiremiyorum"
 * sorunu devam eder.
 *
 * @param string|null $clear_cache null degilse cache sifirlanir
 */
/**
 * Futures sembolunu ccxt perpetual formatina getirir: "BNB/USDT:USDT".
 * Eski panel "BNBUSDT/USDT:USDT" uretiyordu (bot o sembolle hic islem
 * yapamiyordu). "BNBUSDT", "BNB/USDT", "BNBUSDT/USDT:USDT" de duzeltilir.
 */
function normalize_futures_symbol(string $sym): string
{
    $s = strtoupper(trim($sym));
    if ($s === '') {
        return $s;
    }
    $pair = explode(':', $s, 2)[0];
    $parts = explode('/', $pair, 2);
    if (isset($parts[1]) && $parts[1] !== 'USDT') {
        return $s;
    }
    $base = $parts[0];
    if (strlen($base) > 4 && substr($base, -4) === 'USDT') {
        $base = substr($base, 0, -4);
    }
    return $base === '' ? $s : $base . '/USDT:USDT';
}

function env_value(string $key, ?string $default = null): ?string
{
    static $env = null;
    static $env_mtime = 0;

    $env_file = __DIR__ . '/.env';
    $mtime = is_readable($env_file) ? (int)@filemtime($env_file) : 0;

    // Dosya degistiyse cache'i tazele
    if ($env === null || $mtime !== $env_mtime) {
        $env = [];
        if (is_readable($env_file)) {
            foreach (explode("\n", (string)file_get_contents($env_file)) as $line) {
                $line = trim($line);
                if ($line === '' || $line[0] === '#') {
                    continue;
                }
                $eq = strpos($line, '=');
                if ($eq === false) {
                    continue;
                }
                $env[trim(substr($line, 0, $eq))] = trim(substr($line, $eq + 1));
            }
        }
        $env_mtime = $mtime;
    }

    $v = $env[$key] ?? null;
    if ($v === null || $v === '') {
        return $default;
    }
    return trim($v, " \t\"'");
}

/**
 * Binance Futures (fapi) icin islem yapilabilecek sembol katalogu.
 *
 * ONEMLI: Kullanicinin bakiyesi kucuk (orn. 20 USDT). BTC futures'ta
 * Binance minimum gereksinimleri min 0.001 BTC + 50 USDT notional
 * gerektirir -> 3x kaldiracla bile ~30 USDT margin gerekir. Bu yuzden
 * kucuk bakiye ile BTC islem yapilamaz, ancak ETH/SOL/XRP gibi alt
 * coinlerde minimum notional 5-20 USDT -> uygun.
 *
 * Bu fonksiyon:
 *   1. Binance public fapi/exchangeInfo'den PERPETUAL sembolleri + step/min
 *      bilgisini ceker (cache'lenir).
 *   2. /fapi/v1/ticker/price ile anlik fiyatlari alir.
 *   3. Her sembol icin gereken GERCEK minimum margin'i hesaplar:
 *      min_margin = (ceil(max(minQty, minNotional/price) / step) * step * price) / lev
 *   4. Kullanicinin free bakiyesine gore uygunluk isaretler.
 *
 * @param int|null $leverage_override Bu istek icin kullanilacak kaldirac
 *                                      (null ise .env'deki LEVERAGE)
 * @return array
 */
function futures_symbol_catalog(?int $leverage_override = null): array
{
    $leverage = $leverage_override !== null ? $leverage_override
        : (int)(env_value('LEVERAGE', '1') ?: 1);
    if ($leverage < 1) {
        $leverage = 1;
    }
    $current = normalize_futures_symbol(
        (string)env_value('FUTURES_SYMBOL', 'BTC/USDT:USDT'));
    $configured = env_value('FUTURES_SYMBOLS', '');
    $configured_list = array_values(array_filter(array_map('trim',
        explode(',', (string)$configured))));

    // --- Bakiye (state uzerinden; API anahtari gerekmez) ---
    // ONEMLI: futures panelinde 'balance' TOPLAM bakiyedir (float),
    // 'free' ise kullanilabilir bakiyedir. Emir acmak icin FREE
    // bakiye kullanilir.
    $balance = 0.0;
    $state = read_state();
    $fu = $state['futures'] ?? [];
    if (isset($fu['free'])) {
        $balance = (float)$fu['free'];
    } elseif (isset($fu['balance'])) {
        $b = $fu['balance'];
        if (is_array($b)) {
            $balance = (float)($b['free'] ?? $b['total'] ?? 0);
        } else {
            $balance = (float)$b;
        }
    } elseif (isset($state['balance'])) {
        $balance = (float)$state['balance'];
    }

    // --- ExchangeInfo (cache'li, 10 dk) ---
    $cache_file = __DIR__ . '/data/.futures_symbols_cache.json';
    $markets = null;
    if (is_readable($cache_file)) {
        $raw = @file_get_contents($cache_file);
        $decoded = $raw !== false ? json_decode((string)$raw, true) : null;
        if (is_array($decoded) && isset($decoded['ts'], $decoded['markets'])
            && (time() - (int)$decoded['ts']) < 600) {
            $markets = $decoded['markets'];
        }
    }

    if ($markets === null) {
        $markets = fetch_futures_markets();
        if ($markets !== null) {
            @file_put_contents($cache_file, json_encode([
                'ts' => time(), 'markets' => $markets,
            ]), LOCK_EX);
        }
    }

    if (!$markets) {
        // Binance API erisilemezse statik yedek liste dondur
        return [
            'symbols' => fallback_symbol_list($current, $configured_list,
                                               $balance, $leverage),
            'current' => $current,
            'balance' => $balance,
            'leverage' => $leverage,
            'source' => 'fallback',
        ];
    }

    // --- Fiyatlar (tek istek) ---
    $prices = fetch_futures_prices(array_keys($markets));

    $symbols = [];
    foreach ($markets as $sym => $info) {
        $price = (float)($prices[$sym] ?? 0);
        $step  = (float)($info['step'] ?? 0.001);
        $minq  = (float)($info['min_qty'] ?? $step);
        $minn  = (float)($info['min_notional'] ?? 5);

        if ($step <= 0) {
            $step = 0.001;
        }
        if ($price <= 0) {
            $min_margin = 0.0;
        } else {
            // Minimum gerekli miktar: adim ve notional kısıtlarının max'ı
            $need_qty = max($minq, $minn / $price);
            // Adıma yukarı yuvarla (Binance aşağı yuvarlamayı reddeder)
            $steps = ceil($need_qty / $step);
            $real_qty = $steps * $step;
            $min_margin = ($real_qty * $price) / $leverage;
        }

        $base = (string)($info['base'] ?? '');
        $ccxt = normalize_futures_symbol((string)($info['ccxt'] ?? $sym));
        // BTCUSDT -> BTC, 1000BONKUSDT -> BONK
        $display_base = preg_replace('/USDT$/', '', $base);
        $display_base = preg_replace('/^1000/', '', (string)$display_base);
        if ($display_base === '' || $display_base === null) {
            $display_base = $base;
        }
        $symbols[] = [
            'symbol'       => $ccxt,
            'base'         => $display_base,
            'display'      => $display_base . ' / USDT Perpetual',
            'price'        => $price > 0 ? round($price, 8) : null,
            'min_qty'      => $minq,
            'step'         => $step,
            'min_notional' => $minn,
            'min_margin'   => round($min_margin, 4),
            'affordable'   => $balance > 0 ? ($min_margin <= $balance) : null,
            'active'       => ($ccxt === $current),
            'configured'   => in_array($ccxt, $configured_list, true),
        ];
    }

    // Uygun olanlar once, sonra aktif olan, sonra alfabetik
    usort($symbols, function ($a, $b) {
        if ($a['active'] !== $b['active']) {
            return $a['active'] ? -1 : 1;
        }
        // Populer coinler one (kullanicinin ilk tercihi)
        $pop_key = preg_replace('/^1000/', '', $a['base']);
        $pop_key = ($pop_key === '') ? $a['base'] : $pop_key;
        $pb_key = preg_replace('/^1000/', '', $b['base']);
        $pb_key = ($pb_key === '') ? $b['base'] : $pb_key;
        $pa = isset(POPULAR_COINS[$pop_key]) ? POPULAR_COINS[$pop_key] : 999;
        $pb = isset(POPULAR_COINS[$pb_key]) ? POPULAR_COINS[$pb_key] : 999;
        if ($pa !== $pb) {
            return $pa - $pb;
        }
        $aa = $a['affordable'] === true ? 0 : ($a['affordable'] === null ? 1 : 2);
        $bb = $b['affordable'] === true ? 0 : ($b['affordable'] === null ? 1 : 2);
        if ($aa !== $bb) {
            return $aa - $bb;
        }
        return strcmp($a['base'], $b['base']);
    });

    return [
        'symbols' => $symbols,
        'current' => $current,
        'balance' => $balance,
        'leverage' => $leverage,
        'source'  => 'binance',
    ];
}

/**
 * Binance public API'ye GET istegi.
 *
 * ONEMLI: User-Agent header'i sart. Binance default PHP UA'yi
 * ("Forbidden" / 403) engelleyebilir. Ayrica SSL sertifika
 * dogrulamasi basarisiz olursa (bazi hosting'lerde cacert.pem
 * eksik olabilir) iki kez denenir.
 *
 * @return array|null  cozulmus JSON veya null
 */
function binance_public_get(string $url): ?array
{
    $ua = 'Mozilla/5.0 (compatible; TradingBot/1.0; +https://emrahkadi.com)';
    $ch = curl_init($url);
    curl_setopt_array($ch, [
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_TIMEOUT        => 20,
        CURLOPT_CONNECTTIMEOUT => 10,
        CURLOPT_USERAGENT      => $ua,
        CURLOPT_HTTPHEADER     => ['Accept: application/json'],
        CURLOPT_FOLLOWLOCATION => true,
    ]);
    $raw = curl_exec($ch);
    $code = (int)curl_getinfo($ch, CURLINFO_HTTP_CODE);
    $err = curl_error($ch);
    curl_close($ch);

    if ($code !== 200 || !$raw) {
        // SSL dogrulama hatasi olabilir -> dogrulama olmadan dene
        if ($err && (stripos($err, 'ssl') !== false || stripos($err, 'certificate') !== false)) {
            $ch2 = curl_init($url);
            curl_setopt_array($ch2, [
                CURLOPT_RETURNTRANSFER => true,
                CURLOPT_TIMEOUT        => 20,
                CURLOPT_CONNECTTIMEOUT => 10,
                CURLOPT_USERAGENT      => $ua,
                CURLOPT_HTTPHEADER     => ['Accept: application/json'],
                CURLOPT_FOLLOWLOCATION => true,
                CURLOPT_SSL_VERIFYPEER => false,
                CURLOPT_SSL_VERIFYHOST => 0,
            ]);
            $raw = curl_exec($ch2);
            $code = (int)curl_getinfo($ch2, CURLINFO_HTTP_CODE);
            curl_close($ch2);
        }
        if ($code !== 200 || !$raw) {
            return null;
        }
    }

    $decoded = json_decode((string)$raw, true);
    return is_array($decoded) ? $decoded : null;
}

/**
 * Binance fapi exchangeInfo'den PERPETUAL sembol + filtre bilgisi.
 * @return array|null
 */
function fetch_futures_markets(): ?array
{
    $decoded = binance_public_get('https://fapi.binance.com/fapi/v1/exchangeInfo');
    if (!$decoded || !isset($decoded['symbols'])) {
        return null;
    }

    $out = [];
    foreach ($decoded['symbols'] as $s) {
        if (($s['status'] ?? '') !== 'TRADING') {
            continue;
        }
        if (($s['contractType'] ?? '') !== 'PERPETUAL') {
            continue;
        }
        $name = (string)($s['symbol'] ?? '');
        // Sadece USDT perpetual (basit liste, kucuk ve anlasilir)
        if (substr($name, -4) !== 'USDT' || strlen($name) <= 4) {
            continue;
        }
        $step = 0.001;
        $min_qty = 0.001;
        $min_notional = 5.0;
        foreach (($s['filters'] ?? []) as $f) {
            $ft = $f['filterType'] ?? '';
            if ($ft === 'LOT_SIZE') {
                $step = (float)($f['stepSize'] ?? 0.001);
                $min_qty = (float)($f['minQty'] ?? $step);
            } elseif ($ft === 'MIN_NOTIONAL') {
                $min_notional = (float)($f['notional'] ?? $f['minNotional'] ?? 5.0);
            }
        }
        // KRITIK: $name tam Binance sembolu (BNBUSDT). ccxt formati
        // BASE/USDT:USDT ister; eskiden "BNBUSDT/USDT:USDT" uretiliyordu ve
        // bot bu sembolle hicbir fiyat/pozisyon/emir islemi yapamiyordu.
        $base_asset = (string)($s['baseAsset'] ?? substr($name, 0, -4));
        $ccxt_symbol = $base_asset . '/USDT:USDT';
        $out[$name] = [
            'base'         => $name,          // BTCUSDT
            'ccxt'         => $ccxt_symbol,   // BTC/USDT:USDT
            'step'         => $step,
            'min_qty'      => $min_qty,
            'min_notional' => $min_notional,
        ];
    }
    return $out ?: null;
}

/**
 * Toplu fiyat sorgusu (fapi ticker/price).
 * @param array $symbols  ["BTCUSDT", ...]
 * @return array  ["BTCUSDT" => 12345.6, ...]
 */
function fetch_futures_prices(array $symbols): array
{
    if (!$symbols) {
        return [];
    }
    $decoded = binance_public_get('https://fapi.binance.com/fapi/v1/ticker/price');
    if (!$decoded) {
        return [];
    }
    $want = array_flip($symbols);
    $out = [];
    foreach ($decoded as $row) {
        $sym = (string)($row['symbol'] ?? '');
        if (isset($want[$sym])) {
            $out[$sym] = (float)($row['price'] ?? 0);
        }
    }
    return $out;
}

/**
 * Binance API erisilemezse kullanilan statik yedek sembol listesi.
 */
function fallback_symbol_list(string $current, array $configured, float $balance,
                            int $leverage): array
{
    $rows = [
        ['BTC/USDT:USDT', 'BTC', 45798.0, 0.001, 0.001, 50.0],
        ['ETH/USDT:USDT', 'ETH', 1520.0, 0.001, 0.001, 20.0],
        ['SOL/USDT:USDT', 'SOL', 57.9, 0.01, 0.01, 5.0],
        ['BNB/USDT:USDT', 'BNB', 444.0, 0.01, 0.01, 5.0],
        ['XRP/USDT:USDT', 'XRP', 0.77, 0.1, 0.1, 5.0],
        ['DOGE/USDT:USDT', 'DOGE', 0.05, 1.0, 0.001, 5.0],
        ['ADA/USDT:USDT', 'ADA', 0.13, 1.0, 0.001, 5.0],
        ['AVAX/USDT:USDT', 'AVAX', 6.06, 1.0, 0.001, 5.0],
        ['LINK/USDT:USDT', 'LINK', 14.0, 0.01, 0.01, 20.0],
        ['LTC/USDT:USDT', 'LTC', 90.0, 0.001, 0.001, 20.0],
        ['TRX/USDT:USDT', 'TRX', 0.13, 1.0, 1.0, 5.0],
        ['DOT/USDT:USDT', 'DOT', 3.5, 0.1, 0.1, 5.0],
        ['NEAR/USDT:USDT', 'NEAR', 2.3, 1.0, 1.0, 5.0],
        ['ATOM/USDT:USDT', 'ATOM', 2.9, 0.01, 0.01, 5.0],
        ['APT/USDT:USDT', 'APT', 3.6, 0.1, 0.1, 5.0],
        ['ARB/USDT:USDT', 'ARB', 0.3, 0.1, 0.1, 5.0],
        ['OP/USDT:USDT', 'OP', 0.5, 0.1, 0.1, 5.0],
        ['SUI/USDT:USDT', 'SUI', 1.4, 0.1, 0.1, 5.0],
        ['INJ/USDT:USDT', 'INJ', 8.0, 0.1, 0.1, 5.0],
        ['PEPE/USDT:USDT', 'PEPE', 0.000006, 1.0, 0.000001, 5.0],
        ['WIF/USDT:USDT', 'WIF', 0.7, 1.0, 0.001, 5.0],
    ];
    $out = [];
    foreach ($rows as $r) {
        list($sym, $base, $price, $step, $minq, $minn) = $r;
        $need = max($minq, $minn / max($price, 0.000001));
        $real = ceil($need / $step) * $step;
        $margin = ($real * $price) / max(1, $leverage);
        $out[] = [
            'symbol'       => $sym,
            'base'         => $base,
            'display'      => $base . ' / USDT Perpetual',
            'price'        => $price,
            'min_qty'      => $minq,
            'step'         => $step,
            'min_notional' => $minn,
            'min_margin'   => round($margin, 4),
            'affordable'   => $balance > 0 ? ($margin <= $balance) : null,
            'active'       => ($sym === $current),
            'configured'   => in_array($sym, $configured, true),
        ];
    }
    return $out;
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
        foreach (['WATCH_MODE', 'MAX_POSITION_BTC', 'MAX_POSITION_USDT',
                  'MAX_GRID_POSITIONS',
                  'DAILY_LOSS_LIMIT_USDT', 'MAX_DAILY_TRADES',
                  'TAKE_PROFIT_PERCENT', 'STOP_LOSS_PERCENT',
                  'MAX_DRAWDOWN_PERCENT', 'ORDER_AMOUNT_USDT',
                  'USE_BINANCE_TR', 'USE_TESTNET', 'SYMBOL',
                  'FUTURES_ENABLED', 'LEVERAGE', 'MAX_LEVERAGE',
                  'MARGIN_MODE', 'FUTURES_SYMBOL', 'FUTURES_SYMBOLS',
                  'GRID_LEVELS', 'GRID_PERCENT_RANGE',
                  'MIN_MARGIN_USDT', 'ISOLATED_MARGIN_PCT',
                  'DYNAMIC_GRID', 'GRID_LOWER_PRICE', 'GRID_UPPER_PRICE',
                  'TRADING_SYMBOL', 'TRADING_SYMBOLS'] as $k) {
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
            'MAX_HOLD_HOURS',
            'MAX_GRID_POSITIONS', 'TAKE_PROFIT_PERCENT', 'STOP_LOSS_PERCENT',
            'MAX_DRAWDOWN_PERCENT', 'TRAILING_ENABLED', 'KELLY_ENABLED',
            'FUTURES_ENABLED', 'LEVERAGE', 'MARGIN_MODE', 'MIN_CONFIDENCE',
            'GRID_LEVELS', 'GRID_PERCENT_RANGE', 'GRID_MIN_PROFIT_PCT',
            'EXCHANGE_FEE_RATE',
            'FUTURES_SYMBOL', 'MAX_LEVERAGE', 'MIN_MARGIN_USDT',
            'DYNAMIC_GRID', 'GRID_LOWER_PRICE', 'GRID_UPPER_PRICE',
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

// --- /api/klines - grafik mumlari (Binance public, kisa onbellek) ---
// Parametreler: interval (1m,5m,15m,1h,4h,1d), limit (50-1500), end (ms, daha eski veri icin)
if ($path === '/api/klines') {
    $intervals = ['1m' => 5, '5m' => 15, '15m' => 20, '1h' => 30, '4h' => 60, '1d' => 120];
    $iv = (string)($_GET['interval'] ?? '15m');
    if (!isset($intervals[$iv])) {
        $iv = '15m';
    }
    $limit = max(50, min(1500, (int)($_GET['limit'] ?? 500)));
    $end = isset($_GET['end']) ? max(0, (int)$_GET['end']) : 0;
    $st = read_state();
    $sym = (string)($st['symbol'] ?? '');
    // Grafikte botun islem yaptigi diger coinler de secilebilir (sadece onlar)
    $want = (string)($_GET['symbol'] ?? '');
    if ($want !== '' && $want !== $sym) {
        $basket = array_merge((array)($st['trend']['extras'] ?? []),
            (array)($st['dca']['coins'] ?? []), (array)($st['dca']['old'] ?? []));
        foreach ($basket as $x) {
            if (is_array($x) && (string)($x['symbol'] ?? '') === $want) {
                $sym = $want;
                break;
            }
        }
    }
    $futures = strpos($sym, ':') !== false;
    $parts = explode(':', $sym);
    $id = strtoupper((string)preg_replace('/[^A-Za-z0-9]/', '', $parts[0]));
    if ($id === '') {
        $id = 'BTCUSDT';
    }
    $cache_dir = dirname(CMD_FILE) . '/cache';
    if (!is_dir($cache_dir)) {
        @mkdir($cache_dir, 0775, true);
    }
    $cache = $cache_dir . '/kl_' . ($futures ? 'f' : 's') . '_' . $id . '_' . $iv . '_' . $limit . '_' . $end . '.json';
    $ttl = $end > 0 ? 3600 : $intervals[$iv];
    if (is_file($cache) && (time() - (int)@filemtime($cache)) < $ttl) {
        header('Content-Type: application/json; charset=utf-8');
        header('Cache-Control: no-store');
        readfile($cache);
        exit;
    }
    $q = ['symbol' => $id, 'interval' => $iv, 'limit' => $limit];
    if ($end > 0) {
        $q['endTime'] = $end;
    }
    $url = ($futures ? 'https://fapi.binance.com/fapi/v1/klines' : 'https://api.binance.com/api/v3/klines')
        . '?' . http_build_query($q);
    $raw = binance_public_get($url);
    if (!is_array($raw)) {
        json_out(['error' => 'Binance mum verisi alinamadi', 'symbol' => $sym], 502);
    }
    $candles = [];
    foreach ($raw as $k) {
        if (!is_array($k) || count($k) < 6) {
            continue;
        }
        $candles[] = [(int)floor($k[0] / 1000), (float)$k[1], (float)$k[2], (float)$k[3], (float)$k[4], (float)$k[5]];
    }
    $payload = json_encode(['symbol' => $sym, 'id' => $id, 'interval' => $iv, 'futures' => $futures,
                            'candles' => $candles]);
    @file_put_contents($cache, $payload, LOCK_EX);
    // Eski onbellek dosyalarini temizle (1 saatten eski)
    if (mt_rand(1, 50) === 1) {
        foreach ((array)glob($cache_dir . '/kl_*.json') as $f) {
            if (is_file($f) && time() - (int)@filemtime($f) > 3600) {
                @unlink($f);
            }
        }
    }
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    echo $payload;
    exit;
}

// --- /api/masa/piyasa (GET) - Yuvarlak Masa: BTC, ETH, SOL ve botun coinleri icin canli grafik ozeti (60 sn onbellek) ---
if ($path === '/api/masa/piyasa') {
    require_once __DIR__ . '/inc/masa.php';
    json_out(masa_piyasa(dirname(CMD_FILE) . '/cache', masa_coin_listesi(read_state())));
}

// --- /api/masa/yorum (POST) - Yuvarlak Masa: turun yapay zeka tartismasi (grafikler ve haberler) ---
// Tur basina bir model istegi; cevap onbellekte, ayni turdaki herkes onu alir. Anahtarlar /api/masa/sor ile ayni;
// anahtar yoksa {ok:false, hata:'anahtar'} doner ve sayfa kendi verisiyle canli yorum yapar.
if ($path === '/api/masa/yorum') {
    if ($method !== 'POST') {
        json_out(['ok' => false, 'hata' => 'yontem'], 405);
    }
    require_once __DIR__ . '/inc/masa.php';
    $in = json_decode((string)file_get_contents('php://input', false, null, 0, 4096), true);
    $simdi = microtime(true);                    // oturum basina 10 saniyede bir
    if ($simdi - (float)($_SESSION['masa_yorum_t'] ?? 0) < 10) {
        json_out(['ok' => false, 'hata' => 'hizli'], 429);
    }
    $_SESSION['masa_yorum_t'] = $simdi;
    if (session_status() === PHP_SESSION_ACTIVE) {
        session_write_close();
    }
    @set_time_limit(90);
    list($cevap, $kod) = masa_yorum(is_array($in) ? $in : [], dirname(CMD_FILE) . '/cache', read_state(), [
        'claude_anahtar' => (string)env_value('ANTHROPIC_API_KEY', ''),
        'claude_model'   => (string)env_value('MASA_MODEL', ''),
        'gemini_anahtar' => (string)env_value('GEMINI_API_KEY', ''),
        'gemini_model'   => (string)env_value('MASA_GEMINI_MODEL', ''),
        'sinir'          => (int)env_value('MASA_GUNLUK', '300'),
    ]);
    json_out($cevap, $kod);
}

// --- /api/masa/sor (POST) - Yuvarlak Masa'ya soru: 6 ajan cevaplar (yalniz gorus, islem yapmaz) ---
// Anahtar (.env): ANTHROPIC_API_KEY varsa Claude, yoksa GEMINI_API_KEY varsa Gemini (bedava katman); ikisi de yoksa ya da
// hata olursa masa botun verisinden kalip cevap verir. Istege bagli: MASA_MODEL, MASA_GEMINI_MODEL, MASA_GUNLUK (300).
if ($path === '/api/masa/sor') {
    if ($method !== 'POST') {
        json_out(['ok' => false, 'hata' => 'yontem'], 405);
    }
    require_once __DIR__ . '/inc/masa.php';
    $in = json_decode((string)file_get_contents('php://input', false, null, 0, 65536), true);
    $simdi = microtime(true);                    // oturum basina iki soru arasi en az 3 sn
    if ($simdi - (float)($_SESSION['masa_sor_t'] ?? 0) < 3) {
        json_out(['ok' => false, 'hata' => 'hizli'], 429);
    }
    $_SESSION['masa_sor_t'] = $simdi;
    if (session_status() === PHP_SESSION_ACTIVE) {
        session_write_close();                   // cevap beklenirken oturum kilidi panelin diger isteklerini durdurmasin
    }
    @set_time_limit(70);
    list($cevap, $kod) = masa_sor(is_array($in) ? $in : [], dirname(CMD_FILE) . '/cache', read_state(), [
        'claude_anahtar' => (string)env_value('ANTHROPIC_API_KEY', ''),
        'claude_model'   => (string)env_value('MASA_MODEL', ''),
        'gemini_anahtar' => (string)env_value('GEMINI_API_KEY', ''),
        'gemini_model'   => (string)env_value('MASA_GEMINI_MODEL', ''),
        'sinir'          => (int)env_value('MASA_GUNLUK', '300'),
    ]);
    json_out($cevap, $kod);
}

// --- /api/masa/ses (POST) - Yuvarlak Masa: cevap satirini ajanin kendi sesiyle okur (Gemini TTS) ---
// GEMINI_API_KEY (.env) ile: erkeklere erkek, kadinlara kadin sesi, WAV doner. Anahtar yoksa ya da kota dolduysa JSON
// {ok:false, hata} doner ve sayfa tarayicinin Turkce sesini kullanir. Istege bagli: MASA_SES_MODEL, MASA_SES_GUNLUK (150).
if ($path === '/api/masa/ses') {
    if ($method !== 'POST') {
        json_out(['ok' => false, 'hata' => 'yontem'], 405);
    }
    require_once __DIR__ . '/inc/masa.php';
    $in = json_decode((string)file_get_contents('php://input', false, null, 0, 16384), true);
    $simdi = microtime(true);                    // oturum basina 10 dakikada en cok 60 satir
    $izler = [];
    foreach ((array)($_SESSION['masa_ses_t'] ?? []) as $t) {
        if (is_numeric($t) && $simdi - (float)$t < 600) {
            $izler[] = (float)$t;
        }
    }
    if (count($izler) >= 60) {
        json_out(['ok' => false, 'hata' => 'hizli', 'mesaj' => 'Çok fazla sesli okuma isteği; biraz sonra yeniden dene.'], 429);
    }
    $izler[] = $simdi;
    $_SESSION['masa_ses_t'] = $izler;
    if (session_status() === PHP_SESSION_ACTIVE) {
        session_write_close();
    }
    @set_time_limit(100);
    list($ses, $kod, $tur) = masa_ses(is_array($in) ? $in : [], dirname(CMD_FILE) . '/cache', [
        'anahtar' => (string)env_value('GEMINI_API_KEY', ''),
        'model'   => (string)env_value('MASA_SES_MODEL', ''),
        'sinir'   => (int)env_value('MASA_SES_GUNLUK', '150'),
    ]);
    if ($tur === '' || !is_string($ses)) {
        json_out(is_array($ses) ? $ses : ['ok' => false, 'hata' => 'hata'], $kod);
    }
    while (ob_get_level()) {
        ob_end_clean();                          // ses zaten sikisik degil; gzip tamponu boyu bozmasin
    }
    http_response_code(200);
    header('Content-Type: ' . $tur);
    header('Content-Length: ' . strlen($ses));
    header('Cache-Control: private, no-store');
    header('X-Content-Type-Options: nosniff');
    echo $ses;
    exit;
}

// --- /api/train (POST) - gecmis grafikten egitimi simdi baslat ---
if ($path === '/api/train') {
    if ($method !== 'POST') {
        json_out(['error' => 'POST gerekli'], 405);
    }
    $dir = dirname(CMD_FILE);
    if (!is_dir($dir)) {
        @mkdir($dir, 0775, true);
    }
    @file_put_contents($dir . '/.train', (string) time(), LOCK_EX);
    json_out(['ok' => true, 'note' => 'Egitim bir sonraki bot dongusunde baslar (birkac saniye)']);
}

// --- /api/backtest (POST) - panelden tek ayarli geriye donuk test ---
if ($path === '/api/backtest') {
    if ($method !== 'POST') {
        json_out(['error' => 'POST gerekli'], 405);
    }
    $body = json_decode(file_get_contents('php://input'), true);
    if (!is_array($body)) {
        $body = [];
    }
    $lim = [
        'days' => [1, 30], 'range_pct' => [1, 20], 'levels' => [2, 12],
        'stop_pct' => [0.2, 20], 'cooldown_min' => [0, 1440], 'max_hold_h' => [0, 168],
        'fee_rate' => [0, 0.002], 'max_positions' => [1, 5], 'trend_pause_er' => [0, 1],
    ];
    $req = [];
    foreach ($lim as $k => $r) {
        if (!isset($body[$k]) || $body[$k] === '' || !is_numeric($body[$k])) {
            continue;
        }
        $v = (float) $body[$k];
        if ($v < $r[0] || $v > $r[1]) {
            json_out(['error' => "$k {$r[0]}-{$r[1]} araliginda olmali"], 400);
        }
        $req[$k] = in_array($k, ['days', 'levels', 'max_positions'], true) ? (int) $v : $v;
    }
    $dir = dirname(CMD_FILE);
    if (!is_dir($dir)) {
        @mkdir($dir, 0775, true);
    }
    @file_put_contents($dir . '/.backtest', json_encode($req), LOCK_EX);
    json_out(['ok' => true, 'note' => 'Test bir sonraki bot dongusunde baslar']);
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

// --- /api/futures/symbols (GET) - islem yapilabilecek coin listesi ---
// Kullanicinin bakiyesine gore uygun sembolleri listeler.
// Binance public API (fapi) kullanilir - API anahtari gerekmez.
if ($path === '/api/futures/symbols') {
    // GET: sembol katalogu (kaldirac query parametresiyle override edilebilir)
    //
    // ONEMLI: Kaldirac degisiminde .env YAZILMAZ. Eski yontem
    // (POST + .env write) yarisma kosulu yaratiyordu: .env yazilirken
    // ayni anda okununca bozuk icerik parse hatasi -> HTTP 500.
    // Bunun yerine kaldirac sadece BU istege gecirilir.
    $lev_q = isset($_GET['leverage']) ? (int)$_GET['leverage'] : null;
    // Sadece gosterim icin (min margin = notional / kaldirac). Trend modu
    // Binance kaldiracini 5x'in ustune cikarabilir (orn. bakiye x5 -> 6x);
    // reddetmek coin listesini "Yuklenemedi" birakiyordu -> sinirla.
    if ($lev_q !== null) {
        $lev_q = max(1, min(125, $lev_q));
    }

    $catalog = futures_symbol_catalog($lev_q);
    json_out([
        'ok' => true,
        'symbols' => $catalog['symbols'],
        'current' => $catalog['current'],
        'balance' => $catalog['balance'],
        'leverage' => $catalog['leverage'],
        'source' => $catalog['source'],
    ]);
}

// --- /api/futures/state (GET) - futures canli durum ---
if ($path === '/api/futures/state') {
    $state = read_state();
    $futures = isset($state['futures']) ? $state['futures'] : [];
    json_out([
        'enabled' => !empty($futures['enabled']),
        'leverage' => isset($futures['leverage']) ? (int)$futures['leverage'] : 1,
        'margin_mode' => isset($futures['margin_mode']) ? $futures['margin_mode'] : 'cross',
        'symbol' => isset($futures['symbol']) ? $futures['symbol']
                    : env_value('FUTURES_SYMBOL', 'BTC/USDT:USDT'),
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
        'MAX_HOLD_HOURS'              => 'float',
        'MAX_GRID_POSITIONS'          => 'int',
        'TAKE_PROFIT_PERCENT'         => 'float',
        'STOP_LOSS_PERCENT'           => 'float',
        'MAX_DRAWDOWN_PERCENT'        => 'float',
        'TRAILING_ENABLED'            => 'bool',
        'TRAILING_STOP_PERCENT'       => 'float',
        'KELLY_ENABLED'               => 'bool',
        'FUTURES_ENABLED'             => 'bool',
        'LEVERAGE'                    => 'int',
        'MARGIN_MODE'                 => 'enum:cross,isolated',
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
        if ($key === 'MAX_HOLD_HOURS' && ($new_val < 0 || $new_val > 168)) {
            json_out(['error' => 'MAX_HOLD_HOURS 0-168 araliginda olmali (0 = sinirsiz)'], 400);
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

    if (!write_env_atomic($env_file, $env_content)) {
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

// --- /api/futures/close (POST) - acik pozisyonlari ANINDA kapat ---
// Dogrudan Binance fapi cagrisi yapar; bot/cron beklemez.
if ($path === '/api/futures/close') {
    if ($method !== 'POST') {
        json_out(['error' => 'POST gerekli'], 405);
    }
    $body = json_decode(file_get_contents('php://input'), true);
    if (!is_array($body)) {
        $body = [];
    }
    $symbol = isset($body['symbol']) ? trim((string)$body['symbol']) : '';
    $reason = isset($body['reason']) ? (string)$body['reason'] : 'manual';

    // .env'den Binance anahtarlarini oku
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
    if ($api_key === '' || $secret === '') {
        json_out(['error' => 'Binance API anahtari tanimli degil'], 500);
    }

    $fapi = $testnet ? 'https://demo-fapi.binance.com' : 'https://fapi.binance.com';

    // Imzali istek yardimcisi
    $signed_req = function (string $method, string $endpoint, array $params = []) use ($fapi, $api_key, $secret) {
        $params['timestamp'] = (int)(microtime(true) * 1000);
        $params['recvWindow'] = 10000;
        $query = http_build_query($params);
        $sig = hash_hmac('sha256', $query, $secret);
        $url = $fapi . $endpoint . '?' . $query . '&signature=' . $sig;
        $ch = curl_init($url);
        curl_setopt_array($ch, [
            CURLOPT_RETURNTRANSFER => true,
            CURLOPT_TIMEOUT        => 15,
            CURLOPT_CUSTOMREQUEST  => $method,
            CURLOPT_HTTPHEADER     => ['X-MBX-APIKEY: ' . $api_key],
        ]);
        $resp = curl_exec($ch);
        $code = (int)curl_getinfo($ch, CURLINFO_HTTP_CODE);
        curl_close($ch);
        return ['http' => $code, 'body' => json_decode((string)$resp, true), 'raw' => (string)$resp];
    };

    // 1) Acik pozisyonlari cek
    $pos = $signed_req('GET', '/fapi/v2/positionRisk');
    if ($pos['http'] !== 200 || !is_array($pos['body'])) {
        json_out(['error' => 'Pozisyonlar alinamadi', 'http' => $pos['http'], 'detail' => substr($pos['raw'], 0, 300)], 502);
    }

    $closed = [];
    $errors = [];
    foreach ($pos['body'] as $p) {
        $amt = (float)($p['positionAmt'] ?? 0);
        if (abs($amt) < 0.0000001) {
            continue; // pozisyon yok
        }
        $psym = (string)$p['symbol'];
        // symbol filtresi verildiyse sadece onu kapat
        if ($symbol !== '') {
            // Normalizasyon: "ETH/USDT:USDT", "ETH/USDT", "ETHUSDT" -> ETHUSDT.
            // Eski kod "ETH/USDT/USDT:USDT" gibi bozuk girdide ETHUSDTUSDT
            // uretiyor ve hicbir pozisyonu eslestiremiyordu.
            $norm = strtoupper(preg_replace('/[^A-Za-z0-9]/', '', explode(':', $symbol)[0]));
            while (substr($norm, -8) === 'USDTUSDT') {
                $norm = substr($norm, 0, -4);
            }
            if ($norm !== strtoupper($psym)) {
                continue;
            }
        }
        // Ters yonde market emir = pozisyonu kapat
        $side = $amt > 0 ? 'SELL' : 'BUY';
        $r = $signed_req('POST', '/fapi/v1/order', [
            'symbol' => $psym,
            'side' => $side,
            'type' => 'MARKET',
            'quantity' => abs($amt),
            'reduceOnly' => 'true',
        ]);
        if ($r['http'] === 200) {
            $closed[] = ['symbol' => $psym, 'qty' => abs($amt), 'side' => $side, 'orderId' => $r['body']['orderId'] ?? null];
        } else {
            $errors[] = ['symbol' => $psym, 'http' => $r['http'], 'detail' => substr($r['raw'], 0, 200)];
        }
    }

    // Bot'un DB'sini de bilgilendir (sentinel - bot kendi kayitlarini temizlesin)
    $sentinel = __DIR__ . '/data/.close_positions';
    @file_put_contents($sentinel, json_encode([
        'symbol' => $symbol,
        'reason' => $reason . '_closed_direct',
        'ts' => time(),
        'user' => $_SESSION['auth_user'] ?? 'unknown'
    ]), LOCK_EX);

    json_out([
        'ok' => count($errors) === 0,
        'message' => count($closed) > 0
            ? count($closed) . ' pozisyon kapatildi'
            : (count($errors) > 0 ? 'Kapatma hatasi' : 'Acik pozisyon yok'),
        'closed' => $closed,
        'errors' => $errors,
        'reason' => $reason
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
    // Trend modu: pozisyon = bakiye x exposure (paneldeki "Kaldirac" secimi)
    $exposure = isset($body['exposure']) ? round((float)$body['exposure'], 2) : null;
    $margin_mode = isset($body['margin_mode']) ? (string)$body['margin_mode'] : null;
    $symbol = isset($body['symbol'])
        ? normalize_futures_symbol((string)$body['symbol']) : null;
    // Mevcut sembol (degisiklik kontrolu icin)
    $old_symbol = normalize_futures_symbol(
        (string)env_value('FUTURES_SYMBOL', 'BTC/USDT:USDT'));

    // Dogrulama
    if ($leverage !== null && ($leverage < 1 || $leverage > 5)) {
        json_out(['error' => 'kaldirac 1-5 araliginda olmali'], 400);
    }
    if ($exposure !== null && ($exposure < 0.5 || $exposure > 5)) {
        json_out(['error' => 'pozisyon buyuklugu bakiye x 0.5-5 araliginda olmali'], 400);
    }
    if ($margin_mode !== null && !in_array($margin_mode, ['cross', 'isolated'], true)) {
        json_out(['error' => 'margin_mode cross veya isolated olmali'], 400);
    }
    if ($symbol !== null && $symbol !== '') {
        // Sembol formati: BASE/USDT:USDT (ccxt perpetual)
        if (!preg_match('#^[A-Z0-9]{2,15}/USDT:USDT$#', $symbol)) {
            json_out(['error' => 'gecersiz sembol (orn. ETH/USDT:USDT)'], 400);
        }
        // Sembol degisiyorsa acik pozisyon olup olmadigini kontrol et.
        // Eski coin'de acik pozisyon varsa uyari dondur - cunku bot
        // yeni sembolde calisacak ve eski pozisyon yonetimde kalir.
        if ($old_symbol !== $symbol) {
            $state_now = read_state();
            $open_pos = $state_now['positions'] ?? [];
            if (is_array($open_pos) && count($open_pos) > 0) {
                json_out([
                    'error' => 'Acik pozisyonlar var ({0} adet). Sembol degistirmeden ' .
                               'once bu pozisyonlari kapatin - aksi halde borsada ' .
                               'orphan pozisyon kalir.'.count($open_pos),
                    'open_positions' => count($open_pos),
                    'current_symbol' => $old_symbol,
                    'requested_symbol' => $symbol,
                ], 409);
            }
        }
    }

    // .env dosyasini guncelle
    $env_file = __DIR__ . '/.env';
    if (!is_file($env_file)) {
        json_out(['error' => '.env bulunamadi'], 500);
    }
    $env_content = file_get_contents($env_file);

    // KRITIK: preg_replace sadece VAR OLAN satirlari degistirir.
    // .env icinde LEVERAGE/MARGIN_MODE/FUTURES_ENABLED satirlari
    // YOKSA (ilk kurulumda eklenmemis olabilir) ayar hicbir etkisi
    // olmadan kaybolur -> kullanici "kaldiraci degistiremiyorum"
    // diyor. Bu yuzden eksik satirlar dosyanin sonuna EKLENIR.
    $env_lines = array(
        'FUTURES_ENABLED' => $enabled !== null
            ? ($enabled ? 'true' : 'false') : null,
        'LEVERAGE' => $leverage !== null ? (string)$leverage : null,
        'MARGIN_MODE' => $margin_mode !== null ? $margin_mode : null,
        'FUTURES_SYMBOL' => $symbol !== null && $symbol !== '' ? $symbol : null,
    );

    $appended = array();
    foreach ($env_lines as $key => $value) {
        if ($value === null) {
            continue;
        }
        $pattern = '/^' . preg_quote($key, '/') . '=.*$/m';
        if (preg_match($pattern, $env_content)) {
            $env_content = preg_replace($pattern, $key . '=' . $value, $env_content);
        } else {
            // Satir yok -> dosyanin sonuna ekle
            $env_content = rtrim($env_content, "\r\n") . "\n" . $key . '=' . $value . "\n";
            $appended[] = $key;
        }
    }

    // ONEMLI (2026-12-19): Sembol degistiginde risk limitleri
    // otomatik uyarlanir.
    //
    // Sorun: MAX_POSITION_BTC BTC'ye ozgudur. ETH'ye gecildiginde
    // 0.0002 BTC x 1520 USDT = 0.30 USDT notional -> limit Binance
    // minimumunun (21.34 USDT) cok altinda kalir ve bot hicbir zaman
    // emir gonderemez.
    //
    // Cozum: Sembol degistiginde:
    //   1) MAX_POSITION_USDT yoksa veya 0 ise -> bakiyeye gore
    //      uygun bir deger hesaplanir (free x kaldirac, 2 pozisyon
    //      icin paylasilir).
    //   2) ORDER_AMOUNT_USDT -> sembolun minimum margin'ina gore
    //      yukleltilir (Binance min notional / kaldirac).
    $auto_notes = array();
    if ($symbol !== null && $symbol !== '' && $symbol !== $old_symbol) {
        $lev_eff = $leverage !== null ? $leverage
            : (int)(env_value('LEVERAGE', '1') ?: 1);
        if ($lev_eff < 1) {
            $lev_eff = 1;
        }

        // Yeni sembolun Binance minimum gereksinimleri
        $cat = futures_symbol_catalog();
        $min_margin = 0.0;
        $min_notional = 0.0;
        foreach ($cat['symbols'] as $s) {
            if ($s['symbol'] === $symbol) {
                $min_margin = (float)$s['min_margin'];
                $min_notional = (float)$s['min_notional'];
                break;
            }
        }

        $free_bal = (float)$cat['balance'];

        // --- ORDER_AMOUNT_USDT: min margin'in uzerine cik ---
        if ($min_margin > 0) {
            $current_order = (float)(env_value('ORDER_AMOUNT_USDT', '5') ?: 5);
            $needed = $min_margin * 1.15;   // %15 emniyet payi
            if ($needed < $current_order) {
                $needed = $current_order;
            }
            if ($needed > $free_bal * $lev_eff && $free_bal > 0) {
                // Bakiyeyi asacakse bakiyeye sigacak sekilde kisalt
                $needed = max($min_margin, $free_bal * $lev_eff);
            }
            $new_order = round($needed, 2);
            if ($new_order > 0 && $new_order != $current_order) {
                $env_content = (preg_match('/^ORDER_AMOUNT_USDT=.*$/m', $env_content))
                    ? preg_replace('/^ORDER_AMOUNT_USDT=.*$/m',
                                   'ORDER_AMOUNT_USDT=' . $new_order, $env_content)
                    : rtrim($env_content, "\r\n") . "\nORDER_AMOUNT_USDT=" . $new_order . "\n";
                $auto_notes[] = 'ORDER_AMOUNT_USDT=' . $new_order
                    . ' (min margin ' . round($min_margin, 2) . ' USDT)';
            }
        }

        // --- MAX_POSITION_USDT: 2 pozisyona sigacak sekilde ---
        if ($min_notional > 0) {
            $current_max = (float)(env_value('MAX_POSITION_USDT', '0') ?: 0);
            $suggest = $min_notional * 2;   // en az 2 pozisyon
            if ($free_bal > 0) {
                $by_balance = $free_bal * $lev_eff;
                if ($by_balance < $suggest) {
                    $suggest = $by_balance;
                }
            }
            $suggest = round($suggest, 2);
            if ($suggest > 0 && ($current_max <= 0 || $current_max < $suggest)) {
                $env_content = (preg_match('/^MAX_POSITION_USDT=.*$/m', $env_content))
                    ? preg_replace('/^MAX_POSITION_USDT=.*$/m',
                                   'MAX_POSITION_USDT=' . $suggest, $env_content)
                    : rtrim($env_content, "\r\n") . "\nMAX_POSITION_USDT=" . $suggest . "\n";
                $auto_notes[] = 'MAX_POSITION_USDT=' . $suggest
                    . ' (min notional ' . $min_notional . ' USDT)';
            }
        }
    }

    // .env dosyasini ATOMIK olarak yaz.
    // ONEMLI: Once dogrudan yazma yerine gecici dosyaya yazip
    // rename ediyoruz. Aksi halde es zamanli isteklerde (dashboard
    // 5 sn polling + form POST) .env yarim kalmis halde okunabilir
    // ve parse hatasi -> HTTP 500 olusur.
    if (!write_env_atomic($env_file, $env_content)) {
        json_out(['error' => '.env yazilamadi'], 500);
    }

    // Bot komut dosyasina restart sinyali yaz (yeni ayarlar aktif olsun)
    $dir = dirname(CMD_FILE);
    if (!is_dir($dir)) {
        @mkdir($dir, 0775, true);
    }
    // Trend modu pozisyon buyuklugu: bot her dongude bu dosyayi okur
    // (.env'deki MAX_LEVERAGE ust sinirindan bagimsiz; Binance kaldiraci
    // bot tarafindan gerektigi kadar ayarlanir).
    if ($exposure !== null) {
        @file_put_contents($dir . '/trend_settings.json', json_encode([
            'exposure' => $exposure,
            'updated_at' => gmdate('c'),
        ]), LOCK_EX);
    }
    @file_put_contents($dir . '/.restart', (string) time(), LOCK_EX);

    json_out([
        'ok' => true,
        'enabled' => $enabled,
        'leverage' => $leverage,
        'exposure' => $exposure,
        'margin_mode' => $margin_mode,
        'symbol' => $symbol,
        'appended' => $appended,
        'auto_adjustments' => $auto_notes,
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
