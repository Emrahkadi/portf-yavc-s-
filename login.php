<?php
/**
 * ============================================
 * BTC Trading Bot - Giris Sayfasi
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

$lockout = auth_lockout_seconds();
if ($lockout > 0) {
    $error = 'Cok fazla basarisiz deneme. Lutfen ' . $lockout . ' saniye bekleyin.';
}

// POST - giris islemi
if ($_SERVER['REQUEST_METHOD'] === 'POST') {
    if (!auth_verify_csrf($_POST['csrf'] ?? null)) {
        $error = 'Guvenlik dogrulama basarisiz. Lutfen tekrar deneyin.';
    } elseif (auth_lockout_seconds() > 0) {
        $error = 'Cok fazla basarisiz deneme. Lutfen ' . auth_lockout_seconds() . ' saniye bekleyin.';
    } else {
        $username = trim((string) ($_POST['username'] ?? ''));
        $password = (string) ($_POST['password'] ?? '');

        if ($username === '' || $password === '') {
            $error = 'Kullanici adi ve sifre gerekli.';
        } elseif (auth_login($username, $password)) {
            header('Location: ' . $next);
            exit;
        } else {
            $error = 'Kullanici adi veya sifre hatali.';
        }
    }
}

$csrf = auth_csrf_token();
?>
<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Giris - BTC Trading Bot</title>
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>&#128200;</text></svg>">
<style>
    * { margin: 0; padding: 0; box-sizing: border-box; }

    :root {
        --bg: #0a0e14;
        --bg-2: #0f141c;
        --card: #131a24;
        --border: #212c3a;
        --text: #e6edf3;
        --muted: #8b98a9;
        --accent: #f7931a;
        --accent-2: #ffb340;
        --danger: #f85149;
        --ok: #3fb950;
    }

    body {
        min-height: 100vh;
        display: flex;
        align-items: center;
        justify-content: center;
        padding: 24px;
        font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
        background:
            radial-gradient(ellipse 80% 60% at 50% -10%, rgba(247, 147, 26, 0.13), transparent),
            radial-gradient(ellipse 60% 50% at 90% 100%, rgba(31, 111, 235, 0.08), transparent),
            var(--bg);
        color: var(--text);
        position: relative;
        overflow: hidden;
    }

    /* Arka plan grid */
    body::before {
        content: '';
        position: fixed;
        inset: 0;
        background-image:
            linear-gradient(rgba(255,255,255,.022) 1px, transparent 1px),
            linear-gradient(90deg, rgba(255,255,255,.022) 1px, transparent 1px);
        background-size: 44px 44px;
        pointer-events: none;
        mask-image: radial-gradient(ellipse 70% 60% at 50% 45%, #000 40%, transparent 100%);
    }

    .wrap {
        width: 100%;
        max-width: 420px;
        position: relative;
        z-index: 1;
        animation: rise .55s cubic-bezier(.16,.84,.44,1) both;
    }

    @keyframes rise {
        from { opacity: 0; transform: translateY(22px); }
        to   { opacity: 1; transform: translateY(0); }
    }

    .brand {
        text-align: center;
        margin-bottom: 26px;
    }

    .logo {
        width: 74px;
        height: 74px;
        margin: 0 auto 16px;
        border-radius: 20px;
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: 38px;
        background: linear-gradient(145deg, rgba(247,147,26,.22), rgba(247,147,26,.05));
        border: 1px solid rgba(247,147,26,.35);
        box-shadow: 0 0 0 8px rgba(247,147,26,.04), 0 14px 34px rgba(0,0,0,.5);
    }

    .brand h1 {
        font-size: 23px;
        font-weight: 700;
        letter-spacing: -.4px;
    }

    .brand p {
        margin-top: 7px;
        font-size: 13.5px;
        color: var(--muted);
    }

    .brand .live {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        margin-top: 12px;
        padding: 5px 12px;
        border-radius: 999px;
        font-size: 11.5px;
        font-weight: 600;
        letter-spacing: .4px;
        text-transform: uppercase;
        color: var(--accent-2);
        background: rgba(247,147,26,.1);
        border: 1px solid rgba(247,147,26,.28);
    }

    .dot {
        width: 6px;
        height: 6px;
        border-radius: 50%;
        background: var(--accent);
        animation: pulse 1.9s ease-in-out infinite;
    }

    @keyframes pulse {
        0%, 100% { opacity: 1; box-shadow: 0 0 0 0 rgba(247,147,26,.5); }
        50%      { opacity: .55; box-shadow: 0 0 0 5px rgba(247,147,26,0); }
    }

    .card {
        background: linear-gradient(180deg, var(--card), var(--bg-2));
        border: 1px solid var(--border);
        border-radius: 16px;
        padding: 30px;
        box-shadow: 0 22px 55px rgba(0,0,0,.55);
    }

    .alert {
        display: flex;
        align-items: flex-start;
        gap: 10px;
        padding: 12px 14px;
        margin-bottom: 20px;
        border-radius: 10px;
        font-size: 13.5px;
        line-height: 1.45;
        background: rgba(248,81,73,.1);
        border: 1px solid rgba(248,81,73,.32);
        color: #ffb4ae;
    }

    .alert svg { flex-shrink: 0; margin-top: 1px; }

    .field { margin-bottom: 17px; }

    .field label {
        display: block;
        margin-bottom: 8px;
        font-size: 12px;
        font-weight: 600;
        letter-spacing: .5px;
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
    }

    input[type="text"], input[type="password"] {
        width: 100%;
        padding: 12px 14px 12px 42px;
        font-size: 14.5px;
        font-family: inherit;
        color: var(--text);
        background: #0b1119;
        border: 1px solid var(--border);
        border-radius: 10px;
        outline: none;
        transition: border-color .18s, box-shadow .18s, background .18s;
    }

    input::placeholder { color: #55606f; }

    input[type="text"]:focus, input[type="password"]:focus {
        border-color: rgba(247,147,26,.6);
        background: #0d141d;
        box-shadow: 0 0 0 3px rgba(247,147,26,.13);
    }

    .toggle {
        position: absolute;
        right: 8px;
        top: 50%;
        transform: translateY(-50%);
        padding: 7px;
        border: 0;
        border-radius: 7px;
        background: transparent;
        color: var(--muted);
        cursor: pointer;
        display: flex;
        transition: color .15s, background .15s;
    }

    .toggle:hover { color: var(--text); background: rgba(255,255,255,.06); }

    .btn {
        width: 100%;
        margin-top: 6px;
        padding: 13px 16px;
        font-size: 15px;
        font-weight: 650;
        font-family: inherit;
        color: #1c1206;
        background: linear-gradient(135deg, var(--accent-2), var(--accent));
        border: 0;
        border-radius: 10px;
        cursor: pointer;
        transition: transform .12s, box-shadow .18s, filter .18s;
        box-shadow: 0 8px 22px rgba(247,147,26,.24);
    }

    .btn:hover { filter: brightness(1.07); box-shadow: 0 10px 28px rgba(247,147,26,.34); }
    .btn:active { transform: translateY(1px); }

    .meta {
        margin-top: 22px;
        padding-top: 18px;
        border-top: 1px solid var(--border);
        display: flex;
        align-items: center;
        justify-content: space-between;
        font-size: 12.5px;
        color: var(--muted);
    }

    .meta a {
        color: var(--accent-2);
        text-decoration: none;
        font-weight: 600;
    }

    .meta a:hover { text-decoration: underline; }

    .foot {
        margin-top: 22px;
        text-align: center;
        font-size: 12px;
        color: #5b6675;
    }
</style>
</head>
<body>
<div class="wrap">
    <div class="brand">
        <div class="logo">&#128200;</div>
        <h1>BTC Trading Bot</h1>
        <p>Trading dashboard paneline erisin</p>
        <span class="live"><span class="dot"></span>Canli Sistem</span>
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

        <form method="post" action="/login.php?next=<?= urlencode($next) ?>" autocomplete="on">
            <input type="hidden" name="csrf" value="<?= htmlspecialchars($csrf, ENT_QUOTES, 'UTF-8') ?>">

            <div class="field">
                <label for="username">Kullanici Adi</label>
                <div class="input-wrap">
                    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                        <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>
                    </svg>
                    <input type="text" id="username" name="username" placeholder="Kullanici adinizi girin"
                           value="<?= htmlspecialchars((string) ($_POST['username'] ?? ''), ENT_QUOTES, 'UTF-8') ?>"
                           required autofocus autocomplete="username">
                </div>
            </div>

            <div class="field">
                <label for="password">Sifre</label>
                <div class="input-wrap">
                    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                        <rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>
                    </svg>
                    <input type="password" id="password" name="password" placeholder="Sifrenizi girin"
                           required autocomplete="current-password">
                    <button type="button" class="toggle" id="togglePw" aria-label="Sifreyi goster">
                        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                            <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>
                        </svg>
                    </button>
                </div>
            </div>

            <button type="submit" class="btn">Giris Yap</button>
        </form>

        <div class="meta">
            <span>Guvenli oturum &middot; SSL</span>
            <a href="/api/health">Saglik durumu</a>
        </div>
    </div>

    <p class="foot">Bu panel yetkili kullanicilara aciktir.</p>
</div>

<script>
(function () {
    var btn = document.getElementById('togglePw');
    var pw = document.getElementById('password');
    if (!btn || !pw) return;
    btn.addEventListener('click', function () {
        var show = pw.type === 'password';
        pw.type = show ? 'text' : 'password';
        btn.setAttribute('aria-label', show ? 'Sifreyi gizle' : 'Sifreyi goster');
        pw.focus();
    });
})();
</script>
</body>
</html>
