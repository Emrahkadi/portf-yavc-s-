<?php
/**
 * ============================================
 * CONQUEROR - BTC Trading Bot Giris Ekrani
 * ============================================
 * Arka planda animasyonlu Conqueror videosu, marka ismi ve
 * sifreli giris formu.
 * ============================================
 */
declare(strict_types=1);

require __DIR__ . '/inc/auth.php';

// Zaten giris yaptiysa dogrudan panele
if (auth_is_logged_in()) {
    header('Location: /');
    exit;
}

$error = '';
$next = (string) ($_GET['next'] ?? '/');
// Open redirect engeli: sadece site ici yollari kabul et
if ($next === '' || $next[0] !== '/' || strpos($next, '//') === 0) {
    $next = '/';
}

// POST - giris islemi
if ($_SERVER['REQUEST_METHOD'] === 'POST') {
    // IP bazli hiz sinirlama
    if (auth_rate_check('login_page', AUTH_MAX_LOGIN, AUTH_WINDOW)) {
        $error = 'Cok fazla deneme. Lutfen birkac dakika bekleyin.';
    } elseif (!auth_verify_csrf($_POST['csrf'] ?? null)) {
        $error = 'Guvenlik dogrulama basarisiz. Lutfen tekrar deneyin.';
    } else {
        $username = trim((string) ($_POST['username'] ?? ''));
        $password = (string) ($_POST['password'] ?? '');

        if ($username === '' || $password === '') {
            $error = 'Kullanici adi ve sifre gerekli.';
        } elseif (auth_login($username, $password)) {
            header('Location: ' . $next);
            exit;
        } else {
            // Genel mesaj - hangisinin yanlis oldugunu sasmaz
            $error = 'Kullanici adi veya sifre hatali.';
        }
    }
}

$csrf = auth_csrf_token();
$brand = 'CONQUEROR';
?>
<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="robots" content="noindex, nofollow">
<meta name="theme-color" content="#050519">
<title>Giriş - CONQUEROR</title>
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>🐂</text></svg>">
<style>
    * { margin: 0; padding: 0; box-sizing: border-box; }

    :root {
        --bg: #050519;
        --neon: #4dff9e;
        --neon-soft: #7effc0;
        --neon-dim: rgba(77, 255, 158, .14);
        --text: #e8fff4;
        --muted: #7f93a8;
        --danger: #ff6b6b;
        --card: rgba(8, 12, 30, .82);
        --border: rgba(77, 255, 158, .18);
    }

    html, body { height: 100%; }

    body {
        font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
        background: var(--bg);
        color: var(--text);
        display: flex;
        align-items: center;
        justify-content: center;
        /* Yukseklik kisitli ekranlarda marka ustte kalmasin diye
           esnek ortalama yerine ustten baslayip ortalamaya esit bosluk */
        padding: clamp(16px, 4vh, 40px) 20px;
        overflow-x: hidden;
        position: relative;
        min-height: 100vh;
    }

    /* ---------------- arka plan video ---------------- */
    .bg-video {
        position: fixed;
        inset: 0;
        z-index: -3;
        width: 100%;
        height: 100%;
        object-fit: cover;
        filter: saturate(1.15) brightness(.62);
    }

    .bg-fallback {
        position: fixed;
        inset: 0;
        z-index: -4;
        background:
            radial-gradient(ellipse 70% 55% at 50% 30%, rgba(77,255,158,.13), transparent),
            radial-gradient(ellipse 60% 50% at 85% 90%, rgba(30,90,160,.12), transparent),
            linear-gradient(160deg, #0a0c2a 0%, #050519 55%, #02030c 100%);
    }

    /* karartma katmani */
    .bg-veil {
        position: fixed;
        inset: 0;
        z-index: -2;
        background:
            radial-gradient(ellipse 60% 50% at 50% 45%, rgba(3,6,20,.55), rgba(2,3,12,.86)),
            linear-gradient(180deg, rgba(2,3,12,.45) 0%, rgba(2,3,12,.75) 100%);
        backdrop-filter: blur(1.5px);
    }

    /* ---------------- marka ---------------- */
    .brand {
        text-align: center;
        margin-bottom: 22px;
    }

    .brand-mark {
        display: inline-block;
        font-family: 'Segoe UI Black', 'Arial Black', Impact, sans-serif;
        font-size: clamp(30px, 7vw, 46px);
        font-weight: 900;
        font-style: italic;
        letter-spacing: 2px;
        line-height: 1;
        background: linear-gradient(100deg, var(--neon) 0%, var(--neon-soft) 42%, #22b872 100%);
        -webkit-background-clip: text;
        background-clip: text;
        color: transparent;
        filter: drop-shadow(0 0 18px rgba(77, 255, 158, .38));
        animation: brandPulse 4s ease-in-out infinite;
    }

    @keyframes brandPulse {
        0%, 100% { filter: drop-shadow(0 0 16px rgba(77,255,158,.32)); }
        50%      { filter: drop-shadow(0 0 26px rgba(77,255,158,.55)); }
    }

    .brand-sub {
        margin-top: 9px;
        font-size: 12px;
        letter-spacing: 3.2px;
        text-transform: uppercase;
        color: var(--muted);
        font-weight: 600;
    }

    .live-badge {
        display: inline-flex;
        align-items: center;
        gap: 7px;
        margin-top: 13px;
        padding: 5px 13px;
        border-radius: 999px;
        font-size: 10.5px;
        font-weight: 700;
        letter-spacing: 1.4px;
        text-transform: uppercase;
        color: var(--neon);
        background: var(--neon-dim);
        border: 1px solid var(--border);
    }

    .live-dot {
        width: 6px; height: 6px;
        border-radius: 50%;
        background: var(--neon);
        animation: dot 1.8s ease-in-out infinite;
    }

    @keyframes dot {
        0%, 100% { opacity: 1; box-shadow: 0 0 0 0 rgba(77,255,158,.5); }
        50%      { opacity: .5; box-shadow: 0 0 0 6px rgba(77,255,158,0); }
    }

    /* ---------------- kart ---------------- */
    .wrap {
        width: 100%;
        max-width: 404px;
        position: relative;
        z-index: 1;
        margin: auto 0;
        animation: rise .6s cubic-bezier(.16,.84,.44,1) both;
    }

    @keyframes rise {
        from { opacity: 0; transform: translateY(24px); }
        to   { opacity: 1; transform: translateY(0); }
    }

    .card {
        background: var(--card);
        border: 1px solid var(--border);
        border-radius: 18px;
        padding: 28px;
        backdrop-filter: blur(14px);
        -webkit-backdrop-filter: blur(14px);
        box-shadow:
            0 26px 60px rgba(0,0,0,.6),
            inset 0 1px 0 rgba(255,255,255,.05);
    }

    .alert {
        display: flex;
        gap: 10px;
        align-items: flex-start;
        padding: 12px 14px;
        margin-bottom: 20px;
        border-radius: 11px;
        font-size: 13px;
        line-height: 1.45;
        background: rgba(255,107,107,.1);
        border: 1px solid rgba(255,107,107,.32);
        color: #ffb3b3;
        animation: shake .4s ease;
    }

    @keyframes shake {
        0%, 100% { transform: translateX(0); }
        25%      { transform: translateX(-5px); }
        75%      { transform: translateX(5px); }
    }

    .alert svg { flex-shrink: 0; margin-top: 1px; }

    .field { margin-bottom: 16px; }

    .field label {
        display: block;
        margin-bottom: 7px;
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 1.2px;
        text-transform: uppercase;
        color: var(--muted);
    }

    .input-wrap { position: relative; }

    .input-wrap > svg {
        position: absolute;
        left: 13px;
        top: 50%;
        transform: translateY(-50%);
        color: var(--muted);
        pointer-events: none;
        transition: color .2s;
    }

    input[type="text"], input[type="password"] {
        width: 100%;
        padding: 12px 14px 12px 42px;
        font-size: 14.5px;
        font-family: inherit;
        color: var(--text);
        background: rgba(3, 6, 18, .8);
        border: 1px solid rgba(120, 150, 180, .16);
        border-radius: 11px;
        outline: none;
        transition: border-color .18s, box-shadow .18s, background .18s;
    }

    input::placeholder { color: #4e5c6e; }

    input:focus {
        border-color: rgba(77, 255, 158, .55);
        background: rgba(3, 6, 18, .95);
        box-shadow: 0 0 0 3px rgba(77, 255, 158, .12);
    }

    .input-wrap:focus-within > svg { color: var(--neon); }

    .toggle {
        position: absolute;
        right: 7px;
        top: 50%;
        transform: translateY(-50%);
        padding: 8px;
        border: 0;
        border-radius: 8px;
        background: transparent;
        color: var(--muted);
        cursor: pointer;
        display: flex;
        transition: color .15s, background .15s;
    }

    .toggle:hover { color: var(--neon); background: rgba(77,255,158,.09); }

    .btn {
        width: 100%;
        margin-top: 6px;
        padding: 13px 16px;
        font-size: 14.5px;
        font-weight: 700;
        font-family: inherit;
        letter-spacing: .5px;
        color: #04120a;
        background: linear-gradient(135deg, var(--neon-soft), var(--neon) 55%, #29c97e);
        border: 0;
        border-radius: 11px;
        cursor: pointer;
        transition: transform .12s, box-shadow .2s, filter .18s;
        box-shadow: 0 8px 24px rgba(77, 255, 158, .22);
        position: relative;
        overflow: hidden;
    }

    .btn::after {
        content: '';
        position: absolute;
        top: 0; left: -120%;
        width: 60%; height: 100%;
        background: linear-gradient(90deg, transparent, rgba(255,255,255,.45), transparent);
        animation: sheen 3.6s ease-in-out infinite;
    }

    @keyframes sheen {
        0%, 70%  { left: -120%; }
        100%     { left: 130%; }
    }

    .btn:hover { filter: brightness(1.08); box-shadow: 0 10px 30px rgba(77,255,158,.34); }
    .btn:active { transform: translateY(1px); }
    .btn:disabled { opacity: .55; cursor: wait; }

    .meta {
        margin-top: 20px;
        padding-top: 16px;
        border-top: 1px solid rgba(120, 150, 180, .12);
        display: flex;
        align-items: center;
        justify-content: space-between;
        font-size: 12px;
        color: var(--muted);
    }

    .meta a { color: var(--neon); text-decoration: none; font-weight: 600; }
    .meta a:hover { text-decoration: underline; }

    .foot {
        margin-top: 18px;
        text-align: center;
        font-size: 11.5px;
        color: #566274;
    }

    @media (prefers-reduced-motion: reduce) {
        *, *::before, *::after {
            animation-duration: .01ms !important;
            animation-iteration-count: 1 !important;
            transition-duration: .01ms !important;
        }
    }

    @media (max-width: 480px) {
        .card { padding: 22px; }
    }

    /* Kisa ekranlarda markayi ve alt bilgiyi gizle */
    @media (max-height: 620px) {
        body { padding: clamp(10px, 2.5vh, 20px) 20px; }
        .brand { margin-bottom: 10px; }
        .brand-mark { font-size: clamp(22px, 5vw, 30px); }
        .brand-sub { display: none; }
        .live-badge { display: none; }
        .foot { display: none; }
        .card { padding: 18px; border-radius: 15px; }
        .field { margin-bottom: 11px; }
        .field label { margin-bottom: 5px; }
        input[type="text"], input[type="password"] { padding: 10px 14px 10px 40px; }
        .btn { margin-top: 2px; padding: 11px 16px; }
        .meta { margin-top: 13px; padding-top: 11px; }
        .alert { margin-bottom: 13px; padding: 10px 12px; }
    }

    /* Cok kisa ekranlar (yatay telefon, 400px ve alti) */
    @media (max-height: 430px) {
        body { padding: 8px 16px; }
        .brand { margin-bottom: 7px; }
        .brand-mark { font-size: 21px; letter-spacing: 1.5px; }
        .card { padding: 14px; }
        .field { margin-bottom: 8px; }
        .field label { font-size: 10px; margin-bottom: 4px; }
        input[type="text"], input[type="password"] { padding: 8px 12px 8px 38px; font-size: 13.5px; }
        .btn { padding: 9px 14px; font-size: 13.5px; }
        .meta { margin-top: 10px; padding-top: 9px; font-size: 11px; }
    }
</style>
</head>
<body>
<!-- arka plan -->
<div class="bg-fallback"></div>
<video class="bg-video" autoplay muted loop playsinline preload="auto"
       poster="/assets/conqueror.svg" aria-hidden="true">
    <source src="/assets/media/conqueror.mp4" type="video/mp4">
</video>
<div class="bg-veil"></div>

<div class="wrap">
    <div class="brand">
        <div class="brand-mark"><?= htmlspecialchars($brand, ENT_QUOTES, 'UTF-8') ?></div>
        <div class="brand-sub">BTC Grid Trading Bot</div>
        <span class="live-badge"><span class="live-dot"></span>Canlı Sistem</span>
    </div>

    <div class="card">
        <?php if ($error !== ''): ?>
        <div class="alert" role="alert">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                <circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>
            </svg>
            <span><?= htmlspecialchars($error, ENT_QUOTES, 'UTF-8') ?></span>
        </div>
        <?php endif; ?>

        <form method="post" action="/login.php?next=<?= urlencode($next) ?>"
              autocomplete="on" id="loginForm">
            <input type="hidden" name="csrf" value="<?= htmlspecialchars($csrf, ENT_QUOTES, 'UTF-8') ?>">

            <div class="field">
                <label for="username">Kullanıcı Adı</label>
                <div class="input-wrap">
                    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                        <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>
                    </svg>
                    <input type="text" id="username" name="username" placeholder="Kullanıcı adınızı girin"
                           value="<?= htmlspecialchars((string) ($_POST['username'] ?? ''), ENT_QUOTES, 'UTF-8') ?>"
                           required autofocus autocomplete="username" maxlength="64">
                </div>
            </div>

            <div class="field">
                <label for="password">Şifre</label>
                <div class="input-wrap">
                    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                        <rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>
                    </svg>
                    <input type="password" id="password" name="password" placeholder="Şifrenizi girin"
                           required autocomplete="current-password" maxlength="256">
                    <button type="button" class="toggle" id="togglePw" aria-label="Şifreyi göster">
                        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                            <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>
                        </svg>
                    </button>
                </div>
            </div>

            <button type="submit" class="btn" id="submitBtn">GİRİŞ YAP</button>
        </form>

        <div class="meta">
            <span>Güvenli oturum · SSL</span>
            <a href="/api/health">Sağlık durumu</a>
        </div>
    </div>

    <p class="foot">Bu panel yetkili kullanıcılara açıktır.</p>
</div>

<script>
(function () {
    var toggle = document.getElementById('togglePw');
    var pw = document.getElementById('password');
    if (toggle && pw) {
        toggle.addEventListener('click', function () {
            var show = pw.type === 'password';
            pw.type = show ? 'text' : 'password';
            toggle.setAttribute('aria-label', show ? 'Şifreyi gizle' : 'Şifreyi göster');
            pw.focus();
        });
    }

    // Cift gonderimi engelle
    var form = document.getElementById('loginForm');
    var btn = document.getElementById('submitBtn');
    if (form && btn) {
        form.addEventListener('submit', function () {
            btn.disabled = true;
            btn.textContent = 'GİRİLİYOR...';
        });
    }

    // Video autoplay engellenirse poster gosterilir
    var video = document.querySelector('.bg-video');
    if (video) {
        video.addEventListener('error', function () {
            video.style.display = 'none';
        });
        var play = video.play();
        if (play && typeof play.catch === 'function') {
            play.catch(function () { /* poster zaten gorunur */ });
        }
    }
})();
</script>
</body>
</html>
