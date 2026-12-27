/**
 * Yuvarlak Masa: sitenin 2. sayfasi (adres #masa; #panel 1. sayfadir).
 *
 * Kararlari bot verir (app/bot/council.py): her 15 dakikalik mumda alti ajanin sozleri,
 * oylari ve karar panel verisiyle gelir (/api/status -> dca.council). Bu sayfa o kaydi
 * sahneye koyar; veriyi app.js'in her 5 sn yeniledigi window.__lastState'ten okur.
 * Masaya soru da sorulur (/api/masa/sor): cevabi dil modeli yazar, yalniz konusur;
 * hicbir ajan emir veremez. Buradaki bir hata 1. sayfayi etkilemez.
 * Disaridan gelen her metin textContent ile yazilir; baglanti yalniz https olur.
 */
const SURUM = new URL(import.meta.url).searchParams.get('v') || '1';
const KOK = document.documentElement;
const SAKIN = matchMedia('(prefers-reduced-motion: reduce)').matches;
const M15 = 15 * 60 * 1000;
const AJAN = {
    emrah: { ad: 'Emrah', renk: '#e9d39b', rol: 'Beyin takımı' },
    zubeyde: { ad: 'Zübeyde', renk: '#f7931a', rol: 'BTC uzmanı', coin: 'BTC' },
    sude: { ad: 'Sude', renk: '#9d8cff', rol: 'ETH uzmanı', coin: 'ETH' },
    tugra: { ad: 'Tuğra', renk: '#3fe0a5', rol: 'SOL uzmanı', coin: 'SOL' },
    gul: { ad: 'Gül', renk: '#f28bb0', rol: 'Haber ve forum' },
    ismail: { ad: 'İsmail', renk: '#6fb3ff', rol: 'Finans' }
};
const SIRA = ['emrah', 'zubeyde', 'sude', 'tugra', 'gul', 'ismail'];
const UZMAN = ['zubeyde', 'sude', 'tugra'];
/** Her ajanin gorevi ve izledigi kaynaklar (Ekip sekmesi). Tur basinda herkes bunlardan Emrah'a rapor verir. */
const GOREV = {
    emrah: {
        is: 'Beyin takımı. Her turda ekibin raporlarını toplar, özetler ve kararı duyurur. Kararın kendisini botun test edilmiş kuralı verir; Emrah onu açıklar.',
        kaynak: ['Ekibin raporları', 'Botun kuralı: 4 saatlik trend + 15 dakikalık RSI', 'Karar defteri']
    },
    zubeyde: {
        is: 'BTC uzmanı. Piyasanın lokomotifi BTC’nin fiyatını, yönünü, haberlerini ve forumunu izler; bu dönem kendisine verilen coinlere de bakar.',
        kaynak: ['Binance BTC mumları (15 dk, 4 saat)', 'Haber sitelerinde BTC başlıkları', 'Bluesky: bitcoin', 'Delving Bitcoin forumu']
    },
    sude: {
        is: 'ETH uzmanı. ETH’nin fiyatını, yönünü, haberlerini ve geliştirici forumunu izler; bu dönem kendisine verilen coinlere de bakar.',
        kaynak: ['Binance ETH mumları (15 dk, 4 saat)', 'Haber sitelerinde ETH başlıkları', 'Bluesky: ethereum', 'Ethereum Magicians forumu']
    },
    tugra: {
        is: 'SOL uzmanı. SOL’un fiyatını, yönünü, haberlerini ve resmî forumunu izler; bu dönem kendisine verilen coinlere de bakar.',
        kaynak: ['Binance SOL mumları (15 dk, 4 saat)', 'Haber sitelerinde SOL başlıkları', 'Bluesky: solana', 'Solana Forum']
    },
    gul: {
        is: 'Haber ve forum. Haber sitelerini, sosyal medyayı, coin forumlarını ve korku-açgözlülük endeksini 10 dakikada bir tarar; riskli haberi masaya ilk o getirir.',
        kaynak: ['10 haber sitesi: Cointelegraph, Cointelegraph TR, BeInCrypto, BeInCrypto TR, Coin-Turk, Bitcoin Sistemi, Decrypt, The Block, U.Today, CryptoSlate',
            'Bluesky', 'Coin forumları: Solana, BNB Chain, Cardano, Ethereum Magicians, Delving Bitcoin', 'Korku-açgözlülük endeksi']
    },
    ismail: {
        is: 'Finans. Kasayı korur: bakiye, açık işlemler, kâr-zarar ve pozisyon sınırını izler, gelir-gider tablosunu tutar. Kasa uygun değilse işleme onay çıkmaz.',
        kaynak: ['Binance hesabı: bakiye ve pozisyonlar', 'Karar defteri: kapanan işlemler', 'Binance long/short hesap oranı']
    }
};
/** Sunucudaki bot yeni surumu yukleyene kadar kayitlar eski adlarla gelir. */
const ESKI = { hasan: 'emrah', kerem: 'tugra', elif: 'sude', baran: 'zubeyde', duru: 'gul', mert: 'ismail' };
const ESKI_AD = [[/\bHasan\b/g, 'Emrah'], [/\bKerem\b/g, 'Tuğra'], [/\bElif\b/g, 'Sude'], [/\bBaran\b/g, 'Zübeyde'], [/\bDuru\b/g, 'Gül'], [/\bMert\b/g, 'İsmail']];
const COIN_RENK = { BTC: '#f7931a', ETH: '#8c8cf0', SOL: '#3fe0a5', BNB: '#f3ba2f', XRP: '#8fb8ff', DOGE: '#d8b04a', ADA: '#5b8dff', AVAX: '#ff5a5c' };
const KARAR = {
    gir: { ad: 'GİRİLECEK', kisa: 'GİR', renk: '#35d07f' },
    girme: { ad: 'GİRİLMEYECEK', kisa: 'GİRME', renk: '#ff6b5e' },
    tut: { ad: 'TUTULACAK', kisa: 'TUT', renk: '#ffcf5c' },
    kapat: { ad: 'KAPATILACAK', kisa: 'KAPAT', renk: '#ff9f43' }
};
const TON_AD = { '+': 'destek', '-': 'itiraz', '!': 'karar' };
/** Sesli okuma: ajanin cinsiyeti (e/k), tarayici sesinde perde ve hiz. Sunucu (Gemini) sesleri inc/masa.php MASA_SES'te. */
const SES = {
    emrah: { c: 'e', perde: 1, hiz: 1 }, ismail: { c: 'e', perde: .82, hiz: .94 }, tugra: { c: 'e', perde: 1.35, hiz: 1.1 },
    zubeyde: { c: 'k', perde: .95, hiz: 1.02 }, sude: { c: 'k', perde: 1.15, hiz: 1.07 }, gul: { c: 'k', perde: 1.05, hiz: 1 }
};
const KADIN_SES = /emel|yelda|seda|filiz|zeynep|elif|ay[sş]e|derya|female|kad[ıi]n|woman/i;
const ERKEK_SES = /ahmet|tolga|\bcem\b|emre|mehmet|kerem|\bmale\b|erkek|\bman\b/i;
const SES_ANAHTAR = 'masa-ses';
const ZIYARET = 'masa-goruldu', YOKLUK = 60 * 60 * 1000;     // masaya bu kadar bakilmazsa donuste "sen yokken" ozeti

let S = null, araclar = null, duz = false, kuruldu = false, acildi = false, isiklar = null;
let hiz = 1, durdu = false, nesil = 0, hedef = null, konusan = null, simdi = null, panelY = 0, kareSay = 0;
let W = 1, H = 1, balonW = 0, balonH = 0, altyazi = false;
let imzaDefter = '', imzaHaber = -1, imzaPano = '', imzaKasa = '', imzaEkip = '';
let raporTur = 0, oynanan = 0;                                  // raporlari / oturumlari verilmis son tur
let goruldu = 0, yoklukBas = 0;                                 // masanin son goruldugu an; ozetin baslangici
// Canli takip (tur arasi): soylenen konular (anahtar -> an), konu gruplarinin son ani, duyurulacak defter kayitlari
const soylenen = new Map(), grupT = new Map();
let defterBas = null, sonCoin = '', sonTur = '', grafikSira = 0, canliDurum = '';
// Yapay zeka tur tartismasi (/api/masa/yorum): tur basina bir istek
const yorum = { tur: 0, is: null, j: null, kapali: 0, durum: '', notlar: new Set() };
const sonDeger = {};                                            // coin -> { px, t }: uzmanin son raporundaki fiyat
const sonRapor = {};                                            // ajan -> { metin, t }: tur basindaki son raporu
let piyasa = null, piyasaT = -1e9, sohbet = false, sorIs = false, sesAcik = true;
let turkSes = { e: [], k: [], b: [] }, sunucuSes = true, sunucuBekle = 0, calan = null, oynatici = null, sonIstek = Promise.resolve();
const sesOnbellek = new Map(), sesKaydi = [], sesNotlari = new Set();
const gecmis = [];
const D = {};

// ---------------------------------------------------------------- yardimcilar
function el(tag, cls, metin) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (metin !== undefined && metin !== null) e.textContent = String(metin);
    return e;
}
const sayi = (v, d = 2) => (+v || 0).toLocaleString('tr-TR', { minimumFractionDigits: d, maximumFractionDigits: d });
function fiyat(v) {
    v = +v;
    if (!(v > 0)) return '-';
    return v.toLocaleString('tr-TR', { maximumFractionDigits: Math.min(8, Math.max(0, 4 - Math.floor(Math.log10(v)))) });
}
const isaret = v => String(v).replace('-', '−');
const yuzde = v => (v < 0 ? '−' : '+') + '%' + sayi(Math.abs(v), 1);
const dolar = v => (+v < 0 ? '−' : '+') + sayi(Math.abs(+v || 0)) + '$';
const saat = ms => new Date(ms).toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit' });
function zamanYaz(ms) {
    const d = new Date(ms);
    return d.toDateString() === new Date().toDateString() ? saat(ms)
        : d.toLocaleDateString('tr-TR', { day: '2-digit', month: '2-digit' }) + ' ' + saat(ms);
}
function once(ms) {
    const dk = Math.round((Date.now() - ms) / 60000);
    return dk < 1 ? 'şimdi' : dk < 60 ? dk + ' dk önce' : dk < 1440 ? Math.round(dk / 60) + ' sa önce' : Math.round(dk / 1440) + ' gün önce';
}
const ad = id => id === 'sen' ? 'Sen' : (AJAN[id] || {}).ad || String(id || '');
// Yon icin gereken en az oy botun kuralindan gelir (eski bot surumu gondermezse 2)
const esik = () => { const m = +((((window.__lastState || {}).dca || {}).rule || {}).min_votes); return m >= 1 && m <= 5 ? m : 2; };
const yon = v => v === null || v === undefined ? 'bilinmiyor'
    : (v >= esik() ? 'yukarı' : v <= -esik() ? 'aşağı' : 'yönsüz') + ' (' + (v > 0 ? '+' : '') + isaret(v) + ')';
const korku = v => v <= 24 ? 'aşırı korku' : v <= 44 ? 'korku' : v <= 55 ? 'dengeli' : v <= 74 ? 'açgözlülük' : 'aşırı açgözlülük';
const yonAd = s => s > 0 ? 'LONG' : s < 0 ? 'SHORT' : '';
const yonKisa = v => v >= esik() ? 'yukarı' : v <= -esik() ? 'aşağı' : 'yönsüz';
function kisalt(t, n) {
    t = String(t || '').replace(/\s+/g, ' ').trim();
    return t.length <= n ? t : t.slice(0, n - 1).replace(/\s+\S*$/, '') + '…';
}
const guvenli = u => typeof u === 'string' && /^https:\/\/[^\s"'<>]+$/.test(u);
const uyu = ms => new Promise(r => setTimeout(r, ms));

function council() {
    const d = window.__lastState, c = d && d.dca && d.dca.council;
    return c && Array.isArray(c.sessions) ? c : null;
}
/** Eski adli kaydi yeni adlara cevirir (bir kez; ayni kayit hep ayni nesneyi verir). */
const NORMAL = new WeakMap();
function normal(s) {
    let n = NORMAL.get(s);
    if (n) return n;
    const eski = s.lines.some(l => Array.isArray(l) && l[0] in ESKI), v = {};
    for (const [k, x] of Object.entries(s.votes || {})) v[ESKI[k] || k] = x;
    n = Object.assign({}, s, {
        by: ESKI[s.by] || s.by, votes: v,
        lines: s.lines.filter(Array.isArray).map(([kim, metin, ton]) =>
            [ESKI[kim] || kim, eski && typeof metin === 'string' ? ESKI_AD.reduce((a, [r, y]) => a.replace(r, y), metin) : metin, ton])
    });
    NORMAL.set(s, n);
    return n;
}
function oturumlar(c) {
    return c.sessions.filter(s => s && typeof s.sym === 'string' && Array.isArray(s.lines) && s.lines.length).map(normal);
}
function turSaati(c) {
    const ss = c ? oturumlar(c) : [];
    return ss.length ? Math.max(...ss.map(s => +s.t || 0)) : 0;
}
function canliFiyat(sym) {
    const d = window.__lastState, l = (d && d.dca && d.dca.coins) || [];
    const x = l.find(c => c && c.symbol === sym);
    return x && +x.price > 0 ? +x.price : null;
}
function kisaKarar(s) {
    const k = KARAR[s.act] || KARAR.girme;
    return k.kisa + ((s.act === 'gir' || s.act === 'tut') && s.side ? ' · ' + yonAd(s.side) : '');
}
/** Uzmanin bu donem baktigi coinler (kendi coini disinda). */
function digerleri(id) {
    const a = ((council() || {}).agents || []).find(x => x && (ESKI[x.id] || x.id) === id);
    return a && Array.isArray(a.coins) ? a.coins.filter(c => c !== AJAN[id].coin) : [];
}
const masaAcik = () => KOK.classList.contains('masa-acik');
const gorunur = () => document.visibilityState !== 'hidden' && masaAcik();

/** ms kadar bekler; duraklatilmisken ya da sayfa gizliyken sure islemez. Kesilirse false. */
function bekle(ms) {
    const n = nesil;
    return new Promise(r => {
        let kalan = ms, son = performance.now();
        const tik = () => {
            if (n !== nesil) return r(false);
            const t = performance.now();
            if (!durdu && gorunur()) kalan -= (t - son) * hiz;
            son = t;
            if (kalan <= 0) return r(true);
            setTimeout(tik, Math.max(16, Math.min(120, kalan / hiz)));
        };
        setTimeout(tik, Math.max(16, Math.min(120, ms / hiz)));
    });
}

// ---------------------------------------------------------------- sayfa
function kur() {
    const kok = document.getElementById('yuvarlak-masa');
    kok.textContent = '';
    const sahne = D.sahne = el('section', 'masa-sahne');
    sahne.setAttribute('aria-label', 'Yuvarlak masa');
    D.tuval = el('canvas');
    D.tuval.setAttribute('aria-hidden', 'true');
    D.etiketler = el('div', 'masa-etiketler');
    D.etiket = {};
    for (const id of SIRA) {
        const t = el('div', 'masa-etiket');
        t.style.setProperty('--renk', AJAN[id].renk);
        D.etiket[id] = { kap: t, rol: el('small', '', AJAN[id].rol), ad: el('b', '', AJAN[id].ad) };
        t.append(el('i'), D.etiket[id].ad, D.etiket[id].rol);
        D.etiketler.append(t);
    }
    D.gundem = el('div', 'masa-gundem');
    D.balon = el('div', 'masa-balon');
    D.balon.setAttribute('aria-hidden', 'true');                // ayni metin tutanakta yazili
    const ust = el('div', 'ust');
    D.balonKim = el('b', 'kim');
    D.balonRol = el('span', 'rol');
    D.balonTon = el('em', 'ton');
    ust.append(D.balonKim, D.balonRol, D.balonTon);
    const govde = el('span', 'govde');
    D.balonTam = el('span', 'tam');
    D.balonYazi = el('span', 'yazilan');
    govde.append(D.balonTam, D.balonYazi);
    D.balon.append(ust, govde);
    D.muhur = el('div', 'masa-muhur');
    D.muhurAd = el('b');
    D.muhurAlt = el('small');
    D.muhur.append(D.muhurAd, D.muhurAlt);
    D.not = el('div', 'masa-not');
    D.not.hidden = true;
    D.canli = el('p', 'masa-canli');
    D.canli.setAttribute('aria-live', 'polite');
    sahne.append(D.tuval, D.etiketler, D.gundem, D.balon, D.muhur, D.not, D.canli, sorKur());

    const yan = el('aside', 'masa-yan');
    const sek = el('div', 'masa-sekme');
    sek.setAttribute('role', 'tablist');
    D.sekme = {};
    D.bolum = {};
    D.icerik = el('div', 'masa-icerik');
    for (const [k, baslik] of [['tutanak', 'Tutanak'], ['ekip', 'Ekip'], ['defter', 'Defter'], ['kasa', 'Gelir-Gider'], ['haber', 'Haberler']]) {
        const b = el('button', '', baslik);
        b.type = 'button';
        b.id = 'masa-sekme-' + k;
        b.setAttribute('role', 'tab');
        b.addEventListener('click', () => bolumAc(k));
        sek.append(b);
        D.sekme[k] = b;
        const g = el(k === 'tutanak' || k === 'defter' ? 'ol' : 'div', 'masa-bolum masa-' + k);
        g.setAttribute('role', 'tabpanel');
        g.setAttribute('aria-labelledby', b.id);
        D.bolum[k] = g;
        D.icerik.append(g);
    }
    D.bolum.tutanak.append(el('li', 'masa-bos', 'Konuşmalar burada yazıya dökülür.'));
    D.bolum.defter.append(el('li', 'masa-bos', 'Kayıt bekleniyor.'));
    D.bolum.kasa.append(el('p', 'masa-bos', 'Kasa verisi bekleniyor.'));
    D.bolum.haber.append(el('p', 'masa-bos', 'Haberler bekleniyor.'));
    const bilgi = el('p', 'masa-bilgi');
    bilgi.append('Her 15 dakikada masa toplanır: önce herkes kendi kaynaklarından Emrah’a rapor verir (Ekip sekmesi), sonra coinlere tek tek bakılır. ',
        'Tur bitince masa canlı takibe geçer: sert fiyat hareketleri, RSI’ın giriş çizgisine yaklaşması, açık işlemlerin hedefe uzaklığı, yeni haberler ve grafikler anında konuşulur; aynı şey tekrar edilmez. ',
        'Sunucuda yapay zekâ anahtarı varsa ekip her turda grafikleri ve haberleri kendi arasında da tartışır. ',
        el('b', '', 'Onayı şart:'), ' coinin uzmanı (yön ve zamanlama) ve İsmail (kasa). ',
        el('b', '', 'Danışman:'), ' Gül ve diğer uzmanlar; oyları kaydedilir, kararı değiştirmez. ',
        el('b', '', 'Soru:'), ' sunucuda anahtar varsa cevabı yapay zekâ (Gemini ya da Claude) yazar, yoksa masa kendi verisinden cevaplar; ajanlar konuşur ama işlem açamaz.');
    yan.append(sek, D.icerik, bilgi);
    kok.append(sahne, yan);
    ekipCiz();
    bolumAc('tutanak');
}

/** Sahnenin altindaki soru cubugu: yaz ya da mikrofonla sor; cevaplar istenirse sesli okunur. */
function sorKur() {
    const f = D.sor = el('form', 'masa-sor');
    f.setAttribute('aria-label', 'Masaya soru sor');
    D.sorDurum = el('p', 'masa-sor-durum');
    D.sorDurum.setAttribute('aria-live', 'polite');
    const satir = el('div', 'masa-sor-satir');
    D.mik = el('button', 'mik', '🎤');
    D.mik.type = 'button';
    D.mik.title = 'Sesle sor (konuş, bitince kendiliğinden gönderilir)';
    D.mik.setAttribute('aria-label', 'Sesle sor');
    D.mik.setAttribute('aria-pressed', 'false');
    D.mik.hidden = !(window.SpeechRecognition || window.webkitSpeechRecognition);
    D.mik.addEventListener('click', dinlemeAc);
    D.soru = el('input');
    D.soru.type = 'text';
    D.soru.maxLength = 400;
    D.soru.autocomplete = 'off';
    D.soru.placeholder = 'Masaya sor… örn. “Zübeyde, BTC için ne düşünüyorsun?”';
    D.soru.setAttribute('aria-label', 'Masaya sorulacak soru');
    try { sesAcik = localStorage.getItem(SES_ANAHTAR) !== '0'; } catch (e) { /* gizli sekme */ }
    try { yoklukBas = +localStorage.getItem(ZIYARET) || 0; } catch (e) { /* gizli sekme */ }
    D.ses = el('button', 'ses');
    D.ses.type = 'button';
    D.ses.hidden = !('speechSynthesis' in window) && !window.Audio;
    D.ses.addEventListener('click', () => sesDegis(!sesAcik));
    sesDegis(sesAcik, true);
    D.gonder = el('button', 'gonder', 'Sor');
    D.gonder.type = 'submit';
    satir.append(D.mik, D.soru, D.ses, D.gonder);
    f.append(D.sorDurum, satir);
    f.addEventListener('submit', e => { e.preventDefault(); sor(D.soru.value); });
    if ('speechSynthesis' in window) {
        const al = () => {
            const iyi = v => /natural|online|neural|enhanced|premium|geli[sş]mi[sş]|google/i.test(v.name) ? 0 : 1;
            const tr = speechSynthesis.getVoices().filter(v => /^tr([-_]|$)/i.test(v.lang || '')).sort((a, b) => iyi(a) - iyi(b));
            const k = v => KADIN_SES.test(v.name), e = v => !k(v) && ERKEK_SES.test(v.name);
            turkSes = { e: tr.filter(e), k: tr.filter(k), b: tr.filter(v => !k(v) && !e(v)) };
        };
        al();
        speechSynthesis.addEventListener('voiceschanged', al);
    }
    return f;
}

function sesDegis(acik, ilk) {
    sesAcik = acik;
    D.ses.textContent = acik ? '🔊' : '🔇';
    D.ses.title = acik ? 'Cevaplar sesli okunuyor (kapatmak için tıkla)' : 'Cevaplar sesli okunmuyor (açmak için tıkla)';
    D.ses.setAttribute('aria-label', 'Cevapları sesli oku');
    D.ses.setAttribute('aria-pressed', String(acik));
    if (ilk) return;
    try { localStorage.setItem(SES_ANAHTAR, acik ? '1' : '0'); } catch (e) { /* gizli sekme */ }
    if (!acik) sesKes();
}

function bolumAc(k) {
    for (const [x, b] of Object.entries(D.sekme)) {
        b.setAttribute('aria-selected', String(x === k));
        b.tabIndex = x === k ? 0 : -1;
        D.bolum[x].hidden = x !== k;
    }
    D.icerik.scrollTop = k === 'tutanak' ? D.icerik.scrollHeight : 0;
}

function dugmeler() {
    const kap = document.getElementById('masaDugmeler');
    if (!kap) return;
    kap.textContent = '';
    const yap = (isaretci, yazi, baslik, fn) => {
        const b = el('button', '', isaretci);
        b.type = 'button';
        b.title = baslik;
        b.setAttribute('aria-label', baslik);
        if (yazi) b.append(el('span', '', yazi));
        b.addEventListener('click', fn);
        kap.append(b);
        return b;
    };
    yap('−', '', 'Uzaklaş', () => S && S.yakinlas(1 / 1.2));
    yap('+', '', 'Yakınlaş', () => S && S.yakinlas(1.2));
    D.don = yap('↻', 'Döndür', 'Masanın etrafında dön', () => {
        const a = D.don.getAttribute('aria-pressed') !== 'true';
        D.don.setAttribute('aria-pressed', String(a));
        if (S) S.don(a);
    });
    D.don.setAttribute('aria-pressed', 'false');
    D.oynat = yap('⏸', 'Durdur', 'Konuşmayı durdur', () => oynatDegis(!durdu));
    yap('⏭', 'Sonraki', 'Sonraki coine geç', sonraki);
}

function oynatDegis(dur) {
    durdu = dur;
    D.oynat.firstChild.textContent = dur ? '▶' : '⏸';
    D.oynat.lastChild.textContent = dur ? 'Oynat' : 'Durdur';
    D.oynat.title = dur ? 'Konuşmayı sürdür' : 'Konuşmayı durdur';
    D.oynat.setAttribute('aria-label', D.oynat.title);
    sesDuraklat(dur);
}

function sekme() {
    const acik = masaAcik();
    for (const a of document.querySelectorAll('.sekmeler [data-sayfa]')) {
        const s = (a.dataset.sayfa === 'masa') === acik;
        a.classList.toggle('secili', s);
        if (s) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    }
    if (acik) {
        scrollTo(0, 0);
        if (!kuruldu) baslat();
        boyAyarla();
    } else {
        scrollTo(0, panelY);
        sesKes();
    }
    if (S) S.calistir(gorunur());
}

function boyAyarla() {
    const kok = document.getElementById('yuvarlak-masa');
    if (!kok || !masaAcik()) return;
    const ust = kok.getBoundingClientRect().top + scrollY;
    kok.style.setProperty('--masa-boy', Math.max(560, Math.round(innerHeight - ust - 14)) + 'px');
}

function olcu() {
    W = D.sahne.clientWidth || 1;
    H = D.sahne.clientHeight || 1;
    altyazi = W < 640;
    D.sahne.classList.toggle('dar', W < 760);
    D.balon.classList.toggle('altyazi', altyazi);
    if (S) S.boyutla(W, H);
    balonOlc();
    yerlestir();
}

function balonOlc() {
    balonW = D.balon.offsetWidth;
    balonH = D.balon.offsetHeight;
}

/** Isim etiketleri ve konusma balonu ajanlarin basinin ustunde (her cizilen karede). */
function yerlestir() {
    kareSay++;
    if (!S || !D.sahne) return;
    for (const id of SIRA) {
        const p = S.nerede(id), t = D.etiket[id].kap;
        if (!p) continue;
        t.style.visibility = p.x < -30 || p.x > W + 30 || p.y < 24 || p.y > H + 30 ? 'hidden' : '';
        t.style.transform = 'translate(' + p.x.toFixed(1) + 'px,' + p.y.toFixed(1) + 'px) translate(-50%,-100%)';
    }
    if (!konusan || altyazi) return;
    const p = S.nerede(konusan);
    if (!p) return;
    const x = Math.max(8, Math.min(W - balonW - 8, p.x - balonW / 2));
    const y = Math.max(60, Math.min(H - balonH - 150, p.y - 50 - balonH));
    D.balon.style.transform = 'translate(' + x.toFixed(1) + 'px,' + y.toFixed(1) + 'px)';
    D.balon.style.setProperty('--kuyruk', Math.max(18, Math.min(balonW - 18, p.x - x)).toFixed(1) + 'px');
}

function suruklemeKur() {
    if (duz) return;
    let x = 0, y = 0, id = null;
    D.tuval.addEventListener('pointerdown', e => {
        id = e.pointerId;
        x = e.clientX;
        y = e.clientY;
        D.tuval.setPointerCapture(id);
    });
    D.tuval.addEventListener('pointermove', e => {
        if (e.pointerId !== id) return;
        S.cevir(e.clientX - x, e.clientY - y);
        x = e.clientX;
        y = e.clientY;
    });
    const bitir = e => { if (e.pointerId === id) id = null; };
    D.tuval.addEventListener('pointerup', bitir);
    D.tuval.addEventListener('pointercancel', bitir);
    D.tuval.addEventListener('wheel', e => {
        if (innerWidth <= 1100) return;                           // dar ekranda sayfa kaysin
        e.preventDefault();
        S.yakinlas(e.deltaY < 0 ? 1.1 : 1 / 1.1);
    }, { passive: false });
}

// ---------------------------------------------------------------- 3B cizilemezse
function duzSahne(kap) {
    kap.classList.add('duz');
    const masa = el('div', 'duz-masa'), ekran = el('div', 'duz-ekran', 'Yuvarlak masa');
    masa.append(ekran);
    kap.insertBefore(masa, D.etiketler);
    const ACI = { sude: 0, tugra: 60, ismail: 120, emrah: 180, gul: 240, zubeyde: 300 }, koltuk = {};
    for (const id of SIRA) {
        koltuk[id] = el('div', 'duz-koltuk', AJAN[id].ad[0]);
        koltuk[id].style.setProperty('--renk', AJAN[id].renk);
        kap.insertBefore(koltuk[id], D.etiketler);
    }
    const yer = id => {
        const a = ACI[id] * Math.PI / 180, r = Math.min(W * .36, H * .42);
        return { x: W / 2 + Math.sin(a) * r, y: H * .5 + Math.cos(a) * r * .62 };
    };
    return {
        ac: () => Promise.resolve(), calistir() {}, ekran() {}, panoCiz() {}, yakinlas() {}, don() {}, cevir() {}, oy() {}, dinle() {},
        boyutla() {
            for (const id of SIRA) {
                const p = yer(id);
                koltuk[id].style.transform = 'translate(' + p.x + 'px,' + p.y + 'px)';
            }
        },
        konus(id) { for (const k of SIRA) koltuk[k].classList.toggle('konusuyor', k === id); },
        sus() { for (const k of SIRA) koltuk[k].classList.remove('konusuyor'); },
        karar: () => new Promise(r => setTimeout(r, 500)),
        coin(o) {
            ekran.textContent = (o.ad || '') + '  ' + (o.fiyat || '');
            ekran.style.setProperty('--k', o.cerceve || o.renk || '#7ee7ff');
        },
        nerede(id) { const p = yer(id); return { x: p.x, y: p.y - 30 }; },
        bilgi: () => ({ duz: true })
    };
}

// ---------------------------------------------------------------- baslangic
async function baslat() {
    kuruldu = true;
    kur();
    dugmeler();
    try {
        if (!window.WebGLRenderingContext) throw new Error('WebGL yok');
        araclar = await import('/assets/masa3d.js?v=' + SURUM);
        S = araclar.sahneKur(D.tuval, SIRA.map(id => ({ id, renk: AJAN[id].renk })), { sakin: SAKIN, kare: yerlestir });
    } catch (e) {
        console.info('[masa] 3B sahne kurulamadı, düz görünüm:', e && e.message);
        araclar = null;
        duz = true;
        D.tuval.remove();
        S = duzSahne(D.sahne);
    }
    olcu();
    new ResizeObserver(olcu).observe(D.sahne);
    addEventListener('resize', boyAyarla);
    suruklemeKur();
    S.calistir(gorunur());
    if (duz) setInterval(() => { if (gorunur()) yerlestir(); }, 200);
    S.coin({ ad: 'MASA', renk: '#7ee7ff', fiyat: '', alt: 'Veri bekleniyor', closes: [] });
    isiklar = S.ac();                                           // oda isiklari yanar
    tazele();
    setInterval(tazele, 2000);
    akis();
}

// ---------------------------------------------------------------- konusma akisi
async function akis() {
    for (;;) {
        while (sohbet) await uyu(250);                          // soruya cevap verilirken masa bekler
        const n = nesil;
        try {
            const c = council(), ss = c ? oturumlar(c) : [];
            if (!ss.length) {
                bosGoster();
                await bekle(1500);
                continue;
            }
            D.not.hidden = true;
            const slot = turSaati(c);
            gundemCiz(ss);
            if (!acildi) {
                acildi = true;
                await Promise.race([isiklar || Promise.resolve(), bekle(6500)]);    // oda isiklari yanar
                if (n !== nesil) continue;
            }
            if (raporTur !== slot) {                                // tur basinda herkes raporunu verir (turda bir kez)
                const ilk = !raporTur;
                raporTur = slot;
                yorumIste(slot);                                    // yapay zeka tartismasi raporlar surerken hazirlanir
                if (!(await raporlar(ss, slot, ilk))) continue;
            }
            // Turun oturumlari bir kez oynanir. Sonra masa canli takibe gecer; kullanici bir coin secerse
            // (gundem dugmesi ya da Sonraki) yalniz o oturum yeniden oynanir.
            if (hedef || oynanan !== slot) {
                const tek = oynanan === slot;
                let i = 0;
                if (hedef) {
                    i = Math.max(0, ss.findIndex(s => s.sym === hedef));
                    hedef = null;
                }
                let kesildi = false;
                for (; i < ss.length; i++) {
                    if (!(await oturum(ss[i], i, ss, slot))) { kesildi = true; break; }
                    if (tek || turSaati(council()) !== slot) break;     // yeni mum geldi
                }
                if (kesildi || n !== nesil || turSaati(council()) !== slot) continue;
                if (!tek) {
                    oynanan = slot;
                    await turSonu(slot);
                    if (n !== nesil) continue;
                }
            }
            await canli(slot);
        } catch (e) {
            console.warn('[masa]', e);
            await bekle(3000);
        }
    }
}

function kes() {
    nesil++;
    konusan = null;
    S.sus();
    D.balon.classList.remove('acik');
    D.muhur.classList.remove('goster');
    for (const id of SIRA) D.etiket[id].kap.classList.remove('konusuyor');
    oylariSil();
    sesKes();
}

function sonraki() {
    const ss = council() ? oturumlar(council()) : [];
    if (!ss.length) return;
    const i = ss.findIndex(s => s.sym === simdi);
    hedef = ss[(i + 1) % ss.length].sym;
    if (durdu) oynatDegis(false);
    kes();
}

/** Tur basi: her ajan kendi kaynaklarindan Emrah'a rapor verir, Emrah ozetler. Kesilirse false. */
async function raporlar(ss, slot, ilk) {
    tutanakBaslik((ilk ? 'Açılış' : 'Yeni tur') + ' · saat ' + saat(slot) + ' mumu · raporlar');
    const eski = Date.now() - slot > 40 * 60 * 1000, no = Math.floor(slot / M15), liste = ss.map(s => s.s).join(', ');
    const acis = (ilk ? 'Masa toplandı. ' : ['Yeni tur. ', 'Saat ' + saat(slot) + ' mumu kapandı, yeni tur. ', 'Yeni mum, yeni tur. '][no % 3]) +
        (eski ? 'Elimizdeki son kayıt saat ' + saat(slot) + ' mumu; yeni kayıt gelmedi, bot duruyor olabilir. ' : '') +
        (ilk || no % 3 === 0 ? 'Önce herkes kendi alanından raporunu versin; sonra ' + ss.length + ' coine tek tek bakacağız: ' + liste + '.'
            : no % 3 === 1 ? 'Kısa raporlar, sonra ' + ss.length + ' coin: ' + liste + '. Son turdan beri ne değişti, onu duyalım.'
            : 'Raporları alayım, ardından coinlere geçeriz: ' + liste + '.');
    if (!(await soyle('emrah', null, acis, ''))) return false;
    if (yoklukBas && Date.now() - yoklukBas > YOKLUK) {             // uzun sure bakilmadiysa once olanlari anlat
        let metin = '';
        try { metin = yoklukOzeti(yoklukBas); } catch (e) { console.warn('[masa] ozet', e); }
        if (metin && !(await soyle('emrah', null, metin, ''))) return false;
    }
    yoklukBas = 0;
    for (let k = 0; k < 6 && !piyasa; k++) if (!(await bekle(500))) return false;     // BTC, ETH, SOL fiyatlari gelsin
    for (const id of ['zubeyde', 'sude', 'tugra', 'gul', 'ismail']) {
        let metin = '';
        try { metin = raporMetni(id); } catch (e) { console.warn('[masa] rapor', id, e); }
        if (!metin) continue;
        sonRapor[id] = { metin, t: Date.now() };
        ekipCiz();
        raporEkrani(id, ss);
        if (!(await soyle(id, 'emrah', metin, ''))) return false;
    }
    raporEkrani('emrah', ss);
    const f = (council() || {}).feed || {}, ozet = [];
    if (f.btc !== null && f.btc !== undefined) ozet.push('BTC ' + yonKisa(+f.btc));
    if (f.eth !== null && f.eth !== undefined) ozet.push('ETH ' + yonKisa(+f.eth));
    if (f.fng !== null && f.fng !== undefined) ozet.push('korku endeksi ' + f.fng);
    const son = 'Raporlar bende' + (ozet.length ? ': ' + ozet.join(', ') : '') + '. Şimdi coinlere tek tek bakıyoruz; kararı botun test edilmiş kuralı verir, raporlarınız tutanağa geçti.';
    sonRapor.emrah = { metin: son, t: Date.now() };
    ekipCiz();
    return soyle('emrah', null, son, '');
}

/** Rapor verilirken masanin ortasindaki ekran: uzmanin coini, gundem ya da kasa. */
function raporEkrani(id, ss) {
    const f = (council() || {}).feed || {}, dca = (window.__lastState || {}).dca || {};
    if (UZMAN.includes(id)) {
        const x = kendiCoini(id, ss);
        S.coin({ ad: x.c, renk: COIN_RENK[x.c] || '#7ee7ff', closes: (x.closes || []).filter(v => v > 0), fiyat: x.px ? fiyat(x.px) + '$' : '',
            fark: typeof x.ch === 'number' ? '24 saatte ' + yuzde(x.ch) : '', alt: ad(id) + ' · tur başı raporu' });
    } else if (id === 'gul') {
        S.coin({ ad: 'GÜNDEM', para: 'HABER', renk: AJAN.gul.renk, closes: [], fiyat: typeof f.fng === 'number' ? 'Korku ' + f.fng : '',
            fark: f.ts ? (f.ok || 0) + '/' + (f.all || 0) + ' kaynak' : '', alt: 'Gül · haber siteleri, forumlar, sosyal medya' });
    } else if (id === 'ismail') {
        S.coin({ ad: 'KASA', para: '$', renk: AJAN.ismail.renk, closes: [], fiyat: dca.equity !== undefined ? sayi(dca.equity) + '$' : '',
            fark: dca.equity !== undefined ? 'açık ' + dolar(dca.open_pnl) : '', alt: 'İsmail · Binance hesabı' });
    } else S.coin({ ad: 'RAPORLAR', para: 'MASA', renk: AJAN.emrah.renk, closes: [], fiyat: '', alt: 'Emrah raporları topladı · sırada coinler' });
}

/** Bir ajanin tur basi raporu: yalniz eldeki gercek veriden (fiyat, trend, haber, forum, kasa). */
function raporMetni(id) {
    const c = council() || {}, f = c.feed || {}, dca = (window.__lastState || {}).dca || {};
    const taze = f.ts && Date.now() - f.ts < 3 * 3600 * 1000;
    const botCoin = k => (dca.coins || []).find(x => x && typeof x.symbol === 'string' && x.symbol.split('/')[0] === k);
    if (UZMAN.includes(id)) {
        const k = AJAN[id].coin, p = (piyasa && piyasa.coins && piyasa.coins[k]) || {}, fc = taze ? (f.coins || {})[k] : null, bot = botCoin(k);
        const px = +p.px || (bot && +bot.price) || 0, s = [];
        let ilk = k + ' raporu: ' + (px ? fiyat(px) + '$' : 'fiyat henüz gelmedi');
        if (typeof p.ch24 === 'number') ilk += ', 24 saatte %' + sayi(Math.abs(p.ch24), 1) + (p.ch24 >= 0 ? ' yükseldi' : ' düştü');
        s.push(ilk + '.');
        const once_ = sonDeger[k];                                  // son turdan beri ne degisti
        if (px && once_ && once_.px > 0 && Date.now() - once_.t < 50 * 60 * 1000) {
            const d = (px / once_.px - 1) * 100;
            s.push(Math.abs(d) < .05 ? 'Son rapordan beri fiyat yerinde sayıyor.' : 'Son rapordan beri ' + degisim(d) + '.');
        }
        if (px) sonDeger[k] = { px, t: Date.now() };
        const trend = k === 'BTC' ? f.btc : k === 'ETH' ? f.eth : bot ? bot.votes : null, rsi = +p.rsi || (bot && +bot.rsi) || 0, y = [];
        if (typeof trend === 'number') y.push('4 saatlik trend ' + yon(trend));
        if (rsi) y.push('15 dakikalık RSI ' + sayi(rsi, 0) + (rsi >= 70 ? ', ısınmış' : rsi <= 30 ? ', çok satılmış' : ''));
        if (y.length) s.push(y.join('; ') + '.');
        if (fc) {
            if (fc.alert && fc.alert.t) s.push('Dikkat, riskli haber: “' + kisalt(fc.alert.t, 90) + '”.');
            else if (fc.news) s.push('Haberlerde ' + fc.news + ' ' + k + ' başlığı: ' + (fc.pos || 0) + ' olumlu, ' + (fc.neg || 0) + ' olumsuz.');
            else s.push('Son 24 saatte ' + k + ' haberi çıkmadı.');
            if (fc.topic && fc.topic.t) s.push('Forumda son konu (' + kisalt(fc.topic.s, 30) + '): “' + kisalt(fc.topic.t, 80) + '”.');
        }
        const diger = digerleri(id).map(x => { const r = botCoin(x); return r && typeof r.votes === 'number' ? x + ' ' + yonKisa(r.votes) : null; }).filter(Boolean);
        if (diger.length) s.push('Bu dönem bana verilenler: ' + diger.join(', ') + '.');
        if (bot && bot.deal) s.push('Bizde açık ' + (bot.deal.side === 'long' ? 'LONG' : 'SHORT') + ' işlem var, şu an ' + dolar(bot.deal.pnl) + '.');
        else if (!bot) s.push('Bot ' + k + ' ile işlem yapmıyor; piyasanın yönünü görmek için izliyorum.');
        return s.join(' ');
    }
    if (id === 'gul') {
        if (!f.ts) return 'Gündem raporu: haber toplayıcı henüz bir tur tamamlamadı; bot açıkken 10 dakikada bir tarıyorum.';
        const s = ['Gündem raporu: ' + (f.all ? f.ok + '/' + f.all + ' kaynak tarandı' : 'kaynaklar tarandı') + ' (' + once(f.ts) + ').'];
        if (!taze) s.push('Son taramanın üstünden 3 saatten çok geçti, bilgiler eski olabilir.');
        if (typeof f.fng === 'number') s.push('Korku endeksi ' + f.fng + ': ' + korku(f.fng) + '.');
        if (f.alert && f.alert.t) s.push('Uyarı: “' + kisalt(f.alert.t, 90) + '” (' + kisalt(f.alert.s, 24) + ').');
        const heads = (f.heads || []).filter(h => h && h.t && (!f.alert || h.t !== f.alert.t));
        const h = heads.find(x => / TR$|Coin-Turk|Bitcoin Sistemi/.test(x.s || '')) || heads[0];
        if (h) s.push('Öne çıkan: “' + kisalt(h.t, 90) + '” (' + kisalt(h.s, 24) + ').');
        const cok = Object.entries(f.coins || {}).filter(([, x]) => x && x.news > 0).sort((a, b) => b[1].news - a[1].news)[0];
        if (cok && taze) s.push('En çok konuşulan ' + cok[0] + ': son 24 saatte ' + cok[1].news + ' haber.');
        return s.join(' ');
    }
    if (id === 'ismail') {
        if (dca.equity === undefined) return 'Kasa raporu: hesap verisi henüz gelmedi.';
        const s = ['Kasa raporu: bakiye ' + sayi(dca.equity) + '$.'], acik = (dca.coins || []).filter(x => x && x.deal).length;
        s.push(acik ? acik + ' açık işlem, şu an ' + dolar(dca.open_pnl) + '; kapanınca kesinleşir.' : 'Açık işlem yok.');
        s.push('Bugün kesinleşen ' + dolar(dca.day_pnl) + (dca.day_closed ? ' (' + dca.day_closed + ' işlem)' : '') + ', toplam ' + dolar(dca.pnl_total) + '.');
        const cap = +dca.cap_usd || 0, top = +dca.total_notional || 0;
        if (cap) s.push('Pozisyon ' + sayi(top, 0) + '$, sınır ' + sayi(cap, 0) + '$' + (top > cap * .8 ? '; sınıra yakınız, yeni işleme yer az.' : '.'));
        if (dca.blocked) s.push('Güvenlik molasındayız: yeni işlem açılmıyor.');
        return s.join(' ');
    }
    return '';
}

const join = l => l.length < 2 ? l.join('') : l.slice(0, -1).join(', ') + ' ve ' + l[l.length - 1];   // "A, B ve C"
const acikMetin = x => x.symbol.split('/')[0] + ' ' + (x.deal.side === 'long' ? 'LONG' : 'SHORT')
    + (typeof x.deal.pnl_pct === 'number' ? ' %' + sayi(Math.abs(x.deal.pnl_pct), 1) + (x.deal.pnl_pct >= 0 ? ' kârda' : ' ekside') : '');
const botCoinleri = () => (((window.__lastState || {}).dca || {}).coins || []).filter(x => x && typeof x.symbol === 'string');

/** Masaya uzun sure bakilmadiysa: o andan beri defterde acilan, eklenen, kapanan islemler; simdi acik olanlar; bakiye. */
function yoklukOzeti(t0) {
    const c = council() || {}, dca = (window.__lastState || {}).dca || {};
    const l = (Array.isArray(c.ledger) ? c.ledger : []).filter(x => x && typeof x.s === 'string' && +x.t > 0);
    const yeni = l.filter(x => +x.t > t0), sa = Math.max(1, Math.round((Date.now() - t0) / 3600000));
    const s = ['Hoş geldin. Sen yokken, son ' + (sa >= 48 ? Math.round(sa / 24) + ' günde' : sa + ' saatte') + ' olanları özetleyeyim.'];
    const gir = yeni.filter(x => x.k === 'gir'), ek = yeni.filter(x => x.k === 'ek'), kap = yeni.filter(x => x.k === 'kapandi');
    if (gir.length) s.push(gir.length + ' işlem açıldı: ' + gir.slice(0, 6).map(x => x.s + ' ' + yonAd(+x.d)).join(', ') + (gir.length > 6 ? ' ve diğerleri' : '') + '.');
    if (ek.length) s.push(ek.length + ' ek emir doldu: fiyat ters gidince aynı tutar eklendi.');
    if (kap.length) {
        const net = kap.reduce((a, x) => a + (+x.n || 0), 0), kz = kap.filter(x => +x.n > 0).length;
        s.push((kap.length === 1 ? '1 işlem ' + (kz ? 'kârla' : 'zararla') + ' kapandı'
            : kap.length + ' işlem kapandı, ' + (kz === kap.length ? 'hepsi kârla' : kz === 0 ? 'hepsi zararla' : kz + ' tanesi kârla')) + '; toplam ' + dolar(net) + '.');
    }
    if (!gir.length && !ek.length && !kap.length) s.push('Bu sürede yeni işlem olmadı.');
    if (yeni.length && yeni.length >= l.length && l.length >= 20) s.push('Defterde yalnız son ' + l.length + ' kayıt görünüyor; daha öncesi bu özete girmedi.');
    const acik = botCoinleri().filter(x => x.deal);
    s.push(acik.length ? 'Şu an açık: ' + acik.map(acikMetin).join(', ') + '.' : 'Şu an açık işlem yok.');
    if (dca.equity !== undefined) s.push('Bakiye ' + sayi(dca.equity) + '$; bugün kesinleşen ' + dolar(dca.day_pnl) + ', toplam ' + dolar(dca.pnl_total) + '.');
    return s.join(' ');
}

/** Tur sonunda Emrah: yonler, bu turun kararlari, siradaki isleme en yakin coin, acik islemler, ekibin oylari. */
function turOzeti(sonra) {
    const c = council(), ss = c ? oturumlar(c) : [], dca = (window.__lastState || {}).dca || {}, r = dca.rule || {};
    const lo = +r.rsi_low || 35, hi = +r.rsi_high || 65, co = botCoinleri(), k = x => x.symbol.split('/')[0];
    if (!ss.length || !co.length) return '';
    const s = ['Tur özeti.'], yy = [], up = co.filter(x => x.dir === 1).map(k), dn = co.filter(x => x.dir === -1).map(k), yok = co.filter(x => x.dir === 0).map(k);
    if (up.length) yy.push(join(up) + ' alım tarafında');
    if (dn.length) yy.push(join(dn) + ' satış tarafında');
    if (yok.length) yy.push(join(yok) + ' yönsüz');
    if (yy.length) s.push('Yön: ' + yy.join('; ') + '.');
    const gir = ss.filter(x => x.act === 'gir'), kap = ss.filter(x => x.act === 'kapat');
    s.push(gir.length ? 'Bu tur girdik: ' + gir.map(x => x.s + ' ' + yonAd(x.side)).join(', ') + '.' : 'Bu tur yeni giriş yok.');
    if (kap.length) s.push('Yön döndüğü için kapattık: ' + join(kap.map(x => x.s)) + '.');
    const aday = co.filter(x => !x.deal && !x.busy && !x.foreign && (x.dir === 1 || x.dir === -1) && typeof x.rsi === 'number')
        .map(x => ({ c: k(x), y: x.dir, rsi: x.rsi, f: x.dir === 1 ? x.rsi - lo : hi - x.rsi })).sort((a, b) => a.f - b.f);
    if (aday.length) {
        const a = aday[0];
        s.push('Sıradaki işleme en yakın ' + a.c + ': RSI ' + sayi(a.rsi, 0) + '; ' + (a.y > 0 ? sayi(lo, 0) + ' altına inerse LONG' : sayi(hi, 0) + ' üstüne çıkarsa SHORT') + ' açarız.');
    }
    const acik = co.filter(x => x.deal);
    if (acik.length) s.push('Açık işlemler: ' + acik.map(acikMetin).join(', ') + '.');
    let arti = 0, eksi = 0;
    for (const x of ss) for (const [kim, v] of Object.entries(x.votes || {})) if (kim !== 'emrah') { if (v > 0) arti++; else if (v < 0) eksi++; }
    if (arti + eksi) s.push('Ekibin oyları: ' + arti + ' olumlu, ' + eksi + ' temkinli; kararı botun test edilmiş kuralı verdi.');
    s.push('Sıradaki tur saat ' + saat(sonra) + ' mumu kapanınca. O zamana kadar canlı takipteyiz: yeni ne olursa hemen konuşuruz.');
    return s.join(' ');
}

/** Masa gorunurken son gorulme anini saklar. Sekme acik kalip uzun sure bakilmadiysa turu ozetle yeniden baslatir. */
function gorulduYaz() {
    if (!gorunur()) return;
    const t = Date.now();
    if (goruldu && t - goruldu > YOKLUK && !yoklukBas) {
        yoklukBas = goruldu;
        if (acildi && !sohbet) { raporTur = 0; oynanan = 0; kes(); }
    }
    goruldu = t;
    try { localStorage.setItem(ZIYARET, String(t)); } catch (e) { /* gizli sekme */ }
}

async function oturum(s, i, ss, slot) {
    const n = nesil;
    simdi = s.sym;
    gundemSec(s.sym);
    D.tur && (D.tur.textContent = 'Saat ' + saat(slot) + ' mumu · ' + (i + 1) + '/' + ss.length);
    coinGoster(s);
    ekranlar(s, ss);
    tutanakBaslik(s.s + ' · saat ' + saat(s.t) + ' mumu');
    oylariSil();
    const konustu = new Set();
    for (const [kim, metin, ton] of s.lines) {
        if (!AJAN[kim] || typeof metin !== 'string') continue;
        if (ton === '!') {                                          // susanlar da oyunu gosterir
            for (const id of SIRA) if (id !== 'emrah' && !konustu.has(id)) oyGoster(id, s.votes);
        }
        const kime = kim === 'emrah' ? (ton === '!' ? null : s.by) : UZMAN.includes(kim) && kim !== s.by ? s.by : 'emrah';
        if (!(await soyle(kim, kime, metin, ton))) return false;
        if (!konustu.has(kim) && (kim !== 'emrah' || ton === '!')) {
            konustu.add(kim);
            oyGoster(kim, s.votes);
        }
    }
    const k = KARAR[s.act] || KARAR.girme;
    coinGoster(s, k.renk);
    await Promise.race([S.karar(s.act in KARAR ? s.act : 'girme'), bekle(2600)]);
    if (n !== nesil) return false;
    D.muhur.style.setProperty('--renk', k.renk);
    D.muhurAd.textContent = k.ad;
    D.muhurAlt.textContent = s.s + (s.act === 'gir' ? ' · ' + yonAd(s.side) : s.act === 'tut' ? ' · ' + yonAd(s.side) + ' açık kalıyor'
        : s.act === 'kapat' ? ' · yön döndü' : ' · bekleniyor');
    D.muhur.classList.remove('goster');
    void D.muhur.offsetWidth;
    D.muhur.classList.add('goster');
    D.canli.textContent = s.s + ': ' + k.ad + '.';
    if (!(await bekle(SAKIN ? 3600 : 3000))) return false;
    D.muhur.classList.remove('goster');
    D.balon.classList.remove('acik');
    konusan = null;
    oylariSil();
    coinGoster(s);
    return bekle(700);
}

async function turSonu(slot) {
    simdi = null;
    gundemSec(null);
    const sonra = slot + M15, eski = Date.now() - slot > 40 * 60 * 1000;
    let metin = '';
    if (!eski) try { metin = turOzeti(sonra); } catch (e) { console.warn('[masa] tur ozeti', e); }
    if (!metin) metin = eski ? 'Tur bitti. Yeni kayıt gelmedi (son kayıt saat ' + saat(slot) + '). Bot çalışınca masa her 15 dakikada yeniden toplanır; bu arada fiyatları canlı izliyoruz.'
        : 'Tur bitti. Sıradaki değerlendirme saat ' + saat(sonra) + ' mumu kapanınca; o zamana kadar piyasayı canlı izliyoruz.';
    tutanakBaslik('Ara');
    if (!(await soyle('emrah', null, metin, ''))) return;
    D.balon.classList.remove('acik');
    konusan = null;
    await turBekle(slot, 4000);
}

// ---------------------------------------------------------------- canli takip (turlar arasi)
// Tur oynandiktan sonra ayni konusma yeniden oynatilmaz. Masa sonraki tura kadar canli veriyi izler (app.js'in
// 5 sn'de bir yeniledigi bot verisi, dakikada bir /api/masa/piyasa grafikleri, Gul'un haberleri) ve yalniz yeni
// olani konusur. Her konu bir anahtarla kaydedilir: ayni sey ayni mumda iki kez soylenmez. Oncelik sirasi:
// defterdeki yeni isler, yapay zeka tartismasi, RSI'in giris cizgisi, acik islemler, sert hareketler, haberler,
// grafik okumalari, genel hava. Hicbir cumle emir vermez; karari botun test edilmis kurali verir.
function degisim(v, sure) {
    v = +v || 0;
    return (sure ? sure + ' ' : '') + (Math.abs(v) < .05 ? 'yatay' : '%' + sayi(Math.abs(v), 1) + (v > 0 ? ' yükseldi' : ' düştü'));
}
const buyuk = s => s ? s.charAt(0).toLocaleUpperCase('tr-TR') + s.slice(1) : s;
const isaretli = v => (v > 0 ? '+' : '') + isaret(v);
const kod = x => x.symbol.split('/')[0];
const botCoin = k => botCoinleri().find(x => kod(x) === k) || null;
const pz = k => (piyasa && piyasa.coins && piyasa.coins[k]) || null;
const canliPx = k => { const p = pz(k), b = botCoin(k); return (p && +p.px) || (b && +b.price) || 0; };
const SIDE = d => d === 'long' || d > 0 ? 'LONG' : 'SHORT';
/** Ayni olay icin hep ayni cumle secilir (tohum: olayin anahtari): yeniden cizimde metin degismez. */
function sec(l, tohum) {
    let h = 7;
    for (const ch of String(tohum)) h = (h * 31 + ch.charCodeAt(0)) | 0;
    return l[Math.abs(h) % l.length];
}
function kural() {
    const r = (((window.__lastState || {}).dca || {}).rule) || {};
    return { lo: +r.rsi_low || 40, hi: +r.rsi_high || 60, tp: +r.tp_pct || 2, bol: +r.divisor || 7.2 };
}
const rsiYorum = r => r < 30 ? 'çok satılmış, yani kısa sürede çok düşmüş' : r < 45 ? 'zayıf' : r <= 55 ? 'dengede'
    : r <= 70 ? 'güçlü' : 'ısınmış, yani kısa sürede çok yükselmiş';
/** Masanin izledigi coinler: piyasa listesi (BTC, ETH, SOL ve botun coinleri). */
function izlenen() {
    const l = piyasa && Array.isArray(piyasa.liste) ? piyasa.liste.filter(x => typeof x === 'string') : Object.keys((piyasa && piyasa.coins) || {});
    for (const x of botCoinleri()) if (!l.includes(kod(x))) l.push(kod(x));
    return l;
}
/** Coinin uzmani: botun bu donem verdigi gorev, yoksa kendi coini (BTC Zubeyde, ETH Sude, SOL Tugra). */
function uzmanOf(k) {
    for (const a of ((council() || {}).agents || [])) {
        const id = a && (ESKI[a.id] || a.id);
        if (UZMAN.includes(id) && Array.isArray(a.coins) && a.coins.includes(k)) return id;
    }
    return UZMAN.find(id => AJAN[id].coin === k) || 'zubeyde';
}
function ekranCoin(k) {
    const p = pz(k), b = botCoin(k), px = canliPx(k);
    const rsi = p && typeof p.rsi === 'number' ? p.rsi : b && typeof b.rsi === 'number' ? b.rsi : null;
    S.coin({ ad: k, renk: COIN_RENK[k] || '#7ee7ff', closes: (p && Array.isArray(p.closes) ? p.closes : []).map(Number).filter(v => v > 0),
        fiyat: px ? fiyat(px) + '$' : '', fark: p && typeof p.ch24 === 'number' ? '24 saatte ' + yuzde(p.ch24) : '',
        alt: (rsi !== null ? 'RSI ' + sayi(rsi, 0) + '  ·  ' : '') + 'canlı  ·  ' + ad(uzmanOf(k)) });
}
function ekranCanli(slot) {
    const p = pz('BTC');
    S.coin({ ad: 'CANLI', para: 'CANLI', renk: '#7ee7ff', closes: p && Array.isArray(p.closes) ? p.closes.map(Number).filter(v => v > 0) : [],
        fiyat: p ? 'BTC ' + fiyat(p.px) + '$' : '', fark: p && typeof p.ch1 === 'number' ? '1 saatte ' + yuzde(p.ch1) : '',
        alt: 'Canlı takip  ·  sıradaki tur ' + saat(slot + M15) });
}
/** Metinde gecen ilk coin (ekranda gostermek icin). */
function coinBul(metin) {
    const adlar = { BTC: /bitcoin/i, ETH: /ethereum/i, SOL: /solana/i, ADA: /cardano/i, XRP: /ripple/i, DOGE: /dogecoin/i, AVAX: /avalanche/i };
    for (const k of izlenen()) if (new RegExp('(^|[^A-Za-z])' + k + '([^A-Za-z]|$)').test(metin) || (adlar[k] && adlar[k].test(metin))) return k;
    return '';
}

/** Tur tartismasini (yapay zeka) iste: tur basina bir kez; anahtar yoksa bir saat sorulmaz. */
function yorumIste(slot) {
    if (yorum.tur === slot || Date.now() < yorum.kapali || Date.now() - slot > 40 * 60 * 1000) return;
    yorum.tur = slot;
    yorum.j = null;
    yorum.is = gonder('/api/masa/yorum', { slot }).catch(() => ({ ok: false, hata: 'ag' })).then(j => {
        if (yorum.tur !== slot) return;
        j = j && typeof j === 'object' ? j : { ok: false, hata: 'http' };
        yorum.j = j;
        if (j.ok) yorum.durum = j.kaynak === 'claude' ? 'Claude' : 'Gemini';
        else if (j.hata === 'anahtar' || j.hata === 'sinir') { yorum.kapali = Date.now() + 3600 * 1000; yorum.durum = j.hata; }
        else if (j.hata === 'hizli') setTimeout(() => { if (yorum.tur === slot && !(yorum.j && yorum.j.ok)) { yorum.tur = 0; yorumIste(slot); } }, 12000);
    });
}

/** Yapay zeka cevap vermediyse nedenini tutanaga bir kez yaz. */
function yorumNotu() {
    const j = yorum.j;
    if (!j || j.ok || !j.hata || ['eski_tur', 'hizli', 'ag', 'http', 'tur_yok'].includes(j.hata)) return;
    const m = j.hata === 'anahtar'
        ? 'Yapay zekâ tartışması kapalı: sunucuya GEMINI_API_KEY (bedava) ya da ANTHROPIC_API_KEY eklenirse ekip her turda grafikleri ve haberleri kendi arasında tartışır. Şimdilik canlı yorumu masa kendi verisinden yapıyor.'
        : String(j.mesaj || '').slice(0, 220);
    if (!m || yorum.notlar.has(m)) return;
    yorum.notlar.add(m);
    tutanakNot(m);
}

/** Canli takipte soylenebilecek konular. Her biri: {k: anahtar, p: oncelik, g/ara: konu grubu ve en az bekleme, coin, satir}. */
function olaylar(slot) {
    const c = council() || {}, dca = (window.__lastState || {}).dca || {}, f = c.feed || {}, r = kural(), t = Date.now(), o = [];
    const ss = oturumlar(c), oturumu = k => ss.find(x => x.s === k);
    const izle = izlenen(), saatlik = Math.floor(t / 3600000);

    if (t - slot > 40 * 60 * 1000) {                                    // bot kayit yazmiyor
        o.push({ k: 'bayat:' + Math.floor(t / (20 * 60 * 1000)), p: 99, satir: [['emrah', null,
            'Botun son kaydı saat ' + saat(slot) + ' mumu; ' + Math.round((t - slot) / 60000) + ' dakikadır yeni tur yazılmadı. Bot çalışmıyorsa yeni işlem de açılmaz; fiyatları yine canlı izliyoruz.']] });
    }

    // 1. defterdeki yeni isler: acilan, eklenen, kapanan islemler
    const l = (Array.isArray(c.ledger) ? c.ledger : []).filter(x => x && typeof x.s === 'string' && +x.id > 0);
    for (const x of l.filter(x => defterBas !== null && +x.id > defterBas).sort((a, b) => a.id - b.id)) {
        const k = 'defter:' + x.id + ':' + x.k, u = uzmanOf(x.s), b = botCoin(x.s), d = b && b.deal, yn = SIDE(+x.d);
        if (soylenen.has(k)) continue;
        const os = oturumu(x.s);
        if (x.k === 'gir' && os && os.act === 'gir' && Math.abs(+x.t - os.t) < M15) { soylenen.set(k, t); continue; }   // oturumda duyuruldu
        let satir = null;
        if (x.k === 'gir') {
            satir = [[u, 'emrah', x.s + ' ' + yn + ' işlemi açıldı: ' + sayi(x.u) + '$, fiyat ' + fiyat(x.p) + '$.'],
                ['ismail', u, 'Kâr hedefi ortalamanın %' + sayi(r.tp, 0) + ' ' + (yn === 'LONG' ? 'üstü' : 'altı') + '. Pozisyon şimdi ' + sayi(dca.total_notional, 0) + '$, sınır ' + sayi(dca.cap_usd, 0) + '$.']];
        } else if (x.k === 'ek') {
            satir = [[u, 'ismail', x.s + '’de fiyat ters gitti, ' + Math.max(1, (+x.c || 2) - 1) + '. ek emir doldu (fiyat ' + fiyat(x.p) + '$).']];
            if (d) satir.push(['ismail', u, 'Ortalama ' + fiyat(d.entry) + '$’a çekildi, yeni kâr hedefi ' + fiyat(d.tp) + '$. ' +
                Math.max(0, (+d.max_orders || 6) - (+d.orders || 1)) + ' ek emir hakkı kaldı.']);
        } else if (x.k === 'kapandi') {
            const n = +x.n || 0;
            satir = [['ismail', 'emrah', x.s + ' ' + yn + ' işlemi kapandı' + (x.x ? ' (' + x.x + ')' : '') + ': ' + (+x.c || 1) + ' emir, net ' + dolar(n) + '.'],
                ['emrah', 'ismail', (n > 0 ? sec(['Güzel, kâr kasaya geçti.', 'Hedef çalıştı, kâr kesinleşti.'], k) : 'Zararla kapandı; kural bazen böyle keser, toplam sonuca bakıyoruz.') +
                    ' Bugün kesinleşen ' + dolar(dca.day_pnl) + '.']];
        } else if (x.k === 'girme') {
            satir = [[u, 'emrah', x.s + ' ' + yn + ' sinyali geldi ama girmedik' + (x.x ? ': ' + x.x : '') + '.']];
        } else if (x.k === 'dolmadi') {
            satir = [['ismail', 'emrah', x.s + ' ilk emri dolmadı; işlem iptal edildi, kasada bir şey değişmedi.']];
        }
        if (satir) o.push({ k, p: 100, coin: x.s, satir });
    }

    // 2. yapay zeka tur tartismasi (anahtar varsa)
    const y = yorum.tur === slot && yorum.j;
    if (y && y.ok && Array.isArray(y.satirlar)) {
        const sat = y.satirlar.map(x => ({ kim: AJAN[x && x.kim] ? x.kim : 'emrah', s: String((x && x.metin) || '').trim().slice(0, 700) })).filter(x => x.s);
        const kime = i => {                                             // onceki konusana doner; Emrah'in kapanisi masaya
            const x = sat[i], once_ = i ? sat[i - 1].kim : null;
            if (x.kim === 'emrah') return i === sat.length - 1 || !once_ ? null : once_;
            return once_ && once_ !== x.kim ? once_ : 'emrah';
        };
        if (sat.length) o.push({ k: 'yz:' + slot, p: 97, baslik: 'Serbest tartışma · yapay zekâ (' + (y.kaynak === 'claude' ? 'Claude' : 'Gemini') + ')', bul: true,
            satir: sat.map((x, i) => [x.kim, kime(i), x.s]) });
    }

    // 3. RSI giris cizgisine yaklasti mi (acik islemi olmayan, yonu belli coinler)
    for (const b of botCoinleri()) {
        if (b.deal || b.busy || b.foreign) continue;
        const k = kod(b), p = pz(k), rsi = p && typeof p.rsi === 'number' ? p.rsi : typeof b.rsi === 'number' ? b.rsi : null;
        if (rsi === null) continue;
        const mum = p && +p.mum > 0 ? +p.mum : Math.floor(t / M15) * M15, kapanis = saat(mum + M15), u = uzmanOf(k);
        if (b.dir === 1 || b.dir === -1) {
            const long = b.dir === 1, cizgi = long ? r.lo : r.hi, fark = long ? rsi - cizgi : cizgi - rsi;
            if (fark < 0) {
                const emir = (+dca.equity || 0) / r.bol, yer = (+dca.cap_usd || 0) - (+dca.total_notional || 0);
                const satir = [[u, 'emrah', k + ' canlı RSI ' + sayi(rsi, 0) + ': ' + sayi(cizgi, 0) + ' çizgisinin ' + (long ? 'altında' : 'üstünde') +
                    '. Mum saat ' + kapanis + '’te böyle kapanırsa bot ' + (long ? 'LONG' : 'SHORT') + ' açar; 4 saatlik trend de ' + (long ? 'yukarı' : 'aşağı') + '.'],
                ['emrah', u, 'Tamam, saat ' + kapanis + ' kapanışına bakıyoruz. Kapanışta RSI ' + sayi(cizgi, 0) + (long ? ' üstüne dönerse' : ' altına inerse') + ' girmeyiz; kararı kural verir.']];
                if (emir > 0 && dca.cap_usd !== undefined && yer < emir) satir.push(['ismail', 'emrah', 'Bir not: pozisyon ' + sayi(dca.total_notional, 0) + '$, sınır ' +
                    sayi(dca.cap_usd, 0) + '$. Yeni ' + sayi(emir, 0) + '$’lık emre yer az; sinyal gelse de girilmeyebilir.']);
                o.push({ k: 'tetik:' + k + ':' + mum, p: 90, coin: k, satir });
            } else if (fark < 6) {
                o.push({ k: 'yakin:' + k + ':' + mum + ':' + Math.round(fark / 2), g: 'yakin:' + k, ara: 8 * 60000, p: 66 - fark, coin: k, satir: [[u, 'emrah',
                    k + ' giriş çizgisine yaklaştı: RSI ' + sayi(rsi, 0) + '. ' + (long ? sayi(cizgi, 0) + ' altına inerse LONG' : sayi(cizgi, 0) + ' üstüne çıkarsa SHORT') +
                    ' açarız; ' + (fark < 1 ? 'çok az' : sayi(fark, 0) + ' puan') + ' kaldı. Karar mum saat ' + kapanis + '’te kapanınca.']] });
            } else if (long ? rsi > r.hi : rsi < r.lo) {
                o.push({ k: 'ters:' + k + ':' + saatlik, p: 28, coin: k, satir: [[u, null, k + ' RSI ' + sayi(rsi, 0) + ': ' + (long ? 'ısınmış' : 'ucuzlamış') +
                    '. Ama 4 saatlik trend ' + (long ? 'yukarı' : 'aşağı') + ' olduğu için ' + (long ? 'SHORT' : 'LONG') + ' açmayız; ' +
                    (long ? 'RSI ' + sayi(r.lo, 0) + ' altına inince LONG' : 'RSI ' + sayi(r.hi, 0) + ' üstüne çıkınca SHORT') + ' bakarız.']] });
            }
        } else if (b.dir === 0 && (rsi < r.lo || rsi > r.hi)) {
            o.push({ k: 'yonsuz:' + k + ':' + saatlik, p: 32, coin: k, satir: [[u, null, k + ' RSI ' + sayi(rsi, 0) + ', ' + (rsi < r.lo ? 'ucuzlamış' : 'ısınmış') +
                ' görünüyor ama 4 saatlik trend yönsüz' + (typeof b.votes === 'number' ? ' (oy ' + isaretli(b.votes) + ')' : '') + '. Kural yön olmadan işlem açmıyor.']] });
        }
    }

    // 4. acik islemler: kar hedefine ve sonraki ek emre uzaklik
    for (const b of botCoinleri().filter(x => x.deal)) {
        const k = kod(b), d = b.deal, px = canliPx(k), s = d.side === 'long' ? 1 : -1;
        if (!(px > 0) || !(+d.tp > 0) || !(+d.entry > 0)) continue;
        const hedefe = s * (d.tp / px - 1) * 100, kz = s * (px / d.entry - 1) * 100;
        const eke = +d.next_add > 0 ? s * (px / d.next_add - 1) * 100 : null, yakin = hedefe <= .5;
        const satir = [['ismail', 'emrah', k + ' ' + SIDE(d.side) + ' işlemi ' + (Math.abs(kz) < .05 ? 'başa baş' : kz > 0 ? '%' + sayi(kz, 1) + ' kârda' : '%' + sayi(-kz, 1) + ' ekside') +
            ' (' + dolar(d.pnl) + '). Kâr hedefi ' + fiyat(d.tp) + '$; ' + (hedefe > 0 ? 'oraya %' + sayi(hedefe, 1) + ' kaldı.' : 'fiyat hedefte, kapanış emri çalışıyor.') +
            (eke !== null && eke < 2 ? ' Ters giderse ' + (+d.orders || 1) + '. ek emir ' + fiyat(d.next_add) + '$’da, %' + sayi(Math.max(0, eke), 1) + ' uzakta.' : '')]];
        if (yakin) satir.push([uzmanOf(k), 'ismail', sec(['Hedefe çok yaklaştık; fiyat ' + fiyat(d.tp) + '$’a değerse bot kârı kendiliğinden alır.',
            'Az kaldı. Hedef emri borsada bekliyor, ' + fiyat(d.tp) + '$ gelirse kapanır.'], k + d.orders)]);
        else if (kz < -1 && (+d.orders || 1) === 1 && +d.next_add > 0) satir.push([uzmanOf(k), 'ismail', 'DCA’da ekside beklemek olağan: fiyat ' + fiyat(d.next_add) +
            '$’a gelirse ek emir dolar, ortalama iyileşir ve hedef de yaklaşır.']);
        o.push({ k: 'islem:' + k + ':' + d.orders + ':' + Math.round(hedefe * 2), g: 'islem:' + k, ara: yakin ? 3 * 60000 : 8 * 60000, p: yakin ? 86 : eke !== null && eke < 1 ? 72 : 48, coin: k, satir });
    }

    // 5. sert fiyat hareketleri (tek coin) ve piyasanin toplu hareketi
    let yukari = 0, asagi = 0;
    for (const k of izle) {
        const p = pz(k);
        if (!p || !(+p.px > 0)) continue;
        if (typeof p.ch1 === 'number') { if (p.ch1 >= .8) yukari++; else if (p.ch1 <= -.8) asagi++; }
        let v = null, sure = '';
        if (typeof p.ch1 === 'number' && Math.abs(p.ch1) >= 1) { v = p.ch1; sure = 'son 1 saatte'; }
        else if (typeof p.ch15 === 'number' && Math.abs(p.ch15) >= .6) { v = p.ch15; sure = 'bu 15 dakikada'; }
        if (v === null) continue;
        const b = botCoin(k), d = b && b.deal, u = uzmanOf(k);
        let m = k + ' ' + degisim(v, sure) + '; şu an ' + fiyat(p.px) + '$.';
        if (typeof p.hacim === 'number') m += p.hacim >= 1.8 ? ' Hacim ortalamanın ' + sayi(p.hacim, 1) + ' katı: hareketin arkasında güçlü alım-satım var.'
            : p.hacim <= .6 ? ' Hacim düşük, hareket zayıf kalabilir.' : '';
        if (d) m += (d.side === 'long') === (v > 0) ? ' Açık ' + SIDE(d.side) + ' işlemimiz için iyi yönde.' : ' Açık ' + SIDE(d.side) + ' işlemimizin tersine' +
            (+d.next_add > 0 ? '; sonraki ek emir ' + fiyat(d.next_add) + '$.' : '.');
        else if (b && b.dir === 1 && v < 0) m += ' Trend yukarı; bu düşüş RSI’ı ' + sayi(r.lo, 0) + ' çizgisine yaklaştırabilir' + (typeof p.rsi === 'number' ? ' (şimdi ' + sayi(p.rsi, 0) + ').' : '.');
        else if (b && b.dir === -1 && v > 0) m += ' Trend aşağı; bu yükseliş RSI’ı ' + sayi(r.hi, 0) + ' çizgisine yaklaştırabilir' + (typeof p.rsi === 'number' ? ' (şimdi ' + sayi(p.rsi, 0) + ').' : '.');
        else if (k === 'BTC') m += ' BTC sert oynayınca diğer coinler de genelde peşinden gider.';
        o.push({ k: 'hareket:' + k + ':' + p.mum + ':' + (v > 0 ? '+' : '-'), g: 'hareket:' + k, ara: 10 * 60000, p: 56 + Math.min(14, Math.abs(v) * 4), coin: k, satir: [[u, 'emrah', m]] });
    }
    const izSay = izle.filter(k => pz(k)).length;
    if (izSay >= 4 && Math.max(yukari, asagi) >= Math.ceil(izSay * .6)) {
        const yon_ = yukari >= asagi ? 1 : -1, btc = pz('BTC');
        o.push({ k: 'toplu:' + Math.floor(t / (30 * 60000)) + ':' + yon_, p: 74, coin: 'BTC', satir: [['zubeyde', 'emrah', 'Piyasa topluca ' + (yon_ > 0 ? 'yükseliyor' : 'düşüyor') + ': izlediğimiz ' +
            izSay + ' coinin ' + Math.max(yukari, asagi) + '’i son 1 saatte %0,8’den fazla ' + (yon_ > 0 ? 'yükseldi' : 'düştü') + (btc && typeof btc.ch1 === 'number' ? '; BTC ' + degisim(btc.ch1) : '') + '.'],
            ['emrah', 'zubeyde', yon_ > 0 ? 'Toplu yükselişte SHORT tarafındaki coinlerde RSI yukarı gider, SHORT fırsatı yaklaşabilir; LONG için geri çekilme bekleriz.'
                : 'Toplu düşüşte LONG tarafındaki coinlerde RSI aşağı iner, LONG fırsatı yaklaşabilir; ama hep birlikte düşüş sert olabilir, kasayı İsmail izliyor.']] });
    }

    // 6. haberler: once riskli baslik, sonra son 6 saatin en yeni soylenmemis basligi
    if (f.alert && f.alert.t) o.push({ k: 'uyari:' + String(f.alert.t).slice(0, 80), p: 76, gundem: true, satir: [['gul', 'emrah', 'Dikkat, riskli bir başlık: “' + kisalt(f.alert.t, 120) + '” (' + kisalt(f.alert.s, 24) + ').'],
        ['emrah', 'gul', 'Not aldım. Böyle haberlerde fiyat sert oynayabilir; açık işlemleri İsmail yakından izliyor.']] });
    const heads = (Array.isArray(f.heads) ? f.heads : []).filter(h => h && typeof h.t === 'string' && +h.ts > 0 && t - h.ts < 6 * 3600 * 1000 && t - h.ts > -3600 * 1000)
        .sort((a, b) => b.ts - a.ts);
    for (const h of heads) {
        const k = 'haber:' + h.t.toLowerCase().replace(/\W+/g, '').slice(0, 60);
        if (soylenen.has(k)) continue;
        const yas = t - h.ts, kc = (Array.isArray(h.c) ? h.c : []).find(x => typeof x === 'string' && (pz(x) || botCoin(x))) || '';
        const satir = [['gul', 'emrah', (yas < 3600 * 1000 ? 'Yeni haber' : 'Gündemden') + ' (' + kisalt(h.s, 24) + ', ' + once(h.ts) + '): “' + kisalt(h.t, 120) + '”.' +
            (h.m > 0 ? ' Olumlu bir başlık.' : h.m < 0 ? ' Olumsuz bir başlık.' : '')]];
        if (kc) {
            const p = pz(kc), b = botCoin(kc), d = b && b.deal;
            let m = kc + ' şu an ' + fiyat(canliPx(kc)) + '$' + (p && typeof p.ch1 === 'number' ? ', ' + degisim(p.ch1, 'son 1 saatte') : '') + '.';
            m += d ? (h.m && (h.m > 0) === (d.side === 'long') ? ' Açık ' + SIDE(d.side) + ' işlemimiz için iyi bir haber.' : h.m ? ' Açık ' + SIDE(d.side) + ' işlemimizin tersine bir haber; fiyatı izliyorum.' : ' Etkisini açık işlemimizde izliyorum.')
                : sec([' Bot haberle değil grafikle girer; etkisi olursa önce RSI’da görürüz.', ' Haber fiyata yansırsa RSI’da görürüz; kararı kural verir.', ' Etkisini fiyattan izliyorum.'], k);
            satir.push([uzmanOf(kc), 'gul', m]);
        }
        o.push({ k, g: 'haber', ara: 60000, p: yas < 3600 * 1000 ? 62 : yas < 3 * 3600 * 1000 ? 52 : 40, coin: kc, gundem: !kc, satir });
        break;
    }

    // 7. grafik okuma: siradaki coin (her coin 45 dakikada bir, iki okuma arasi en az 90 sn)
    if (izle.length) {
        const dilim = Math.floor(t / (45 * 60000));
        for (let j = 0; j < izle.length; j++) {
            const k = izle[(grafikSira + j) % izle.length], p = pz(k);
            if (!p || !(+p.px > 0) || soylenen.has('grafik:' + k + ':' + dilim)) continue;
            const x = grafikOku(k, p);
            if (x) o.push(Object.assign({ k: 'grafik:' + k + ':' + dilim, g: 'grafik', ara: 90000, p: 20, coin: k, sira: j }, x));
            break;
        }
    }

    // 8. genel hava: korku endeksi, BTC, kalabaligin yonu
    if (typeof f.fng === 'number' || pz('BTC')) {
        const btc = pz('BTC'), s = [];
        if (typeof f.fng === 'number') s.push('Genel hava: korku endeksi ' + f.fng + ', ' + korku(f.fng) + '.');
        if (btc && typeof btc.ch1 === 'number') s.push('BTC ' + degisim(btc.ch1, 'son 1 saatte') + (typeof btc.ch24 === 'number' ? ', ' + degisim(btc.ch24, '24 saatte') : '') + '.');
        const lp = Object.entries(f.coins || {}).filter(([, v]) => v && typeof v.long_pct === 'number').sort((a, b) => Math.abs(b[1].long_pct - 50) - Math.abs(a[1].long_pct - 50))[0];
        if (lp) s.push('Binance’te ' + lp[0] + ' hesaplarının %' + sayi(lp[1].long_pct, 0) + '’i LONG tarafta' + (lp[1].long_pct >= 65 ? ': kalabalık yükseliş bekliyor; böyle zamanlarda ters dönüş sert olabilir.'
            : lp[1].long_pct <= 35 ? ': çoğunluk düşüş bekliyor.' : '.'));
        const satir = [['gul', 'emrah', s.join(' ')]];
        if (typeof f.fng === 'number' && (f.fng <= 24 || f.fng >= 76)) satir.push(['emrah', 'gul', f.fng <= 24 ? 'Aşırı korkuda fiyatlar sert oynar. Kural yine yalnız trend yönünde ve RSI çizgisinde girer; acele yok.'
            : 'Aşırı iyimserlikte dikkat lazım. Kural yine kendi çizgisini bekler.']);
        if (s.length) o.push({ k: 'hava:' + Math.floor(t / (40 * 60000)), p: 15, coin: 'BTC', satir });
    }

    // 9. sakin an
    o.push({ k: 'sakin:' + Math.floor(t / (10 * 60000)), p: 1, satir: [['emrah', null, sakinMetin(slot)]] });
    return o;
}

/** Bir coinin grafigini sade dille okur: uzman gorur, Emrah (acik islem varsa Ismail) ne anlama geldigini soyler. */
function grafikOku(k, p) {
    const b = botCoin(k), r = kural(), u = uzmanOf(k), s = [];
    s.push(k + ' grafiği: ' + fiyat(p.px) + '$' + (typeof p.ch4 === 'number' ? ', ' + degisim(p.ch4, '4 saatte') : '') + '.');
    let yer = null;
    if (+p.hi24 > +p.lo24) {
        yer = (p.px - p.lo24) / (p.hi24 - p.lo24) * 100;
        s.push(yer <= 15 ? 'Fiyat 24 saatin dibine yakın (dip ' + fiyat(p.lo24) + '$).' : yer >= 85 ? 'Fiyat 24 saatin tepesine yakın (tepe ' + fiyat(p.hi24) + '$).'
            : '24 saatlik aralığın ' + (yer < 40 ? 'alt' : yer > 60 ? 'üst' : 'orta') + ' kısmında (' + fiyat(p.lo24) + '–' + fiyat(p.hi24) + '$).');
    }
    if (+p.e20 > 0 && +p.e50 > 0) s.push('Kısa vadeli ortalama uzun olanın ' + (p.e20 >= p.e50 ? 'üstünde, kısa vade yukarı eğilimli.' : 'altında, kısa vade aşağı eğilimli.'));
    if (typeof p.rsi === 'number') s.push('RSI ' + sayi(p.rsi, 0) + ': ' + rsiYorum(p.rsi) + '.');
    if (typeof p.hacim === 'number' && p.hacim >= 1.8) s.push('Son mumda hacim ortalamanın ' + sayi(p.hacim, 1) + ' katı.');
    let kim = 'emrah', m;
    if (b) {
        const v = typeof b.votes === 'number' ? b.votes : null, tr = v === null ? '' : '4 saatlik trend ' + yonKisa(v) + ' (oy ' + isaretli(v) + ')';
        if (b.deal) {
            kim = 'ismail';
            m = (tr ? tr + '. ' : '') + 'Açık ' + SIDE(b.deal.side) + ' işlemimizin hedefi ' + fiyat(b.deal.tp) + '$' +
                ((b.deal.side === 'long') === (p.e20 >= p.e50) ? '; kısa vade de bizim yönümüzde.' : '; kısa vade şimdilik bizim tersimize, ek emir planı hazır.');
        } else if (b.dir === 1) m = tr + '. Bot LONG için RSI’ın ' + sayi(r.lo, 0) + ' altına inmesini bekliyor' + (yer !== null && yer <= 30 ? '; fiyat da dibe yakın, fırsat yaklaşabilir.' : yer !== null && yer >= 70 ? '; fiyat tepeye yakın, önce bir geri çekilme lazım.' : '.');
        else if (b.dir === -1) m = tr + '. Bot SHORT için RSI’ın ' + sayi(r.hi, 0) + ' üstüne çıkmasını bekliyor' + (yer !== null && yer >= 70 ? '; fiyat da tepeye yakın, fırsat yaklaşabilir.' : yer !== null && yer <= 30 ? '; fiyat zaten dipte, önce bir tepki yükselişi lazım.' : '.');
        else m = (tr || 'Trend yönsüz') + '. Yön belli olmadan bot bu coinde işlem açmaz.';
    } else m = k === 'BTC' ? 'Bot BTC ile işlem yapmıyor ama BTC piyasanın lokomotifi: o ' + (p.e20 >= p.e50 ? 'güçlü durdukça diğer coinler de rahat eder.' : 'zayıfladıkça diğer coinler de baskı görür.')
        : 'Bot ' + k + ' ile işlem yapmıyor; piyasanın genel havasını görmek için izliyoruz.';
    return { satir: [[u, 'emrah', s.join(' ')], [kim, u, buyuk(m)]] };
}

/** Konusacak yeni bir sey yoksa: siradaki isleme en yakin coin ve siradaki tur. */
function sakinMetin(slot) {
    const r = kural(), co = botCoinleri().filter(x => !x.deal && !x.busy && !x.foreign && (x.dir === 1 || x.dir === -1));
    const aday = co.map(x => { const p = pz(kod(x)), rsi = p && typeof p.rsi === 'number' ? p.rsi : +x.rsi; return { k: kod(x), y: x.dir, rsi, f: x.dir === 1 ? rsi - r.lo : r.hi - rsi }; })
        .filter(x => isFinite(x.f)).sort((a, b) => a.f - b.f)[0];
    const sonra = 'Sıradaki tur saat ' + saat(slot + M15) + ' mumu kapanınca.';
    if (!aday) return sec(['Şimdilik sakin; yeni bir gelişme yok. ', 'Piyasa sakin, izlemeye devam. '], slot + ':' + Math.floor(Date.now() / 600000)) + sonra;
    return sec(['Şimdilik sakin. ', 'Yeni bir gelişme yok. '], Math.floor(Date.now() / 600000)) + 'Sıradaki işleme en yakın ' + aday.k + ': canlı RSI ' + sayi(aday.rsi, 0) + ', ' +
        (aday.y > 0 ? sayi(r.lo, 0) + ' altına inerse LONG' : sayi(r.hi, 0) + ' üstüne çıkarsa SHORT') + '. ' + sonra;
}

/** Soylenmemis en onemli konu. Acil olmayanlarda ayni coin ya da ayni tur konu ust uste gelmesin diye ceza:
 *  ornegin bes acik islem art arda okunmaz, araya grafik ya da haber girer. */
function olaySec(slot) {
    const t = Date.now();
    let en = null, enP = -1e9;
    for (const o of olaylar(slot)) {
        if (soylenen.has(o.k) || (o.g && t - (grupT.get(o.g) || 0) < (o.ara || 0))) continue;
        const tur = o.k.split(':')[0], acil = o.p >= 90;
        const p = o.p - (!acil && o.coin && o.coin === sonCoin ? 8 : 0) - (!acil && tur === sonTur ? 30 : 0);
        if (p > enP) { en = o; enP = p; }
    }
    return en;
}

/** ms bekler; tur degisirse, soru sorulursa ya da kesilirse false. */
async function turBekle(slot, ms) {
    for (let k = 0; k < ms; k += 1000) {
        if (!(await bekle(Math.min(1000, ms - k)))) return false;
        if (turSaati(council()) !== slot || sohbet) return false;
    }
    return true;
}

/** Turlar arasi: sonraki tura kadar yalniz yeni olani konusur. */
async function canli(slot) {
    const n = nesil;
    simdi = null;
    gundemSec(null);
    if (D.tur) D.tur.textContent = 'Canlı takip · sıradaki tur ' + saat(slot + M15);
    canliDurum = 'acik';
    tutanakBaslik('Canlı takip · ' + saat(Date.now()) + ' · sıradaki tur ' + saat(slot + M15) + ' mumu kapanınca');
    ekranCanli(slot);
    for (let k = 0; k < 20 && yorum.tur === slot && !yorum.j; k++) if (!(await turBekle(slot, 1000))) { canliDurum = ''; return; }   // tartisma hazirlaniyorsa biraz bekle
    try {
        for (;;) {
            if (n !== nesil || turSaati(council()) !== slot || sohbet) return;
            yorumNotu();
            for (const [k, v] of soylenen) if (Date.now() - v > 26 * 3600 * 1000) soylenen.delete(k);
            const o = olaySec(slot);
            if (o) {
                const t = Date.now();
                soylenen.set(o.k, t);
                if (o.g) grupT.set(o.g, t);
                if (o.sira !== undefined) grafikSira += o.sira + 1;
                sonCoin = o.coin || '';
                sonTur = o.k.split(':')[0];
                canliDurum = o.k;
                if (o.baslik) tutanakBaslik(o.baslik);
                if (o.bul) ekranCanli(slot);
                else if (o.coin) ekranCoin(o.coin);
                else if (o.gundem) raporEkrani('gul', []);
                else ekranCanli(slot);
                for (const [kim, kime, metin] of o.satir) {
                    if (!AJAN[kim] || !metin) continue;
                    if (o.bul) { const kc = coinBul(metin); if (kc) ekranCoin(kc); }
                    if (!(await soyle(kim, AJAN[kime] ? kime : null, metin, ''))) return;
                }
                D.balon.classList.remove('acik');
                konusan = null;
                for (const id of SIRA) D.etiket[id].kap.classList.remove('konusuyor');
            }
            if (!(await turBekle(slot, o ? (o.p >= 90 ? 9000 : 15000 + Math.random() * 15000) : 8000))) return;
        }
    } finally {
        canliDurum = '';
    }
}

/** Ajan konusur: balon, yazilan metin, tutanak. sesli: cevap ayrica sesli okunur. */
async function soyle(kim, kime, metin, ton, sesli) {
    konusan = kim;
    S.konus(kim, kime);
    for (const id of SIRA) D.etiket[id].kap.classList.toggle('konusuyor', id === kim);
    D.balon.style.setProperty('--renk', AJAN[kim].renk);
    D.balon.dataset.ton = ton || '';
    D.balonKim.textContent = ad(kim);
    D.balonRol.textContent = AJAN[kim].rol;
    D.balonTon.textContent = TON_AD[ton] || '';
    D.balonTam.textContent = metin;
    D.balonYazi.textContent = '';
    balonOlc();
    D.balon.classList.add('acik');
    yerlestir();
    const ses = sesli ? seslendir(kim, metin) : null;
    let tamam = true;
    if (SAKIN) D.balonYazi.textContent = metin;
    else {
        for (let k = 2; k < metin.length && tamam; k += 2) {
            D.balonYazi.textContent = metin.slice(0, k);
            tamam = await bekle(42);
        }
        if (tamam) D.balonYazi.textContent = metin;
    }
    if (!tamam) {
        S.sus();
        if (ses) sesKes();
        return false;
    }
    tutanakSatir(kim, metin, ton);
    let ok;
    if (ses) {
        let bitti = false, okundu = false;
        ses.then(v => { bitti = true; okundu = v !== false; });
        ok = true;
        while (!bitti && ok) ok = await bekle(150);
        S.sus();
        if (!ok) sesKes();
        else ok = await bekle(okundu ? 500 : (SAKIN ? 2200 : 1000) + metin.length * 17);   // okunamadiysa okuma suresi kadar
    } else {
        S.sus();
        ok = await bekle((SAKIN ? 2200 : 1000) + metin.length * 17);
    }
    D.etiket[kim].kap.classList.remove('konusuyor');
    return ok;
}

function oyGoster(id, votes) {
    if (!votes || !(id in votes)) return;
    const v = +votes[id];
    S.oy(id, v);
    D.etiket[id].kap.dataset.oy = v > 0 ? '1' : v < 0 ? '-1' : '0';
}

function oylariSil() {
    for (const id of SIRA) {
        if (S) S.oy(id, null);
        delete D.etiket[id].kap.dataset.oy;
    }
}

function bosGoster() {
    const d = window.__lastState;
    let m = 'İlk tur bekleniyor: masa her 15 dakikalık mum kapanınca toplanır.';
    if (!d) m = 'Bot verisi bekleniyor…';
    else if (!d.dca || d.dca.enabled === false) m = 'DCA botu kapalı olduğu için masa toplanmıyor. Masa, DCA botunun giriş kararlarını verir.';
    else if (!d.dca.council) m = 'Masa verisi henüz gelmedi. Sunucudaki bot yeni sürümü en geç 1 saat içinde yükler; ilk tur ondan sonraki 15 dakikalık mumda başlar.';
    D.not.textContent = m + ' Bu arada masaya soru sorabilirsin.';
    D.not.hidden = false;
}

// ---------------------------------------------------------------- masaya soru
async function gonder(url, govde) {
    let tok = '';
    try { tok = ((await (await fetch('/api/csrf', { credentials: 'same-origin' })).json()) || {}).token || ''; } catch (e) { /* asagida hata doner */ }
    const r = await fetch(url, {
        method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': tok },
        body: JSON.stringify(govde)
    });
    let j = null;
    try { j = await r.json(); } catch (e) { /* JSON degil */ }
    if (!j || typeof j !== 'object') j = { ok: false, hata: 'http', mesaj: 'Sunucu cevabı okunamadı (HTTP ' + r.status + ').' };
    if (!r.ok && j.ok !== false) j = { ok: false, hata: 'http', mesaj: j.error || ('HTTP ' + r.status) };
    return j;
}

function sorDurumYaz(metin, tur) {
    D.sorDurum.textContent = metin || '';
    D.sorDurum.dataset.tur = tur || '';
}

function hataMetni(j) {
    const h = (j && j.hata) || '';
    if (h === 'hizli') return 'Biraz bekle: iki soru arasında birkaç saniye olmalı.';
    return (j && j.mesaj) || 'Cevap alınamadı, biraz sonra yeniden dene.';
}

// ---------------------------------------------------------------- sesli okuma
// Once sunucunun Gemini sesi (her ajana kendi erkek/kadin sesi), yoksa tarayicinin Turkce sesi (ajanin
// cinsiyetinde; o cinsiyette ses yoksa perdesi degistirilmis diger ses). Turkce ses hic yoksa okumaz:
// Turkce metni Ingilizce sesle okumak anlasilmaz. Sonuc: true okundu, false okunmadi (null: ses kapali).
function seslendir(kim, metin) {
    if (!sesAcik) return null;
    return seslendirIc(kim, metin, nesil);
}

async function seslendirIc(kim, metin, n) {
    let ses = null;
    if (sunucuHazir()) {
        ses = await Promise.race([sesIste(kim, metin), new Promise(r => setTimeout(() => r(null), 9000))]);
        if (n !== nesil || !sesAcik) return false;
    }
    if (ses) {
        sesKaydi.push({ kim, kaynak: 'sunucu' });
        while (sesKaydi.length > 40) sesKaydi.shift();
        const ok = await sesCal(ses);
        if (ok || n !== nesil || !sesAcik) return ok;
    }
    return tarayiciSesi(kim, metin);
}

const sunucuHazir = () => sunucuSes && Date.now() >= sunucuBekle;

/** Sunucudan satirin sesi (Blob ya da null). Istekler sirayla gider: bedava katmanin dakikalik siniri dar. */
function sesIste(kim, metin) {
    const k = kim + '|' + metin;
    let p = sesOnbellek.get(k);
    if (!p) {
        p = sonIstek.then(() => sunucuSesAl(kim, metin));
        sonIstek = p.then(() => null, () => null);
        sesOnbellek.set(k, p);
        p.then(b => { if (!b && sesOnbellek.get(k) === p) sesOnbellek.delete(k); }, () => sesOnbellek.delete(k));
        while (sesOnbellek.size > 30) sesOnbellek.delete(sesOnbellek.keys().next().value);
    }
    return p;
}

async function sunucuSesAl(kim, metin) {
    if (!sesAcik || !sunucuHazir()) return null;
    try {
        let tok = '';
        try { tok = ((await (await fetch('/api/csrf', { credentials: 'same-origin' })).json()) || {}).token || ''; } catch (e) { /* asagida hata doner */ }
        const r = await fetch('/api/masa/ses', {
            method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': tok },
            body: JSON.stringify({ kim, metin })
        });
        if (r.ok && /^audio\//i.test(r.headers.get('Content-Type') || '')) {
            const b = await r.blob();
            return b.size > 100 ? b : null;
        }
        let j = null;
        try { j = await r.json(); } catch (e) { /* JSON degil */ }
        const h = (j && j.hata) || '';
        if (h === 'anahtar_yok' || h === 'yetki' || h === 'gunluk' || h === 'kota_gun') sunucuSes = false;   // bu sayfada bir daha sorma
        else sunucuBekle = Date.now() + (h === 'kota' || h === 'hizli' ? 60000 : 20000);
        if (h && h !== 'anahtar_yok' && j.mesaj) sesNotu(h, j.mesaj);
        return null;
    } catch (e) {
        sunucuBekle = Date.now() + 20000;
        return null;
    }
}

function sesCal(blob) {
    return new Promise(r => {
        let a = oynatici;
        if (!a) {
            try { a = oynatici = new Audio(); } catch (e) { return r(false); }
        }
        const url = URL.createObjectURL(blob);
        let bitti = false, son = -1, durgun = 0;
        const izle = setInterval(() => {                         // takilan ses akisi durdurmasin
            if (durdu) { durgun = 0; return; }
            if (a.currentTime === son) { if (++durgun >= 10) bit(false); } else { son = a.currentTime; durgun = 0; }
        }, 1000);
        const bit = ok => {
            if (bitti) return;
            bitti = true;
            clearInterval(izle);
            a.onended = a.onerror = null;
            a.bitir = null;
            if (calan === a) calan = null;
            URL.revokeObjectURL(url);
            r(ok);
        };
        calan = a;
        a.bitir = bit;
        a.onended = () => bit(true);
        a.onerror = () => bit(false);
        a.src = url;
        const p = a.play();
        if (p && p.catch) p.catch(() => bit(false));
    });
}

function sesSec(kim) {
    const a = SES[kim] || { c: 'e', perde: 1, hiz: 1 };
    const sinir = x => Math.max(.1, Math.min(2, x));
    if (turkSes[a.c].length) return { v: turkSes[a.c][0], perde: a.perde, hiz: a.hiz };
    if (turkSes.b.length) return { v: turkSes.b[0], perde: sinir(a.perde * (a.c === 'e' ? .72 : 1.05)), hiz: a.hiz };
    const ters = turkSes[a.c === 'e' ? 'k' : 'e'];
    if (ters.length) {
        sesNotu('tek', 'Bu tarayıcıda yalnız ' + (a.c === 'e' ? 'kadın' : 'erkek') + ' Türkçe ses var; Edge’de erkek ve kadın Türkçe sesler var.');
        return { v: ters[0], perde: sinir(a.perde * (a.c === 'e' ? .62 : 1.5)), hiz: a.hiz };
    }
    return null;
}

function tarayiciSesi(kim, metin) {
    const sec = 'speechSynthesis' in window ? sesSec(kim) : null;
    if (!sec) {
        sesKaydi.push({ kim, kaynak: 'yok' });
        while (sesKaydi.length > 40) sesKaydi.shift();
        sesNotu('yok', 'Bu tarayıcıda Türkçe ses yok, cevaplar okunmuyor. Edge’de açarsan erkek ve kadın Türkçe sesler var.');
        return Promise.resolve(false);
    }
    sesKaydi.push({ kim, kaynak: 'tarayici', ses: sec.v.name, perde: +sec.perde.toFixed(2) });
    while (sesKaydi.length > 40) sesKaydi.shift();
    const u = new SpeechSynthesisUtterance(metin);
    u.voice = sec.v;
    u.lang = sec.v.lang || 'tr-TR';
    u.pitch = sec.perde;
    u.rate = sec.hiz;
    return new Promise(r => {
        let bitti = false;
        const bit = v => { if (!bitti) { bitti = true; r(v); } };
        u.onend = () => bit(true);
        u.onerror = () => bit(false);
        setTimeout(() => bit(true), 5000 + metin.length * 120);   // ses motoru takilirsa akis durmasin
        speechSynthesis.speak(u);
    });
}

/** Ses notu: ayni not sayfada bir kez, soru satirinin sonuna eklenir. */
function sesNotu(tur, metin) {
    if (sesNotlari.has(tur) || !D.sorDurum) return;
    sesNotlari.add(tur);
    const once = D.sorDurum.textContent;
    sorDurumYaz((once && once !== 'Masa düşünüyor…' ? once + ' · ' : '') + metin, 'not');
}

function sesKes() {
    if (window.speechSynthesis) speechSynthesis.cancel();
    const a = calan;
    calan = null;
    if (a) {
        try { a.pause(); } catch (e) { /* zaten durmus */ }
        if (a.bitir) a.bitir(false);
    }
}

function sesDuraklat(dur) {
    if (window.speechSynthesis) { if (dur) speechSynthesis.pause(); else speechSynthesis.resume(); }
    if (calan) {
        if (dur) calan.pause();
        else { const p = calan.play(); if (p && p.catch) p.catch(() => { if (calan && calan.bitir) calan.bitir(false); }); }
    }
}

/** Telefonlarda ses ancak bir dokunusla acilir: soru gonderilirken (dokunus aninda) sessizce acilir. */
function sesKilidiAc() {
    if (!sesAcik) return;
    try {
        if (!oynatici && window.Audio) {
            const n = 1200, b = new ArrayBuffer(44 + n * 2), v = new DataView(b);
            const yaz = (o, t) => { for (let i = 0; i < t.length; i++) v.setUint8(o + i, t.charCodeAt(i)); };
            yaz(0, 'RIFF'); v.setUint32(4, 36 + n * 2, true); yaz(8, 'WAVE'); yaz(12, 'fmt ');
            v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, 24000, true);
            v.setUint32(28, 48000, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); yaz(36, 'data'); v.setUint32(40, n * 2, true);
            const url = URL.createObjectURL(new Blob([b], { type: 'audio/wav' }));
            oynatici = new Audio();
            oynatici.src = url;
            const p = oynatici.play();
            if (p && p.catch) p.catch(() => { /* izin yok: sonra yeniden denenir */ });
            setTimeout(() => URL.revokeObjectURL(url), 4000);
        }
        if ('speechSynthesis' in window && !speechSynthesis.speaking && !calan) {
            const u = new SpeechSynthesisUtterance(' ');
            u.volume = 0;
            speechSynthesis.speak(u);
        }
    } catch (e) { /* ses yok */ }
}

function dinlemeAc() {
    const Tani = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Tani) return;
    if (D.dinleyen) { D.dinleyen.stop(); return; }
    sesKilidiAc();
    const r = D.dinleyen = new Tani();
    r.lang = 'tr-TR';
    r.interimResults = true;
    r.maxAlternatives = 1;
    let duyulan = '', hata = false;
    D.mik.setAttribute('aria-pressed', 'true');
    sorDurumYaz('Dinliyorum… konuş, bitince kendiliğinden gönderilir.', 'bekle');
    r.onresult = e => {
        duyulan = Array.from(e.results).map(x => x[0].transcript).join(' ');
        D.soru.value = duyulan;
    };
    r.onerror = e => {
        hata = true;
        sorDurumYaz(e.error === 'not-allowed' || e.error === 'service-not-allowed'
            ? 'Mikrofon izni yok. Adres çubuğundaki kilit simgesinden bu siteye mikrofon izni verebilirsin.'
            : e.error === 'no-speech' ? 'Ses duyulmadı, yeniden dene.' : 'Ses anlaşılamadı, yeniden dene ya da yaz.', 'hata');
    };
    r.onend = () => {
        D.dinleyen = null;
        D.mik.setAttribute('aria-pressed', 'false');
        if (duyulan.trim()) sor(duyulan);
        else if (!hata) sorDurumYaz('', '');
    };
    try { r.start(); } catch (e) { D.dinleyen = null; D.mik.setAttribute('aria-pressed', 'false'); }
}

async function sor(metin) {
    metin = String(metin || '').replace(/\s+/g, ' ').trim().slice(0, 400);
    if (!metin || sorIs === 'istek' || !S) return;
    sorIs = 'istek';
    sohbet = true;
    D.soru.value = '';
    D.gonder.disabled = true;
    if (simdi) hedef = simdi;                                   // cevaptan sonra masa ayni coinden surer
    kes();
    if (durdu) oynatDegis(false);
    sesKilidiAc();                                              // dokunus aninda: telefonda sesin calabilmesi icin
    const n = nesil;
    S.dinle(true);
    tutanakBaslik('Soru · ' + saat(Date.now()));
    tutanakSatir('sen', metin, '');
    bolumAc('tutanak');
    sorDurumYaz('Masa düşünüyor…', 'bekle');
    const t0 = performance.now();
    let j;
    try { j = await gonder('/api/masa/sor', { soru: metin, gecmis: gecmis.slice(-8) }); } catch (e) { j = { ok: false, hata: 'ag', mesaj: 'Sunucuya ulaşılamadı.' }; }
    S.dinle(false);
    gecmis.push({ kim: 'sen', metin });
    if (n === nesil) {
        if (!j.ok || !Array.isArray(j.satirlar) || !j.satirlar.length) {
            sorDurumYaz(hataMetni(j), 'hata');
            tutanakNot(hataMetni(j));
        } else {
            const m = j.maliyet || {}, g = j.gun || {}, sn = sayi((performance.now() - t0) / 1000, 1) + ' sn';
            if (j.kaynak === 'kural') sorDurumYaz('Masa kendi verisinden cevapladı (bedava)' + (j.not ? ' · ' + j.not : ''), j.not ? 'not' : '');
            else if (j.kaynak === 'gemini') sorDurumYaz('Gemini · ' + sn + ' · bedava katman' + (g.n ? ' · bugün ' + g.n + ' soru' : ''), '');
            else sorDurumYaz('Claude · ' + sn + (m.usd !== undefined ? ' · bu soru ≈' + sayi(m.usd, 4) + '$' : '') +
                (g.n ? ' · bugün ' + g.n + ' soru' + (g.usd !== undefined ? ', ≈' + sayi(g.usd, 3) + '$' : '') : ''), '');
            sorIs = 'oyna';
            const satirlar = j.satirlar.map(x => ({ kim: AJAN[x && x.kim] ? x.kim : 'emrah', s: String((x && x.metin) || '').trim().slice(0, 700) })).filter(x => x.s);
            if (sesAcik && sunucuHazir()) for (const x of satirlar) sesIste(x.kim, x.s);   // sesler konusma surerken hazirlanir
            for (const { kim, s } of satirlar) {
                gecmis.push({ kim, metin: s });
                if (!(await soyle(kim, 'sen', s, '', true))) break;
            }
        }
    }
    while (gecmis.length > 16) gecmis.shift();
    if (n === nesil) {
        konusan = null;
        S.sus();
        D.balon.classList.remove('acik');
        await bekle(900);
    }
    D.gonder.disabled = false;
    sorIs = false;
    if (n === nesil) kes();                                     // masa kaldigi coinden yeniden baslar
    sohbet = false;
}

// ---------------------------------------------------------------- sahnedeki ekranlar
function coinGoster(s, cerceve) {
    const cl = (s.closes || []).map(Number).filter(v => v > 0);
    const fark = cl.length > 1 ? (cl[cl.length - 1] / cl[0] - 1) * 100 : null;
    S.coin({
        ad: s.s, renk: COIN_RENK[s.s] || '#7ee7ff', cerceve, closes: cl, fiyat: fiyat(canliFiyat(s.sym) || s.px) + '$',
        fark: fark === null ? '' : Math.max(1, Math.round(cl.length / 4)) + ' saatte ' + yuzde(fark),
        alt: 'RSI ' + sayi(s.rsi, 0) + '  ·  Uzman: ' + ad(s.by)
    });
}

/** Uzmanin kendi coini: once masadaki oturum (bot o coinle islem yapiyorsa), yoksa piyasa verisi. */
function kendiCoini(id, ss) {
    const c = AJAN[id].coin, s = ss.find(x => x.s === c), p = piyasa && piyasa.coins && piyasa.coins[c];
    if (s) return { c, px: canliFiyat(s.sym) || s.px, closes: (s.closes || []).map(Number), rsi: s.rsi, karar: kisaKarar(s), renk: (KARAR[s.act] || KARAR.girme).renk };
    if (p) return { c, px: p.px, closes: (p.closes || []).map(Number), rsi: p.rsi, ch: p.ch24, yon: p.yon };
    return { c, closes: [] };
}

function ekranlar(s, ss) {
    if (!araclar) return;
    const { grafikCiz, yuvar } = araclar;
    for (const id of UZMAN) {
        const x = s.by === id ? { c: s.s, closes: (s.closes || []).map(Number) } : kendiCoini(id, ss);
        S.ekran(id, (c, w, h) => {
            c.fillStyle = '#0b1024';
            c.fillRect(0, 0, w, h);
            const r = COIN_RENK[x.c] || '#4dff9e';
            c.fillStyle = r;
            c.font = '800 34px "Segoe UI", sans-serif';
            c.fillText(x.c, 14, 40);
            grafikCiz(c, x.closes, 14, 56, w - 28, h - 70, r, 5);
        });
    }
    S.ekran('emrah', (c, w, h) => {
        c.fillStyle = '#f4efe4';
        c.fillRect(0, 0, w, h);
        ss.slice(0, 6).forEach((x, i) => {
            const k = KARAR[x.act] || KARAR.girme;
            c.fillStyle = x.sym === s.sym ? '#1c1f2c' : '#7c7466';
            c.font = '700 21px "Segoe UI", sans-serif';
            c.fillText(x.s, 18, 30 + i * 24);
            c.fillStyle = k.renk;
            yuvar(c, 104, 15 + i * 24, 120, 17, 8);
            c.fill();
        });
    });
    const dca = (window.__lastState || {}).dca || {}, cap = +dca.cap_usd || 0, top = +dca.total_notional || 0;
    S.ekran('ismail', (c, w, h) => {
        c.fillStyle = '#0f1d33';
        c.fillRect(0, 0, w, h);
        c.fillStyle = AJAN.ismail.renk;
        c.font = '800 30px "Segoe UI", sans-serif';
        c.fillText(sayi(dca.equity || 0, 0) + '$', 16, 44);
        c.fillStyle = 'rgba(255,255,255,.15)';
        yuvar(c, 16, 70, w - 32, 26, 12);
        c.fill();
        c.fillStyle = top > cap * .8 ? '#ff9f43' : AJAN.ismail.renk;
        yuvar(c, 16, 70, Math.max(14, (w - 32) * Math.min(1, cap ? top / cap : 0)), 26, 12);
        c.fill();
        c.fillStyle = (+dca.day_pnl || 0) < 0 ? '#ff8a80' : '#6ee7a5';
        c.font = '700 24px "Segoe UI", sans-serif';
        c.fillText('bugün ' + dolar(dca.day_pnl), 16, 136);
    });
    const f = (council() || {}).feed || {};
    S.ekran('gul', (c, w, h) => {
        c.fillStyle = '#fbf1f5';
        c.fillRect(0, 0, w, h);
        (f.heads || []).slice(0, 6).forEach((x, i) => {
            c.fillStyle = x.m > 0 ? '#2f9e66' : x.m < 0 ? '#d4483b' : '#a58f9b';
            yuvar(c, 14, 16 + i * 23, 12, 12, 6);
            c.fill();
            c.fillStyle = '#6b4d5b';
            yuvar(c, 34, 18 + i * 23, (w - 52) * (.45 + ((x.t || '').length % 7) / 12), 8, 4);
            c.fill();
        });
    });
}

function panolar(c) {
    if (!araclar) return;
    const st = window.__lastState || {}, dca = st.dca || {}, f = c.feed || {}, ss = oturumlar(c);
    const imza = turSaati(c) + ':' + (f.ts || 0) + ':' + Math.round(+dca.equity || 0) + ':' + Math.round(+dca.total_notional || 0) + ':' +
        (+dca.day_pnl || 0).toFixed(2) + ':' + (+dca.open_pnl || 0).toFixed(1) + ':' + (piyasa ? piyasa.ts : 0);
    if (imza === imzaPano) return;
    imzaPano = imza;
    const { grafikCiz, yuvar, sarmala } = araclar;
    const zemin = (k, w, h, baslik, renk, alt) => {
        k.fillStyle = '#111627';
        k.fillRect(0, 0, w, h);
        k.fillStyle = renk;
        k.fillRect(0, 0, w, Math.round(h * .025));
        k.fillStyle = '#fff';
        k.font = '700 ' + Math.round(h * .12) + 'px Georgia, serif';
        k.textBaseline = 'alphabetic';
        k.fillText(baslik, w * .04, h * .17);
        if (alt) {
            k.font = '600 ' + Math.round(h * .062) + 'px "Segoe UI", sans-serif';
            k.fillStyle = renk;
            k.textAlign = 'right';
            k.fillText(alt, w * .96, h * .16);
            k.textAlign = 'left';
        }
    };
    S.panoCiz('gul', (k, w, h) => {
        zemin(k, w, h, 'HABERLER', AJAN.gul.renk, 'Gül · haber ve forum');
        if (f.fng !== null && f.fng !== undefined) {
            k.font = '800 ' + Math.round(h * .19) + 'px "Segoe UI", sans-serif';
            k.fillStyle = f.fng <= 44 ? '#ff8a7a' : f.fng >= 56 ? '#6ee7a5' : '#ffe08a';
            k.fillText(String(f.fng), w * .04, h * .42);
            k.font = '600 ' + Math.round(h * .055) + 'px "Segoe UI", sans-serif';
            k.fillStyle = '#cfd8e3';
            k.fillText('korku endeksi', w * .2, h * .31);
            k.fillText(korku(f.fng), w * .2, h * .4);
        }
        k.font = '500 ' + Math.round(h * .048) + 'px "Segoe UI", sans-serif';
        let y = h * .53;
        for (const x of (f.heads || []).filter(x => x && x.t).slice(0, 4)) {
            k.fillStyle = x.m > 0 ? '#6ee7a5' : x.m < 0 ? '#ff8a7a' : '#9aa8b8';
            k.beginPath();
            k.arc(w * .05, y - h * .016, h * .012, 0, Math.PI * 2);
            k.fill();
            k.fillStyle = '#e6edf5';
            k.fillText(sarmala(k, x.t, w * .86, 1)[0] || '', w * .075, y);
            y += h * .085;
        }
        k.font = '500 ' + Math.round(h * .045) + 'px "Segoe UI", sans-serif';
        k.fillStyle = '#9aa8b8';
        k.fillText(f.ts ? (f.ok + '/' + f.all + ' kaynak · ' + saat(f.ts)) : 'kaynaklar bekleniyor', w * .04, h * .94);
    });
    S.panoCiz('ismail', (k, w, h) => {
        zemin(k, w, h, 'GELİR-GİDER', AJAN.ismail.renk, 'İsmail · finans');
        k.font = '800 ' + Math.round(h * .15) + 'px "Segoe UI", sans-serif';
        k.fillStyle = '#fff';
        k.fillText(sayi(dca.equity || 0, 2) + '$', w * .04, h * .38);
        k.font = '600 ' + Math.round(h * .05) + 'px "Segoe UI", sans-serif';
        k.fillStyle = '#9aa8b8';
        k.fillText('bakiye', w * .04, h * .46);
        const satir = (etiket, v, y) => {
            k.font = '600 ' + Math.round(h * .058) + 'px "Segoe UI", sans-serif';
            k.fillStyle = '#cfd8e3';
            k.fillText(etiket, w * .5, y);
            k.textAlign = 'right';
            k.fillStyle = (+v || 0) < 0 ? '#ff8a7a' : '#6ee7a5';
            k.fillText(dolar(v), w * .96, y);
            k.textAlign = 'left';
        };
        satir('Bugün (kesin)', dca.day_pnl, h * .3);
        satir('Toplam (kesin)', dca.pnl_total, h * .4);
        satir('Açık işlemler', dca.open_pnl, h * .5);
        const cap = +dca.cap_usd || 0, top = +dca.total_notional || 0;
        k.fillStyle = 'rgba(255,255,255,.12)';
        yuvar(k, w * .04, h * .62, w * .92, h * .07, h * .035);
        k.fill();
        k.fillStyle = top > cap * .8 ? '#ff9f43' : AJAN.ismail.renk;
        yuvar(k, w * .04, h * .62, Math.max(h * .07, w * .92 * Math.min(1, cap ? top / cap : 0)), h * .07, h * .035);
        k.fill();
        k.font = '500 ' + Math.round(h * .05) + 'px "Segoe UI", sans-serif';
        k.fillStyle = '#9aa8b8';
        k.fillText('pozisyon ' + sayi(top, 0) + '$ / sınır ' + sayi(cap, 0) + '$', w * .04, h * .79);
        k.fillText((dca.closed_total || 0) + ' işlem kapandı · ' + (dca.won_total || 0) + ' kazançlı', w * .04, h * .9);
    });
    for (const id of UZMAN) {
        const x = kendiCoini(id, ss), r = COIN_RENK[x.c] || '#7ee7ff', diger = digerleri(id);
        S.panoCiz(id, (k, w, h) => {
            zemin(k, w, h, x.c, r, ad(id));
            k.font = '800 ' + Math.round(h * .15) + 'px "Segoe UI", sans-serif';
            k.fillStyle = '#fff';
            k.fillText(x.px ? fiyat(x.px) + '$' : 'fiyat bekleniyor', w * .05, h * .4);
            k.font = '700 ' + Math.round(h * .072) + 'px "Segoe UI", sans-serif';
            if (x.karar) { k.fillStyle = x.renk; k.fillText('Masa: ' + x.karar, w * .05, h * .53); }
            else if (x.ch !== undefined && x.ch !== null) {
                k.fillStyle = x.ch < 0 ? '#ff8a7a' : '#6ee7a5';
                k.fillText('24 saat ' + yuzde(x.ch) + (x.rsi ? ' · RSI ' + sayi(x.rsi, 0) : ''), w * .05, h * .53);
            }
            grafikCiz(k, x.closes, w * .05, h * .6, w * .9, h * .22, r, 4);
            k.font = '500 ' + Math.round(h * .06) + 'px "Segoe UI", sans-serif';
            k.fillStyle = '#9aa8b8';
            k.fillText(diger.length ? 'Bu dönem bakıyor: ' + diger.join(', ') : x.karar ? 'Bot bu coinle işlem yapıyor' : 'Bot bu coinle henüz işlem yapmıyor', w * .05, h * .94);
        });
    }
}

// ---------------------------------------------------------------- yan panel
function gundemCiz(ss) {
    const imza = ss.map(s => s.sym + s.act + s.side + s.t).join('|');
    if (D.gundem.dataset.imza === imza) return;
    D.gundem.dataset.imza = imza;
    D.gundem.textContent = '';
    D.chip = {};
    for (const s of ss) {
        const k = KARAR[s.act] || KARAR.girme, b = el('button');
        b.type = 'button';
        b.style.setProperty('--k', k.renk);
        b.append(el('b', '', s.s), el('span', '', kisaKarar(s)));
        b.title = s.s + ': ' + k.ad + ' · uzman ' + ad(s.by) + ' · konuşmayı dinle';
        b.addEventListener('click', () => {
            hedef = s.sym;
            if (durdu) oynatDegis(false);
            kes();
        });
        D.gundem.append(b);
        D.chip[s.sym] = b;
    }
    D.tur = el('span', 'masa-tur');
    D.gundem.append(D.tur);
    gundemSec(simdi);
}

function gundemSec(sym) {
    for (const [k, b] of Object.entries(D.chip || {})) {
        b.classList.toggle('simdi', k === sym);
        if (k === sym) b.setAttribute('aria-current', 'true'); else b.removeAttribute('aria-current');
    }
    if (!sym && D.tur) D.tur.textContent = '';
}

function altta() {
    return D.icerik.scrollHeight - D.icerik.scrollTop - D.icerik.clientHeight < 60;
}

function tutanakEkle(li) {
    const k = D.bolum.tutanak, kay = !D.bolum.tutanak.hidden && altta();
    const bos = k.querySelector('.masa-bos');
    if (bos) bos.remove();
    k.append(li);
    while (k.children.length > 90) k.firstChild.remove();
    if (kay) D.icerik.scrollTop = D.icerik.scrollHeight;
}

function tutanakBaslik(metin) {
    tutanakEkle(el('li', 'oturum', metin));
}

function tutanakSatir(kim, metin, ton) {
    const sen = kim === 'sen', li = el('li', ton === '!' ? 'karar' : sen ? 'sen' : '');
    li.style.setProperty('--renk', sen ? '#dfe9f2' : AJAN[kim].renk);
    li.dataset.ton = ton || '';
    li.append(el('span', 'kim', ad(kim)), el('span', 'rol', sen ? 'soru' : AJAN[kim].rol));
    if (TON_AD[ton] && ton !== '!') li.append(el('span', 'ton', TON_AD[ton]));
    li.append(el('p', '', metin));
    tutanakEkle(li);
}

function tutanakNot(metin) {
    tutanakEkle(el('li', 'not', metin));
}

function defterCiz(ledger) {
    const k = D.bolum.defter;
    k.textContent = '';
    if (!ledger.length) {
        k.append(el('li', 'masa-bos', 'Henüz kayıt yok. Girilen işlemler, sinyal olup girilmeyenler, ek emirler ve kapanışlar burada görünür.'));
        return;
    }
    for (const x of ledger) {
        const li = el('li');
        li.dataset.k = x.k;
        const yn = yonAd(x.d), b = el('b'), alt = el('small');
        if (x.k === 'gir') {
            b.textContent = x.s + ' ' + yn + ' girildi';
            alt.textContent = sayi(x.u) + '$ · fiyat ' + fiyat(x.p);
        } else if (x.k === 'girme') {
            b.textContent = x.s + ' ' + yn + ' sinyali, girilmedi';
            alt.textContent = (x.x || '') + (x.c > 1 ? ' · ' + x.c + ' mum üst üste' : '');
        } else if (x.k === 'ek') {
            b.textContent = x.s + ' ' + Math.max(1, (x.c || 2) - 1) + '. ek emir doldu';
            alt.textContent = 'fiyat ' + fiyat(x.p) + ' · ortalama yaklaştı';
        } else if (x.k === 'kapandi') {
            const net = +x.n || 0;
            b.textContent = x.s + ' ' + yn + ' kapandı';
            alt.append((x.x || '') + ' · ' + (x.c || 1) + ' emir · net ');
            alt.append(el('span', net >= 0 ? 'art' : 'eks', (net >= 0 ? '+' : '−') + sayi(Math.abs(net)) + '$'));
        } else {
            b.textContent = x.s + ' ilk emir dolmadı';
            alt.textContent = 'işlem iptal edildi';
        }
        li.append(el('time', '', zamanYaz(x.t)), b, alt);
        k.append(li);
    }
}

/** Ismail'in gelir-gider tablosu: kasa ozeti, gun gun kapanan islemler, acik islemler. */
function kasaCiz(c) {
    const dca = (window.__lastState || {}).dca || {}, ledger = Array.isArray(c.ledger) ? c.ledger : [];
    const acik = (dca.coins || []).filter(x => x && x.deal);
    const imza = [dca.equity, dca.day_pnl, dca.pnl_total, dca.open_pnl, dca.closed_total, dca.total_notional, ledger.length && ledger[0].id,
        acik.map(x => x.symbol + x.deal.orders + x.deal.pnl).join()].join(':');
    if (imza === imzaKasa) return;
    imzaKasa = imza;
    const k = D.bolum.kasa;
    k.textContent = '';
    if (dca.equity === undefined) {
        k.append(el('p', 'masa-bos', 'Kasa verisi bekleniyor.'));
        return;
    }
    const olc = el('div', 'masa-olcu');
    const kutu = (b, v, renk) => {
        const d = el('div'), x = el('b', '', v);
        if (renk !== undefined) x.className = renk < 0 ? 'eks' : 'art';
        d.append(el('small', '', b), x);
        olc.append(d);
    };
    kutu('Bakiye', sayi(dca.equity) + '$');
    kutu('Pozisyon / sınır', sayi(dca.total_notional, 0) + '$ / ' + sayi(dca.cap_usd, 0) + '$');
    kutu('Bugün kesinleşen', dolar(dca.day_pnl) + ' · ' + (dca.day_closed || 0) + ' işlem', +dca.day_pnl || 0);
    kutu('Toplam kesinleşen', dolar(dca.pnl_total) + ' · ' + (dca.closed_total || 0) + ' işlem', +dca.pnl_total || 0);
    kutu('Açık işlemler (kesin değil)', dolar(dca.open_pnl), +dca.open_pnl || 0);
    kutu('Kazançlı kapanan', dca.closed_total ? '%' + sayi(100 * (dca.won_total || 0) / dca.closed_total, 0) + ' · ' + (dca.won_total || 0) + '/' + dca.closed_total : '-');
    k.append(olc);
    const gun = {};
    for (const x of ledger) {
        if (x.k !== 'kapandi') continue;
        const d = new Date(x.t), g = d.toLocaleDateString('tr-TR', { day: '2-digit', month: '2-digit' }), n = +x.n || 0;
        const r = gun[g] || (gun[g] = { g, t: x.t, n: 0, kar: 0, zarar: 0 });
        r.n++;
        if (n >= 0) r.kar += n; else r.zarar += n;
    }
    const rows = Object.values(gun).sort((a, b) => b.t - a.t);
    k.append(el('p', 'masa-ara', 'Gün gün kapanan işlemler'));
    if (!rows.length) k.append(el('p', 'masa-bos', 'Karar defterinde henüz kapanan işlem yok.'));
    else {
        const t = el('table', 'masa-coinler masa-kasa-tablo'), ust = el('tr');
        for (const h of ['Gün', 'İşlem', 'Gelir', 'Gider', 'Net']) ust.append(el('th', '', h));
        t.append(ust);
        for (const r of rows) {
            const tr = el('tr'), net = r.kar + r.zarar;
            tr.append(el('td', '', r.g), el('td', '', r.n), el('td', 'art', '+' + sayi(r.kar)), el('td', 'eks', '−' + sayi(Math.abs(r.zarar))),
                el('td', net < 0 ? 'eks' : 'art', dolar(net)));
            t.append(tr);
        }
        k.append(t, el('p', 'masa-dip', 'Karar defterinin son kayıtlarından; işlem ücreti dahil net sonuçlar.'));
    }
    k.append(el('p', 'masa-ara', 'Açık işlemler'));
    if (!acik.length) k.append(el('p', 'masa-bos', 'Şu an açık işlem yok.'));
    else {
        const t = el('table', 'masa-coinler masa-kasa-tablo'), ust = el('tr');
        for (const h of ['Coin', 'Yön', 'Tutar', 'Emir', 'K/Z']) ust.append(el('th', '', h));
        t.append(ust);
        for (const x of acik) {
            const tr = el('tr'), p = +x.deal.pnl || 0;
            tr.append(el('td', '', x.symbol.split('/')[0]), el('td', '', x.deal.side === 'long' ? 'LONG' : 'SHORT'), el('td', '', sayi(x.deal.usd, 0) + '$'),
                el('td', '', (x.deal.orders || 1) + '/' + (x.deal.max_orders || 6)), el('td', p < 0 ? 'eks' : 'art', dolar(p)));
            t.append(tr);
        }
        k.append(t);
    }
}

/** Ekip: herkesin gorevi, izledigi kaynaklar, bu donem baktigi coinler ve tur basindaki son raporu. */
function ekipCiz() {
    if (!D.bolum || !D.bolum.ekip) return;
    const c = council() || {}, f = c.feed || {};
    const imza = SIRA.map(id => (sonRapor[id] ? sonRapor[id].t : 0) + digerleri(id).join()).join('|') + ':' + (f.ts || 0) + ':' + Math.floor(Date.now() / 60000);
    if (imza === imzaEkip) return;
    imzaEkip = imza;
    const k = D.bolum.ekip;
    k.textContent = '';
    k.append(el('p', 'masa-dip', 'Her 15 dakikada tur başında herkes kendi kaynaklarından Emrah’a rapor verir; Emrah raporları toplar, özetler ve kararı duyurur. Kararı botun test edilmiş kuralı verir, raporlar kaydedilir.'));
    for (const id of SIRA) {
        const g = GOREV[id], u = el('section', 'masa-uye');
        u.style.setProperty('--renk', AJAN[id].renk);
        u.dataset.id = id;
        const bas = el('div', 'bas');
        bas.append(el('i'), el('b', '', AJAN[id].ad), el('small', '', AJAN[id].rol));
        u.append(bas, el('p', 'is', g.is));
        const ul = el('ul', 'kaynak');
        for (const x of g.kaynak) ul.append(el('li', '', x));
        u.append(ul);
        const diger = UZMAN.includes(id) ? digerleri(id) : [];
        if (diger.length) u.append(el('p', 'ek', 'Bu dönem ayrıca bakıyor: ' + diger.join(', ')));
        if (id === 'gul') u.append(el('p', 'ek', f.ts ? 'Son tarama ' + once(f.ts) + ' · ' + (f.ok || 0) + '/' + (f.all || 0) + ' kaynak okundu' : 'Haber toplayıcı henüz bir tur tamamlamadı'));
        const r = sonRapor[id], rap = el('div', 'rapor');
        rap.append(el('small', '', r ? (id === 'emrah' ? 'Son özeti · ' : 'Son raporu · ') + saat(r.t) : 'Tur başında raporunu verecek'));
        if (r) rap.append(el('p', '', r.metin));
        u.append(rap);
        k.append(u);
    }
}

function haberCiz(f) {
    const k = D.bolum.haber;
    k.textContent = '';
    if (!f || !f.ts) {
        k.append(el('p', 'masa-bos', 'Haber toplayıcı henüz bir tur tamamlamadı (bot açılınca 10 dakikada bir okur).'));
        return;
    }
    const olc = el('div', 'masa-olcu');
    const kutu = (b, v) => { const d = el('div'); d.append(el('small', '', b), el('b', '', v)); olc.append(d); };
    kutu('Korku endeksi', f.fng === null || f.fng === undefined ? '-' : f.fng + ' · ' + korku(f.fng));
    kutu('Kaynak', (f.ok || 0) + '/' + (f.all || 0) + ' · ' + saat(f.ts));
    kutu('BTC yönü', yon(f.btc));
    kutu('ETH yönü', yon(f.eth));
    k.append(olc);
    if (f.alert && f.alert.t) k.append(baslikSatir(f.alert, 'uyari'));
    const coins = Object.entries(f.coins || {});
    if (coins.length) {
        const t = el('table', 'masa-coinler'), ust = el('tr');
        for (const h of ['Coin', 'Haber +/−', 'Forum +/−', 'Long hesap']) ust.append(el('th', '', h));
        t.append(ust);
        for (const [c, x] of coins) {
            const r = el('tr');
            r.append(el('td', '', c), el('td', '', (x.news || 0) + ' (' + (x.pos || 0) + '/' + (x.neg || 0) + ')'),
                el('td', '', x.forum_ts ? (x.bull || 0) + '/' + (x.bear || 0) : '-'),
                el('td', '', x.long_pct ? '%' + sayi(x.long_pct, 0) : '-'));
            t.append(r);
        }
        k.append(t);
    }
    k.append(el('p', 'masa-ara', 'Son başlıklar'));
    for (const h of f.heads || []) if (h && h.t) k.append(baslikSatir(h));
    const konu = coins.map(([c, x]) => x.topic && x.topic.t ? x.topic : null).filter(Boolean);
    if (konu.length) {
        k.append(el('p', 'masa-ara', 'Resmî forumlarda son konular'));
        for (const h of konu) k.append(baslikSatir(h));
    }
}

function baslikSatir(h, cls) {
    const d = el('div', 'masa-baslik' + (cls ? ' ' + cls : ''));
    d.dataset.m = h.m > 0 ? '+' : h.m < 0 ? '-' : '';
    let t;
    if (guvenli(h.u)) {
        t = el('a', '', h.t);
        t.href = h.u;
        t.target = '_blank';
        t.rel = 'noopener noreferrer';
    } else t = el('span', '', h.t);
    d.append(t, el('small', '', (h.s || '') + (h.ts ? ' · ' + once(h.ts) : '') + (h.c && h.c.length ? ' · ' + h.c.join(', ') : '')));
    return d;
}

/** BTC, ETH, SOL fiyatlari: uzmanlarin panolari icin (dakikada bir, yalniz masa acikken). */
async function piyasaAl() {
    if (Date.now() - piyasaT < 60000 || !gorunur()) return;
    piyasaT = Date.now();
    try {
        const r = await fetch('/api/masa/piyasa', { credentials: 'same-origin' });
        const j = r.ok ? await r.json() : null;
        if (j && j.coins && typeof j.coins === 'object') piyasa = j;
    } catch (e) { /* panolar masadaki veriyle cizilir */ }
}

function tazele() {
    piyasaAl();
    const c = council();
    if (!D.bolum) return;
    if (!c) {
        if (window.__lastState) kasaCiz({});
        return;
    }
    const l = Array.isArray(c.ledger) ? c.ledger : [];
    if (defterBas === null) defterBas = l.reduce((m, x) => Math.max(m, (x && +x.id) || 0), 0);   // canli takip bundan sonrakileri duyurur
    const d = l.length ? l[0].id + ':' + l[0].t + ':' + l.length : '0';
    if (d !== imzaDefter) {
        imzaDefter = d;
        defterCiz(l);
    }
    const f = c.feed || {};
    if ((f.ts || 0) !== imzaHaber) {
        imzaHaber = f.ts || 0;
        haberCiz(f);
    }
    kasaCiz(c);
    ekipCiz();
    panolar(c);
}

// ---------------------------------------------------------------- calistir
try {
    addEventListener('hashchange', sekme);
    addEventListener('scroll', () => { if (!masaAcik()) panelY = scrollY; }, { passive: true });
    document.addEventListener('visibilitychange', () => { if (S) S.calistir(gorunur()); gorulduYaz(); });
    setInterval(gorulduYaz, 20000);
    window.__masa = {                                           // tarayici testleri icin (hiz: oynatma hizi, sor: soru gonder)
        hiz: x => { hiz = Math.max(.25, Math.min(20, +x || 1)); },
        yer: id => S && S.nerede(id),
        resim: () => S && S.resim ? S.resim() : null,
        sor: m => sor(m),
        durum: () => ({
            kuruldu, hazir: !!S, duz, acildi, durdu, konusan, simdi, kare: kareSay, balon: D.balonYazi ? D.balonYazi.textContent : '',
            sohbet, soru: sorIs, sorDurum: D.sorDurum ? D.sorDurum.textContent : '', bilgi: S && S.bilgi ? S.bilgi() : null,
            rapor: raporTur, raporlar: Object.keys(sonRapor), sesler: sesKaydi.slice(-12), sunucuSes, yokluk: yoklukBas,
            oynanan, canli: canliDurum, soylenen: [...soylenen.keys()].slice(-40), defterBas,
            yorum: { tur: yorum.tur, durum: yorum.durum, j: yorum.j ? (yorum.j.ok ? 'ok' : yorum.j.hata || 'hata') : null, notlar: [...yorum.notlar] }
        })
    };
    sekme();
} catch (e) {
    console.warn('[masa] başlatılamadı', e);
}
