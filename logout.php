<?php
/**
 * ============================================
 * BTC Trading Bot - Oturum Kapatma
 * ============================================
 */
declare(strict_types=1);

require __DIR__ . '/inc/auth.php';

auth_logout();

header('Location: /login.php');
exit;
