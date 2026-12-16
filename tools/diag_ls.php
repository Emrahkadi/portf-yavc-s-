<?php
// Geçici tanı scripti: public_html yapısını listeler ve kendini siler.
header('Content-Type: text/plain; charset=utf-8');

$base = __DIR__;
$out = [];

function walk($dir, $prefix, &$out, $depth = 0)
{
    if ($depth > 3) {
        return;
    }
    $items = @scandir($dir);
    if ($items === false) {
        $out[] = $prefix . '  [OKUNAMADI]';
        return;
    }
    foreach ($items as $item) {
        if ($item === '.' || $item === '..') {
            continue;
        }
        $full = $dir . '/' . $item;
        $isDir = is_dir($full);
        $size = $isDir ? '-' : number_format(@filesize($full));
        $out[] = $prefix . ($isDir ? '[D] ' : '    ') . $item . '  (' . $size . ')';
        if ($isDir) {
            walk($full, $prefix . '   ', $out, $depth + 1);
        }
    }
}

walk($base, '', $out);

echo "=== public_html ===\n";
echo implode("\n", $out);
echo "\n\n=== kontrol ===\n";
foreach ([
    '/app/dashboard/static/media',
    '/app/dashboard/static/media/conqueror.mp4',
    '/app/dashboard/static/conqueror.svg',
    '/app/dashboard/static/chart.umd.min.js',
] as $rel) {
    $p = $base . $rel;
    echo str_pad($rel, 52) . (file_exists($p) ? 'VAR' : 'YOK')
        . (is_dir($p) ? ' (dizin)' : '')
        . "\n";
}

// Kendini sil
@unlink(__FILE__);
echo "\n[diagnostic script silindi]\n";
