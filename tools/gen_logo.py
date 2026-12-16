"""
CONQUEROR arka plan SVG ureteci.

Orijinal gorsele birebir sadik kalir:
  - koyu lacivert arka plan + ince grid
  - ust ortada boynuzlu boga kafasi
  - altta "CONQUEROR" neon yesil yazisi (italic, eik)
  - sol altta ve sag ustta yukselen mum grafigi + trend cizgisi
  - sag ustte yukari ok

Tek fark: mumlar ANIMASYONLUDUR (sira siraya belirir, hafif salinir)
ve yazi / ok neon parlamasi yapar.

Calistirma: python tools/gen_logo.py
"""
import math
import os
import random

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   'app', 'dashboard', 'static', 'conqueror.svg')

W, H = 1520, 760

# --- Orijinal palet ---
BG_TOP = '#080a24'
BG_BOT = '#03040f'
GRID = '#141a45'
NEON = '#4dff9e'
NEON_SOFT = '#7effc0'
BULL_TOP = '#12403d'
BULL_BOT = '#04191c'
HORN_TOP = '#124a46'
HORN_BOT = '#05201f'


# ------------------------------------------------------------------ mumlar
def candle_series(x_start, x_end, count, base_start, base_end,
                  height_min, height_max, seed):
    """Yukselen trend uzerinde mum serisi uretir"""
    rnd = random.Random(seed)
    out = []
    step = (x_end - x_start) / max(1, count - 1)
    for i in range(count):
        t = i / max(1, count - 1)
        x = x_start + i * step
        base = base_start + (base_end - base_start) * t
        noise = math.sin(i * 1.1) * 7 + rnd.uniform(-6, 6)
        center = base + noise
        h = rnd.uniform(height_min, height_max)
        up = rnd.random() < 0.55
        out.append({'x': x, 'top': center - h, 'bottom': center + h * 0.85,
                    'up': up, 'i': i})
    return out


def candles_markup(series, delay_base=0.0, delay_step=0.055):
    """Mum govde + fitil + animasyon gecikmeleri"""
    parts = []
    for c in series:
        d = delay_base + c['i'] * delay_step
        color = NEON if c['up'] else '#1f7d5c'
        w = 5.0
        h = max(3.0, c['bottom'] - c['top'])
        parts.append(
            '<line class="wick" x1="{x:.1f}" y1="{t1:.1f}" x2="{x:.1f}" '
            'y2="{t2:.1f}" stroke="{col}" stroke-width="1.4" '
            'style="animation-delay:{d:.3f}s"/>'.format(
                x=c['x'], t1=c['top'] - 5, t2=c['bottom'] + 5, col=color, d=d))
        parts.append(
            '<rect class="candle" x="{x:.1f}" y="{t1:.1f}" width="{w}" '
            'height="{h:.1f}" fill="{col}" '
            'style="animation-delay:{d:.3f}s;transform-origin:{ox:.1f}px {t1:.1f}px"/>'.format(
                x=c['x'] - w / 2, t1=c['top'], w=w, h=h, col=color,
                d=d, ox=c['x']))
    return '\n      '.join(parts)


def grid_markup(step=76):
    parts = []
    x = 0
    while x <= W:
        parts.append('<line x1="{0}" y1="0" x2="{0}" y2="{1}"/>'.format(x, H))
        x += step
    y = 0
    while y <= H:
        parts.append('<line x1="0" y1="{0}" x2="{1}" y2="{0}"/>'.format(y, W))
        y += step
    return '\n      '.join(parts)


# ------------------------------------------------------------------ svg
def build():
    left = candle_series(70, 690, 24, 640, 470, 11, 26, 7)
    right = candle_series(900, 1290, 15, 300, 196, 9, 21, 19)

    left_svg = candles_markup(left, 0.0, 0.055)
    right_svg = candles_markup(right, 0.35, 0.055)

    return '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}"
     width="{w}" height="{h}" preserveAspectRatio="xMidYMid slice"
     role="img" aria-label="Conqueror">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="0.35" y2="1">
      <stop offset="0%" stop-color="{bgt}"/>
      <stop offset="60%" stop-color="{bgt}" stop-opacity=".85"/>
      <stop offset="100%" stop-color="{bgb}"/>
    </linearGradient>

    <linearGradient id="neon" x1="0" y1="0" x2="1" y2="0.3">
      <stop offset="0%" stop-color="{neon}"/>
      <stop offset="35%" stop-color="{soft}"/>
      <stop offset="70%" stop-color="{neon}"/>
      <stop offset="100%" stop-color="#22b872"/>
    </linearGradient>

    <linearGradient id="horn" x1="0.5" y1="0" x2="0.5" y2="1">
      <stop offset="0%" stop-color="{ht}"/>
      <stop offset="100%" stop-color="{hb}"/>
    </linearGradient>

    <linearGradient id="head" x1="0.5" y1="0" x2="0.5" y2="1">
      <stop offset="0%" stop-color="{bt}"/>
      <stop offset="55%" stop-color="{bt}" stop-opacity=".92"/>
      <stop offset="100%" stop-color="{bb}"/>
    </linearGradient>

    <linearGradient id="shine" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#ffffff" stop-opacity="0"/>
      <stop offset="48%" stop-color="#eafff4" stop-opacity=".9"/>
      <stop offset="62%" stop-color="#ffffff" stop-opacity="0"/>
      <stop offset="100%" stop-color="#ffffff" stop-opacity="0"/>
    </linearGradient>

    <radialGradient id="vig" cx="50%" cy="42%" r="75%">
      <stop offset="50%" stop-color="#000000" stop-opacity="0"/>
      <stop offset="100%" stop-color="#000000" stop-opacity=".8"/>
    </radialGradient>

    <radialGradient id="halo" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="{neon}" stop-opacity=".22"/>
      <stop offset="100%" stop-color="{neon}" stop-opacity="0"/>
    </radialGradient>

    <filter id="glowText" x="-25%" y="-55%" width="150%" height="210%">
      <feGaussianBlur stdDeviation="10" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="b"/>
      <feMergeNode in="SourceGraphic"/></feMerge>
    </filter>

    <filter id="glowSoft" x="-50%" y="-50%" width="200%" height="200%">
      <feGaussianBlur stdDeviation="6" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>

    <clipPath id="wordClip">
      <rect id="wordClipRect" x="-260" y="0" width="300" height="{h}"/>
    </clipPath>
  </defs>

  <style>
    .grid line {{ stroke: {grid}; stroke-width: 1; opacity: .5; }}
    .grid {{ animation: gridPan 30s linear infinite; }}

    .candle {{ opacity: 0; transform-box: fill-box;
               animation: candleIn .55s cubic-bezier(.2,.85,.3,1.5) forwards,
                          candleFloat 3.4s ease-in-out infinite; }}
    .wick {{ opacity: 0;
             animation: candleIn .55s ease-out forwards,
                        candleFloat 3.4s ease-in-out infinite; }}

    .word {{ fill: url(#neon); filter: url(#glowText);
             animation: textBreath 4s ease-in-out infinite; }}
    .wordShine {{ fill: url(#shine); opacity: 0;
                  animation: sweep 6s ease-in-out infinite; }}

    .trend {{ fill: none; stroke: {neon}; stroke-width: 2.6;
              stroke-linecap: round; stroke-linejoin: round;
              stroke-dasharray: 1400; stroke-dashoffset: 1400;
              animation: draw 4.5s ease-out forwards; }}

    .arrow {{ transform-origin: 1420px 150px;
              animation: arrowPulse 2.8s ease-in-out infinite; }}
    .bull {{ animation: bullBreath 6s ease-in-out infinite; }}

    .scan {{ animation: scan 8s linear infinite; }}

    @keyframes candleIn {{
      0%   {{ opacity: 0; transform: scaleY(.1); }}
      70%  {{ opacity: 1; transform: scaleY(1.05); }}
      100% {{ opacity: 1; transform: scaleY(1); }}
    }}
    @keyframes candleFloat {{
      0%, 100% {{ transform: translateY(0) scaleY(1); }}
      50%      {{ transform: translateY(-2.5px) scaleY(1); }}
    }}
    @keyframes gridPan {{
      0%   {{ transform: translate(0,0); }}
      100% {{ transform: translate(-76px,-76px); }}
    }}
    @keyframes textBreath {{
      0%, 100% {{ opacity: 1; }}
      50%      {{ opacity: .9; }}
    }}
    @keyframes sweep {{
      0%, 60%  {{ transform: translateX(0); opacity: 0; }}
      66%      {{ opacity: .8; }}
      86%,100% {{ transform: translateX(2000px); opacity: 0; }}
    }}
    @keyframes draw {{
      0%   {{ stroke-dashoffset: 1400; }}
      100% {{ stroke-dashoffset: 0; }}
    }}
    @keyframes arrowPulse {{
      0%, 100% {{ transform: scale(1); opacity: .95; }}
      50%      {{ transform: scale(1.08); opacity: 1; }}
    }}
    @keyframes bullBreath {{
      0%, 100% {{ opacity: .95; }}
      50%      {{ opacity: 1; }}
    }}
    @keyframes scan {{
      0%   {{ transform: translateY(-140px); opacity: 0; }}
      15%  {{ opacity: .35; }}
      85%  {{ opacity: .35; }}
      100% {{ transform: translateY(900px); opacity: 0; }}
    }}
  </style>

  <!-- zemin -->
  <rect width="{w}" height="{h}" fill="url(#bg)"/>
  <g class="grid">
      {grid}
  </g>

  <!-- yesil hale -->
  <ellipse cx="760" cy="330" rx="700" ry="330" fill="url(#halo)"/>

  <!-- sol alt trend cizgisi -->
  <path class="trend" d="M40 660 L250 585 L420 520 L560 452 L700 396"/>

  <!-- sol alt mumlar -->
  <g opacity=".8">
    {left_candles}
  </g>

  <!-- sag ust trend + ok -->
  <path class="trend" style="animation-delay:.5s"
        d="M900 300 L1050 268 L1180 226 L1290 196"/>
  <g class="arrow" filter="url(#glowSoft)">
    <path d="M1290 196 L1330 236 L1366 200 L1412 158"
          fill="none" stroke="{neon}" stroke-width="9"
          stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M1372 128 L1432 138 L1422 198 Z" fill="{neon}"/>
  </g>

  <!-- sag ust mumlar -->
  <g opacity=".8">
    {right_candles}
  </g>

  <!-- tarama cizgisi -->
  <rect class="scan" x="0" y="0" width="{w}" height="2" fill="url(#shine)"/>

  <!-- BOGA (ust ortada) -->
  <g class="bull">
    <path d="M622 254 C502 224 424 146 398 48
             C432 122 508 180 648 208 C660 226 648 248 622 254 Z"
          fill="url(#horn)"/>
    <path d="M898 254 C1018 224 1096 146 1122 48
             C1088 122 1012 180 872 208 C860 226 872 248 898 254 Z"
          fill="url(#horn)"/>
    <path d="M760 196 C702 196 646 210 606 236
             C528 252 486 296 486 328
             C486 364 508 392 540 406
             C574 420 600 422 628 416
             C668 442 700 458 712 466
             L808 466
             C820 458 852 442 892 416
             C920 422 946 420 980 406
             C1012 392 1034 364 1034 328
             C1034 296 992 252 914 236
             C874 210 818 196 760 196 Z"
          fill="url(#head)"/>
    <path d="M548 348 L648 312 L572 352 L634 330 Z" fill="#000" opacity=".62"/>
    <path d="M972 348 L872 312 L948 352 L886 330 Z" fill="#000" opacity=".62"/>
    <path d="M698 400 C728 384 792 384 822 400
             C814 444 792 458 760 458 C728 458 706 444 698 400 Z"
          fill="#02100f" opacity=".82"/>
    <path d="M716 412 L746 420 L714 428 Z" fill="#000" opacity=".72"/>
    <path d="M804 412 L774 420 L806 428 Z" fill="#000" opacity=".72"/>
  </g>

  <!-- CONQUEROR yazisi -->
  <g transform="translate(112,0) skewX(-12)">
    <text class="word" x="760" y="520"
          font-family="'Segoe UI Black','Arial Black',Impact,'Anton',sans-serif"
          font-size="176" font-weight="900" font-style="italic"
          letter-spacing="1" text-anchor="middle">CONQUEROR</text>
    <text class="wordShine" x="760" y="520"
          font-family="'Segoe UI Black','Arial Black',Impact,'Anton',sans-serif"
          font-size="176" font-weight="900" font-style="italic"
          letter-spacing="1" text-anchor="middle"
          clip-path="url(#wordClip)">CONQUEROR</text>
  </g>

  <!-- vinyet -->
  <rect width="{w}" height="{h}" fill="url(#vig)"/>
</svg>
'''.format(w=W, h=H, bgt=BG_TOP, bgb=BG_BOT, grid=GRID,
           neon=NEON, soft=NEON_SOFT,
           ht=HORN_TOP, hb=HORN_BOT, bt=BULL_TOP, bb=BULL_BOT,
           grid_svg=grid_markup(),
           left_candles=left_svg, right_candles=right_svg)


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    svg = build()
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write(svg)
    print('Yazildi: {0} ({1} byte)'.format(OUT, len(svg.encode('utf-8'))))

    import xml.etree.ElementTree as ET
    ET.parse(OUT)
    print('SVG XML gecerli')


if __name__ == '__main__':
    main()
