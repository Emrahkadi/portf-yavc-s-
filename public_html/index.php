<?php
/**
 * ============================================
 * BTC Trading Bot - Reverse Proxy
 * Flask dashboard (127.0.0.1:5000) -> public HTTP
 * ============================================
 */

$target = 'http://127.0.0.1:5000';
$path   = parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH);
$query  = parse_url($_SERVER['REQUEST_URI'], PHP_URL_QUERY);
$method = $_SERVER['REQUEST_METHOD'];

// Bot portu dinamik olabilir (.port dosyasindan oku)
$portFile = __DIR__ . '/.port';
if (is_readable($portFile)) {
    $p = trim((string) @file_get_contents($portFile));
    if ($p !== '' && ctype_digit($p) && (int) $p > 0) {
        $target = 'http://127.0.0.1:' . (int) $p;
    }
}

// Python proxy portu (.proxyport) - once onu dene
$proxyPort = 8080;
$ppFile = __DIR__ . '/.proxyport';
if (is_readable($ppFile)) {
    $pp = trim((string) @file_get_contents($ppFile));
    if ($pp !== '' && ctype_digit($pp) && (int) $pp > 0) {
        $proxyPort = (int) $pp;
    }
}

// --- Guvenlik: hassas dosyalari engelle ---
$blocked = ['.env', '.git', 'credentials', 'secret'];
foreach ($blocked as $b) {
    if (stripos($path, $b) !== false) {
        http_response_code(404);
        exit('Not Found');
    }
}
foreach (['/data', '/logs', '/venv', '/__pycache__'] as $d) {
    if (strpos($path, $d) === 0) {
        http_response_code(404);
        exit('Not Found');
    }
}

// --- Sadece izin verilen yollari proxy'le ---
$allowed = ['/', '/api', '/metrics'];
$ok = false;
foreach ($allowed as $a) {
    if ($path === $a || strpos($path, $a . '/') === 0) {
        $ok = true;
        break;
    }
}
if (!$ok) {
    http_response_code(404);
    exit('Not Found');
}

// --- Govdeyi hazirla ---
$body = file_get_contents('php://input');
$headers = [];
foreach ($_SERVER as $k => $v) {
    if (strpos($k, 'HTTP_') === 0) {
        $name = str_replace(' ', '-', ucwords(strtolower(str_replace('_', ' ', substr($k, 5)))));
        if (!in_array(strtolower($name), ['host', 'connection', 'content-length'])) {
            $headers[] = $name . ': ' . $v;
        }
    }
}
if (!empty($body)) {
    $headers[] = 'Content-Type: ' . ($_SERVER['CONTENT_TYPE'] ?? 'application/json');
}
if (isset($_SERVER['CONTENT_LENGTH'])) {
    $headers[] = 'Content-Length: ' . $_SERVER['CONTENT_LENGTH'];
}

$url = $target . $path . ($query ? '?' . $query : '');

$ctx = stream_context_create([
    'http' => [
        'method'        => $method,
        'header'        => implode("\r\n", $headers),
        'content'       => $body,
        'timeout'       => 30,
        'ignore_errors' => true,
        'follow_location' => 0,
    ],
    'ssl' => ['verify_peer' => false, 'verify_peer_name' => false],
]);

$resp = @file_get_contents($url, false, $ctx);

if ($resp === false) {
    http_response_code(502);
    header('Content-Type: text/html; charset=utf-8');
    echo '<!DOCTYPE html><html><head><meta charset="utf-8">'
       . '<title>Bot Baslatiliyor</title></head><body style="font-family:sans-serif;'
       . 'text-align:center;padding:60px;background:#0d1117;color:#c9d1d9">'
       . '<h1>BTC Trading Bot</h1>'
       . '<p>Bot sunucuda baslatiliyor, lutfen birkac saniye sonra yenileyin.</p>'
       . '</body></html>';
    exit;
}

// --- Status kodunu ve header'lari aktar ---
$status = 200;
foreach ($http_response_header as $h) {
    if (preg_match('#^HTTP/\S+\s+(\d{3})#', $h, $m)) {
        $status = (int) $m[1];
    }
}
http_response_code($status);
foreach ($http_response_header as $h) {
    if (preg_match('#^(Content-Type|Content-Length|X-.*|Cache-Control|Last-Modified)#i', $h)) {
        header($h, true);
    }
}
echo $resp;
