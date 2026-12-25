/**
 * Yuvarlak masanin 3 boyutlu sahnesi (three.js).
 *
 * Disariya verdigi tek islev: sahneKur(tuval, ajanlar, secenek). Veri ve konusma akisi
 * masa.js'tedir; burasi yalniz cizer: ada, masa, alti ajan, ekran, karar animasyonu.
 * Duran parcalar tek geometride toplanir (az cizim cagrisi). Yavas bilgisayarda
 * cozunurluk kendiliginden duser; sayfa gizliyken hicbir sey cizilmez.
 */
import * as T from '/assets/three.module.min.js';

const TAU = Math.PI * 2, DER = Math.PI / 180;
/** Ajanlarin masadaki yeri (derece; 0 = izleyiciye en yakin sandalye). */
const YER = { elif: 0, baran: 60, duru: 120, hasan: 180, mert: 240, kerem: 300 };
/** Giysi, kubbe ve sac renkleri. */
const TIP = {
    hasan: { giysi: 0x272a3a, kubbe: 0x33364a, sac: 0xb9b7b2, ten: 0xe0b08c },
    kerem: { giysi: 0xc27250, kubbe: 0xc27250, sac: 0x5a3f30, ten: 0xe8bb99 },
    elif: { giysi: 0xd0a352, kubbe: 0xd0a352, sac: 0x33241f, ten: 0xefc8a8 },
    baran: { giysi: 0x94414b, kubbe: 0x94414b, sac: 0x231f21, ten: 0xd3a07c },
    duru: { giysi: 0x7d5a88, kubbe: 0x7d5a88, sac: 0x8f4a32, ten: 0xf2ceb2 },
    mert: { giysi: 0x3a7770, kubbe: 0x3a7770, sac: 0x7d5e42, ten: 0xe5b894 }
};
const BEYAZ = 0xf4ecdc, ALTIN = 0xcfa14a;
const ZEMIN = 0.16, OTUR = 3.05, MASA_R = 2.45, MASA_Y = 1.02;
const KARAR_RENK = { gir: 0x35d07f, girme: 0xff6b5e, tut: 0xffcf5c, kapat: 0xff9f43 };

const rnd = (() => {                    // her acilista ayni ada
    let s = 20261225;
    return () => {
        s = (s + 0x6D2B79F5) | 0;
        let t = Math.imul(s ^ (s >>> 15), 1 | s);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
})();
const yumusat = x => x < .5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
const kis = (x, a, b) => Math.min(b, Math.max(a, x));

/** Cok parcayi tek geometriye toplar. */
class Harman {
    constructor() { this.p = []; this.n = []; this.c = []; }

    /** o: x,y,z konum · rx,ry,rz donme · s / sx,sy,sz olcek · yumusak: yuvarlak golge · oyna: yuz basina ton farki */
    ekle(geo, renk, o = {}) {
        const g = geo.index ? geo.toNonIndexed() : geo;
        if (!o.yumusak) g.computeVertexNormals();
        const s = o.s || 1, m = new T.Matrix4().compose(
            new T.Vector3(o.x || 0, o.y || 0, o.z || 0),
            new T.Quaternion().setFromEuler(new T.Euler(o.rx || 0, o.ry || 0, o.rz || 0, o.sira || 'XYZ')),
            new T.Vector3(o.sx || s, o.sy || s, o.sz || s));
        if (o.m) m.premultiply(o.m);
        g.applyMatrix4(m);
        const c = new T.Color(renk), k = g.attributes.position.array, n = g.attributes.normal.array;
        const oyna = o.oyna === undefined ? .05 : o.oyna;
        for (let i = 0; i < k.length; i += 9) {
            const t = 1 + (rnd() - .5) * oyna * 2;
            for (let j = 0; j < 9; j++) { this.p.push(k[i + j]); this.n.push(n[i + j]); }
            for (let j = 0; j < 3; j++) this.c.push(c.r * t, c.g * t, c.b * t);
        }
        return this;
    }

    ag(malzeme, golge = true) {
        const g = new T.BufferGeometry();
        g.setAttribute('position', new T.Float32BufferAttribute(this.p, 3));
        g.setAttribute('normal', new T.Float32BufferAttribute(this.n, 3));
        g.setAttribute('color', new T.Float32BufferAttribute(this.c, 3));
        const a = new T.Mesh(g, malzeme);
        a.castShadow = golge;
        a.receiveShadow = true;
        return a;
    }
}

const silindir = (ust, alt, boy, n = 12, acik = false) => new T.CylinderGeometry(ust, alt, boy, n, 1, acik);
const kutu = (a, b, c) => new T.BoxGeometry(a, b, c);
const kure = (r, n = 12) => new T.SphereGeometry(r, n, Math.max(6, Math.round(n * .7)));
const kaya = (r, d = 1) => new T.IcosahedronGeometry(r, d);
const halka = (r, kalin, n = 64) => new T.TorusGeometry(r, kalin, 6, n);
/** Yuzleri ters cevirir: acik silindirin ic yuzu gorunsun. */
const ters = g => {
    const i = g.index.array;
    for (let j = 0; j < i.length; j += 3) [i[j], i[j + 1]] = [i[j + 1], i[j]];
    return g;
};

function dokuYap(en, boy, ciz) {
    const t = document.createElement('canvas');
    t.width = en;
    t.height = boy;
    const c = t.getContext('2d'), d = new T.CanvasTexture(t);
    d.colorSpace = T.SRGBColorSpace;
    d.anisotropy = 4;
    d.ciz = fn => { c.clearRect(0, 0, en, boy); fn(c, en, boy); d.needsUpdate = true; };
    d.ciz(ciz);
    return d;
}

function yuvar(c, x, y, w, h, r) {
    c.beginPath();
    if (c.roundRect) c.roundRect(x, y, w, h, r); else c.rect(x, y, w, h);
}

function sarmala(c, metin, en, satir) {
    const out = [];
    let s = '';
    for (const k of String(metin).split(/\s+/)) {
        if (s && c.measureText(s + ' ' + k).width > en) { out.push(s); s = k; } else s = s ? s + ' ' + k : k;
    }
    if (s) out.push(s);
    if (out.length > satir) out[satir - 1] += '…';
    return out.slice(0, satir);
}

function grafikCiz(c, v, x, y, w, h, renk, kalin) {
    if (!v || v.length < 2) return;
    const a = Math.min(...v), b = Math.max(...v), k = (b - a) || 1;
    const nx = i => x + w * i / (v.length - 1), ny = q => y + h - h * (q - a) / k;
    c.beginPath();
    v.forEach((q, i) => i ? c.lineTo(nx(i), ny(q)) : c.moveTo(nx(i), ny(q)));
    c.strokeStyle = renk;
    c.lineWidth = kalin;
    c.lineJoin = c.lineCap = 'round';
    c.stroke();
    c.lineTo(x + w, y + h);
    c.lineTo(x, y + h);
    c.closePath();
    const g = c.createLinearGradient(0, y, 0, y + h);
    g.addColorStop(0, renk + '66');
    g.addColorStop(1, renk + '00');
    c.fillStyle = g;
    c.fill();
    c.beginPath();
    c.arc(nx(v.length - 1), ny(v[v.length - 1]), kalin * 1.8, 0, TAU);
    c.fillStyle = '#fff';
    c.fill();
}

// ----------------------------------------------------------------------
// Ada
// ----------------------------------------------------------------------
const ADA_R = 11.7;

function zeminDokusu() {
    return dokuYap(2048, 2048, (c, en) => {
        const o = en / 2, br = o / ADA_R;                       // 1 birim kac piksel
        const g = c.createRadialGradient(o, o, 0, o, o, o);
        g.addColorStop(0, '#efdfc0');
        g.addColorStop(.55, '#e6d0a9');
        g.addColorStop(1, '#d8bd92');
        c.fillStyle = g;
        c.fillRect(0, 0, en, en);
        const bant = [2.4, 3.6, 4.7, 5.9, 7.2, 8.6, 9.9, 11.2, ADA_R];
        for (let b = 0; b < bant.length - 1; b++) {             // halka halka tas doseme
            const n = Math.round(bant[b + 1] * 4.4), kay = rnd() * TAU;
            for (let i = 0; i < n; i++) {
                const a = kay + i * TAU / n, t = rnd();
                c.beginPath();
                c.arc(o, o, bant[b + 1] * br, a, a + TAU / n);
                c.arc(o, o, bant[b] * br, a + TAU / n, a, true);
                c.closePath();
                c.fillStyle = t < .5 ? `rgba(120,80,30,${t * .13})` : `rgba(255,246,220,${(t - .5) * .3})`;
                c.fill();
                c.strokeStyle = 'rgba(135,98,52,.32)';
                c.lineWidth = 2.2;
                c.stroke();
            }
        }
        for (const [r, k] of [[4.7, 5], [7.2, 9], [9.9, 9], [11.2, 12]]) {
            c.beginPath();
            c.arc(o, o, r * br, 0, TAU);
            c.strokeStyle = '#a07a3c';
            c.lineWidth = k + 4;
            c.stroke();
            c.strokeStyle = '#d9b468';
            c.lineWidth = k - 2;
            c.stroke();
        }
        for (let i = 0; i < 12; i++) {                          // masanin altindaki yildiz
            const a = i * TAU / 12;
            c.beginPath();
            c.moveTo(o, o);
            c.lineTo(o + Math.sin(a - .13) * 1.4 * br, o + Math.cos(a - .13) * 1.4 * br);
            c.lineTo(o + Math.sin(a) * (i % 2 ? 2.6 : 3.4) * br, o + Math.cos(a) * (i % 2 ? 2.6 : 3.4) * br);
            c.closePath();
            c.fillStyle = i % 2 ? '#c8a672' : '#ae8350';
            c.fill();
        }
    });
}

function denizYap() {
    const g = new T.RingGeometry(6, 120, 96, 40);
    g.rotateX(-Math.PI / 2);
    const m = new T.ShaderMaterial({
        uniforms: { t: { value: 0 } },
        vertexShader: `
            uniform float t; varying vec2 p;
            void main() {
                vec3 q = position;
                q.y += sin(q.x * .55 + t * .9) * .05 + sin(q.z * .7 - t * .7) * .05 + sin((q.x + q.z) * .35 + t * .5) * .06;
                p = q.xz;
                gl_Position = projectionMatrix * modelViewMatrix * vec4(q, 1.);
            }`,
        fragmentShader: `
            uniform float t; varying vec2 p;
            float h(vec2 v) { return fract(sin(dot(v, vec2(127.1, 311.7))) * 43758.5453); }
            float n(vec2 v) {
                vec2 i = floor(v), f = fract(v); f = f * f * (3. - 2. * f);
                return mix(mix(h(i), h(i + vec2(1., 0.)), f.x), mix(h(i + vec2(0., 1.)), h(i + vec2(1., 1.)), f.x), f.y);
            }
            void main() {
                float d = length(p), u = d - 12.25, a = atan(p.y, p.x);
                vec3 sig = vec3(.03, .27, .3), derin = vec3(.008, .085, .125), sis = vec3(.12, .2, .22);
                vec3 c = mix(sig, derin, smoothstep(0., 15., u));
                c *= .86 + .3 * n(p * .35 + t * .06);
                c = mix(c, sis, smoothstep(26., 80., d));
                c += vec3(.14, .62, .56) * exp(-max(u, 0.) * .85) * (.75 + .25 * sin(t * .8 + a * 3.));
                float k = n(p * 1.6 + vec2(t * .22, -t * .17));
                float dalga = u - .55 - .4 * sin(t * .55) - k * .6;
                c = mix(c, vec3(.86, .98, .95), smoothstep(.16, 0., abs(dalga)) * .75);
                c = mix(c, vec3(.8, .97, .94), smoothstep(.35, 0., u - k * .3) * .6);
                float pir = smoothstep(.72, .95, n(vec2(p.x * 1.5 + t * .16, p.y * 9. - t * .3))) * n(p * .5 - t * .1);
                c += vec3(.8, .78, .6) * pir * .42 * smoothstep(.5, 4., u) * (1. - smoothstep(24., 60., d));
                gl_FragColor = vec4(c, 1.);
                #include <tonemapping_fragment>
                #include <colorspace_fragment>
            }`
    });
    const a = new T.Mesh(g, m);
    a.position.y = -.62;
    return a;
}

function agacEkle(h, x, z, tur, s = 1) {
    if (tur === 'selvi') {
        h.ekle(silindir(.06, .09, .4, 6), 0x6b4a2c, { x, y: .2, z });
        h.ekle(kaya(.5, 2), 0x44522c, { x, y: .3 + 1.25 * s, z, sx: .72 * s, sy: 2.4 * s, sz: .72 * s, ry: rnd() * 6, oyna: .12 });
        return;
    }
    const e = rnd() * TAU;
    h.ekle(silindir(.07, .13, 1.1 * s, 6), 0x7a5332, { x, y: .5 * s, z, rz: .12 * Math.cos(e), rx: .12 * Math.sin(e) });
    for (let i = 0; i < 4; i++) {
        const a = e + i * 1.7, r = i ? .42 * s : 0;
        h.ekle(kaya(.52 * s, 1), i % 2 ? 0x7d8446 : 0x8f9450,
            { x: x + Math.cos(a) * r, y: (1.28 + (i % 2) * .2) * s, z: z + Math.sin(a) * r, sy: .62, sx: 1, sz: 1, ry: a, oyna: .12 });
    }
}

function koskEkle(h, al, x, z, kubbe, bak, r = 1.45, boy = 1.75) {
    h.ekle(silindir(r + .28, r + .34, .16, 36), BEYAZ, { x, y: .08, z });
    al.ekle(halka(r + .29, .035), ALTIN, { x, y: .17, z, rx: Math.PI / 2 });
    const duvar = new T.CylinderGeometry(r - .1, r - .1, boy, 26, 1, true, bak + 1.05, TAU - 2.1);
    h.ekle(duvar, 0xefe3cd, { x, y: .16 + boy / 2, z });
    h.ekle(ters(new T.CylinderGeometry(r - .16, r - .16, boy, 26, 1, true, bak + 1.05, TAU - 2.1)), 0xcdb893, { x, y: .16 + boy / 2, z });
    for (let i = 0; i < 10; i++) {
        const a = bak + (i + .5) * TAU / 10;
        h.ekle(silindir(.075, .09, boy, 8), 0xfbf5e8, { x: x + Math.sin(a) * r, y: .16 + boy / 2, z: z + Math.cos(a) * r, yumusak: true });
        h.ekle(kutu(.22, .07, .22), BEYAZ, { x: x + Math.sin(a) * r, y: .16 + boy, z: z + Math.cos(a) * r, ry: a });
    }
    h.ekle(silindir(r + .2, r + .2, .16, 36), BEYAZ, { x, y: .27 + boy, z });
    al.ekle(halka(r + .2, .04), ALTIN, { x, y: .36 + boy, z, rx: Math.PI / 2 });
    h.ekle(new T.SphereGeometry(r + .1, 28, 10, 0, TAU, 0, Math.PI / 2), kubbe, { x, y: .35 + boy, z, sy: .82, sx: 1, sz: 1, yumusak: true, oyna: .03 });
    al.ekle(kure(.1, 10), ALTIN, { x, y: .35 + boy + (r + .1) * .82 + .07, z, yumusak: true });
    al.ekle(new T.ConeGeometry(.035, .34, 6), ALTIN, { x, y: .35 + boy + (r + .1) * .82 + .3, z });
}

function adaYap(sahne, genel, yaldiz) {
    const h = new Harman(), al = new Harman();
    const doku = zeminDokusu(), tasM = new T.MeshStandardMaterial({ map: doku, roughness: .92 });
    const yuz = (r, y) => {
        const g = new T.CircleGeometry(r, 96), uv = g.attributes.uv, k = g.attributes.position;
        for (let i = 0; i < uv.count; i++) uv.setXY(i, .5 + k.getX(i) / (2 * ADA_R), .5 + k.getY(i) / (2 * ADA_R));
        const a = new T.Mesh(g, tasM);
        a.rotation.x = -Math.PI / 2;
        a.position.y = y;
        a.receiveShadow = true;
        sahne.add(a);
    };
    yuz(ADA_R, 0);
    yuz(5.9, ZEMIN);
    h.ekle(silindir(ADA_R, ADA_R + .1, .34, 96, true), 0xf0e0c2, { y: -.17 });
    h.ekle(silindir(ADA_R + .55, ADA_R + .75, 1.2, 96), 0xc79d68, { y: -.9 });
    al.ekle(halka(ADA_R + .02, .055, 110), ALTIN, { y: 0, rx: Math.PI / 2 });
    h.ekle(silindir(5.9, 5.98, ZEMIN, 96, true), 0xf6ecd8, { y: ZEMIN / 2 });
    al.ekle(halka(5.9, .035, 110), ALTIN, { y: ZEMIN, rx: Math.PI / 2 });

    // Kosklar: on taraf acik kalir (iskele ve giris)
    for (const [k, a, r, boy] of [['hasan', 180, 1.7, 2.1], ['duru', 126, 1.4, 1.65], ['mert', 234, 1.4, 1.65],
        ['baran', 74, 1.4, 1.65], ['kerem', 286, 1.4, 1.65]]) {
        const x = Math.sin(a * DER) * 8.95, z = Math.cos(a * DER) * 8.95;
        koskEkle(h, al, x, z, TIP[k].kubbe, Math.atan2(-x, 18 - z), r, boy);
    }
    for (const a of [27, 48, 97, 108, 147, 158, 202, 213, 252, 263, 312, 333]) {
        agacEkle(h, Math.sin(a * DER) * 10.6, Math.cos(a * DER) * 10.6, 'selvi', .85 + rnd() * .3);
    }
    for (const a of [38, 100, 152, 208, 258, 322]) agacEkle(h, Math.sin(a * DER) * 9.2, Math.cos(a * DER) * 9.2, 'zeytin', .95 + rnd() * .2);
    for (let i = 0; i < 26; i++) {                              // saksi ve calilar
        const a = i * TAU / 26 + .12, r = 6.55 + (i % 2) * .25;
        if (Math.abs(Math.sin(a) * r) < .95 && Math.cos(a) > 0) continue;
        h.ekle(kaya(.17 + rnd() * .1, 1), i % 3 ? 0x71803f : 0x5d7038, { x: Math.sin(a) * r, y: .13, z: Math.cos(a) * r, oyna: .15 });
        if (i % 3 === 0) for (let j = 0; j < 3; j++) {
            h.ekle(kaya(.05, 0), [0xe07a5f, 0xf2cc8f, 0xc86b98][j], { x: Math.sin(a + j * .03 - .03) * (r - .12), y: .27, z: Math.cos(a + j * .03 - .03) * (r - .12) });
        }
    }
    for (let i = 0; i < 24; i++) {                              // altin direkler ve zincir
        const a = (i + .5) * TAU / 24, b = (i + 1.5) * TAU / 24, R = 6.02;
        const giris = q => Math.cos(q) > .97;
        const [ax, az, bx, bz] = [Math.sin(a) * R, Math.cos(a) * R, Math.sin(b) * R, Math.cos(b) * R];
        if (!giris(a)) {
            al.ekle(silindir(.028, .04, .52, 6), ALTIN, { x: ax, y: .26, z: az });
            al.ekle(kure(.062, 8), ALTIN, { x: ax, y: .55, z: az, yumusak: true });
        }
        if (!giris(a) && !giris(b)) {
            const e = new T.QuadraticBezierCurve3(new T.Vector3(ax, .47, az), new T.Vector3((ax + bx) / 2, .16, (az + bz) / 2), new T.Vector3(bx, .47, bz));
            al.ekle(new T.TubeGeometry(e, 6, .013, 4), 0xb98a35);
        }
    }
    // Giris taki ve iskele
    for (const y of [-1, 1]) {
        h.ekle(kutu(.42, 1.5, .42), BEYAZ, { x: y * 1.05, y: .75, z: 9.9 });
        al.ekle(kure(.13, 10), ALTIN, { x: y * 1.05, y: 1.68, z: 9.9, yumusak: true });
    }
    h.ekle(kutu(2.9, .3, .46), 0xf8f0e0, { y: 1.55, z: 9.9 });
    for (let i = 0; i < 13; i++) h.ekle(kutu(1.7, .07, .27), i % 2 ? 0xa87448 : 0x9a673d, { y: -.12, z: 11.95 + i * .3, oyna: .08 });
    for (const [x, z] of [[-.78, 12.6], [.78, 12.6], [-.78, 15.4], [.78, 15.4]]) h.ekle(silindir(.07, .07, 1.3, 6), 0x7b5230, { x, y: -.35, z });
    for (let i = 0; i < 9; i++) {
        const a = 1.1 + i * .62 + rnd() * .3, r = 13 + rnd() * 1.3;
        h.ekle(kaya(.3 + rnd() * .45, 0), 0xb08e66, { x: Math.sin(a) * r, y: -.62, z: Math.cos(a) * r, sy: .7, sx: 1, sz: 1.2, ry: a, oyna: .1 });
    }
    // Hasan'in koskunde adalet terazisi
    const tz = -8.95 + 1.05;
    al.ekle(silindir(.05, .07, 1.5, 8), ALTIN, { y: .95, z: tz });
    al.ekle(kutu(1.25, .05, .05), ALTIN, { y: 1.62, z: tz });
    for (const y of [-1, 1]) {
        al.ekle(new T.SphereGeometry(.24, 12, 6, 0, TAU, Math.PI / 2, Math.PI / 2), ALTIN, { x: y * .58, y: 1.2, z: tz, sy: .5, sx: 1, sz: 1, yumusak: true });
        al.ekle(new T.ConeGeometry(.23, .42, 3, 1, true), 0xb98a35, { x: y * .58, y: 1.41, z: tz });
    }
    sahne.add(h.ag(genel), al.ag(yaldiz));
}

// ----------------------------------------------------------------------
// Masa ve esyalar
// ----------------------------------------------------------------------
function masaYap(sahne, genel, yaldiz) {
    const h = new Harman(), al = new Harman(), Y = ZEMIN;
    h.ekle(silindir(.75, 1.15, .82, 28), 0x6e4425, { y: Y + .43 });
    h.ekle(silindir(1.35, 1.45, .08, 36), 0x5c381e, { y: Y + .04 });
    for (let i = 0; i < 48; i++) {                              // kama kama ahsap tabla
        const g = new T.RingGeometry(1.12, MASA_R, 1, 1, i * TAU / 48, TAU / 48 + .002);
        h.ekle(g, i % 2 ? 0x8a6147 : 0x7f573f, { y: Y + MASA_Y - .02, rx: -Math.PI / 2, oyna: .07 });
    }
    h.ekle(silindir(MASA_R + .03, MASA_R - .06, .13, 96, true), 0x6b452f, { y: Y + MASA_Y - .085 });
    h.ekle(new T.CircleGeometry(MASA_R, 64), 0x4e301a, { y: Y + MASA_Y - .15, rx: Math.PI / 2 });
    al.ekle(halka(MASA_R + .01, .035, 110), ALTIN, { y: Y + MASA_Y - .02, rx: Math.PI / 2 });
    al.ekle(halka(1.12, .03, 72), ALTIN, { y: Y + MASA_Y - .015, rx: Math.PI / 2 });
    h.ekle(new T.CircleGeometry(1.12, 64), 0x141a2e, { y: Y + MASA_Y - .018, rx: -Math.PI / 2, oyna: 0 });
    for (const [k, der] of Object.entries(YER)) {
        const m = new T.Matrix4().makeRotationY(der * DER + Math.PI);
        m.setPosition(Math.sin(der * DER) * OTUR, Y, Math.cos(der * DER) * OTUR);
        const p = o => Object.assign(o, { m }), t = TIP[k], bas = k === 'hasan';
        // Sandalye
        h.ekle(silindir(.34, .38, .05, 14), 0x3a3436, p({ y: .04 }));
        h.ekle(silindir(.05, .05, .42, 8), 0x55504e, p({ y: .26 }));
        h.ekle(silindir(.4, .36, .12, 18), bas ? 0x5a2a20 : t.giysi, p({ y: .52 }));
        const sb = bas ? 1.25 : .4, sy = bas ? 1.12 : .84, sr = bas ? 0x6b3b30 : 0x6a4a3a;
        h.ekle(new T.CylinderGeometry(.42, .4, sb, 14, 1, true, Math.PI - .85, 1.7), sr, p({ y: sy, z: .03 }));
        h.ekle(ters(new T.CylinderGeometry(.37, .35, sb, 14, 1, true, Math.PI - .85, 1.7)), 0x4a342c, p({ y: sy, z: .03 }));
        h.ekle(new T.RingGeometry(.37, .42, 14, 1, -Math.PI / 2 - .85, 1.7), sr, p({ y: sy + sb / 2, z: .03, rx: -Math.PI / 2, rz: Math.PI }));
        if (bas) for (const y of [-1, 1]) al.ekle(kure(.06, 8), ALTIN, p({ x: y * .33, y: 1.78, z: -.23, yumusak: true }));
        // Bacaklar
        for (const y of [-1, 1]) {
            h.ekle(silindir(.105, .115, .5, 8), bas ? 0x1d1e29 : 0x3b3f55, p({ x: y * .15, y: .66, z: .28, rx: Math.PI / 2 - .06 }));
            h.ekle(silindir(.08, .095, .52, 8), bas ? 0x1d1e29 : 0x3b3f55, p({ x: y * .15, y: .38, z: .52, rx: -.12 }));
            h.ekle(kutu(.15, .1, .28), bas ? 0x151515 : 0xf1ece2, p({ x: y * .15, y: .09, z: .58 }));
        }
        // Dizustu bilgisayar
        h.ekle(kutu(.56, .025, .36), 0xd9dbe0, p({ y: MASA_Y + .012, z: .93, oyna: 0 }));
        h.ekle(kutu(.5, .006, .2), 0x4b4f5c, p({ y: MASA_Y + .027, z: .89, oyna: 0 }));
        h.ekle(kutu(.58, .37, .022), 0xc9ccd3, p({ y: MASA_Y + .2, z: 1.165, rx: .24, oyna: 0 }));
        // Kagit ve kahve
        h.ekle(kutu(.24, .008, .32), 0xfdfaf2, p({ x: .5, y: MASA_Y + .006, z: .84, ry: .25, oyna: 0 }));
        h.ekle(silindir(.055, .045, .1, 12), k === 'duru' ? 0xe07a5f : 0xf7f3ea, p({ x: -.44, y: MASA_Y + .05, z: 1.02, yumusak: true }));
        h.ekle(silindir(.045, .045, .01, 12), 0x4a2a18, p({ x: -.44, y: MASA_Y + .1, z: 1.02 }));
        if (k === 'mert') for (let i = 0; i < 3; i++) for (let j = 0; j <= i + 1; j++) {
            al.ekle(silindir(.06, .06, .024, 14), ALTIN, p({ x: .36 + i * .14, y: MASA_Y + .02 + j * .026, z: 1.2 - i * .1 }));
        }
        if (k === 'duru') {
            for (let i = 0; i < 4; i++) h.ekle(kutu(.34, .02, .25), i % 2 ? 0xe9e2d2 : 0xf8f4ea, p({ x: .52, y: MASA_Y + .02 + i * .021, z: 1.18, ry: .3 + i * .13 }));
            h.ekle(kutu(.11, .012, .2), 0x20222c, p({ x: -.3, y: MASA_Y + .01, z: .78, ry: -.3 }));
        }
        if (bas) {
            h.ekle(silindir(.15, .17, .06, 18), 0x5e2f1b, p({ x: -.52, y: MASA_Y + .03, z: .8 }));
            al.ekle(halka(.155, .012, 24), ALTIN, p({ x: -.52, y: MASA_Y + .062, z: .8, rx: Math.PI / 2 }));
        }
    }
    sahne.add(h.ag(genel), al.ag(yaldiz));
}

// ----------------------------------------------------------------------
// Ajanlar
// ----------------------------------------------------------------------
function basYap(k, genel) {
    const h = new Harman(), t = TIP[k], S = { yumusak: true, oyna: .015 };
    const ek = (g, r, o) => h.ekle(g, r, Object.assign({}, S, o));
    ek(kure(.3, 20), t.ten, { sy: 1.02, sx: .97, sz: .97 });
    ek(silindir(.09, .1, .2, 10), t.ten, { y: -.32 });
    for (const y of [-1, 1]) ek(kure(.06, 8), t.ten, { x: y * .29, y: -.01, z: .01 });
    ek(kure(.035, 8), t.ten, { y: -.05, z: .3 });
    const tepe = (r, son, egim, o = {}) => ek(new T.SphereGeometry(r, 20, 12, 0, TAU, 0, Math.PI * son), t.sac, Object.assign({ rx: -egim, y: .015 }, o));
    const kas = (r = t.sac) => { for (const y of [-1, 1]) h.ekle(kutu(.09, .018, .02), r, { x: y * .105, y: .085, z: .285, rz: -y * .1, oyna: 0 }); };
    const gozluk = r => {
        for (const y of [-1, 1]) h.ekle(halka(.075, .011, 20), r, { x: y * .105, y: -.005, z: .3, oyna: 0 });
        h.ekle(kutu(.06, .014, .012), r, { y: .005, z: .312, oyna: 0 });
        for (const y of [-1, 1]) h.ekle(kutu(.012, .014, .3), r, { x: y * .275, y: .01, z: .16, ry: y * .32, oyna: 0 });
    };
    const sakal = r => {
        ek(new T.SphereGeometry(.305, 18, 8, -.35, Math.PI + .7, Math.PI * .6, Math.PI * .3), r, { sz: 1.02, sx: .99, sy: 1.04 });
        ek(kure(.09, 10), r, { y: -.105, z: .265, sx: 1.25, sy: .38, sz: .5 });
    };
    if (k === 'hasan') { tepe(.315, .42, .62, { sx: 1.03, sy: 1, sz: 1.04 }); kas(0x9c9a95); sakal(0xc9c6c0); }
    if (k === 'kerem') {
        tepe(.322, .47, .42);
        for (let i = 0; i < 5; i++) ek(kaya(.095, 1), t.sac, { x: -.17 + i * .085, y: .25 + (i % 2) * .02, z: .16, rz: i });
        kas();
        h.ekle(new T.TorusGeometry(.345, .026, 8, 24, Math.PI), 0x2c2f3b, { y: .0, oyna: 0, yumusak: true });
        for (const y of [-1, 1]) h.ekle(silindir(.1, .1, .07, 16), 0xf08a54, { x: y * .345, y: -.01, rz: Math.PI / 2, oyna: 0, yumusak: true });
    }
    if (k === 'elif') {
        tepe(.325, .49, .4);
        ek(kure(.3, 16), t.sac, { y: -.2, z: -.13, sx: 1.06, sy: 1.25, sz: .62 });
        for (const y of [-1, 1]) ek(kure(.11, 10), t.sac, { x: y * .265, y: -.18, z: .04, sx: .62, sy: 2.1, sz: 1 });
        kas();
        h.ekle(new T.TorusGeometry(.325, .02, 8, 24, Math.PI), 0xf2b33d, { y: .02, z: .05, rx: -.2, oyna: 0, yumusak: true });
    }
    if (k === 'baran') { tepe(.32, .47, .36); kas(); sakal(0x241f20); }
    if (k === 'duru') {
        tepe(.322, .49, .42);
        ek(kure(.15, 14), t.sac, { y: .36, z: -.1 });
        h.ekle(halka(.09, .02, 16), 0xf3cbab, { y: .28, z: -.08, rx: 1.3, oyna: 0 });
        for (const y of [-1, 1]) ek(kure(.09, 10), t.sac, { x: y * .27, y: -.02, z: .08, sx: .5, sy: 1.7, sz: .8 });
        kas();
        gozluk(0x3a2a4c);
    }
    if (k === 'mert') {
        tepe(.32, .46, .4);
        ek(kure(.16, 12), t.sac, { x: .1, y: .24, z: .13, sx: 1.35, sy: .55, sz: .9, rz: -.35 });
        kas();
        gozluk(0x23232b);
    }
    return h.ag(genel);
}

function govdeYap(k, genel) {
    const h = new Harman(), t = TIP[k], S = { yumusak: true, oyna: .02 };
    const ek = (g, r, o) => h.ekle(g, r, Object.assign({}, S, o));
    ek(silindir(.235, .275, .5, 16), t.giysi, { y: .86, sz: .8, sx: 1, sy: 1 });
    ek(kure(.25, 14), t.giysi, { y: 1.09, sx: 1.08, sy: .55, sz: .82 });
    ek(kure(.275, 14), t.giysi, { y: .64, sx: 1, sy: .5, sz: .82 });
    if (k === 'hasan' || k === 'mert') {                        // gomlek, kravat, yaka
        h.ekle(kutu(.17, .36, .03), 0xfaf6ee, { y: .99, z: .19, rx: -.06, oyna: 0 });
        h.ekle(kutu(.05, .3, .02), k === 'hasan' ? 0xb03a2e : 0x2c8f7f, { y: .98, z: .212, rx: -.06, oyna: 0 });
        for (const y of [-1, 1]) h.ekle(kutu(.075, .32, .025), k === 'hasan' ? 0x181923 : 0x174f49, { x: y * .105, y: 1.0, z: .197, rz: -y * .25, rx: -.06, oyna: 0 });
    }
    if (k === 'hasan') h.ekle(kutu(.06, .04, .012), ALTIN, { x: .155, y: 1.05, z: .19, oyna: 0 });
    if (k === 'kerem') {                                        // kapusonlu
        ek(new T.TorusGeometry(.17, .06, 8, 18), t.giysi, { y: 1.17, z: -.03, rx: 1.35 });
        for (const y of [-1, 1]) h.ekle(silindir(.011, .011, .2, 6), 0xfaf6ee, { x: y * .055, y: 1.0, z: .215, oyna: 0 });
    }
    if (k === 'elif') ek(new T.TorusGeometry(.125, .032, 8, 18), 0xfaf6ee, { y: 1.19, rx: 1.45 });
    if (k === 'baran') for (const y of [0, 1, 2]) h.ekle(kutu(.4, .025, .02), 0xb9545c, { y: .84 + y * .11, z: .2 + y * .001, rx: -.06, oyna: 0 });
    if (k === 'duru') {
        ek(new T.TorusGeometry(.15, .05, 8, 18), 0xf2cc8f, { y: 1.18, rx: 1.4 });
        ek(kure(.06, 8), 0xf2cc8f, { x: .1, y: 1.05, z: .2, sy: 2, sx: 1, sz: .5 });
    }
    return h.ag(genel);
}

const L1 = .4, L2 = .42;

function ajanYap(k, sahne, genel) {
    const der = YER[k] * DER, g = new T.Group();
    g.position.set(Math.sin(der) * OTUR, ZEMIN, Math.cos(der) * OTUR);
    g.rotation.y = der + Math.PI;                               // yuzu masaya donuk
    const govde = new T.Group(), boyun = new T.Group(), bas = basYap(k, genel);
    boyun.position.set(0, 1.52, .01);
    boyun.add(bas);
    const kara = new T.MeshBasicMaterial({ color: 0x1b1512 }), goz = new T.Group();
    for (const y of [-1, 1]) {
        const a = new T.Mesh(kure(.034, 8), kara), p = new T.Mesh(kure(.011, 6), new T.MeshBasicMaterial({ color: 0xffffff }));
        a.scale.set(.85, 1.25, .5);
        a.position.set(y * .105, 0, .283);
        p.position.set(y * .105 + .012, .016, .302);
        goz.add(a, p);
    }
    const agiz = new T.Mesh(kure(.05, 10), new T.MeshBasicMaterial({ color: 0x7c2f2a }));
    agiz.position.set(0, -.135, .272);
    boyun.add(goz, agiz);
    govde.add(govdeYap(k, genel), boyun);
    g.add(govde);
    sahne.add(g);
    return {
        k, g, govde, boyun, goz, agiz, der, yon: 0, egim: 0, bak: null, konusuyor: 0, guc: 0, kirp: rnd() * 4, poz: 'yaz', degis: 3 + rnd() * 8,
        faz: rnd() * 10, el: [new T.Vector3(.13, 1.06, .84), new T.Vector3(-.13, 1.06, .84)], oy: null,
        tepe: new T.Vector3(g.position.x, ZEMIN + 2.12, g.position.z), yuz: new T.Vector3(g.position.x, ZEMIN + 1.52, g.position.z)
    };
}

/** Yelpaze: alti renkli kanattan kubbe. Acilinca kanatlar kendi kuresi boyunca yere kayar. */
function kubbeYap(sahne, yaldiz) {
    const R = 5.3, g = new T.Group(), kanat = [];
    for (const [k, der] of Object.entries(YER)) {
        const orta = der * DER, p = new T.Group();
        const a = new T.Mesh(new T.SphereGeometry(R, 12, 14, Math.PI / 2 + orta - Math.PI + Math.PI / 6 * 5, Math.PI / 3, 0, Math.PI / 2),
            new T.MeshStandardMaterial({ color: TIP[k].kubbe, roughness: .55, side: T.DoubleSide, flatShading: true }));
        a.castShadow = true;
        const al = new Harman();
        for (const y of [-1, 1]) {
            const e = [];
            for (let i = 0; i <= 12; i++) {
                const t = i / 12 * Math.PI / 2, f = orta + y * Math.PI / 6;
                e.push(new T.Vector3(Math.sin(t) * Math.sin(f), Math.cos(t), Math.sin(t) * Math.cos(f)).multiplyScalar(R + .03));
            }
            al.ekle(new T.TubeGeometry(new T.CatmullRomCurve3(e), 14, .055, 6), ALTIN);
        }
        p.add(a, al.ag(yaldiz));
        g.add(p);
        kanat.push({ p, eksen: new T.Vector3(Math.cos(orta), 0, -Math.sin(orta)) });
    }
    g.position.y = ZEMIN;
    sahne.add(g);
    return { g, kanat };
}

// ----------------------------------------------------------------------
/**
 * tuval: canvas · ajanlar: [{id, renk}] · secenek: {sakin: hareket azaltma, kare: her cizimde cagrilir}
 */
export function sahneKur(tuval, ajanlar, secenek = {}) {
    const cizer = new T.WebGLRenderer({ canvas: tuval, antialias: true });
    cizer.shadowMap.enabled = true;
    cizer.shadowMap.type = T.PCFSoftShadowMap;
    cizer.shadowMap.autoUpdate = false;
    cizer.toneMapping = T.ACESFilmicToneMapping;
    cizer.toneMappingExposure = 1;

    const sahne = new T.Scene();
    sahne.background = new T.Color(0x4f6a6c);
    const kamera = new T.PerspectiveCamera(30, 1, 1, 160);
    const gunes = new T.DirectionalLight(0xffe0b8, 3.3);
    gunes.position.set(-9, 11.5, 8.5);
    gunes.castShadow = true;
    gunes.shadow.mapSize.set(2048, 2048);
    Object.assign(gunes.shadow.camera, { left: -13.5, right: 13.5, top: 13.5, bottom: -13.5, near: 1, far: 40 });
    gunes.shadow.bias = -.0005;
    gunes.shadow.normalBias = .03;
    sahne.add(gunes, new T.HemisphereLight(0xe3edf2, 0xcfa97c, 1.7));

    const genel = new T.MeshStandardMaterial({ vertexColors: true, roughness: .84 });
    const yaldiz = new T.MeshStandardMaterial({ vertexColors: true, roughness: .36, metalness: .35, emissive: 0x5a3a08, emissiveIntensity: .35 });
    adaYap(sahne, genel, yaldiz);
    masaYap(sahne, genel, yaldiz);
    const deniz = denizYap();
    sahne.add(deniz);

    // --- ajanlar
    const A = {}, liste = [];
    for (const a of ajanlar) {
        if (!YER.hasOwnProperty(a.id)) continue;
        A[a.id] = ajanYap(a.id, sahne, genel);
        A[a.id].isik = new T.Color(a.renk);
        liste.push(A[a.id]);
    }
    const kolM = new T.MeshStandardMaterial({ roughness: .84 });
    const kol = new T.InstancedMesh(new T.CylinderGeometry(.072, .08, 1, 10), kolM, liste.length * 4);
    const eklem = new T.InstancedMesh(new T.SphereGeometry(1, 10, 8), kolM, liste.length * 6);
    kol.castShadow = eklem.castShadow = true;
    kol.frustumCulled = eklem.frustumCulled = false;
    liste.forEach((a, i) => {
        const giysi = new T.Color(TIP[a.k].giysi), ten = new T.Color(TIP[a.k].ten);
        for (let j = 0; j < 4; j++) kol.setColorAt(i * 4 + j, giysi);
        for (let j = 0; j < 6; j++) eklem.setColorAt(i * 6 + j, j % 3 === 2 ? ten : giysi);
    });
    sahne.add(kol, eklem);

    // --- konusanin onundeki renkli dilim, oy lambalari, bilgisayar ekranlari
    const parilti = dokuYap(64, 64, (c, n) => {
        const g = c.createRadialGradient(n / 2, n / 2, 0, n / 2, n / 2, n / 2);
        g.addColorStop(0, 'rgba(255,255,255,1)');
        g.addColorStop(.35, 'rgba(255,255,255,.45)');
        g.addColorStop(1, 'rgba(255,255,255,0)');
        c.fillStyle = g;
        c.fillRect(0, 0, n, n);
    });
    for (const a of liste) {
        a.dilim = new T.Mesh(new T.RingGeometry(3.5, 5.75, 24, 1, a.der - Math.PI / 2 - 24 * DER, 48 * DER),
            new T.MeshBasicMaterial({ color: a.isik, transparent: true, opacity: 0, depthWrite: false }));
        a.dilim.rotation.x = -Math.PI / 2;
        a.dilim.position.y = ZEMIN + .012;
        a.lamba = new T.Mesh(kure(.085, 14), new T.MeshStandardMaterial({ color: 0x8d8a86, roughness: .3 }));
        a.lamba.position.set(Math.sin(a.der) * 1.42, ZEMIN + MASA_Y + .03, Math.cos(a.der) * 1.42);
        a.hale = new T.Sprite(new T.SpriteMaterial({ map: parilti, transparent: true, opacity: 0, depthWrite: false }));
        a.hale.scale.setScalar(.75);
        a.hale.position.copy(a.lamba.position);
        a.hale.position.y += .05;
        a.ekranDoku = dokuYap(256, 160, () => {});
        a.ekran = new T.Mesh(new T.PlaneGeometry(.52, .32), new T.MeshBasicMaterial({ map: a.ekranDoku, toneMapped: false }));
        a.ekran.position.set(0, MASA_Y + .2, 1.152);
        a.ekran.rotation.set(-.24, Math.PI, 0);                 // yuzu ajana donuk
        a.g.add(a.ekran);
        sahne.add(a.dilim, a.lamba, a.hale);
    }

    // --- orta: isik halkasi, donen madeni para, fiyat ekrani, karar dalgasi
    const orta = new T.Group();
    orta.position.y = ZEMIN + MASA_Y;
    const halkaM = new T.MeshBasicMaterial({ color: 0x7ee7ff, toneMapped: false });
    const isikHalka = new T.Mesh(new T.TorusGeometry(.86, .022, 8, 72), halkaM);
    isikHalka.rotation.x = Math.PI / 2;
    const huzme = new T.Mesh(new T.CylinderGeometry(1.02, .84, .95, 48, 1, true), new T.ShaderMaterial({
        transparent: true, depthWrite: false, side: T.DoubleSide, uniforms: { r: { value: new T.Color(0x7ee7ff) } },
        vertexShader: 'varying float y; void main(){ y = uv.y; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }',
        fragmentShader: 'uniform vec3 r; varying float y; void main(){ gl_FragColor = vec4(r, .3 * pow(1. - y, 1.6)); }'
    }));
    huzme.position.y = .48;
    const paraDoku = dokuYap(256, 256, () => {});
    const paraM = new T.MeshStandardMaterial({ map: paraDoku, roughness: .35, metalness: .2 });
    const para = new T.Mesh(new T.CylinderGeometry(.24, .24, .06, 40),
        [new T.MeshStandardMaterial({ color: ALTIN, roughness: .35, metalness: .35, emissive: 0x5a3a08, emissiveIntensity: .4 }), paraM, paraM]);
    para.geometry.rotateX(Math.PI / 2);
    para.position.y = .36;
    para.castShadow = true;
    const panoDoku = dokuYap(1024, 512, () => {});
    const pano = new T.Mesh(new T.PlaneGeometry(2.1, 1.05), new T.MeshBasicMaterial({ map: panoDoku, transparent: true, toneMapped: false, side: T.DoubleSide }));
    pano.position.y = 1.17;
    orta.add(isikHalka, huzme, para, pano);
    sahne.add(orta);
    const dalga = new T.Mesh(new T.RingGeometry(.86, 1, 72), new T.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false, side: T.DoubleSide }));
    dalga.rotation.x = -Math.PI / 2;
    dalga.position.y = ZEMIN + MASA_Y + .02;
    sahne.add(dalga);

    // --- Hasan'in tokmagi
    const tk = new Harman();
    tk.ekle(silindir(.02, .024, .42, 8), 0x7a4a29, { y: .1 });
    tk.ekle(silindir(.075, .075, .22, 14), 0x5e2f1b, { y: .32, rz: Math.PI / 2 });
    const tokmak = tk.ag(genel);
    if (A.hasan) A.hasan.g.add(tokmak);
    let vurus = null;                                           // {t, tur, bitti, n}

    // --- para yagmuru
    const YAG = 44, yagmur = new T.InstancedMesh(new T.CylinderGeometry(.075, .075, .022, 14), new T.MeshStandardMaterial({
        color: 0xf2c14e, roughness: .3, metalness: .3, emissive: 0x6b4508, emissiveIntensity: .5 }), YAG);
    yagmur.frustumCulled = false;
    yagmur.visible = false;
    const damla = Array.from({ length: YAG }, () => ({ p: new T.Vector3(), h: new T.Vector3(), d: new T.Vector3(), t: 9 }));
    sahne.add(yagmur);

    // --- kosklerin onundeki panolar
    const panolar = {};
    for (const [k, der] of [['duru', 126], ['mert', 234], ['baran', 74], ['kerem', 286]]) {
        const x = Math.sin(der * DER) * 8.95, z = Math.cos(der * DER) * 8.95, y = Math.atan2(-x * .8, 20 - z);
        const d = dokuYap(512, 320, () => {});
        const a = new T.Mesh(new T.PlaneGeometry(1.95, 1.22), new T.MeshBasicMaterial({ map: d, toneMapped: false }));
        const c = new T.Mesh(kutu(2.07, 1.34, .08), new T.MeshStandardMaterial({ color: 0x2b2430, roughness: .6 }));
        a.position.set(x + Math.sin(y) * 1.62, 1.12, z + Math.cos(y) * 1.62);
        a.rotation.set(-.08, y, 0, 'YXZ');
        c.position.copy(a.position).add(new T.Vector3(-Math.sin(y) * .05, 0, -Math.cos(y) * .05));
        c.rotation.copy(a.rotation);
        c.castShadow = true;
        sahne.add(a, c);
        panolar[k] = d;
    }

    // --- marti ve tekne
    const martilar = [];
    for (let i = 0; i < 5; i++) {
        const m = new T.Group(), km = new T.MeshBasicMaterial({ color: 0xfdf6e8, side: T.DoubleSide });
        for (const y of [-1, 1]) {
            const g = new T.BufferGeometry();
            g.setAttribute('position', new T.Float32BufferAttribute([0, 0, .1, 0, 0, -.1, y * .5, .05, -.06], 3));
            m.add(new T.Mesh(g, km));
        }
        m.faz = rnd() * 9;
        sahne.add(m);
        martilar.push(m);
    }
    const tekneH = new Harman();
    tekneH.ekle(new T.CylinderGeometry(.75, .5, 3, 5, 1).rotateX(Math.PI / 2), 0xfbf5e8, { sy: .55, sx: 1, sz: 1, y: .12 });
    tekneH.ekle(new T.ConeGeometry(.72, 1.1, 5).rotateX(Math.PI / 2), 0xfbf5e8, { z: 2.0, sy: .5, sx: .95, sz: 1, y: .16 });
    tekneH.ekle(kutu(1.1, .05, 2.4), 0xa87448, { y: .5 });
    tekneH.ekle(kutu(.85, .42, .95), 0xf4ecdc, { y: .72, z: -.35 });
    tekneH.ekle(kutu(1.15, .06, 1.35), TIP.elif.kubbe, { y: 1.02, z: -.35 });
    const tekne = tekneH.ag(genel);
    tekne.position.set(3.1, -.5, 15.2);
    tekne.rotation.y = .22;
    sahne.add(tekne);

    const kubbe = kubbeYap(sahne, yaldiz);

    // ------------------------------------------------------------------
    // Kamera
    // ------------------------------------------------------------------
    const EGIM = 37 * DER, AZ0 = 9 * DER;
    const kam = { az: AZ0, el: EGIM, uz: 25, haz: AZ0, hel: EGIM, zum: 1, donuyor: false, el_ts: -1e9 };
    const hedef = new T.Vector3(0, 1.35, -.15);
    let en = 2, boy = 1, uygun = 25, zaman = 0, acilis = null, olcek = 1, oran = 1;

    function boyutla(w, h) {
        if ((w < 40 || h < 40) && en > 2) return;                // gizli/olculmemis: eski boyut kalsin
        en = Math.max(2, w);
        boy = Math.max(2, h);
        const o = en / boy, t = Math.tan(15 * DER);
        // Genis ekranda ada kenarlarina kadar, dar ekranda masa ve ajanlar sigacak kadar
        uygun = Math.min(60, Math.max(20.5, 4.55 / (t * o)));
        kamera.aspect = o;
        kamera.updateProjectionMatrix();
        oran = Math.min(window.devicePixelRatio || 1, 1.6) * olcek;
        cizer.setPixelRatio(oran);
        cizer.setSize(en, boy, false);
        cizer.shadowMap.needsUpdate = true;
    }

    // ------------------------------------------------------------------
    // Her kare
    // ------------------------------------------------------------------
    const v1 = new T.Vector3(), v2 = new T.Vector3(), v3 = new T.Vector3(), S = new T.Vector3(), E = new T.Vector3(), H = new T.Vector3();
    const q1 = new T.Quaternion(), m1 = new T.Matrix4(), YUKARI = new T.Vector3(0, 1, 0);
    let konusan = null, sayac = 0;

    function parca(ag, i, a, b, kalin, dunya) {
        v1.subVectors(b, a);
        const l = v1.length() || .001;
        q1.setFromUnitVectors(YUKARI, v1.divideScalar(l));
        m1.compose(v2.addVectors(a, b).multiplyScalar(.5), q1, v3.set(kalin, l, kalin)).premultiply(dunya);
        ag.setMatrixAt(i, m1);
    }

    function nokta(i, p, r, dunya) {
        m1.compose(p, q1.identity(), v3.setScalar(r)).premultiply(dunya);
        eklem.setMatrixAt(i, m1);
    }

    function elHedefi(a, y, t) {
        // y: 0 sol (+x), 1 sag (-x) el; konumlar ajanin kendi yonune gore
        const yon = y ? -1 : 1, f = a.faz + y * 1.9;
        if (a.k === 'hasan' && y === 1 && vurus) {
            const s = vurus.t, bas = [-.5, 1.72, .5], alt = [-.52, 1.2, .72];
            const k = s < .4 ? yumusat(s / .4) : s < .55 ? 1 - (s - .4) / .15 : s < .82 ? .55 * yumusat((s - .55) / .27) : s < .94 ? .55 * (1 - (s - .82) / .12) : 0;
            return H.set(alt[0] + (bas[0] - alt[0]) * k, alt[1] + (bas[1] - alt[1]) * k, alt[2] + (bas[2] - alt[2]) * k);
        }
        if (a.guc > .02) {                                      // konusurken el hareketi
            const g = a.guc, buyuk = y === 1 || Math.sin(t * .7 + a.faz) > .2;
            const x = yon * (.3 + .1 * Math.sin(t * 2.3 + f)), yy = buyuk ? 1.33 + .13 * Math.sin(t * 3.1 + f) : 1.08, z = buyuk ? .5 + .1 * Math.cos(t * 2.6 + f) : .78;
            return H.set(yon * .15 * (1 - g) + x * g, 1.06 * (1 - g) + yy * g, .82 * (1 - g) + z * g);
        }
        if (a.poz === 'dusun' && y === 1) return H.set(-.07, 1.29 + .008 * Math.sin(t * 1.3), .27);
        if (a.poz === 'dusun') return H.set(-.04, 1.075, .6);
        if (a.poz === 'dinle') return H.set(yon * (.12 + .03 * Math.sin(t * .5 + f)), 1.075, .7);
        return H.set(yon * .13 + .02 * Math.sin(t * 1.1 + f), 1.075 + .022 * Math.max(0, Math.sin(t * 11 + f * 3)), .84 + .018 * Math.sin(t * 2.1 + f));
    }

    function ajanGuncelle(a, i, t, dt) {
        const k = 1 - Math.exp(-dt * 5);
        a.guc += ((a.konusuyor ? 1 : 0) - a.guc) * k;
        a.degis -= dt;
        if (a.degis < 0) {
            a.poz = ['yaz', 'yaz', 'dinle', 'dusun'][Math.floor(Math.random() * 4)];
            a.degis = 5 + Math.random() * 9;
            a.gezin = Math.random() < .3 ? liste[Math.floor(Math.random() * liste.length)] : null;
        }
        // Nereye bakiyor: konusana, konusan kime soyluyorsa ona, bos zamanda ekranina
        let hy = 0, he = a.poz === 'yaz' ? .3 : .08;
        const b = a.bak || (konusan && konusan !== a ? konusan : a.gezin);
        if (b && b !== a) {
            v1.copy(b.yuz).sub(a.yuz).applyAxisAngle(YUKARI, -a.g.rotation.y);
            hy = kis(Math.atan2(v1.x, v1.z), -1.2, 1.2);
            he = -.02;
        }
        if (a.guc > .1) { hy += .12 * Math.sin(t * 1.7 + a.faz) * a.guc; he += .06 * Math.sin(t * 3.7 + a.faz) * a.guc; }
        a.yon += (hy - a.yon) * k * .7;
        a.egim += (he - a.egim) * k * .7;
        a.govde.rotation.y = a.yon * .3;
        a.govde.rotation.x = .05 + .05 * a.guc + .01 * Math.sin(t * 1.5 + a.faz);
        a.govde.position.y = .008 * Math.sin(t * 1.5 + a.faz);
        a.boyun.rotation.set(a.egim, a.yon * .7, .04 * Math.sin(t * .8 + a.faz));
        // Goz kirpma ve agiz
        a.kirp -= dt;
        if (a.kirp < 0) a.kirp = 2 + Math.random() * 4;
        a.goz.scale.y = a.kirp < .13 ? .12 : 1;
        a.agiz.scale.set(.8 - .15 * a.guc, a.guc > .1 ? .16 + .5 * a.guc * Math.abs(Math.sin(t * 9 + a.faz) * Math.sin(t * 5.3)) : .13, .3);
        // Kollar
        a.g.updateMatrixWorld(true);
        const dunya = a.g.matrixWorld;
        for (let y = 0; y < 2; y++) {
            const yon = y ? -1 : 1;
            S.set(yon * .27, 1.12, .01).applyMatrix4(a.govde.matrix);
            a.el[y].lerp(elHedefi(a, y, t), vurus && a.k === 'hasan' && y ? 1 : 1 - Math.exp(-dt * 9));
            const h = v3.copy(a.el[y]), u = v1.subVectors(h, S);
            const d = kis(u.length(), .05, (L1 + L2) * .998);
            u.normalize();
            h.copy(S).addScaledVector(u, d);
            const e1 = (L1 * L1 - L2 * L2 + d * d) / (2 * d), e2 = Math.sqrt(Math.max(0, L1 * L1 - e1 * e1));
            v2.set(yon * .75, -.8, -.15);
            v2.addScaledVector(u, -v2.dot(u)).normalize();
            E.copy(S).addScaledVector(u, e1).addScaledVector(v2, e2);
            H.copy(h);
            parca(kol, i * 4 + y * 2, S, E, 1.08, dunya);
            parca(kol, i * 4 + y * 2 + 1, H, E, .92, dunya);
            nokta(i * 6 + y * 3, S, .1, dunya);
            nokta(i * 6 + y * 3 + 1, E, .078, dunya);
            nokta(i * 6 + y * 3 + 2, H, .078, dunya);
            if (y && a.k === 'hasan') {
                if (vurus) {
                    tokmak.position.copy(H);
                    tokmak.rotation.set(.25 + (1.2 - H.y) * 1.6 + 1.1, 0, 0);
                } else {
                    tokmak.position.set(-.8, MASA_Y + .08, .82);
                    tokmak.rotation.set(Math.PI / 2, 0, -.5);
                }
            }
        }
        a.dilim.material.opacity = .42 * a.guc * (.85 + .15 * Math.sin(t * 4));
        const acik = a.oy === null ? 0 : 1;
        a.hale.material.opacity += ((acik ? .8 + .1 * Math.sin(t * 3 + a.faz) : 0) - a.hale.material.opacity) * k;
    }

    function vurusGuncelle(dt) {
        if (!vurus) return;
        const once = vurus.t;
        vurus.t += dt;
        for (const an of [.55, .94]) if (once < an && vurus.t >= an) {
            dalga.userData.t = 0;
            dalga.material.color.set(KARAR_RENK[vurus.tur] || 0xffffff);
            if (an > .9) {
                if (vurus.tur === 'gir') yagdir();
                vurus.bitti();
            }
        }
        if (vurus.t > 1.25) vurus = null;
    }

    function yagdir() {
        if (secenek.sakin) return;
        yagmur.visible = true;
        for (const d of damla) {
            const a = Math.random() * TAU, h = .8 + Math.random() * 1.7;
            d.p.set(0, ZEMIN + MASA_Y + .3, 0);
            d.h.set(Math.sin(a) * h, 4.2 + Math.random() * 2.6, Math.cos(a) * h);
            d.d.set(Math.random() * 6, Math.random() * 6, Math.random() * 6);
            d.t = -Math.random() * .25;
        }
    }

    function yagmurGuncelle(dt) {
        if (!yagmur.visible) return;
        let canli = false;
        damla.forEach((d, i) => {
            d.t += dt;
            if (d.t > 0 && d.t < 3.4) {
                canli = true;
                d.h.y -= 9 * dt;
                d.p.addScaledVector(d.h, dt);
                const taban = ZEMIN + (Math.hypot(d.p.x, d.p.z) < MASA_R ? MASA_Y : 0) + .03;
                if (d.p.y < taban) { d.p.y = taban; d.h.set(d.h.x * .5, Math.abs(d.h.y) * .32, d.h.z * .5); d.d.multiplyScalar(.6); }
            }
            if (d.t <= 0) canli = true;
            const s = d.t <= 0 || d.t > 3.4 ? .0001 : Math.min(1, (3.4 - d.t) * 2);
            q1.setFromEuler(new T.Euler(d.d.x * d.t, d.d.y, d.d.z * d.t));
            yagmur.setMatrixAt(i, m1.compose(d.p, q1, v3.setScalar(s)));
        });
        yagmur.instanceMatrix.needsUpdate = true;
        yagmur.visible = canli;
    }

    function acilisGuncelle(dt) {
        if (!acilis) return 1;
        acilis.t += dt;
        const t = acilis.t;
        kubbe.kanat.forEach((k, i) => k.p.quaternion.setFromAxisAngle(k.eksen, 1.78 * yumusat(kis((t - .9 - i * .09) / 1.9, 0, 1))));
        if (t > 4.4) {
            kubbe.g.visible = false;
            const f = acilis.bitti;
            acilis = null;
            f();
        }
        return yumusat(kis((t - .3) / 3.9, 0, 1));
    }

    function kare(dt) {
        dt = Math.max(0, Math.min(+dt || 0, .1));
        zaman += dt;
        const t = secenek.sakin ? 0 : zaman;
        deniz.material.uniforms.t.value = t;
        vurusGuncelle(dt);
        liste.forEach((a, i) => ajanGuncelle(a, i, t, dt));
        kol.instanceMatrix.needsUpdate = eklem.instanceMatrix.needsUpdate = true;
        yagmurGuncelle(dt);
        if (dalga.userData.t !== undefined && dalga.userData.t < 1) {
            dalga.userData.t += dt * 1.5;
            const d = Math.min(1, dalga.userData.t);
            dalga.scale.setScalar(.9 + d * 1.6);
            dalga.material.opacity = .85 * (1 - d);
        }
        para.rotation.y = t * 1.1;
        para.position.y = .36 + .03 * Math.sin(t * 1.6);
        pano.position.y = 1.17 + .02 * Math.sin(t * 1.1);
        isikHalka.scale.setScalar(1 + .012 * Math.sin(t * 2.4));
        martilar.forEach((m, i) => {
            const a = t * .11 + m.faz, r = 13 + i * 1.5;
            m.position.set(Math.sin(a) * r, 4.6 + i * .35 + .3 * Math.sin(t * .6 + i), Math.cos(a) * r);
            m.rotation.y = a + Math.PI / 2;
            m.children[0].rotation.z = .55 * Math.sin(t * 6 + m.faz);
            m.children[1].rotation.z = -m.children[0].rotation.z;
        });
        tekne.position.y = -.5 + .05 * Math.sin(t * .9);
        tekne.rotation.z = .03 * Math.sin(t * .7);

        // Kamera: konusanin yuzunu gorecek yone hafifce kayar; kullanici cevirdiyse bir sure karismaz
        const giris = acilisGuncelle(dt), serbest = zaman - kam.el_ts > 14;
        if (kam.donuyor) kam.haz += dt * .16;
        else if (serbest && !secenek.sakin) {
            let y = AZ0 + .07 * Math.sin(t * .13);
            if (konusan) {
                const fark = Math.atan2(Math.sin(konusan.der + Math.PI - AZ0), Math.cos(konusan.der + Math.PI - AZ0));
                y = AZ0 + kis(fark, -1, 1) * .5;
            }
            kam.haz = kam.az + Math.atan2(Math.sin(y - kam.az), Math.cos(y - kam.az));
            kam.hel = EGIM;
        }
        const k = 1 - Math.exp(-dt * (serbest && !kam.donuyor ? .75 : 6));
        kam.az += (kam.haz - kam.az) * k;
        kam.el += (kam.hel - kam.el) * k;
        kam.uz += (uygun / kam.zum - kam.uz) * (1 - Math.exp(-dt * 5));
        const az = kam.az + (1 - giris) * 1.15, el = kam.el + (1 - giris) * .3, uz = kam.uz * (1 + (1 - giris) * .75);
        kamera.position.set(hedef.x + Math.sin(az) * Math.cos(el) * uz, hedef.y + Math.sin(el) * uz, hedef.z + Math.cos(az) * Math.cos(el) * uz);
        kamera.lookAt(hedef);
        pano.rotation.y = az;

        if (sayac++ % 2 === 0 || acilis) cizer.shadowMap.needsUpdate = true;
        cizer.render(sahne, kamera);
    }

    // ------------------------------------------------------------------
    // Dongu: gizliyken durur; uzun sure yavassa cozunurluk duser
    // ------------------------------------------------------------------
    let istek = 0, son = 0, calisiyor = false, yavas = 0, atla = false;
    function dongu(ts) {
        istek = requestAnimationFrame(dongu);
        atla = !atla;
        if (atla && olcek < .8) return;                         // cok yavas ekran karti: kare hizini yarila
        const fark = (ts - son) / 1000;
        son = ts;
        // Ilk kare zaman damgasi calistir()'dan once olabilir (ana is parcacigi mesgulken): eksi sure
        // kamerayi uzaga firlatiyordu. Eksi ya da uzun aralikli kare atlanir.
        if (!(fark > 0) || fark > 1) return;
        kare(Math.min(fark, .1));
        if (secenek.kare) secenek.kare(fark);
        if (fark > .034) yavas++; else yavas = Math.max(0, yavas - .5);
        if (yavas > 70 && olcek > .55) { olcek *= .82; yavas = 0; boyutla(en, boy); }
    }

    boyutla(tuval.clientWidth || 1200, tuval.clientHeight || 800);
    if (secenek.sakin) { kubbe.g.visible = false; kam.uz = uygun; }

    return {
        ac: () => new Promise(r => {
            if (secenek.sakin) return r();
            kubbe.g.visible = true;
            kubbe.kanat.forEach(k => k.p.quaternion.identity());
            acilis = { t: 0, bitti: r };
        }),
        calistir(acik) {
            if (acik === calisiyor) return;
            calisiyor = acik;
            cancelAnimationFrame(istek);
            if (acik) { son = performance.now(); istek = requestAnimationFrame(dongu); }
        },
        boyutla,
        /** Konusan ajan ve kime soyledigi; null: kimse konusmuyor. */
        konus(id, kime) {
            konusan = A[id] || null;
            for (const a of liste) { a.konusuyor = a === konusan ? 1 : 0; a.bak = a === konusan ? A[kime] || null : null; }
        },
        sus() { for (const a of liste) a.konusuyor = 0; },
        oy(id, v) {
            const a = A[id];
            if (!a) return;
            a.oy = v;
            const r = v === null ? 0x8d8a86 : v > 0 ? 0x35d07f : v < 0 ? 0xff5a4d : 0xf5e6c4;
            a.lamba.material.color.set(r);
            a.lamba.material.emissive.set(v === null ? 0 : r);
            a.lamba.material.emissiveIntensity = .9;
            a.hale.material.color.set(r);
        },
        karar: tur => new Promise(r => { vurus = { t: 0, tur, bitti: r }; }),
        /** Ortadaki ekran. o: {ad, renk, fiyat, alt, fark, closes, cerceve} */
        coin(o) {
            const r = o.renk || '#7ee7ff';
            halkaM.color.set(o.cerceve || r);
            huzme.material.uniforms.r.value.set(o.cerceve || r);
            panoDoku.ciz((c, w, h) => {
                yuvar(c, 8, 8, w - 16, h - 16, 44);
                c.fillStyle = 'rgba(10,14,32,.86)';
                c.fill();
                c.lineWidth = 7;
                c.strokeStyle = o.cerceve || r;
                c.stroke();
                c.textBaseline = 'alphabetic';
                c.fillStyle = '#fff';
                c.font = '700 92px Georgia, serif';
                c.fillText(o.ad || '', 56, 122);
                c.textAlign = 'right';
                c.font = '600 72px "Segoe UI", system-ui, sans-serif';
                c.fillText(o.fiyat || '', w - 56, 112);
                c.font = '600 38px "Segoe UI", system-ui, sans-serif';
                c.fillStyle = (o.fark || '').startsWith('−') ? '#ff8a80' : '#6ee7a5';
                c.fillText(o.fark || '', w - 56, 164);
                c.textAlign = 'left';
                grafikCiz(c, o.closes, 60, 205, w - 130, 190, r, 9);
                c.fillStyle = 'rgba(255,255,255,.78)';
                c.font = '500 36px "Segoe UI", system-ui, sans-serif';
                c.fillText(o.alt || '', 56, h - 48);
            });
            paraDoku.ciz((c, w) => {
                c.fillStyle = r;
                c.fillRect(0, 0, w, w);
                c.strokeStyle = 'rgba(255,255,255,.75)';
                c.lineWidth = 10;
                c.beginPath();
                c.arc(w / 2, w / 2, w / 2 - 16, 0, TAU);
                c.stroke();
                c.fillStyle = '#fff';
                c.textAlign = 'center';
                c.textBaseline = 'middle';
                c.font = `800 ${(o.ad || '').length > 3 ? 74 : 92}px "Segoe UI", system-ui, sans-serif`;
                c.fillText(o.ad || '', w / 2, w / 2 + 4);
            });
        },
        /** Bir ajanin bilgisayar ekrani: ciz(c, en, boy) */
        ekran(id, ciz) { if (A[id]) A[id].ekranDoku.ciz(ciz); },
        panoCiz(id, ciz) { if (panolar[id]) panolar[id].ciz(ciz); },
        yakinlas(k) { kam.zum = kis(kam.zum * k, .62, 2.1); },
        don(acik) { kam.donuyor = acik; if (!acik) kam.el_ts = -1e9; },
        cevir(dx, dy) {
            kam.el_ts = zaman;
            kam.haz -= dx * .005;
            kam.hel = kis(kam.hel + dy * .004, 14 * DER, 78 * DER);
        },
        /** Ajanin basinin ustu (tuval pikseli). */
        nerede(id) {
            const a = A[id];
            if (!a) return null;
            v1.copy(a.tepe).project(kamera);
            return { x: (v1.x + 1) / 2 * en, y: (1 - v1.y) / 2 * boy };
        },
        bilgi: () => ({
            cagri: cizer.info.render.calls, ucgen: cizer.info.render.triangles, oran, olcek, en, boy, acilis: !!acilis,
            kamera: kamera.position.toArray().map(v => Math.round(v * 100) / 100), uz: Math.round(kam.uz * 100) / 100, zum: kam.zum
        }),
        resim: () => { cizer.render(sahne, kamera); return tuval.toDataURL('image/webp', .86); },
        kare
    };
}

export { grafikCiz, sarmala, yuvar };
