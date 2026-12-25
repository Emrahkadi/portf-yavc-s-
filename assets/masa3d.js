/**
 * Yuvarlak masanin 3 boyutlu sahnesi (three.js): bir ofisin toplanti odasi.
 *
 * Disariya verdigi tek islev: sahneKur(tuval, ajanlar, secenek). Veri ve konusma akisi
 * masa.js'tedir; burasi yalniz cizer: oda, masa, alti ajan, ekranlar, karar animasyonu.
 * Oda bir maket gibi kesik cizilir: kameraya arkasini donen duvar (ve onundeki esyalar)
 * gizlenir, boylece masa her yonden gorunur. Duran parcalar tek geometride toplanir
 * (az cizim cagrisi). Yavas bilgisayarda cozunurluk kendiliginden duser; sayfa
 * gizliyken hicbir sey cizilmez.
 */
import * as T from '/assets/three.module.min.js';

const TAU = Math.PI * 2, DER = Math.PI / 180;
/** Ajanlarin masadaki yeri (derece; 0 = izleyiciye en yakin sandalye). */
const YER = { sude: 0, tugra: 60, ismail: 120, emrah: 180, gul: 240, zubeyde: 300 };
/** Giysi, sac, ten; masadaki isimlik (ad, gorev) ve uzmanin coin rengi. */
const TIP = {
    emrah: { giysi: 0x23293b, sac: 0x2a211d, ten: 0xdcab86, plaka: ['EMRAH', 'Beyin takımı'] },
    zubeyde: { giysi: 0xc8792e, sac: 0x3b2a22, ten: 0xeec3a0, plaka: ['ZÜBEYDE', 'BTC uzmanı'], coin: 0xf7931a },
    sude: { giysi: 0x5e58b8, sac: 0x6b4430, ten: 0xf1cdb0, plaka: ['SUDE', 'ETH uzmanı'], coin: 0x8c8cf0 },
    tugra: { giysi: 0x23866a, sac: 0x2a211e, ten: 0xd9a681, plaka: ['TUĞRA', 'SOL uzmanı'], coin: 0x3fe0a5 },
    gul: { giysi: 0xb9506f, sac: 0x5a2c22, ten: 0xf0c6a6, plaka: ['GÜL', 'Haber ve forum'] },
    ismail: { giysi: 0x2c4f7a, sac: 0x8a8580, ten: 0xe2b48f, plaka: ['İSMAİL', 'Finans'] }
};
const BEYAZ = 0xf4ecdc, ALTIN = 0xcfa14a;
const ZEMIN = .025, OTUR = 3.05, MASA_R = 2.45, MASA_Y = 1.02, HALI_R = 4.5;
/** Oda: ic yari genislik ve derinlik, duvar boyu ve kalinligi, arka duvardaki pencere. */
const RX = 8.2, RZ = 6.2, DY = 4, KAL = .22;
const PEN = { en: 4.8, alt: 1.12, ust: 3.5 };
const DUVAR = 0xd9d1c3, LAMBRI = 0x5b3f2e, KESIK = 0x232833, KOYU = 0x2a2520, CERCEVE = 0x2b2a2f, CEVIZ = 0x4e3424;
const KARAR_RENK = { gir: 0x35d07f, girme: 0xff6b5e, tut: 0xffcf5c, kapat: 0xff9f43 };

/** Tohumlu rastgele sayi: her acilista ayni oda. */
function tohum(s) {
    return () => {
        s = (s + 0x6D2B79F5) | 0;
        let t = Math.imul(s ^ (s >>> 15), 1 | s);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}
const rnd = tohum(20261226);
const yumusat = x => x < .5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
const kis = (x, a, b) => Math.min(b, Math.max(a, x));

/** Cok parcayi tek geometriye toplar. */
class Harman {
    constructor() { this.p = []; this.n = []; this.c = []; }

    /** o: x,y,z konum · rx,ry,rz donme · s / sx,sy,sz olcek · m: ek matris · yumusak: yuvarlak golge · oyna: yuz basina ton farki */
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
// Oda: parke, hali, dort duvar (her biri kendi grubunda), pencere, ekranlar
// ----------------------------------------------------------------------
function parkeDokusu() {
    const d = dokuYap(1024, 1024, (c, n) => {
        c.fillStyle = '#4f3420';
        c.fillRect(0, 0, n, n);
        const r = tohum(11), sira = 8, en = n / sira;
        const tahta = (i, y, boy, t) => {
            c.fillStyle = 'hsl(' + (25 + t * 9).toFixed(1) + ',' + (34 + t * 14).toFixed(1) + '%,' + (39 + t * 15).toFixed(1) + '%)';
            c.fillRect(i * en + 1.5, y + 1.5, en - 3, boy - 3);
            c.strokeStyle = 'rgba(80,48,20,.16)';
            c.lineWidth = 1.4;
            for (let k = 0; k < 3; k++) {
                const x = i * en + 8 + ((t * 7.31 + k * .37) % 1) * (en - 16);
                c.beginPath();
                c.moveTo(x, y + 3);
                c.bezierCurveTo(x + 5, y + boy * .3, x - 5, y + boy * .65, x + 2, y + boy - 3);
                c.stroke();
            }
        };
        for (let i = 0; i < sira; i++) {                         // kaydirmali tahtalar; kenarda kesintisiz doner
            const o = r() * n;
            let a = 0;
            while (a < n - 1) {
                let b = Math.min(n, a + n * (.28 + r() * .34));
                if (n - b < n * .12) b = n;
                const y = (o + a) % n, t = r();
                tahta(i, y, b - a, t);
                if (y + b - a > n) tahta(i, y - n, b - a, t);
                a = b;
            }
        }
    });
    d.wrapS = d.wrapT = T.RepeatWrapping;
    d.repeat.set(RX, RZ);                                        // bir doku 2x2 birim
    d.anisotropy = 8;
    d.needsUpdate = true;
    return d;
}

function haliDokusu() {
    return dokuYap(1024, 1024, (c, n) => {
        const o = n / 2, g = c.createRadialGradient(o, o, 0, o, o, o);
        g.addColorStop(0, '#26386a');
        g.addColorStop(.75, '#1c2a52');
        g.addColorStop(1, '#152042');
        c.fillStyle = g;
        c.beginPath();
        c.arc(o, o, o, 0, TAU);
        c.fill();
        for (const [r, k] of [[.975, 12], [.92, 3], [.64, 4], [.6, 2], [.36, 3]]) {
            c.beginPath();
            c.arc(o, o, r * o, 0, TAU);
            c.strokeStyle = '#c9a24e';
            c.lineWidth = k;
            c.stroke();
        }
        for (let i = 0; i < 60; i++) {                           // halka boyunca baklava deseni
            const a = i * TAU / 60;
            c.save();
            c.translate(o + Math.sin(a) * .78 * o, o + Math.cos(a) * .78 * o);
            c.rotate(-a);
            c.fillStyle = i % 2 ? 'rgba(201,162,78,.6)' : 'rgba(126,160,220,.35)';
            c.beginPath();
            c.moveTo(0, -16);
            c.lineTo(10, 0);
            c.lineTo(0, 16);
            c.lineTo(-10, 0);
            c.closePath();
            c.fill();
            c.restore();
        }
    });
}

/** Pencereden gorunen sehir: saate gore gunduz, alacakaranlik ya da gece. */
function sehirCiz(c, w, h, saat) {
    const gece = saat < 6 || saat >= 20, alaca = !gece && (saat < 8 || saat >= 17);
    const g = c.createLinearGradient(0, 0, 0, h);
    const gok = gece ? ['#050a1c', '#14224a', '#2b3c6c'] : alaca ? ['#233466', '#a8577a', '#f2a65e'] : ['#4f8fd0', '#9fcbef', '#e4f1f8'];
    g.addColorStop(0, gok[0]);
    g.addColorStop(.62, gok[1]);
    g.addColorStop(1, gok[2]);
    c.fillStyle = g;
    c.fillRect(0, 0, w, h);
    const ry = tohum(41);
    if (gece) {
        for (let i = 0; i < 110; i++) {
            c.fillStyle = 'rgba(255,255,255,' + (.25 + ry() * .6).toFixed(2) + ')';
            c.fillRect(ry() * w, ry() * h * .55, 1.8, 1.8);
        }
    } else {
        for (let i = 0; i < 5; i++) {                            // bulut
            const x = ry() * w, y = h * (.08 + ry() * .25);
            c.fillStyle = alaca ? 'rgba(255,190,170,.28)' : 'rgba(255,255,255,.55)';
            for (let j = 0; j < 4; j++) {
                c.beginPath();
                c.ellipse(x + j * 26, y + (j % 2) * 6, 34, 12, 0, 0, TAU);
                c.fill();
            }
        }
    }
    c.fillStyle = gece ? 'rgba(236,238,255,.92)' : alaca ? 'rgba(255,214,150,.95)' : 'rgba(255,253,236,.92)';
    c.beginPath();
    c.arc(w * .8, h * (gece ? .17 : alaca ? .5 : .15), gece ? 17 : 27, 0, TAU);
    c.fill();
    const rb = tohum(29), rp = tohum(31);
    const katlar = [[.48, .84, gece ? '#1a2546' : alaca ? '#6b4a6e' : '#93b2cd', .35],
        [.34, .93, gece ? '#121a33' : alaca ? '#4a3150' : '#6f90ae', .6], [.2, 1.01, gece ? '#0b1022' : alaca ? '#2e2036' : '#4d6686', 1]];
    for (const [ust, dip, renk, yakin] of katlar) {
        let x = -rb() * 30;
        while (x < w) {
            const en = (26 + rb() * 60) * (.7 + yakin * .4), boy = h * (1 - ust) * (.32 + rb() * .68), y0 = h * dip - boy;
            c.fillStyle = renk;
            c.fillRect(x, y0, en, h - y0);
            if (rb() < .2) c.fillRect(x + en * .45, y0 - 24 * yakin - 6, 3, 24 * yakin + 6);
            const yak = gece ? .5 : alaca ? .32 : .08;
            for (let py = y0 + 7; py < h - 5; py += 10 + 4 * yakin) {
                for (let px = x + 4; px < x + en - 6; px += 8 + 3 * yakin) {
                    if (rp() < yak) {
                        c.fillStyle = gece || alaca ? 'rgba(255,214,140,' + (.5 + .4 * yakin).toFixed(2) + ')' : 'rgba(255,255,255,.3)';
                        c.fillRect(px, py, 3 + yakin * 2, 4 + yakin * 2);
                    }
                }
            }
            x += en + 3 + rb() * 12;
        }
    }
}

/** Saksi ve bitki: 'cali' yuvarlak yaprakli, 'uzun' paşa kılıcı gibi. */
function bitkiEkle(h, x, z, tur, s = 1) {
    h.ekle(silindir(.24 * s, .18 * s, .44 * s, 16), 0xe8e2d6, { x, y: .22 * s, z, oyna: .02 });
    h.ekle(silindir(.21 * s, .21 * s, .02, 16), 0x3a2a1e, { x, y: .43 * s, z, oyna: 0 });
    if (tur === 'uzun') {
        for (let i = 0; i < 11; i++) {
            const a = i * 2.4, r = .08 * s, b = (.75 + rnd() * .65) * s;
            h.ekle(new T.ConeGeometry(.07 * s, b, 4), i % 2 ? 0x3f6b3a : 0x5a8746, {
                x: x + Math.cos(a) * r, y: .44 * s + b / 2, z: z + Math.sin(a) * r,
                rx: Math.sin(a) * .2, rz: -Math.cos(a) * .2, sx: 1, sy: 1, sz: .35, oyna: .1 });
        }
        return;
    }
    h.ekle(silindir(.025, .03, .7 * s, 6), 0x5a4030, { x, y: .76 * s, z });
    for (let i = 0; i < 8; i++) {
        const a = i * 2.1 + rnd(), r = (i ? .24 : 0) * s;
        h.ekle(kaya(.27 * s, 1), [0x3f6b3a, 0x4f7d40, 0x5d8a45][i % 3],
            { x: x + Math.cos(a) * r, y: (1.02 + (i % 3) * .15) * s, z: z + Math.sin(a) * r, sx: 1, sy: .75, sz: 1, oyna: .12 });
    }
}

function odaYap(sahne, genel, yaldiz, renk) {
    // Zemin: parke, masanin altinda yuvarlak hali, maket tabani
    const parke = new T.Mesh(new T.PlaneGeometry(2 * RX, 2 * RZ), new T.MeshStandardMaterial({ map: parkeDokusu(), roughness: .6 }));
    parke.rotation.x = -Math.PI / 2;
    parke.receiveShadow = true;
    const hali = new T.Mesh(new T.CircleGeometry(HALI_R, 96), new T.MeshStandardMaterial({ map: haliDokusu(), roughness: .96 }));
    hali.rotation.x = -Math.PI / 2;
    hali.position.y = ZEMIN - .003;
    hali.receiveShadow = true;
    const taban = new Harman();
    taban.ekle(kutu(2 * (RX + KAL), .36, 2 * (RZ + KAL)), 0x2b2622, { y: -.181, oyna: 0 });
    taban.ekle(silindir(HALI_R, HALI_R, ZEMIN, 96, true), 0x18223f, { y: ZEMIN / 2, oyna: 0 });
    sahne.add(parke, hali, taban.ag(genel, false));

    const duvarlar = [], panolar = {}, ekranlar = [];
    // Duvar: yerel x duvar boyunca (iceriden bakana gore saga), y yukari, z odanin icine
    const kur = (ad, aci, x, z, uzun, ic) => {
        const d = {
            ad, m: new T.Matrix4().makeRotationY(aci).setPosition(x, 0, z), n: new T.Vector3(Math.sin(aci), 0, Math.cos(aci)),
            p: new T.Vector3(x, 0, z), g: new T.Group(), h: new Harman(), al: new Harman(), uzun, ic, acik: true
        };
        sahne.add(d.g);
        duvarlar.push(d);
        return d;
    };
    const arka = kur('arka', 0, 0, -RZ, 2 * (RX + KAL), 2 * RX);
    const sol = kur('sol', Math.PI / 2, -RX, 0, 2 * RZ, 2 * RZ);
    const sag = kur('sag', -Math.PI / 2, RX, 0, 2 * RZ, 2 * RZ);
    const on = kur('on', Math.PI, 0, RZ, 2 * (RX + KAL), 2 * RX);
    const Y = (d, o) => Object.assign(o, { m: d.m });

    const govde = (d, delik) => {
        const u = d.uzun / 2;
        const parca = (x0, x1, y0, y1) => d.h.ekle(kutu(x1 - x0, y1 - y0, KAL), DUVAR, Y(d, { x: (x0 + x1) / 2, y: (y0 + y1) / 2, z: -KAL / 2, oyna: .006 }));
        if (delik) {
            parca(-u, delik.x0, 0, DY);
            parca(delik.x1, u, 0, DY);
            parca(delik.x0, delik.x1, 0, delik.y0);
            parca(delik.x0, delik.x1, delik.y1, DY);
        } else parca(-u, u, 0, DY);
        d.h.ekle(kutu(d.uzun, .035, KAL + .03), KESIK, Y(d, { y: DY + .017, z: -KAL / 2, oyna: 0 }));   // kesik ust kenar
        d.h.ekle(kutu(d.ic, 1.05, .03), LAMBRI, Y(d, { y: .525, z: .015, oyna: .02 }));               // ahsap lambri
        const np = Math.ceil(d.ic / 1.15);
        for (let i = 1; i < np; i++) d.h.ekle(kutu(.014, .86, .01), 0x45301f, Y(d, { x: -d.ic / 2 + i * d.ic / np, y: .56, z: .033, oyna: 0 }));
        d.al.ekle(kutu(d.ic, .022, .04), ALTIN, Y(d, { y: 1.06, z: .02 }));
        d.h.ekle(kutu(d.ic, .12, .05), KOYU, Y(d, { y: .06, z: .025, oyna: 0 }));
    };
    const ekranAs = (d, id, x, y, en, boy, pw, ph) => {
        d.h.ekle(kutu(en + .12, boy + .12, .07), 0x15171d, Y(d, { x, y, z: .035, oyna: 0 }));
        const doku = dokuYap(pw, ph, (c, w, h) => { c.fillStyle = '#0b0f1c'; c.fillRect(0, 0, w, h); });
        const mat = new T.MeshBasicMaterial({ map: doku, toneMapped: false });
        const a = new T.Mesh(new T.PlaneGeometry(en, boy), mat);
        a.position.set(x, y, .072);
        a.applyMatrix4(d.m);
        d.g.add(a);
        ekranlar.push(mat);
        panolar[id] = doku;
    };
    const konsol = (d, x, en) => {
        d.h.ekle(kutu(en, .56, .46), CEVIZ, Y(d, { x, y: .32, z: .26 }));
        d.h.ekle(kutu(en + .04, .035, .5), 0xdcd5c7, Y(d, { x, y: .617, z: .26, oyna: .02 }));
        d.h.ekle(kutu(en - .12, .04, .4), 0x221c18, Y(d, { x, y: .02, z: .26, oyna: 0 }));
        for (let i = 1; i < 3; i++) d.h.ekle(kutu(.012, .48, .01), 0x2d1f16, Y(d, { x: x - en / 2 + i * en / 3, y: .32, z: .495, oyna: 0 }));
        for (let i = 0; i < 3; i++) d.al.ekle(kutu(.16, .018, .02), ALTIN, Y(d, { x: x - en / 2 + (i + .5) * en / 3, y: .47, z: .5 }));
    };

    // --- Arka duvar: ortada sehre bakan pencere (Emrah'in arkasi), iki yanda Gul'un ve Ismail'in ekrani
    govde(arka, { x0: -PEN.en / 2, x1: PEN.en / 2, y0: PEN.alt, y1: PEN.ust });
    const sehir = dokuYap(1024, 512, () => {});
    sehir.kova = -1;
    const pc = PEN.ust - PEN.alt, py = (PEN.alt + PEN.ust) / 2;
    const cam = new T.Mesh(new T.PlaneGeometry(PEN.en, pc), new T.MeshBasicMaterial({ map: sehir, toneMapped: false }));
    cam.position.set(0, py, -KAL + .01);
    cam.applyMatrix4(arka.m);
    arka.g.add(cam);
    for (const x of [-PEN.en / 2, PEN.en / 2]) arka.h.ekle(kutu(.09, pc + .09, .1), CERCEVE, Y(arka, { x, y: py, z: -.03, oyna: 0 }));
    for (const y of [PEN.alt, PEN.ust]) arka.h.ekle(kutu(PEN.en + .09, .09, .1), CERCEVE, Y(arka, { y, z: -.03, oyna: 0 }));
    for (const x of [-1.2, 0, 1.2]) arka.h.ekle(kutu(.05, pc, .06), CERCEVE, Y(arka, { x, y: py, z: -.05, oyna: 0 }));
    arka.h.ekle(kutu(PEN.en, .05, .06), CERCEVE, Y(arka, { y: PEN.alt + pc * .74, z: -.05, oyna: 0 }));
    arka.h.ekle(kutu(PEN.en + .34, .05, .22), 0xece6da, Y(arka, { y: PEN.alt - .025, z: .08, oyna: 0 }));
    ekranAs(arka, 'gul', -5.3, 2.3, 2.4, 1.35, 1024, 576);
    ekranAs(arka, 'ismail', 5.3, 2.3, 2.4, 1.35, 1024, 576);
    konsol(arka, -5.3, 2.5);
    konsol(arka, 5.3, 2.5);
    for (let i = 0; i < 5; i++) arka.h.ekle(kutu(.42, .016, .3), i % 2 ? 0xefe9dc : 0xf8f4ea, Y(arka, { x: -6.1 + i * .01, y: .645 + i * .017, z: .26, ry: .1 * i, oyna: 0 }));
    arka.h.ekle(silindir(.07, .09, .26, 12), 0xd8e4ea, Y(arka, { x: -4.5, y: .77, z: .26, yumusak: true }));      // Gul'un vazosu
    for (let i = 0; i < 4; i++) arka.h.ekle(kure(.06, 8), [0xf28bb0, 0xe25c84, 0xf6b7cc, 0xd8456b][i], Y(arka, { x: -4.5 + Math.sin(i * 1.7) * .07, y: .98 + (i % 2) * .05, z: .26 + Math.cos(i * 1.7) * .07 }));
    arka.h.ekle(kutu(.42, .4, .36), 0x2a2d33, Y(arka, { x: 6.2, y: .835, z: .26 }));                              // Ismail'in kasasi
    arka.al.ekle(silindir(.07, .07, .03, 16), ALTIN, Y(arka, { x: 6.2, y: .85, z: .455, rx: Math.PI / 2 }));
    for (let i = 0; i < 5; i++) arka.h.ekle(kutu(.08, .32, .26), [0x2c4f7a, 0x8c2f39, 0x2f6b4f, 0x2c4f7a, 0xc8a050][i], Y(arka, { x: 4.4 + i * .09, y: .8, z: .26, rz: i === 4 ? -.15 : 0 }));
    // Saat (gercek saat)
    arka.h.ekle(silindir(.44, .44, .06, 40), 0x1f2229, Y(arka, { x: 3.25, y: 2.72, z: .03, rx: Math.PI / 2, oyna: 0 }));
    arka.h.ekle(silindir(.39, .39, .066, 40), 0xf6f2e8, Y(arka, { x: 3.25, y: 2.72, z: .034, rx: Math.PI / 2, oyna: 0 }));
    for (let i = 0; i < 12; i++) {
        const a = i * TAU / 12;
        arka.h.ekle(kutu(i % 3 ? .018 : .03, i % 3 ? .05 : .085, .01), 0x23252c,
            Y(arka, { x: 3.25 + Math.sin(a) * .32, y: 2.72 + Math.cos(a) * .32, z: .07, rz: -a, oyna: 0 }));
    }
    const saatG = new T.Group(), kolM = new T.MeshStandardMaterial({ color: 0x1c1e24, roughness: .5 });
    const ibre = (en, boy, z, m) => {
        const k = new T.Mesh(new T.BoxGeometry(en, boy, .008).translate(0, boy / 2 - .04, 0), m || kolM);
        k.position.z = z;
        saatG.add(k);
        return k;
    };
    const kirmizi = new T.MeshStandardMaterial({ color: 0xd0463b, roughness: .5 });
    const saat = { akrep: ibre(.032, .22, .078), yelkovan: ibre(.022, .31, .086), saniye: ibre(.009, .34, .094, kirmizi) };
    const gobek = new T.Mesh(kure(.026, 10), kirmizi);
    gobek.position.z = .098;
    saatG.add(gobek);
    saatG.position.set(3.25, 2.72, 0);
    saatG.applyMatrix4(arka.m);
    arka.g.add(saatG);
    bitkiEkle(arka.h, -3.25, -RZ + .42, 'uzun', 1.15);
    bitkiEkle(arka.h, -7.55, -RZ + .6, 'cali', 1.15);
    bitkiEkle(arka.h, 7.55, -RZ + .6, 'uzun', 1.05);

    // --- Sol duvar: Zubeyde'nin BTC ve Sude'nin ETH panosu, kahve kosesi
    govde(sol);
    ekranAs(sol, 'zubeyde', 3.4, 2.3, 1.8, 1.125, 512, 320);                                                     // arka koseye yakin: konusurken kamera buraya bakar
    ekranAs(sol, 'sude', 1.2, 2.3, 1.8, 1.125, 512, 320);
    sol.h.ekle(kutu(2.1, .9, .6), CEVIZ, Y(sol, { x: -4.3, y: .47, z: .3 }));
    sol.h.ekle(kutu(2.14, .04, .64), 0xe6e1d8, Y(sol, { x: -4.3, y: .94, z: .32, oyna: .02 }));
    sol.h.ekle(kutu(.4, .46, .36), 0x1f2125, Y(sol, { x: -4.9, y: 1.19, z: .26 }));                              // kahve makinesi
    sol.h.ekle(kutu(.3, .06, .2), 0x9aa0a8, Y(sol, { x: -4.9, y: 1.06, z: .4 }));
    sol.h.ekle(kutu(.08, .1, .06), 0xb9bec6, Y(sol, { x: -4.9, y: 1.28, z: .46 }));
    for (let i = 0; i < 4; i++) sol.h.ekle(silindir(.05, .042, .1, 12), 0xf7f3ea, Y(sol, { x: -4.3 + i * .16, y: 1.01, z: .4, yumusak: true }));
    sol.h.ekle(silindir(.11, .11, .32, 16), 0xb7d8e6, Y(sol, { x: -3.55, y: 1.12, z: .3, yumusak: true }));
    sol.h.ekle(kutu(.9, .03, .26), CEVIZ, Y(sol, { x: -4.3, y: 2.0, z: .14 }));                                    // raf
    for (let i = 0; i < 5; i++) sol.h.ekle(silindir(.05, .05, .12, 10), [0xf7f3ea, 0x2c4f7a, 0xf7f3ea, 0xb9506f, 0xf7f3ea][i], Y(sol, { x: -4.66 + i * .18, y: 2.075, z: .14 }));

    // --- Sag duvar: Tugra'nin SOL panosu, kitaplik, kapi
    govde(sag);
    ekranAs(sag, 'tugra', -4.1, 2.3, 1.8, 1.125, 512, 320);                                                      // arka koseye yakin
    const x0 = -1.5, x1 = .5, rb = 2.5, rd = .4;                                                                  // kitaplik
    for (const x of [x0, x1]) sag.h.ekle(kutu(.05, rb, rd), 0x4a3222, Y(sag, { x, y: rb / 2, z: rd / 2 }));
    sag.h.ekle(kutu(x1 - x0, rb, .02), 0x3b281b, Y(sag, { x: (x0 + x1) / 2, y: rb / 2, z: .01 }));
    const rk = tohum(3);
    for (let i = 0; i <= 4; i++) {
        const y = .06 + i * (rb - .08) / 4;
        sag.h.ekle(kutu(x1 - x0, .04, rd), 0x4a3222, Y(sag, { x: (x0 + x1) / 2, y, z: rd / 2 }));
        if (i === 4) break;
        let x = x0 + .06;
        while (x < x1 - .14) {
            if (rk() < .1) { x += .12; continue; }
            const k = .04 + rk() * .05, b = .24 + rk() * .16;
            sag.h.ekle(kutu(k, b, .26), [0x8c2f39, 0x2c4f7a, 0x2f6b4f, 0xc8a050, 0x5b4a6e, 0xe0d6c2][Math.floor(rk() * 6)],
                Y(sag, { x: x + k / 2, y: y + .02 + b / 2, z: .18 }));
            x += k + .006;
        }
    }
    sag.h.ekle(kutu(1.34, 2.52, .08), 0x2b2724, Y(sag, { x: 3.9, y: 1.26, z: .04 }));                              // kapi kasasi
    sag.h.ekle(kutu(1.14, 2.4, .06), 0x7a5232, Y(sag, { x: 3.9, y: 1.2, z: .08 }));
    for (const y of [.72, 1.72]) sag.h.ekle(kutu(.82, .64, .016), 0x6c472b, Y(sag, { x: 3.9, y, z: .116 }));
    sag.al.ekle(silindir(.025, .025, .17, 8), ALTIN, Y(sag, { x: 3.47, y: 1.1, z: .15, rz: Math.PI / 2 }));

    // --- On duvar (izleyicinin onunde; cogu zaman gizli): tablo ve bitkiler
    govde(on);
    const tablo = dokuYap(512, 300, (c, w, h) => {
        c.fillStyle = '#efe7d8';
        c.fillRect(0, 0, w, h);
        const r = tohum(17), rr = Object.values(renk);
        for (let i = 0; i < 9; i++) {
            c.globalAlpha = .78;
            c.fillStyle = rr[i % rr.length];
            if (i % 2) c.fillRect(r() * w * .8, r() * h * .7, 40 + r() * 120, 30 + r() * 90);
            else { c.beginPath(); c.arc(r() * w, r() * h, 24 + r() * 60, 0, TAU); c.fill(); }
        }
        c.globalAlpha = 1;
    });
    on.h.ekle(kutu(2.56, 1.56, .06), 0x1d1f25, Y(on, { y: 2.3, z: .03 }));
    const resim = new T.Mesh(new T.PlaneGeometry(2.4, 1.4), new T.MeshStandardMaterial({ map: tablo, roughness: .8 }));
    resim.position.set(0, 2.3, .062);
    resim.applyMatrix4(on.m);
    on.g.add(resim);
    bitkiEkle(on.h, -7.55, RZ - .6, 'uzun', 1.1);
    bitkiEkle(on.h, 7.55, RZ - .6, 'cali', 1.05);

    for (const d of duvarlar) d.g.add(d.h.ag(genel), d.al.ag(yaldiz));
    return { duvarlar, panolar, ekranlar, saat, sehir };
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
        const p = o => Object.assign(o, { m }), t = TIP[k], bas = k === 'emrah';
        // Ofis koltugu: bes kollu ayak, tekerlek
        h.ekle(silindir(.045, .045, .34, 8), 0x55504e, p({ y: .25 }));
        for (let i = 0; i < 5; i++) {
            const a = i * TAU / 5 + .3;
            h.ekle(kutu(.05, .04, .34), 0x2f2d2e, p({ x: Math.sin(a) * .17, y: .075, z: Math.cos(a) * .17, ry: a }));
            h.ekle(kure(.035, 8), 0x1d1c1d, p({ x: Math.sin(a) * .33, y: .035, z: Math.cos(a) * .33, yumusak: true }));
        }
        h.ekle(silindir(.4, .36, .12, 18), bas ? 0x3b2a22 : t.giysi, p({ y: .52 }));
        const sb = bas ? 1.25 : .4, sy = bas ? 1.12 : .84, sr = bas ? 0x4a3328 : 0x3b3f4c;
        h.ekle(new T.CylinderGeometry(.42, .4, sb, 14, 1, true, Math.PI - .85, 1.7), sr, p({ y: sy, z: .03 }));
        h.ekle(ters(new T.CylinderGeometry(.37, .35, sb, 14, 1, true, Math.PI - .85, 1.7)), 0x2c2f38, p({ y: sy, z: .03 }));
        h.ekle(new T.RingGeometry(.37, .42, 14, 1, -Math.PI / 2 - .85, 1.7), sr, p({ y: sy + sb / 2, z: .03, rx: -Math.PI / 2, rz: Math.PI }));
        if (bas) for (const y of [-1, 1]) al.ekle(kure(.06, 8), ALTIN, p({ x: y * .33, y: 1.78, z: -.23, yumusak: true }));
        // Bacaklar
        const pant = bas ? 0x1d1e29 : k === 'ismail' ? 0x223e63 : 0x3b3f55;
        for (const y of [-1, 1]) {
            h.ekle(silindir(.105, .115, .5, 8), pant, p({ x: y * .15, y: .66, z: .28, rx: Math.PI / 2 - .06 }));
            h.ekle(silindir(.08, .095, .52, 8), pant, p({ x: y * .15, y: .38, z: .52, rx: -.12 }));
            h.ekle(kutu(.15, .1, .28), bas || k === 'ismail' ? 0x151515 : k === 'tugra' ? 0xf1ece2 : 0x3a2a24, p({ x: y * .15, y: .09, z: .58 }));
        }
        // Dizustu bilgisayar; uzmanin kapaginda coininin rengi
        h.ekle(kutu(.56, .025, .36), 0xd9dbe0, p({ y: MASA_Y + .012, z: .93, oyna: 0 }));
        h.ekle(kutu(.5, .006, .2), 0x4b4f5c, p({ y: MASA_Y + .027, z: .89, oyna: 0 }));
        h.ekle(kutu(.58, .37, .022), 0xc9ccd3, p({ y: MASA_Y + .2, z: 1.165, rx: .24, oyna: 0 }));
        if (t.coin) h.ekle(silindir(.075, .075, .004, 24), t.coin, p({ y: MASA_Y + .197, z: 1.178, rx: .24 + Math.PI / 2, oyna: 0 }));
        // Kagit ve kahve
        h.ekle(kutu(.24, .008, .32), 0xfdfaf2, p({ x: .5, y: MASA_Y + .006, z: .84, ry: .25, oyna: 0 }));
        if (k === 'tugra') h.ekle(silindir(.038, .038, .15, 12), 0x23866a, p({ x: -.44, y: MASA_Y + .075, z: 1.02, yumusak: true }));
        else {
            h.ekle(silindir(.055, .045, .1, 12), k === 'gul' ? 0xf28bb0 : 0xf7f3ea, p({ x: -.44, y: MASA_Y + .05, z: 1.02, yumusak: true }));
            h.ekle(silindir(.045, .045, .01, 12), 0x4a2a18, p({ x: -.44, y: MASA_Y + .1, z: 1.02 }));
        }
        if (k === 'ismail') {                                    // para kuleleri, hesap makinesi, defter
            for (let i = 0; i < 3; i++) for (let j = 0; j <= i + 1; j++) {
                al.ekle(silindir(.06, .06, .024, 14), ALTIN, p({ x: .36 + i * .14, y: MASA_Y + .02 + j * .026, z: 1.2 - i * .1 }));
            }
            h.ekle(kutu(.16, .02, .22), 0x2a2d33, p({ x: -.62, y: MASA_Y + .01, z: .8, ry: -.2 }));
            h.ekle(kutu(.12, .006, .07), 0x9fd6b0, p({ x: -.63, y: MASA_Y + .023, z: .74, ry: -.2, oyna: 0 }));
            for (const y of [-1, 1]) h.ekle(kutu(.2, .012, .28), y > 0 ? 0xf5f0e4 : 0xefe8d8, p({ x: .78 + y * .1, y: MASA_Y + .012, z: .95, ry: .15, rz: y * .06 }));
        }
        if (k === 'gul') {                                       // gazete, telefon, gul
            for (let i = 0; i < 4; i++) h.ekle(kutu(.34, .02, .25), i % 2 ? 0xe9e2d2 : 0xf8f4ea, p({ x: .52, y: MASA_Y + .02 + i * .021, z: 1.18, ry: .3 + i * .13 }));
            h.ekle(kutu(.11, .012, .2), 0x20222c, p({ x: -.3, y: MASA_Y + .01, z: .78, ry: -.3 }));
            h.ekle(silindir(.045, .055, .16, 12), 0xcfe3ec, p({ x: -.7, y: MASA_Y + .08, z: 1.25, yumusak: true }));
            h.ekle(silindir(.006, .006, .2, 5), 0x3f6b3a, p({ x: -.7, y: MASA_Y + .25, z: 1.25 }));
            h.ekle(kure(.05, 10), 0xd8456b, p({ x: -.7, y: MASA_Y + .37, z: 1.25, sx: 1, sy: .8, sz: 1, yumusak: true }));
            h.ekle(kure(.03, 6), 0x4f7d40, p({ x: -.67, y: MASA_Y + .27, z: 1.25, sx: 1.6, sy: .5, sz: 1 }));
        }
        if (k === 'zubeyde') {                                   // BTC parasi ve not defteri
            h.ekle(silindir(.09, .09, .02, 24), 0xf7931a, p({ x: .62, y: MASA_Y + .09, z: 1.2, rx: Math.PI / 2 - .2, yumusak: true }));
            h.ekle(kutu(.2, .015, .27), 0x8a5a2b, p({ x: -.72, y: MASA_Y + .008, z: .9, ry: .2 }));
        }
        if (k === 'sude') {                                      // ETH elmasi
            h.ekle(new T.OctahedronGeometry(.08, 0), 0x8c8cf0, p({ x: .64, y: MASA_Y + .15, z: 1.18, sx: .8, sy: 1.6, sz: .8 }));
            h.ekle(silindir(.06, .07, .03, 14), 0x2a2d3a, p({ x: .64, y: MASA_Y + .015, z: 1.18 }));
        }
        if (k === 'tugra') {                                     // SOL cubuklari
            for (let i = 0; i < 3; i++) h.ekle(kutu(.18, .018, .05), [0x9945ff, 0x5dbcd2, 0x14f195][i], p({ x: .62 + (i % 2) * .03, y: MASA_Y + .01 + i * .02, z: 1.12 + i * .06, ry: .3 }));
        }
        if (bas) {                                               // tokmak altligi ve deri dosya
            h.ekle(silindir(.15, .17, .06, 18), 0x5e2f1b, p({ x: -.52, y: MASA_Y + .03, z: .8 }));
            al.ekle(halka(.155, .012, 24), ALTIN, p({ x: -.52, y: MASA_Y + .062, z: .8, rx: Math.PI / 2 }));
            h.ekle(kutu(.3, .02, .4), 0x3d2418, p({ x: .58, y: MASA_Y + .012, z: .92, ry: .12 }));
        }
    }
    sahne.add(h.ag(genel), al.ag(yaldiz));
}

/** Masadaki isimlikler: tek doku, tek cizim. Iki yuzu de yazili cadir. */
function isimlikYap(sahne, renk) {
    const sira = Object.keys(YER), S = 128;
    const doku = dokuYap(512, S * sira.length, (c, w) => {
        sira.forEach((k, i) => {
            const y = i * S;
            c.fillStyle = '#f7f2e7';
            c.fillRect(0, y, w, S);
            c.fillStyle = renk[k] || '#cfa14a';
            c.fillRect(0, y, w, 14);
            c.fillStyle = '#1b2033';
            c.textAlign = 'center';
            c.textBaseline = 'middle';
            c.font = '800 54px "Segoe UI", system-ui, sans-serif';
            c.fillText(TIP[k].plaka[0], w / 2, y + 62);
            c.font = '600 27px "Segoe UI", system-ui, sans-serif';
            c.fillStyle = '#5b6072';
            c.fillText(TIP[k].plaka[1], w / 2, y + 104);
        });
    });
    const p = [], n = [], u = [], e = 20 * DER;
    sira.forEach((k, i) => {
        const der = YER[k] * DER, m = new T.Matrix4().makeRotationY(der + Math.PI).setPosition(Math.sin(der) * OTUR, ZEMIN, Math.cos(der) * OTUR);
        for (const [z, rx, ry] of [[1.424, -e, 0], [1.376, e, Math.PI]]) {
            const g = new T.PlaneGeometry(.58, .15).toNonIndexed(), uv = g.attributes.uv;
            for (let j = 0; j < uv.count; j++) uv.setY(j, 1 - (i + 1) / sira.length + uv.getY(j) / sira.length);
            g.applyMatrix4(new T.Matrix4().compose(new T.Vector3(0, MASA_Y + .068, z), new T.Quaternion().setFromEuler(new T.Euler(rx, ry, 0)), new T.Vector3(1, 1, 1)).premultiply(m));
            p.push(...g.attributes.position.array);
            n.push(...g.attributes.normal.array);
            u.push(...uv.array);
        }
    });
    const g = new T.BufferGeometry();
    g.setAttribute('position', new T.Float32BufferAttribute(p, 3));
    g.setAttribute('normal', new T.Float32BufferAttribute(n, 3));
    g.setAttribute('uv', new T.Float32BufferAttribute(u, 2));
    const a = new T.Mesh(g, new T.MeshStandardMaterial({ map: doku, roughness: .7 }));
    a.castShadow = true;
    sahne.add(a);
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
    const uzunSac = (boy = 1.25) => {
        ek(kure(.3, 16), t.sac, { y: -.2 - (boy - 1.25) * .2, z: -.13, sx: 1.06, sy: boy, sz: .62 });
        for (const y of [-1, 1]) ek(kure(.11, 10), t.sac, { x: y * .265, y: -.18, z: .04, sx: .62, sy: 2.1, sz: 1 });
    };
    if (k === 'emrah') {
        tepe(.316, .43, .6, { sx: 1.03, sy: 1, sz: 1.04 });
        ek(kure(.17, 12), t.sac, { x: -.07, y: .25, z: .1, sx: 1.4, sy: .5, sz: 1, rz: .3 });
        kas();
        sakal(t.sac);
    }
    if (k === 'tugra') {                                        // daginik sac, kulaklik
        tepe(.322, .47, .42);
        for (let i = 0; i < 5; i++) ek(kaya(.095, 1), t.sac, { x: -.17 + i * .085, y: .25 + (i % 2) * .02, z: .16, rz: i });
        kas();
        h.ekle(new T.TorusGeometry(.345, .026, 8, 24, Math.PI), 0x23262e, { oyna: 0, yumusak: true });
        for (const y of [-1, 1]) h.ekle(silindir(.1, .1, .07, 16), 0x3fe0a5, { x: y * .345, y: -.01, rz: Math.PI / 2, oyna: 0, yumusak: true });
    }
    if (k === 'sude') {                                         // uzun sac, sac bandi
        tepe(.325, .49, .4);
        uzunSac();
        kas();
        h.ekle(new T.TorusGeometry(.325, .02, 8, 24, Math.PI), 0xd8d2ff, { y: .02, z: .05, rx: -.2, oyna: 0, yumusak: true });
    }
    if (k === 'zubeyde') {                                      // topuz, gozluk
        tepe(.322, .49, .42);
        ek(kure(.15, 14), t.sac, { y: .36, z: -.1 });
        h.ekle(halka(.09, .02, 16), 0xf7931a, { y: .28, z: -.08, rx: 1.3, oyna: 0 });
        for (const y of [-1, 1]) ek(kure(.09, 10), t.sac, { x: y * .27, y: -.02, z: .08, sx: .5, sy: 1.7, sz: .8 });
        kas();
        gozluk(0x6a3b1c);
    }
    if (k === 'gul') {                                          // uzun sac, gul tokasi
        tepe(.326, .5, .38);
        uzunSac(1.45);
        kas();
        ek(kure(.058, 10), 0xd8456b, { x: -.27, y: .14, z: .1 });
        ek(kure(.035, 6), 0x4f7d40, { x: -.29, y: .1, z: .15, sx: 1.6, sy: .6, sz: 1 });
    }
    if (k === 'ismail') {                                       // kir sac, gozluk, biyik
        tepe(.32, .46, .4);
        ek(kure(.16, 12), t.sac, { x: .1, y: .24, z: .13, sx: 1.35, sy: .55, sz: .9, rz: -.35 });
        kas(0x77716b);
        gozluk(0x23232b);
        ek(kure(.07, 10), t.sac, { y: -.092, z: .283, sx: 1.6, sy: .36, sz: .5 });
    }
    return h.ag(genel);
}

function govdeYap(k, genel) {
    const h = new Harman(), t = TIP[k], S = { yumusak: true, oyna: .02 };
    const ek = (g, r, o) => h.ekle(g, r, Object.assign({}, S, o));
    ek(silindir(.235, .275, .5, 16), t.giysi, { y: .86, sz: .8, sx: 1, sy: 1 });
    ek(kure(.25, 14), t.giysi, { y: 1.09, sx: 1.08, sy: .55, sz: .82 });
    ek(kure(.275, 14), t.giysi, { y: .64, sx: 1, sy: .5, sz: .82 });
    if (k === 'emrah' || k === 'ismail') {                      // gomlek, kravat, yaka
        h.ekle(kutu(.17, .36, .03), 0xfaf6ee, { y: .99, z: .19, rx: -.06, oyna: 0 });
        h.ekle(kutu(.05, .3, .02), k === 'emrah' ? 0x8c2f39 : 0xc9a14a, { y: .98, z: .212, rx: -.06, oyna: 0 });
        for (const y of [-1, 1]) h.ekle(kutu(.075, .32, .025), k === 'emrah' ? 0x151824 : 0x203a5e, { x: y * .105, y: 1.0, z: .197, rz: -y * .25, rx: -.06, oyna: 0 });
    }
    if (k === 'emrah') h.ekle(kutu(.06, .04, .012), ALTIN, { x: .155, y: 1.05, z: .19, oyna: 0 });
    if (k === 'ismail') h.ekle(kutu(.05, .06, .012), 0xfaf6ee, { x: -.155, y: 1.04, z: .19, oyna: 0 });
    if (k === 'tugra') {                                        // kapusonlu
        ek(new T.TorusGeometry(.17, .06, 8, 18), t.giysi, { y: 1.17, z: -.03, rx: 1.35 });
        for (const y of [-1, 1]) h.ekle(silindir(.011, .011, .2, 6), 0xfaf6ee, { x: y * .055, y: 1.0, z: .215, oyna: 0 });
    }
    if (k === 'sude') ek(new T.TorusGeometry(.125, .032, 8, 18), 0xf3efff, { y: 1.19, rx: 1.45 });
    if (k === 'zubeyde') {
        ek(new T.TorusGeometry(.13, .03, 8, 18), 0xfaf6ee, { y: 1.19, rx: 1.45 });
        h.ekle(silindir(.035, .035, .012, 16), 0xf7931a, { x: .13, y: 1.03, z: .2, rx: Math.PI / 2 - .1, oyna: 0 });
    }
    if (k === 'gul') {
        ek(new T.TorusGeometry(.15, .012, 6, 24), 0xe0b65c, { y: 1.14, rx: 1.35 });
        ek(kure(.028, 8), 0xe0b65c, { y: 1.03, z: .215 });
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
    sahne.background = new T.Color(0x131927);
    const kamera = new T.PerspectiveCamera(30, 1, 1, 160);
    const lamba = new T.DirectionalLight(0xfff0dc, 2.6);
    lamba.position.set(-7.5, 13, 9.5);
    lamba.castShadow = true;
    lamba.shadow.mapSize.set(2048, 2048);
    Object.assign(lamba.shadow.camera, { left: -11.5, right: 11.5, top: 11.5, bottom: -11.5, near: 1, far: 45 });
    lamba.shadow.bias = -.0005;
    lamba.shadow.normalBias = .03;
    const pencereIsigi = new T.DirectionalLight(0xa9c8ff, .55);
    pencereIsigi.position.set(1, 7, -12);
    sahne.add(lamba, pencereIsigi, new T.HemisphereLight(0xeef2f8, 0x8a6e55, 1.55));

    const renk = {};
    for (const a of ajanlar) renk[a.id] = a.renk;
    const genel = new T.MeshStandardMaterial({ vertexColors: true, roughness: .82 });
    const yaldiz = new T.MeshStandardMaterial({ vertexColors: true, roughness: .36, metalness: .35, emissive: 0x5a3a08, emissiveIntensity: .35 });
    const oda = odaYap(sahne, genel, yaldiz, renk);
    masaYap(sahne, genel, yaldiz);
    isimlikYap(sahne, renk);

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

    // --- konusanin arkasinda halida renkli dilim, oy lambalari, bilgisayar ekranlari
    const parilti = dokuYap(64, 64, (c, n) => {
        const g = c.createRadialGradient(n / 2, n / 2, 0, n / 2, n / 2, n / 2);
        g.addColorStop(0, 'rgba(255,255,255,1)');
        g.addColorStop(.35, 'rgba(255,255,255,.45)');
        g.addColorStop(1, 'rgba(255,255,255,0)');
        c.fillStyle = g;
        c.fillRect(0, 0, n, n);
    });
    const ekranlar = oda.ekranlar.slice();
    for (const a of liste) {
        a.dilim = new T.Mesh(new T.RingGeometry(3.45, HALI_R - .12, 24, 1, a.der - Math.PI / 2 - 24 * DER, 48 * DER),
            new T.MeshBasicMaterial({ color: a.isik, transparent: true, opacity: 0, depthWrite: false }));
        a.dilim.rotation.x = -Math.PI / 2;
        a.dilim.position.y = ZEMIN + .006;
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
        ekranlar.push(a.ekran.material);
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

    // --- Emrah'in tokmagi
    const tk = new Harman();
    tk.ekle(silindir(.02, .024, .42, 8), 0x7a4a29, { y: .1 });
    tk.ekle(silindir(.075, .075, .22, 14), 0x5e2f1b, { y: .32, rz: Math.PI / 2 });
    const tokmak = tk.ag(genel);
    if (A.emrah) A.emrah.g.add(tokmak);
    let vurus = null;                                           // {t, tur, bitti}

    // --- para yagmuru
    const YAG = 44, yagmur = new T.InstancedMesh(new T.CylinderGeometry(.075, .075, .022, 14), new T.MeshStandardMaterial({
        color: 0xf2c14e, roughness: .3, metalness: .3, emissive: 0x6b4508, emissiveIntensity: .5 }), YAG);
    yagmur.frustumCulled = false;
    yagmur.visible = false;
    const damla = Array.from({ length: YAG }, () => ({ p: new T.Vector3(), h: new T.Vector3(), d: new T.Vector3(), t: 9 }));
    sahne.add(yagmur);

    // ------------------------------------------------------------------
    // Kamera
    // ------------------------------------------------------------------
    const EGIM = 36 * DER, AZ0 = 9 * DER;
    const kam = { az: AZ0, el: EGIM, uz: 24, haz: AZ0, hel: EGIM, zum: 1, donuyor: false, el_ts: -1e9 };
    const hedef = new T.Vector3(0, 1.5, -.7);
    const SEN = { yuz: kamera.position };                       // "bana bak": kameraya, yani izleyiciye
    let en = 2, boy = 1, uygun = 24, zaman = 0, acilis = null, olcek = 1, oran = 1, herkesBaksin = false;

    function boyutla(w, h) {
        if ((w < 40 || h < 40) && en > 2) return;                // gizli/olculmemis: eski boyut kalsin
        en = Math.max(2, w);
        boy = Math.max(2, h);
        const o = en / boy, t = Math.tan(15 * DER);
        // Genis ekranda oda duvarlariyla, dar ekranda masa ve ajanlar sigacak kadar
        uygun = Math.min(60, Math.max(19, 4.8 / (t * o)));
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
        if (a.k === 'emrah' && y === 1 && vurus) {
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
        // Nereye bakiyor: konusana, konusan kime soyluyorsa ona, soru sorulunca izleyiciye, bos zamanda ekranina
        let hy = 0, he = a.poz === 'yaz' ? .3 : .08;
        const b = a.bak || (konusan && konusan !== a ? konusan : herkesBaksin ? SEN : a.gezin);
        if (b && b !== a) {
            v1.copy(b.yuz).sub(a.yuz).applyAxisAngle(YUKARI, -a.g.rotation.y);
            hy = kis(Math.atan2(v1.x, v1.z), -1.2, 1.2);
            he = b === SEN ? -.16 : -.02;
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
            a.el[y].lerp(elHedefi(a, y, t), vurus && a.k === 'emrah' && y ? 1 : 1 - Math.exp(-dt * 9));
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
            if (y && a.k === 'emrah') {
                if (vurus) {
                    tokmak.position.copy(H);
                    tokmak.rotation.set(.25 + (1.2 - H.y) * 1.6 + 1.1, 0, 0);
                } else {
                    tokmak.position.set(-.8, MASA_Y + .08, .82);
                    tokmak.rotation.set(Math.PI / 2, 0, -.5);
                }
            }
        }
        a.dilim.material.opacity = .5 * a.guc * (.85 + .15 * Math.sin(t * 4));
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

    /** Acilis: oda karanlik, isiklar titreyerek yanar, ekranlar sirayla acilir, kamera yerine suzulur. */
    function isikAyarla(t) {
        let v = kis((t - .35) / 1.1, 0, 1);
        if ((t > .5 && t < .58) || (t > .72 && t < .78)) v *= .3;  // floresan titremesi
        cizer.toneMappingExposure = .1 + .9 * yumusat(v);
        ekranlar.forEach((m, i) => m.color.setScalar(kis((t - 1.15 - (i % 6) * .14) / .4, 0, 1)));
        orta.visible = t > 1.5;
    }

    function acilisGuncelle(dt) {
        if (!acilis) return 1;
        acilis.t += dt;
        const t = acilis.t;
        isikAyarla(t);
        if (t > 4.4) {
            isikAyarla(99);
            const f = acilis.bitti;
            acilis = null;
            f();
        }
        return yumusat(kis((t - .3) / 3.9, 0, 1));
    }

    /** Kameraya arkasini donen duvar gizlenir (esik farki: kenarda titremesin). */
    function duvarlar() {
        for (const d of oda.duvarlar) {
            const s = v1.copy(kamera.position).sub(d.p).dot(d.n);
            const ac = d.acik ? s > -.5 : s > .5;
            if (ac !== d.acik) {
                d.acik = ac;
                d.g.visible = ac;
                cizer.shadowMap.needsUpdate = true;
            }
        }
    }

    /** Duvar saati ve pencere: gercek saate gore. */
    let sonSaat = -1;
    function saatGuncelle() {
        const n = new Date(), sn = n.getSeconds(), dk = n.getMinutes() + sn / 60, sa = n.getHours() % 12 + dk / 60;
        oda.saat.saniye.rotation.z = -sn / 60 * TAU;
        oda.saat.yelkovan.rotation.z = -dk / 60 * TAU;
        oda.saat.akrep.rotation.z = -sa / 12 * TAU;
        const h = n.getHours(), kova = h < 6 || h >= 20 ? 0 : h < 8 || h >= 17 ? 1 : 2;
        if (kova !== sonSaat) {
            sonSaat = kova;
            oda.sehir.ciz((c, w, hh) => sehirCiz(c, w, hh, h));
            pencereIsigi.intensity = [.25, .45, .6][kova];
        }
    }

    function kare(dt) {
        dt = Math.max(0, Math.min(+dt || 0, .1));
        zaman += dt;
        const t = secenek.sakin ? 0 : zaman;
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
        saatGuncelle();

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
        const az = kam.az + (1 - giris) * .9, el = kam.el + (1 - giris) * .22, uz = kam.uz * (1 + (1 - giris) * .55);
        kamera.position.set(hedef.x + Math.sin(az) * Math.cos(el) * uz, hedef.y + Math.sin(el) * uz, hedef.z + Math.cos(az) * Math.cos(el) * uz);
        kamera.lookAt(hedef);
        pano.rotation.y = az;
        duvarlar();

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
    if (secenek.sakin) kam.uz = uygun;
    else isikAyarla(0);                                         // ac() gelene kadar oda karanlik

    return {
        ac: () => new Promise(r => {
            if (secenek.sakin) return r();
            acilis = { t: 0, bitti: r };
        }),
        calistir(acik) {
            if (acik === calisiyor) return;
            calisiyor = acik;
            cancelAnimationFrame(istek);
            if (acik) { son = performance.now(); istek = requestAnimationFrame(dongu); }
        },
        boyutla,
        /** Konusan ajan ve kime soyledigi ('sen': izleyiciye); null: kimse konusmuyor. */
        konus(id, kime) {
            konusan = A[id] || null;
            for (const a of liste) {
                a.konusuyor = a === konusan ? 1 : 0;
                a.bak = a === konusan ? (kime === 'sen' ? SEN : A[kime] || null) : null;
            }
        },
        sus() { for (const a of liste) a.konusuyor = 0; },
        /** Soru sorulunca herkes izleyiciye doner. */
        dinle(acik) { herkesBaksin = !!acik; },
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
                c.fillText(o.ad || '', 56, 122, 520);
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
                const yazi = o.para || o.ad || '';                // paranin ustundeki kisa yazi
                c.font = `800 ${yazi.length > 3 ? 74 : 92}px "Segoe UI", system-ui, sans-serif`;
                c.fillText(yazi, w / 2, w / 2 + 4, w - 44);
            });
        },
        /** Bir ajanin bilgisayar ekrani: ciz(c, en, boy) */
        ekran(id, ciz) { if (A[id]) A[id].ekranDoku.ciz(ciz); },
        /** Duvardaki ekranlar: gul, ismail (genis) · zubeyde, sude, tugra (coin panolari) */
        panoCiz(id, ciz) { if (oda.panolar[id]) oda.panolar[id].ciz(ciz); },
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
            kamera: kamera.position.toArray().map(v => Math.round(v * 100) / 100), uz: Math.round(kam.uz * 100) / 100, zum: kam.zum,
            isik: Math.round(cizer.toneMappingExposure * 100) / 100, duvar: oda.duvarlar.filter(d => d.acik).map(d => d.ad)
        }),
        resim: () => { cizer.render(sahne, kamera); return tuval.toDataURL('image/webp', .86); },
        kare
    };
}

export { grafikCiz, sarmala, yuvar };
