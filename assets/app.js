/**
 * BTC Trading Bot - Dashboard istemci kodu
 * CONQUEROR arayuz
 */
'use strict';

let priceChart = null;
let lastUpdate = 0;
let csrfToken = '';
let gridVisible = true;      // grid seviyeleri goster/gizle
let levelsHidden = {};      // tiklanan seviyelerin gizlenme durumu
let fetchFailures = 0;
let refreshTimer = null;
let visibilityPaused = false;
let futuresDirty = false;   // futures formunda kullanici degisikligi var mi
let lastTrendState = null;  // son trend modu durumu (kaldirac onayi icin)
let lastFuturesBalance = null;
let riskDirty = false;      // risk formunda kullanici degisikligi var mi
let futListLev = null;      // coin listesi hangi kaldirac ile yuklendi? (null = hic yuklenmedi)
let futListSeq = 0;         // istek sira numarasi (yaris durumu korumasi)
let futRealLev = 0;         // sunucudaki gercek kaldirac (0 = henuz bilinmiyor)

// --- CSRF token'ini sayfa acilisinda al ---
async function initCsrf() {
    try {
        const res = await fetch('/api/csrf', { credentials: 'same-origin' });
        if (res.ok) {
            const data = await res.json();
            csrfToken = data.token || '';
        }
    } catch (e) { /* yoksay - form POST'lar kendi token'ini tasir */ }
    return csrfToken;
}

// --- Grafik renkleri ---
const C_PRICE = '#4dff9e';
const C_BUY = '#3fb950';
const C_SELL = '#f85149';
const C_AMBER = '#f7931a';
const C_MUTED = '#8b98a9';
const C_BLUE = '#58a6ff';

function rgba(hex, a) {
    const h = hex.replace('#', '');
    const r = parseInt(h.substring(0, 2), 16);
    const g = parseInt(h.substring(2, 4), 16);
    const b = parseInt(h.substring(4, 6), 16);
    return 'rgba(' + r + ',' + g + ',' + b + ',' + a + ')';
}

function escHtml(v) {
    return String(v === undefined || v === null ? '' : v)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function fmtPrice(p) {
    const n = Number(p);
    if (!isFinite(n)) return '-';
    const dec = n >= 100 ? 2 : (n >= 1 ? 4 : 8);
    return n.toLocaleString('tr-TR', { minimumFractionDigits: n >= 100 ? 2 : 0, maximumFractionDigits: dec });
}

function fmtVol(v) {
    const n = Number(v) || 0;
    if (n >= 1e9) return (n / 1e9).toFixed(2) + 'B';
    if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
    if (n >= 1e3) return (n / 1e3).toFixed(1) + 'K';
    return n.toFixed(0);
}

function isBuySide(side) {
    const s = String(side || '').toUpperCase();
    return s === 'BUY' || s === 'ALIS' || s === 'AL' || s === 'LONG';
}

// Islem kaydi bir pozisyon KAPANISI mi? (side = pozisyonun yonu)
function isCloseTrade(t) {
    if (t.closed === true) return true;
    if (t.closed === false) return false;
    return /TRAIL|STOP|SL|TP|PARTIAL|KAPAT|CLOSE|EXIT|MAX_HOLD/i.test(t.reason || '');
}

// Islem saati: sunucu UTC yaziyor -> zaman damgasindan yerel saat.
// Bugun degilse gun/ay da gosterilir.
function tradeTime(t) {
    const ts = Number(t.ts);
    if (!ts) return srvClock(t.time);
    const d = new Date(ts);
    const p = function (n) { return (n < 10 ? '0' : '') + n; };
    const hm = p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
    const now = new Date();
    if (d.toDateString() === now.toDateString()) return hm;
    return p(d.getDate()) + '.' + p(d.getMonth() + 1) + ' ' + hm;
}

// Acilis satiri hala acik bir pozisyona mi ait? (Kapanan pozisyonlarin
// acilis satirlari eskiden sonsuza kadar "ACIK" gorunuyordu.)
function openTradeMatcher(positions) {
    const left = (positions || []).map(function (p) {
        return {side: p.side, price: Number(p.entry_price)};
    });
    return function (t) {
        for (let i = 0; i < left.length; i++) {
            const p = left[i];
            if (p && p.side === t.side && Math.abs(p.price - Number(t.price)) < 0.011) {
                left[i] = null;   // her pozisyon tek satirla eslesir (en yenisi)
                return true;
            }
        }
        return false;
    };
}

// "Short açılış", "Long kapanış", "Long ek emir" ...
function tradeKind(t) {
    const pos = isBuySide(t.side) ? 'Long' : 'Short';
    return pos + (isCloseTrade(t) ? ' kapanış' : (/^DCA_EK/.test(t.reason || '') ? ' ek emir' : ' açılış'));
}

const REASON_TR = {
    DCA_ILK: 'ilk emir', DCA_KAR: 'kâr hedefi', DCA_TREND: 'trend döndü', DCA_ELLE: 'elle kapatıldı',
    DCA_ACIL_STOP: 'acil stop', DCA_DISARIDAN: 'borsada kapanmış', EMERGENCY: 'acil durdurma'
};

function reasonText(r) {
    const m = /^DCA_EK(\d+)$/.exec(r || '');
    return m ? m[1] + '. ek emir' : (REASON_TR[r] || r || '');
}

// =====================================================================
//  PRO GRAFIK - TradingView Lightweight Charts (Apache-2.0)
//  Mum grafigi, zaman dilimi, hacim, islem isaretleri, grid/giris/
//  hedef/stop cizgileri, sola kaydirinca eski veri yukleme.
// =====================================================================
const TF_LIST = [['1m', '1dk'], ['5m', '5dk'], ['15m', '15dk'], ['1h', '1s'], ['4h', '4s'], ['1d', '1g']];
const TF_SEC = { '1m': 60, '5m': 300, '15m': 900, '1h': 3600, '4h': 14400, '1d': 86400 };
// Lightweight Charts zamani UTC gosterir; yerel saat icin kaydirilir.
const LOCAL_SHIFT = -new Date().getTimezoneOffset() * 60;

let proChart = null;
let candleSeries = null;
let volumeSeries = null;
let chartTf = (function () {
    try { return localStorage.getItem('chartTf') || '15m'; } catch (e) { return '15m'; }
})();
if (!TF_SEC[chartTf]) chartTf = '15m';
let chartCandles = [];
let chartSymbol = '';
// Grafikte gosterilen coin ('' = botun ana coini; sepetteki diger coinler secilebilir)
let chartPick = '';
try { chartPick = localStorage.getItem('chartPick') || ''; } catch (e) { chartPick = ''; }
let coinBtnKey = '';
let klinesLoading = false;
let olderLoading = false;
let noOlder = false;
let lastKlinesFetch = 0;
let chartPriceLines = [];
let markerTrades = {};
let selectedTradeId = null;
let showVolume = true;

function setChartStatus(msg) {
    const el = document.getElementById('chartStatus');
    if (el) {
        el.textContent = msg || '';
        el.hidden = !msg;
    }
}

function renderTfButtons() {
    const box = document.getElementById('tfButtons');
    if (!box) return;
    box.innerHTML = TF_LIST.map(function (t) {
        return '<button class="tf-btn' + (t[0] === chartTf ? ' active' : '') + '" data-action="setTimeframe" data-arg="' +
            t[0] + '">' + t[1] + '</button>';
    }).join('');
}

function initChart() {
    const el = document.getElementById('proChart');
    if (!el || typeof LightweightCharts === 'undefined') return;
    const LW = LightweightCharts;
    proChart = LW.createChart(el, {
        autoSize: true,
        layout: {
            background: { type: 'solid', color: 'transparent' },
            textColor: C_MUTED,
            fontSize: 11,
            fontFamily: 'Inter, system-ui, -apple-system, Segoe UI, sans-serif'
        },
        grid: {
            vertLines: { color: 'rgba(48, 54, 61, .30)' },
            horzLines: { color: 'rgba(48, 54, 61, .30)' }
        },
        crosshair: {
            mode: LW.CrosshairMode.Normal,
            vertLine: { color: 'rgba(77, 255, 158, .45)', labelBackgroundColor: '#123323' },
            horzLine: { color: 'rgba(77, 255, 158, .45)', labelBackgroundColor: '#123323' }
        },
        rightPriceScale: {
            borderColor: 'rgba(120, 150, 180, .16)',
            scaleMargins: { top: 0.08, bottom: 0.22 }
        },
        timeScale: {
            borderColor: 'rgba(120, 150, 180, .16)',
            timeVisible: true,
            secondsVisible: false,
            rightOffset: 6,
            barSpacing: 8
        },
        localization: { locale: 'tr-TR', priceFormatter: fmtPrice }
    });
    candleSeries = proChart.addCandlestickSeries({
        upColor: C_BUY, downColor: C_SELL,
        borderUpColor: C_BUY, borderDownColor: C_SELL,
        wickUpColor: C_BUY, wickDownColor: C_SELL,
        priceLineColor: C_PRICE,
        priceFormat: { type: 'custom', formatter: fmtPrice, minMove: 0.00000001 }
    });
    volumeSeries = proChart.addHistogramSeries({
        priceScaleId: 'vol',
        priceFormat: { type: 'volume' },
        lastValueVisible: false,
        priceLineVisible: false
    });
    proChart.priceScale('vol').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 }, visible: false });

    proChart.subscribeCrosshairMove(onCrosshair);
    proChart.subscribeClick(onChartClick);
    proChart.timeScale().subscribeVisibleLogicalRangeChange(onRangeChange);

    renderTfButtons();
    loadKlines(true);
}

function toBar(k) {
    return { time: k[0] + LOCAL_SHIFT, open: k[1], high: k[2], low: k[3], close: k[4], volume: k[5] };
}

function applyBars(mode, shiftBy) {
    if (!candleSeries) return;
    const ts = proChart.timeScale();
    const prevRange = ts.getVisibleLogicalRange();
    candleSeries.setData(chartCandles.map(function (b) {
        return { time: b.time, open: b.open, high: b.high, low: b.low, close: b.close };
    }));
    volumeSeries.setData(showVolume ? chartCandles.map(function (b) {
        return { time: b.time, value: b.volume, color: b.close >= b.open ? rgba(C_BUY, 0.35) : rgba(C_SELL, 0.35) };
    }) : []);
    const n = chartCandles.length;
    if (mode === 'reset') {
        ts.setVisibleLogicalRange({ from: Math.max(0, n - 140), to: n + 6 });
    } else if (mode === 'prepend' && prevRange) {
        ts.setVisibleLogicalRange({ from: prevRange.from + shiftBy, to: prevRange.to + shiftBy });
    }
    refreshMarkers(window.__lastState || {});
    refreshPriceLines(window.__lastState || {});
    updateLegend(null);
}

async function fetchKlines(params) {
    if (chartPick) params += '&symbol=' + encodeURIComponent(chartPick);
    const res = await fetch('/api/klines?' + params, { credentials: 'same-origin' });
    let j = null;
    try { j = await res.json(); } catch (e) { j = null; }
    if (!res.ok || !j || !Array.isArray(j.candles)) {
        throw new Error((j && j.error) || ('HTTP ' + res.status));
    }
    return j;
}

async function loadKlines(reset) {
    if (!proChart || klinesLoading) return;
    klinesLoading = true;
    const pick = chartPick, tf = chartTf;
    if (reset) setChartStatus('Grafik yükleniyor...');
    try {
        const j = await fetchKlines('interval=' + tf + '&limit=500');
        const bars = j.candles.map(toBar);
        if (pick !== chartPick || tf !== chartTf) {
            // Yuklenirken coin / zaman dilimi degisti: bu mumlar artik istenen degil
        } else if (reset || j.symbol !== chartSymbol || !chartCandles.length) {
            chartCandles = bars;
            noOlder = false;
            chartSymbol = j.symbol;
            applyBars('reset');
        } else if (bars.length) {
            const first = bars[0].time;
            chartCandles = chartCandles.filter(function (b) { return b.time < first; }).concat(bars);
            applyBars('keep');
        }
        lastKlinesFetch = Date.now();
        setChartStatus('');
    } catch (e) {
        setChartStatus('Grafik verisi alınamadı: ' + e.message);
    } finally {
        klinesLoading = false;
    }
    if (pick !== chartPick || tf !== chartTf) await loadKlines(true);
}

async function loadOlder() {
    if (olderLoading || noOlder || !chartCandles.length) return;
    olderLoading = true;
    const pick = chartPick, tf = chartTf;
    try {
        const end = (chartCandles[0].time - LOCAL_SHIFT) * 1000 - 1;
        const j = await fetchKlines('interval=' + tf + '&limit=500&end=' + end);
        if (pick !== chartPick || tf !== chartTf || j.symbol !== chartSymbol) return;
        const first = chartCandles[0].time;
        const older = j.candles.map(toBar).filter(function (b) { return b.time < first; });
        if (!older.length) {
            noOlder = true;
        } else {
            chartCandles = older.concat(chartCandles);
            applyBars('prepend', older.length);
        }
    } catch (e) {
        /* sessizce gec - bir sonraki kaydirmada tekrar denenir */
    } finally {
        olderLoading = false;
    }
}

function onRangeChange(range) {
    if (range && range.from < 15) loadOlder();
}

function barAt(time) {
    let lo = 0, hi = chartCandles.length - 1;
    while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        const t = chartCandles[mid].time;
        if (t === time) return chartCandles[mid];
        if (t < time) lo = mid + 1; else hi = mid - 1;
    }
    return null;
}

function updateLegend(bar) {
    const el = document.getElementById('chartLegend');
    if (!el) return;
    const b = bar || chartCandles[chartCandles.length - 1];
    if (!b) { el.innerHTML = ''; return; }
    const ch = b.open ? (b.close - b.open) / b.open * 100 : 0;
    const cls = b.close >= b.open ? 'profit' : 'loss';
    const tfName = (TF_LIST.find(function (t) { return t[0] === chartTf; }) || ['', chartTf])[1];
    el.innerHTML = '<b>' + escHtml(String(chartSymbol || '').split(':')[0]) + '</b> <span class="muted">' + tfName + '</span>' +
        ' <span class="muted">A</span> <span class="' + cls + '">' + fmtPrice(b.open) + '</span>' +
        ' <span class="muted">Y</span> <span class="' + cls + '">' + fmtPrice(b.high) + '</span>' +
        ' <span class="muted">D</span> <span class="' + cls + '">' + fmtPrice(b.low) + '</span>' +
        ' <span class="muted">K</span> <span class="' + cls + '">' + fmtPrice(b.close) + '</span>' +
        ' <span class="' + cls + '">' + (ch >= 0 ? '+' : '') + ch.toFixed(2) + '%</span>' +
        (showVolume ? ' <span class="muted">Hac</span> ' + fmtVol(b.volume) : '');
}

function onCrosshair(param) {
    if (!param || !param.time) { updateLegend(null); return; }
    updateLegend(barAt(param.time));
}

// --- Islem isaretleri ---
function refreshMarkers(state) {
    if (!candleSeries) return;
    markerTrades = {};
    const trades = (state && state.chart_trades) || [];
    const ps = window.__conquerorPointState || { buy: true, sell: true };
    if (!chartCandles.length) { candleSeries.setMarkers([]); return; }
    const tf = TF_SEC[chartTf];
    const firstT = chartCandles[0].time;
    const lastT = chartCandles[chartCandles.length - 1].time;
    const cur = String(chartSymbol || '');
    const markers = [];
    trades.forEach(function (t) {
        if (!t || !t.ts) return;
        if (t.symbol && cur && t.symbol !== cur) return;
        const time = Math.floor(t.ts / 1000 / tf) * tf + LOCAL_SHIFT;
        if (time < firstT || time > lastT + tf) return;
        const bar = barAt(time) || (time > lastT ? chartCandles[chartCandles.length - 1] : null);
        const price = Number(t.price);
        // Baska coinin eski islemi (fiyat bu mumla uyusmuyor) -> cizme
        if (bar && (price < bar.low * 0.97 || price > bar.high * 1.03)) return;
        const close = isCloseTrade(t);
        const posBuy = isBuySide(t.side);
        const execBuy = close ? !posBuy : posBuy;
        if ((execBuy && !ps.buy) || (!execBuy && !ps.sell)) return;
        const id = 't' + t.ts + '_' + (execBuy ? 'b' : 's');
        markerTrades[id] = t;
        let text;
        if (close) {
            const p = Number(t.profit || 0);
            text = (p >= 0 ? '+' : '') + p.toFixed(2) + '$';
        } else {
            const ek = /^DCA_EK(\d+)$/.exec(t.reason || '');
            text = ek ? 'Ek ' + ek[1] : (posBuy ? 'Long' : 'Short');
        }
        markers.push({
            time: bar ? bar.time : time,
            position: execBuy ? 'belowBar' : 'aboveBar',
            color: execBuy ? C_BUY : C_SELL,
            shape: execBuy ? 'arrowUp' : 'arrowDown',
            text: text,
            id: id,
            size: id === selectedTradeId ? 2 : 1
        });
    });
    markers.sort(function (a, b) { return a.time - b.time; });
    candleSeries.setMarkers(markers);
    const hint = document.getElementById('chartHint');
    if (hint) {
        hint.textContent = (markers.length
            ? markers.length + ' işlem gösteriliyor · ▲ alış, ▼ satış — oka tıklayınca detay açılır · sola kaydırınca eski veriler yüklenir'
            : 'Bu aralıkta işlem yok · sola kaydırınca eski veriler yüklenir · tekerlekle yakınlaştır') +
            (trendOn(state) ? ' · kesikli yeşil/kırmızı çizgi: saatlik mum bunun üstünde/altında kapanırsa LONG/SHORT açılır' : '') +
            (dcaDeals(state).some(function (c) { return c.symbol === chartPick; })
                ? ' · turuncu: ortalama maliyet, yeşil: kâr hedefi, mavi: sıradaki ek emir' : '');
    }
}

// Trend modu acik mi? Bu modda grid seviyeleri/sinyali islem ACMAZ.
function trendOn(state) {
    return !!(state && state.trend && state.trend.enabled);
}

// =====================================================================
//  DCA BOTU (bot/dca_mode.py): trend yonunde kisa geri cekilmede girer,
//  fiyat ters gittikce esit ekler, ortalama maliyetin %2 ilerisinde hepsini
//  kapatir. Acikken grid ve 1 saatlik trend kurali yeni islem ACMAZ.
// =====================================================================
function dcaOn(state) {
    return !!(state && state.dca && state.dca.enabled);
}

function coinBase(sym) {
    return String(sym || '').split('/')[0];
}

function dcaDeals(state) {
    return dcaOn(state) ? (state.dca.coins || []).filter(function (c) { return c && c.deal; }) : [];
}

// 1 saatlik kuraldan kalan, kendi stopuyla kapanacak pozisyonlar
function dcaOldPositions(state) {
    return dcaOn(state) ? (state.dca.old || []).filter(function (o) { return o && o.symbol && Number(o.entry) > 0; }) : [];
}

// Bu emir hala acik olan DCA islemine mi ait?
function dcaTradeOpen(state, t) {
    return dcaDeals(state).some(function (c) {
        return c.symbol === t.symbol && (c.deal.side === 'long') === isBuySide(t.side) &&
            Number(t.ts) >= Number(c.deal.opened_ts) - 1000;
    });
}

// Kar hedefinde yaklasik net sonuc ($): %2'den komisyonlar dusulur
function dcaGoalUsd(state, deal) {
    const tp = Number(((state.dca || {}).rule || {}).tp_pct) || 2;
    return Number(deal.usd) * (tp / 100 - 0.0007);
}

function dcaPriceLines(state, add, LS) {
    const d = state.dcaCoin && state.dcaCoin.deal;
    const o = state.dcaOld;
    if (d) {
        add({ price: Number(d.entry), color: C_AMBER, lineWidth: 2, lineStyle: LS.Solid, axisLabelVisible: true,
            title: (d.side === 'long' ? 'LONG' : 'SHORT') + ' ort. maliyet ' + usdTxt(d.pnl) });
        if (gridVisible) {
            add({ price: Number(d.tp), color: C_BUY, lineWidth: 2, lineStyle: LS.Dashed, axisLabelVisible: true,
                title: 'HEDEF ' + usdTxt(dcaGoalUsd(state, d)) });
            if (d.next_add) {
                add({ price: Number(d.next_add), color: C_BLUE, lineWidth: 1, lineStyle: LS.Dashed,
                    axisLabelVisible: true, title: d.orders + '. ek emir' });
            }
        }
    }
    if (o) {
        const long = o.side === 'long';
        add({ price: Number(o.entry), color: C_AMBER, lineWidth: 2, lineStyle: LS.Solid, axisLabelVisible: true,
            title: 'Eski kural ' + (long ? 'LONG' : 'SHORT') + ' giriş' });
        if (Number(o.stop) > 0) {
            add({ price: Number(o.stop), color: C_SELL, lineWidth: 2, lineStyle: LS.Dashed, axisLabelVisible: true,
                title: 'KAPANIŞ (stop)' });
        }
        if (Number(o.tp_price) > 0) {
            add({ price: Number(o.tp_price), color: C_BUY, lineWidth: 2, lineStyle: LS.Dashed,
                axisLabelVisible: true, title: 'HEDEF' });
        }
    }
}

// --- Grid / trend tetik / giris / hedef / stop cizgileri ---
function refreshPriceLines(state) {
    if (!candleSeries) return;
    state = chartState(state || {});
    chartPriceLines.forEach(function (pl) {
        try { candleSeries.removePriceLine(pl); } catch (e) { /* yoksay */ }
    });
    chartPriceLines = [];
    const LS = LightweightCharts.LineStyle;
    const grid = (state && (state.grid_levels || (state.grid_engine && state.grid_engine.levels))) || [];
    const add = function (o) { chartPriceLines.push(candleSeries.createPriceLine(o)); };
    if (dcaOn(state)) {
        dcaPriceLines(state, add, LS);
        return;
    }
    const trend = trendOn(state) ? state.trend : null;
    if (trend) {
        // Trend modu: botun gercekten islem acacagi seviyeler
        const p = trend.position;
        if (p && p.entry > 0) {
            const long = p.side === 'long';
            const ex = trendExitPlan(trend, state.price, state.futures);
            const pv = ex && ex.nowPct !== null ? ex.nowPct : p.pnl_pct;
            const pnl = (pv !== null && pv !== undefined)
                ? ' ' + (pv >= 0 ? '+' : '') + Number(pv).toFixed(2) + '%' : '';
            add({ price: Number(ex ? ex.entry : p.entry), color: C_AMBER, lineWidth: 2, lineStyle: LS.Solid,
                axisLabelVisible: true, title: (long ? 'LONG' : 'SHORT') + ' giriş' + pnl });
            if (p.stop > 0) {
                add({ price: Number(p.stop), color: C_SELL, lineWidth: 2, lineStyle: LS.Dashed,
                    axisLabelVisible: true,
                    title: 'KAPANIŞ (stop)' + (ex ? ' ' + usdTxt(ex.stopPnl) : '') });
            }
            if (ex && ex.tpPrice) {
                add({ price: Number(ex.tpPrice), color: C_BUY, lineWidth: 2, lineStyle: LS.Dashed,
                    axisLabelVisible: true, title: 'HEDEF ' + usdTxt(ex.tpPnl) });
            }
        } else if (gridVisible && !trend.waiting_grid && trend.high > 0 && trend.low > 0) {
            add({ price: Number(trend.high), color: rgba(C_BUY, 0.8), lineWidth: 1, lineStyle: LS.Dashed,
                axisLabelVisible: true, title: 'LONG ▲ tetik' });
            add({ price: Number(trend.low), color: rgba(C_SELL, 0.8), lineWidth: 1, lineStyle: LS.Dashed,
                axisLabelVisible: true, title: 'SHORT ▼ tetik' });
        }
    }
    grid.forEach(function (lvl, i) {
        if (!lvl || typeof lvl !== 'object' || !(lvl.price > 0)) return;
        const buy = isBuySide(lvl.side);
        const neutral = !buy && String(lvl.side || '').toUpperCase() !== 'SELL';
        // Trend modunda grid seviyeleri cizilmez (orada islem acilmiyor);
        // gridden kalan acik pozisyon varsa onun giris/stop cizgisi kalir.
        if (gridVisible && !trend) {
            add({
                price: Number(lvl.price),
                color: neutral ? rgba(C_MUTED, 0.6) : rgba(buy ? C_BUY : C_SELL, 0.55),
                lineWidth: 1,
                lineStyle: LS.Dashed,
                axisLabelVisible: true,
                title: 'L' + (i + 1) + ' ' + (neutral ? 'ORTA' : (buy ? 'AL' : 'SAT'))
            });
        }
        if (lvl.open && lvl.entry_price) {
            const pos = buy ? 'LONG' : 'SHORT';
            const pnl = (lvl.pnl_pct !== null && lvl.pnl_pct !== undefined)
                ? ' ' + (lvl.pnl_pct >= 0 ? '+' : '') + Number(lvl.pnl_pct).toFixed(2) + '%' : '';
            add({ price: Number(lvl.entry_price), color: C_AMBER, lineWidth: 2, lineStyle: LS.Solid,
                axisLabelVisible: true, title: pos + ' giriş' + pnl });
            if (lvl.tp_price) {
                add({ price: Number(lvl.tp_price), color: C_BUY, lineWidth: 1, lineStyle: LS.SparseDotted,
                    axisLabelVisible: true, title: 'Hedef' });
            }
            if (lvl.stop_price) {
                add({ price: Number(lvl.stop_price), color: C_SELL, lineWidth: 1, lineStyle: LS.SparseDotted,
                    axisLabelVisible: true, title: 'Stop' });
            }
        }
    });
}

// --- Tiklama: islem detayi ---
function onChartClick(param) {
    let id = param && param.hoveredObjectId;
    if (!id || !markerTrades[id]) {
        id = null;
        // Isaretin yakinina tiklandiysa (ayni mum) en yakin islemi sec
        if (param && param.time && param.point) {
            const y = candleSeries.coordinateToPrice(param.point.y);
            let best = null;
            Object.keys(markerTrades).forEach(function (k) {
                const t = markerTrades[k];
                const tf = TF_SEC[chartTf];
                const time = Math.floor(t.ts / 1000 / tf) * tf + LOCAL_SHIFT;
                if (time !== param.time) return;
                const d = Math.abs(Number(t.price) - y);
                if (!best || d < best.d) best = { k: k, d: d };
            });
            const bar = barAt(param.time);
            if (best && bar && best.d <= (bar.high - bar.low) * 1.5 + bar.close * 0.002) id = best.k;
        }
    }
    selectedTradeId = (id && id !== selectedTradeId) ? id : null;
    renderTradeDetail();
    refreshMarkers(window.__lastState || {});
}

function renderTradeDetail() {
    const box = document.getElementById('chartDetail');
    if (!box) return;
    const t = selectedTradeId && markerTrades[selectedTradeId];
    if (!t) {
        box.hidden = true;
        box.innerHTML = '';
        return;
    }
    const close = isCloseTrade(t);
    const execBuy = close ? !isBuySide(t.side) : isBuySide(t.side);
    const col = execBuy ? 'profit' : 'loss';
    const when = new Date(Number(t.ts)).toLocaleString('tr-TR', {
        day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit'
    });
    const rows = [
        ['Zaman', escHtml(when)],
        ['İşlem', '<span class="' + col + '">' + (execBuy ? '▲ AL' : '▼ SAT') + '</span> · ' + escHtml(tradeKind(t))],
        ['Fiyat', '$' + escHtml(fmtPrice(t.price))],
        ['Miktar', escHtml(t.amount !== undefined && t.amount !== null ? Math.abs(Number(t.amount)) : '-')],
        ['Sebep', escHtml(reasonText(t.reason) || '-')]
    ];
    if (close) {
        const p = Number(t.profit || 0);
        rows.push(['Net Kâr', '<span class="' + (p >= 0 ? 'profit' : 'loss') + '">' +
            (p >= 0 ? '+' : '') + escHtml(p.toFixed(2)) + ' $</span>']);
    } else {
        rows.push(['Durum', /^DCA_EK/.test(t.reason || '') ? 'Pozisyona eklendi' : 'Pozisyon açıldı']);
    }
    box.innerHTML = rows.map(function (r) {
        return '<div><span class="muted">' + r[0] + '</span><b>' + r[1] + '</b></div>';
    }).join('') + '<button class="tool-btn" data-action="closeTradeDetail">✕</button>';
    box.hidden = false;
}

function closeTradeDetail() {
    selectedTradeId = null;
    renderTradeDetail();
    refreshMarkers(window.__lastState || {});
}

/**
 * Panel durumu geldikce: canli fiyat son mumu gunceller, isaretler ve
 * cizgiler yenilenir, mumlar periyodik olarak sunucudan tazelenir.
 */
function basketExtras(state) {
    const t = state && state.trend;
    return (t && t.enabled && Array.isArray(t.extras)) ? t.extras.filter(function (x) { return x && x.symbol; }) : [];
}

// Grafikte secilebilen coinler: DCA modunda botun islem yaptigi coinler (+ eski
// kuraldan pozisyonu kalanlar), digerinde ana coin + sepetteki ek coinler
function chartCoins(state) {
    if (dcaOn(state)) {
        const out = (state.dca.coins || []).map(function (c) { return c.symbol; });
        dcaOldPositions(state).forEach(function (o) { if (out.indexOf(o.symbol) < 0) out.push(o.symbol); });
        return out;
    }
    return [String((state && state.symbol) || '')].concat(
        basketExtras(state).map(function (x) { return x.symbol; }));
}

// Coin secim dugmeleri (sadece birden fazla coin varken)
function renderCoinButtons(state) {
    const box = document.getElementById('coinButtons');
    if (!box) return;
    const main = String((state && state.symbol) || '');
    const coins = chartCoins(state);
    if (dcaOn(state)) {
        // Secim yoksa ya da coin listeden ciktiysa: islemi acik olan, o da yoksa ilk coin
        if (coins.length && coins.indexOf(chartPick) < 0) {
            const open = dcaDeals(state)[0];
            chartPick = open ? open.symbol : coins[0];
        }
    } else if (chartPick && state && state.trend && coins.indexOf(chartPick) < 0) {
        chartPick = '';       // secilen coin artik sepette degilse ana coine don
    }
    const key = coins.join(',') + '|' + chartPick;
    if (key === coinBtnKey) return;
    coinBtnKey = key;
    box.hidden = coins.length < 2;
    const cur = chartPick || main;
    box.innerHTML = coins.map(function (s) {
        return '<button class="tf-btn' + (s === cur ? ' active' : '') + '" data-action="setChartCoin" data-arg="' +
            escapeAttr(s) + '">' + escHtml(s.split('/')[0]) + '</button>';
    }).join('');
}

// Fiyat karti grafikte secilen coini gosterir (sepette birden fazla coin varken)
function renderPriceCard(d) {
    const el = document.getElementById('price');
    if (!el) return;
    const cs = chartState(d || {});
    const px = Number(cs.price);
    el.textContent = px > 0 ? '$' + (px >= 100 ? fmt(px, 2) : fmtPrice(px)) : '-';
    const title = document.getElementById('priceTitle');
    if (title) {
        const multi = chartCoins(d || {}).length > 1;
        title.textContent = multi ? 'Fiyat · ' + coinBase(cs.symbol) : 'Fiyat';
    }
}

function setChartCoin(sym) {
    const st = window.__lastState || {};
    const pick = (sym && (dcaOn(st) || sym !== String(st.symbol || ''))) ? sym : '';
    if (pick === chartPick) return;
    chartPick = pick;
    try { localStorage.setItem('chartPick', pick); } catch (e) { /* yoksay */ }
    coinBtnKey = '';
    renderCoinButtons(st);
    renderPriceCard(st);
    selectedTradeId = null;
    renderTradeDetail();
    loadKlines(true);
}

// Grafik icin durum: secilen ek coinin fiyati, trend seviyeleri ve pozisyonu
function chartState(state) {
    if (!chartPick) return state;
    if (dcaOn(state)) {
        const c = (state.dca.coins || []).filter(function (e) { return e.symbol === chartPick; })[0] || null;
        const o = dcaOldPositions(state).filter(function (e) { return e.symbol === chartPick; })[0] || null;
        if (!c && !o) return state;
        return Object.assign({}, state, { symbol: chartPick, price: (c && c.price) || (o && o.price) || 0,
            dcaCoin: c, dcaOld: o, grid_levels: [], grid_engine: null, futures: null });
    }
    const x = basketExtras(state).filter(function (e) { return e.symbol === chartPick; })[0];
    if (!x) return state;
    const tr = Object.assign({}, x, { enabled: true, fees: (state.trend || {}).fees });
    return Object.assign({}, state, { symbol: x.symbol, price: x.price, trend: tr,
        grid_levels: [], grid_engine: null, futures: null });
}

function updateChart(state) {
    if (!proChart) return;
    if (!state || typeof state !== 'object') state = window.__lastState || {};
    renderCoinButtons(state);
    state = chartState(state);
    const sym = String(state.symbol || '');
    if (sym && chartSymbol && sym !== chartSymbol) {
        loadKlines(true);
        return;
    }
    const refreshMs = chartTf === '1m' ? 15000 : 30000;
    if (Date.now() - lastKlinesFetch > refreshMs) loadKlines(false);

    const price = Number(state.price);
    if (price > 0 && chartCandles.length) {
        const tf = TF_SEC[chartTf];
        const t = Math.floor(Date.now() / 1000 / tf) * tf + LOCAL_SHIFT;
        const last = chartCandles[chartCandles.length - 1];
        if (t === last.time) {
            last.high = Math.max(last.high, price);
            last.low = Math.min(last.low, price);
            last.close = price;
            candleSeries.update({ time: last.time, open: last.open, high: last.high, low: last.low, close: last.close });
        } else if (t > last.time) {
            const nb = { time: t, open: last.close, high: Math.max(last.close, price),
                low: Math.min(last.close, price), close: price, volume: 0 };
            chartCandles.push(nb);
            candleSeries.update({ time: nb.time, open: nb.open, high: nb.high, low: nb.low, close: nb.close });
        }
        updateLegend(null);
    }
    refreshMarkers(state);
    refreshPriceLines(state);
}

function setTimeframe(tf) {
    if (!TF_SEC[tf] || tf === chartTf) return;
    chartTf = tf;
    try { localStorage.setItem('chartTf', tf); } catch (e) { /* yoksay */ }
    renderTfButtons();
    selectedTradeId = null;
    renderTradeDetail();
    loadKlines(true);
}

function fitChart() {
    if (proChart) proChart.timeScale().fitContent();
}

function toggleVolume() {
    showVolume = !showVolume;
    const btn = document.getElementById('btnVol');
    if (btn) btn.classList.toggle('active', showVolume);
    applyBars('keep');
}

/**
 * Grid seviyelerini gizler/gosterir.
 */
function toggleGridLevels() {
    gridVisible = !gridVisible;
    const btn = document.getElementById('btnGrid');
    if (btn) btn.classList.toggle('active', gridVisible);
    refreshPriceLines(window.__lastState || {});
    const what = dcaOn(window.__lastState) ? 'Hedef ve ek emir çizgileri'
        : (trendOn(window.__lastState) ? 'Trend tetik seviyeleri' : 'Grid seviyeleri');
    showToast(what + (gridVisible ? ' gösteriliyor' : ' gizlendi'));
}

/**
 * Alis/satis isaretlerini gizler/gosterir.
 */
function togglePoints(kind) {
    const st = window.__conquerorPointState || (window.__conquerorPointState = { buy: true, sell: true });
    st[kind] = !st[kind];
    const btn = document.getElementById(kind === 'buy' ? 'btnBuy' : 'btnSell');
    if (btn) btn.classList.toggle('active', st[kind]);
    refreshMarkers(window.__lastState || {});
    showToast((kind === 'buy' ? 'Alış' : 'Satış') + ' işaretleri ' + (st[kind] ? 'gösteriliyor' : 'gizlendi'));
}

/**
 * Grafik ayarlarini sifirlar.
 */
function resetChart() {
    gridVisible = true;
    showVolume = true;
    selectedTradeId = null;
    renderTradeDetail();
    window.__conquerorPointState = { buy: true, sell: true };
    ['btnGrid', 'btnBuy', 'btnSell', 'btnVol'].forEach(function (id) {
        const b = document.getElementById(id);
        if (b) b.classList.add('active');
    });
    applyBars('reset');
    refreshPriceLines(window.__lastState || {});
    showToast('Grafik sıfırlandı');
}

// =====================================================================
//  GECMISTEN OGRENME paneli
// =====================================================================
const REGIME_TR = { YUKSELEN: 'Yükselen', DUSEN: 'Düşen', YATAY: 'Yatay' };

// Sunucu (Hostinger) saati UTC ve saat dilimi eki olmadan yaziyor:
// "2026-12-22T13:29:52" -> tarayici bunu YEREL sanip 3 saat geri
// gosteriyordu. Eki olmayan zaman damgalari UTC kabul edilir.
function srvDate(iso) {
    if (!iso) return null;
    let s = String(iso).trim().replace(' ', 'T');
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(s) && !/(Z|[+-]\d{2}:?\d{2})$/.test(s)) s += 'Z';
    const d = new Date(s);
    return isNaN(d.getTime()) ? null : d;
}

// Bot durumu birkac saniyede bir yazar; 55. dakikadaki planli devir 1 dakikadan
// kisa surer. 3 dakikadir yeni durum yoksa bot calismiyordur. Sure sunucu
// saatine (server_time) gore olculur, tarayicinin saati yanlis olsa da dogru cikar.
const BOT_SESSIZ_SN = 180;
function botSessizSn(d) {
    const t = srvDate(d && d.updated_at);
    const simdi = Number(d && d.server_time) * 1000;
    if (!t || !(simdi > 0)) return null;
    const sn = Math.round((simdi - t.getTime()) / 1000);
    return sn > BOT_SESSIZ_SN ? sn : null;
}
function sessizMetni(sn) {
    if (sn < 3600) return Math.max(1, Math.round(sn / 60)) + ' dakikadır';
    if (sn < 2 * 86400) return Math.round(sn / 3600) + ' saattir';
    return Math.round(sn / 86400) + ' gündür';
}
function botDurduYaz(sn, d) {
    const el = document.getElementById('botDurdu');
    if (!el) return;
    if (sn === null) { el.hidden = true; return; }
    const t = srvDate(d.updated_at), p2 = n => String(n).padStart(2, '0');
    el.textContent = '⚠ Bot ' + sessizMetni(sn) + ' çalışmıyor (son haber '
        + p2(t.getDate()) + '.' + p2(t.getMonth() + 1) + ' ' + p2(t.getHours()) + ':' + p2(t.getMinutes())
        + '). Bu sürede yeni işlem açılmaz. Sunucu her 5 dakikada bir yeniden başlatmayı dener.';
    el.hidden = false;
}

// Sadece "HH:MM:SS" olan sunucu (UTC) saatini yerel saate cevir.
function srvClock(v) {
    const s = String(v || '');
    const m = /^(\d{1,2}):(\d{2})(?::(\d{2}))?$/.exec(s);
    if (!m) {
        const d = srvDate(s);
        return d ? d.toLocaleTimeString('tr-TR') : s;
    }
    const now = new Date();
    const d = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(),
        +m[1], +m[2], +(m[3] || 0)));
    const p = function (n) { return (n < 10 ? '0' : '') + n; };
    return p(d.getHours()) + ':' + p(d.getMinutes()) + (m[3] !== undefined ? ':' + p(d.getSeconds()) : '');
}

function fmtDT(iso) {
    if (!iso) return '-';
    const d = srvDate(iso) || new Date(iso);
    if (isNaN(d.getTime())) return escHtml(iso);
    return d.toLocaleString('tr-TR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
}

function renderTraining(d) {
    const box = document.getElementById('trainingBox');
    if (!box) return;
    const tr = d.training || {};
    const ml = d.learning || {};
    const fit = ml.fit || {};
    if (!tr.enabled && !tr.ran_at) {
        box.innerHTML = '<div class="muted">Geçmişten öğrenme kapalı (HISTORY_TRAINING_ENABLED=false)</div>';
        return;
    }
    let html = '';
    const status = tr.running
        ? '<span class="learn-badge active">Eğitiliyor…</span> <span class="muted">' + escHtml(tr.progress || '') + '</span>'
        : (tr.error ? '<span class="learn-badge" style="background:var(--red)">Hata</span> <span class="muted">' +
            escHtml(tr.error) + '</span>' : '<span class="learn-badge dim">Hazır</span>');
    html += '<div class="learn-row"><span>Durum</span><span>' + status + '</span></div>';
    if (tr.ran_at) {
        html += '<div class="learn-row"><span>Son eğitim</span><span>' + fmtDT(tr.ran_at) +
            ' <span class="muted">(' + fmt(tr.duration_s, 1) + ' sn)</span></span></div>';
        html += '<div class="learn-row"><span>Sonraki</span><span>' + fmtDT(tr.next_run_at) + '</span></div>';
        html += '<div class="learn-row"><span>İncelenen grafik</span><span><b>' + escHtml(tr.lookback_days) +
            ' gün</b> · ' + escHtml(tr.candles) + ' mum (' + escHtml(tr.timeframe) + ') · ' +
            (tr.segments || []).length + ' × ' + escHtml(tr.segment_hours) + ' sa kesit</span></div>';
        html += '<div class="train-note">' + escHtml(tr.lookback_reason || '') + '</div>';
        html += '<div class="learn-row"><span>Şu anki piyasa</span><span>' +
            escHtml(REGIME_TR[tr.current_regime] || tr.current_regime || '-') + '</span></div>';

        // Kesit zaman cizelgesi
        const segs = tr.segments || [];
        if (segs.length) {
            const maxAbs = Math.max.apply(null, segs.map(function (s) {
                return Math.abs((s.chosen || {}).net_pct || 0);
            }).concat([0.5]));
            html += '<div class="muted" style="font-size:11px;margin:10px 0 4px">Kesitler (eskiden yeniye) — çubuk: seçilen ayarın net sonucu</div>';
            html += '<div class="seg-strip">' + segs.map(function (s) {
                const net = (s.chosen || {}).net_pct || 0;
                const h = Math.max(6, Math.round(Math.abs(net) / maxAbs * 34));
                const regCls = s.regime === 'YUKSELEN' ? 'up' : (s.regime === 'DUSEN' ? 'down' : 'flat');
                const tip = fmtDT(s.start) + ' → ' + fmtDT(s.end) + '\n' + (REGIME_TR[s.regime] || s.regime) +
                    ' (' + (s.change_pct >= 0 ? '+' : '') + s.change_pct + '%)\nSeçilen ayar: net %' + net +
                    ', ' + ((s.chosen || {}).trades || 0) + ' işlem\nBu kesitin en iyisi: grid %' +
                    (s.best || {}).range_pct + ' × ' + (s.best || {}).levels + ' (net %' + (s.best || {}).net_pct + ')';
                return '<div class="seg ' + regCls + '" title="' + escAttrSafe(tip) + '">' +
                    '<div class="seg-bar ' + (net >= 0 ? 'pos' : 'neg') + '" style="height:' + h + 'px"></div></div>';
            }).join('') + '</div>';
            html += '<div class="seg-legend"><span class="up">■</span> yükselen <span class="down">■</span> düşen ' +
                '<span class="flat">■</span> yatay</div>';
        }

        // Ayar karsilastirmasi
        const ch = tr.chosen || {};
        const base = tr.baseline || {};
        html += '<div class="muted" style="font-size:11px;margin:10px 0 4px">Grid ayarları (simülasyon, ' +
            escHtml(tr.lookback_days) + ' gün)</div>';
        html += '<table class="train-table"><thead><tr><th>Grid</th><th>Seviye</th><th>Net</th><th>İşlem</th>' +
            '<th>Risk</th><th>Kazanma</th><th>Max DD</th><th>Stop</th><th>Skor</th></tr></thead><tbody>' +
            (tr.candidates || []).slice(0, 8).map(function (c) {
                const isCh = sameSetting(c, ch);
                const isBase = sameSetting(c, base);
                return '<tr class="' + (isCh ? 'chosen' : '') + '"><td>%' + c.range_pct + (isBase ? ' <span class="muted">(.env)</span>' : '') +
                    '</td><td>' + c.levels + '</td><td class="' + (c.net_pct >= 0 ? 'profit' : 'loss') + '">' +
                    (c.net_pct >= 0 ? '+' : '') + fmt(c.net_pct, 2) + '%</td><td>' + c.trades +
                    '</td><td class="muted" title="stop % · soğuma · en uzun tutma">' + riskText(c) + '</td><td>%' +
                    fmt(c.win_rate, 0) + '</td><td>%' + fmt(c.max_dd, 1) + '</td><td>' + (c.stops || 0) + '</td><td>' +
                    fmt(c.score, 2) + '</td></tr>';
            }).join('') + '</tbody></table>';
        if (base.range_pct && !(tr.candidates || []).slice(0, 8).some(function (c) { return sameSetting(c, base); })) {
            html += '<div class="train-note">.env ayarı (%' + base.range_pct + ' × ' + base.levels + ', ' + riskText(base) + '): net ' +
                (base.net_pct >= 0 ? '+' : '') + fmt(base.net_pct, 2) + '%, ' + base.trades + ' işlem, ' +
                (base.stops || 0) + ' stop, skor ' + fmt(base.score, 2) + '</div>';
        }
        const act = tr.active_params;
        html += '<div class="learn-row" style="margin-top:8px"><span>Uygulanan</span><span>' +
            (act ? '<span class="learn-badge active">grid %' + act.range_pct + ' × ' + act.levels + ' seviye</span>' +
                    (act.stop_pct !== undefined ? ' <span class="muted">' + riskText(act) + '</span>' : '')
                : '<span class="learn-badge dim">.env ayarı (%' + escHtml((tr.env_params || {}).range_pct) + ' × ' +
                  escHtml((tr.env_params || {}).levels) + ')</span>') + '</span></div>';
        if (ch.first_half !== undefined) {
            html += '<div class="learn-row"><span>Tutarlılık</span><span>1. yarı ' + signPct(ch.first_half) +
                ' · 2. yarı ' + signPct(ch.second_half) + '</span></div>';
        }
        html += '<div class="train-note">' + escHtml(tr.apply_reason || '') +
            (tr.auto_apply ? '' : ' · otomatik uygulama kapalı') + '</div>';
    }
    // Stop sonrasi yon sogumasi
    const sb = d.side_block || {};
    const sbKeys = Object.keys(sb);
    html += '<div class="learn-row"><span>Yön soğuması</span><span>' + (sbKeys.length ? sbKeys.map(function (k) {
        return '<span class="learn-badge" style="background:var(--red)">' + (k === 'buy' ? 'Long' : 'Short') +
            ' kapalı · ' + fmt(sb[k], 0) + ' dk</span>';
    }).join(' ') : '<span class="muted">yok</span>') + '</span></div>';
    // Model
    html += '<div class="muted" style="font-size:11px;margin:10px 0 4px">Öğrenme modeli</div>';
    html += '<div class="learn-row"><span>Örnekler</span><span>' + (ml.samples || 0) + ' canlı + ' +
        (ml.sim_samples || 0) + ' simülasyon <span class="muted">(ağırlık ' + fmt(ml.sim_weight || 0.3, 1) + ')</span></span></div>';
    html += '<div class="learn-row"><span>Kazanma oranı</span><span>canlı %' + fmt(ml.win_rate, 0) + ' · sim %' +
        fmt(ml.sim_win_rate, 0) + '</span></div>';
    if (fit.accuracy !== undefined) {
        html += '<div class="learn-row"><span>Model doğruluğu</span><span>%' + fmt(fit.accuracy, 1) +
            ' <span class="muted">(taban %' + fmt(fit.base_win_rate, 1) + ')</span></span></div>';
    }
    html += '<button class="tool-btn" style="margin-top:10px" data-action="trainNow"' +
        (tr.running ? ' disabled' : '') + '>🧠 Şimdi Eğit</button>';
    box.innerHTML = html;
}

function sameSetting(a, b) {
    if (!a || !b) return false;
    return a.range_pct === b.range_pct && a.levels === b.levels && a.stop_pct === b.stop_pct &&
        a.cooldown_min === b.cooldown_min && a.max_hold_h === b.max_hold_h &&
        (a.max_positions || 0) === (b.max_positions || 0) && (a.trend_pause_er || 0) === (b.trend_pause_er || 0);
}

function riskText(c) {
    if (!c || c.stop_pct === undefined || c.stop_pct === null) return '-';
    let t = 'S%' + fmt(c.stop_pct, 1) + ' · ' + (c.cooldown_min ? fmt(c.cooldown_min / 60, 0) + 'sa soğuma' : 'soğuma yok') +
        ' · ' + (c.max_hold_h ? fmt(c.max_hold_h, 0) + 'sa tut' : 'süresiz');
    if (c.max_positions) t += ' · ' + c.max_positions + ' poz';
    if (c.trend_pause_er) t += ' · trend dur ' + fmt(c.trend_pause_er, 2);
    return t;
}

// Komisyon satirinin metni (BNB indirimi)
function feeText(f) {
    if (f.error) return '<span class="warn">BNB ayarı okunamadı</span>';
    if (f.fee_burn && Number(f.bnb) > 0) {
        return '<span class="profit">BNB ile · %' + fmt(f.taker_rate * 100, 3) + '</span> · ' +
            fmt(f.bnb, 4) + ' BNB' + (f.bnb_usdt ? ' (~$' + fmt(f.bnb_usdt, 2) + ')' : '');
    }
    if (f.fee_burn) return '<span class="warn">BNB ile açık ama vadeli cüzdanda BNB yok</span>';
    return '<span class="muted">USDT ile · %' + fmt(f.taker_rate * 100, 3) + '</span>';
}

function dcaCoinHtml(c, rule) {
    const p = c.deal;
    let v, sub = '';
    if (p) {
        const long = p.side === 'long';
        v = '<span class="' + (long ? 'profit' : 'loss') + '" style="font-weight:600">' + (long ? 'LONG' : 'SHORT') +
            '</span> $' + fmtPrice(p.entry) + ' · ' + signUsd(p.pnl) + ' (' + signPct(p.pnl_pct) + ')';
        sub = p.orders + '/' + p.max_orders + ' emir, $' + fmt(p.usd, 2) + ' · hedef $' + fmtPrice(p.tp) +
            (p.next_add ? ' · ' + p.orders + '. ek emir $' + fmtPrice(p.next_add) + (p.add_live ? '' : ' (henüz verilmedi)')
                : ' · ek emir hakkı doldu');
    } else if (c.busy) {
        v = '<span class="warn">eski kuralın pozisyonu kapanınca başlar</span>';
    } else if (c.foreign) {
        v = '<span class="warn">botun açmadığı pozisyon var, dokunmuyor</span>';
    } else if (c.note) {
        v = '<span class="warn">' + escHtml(c.note) + '</span>';
    } else if (c.dir === null || c.dir === undefined) {
        v = '<span class="muted">trend verisi bekleniyor</span>';
    } else if (c.dir === 0) {
        v = '<span class="muted">yön belirsiz, işlem açmaz</span>';
    } else {
        v = '<span class="muted">' + (c.dir > 0 ? 'kısa düşüş bekliyor' : 'kısa yükseliş bekliyor') +
            (c.rsi !== null && c.rsi !== undefined ? ' · RSI ' + fmt(c.rsi, 0) + (c.dir > 0
                ? ' (' + fmt(rule.rsi_low, 0) + ' altında alır)' : ' (' + fmt(rule.rsi_high, 0) + ' üstünde satar)') : '') + '</span>';
    }
    const arrow = c.dir > 0 ? ' <span class="profit" title="trend yukarı">▲</span>'
        : (c.dir < 0 ? ' <span class="loss" title="trend aşağı">▼</span>' : '');
    return '<div class="learn-row"><span><b>' + escHtml(coinBase(c.symbol)) + '</b>' + arrow + '</span>' +
        '<span style="text-align:right">' + v +
        (sub ? '<div class="muted" style="font-size:11px">' + sub + '</div>' : '') + '</span></div>';
}

function renderDca(d, box) {
    const dca = d.dca, rule = dca.rule || {};
    const row = function (k, v) {
        return '<div class="learn-row"><span>' + k + '</span><span style="text-align:right">' + v + '</span></div>';
    };
    const head = function (t) {
        return '<div class="muted" style="font-size:11px;margin:10px 0 4px;letter-spacing:.04em">' + t + '</div>';
    };
    let html = '<div class="train-note">Trend yukarıyken kısa düşüşte alır, aşağıyken kısa yükselişte satar (short). ' +
        'Fiyat ters giderse her %' + fmt(rule.step_pct, 0) + "'te aynı tutarı ekler (en fazla " + fmt(rule.extra, 0) +
        ' kez). Ortalama maliyetin %' + fmt(rule.tp_pct, 0) + ' ilerisinde hepsini kapatır. Trend dönerse de kapatır.</div>';
    if (dca.blocked) html += row('Yeni işlem', '<span class="warn">güvenlik molası, açık işlemler yönetiliyor</span>');
    html += row('Toplam pozisyon', '$' + fmt(dca.total_notional, 2) +
        ' <span class="muted">/ en fazla $' + fmt(dca.cap_usd, 2) + '</span>');
    html += row('Açık kâr/zarar', signUsd(dca.open_pnl));
    html += row('Kapanan işlemler', dca.closed_total
        ? dca.closed_total + ' <span class="muted">(' + dca.won_total + ' kârlı)</span> · ' + signUsd(dca.pnl_total)
        : '<span class="muted">henüz yok</span>');
    html += row('Bugün', (dca.day_orders || 0) + ' emir, ' + (dca.day_closed || 0) + ' kapanan · ' + signUsd(dca.day_pnl));
    html += head('COİNLER');
    (dca.coins || []).forEach(function (c) { html += dcaCoinHtml(c, rule); });
    const old = dcaOldPositions(d);
    if (old.length) {
        html += head('1 SAATLİK KURALDAN KALAN (kendi stopuyla kapanacak)');
        old.forEach(function (o) {
            const long = o.side === 'long', pc = Number(o.pnl_pct);
            html += row('<b>' + escHtml(coinBase(o.symbol)) + '</b>', '<span class="' + (long ? 'profit' : 'loss') +
                '" style="font-weight:600">' + (long ? 'LONG' : 'SHORT') + '</span> $' + fmtPrice(o.entry) +
                (isFinite(pc) ? ' · ' + signPct(pc) : '') + ' <span class="muted">· stop $' + fmtPrice(o.stop) + '</span>');
        });
    }
    if ((dca.fees || {}).checked_at) html += row('Komisyon', feeText(dca.fees));
    if (dca.last_event) {
        html += '<div class="muted" style="font-size:11px;margin-top:6px">' + escHtml(dca.last_event) + '</div>';
    }
    box.innerHTML = html;
}

// Sinyal karti: bot ne yapiyor, hangi coinde hangi yon
function dcaSignal(d) {
    const dca = d.dca, n = dcaDeals(d).length;
    const dirs = (dca.coins || []).map(function (c) {
        return coinBase(c.symbol) + (c.dir > 0 ? ' ▲' : (c.dir < 0 ? ' ▼' : ' –'));
    }).join(' · ');
    if (dca.blocked) {
        return { text: 'MOLA', cls: 'value loss', why: 'Güvenlik molası: yeni işlem açılmıyor. Trend: ' + dirs };
    }
    return { text: n ? n + ' İŞLEM' : 'BEKLE', cls: 'value ' + (n ? 'signal-buy' : 'muted'),
        why: 'Trend: ' + dirs + ' (▲ kısa düşüşte alır, ▼ kısa yükselişte satar)' };
}

// Risk karti: DCA modunda gecerli olan sinirlar
function dcaRiskHtml(d) {
    const dca = d.dca, rule = dca.rule || {};
    const used = dca.cap_usd > 0 ? Math.min(100, dca.total_notional / dca.cap_usd * 100) : 0;
    return '<div style="display:flex;justify-content:space-between;font-size:12px"><span>Toplam Pozisyon</span>' +
        '<span>$' + fmt(dca.total_notional, 2) + ' / $' + fmt(dca.cap_usd, 2) + '</span></div>' +
        '<div class="progress ' + (used > 90 ? 'danger' : (used > 60 ? 'warn' : '')) + '"><div style="width:' + used +
        '%"></div></div>' +
        '<div class="muted" style="margin-top:8px">Durum: ' + (dca.blocked
            ? '<span class="loss">Güvenlik molası, yeni işlem yok</span>'
            : '<span class="profit">İşlem yapabilir (DCA botu)</span>') +
        '<div style="font-size:11px;margin-top:4px">Toplam pozisyon bakiyenin ' + katYazi(dca.cap) + ' katını geçecekse yeni emir verilmez. Yakın bir zarar ' +
        'stopu yoktur: işlem kâr hedefinde ya da trend dönünce kapanır. Acil stop, ilk fiyattan %' +
        fmt(rule.stop_pct, 0) + ' uzakta borsada durur.</div></div>';
}

function renderTrend(d) {
    const box = document.getElementById('trendBox');
    if (!box) return;
    const tt = document.getElementById('trendTitle');
    if (tt) tt.textContent = dcaOn(d) ? '🤖 DCA Botu' : '📈 Trend Modu';
    if (dcaOn(d)) {
        renderDca(d, box);
        return;
    }
    const t = d.trend || {};
    if (!t.enabled) {
        box.innerHTML = '<div class="muted" style="font-size:12px">Trend modu kapalı (strateji: ' +
            escHtml(t.strategy || 'grid') + ').</div>';
        return;
    }
    const row = function (k, v) {
        return '<div class="learn-row"><span>' + k + '</span><span>' + v + '</span></div>';
    };
    const tmin = Number(t.trail_minutes) || 60;
    const dec = function (x) { return String(x).replace('.', ','); };
    let html = row('Kural', escHtml(t.channel + ' mum kırılım · ' + dec(t.atr_mult) + ' ATR iz süren stop' +
        (tmin < 60 ? ' (' + tmin + ' dk)' : '') +
        (Number(t.breakeven_atr) > 0 ? ' · ' + dec(t.breakeven_atr) + ' ATR kârda başabaş' : '') +
        (Number(t.lock_pct) > 0 ? ' · ' + dec(t.lock_after_atr) + ' ATR kârda %' + Math.round(t.lock_pct * 100) +
            ' kâr kilidi' : '') +
        (Number(t.take_profit_pct) > 0 ? ' · %' + dec(t.take_profit_pct) + ' kâr hedefi' : '') + ' · ' + t.timeframe));
    if (t.exposure) {
        const nc = Number(t.coins) || 1;
        html += row('Pozisyon büyüklüğü', 'bakiye × ' + fmt(t.exposure, 1) + (nc > 1 ? ' ÷ ' + nc + ' coin' : '') +
            (t.next_notional ? ' ≈ $' + fmt(t.next_notional, 2) + (nc > 1 ? ' / coin' : '') : '') +
            (t.leverage ? ' · Binance ' + t.leverage + 'x' : ''));
    }
    if (t.block_reason) {
        html += row('Yeni pozisyon', '<span class="warn">' + escHtml(t.block_reason) + '</span>');
    } else if (t.size_block && !t.position) {
        html += row('Yeni pozisyon', '<span class="warn">' + escHtml(t.size_block) + '</span>');
    }
    if (t.pnl_total !== undefined && t.pnl_total !== null) {
        // Coin sepetinde K/Z tum coinlerin toplami
        const xs = Array.isArray(t.extras) ? t.extras : [];
        let pt = Number(t.pnl_total || 0), dp = Number(t.day_pnl || 0);
        xs.forEach(function (x) { pt += Number(x.pnl_total || 0); dp += Number(x.day_pnl || 0); });
        html += row(xs.length ? 'Trend K/Z, ' + (xs.length + 1) + ' coin (toplam · bugün)' : 'Trend K/Z (toplam · bugün)', '<span class="' + (pt >= 0 ? 'profit' : 'loss') + '">' +
            (pt >= 0 ? '+' : '') + '$' + fmt(pt, 2) + '</span> · <span class="' + (dp >= 0 ? 'profit' : 'loss') + '">' +
            (dp >= 0 ? '+' : '') + '$' + fmt(dp, 2) + '</span>');
    }
    if (t.waiting_grid) {
        html += row('Durum', '<span class="warn">Grid\'den kalan pozisyon kapanınca başlayacak</span>');
    }
    const p = t.position;
    const ex = p ? trendExitPlan(t, d.price, d.futures) : null;
    if (p) {
        const long = p.side === 'long';
        html += row('Pozisyon', '<span class="' + (long ? 'profit' : 'loss') + '" style="font-weight:600">' +
            (long ? '▲ LONG' : '▼ SHORT') + '</span> ' + fmt(ex ? ex.amount : p.amount, 4));
        html += row('Giriş', '$' + fmtPrice(ex ? ex.entry : p.entry));
        if (ex && ex.nowPct !== null) {
            html += row('Anlık', signPct(ex.nowPct) + (ex.nowPnl !== null ? ' · ' + signUsd(ex.nowPnl) : ''));
        } else {
            html += row('Anlık', signPct(Number(p.pnl_pct || 0)));
        }
        if (ex) {
            html += '<div class="muted" style="font-size:11px;margin:10px 0 2px;letter-spacing:.04em">' +
                'NE ZAMAN KAPANIR</div>';
            html += row('Fiyat buna ' + (long ? 'inerse' : 'çıkarsa'), '<b>$' + fmtPrice(ex.stop) + '</b>' +
                (ex.distPct !== null ? ' <span class="muted">· şu an %' + fmt(ex.distPct, 1) + ' ' +
                    (long ? 'aşağıda' : 'yukarıda') + '</span>' : '') +
                ' <span class="muted">(borsadaki stop)</span>');
            html += row('O zaman sonuç', signUsd(ex.stopPnl) +
                (ex.locked ? ' <span class="profit">· kâr kilitli</span>' : ''));
            const every = ex.step < 60 ? ex.step + ' dakikada' : 'saat başı';
            html += row('Stop her ' + every + ' ' + (long ? 'yükselir' : 'düşer'), ex.nextStop !== ex.stop
                ? 'saat ' + ex.nextHour + ' güncellemesinde → ~$' + fmtPrice(ex.nextStop) +
                  ' <span class="muted">(fiyat burada kalırsa)</span>'
                : 'saat ' + ex.nextHour + ' güncellemesinde değişmez <span class="muted">(fiyat burada kalırsa)</span>');
            if (ex.beDone) {
                html += row('Başabaş', '<span class="profit">stop girişin ' + (long ? 'üstünde' : 'altında') +
                    ' — artık zararla kapanmaz</span>');
            } else if (!ex.locked && ex.beTrigger) {
                html += row('Zarar riski biter', 'fiyat $' + fmtPrice(ex.beTrigger) +
                    ' seviyesine ' + (long ? 'çıkınca' : 'inince') + ' <span class="muted">stop girişe çekilir</span>');
            } else if (!ex.locked && ex.beClose) {
                html += row('Zarar riski biter', (ex.step < 60 ? ex.step + ' dk' : 'saatlik') + ' kapanış ' +
                    (long ? '>' : '<') + ' $' +
                    fmtPrice(ex.beClose) + ' <span class="muted">olursa stop girişe gelir</span>');
            }
            if (ex.lockPct > 0) {
                const lp = '%' + Math.round(ex.lockPct * 100);
                if (ex.lockOn) {
                    html += row('Kâr kilidi', '<span class="profit">devrede — stop, kârın ' + lp + ' kadarını korur</span>');
                } else if (ex.lockTrigger) {
                    html += row('Kâr kilidi', (ex.step < 60 ? ex.step + ' dk' : 'saatlik') + ' kapanış ' +
                        (long ? '>' : '<') + ' $' + fmtPrice(ex.lockTrigger) +
                        ' olunca <span class="muted">stop, kârın ' + lp + ' kadarını korur</span>');
                }
            }
            if (ex.reverse) {
                html += row('Ters sinyal', 'saatlik kapanış ' + (long ? '<' : '>') + ' $' + fmtPrice(ex.reverse) +
                    ' → kapatır, ' + (long ? 'short' : 'long') + ' açar');
            }
            html += ex.tpPrice
                ? row('Kâr hedefi', 'fiyat $' + fmtPrice(ex.tpPrice) + ' olunca kapanır <span class="muted">(%' + fmt(ex.tpPct, 0) + ' · sonuç ' + usdTxt(ex.tpPnl) + ')</span>')
                : row('Kâr hedefi', '<span class="muted">yok — trend sürdükçe açık kalır</span>');
        } else {
            html += row('Stop (borsada)', '$' + fmtPrice(p.stop));
        }
    } else if (!t.waiting_grid) {
        html += row('Pozisyon', '<span class="muted">Yok — kırılım bekleniyor</span>');
    }
    if (!p && t.high && t.low) {
        html += row('Long tetik (saatlik kapanış >)', '$' + fmt(t.high, 2));
        html += row('Short tetik (saatlik kapanış <)', '$' + fmt(t.low, 2));
    }
    if (t.atr) html += row('ATR (1s)', '$' + fmt(t.atr, 2));
    html += renderTrendExtras(t);
    const f = t.fees || {};
    if (f.checked_at) html += row('Komisyon', feeText(f));
    if (t.last_event) {
        html += '<div class="muted" style="font-size:11px;margin-top:6px">' +
            escHtml(String(t.last_event).replace('[TREND] ', '')) + '</div>';
    }
    box.innerHTML = html;
}

// Sepetteki diger coinler (ETH, SOL...): ayni kural, ayri pozisyon ve stop
function renderTrendExtras(t) {
    const xs = Array.isArray(t.extras) ? t.extras : [];
    if (!xs.length) return '';
    const base = function (s) { return String(s || '').split('/')[0]; };
    let h = '<div class="muted" style="font-size:11px;margin:10px 0 2px;letter-spacing:.04em">' +
        'DİĞER COİNLER (aynı kural, ayrı pozisyon)</div>';
    xs.forEach(function (x) {
        const name = '<b>' + escHtml(base(x.symbol)) + '</b>';
        if (x.error) {
            h += '<div class="learn-row"><span>' + name + '</span><span class="warn">' + escHtml(x.error) + '</span></div>';
            return;
        }
        const p = x.position;
        let v;
        if (p) {
            const long = p.side === 'long';
            const pc = Number(p.pnl_pct);
            v = '<span class="' + (long ? 'profit' : 'loss') + '" style="font-weight:600">' + (long ? '▲ LONG' : '▼ SHORT') +
                '</span> $' + fmtPrice(p.entry) + (isFinite(pc) ? ' · ' + signPct(pc) : '') +
                ' <span class="muted">· stop $' + fmtPrice(p.stop) + (p.tp_price ? ' · hedef $' + fmtPrice(p.tp_price) : '') + '</span>';
        } else if (x.block_reason) {
            v = '<span class="warn">' + escHtml(x.block_reason) + '</span>';
        } else if (x.size_block) {
            v = '<span class="warn">' + escHtml(x.size_block) + '</span>';
        } else if (x.high && x.low) {
            v = '<span class="muted">bekliyor</span> · ' + (x.price ? '$' + fmtPrice(x.price) + ' · ' : '') +
                'LONG > $' + fmtPrice(x.high) + ' · SHORT < $' + fmtPrice(x.low);
        } else {
            v = '<span class="muted">veri bekleniyor</span>';
        }
        const pt = Number(x.pnl_total || 0);
        if (pt) v += ' <span class="' + (pt >= 0 ? 'profit' : 'loss') + '">(toplam ' + (pt >= 0 ? '+' : '') + '$' + fmt(pt, 2) + ')</span>';
        h += '<div class="learn-row"><span>' + name + '</span><span>' + v + '</span></div>';
    });
    return h;
}

function renderSimLive(d) {
    const box = document.getElementById('simLiveBox');
    if (!box) return;
    const sl = d.sim_live || {};
    const rg = d.regime || {};
    let html = '';
    // Piyasa korumasi
    let st = '<span class="learn-badge dim">Normal</span>';
    if (rg.paused === 'shock') {
        st = '<span class="learn-badge" style="background:var(--red)">Ani hareket · ' + fmt(rg.shock_left_min, 0) + ' dk bekleme</span>';
    } else if (rg.paused === 'trend') {
        st = '<span class="learn-badge" style="background:var(--amber)">Güçlü trend · yeni işlem yok</span>';
    }
    html += '<div class="learn-row"><span>Piyasa koruması</span><span>' + st + '</span></div>';
    if (rg.er !== undefined) {
        html += '<div class="train-note">Son 4 sa hareket ' + signPct(rg.move_pct) + ' · yön verimi %' + fmt((rg.er || 0) * 100, 0) +
            ' · trend durdurma ' + (rg.er_min ? 'açık (≥%' + fmt(rg.er_min * 100, 0) + ' ve ≥%' + fmt(rg.move_min, 1) + ')' : 'kapalı') +
            ' · son mum sıçraması %' + fmt(rg.jump_pct, 2) + '</div>';
    }
    if (!sl.total) {
        html += '<div class="muted" style="margin-top:8px">Henüz karşılaştırma yok — her eğitimde (6 saatte bir) son dönemin ' +
            'simülasyonu gerçek işlemlerle karşılaştırılır.</div>';
        box.innerHTML = html;
        return;
    }
    const t = sl.total;
    const gap = (t.live_net || 0) - (t.sim_net || 0);
    html += '<div class="bt-stats" style="margin-top:8px">' +
        '<div><span>Simülasyon</span>' + signPct(t.sim_net) + '<span class="muted" style="font-size:10px">' + t.sim_trades + ' işlem</span></div>' +
        '<div><span>Gerçek</span>' + signPct(t.live_net) + '<span class="muted" style="font-size:10px">' + t.live_trades + ' işlem · ' +
            (t.live_usdt >= 0 ? '+' : '') + fmt(t.live_usdt, 2) + ' $</span></div>' +
        '<div><span>Fark</span>' + signPct(gap) + '</div>' +
        '<div><span>Süre</span><b>' + fmt(t.hours, 0) + ' sa</b></div></div>';
    html += '<div class="train-note">' + (Math.abs(gap) <= Math.max(1, Math.abs(t.sim_net) * 0.5)
        ? 'Gerçek sonuçlar simülasyona yakın — eğitimin seçimlerine güvenilebilir.'
        : (gap < 0 ? 'Gerçek sonuç simülasyondan kötü — kayma, gecikme veya kaçan dolumlar olabilir; eğitimin tahmini iyimser.'
            : 'Gerçek sonuç simülasyondan iyi — simülasyon temkinli.')) +
        ' (işlem başına net % toplamı, kaldıraçsız)</div>';
    html += '<table class="train-table"><thead><tr><th>Dönem</th><th>Sim</th><th>Gerçek</th><th>İşlem (s/g)</th></tr></thead><tbody>' +
        (sl.recent || []).slice().reverse().map(function (h) {
            return '<tr><td>' + fmtDT(new Date(h.to_ts).toISOString()) + ' <span class="muted">(' + fmt(h.hours, 0) + ' sa)</span></td><td>' +
                signPct(h.sim_net) + '</td><td>' + signPct(h.live_net) + '</td><td>' + h.sim_trades + ' / ' + h.live_trades + '</td></tr>';
        }).join('') + '</tbody></table>';
    box.innerHTML = html;
}

function signPct(v) {
    if (v === null || v === undefined) return '-';
    return '<span class="' + (v >= 0 ? 'profit' : 'loss') + '">' + (v >= 0 ? '+' : '') + fmt(v, 2) + '%</span>';
}

function usdTxt(v) {
    const n = Number(v) || 0;
    return (n >= 0 ? '+' : '−') + '$' + fmt(Math.abs(n), 2);
}

function signUsd(v) {
    return '<span class="' + ((Number(v) || 0) >= 0 ? 'profit' : 'loss') + '">' + usdTxt(v) + '</span>';
}

/**
 * Trend pozisyonunun cikis plani: hangi fiyatta kapanir, kapanirsa sonuc kac $,
 * stop bir sonraki guncellemede nereye gelir, zarar riski ne zaman biter.
 * Giris/miktar icin borsadaki pozisyon (varsa) kullanilir.
 */
/** Trend guvenlik limitleri metni (0 = kapali). */
function trendLimitsText(t) {
    const lim = (t && t.limits) || {};
    const dl = lim.daily_loss_pct !== undefined && lim.daily_loss_pct !== null ? Number(lim.daily_loss_pct) : 10;
    const dd = lim.max_dd_pct !== undefined && lim.max_dd_pct !== null ? Number(lim.max_dd_pct) : 35;
    return (dl > 0 ? 'günlük işlem zararı %' + fmt(dl, 0) : 'günlük zarar sınırı yok (zarardan sonra durmaz)') + ', ' +
        (dd > 0 ? 'toplam düşüş %' + fmt(dd, 0) + ' olursa 1 gün mola' : 'toplam düşüş sınırı yok');
}

function trendExitPlan(t, price, fu) {
    const p = t && t.position;
    if (!p || !(p.entry > 0) || !(p.stop > 0)) return null;
    const long = p.side === 'long';
    const dir = long ? 1 : -1;
    let entry = Number(p.entry), amt = Number(p.amount) || 0, unreal = null;
    const xp = ((fu && fu.positions) || []).filter(function (x) { return x && x.side === p.side; })[0];
    if (xp && Number(xp.entry_price) > 0) {
        entry = Number(xp.entry_price);
        if (Number(xp.contracts) > 0) amt = Number(xp.contracts);
        if (xp.unrealized !== undefined && xp.unrealized !== null) unreal = Number(xp.unrealized);
    }
    const fee = Number((t.fees && t.fees.taker_rate) || 0.0005);
    const k = Number(t.atr_mult) || 2;
    const atr = Number(t.atr) || 0;
    const px = Number(price) || 0;
    const stop = Number(p.stop);
    // Komisyon dahil basabas: stop bu fiyattaysa net sonuc ~0
    const be = long ? entry * (1 + fee) / (1 - fee) : entry * (1 - fee) / (1 + fee);
    const plan = {
        long: long, entry: entry, amount: amt, stop: stop,
        stopPnl: dir * (stop - entry) * amt - (entry + stop) * amt * fee,
        nowPnl: unreal !== null ? unreal : (px > 0 ? dir * (px - entry) * amt : null),
        nowPct: px > 0 ? dir * (px / entry - 1) * 100 : null,
        distPct: px > 0 ? Math.abs(px - stop) / px * 100 : null,
        locked: dir * (stop - be) >= 0,
        nextStop: stop,
        beClose: atr > 0 ? be + dir * k * atr : null,
        reverse: null
    };
    // Bir sonraki guncellemede stop = son kapanis -/+ k*ATR, sadece kar yonunde hareket eder
    if (px > 0 && atr > 0) {
        const ns = px - dir * k * atr;
        plan.nextStop = long ? Math.max(stop, ns) : Math.min(stop, ns);
    }
    // Ters sinyal (20 saatlik dibin altinda / tepenin ustunde kapanis) stoptan once gelecekse
    const rev = Number(long ? t.low : t.high) || 0;
    if (rev > 0 && (long ? rev > stop : rev < stop)) plan.reverse = rev;
    // Stop guncelleme araligi (15 dk / saat basi) ve bir sonraki guncelleme saati
    const tm = Number(t.trail_minutes) || 60;
    plan.step = tm > 0 && tm < 60 ? tm : 60;
    const nx = new Date();
    const mi = nx.getMinutes();
    nx.setMinutes(mi - (mi % plan.step) + plan.step, 0, 0);
    plan.nextHour = String(nx.getHours()).padStart(2, '0') + ':' + String(nx.getMinutes()).padStart(2, '0');
    // Basabas: fiyat girisin N ATR ilerisine gelince stop giris + komisyona cekilir
    const beAtr = Number(t.breakeven_atr) || 0;
    plan.beDone = !!p.be;
    plan.beTrigger = null;
    if (beAtr > 0 && !p.be) {
        const a0 = Number(p.atr0) || atr;
        plan.beTrigger = Number(p.be_trigger) || (a0 > 0 ? entry + dir * beAtr * a0 : null);
    }
    // Kar hedefi: fiyat girisin take_profit_pct kadar karina gelince kapanir
    const tpPct = Number(t.take_profit_pct) || 0;
    plan.tpPct = tpPct;
    plan.tpPrice = tpPct > 0 ? (Number(p.tp_price) || entry * (1 + dir * tpPct / 100)) : null;
    plan.tpPnl = plan.tpPrice ? dir * (plan.tpPrice - entry) * amt - (entry + plan.tpPrice) * amt * fee : null;
    // Kar kilidi: kar lock_after x ATR'yi gecince stop en az giris + lock_pct x kar
    plan.lockPct = Number(t.lock_pct) || 0;
    plan.lockOn = !!p.lock_on;
    plan.lockTrigger = null;
    if (plan.lockPct > 0) {
        const a0l = Number(p.atr0) || atr;
        const after = Number(t.lock_after_atr) || 0;
        plan.lockTrigger = Number(p.lock_trigger) || (a0l > 0 ? entry + dir * after * a0l : null);
        if (px > 0 && plan.lockTrigger && dir * (px - plan.lockTrigger) >= 0) {
            const lk = entry + dir * plan.lockPct * (px - entry);
            plan.nextStop = long ? Math.max(plan.nextStop, lk) : Math.min(plan.nextStop, lk);
        }
    }
    return plan;
}

function renderScanner(d) {
    const box = document.getElementById('scannerBox');
    if (!box) return;
    const sc = d.scanner || {};
    if (!sc.ran_at) {
        box.innerHTML = '<div class="muted">Henüz tarama yok — her eğitimden sonra (6 saatte bir) çalışır.</div>';
        return;
    }
    if (!sc.ok) {
        box.innerHTML = '<div class="muted">Tarama başarısız: ' + escHtml(sc.error || '-') + '</div>';
        return;
    }
    let html = '<div class="train-note">Grid için en uygun coinler: yatay ama hareketli olanlar yüksek puan alır. ' +
        'Bot sembolü kendisi değiştirmez — sadece öneri.</div>';
    html += '<table class="train-table"><thead><tr><th>#</th><th>Coin</th><th>Puan</th><th>Saatlik hareket</th>' +
        '<th>Yön verimi</th><th>3g değişim</th><th>Hacim</th></tr></thead><tbody>' +
        (sc.coins || []).slice(0, 10).map(function (c) {
            return '<tr class="' + (c.current ? 'chosen' : '') + '"><td>' + c.rank + '</td><td>' +
                escHtml(String(c.symbol).split('/')[0]) + (c.current ? ' <span class="muted">(şu an)</span>' : '') +
                '</td><td><b>' + fmt(c.score, 1) + '</b></td><td>%' + fmt(c.atr_pct, 2) + '</td><td>%' +
                fmt(c.er * 100, 0) + '</td><td class="' + (c.change_pct >= 0 ? 'profit' : 'loss') + '">' +
                (c.change_pct >= 0 ? '+' : '') + fmt(c.change_pct, 1) + '%</td><td>$' + fmtVol(c.volume) + '</td></tr>';
        }).join('') + '</tbody></table>';
    const cur = sc.current;
    html += '<div class="learn-row" style="margin-top:8px"><span>Mevcut coin</span><span>' +
        (cur ? escHtml(String(cur.symbol).split('/')[0]) + ': ' + sc.scanned + ' coin içinde <b>#' + cur.rank +
            '</b> (puan ' + fmt(cur.score, 1) + ')' : '<span class="muted">listede yok</span>') + '</span></div>';
    html += '<div class="muted" style="font-size:11px">Son tarama: ' + fmtDT(sc.ran_at) +
        ' · yön verimi düşük = yatay salınım (grid için iyi)</div>';
    box.innerHTML = html;
}

function renderBacktest(d) {
    const box = document.getElementById('backtestResult');
    if (!box) return;
    const bt = d.backtest || {};
    const btn = document.getElementById('btnBacktest');
    if (btn) btn.disabled = !!bt.running;
    if (bt.running) {
        box.innerHTML = '<span class="learn-badge active">Test çalışıyor…</span> <span class="muted">' +
            escHtml(bt.progress || '') + '</span>';
        return;
    }
    if (!bt.ran_at) {
        box.innerHTML = '<div class="muted">Ayarları girip “Testi Çalıştır”a basın. Boş alanlar mevcut .env ayarını kullanır.</div>';
        return;
    }
    if (!bt.ok) {
        box.innerHTML = '<div class="muted">Test başarısız: ' + escHtml(bt.error || '-') + '</div>';
        return;
    }
    const sm = bt.summary || {};
    const p = bt.params || {};
    let html = '<div class="muted" style="font-size:11px;margin-bottom:6px">' + escHtml(bt.symbol) + ' · ' +
        escHtml(bt.days) + ' gün · grid %' + escHtml(p.range_pct) + ' × ' + escHtml(p.levels) + ' · ' + riskText(p) +
        ' · ücret %' + fmt((bt.fee_rate || 0) * 100, 3) + ' · ' + fmtDT(bt.ran_at) + '</div>';
    html += '<div class="bt-stats">' +
        '<div><span>Net</span>' + signPct(sm.net_pct) + '</div>' +
        '<div><span>İşlem</span><b>' + (sm.trades || 0) + '</b></div>' +
        '<div><span>Kazanma</span><b>%' + fmt(sm.win_rate, 0) + '</b></div>' +
        '<div><span>Max DD</span><b class="loss">%' + fmt(sm.max_dd, 2) + '</b></div>' +
        '<div><span>Stop</span><b>' + (sm.stops || 0) + '</b></div>' +
        '<div><span>Al-tut</span>' + signPct(bt.hold_pct) + '</div></div>';
    const eq = bt.equity || [];
    if (eq.length > 1) {
        const W = 600, H = 90;
        const vals = eq.map(function (e) { return e[1]; }).concat([0]);
        const mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals);
        const span = (mx - mn) || 1;
        const t0 = eq[0][0], t1 = eq[eq.length - 1][0];
        const y = function (v) { return (H - 4 - (v - mn) / span * (H - 8)).toFixed(1); };
        const pts = eq.map(function (e) {
            return ((e[0] - t0) / ((t1 - t0) || 1) * W).toFixed(1) + ',' + y(e[1]);
        }).join(' ');
        const last = eq[eq.length - 1][1];
        html += '<svg class="bt-eq" viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none">' +
            '<line x1="0" x2="' + W + '" y1="' + y(0) + '" y2="' + y(0) + '" class="zero"/>' +
            '<polyline points="' + pts + '" class="' + (last >= 0 ? 'pos' : 'neg') + '"/></svg>';
        html += '<div class="muted" style="font-size:11px">Kümülatif net % (işlem başına, kaldıraçsız)</div>';
    }
    const rs = bt.reasons || {};
    const rk = Object.keys(rs);
    if (rk.length) {
        html += '<div class="train-note">Kapanış nedenleri: ' + rk.map(function (k) {
            return escHtml(k) + ' ' + escHtml(rs[k]);
        }).join(' · ') + '</div>';
    }
    box.innerHTML = html;
}

async function runBacktest(arg, btn) {
    const body = {};
    ['days', 'range_pct', 'levels', 'stop_pct', 'cooldown_min', 'max_hold_h', 'fee_rate', 'max_positions',
        'trend_pause_er'].forEach(function (k) {
        const el = document.getElementById('bt_' + k);
        if (el && el.value !== '') body[k] = Number(el.value);
    });
    if (btn) setButtonState(btn, true);
    try {
        await postCSRF('/api/backtest', body);
        showToast('Backtest başlatılıyor — birkaç saniye sürer', 'success');
    } catch (e) {
        showToast('Hata: ' + e.message, 'error');
    } finally {
        if (btn) setTimeout(function () { setButtonState(btn, false); }, 1500);
    }
}

function escAttrSafe(v) {
    return escHtml(v).replace(/\n/g, '&#10;');
}

async function trainNow(arg, btn) {
    if (btn) setButtonState(btn, true);
    try {
        await postCSRF('/api/train');
        showToast('Eğitim başlatılıyor — birkaç saniye içinde başlar', 'success');
    } catch (e) {
        showToast('Hata: ' + e.message, 'error');
    } finally {
        if (btn) setTimeout(function () { setButtonState(btn, false); }, 1500);
    }
}

// Bakiyenin kati: 1 -> "1", 1.5 -> "1,5"
function katYazi(c) {
    const n = Number(c);
    return n > 0 ? String(Math.round(n * 100) / 100).replace('.', ',') : '2,5';
}

function fmt(n, decimals) {
    if (n === null || n === undefined || isNaN(n)) return '-';
    return Number(n).toLocaleString('tr-TR', {
        minimumFractionDigits: decimals || 0,
        maximumFractionDigits: decimals || 0
    });
}

function showToast(message, type) {
    type = type || 'info';
    const toast = document.createElement('div');
    toast.className = 'toast toast-' + type;
    toast.textContent = message;
    document.body.appendChild(toast);
    setTimeout(function () { toast.classList.add('show'); }, 10);
    setTimeout(function () {
        toast.classList.remove('show');
        setTimeout(function () { toast.remove(); }, 300);
    }, Math.max(2500, String(message).length * 70));      // uzun mesaj okunabilsin
}

function setButtonState(btn, loading) {
    if (loading) {
        btn.disabled = true;
        btn.dataset.originalText = btn.textContent;
        btn.textContent = '...';
    } else {
        btn.disabled = false;
        if (btn.dataset.originalText) {
            btn.textContent = btn.dataset.originalText;
        }
    }
}

async function update() {
    try {
        const res = await fetch('/api/status', {
            credentials: 'same-origin',
            headers: { 'Accept': 'application/json' },
            cache: 'no-store'
        });

        if (res.status === 401) {
            // Oturum bitti - giris sayfasina don
            window.location.href = '/login.php?next=' + encodeURIComponent(location.pathname);
            return;
        }
        if (res.status === 429) {
            // Rate limit - hata sayma, sadece bir sonraki turda tekrar dene
            await new Promise(function (r) { setTimeout(r, 3000); });
            return;
        }
        if (!res.ok) throw new Error('HTTP ' + res.status);

        const d = await res.json();
        lastUpdate = Date.now();
        fetchFailures = 0;
        window.__lastState = d;

        // Baglanti durumu gostergesi
        const connDot = document.getElementById('connDot');
        const connText = document.getElementById('connText');
        if (connDot && connText) {
            connDot.classList.remove('off');
            connText.textContent = 'Bagli';
        }

        // Mod rozeti
        const modeEl = document.getElementById('mode');
        modeEl.textContent = d.mode || 'DEMO';
        let modeClass = 'badge mode';
        if (d.mode === 'LIVE') modeClass += ' mode-live';
        else if (d.mode === 'PAPER') modeClass += ' mode-paper';
        modeEl.className = modeClass;

        // Izleme (watch) modu rozeti
        const watchBadge = document.getElementById('watchBadge');
        if (watchBadge) {
            watchBadge.style.display = d.watch_mode ? 'inline-block' : 'none';
            watchBadge.style.background = '#d29922';
            watchBadge.style.color = '#1c2128';
        }

        // Durum rozeti
        const st = document.getElementById('status');
        let statusText = 'Durdu';
        if (d.running && d.paused) statusText = 'Duraklatildi';
        else if (d.running) statusText = 'Calisiyor';
        st.textContent = statusText;
        st.className = 'badge' + (d.running && !d.paused ? '' : ' stopped');
        // Bot birkac saniyede bir durum yazar. Yazmayi biraktiysa bot olmus ya da
        // baslatilamiyordur: 2026-12-25'te bot 29 saat durdu, panel "Calisiyor" gosterdi.
        const sessiz = botSessizSn(d);
        if (sessiz !== null) {
            st.textContent = 'Çalışmıyor';
            st.className = 'badge dead';
        }
        botDurduYaz(sessiz, d);

        // Fiyat (grafikte secilen coinin)
        const dcaSt = dcaOn(d) ? d.dca : null;
        renderCoinButtons(d);
        renderPriceCard(d);
        const gridBtn = document.getElementById('btnGrid');
        if (gridBtn) gridBtn.textContent = dcaSt ? 'Seviyeler' : 'Grid';
        const updDate = srvDate(d.updated_at);
        const updated = updDate ? ['', updDate.toLocaleTimeString('tr-TR')] : (d.updated_at || '').split('T');
        document.getElementById('priceTime').textContent =
            updated.length > 1 ? 'Guncellendi: ' + updated[1].slice(0, 8) : '-';

        // Bakiye
        document.getElementById('balance').textContent =
            '$' + fmt(d.balance, 2);
        document.getElementById('balanceSub').textContent =
            'Baslangic: $' + fmt(d.initial_balance, 2);

        // Kar
        const p = document.getElementById('profit');
        // DCA modunda: kapanan islemler + hesaptaki acik pozisyonlar
        const profit = dcaSt ? Number(dcaSt.pnl_total || 0) + Number(dcaSt.open_pnl || 0) : (d.profit || 0);
        p.textContent = (profit >= 0 ? '+$' : '-$') + fmt(Math.abs(profit), 2);
        p.className = 'value ' + (profit >= 0 ? 'profit' : 'loss');
        document.getElementById('profitPct').textContent = dcaSt
            ? 'Bugün kapanan ' + usdTxt(dcaSt.day_pnl) + ' · şu an açık ' + usdTxt(dcaSt.open_pnl)
            : (profit >= 0 ? '+' : '') + fmt(d.profit_pct || 0, 2) + '%';

        // Win rate
        const risk = d.risk || {};
        const wr = document.getElementById('winrate');
        const winRate = risk.win_rate || 0;
        wr.textContent = fmt(winRate, 1) + '%';
        wr.className = 'value ' + (winRate >= 50 ? 'profit' : 'loss');
        document.getElementById('tradesCount').textContent =
            (risk.daily_trades || 0) + ' bugun / ' + (risk.max_daily_trades || 0) + ' max';
        if (dcaSt) {
            const wp = dcaSt.closed_total ? dcaSt.won_total / dcaSt.closed_total * 100 : null;
            wr.textContent = wp === null ? '-' : fmt(wp, 0) + '%';
            wr.className = 'value ' + (wp === null ? 'muted' : (wp >= 50 ? 'profit' : 'loss'));
            document.getElementById('tradesCount').textContent = 'Bugün ' + (dcaSt.day_orders || 0) + ' emir, ' +
                (dcaSt.day_closed || 0) + ' işlem kapandı · toplam ' + (dcaSt.closed_total || 0);
        }

        // Sinyal
        const sig = document.getElementById('signal');
        const trendSt = trendOn(d) ? d.trend : null;
        if (dcaSt) {
            const ds = dcaSignal(d);
            sig.textContent = ds.text;
            sig.className = ds.cls;
            document.getElementById('signalReason').textContent = ds.why;
        } else if (trendSt) {
            // Trend modunda grid sinyali (AL/SAT) islem acmaz: trend durumunu goster
            let sv = 'BEKLE', sc = 'value muted', why = 'Kırılım bekleniyor';
            const tp = trendSt.position;
            if (tp) {
                const long = tp.side === 'long';
                sv = long ? 'LONG' : 'SHORT';
                sc = 'value ' + (long ? 'signal-buy' : 'signal-sell');
                const exs = trendExitPlan(trendSt, d.price, d.futures);
                why = exs
                    ? 'Kapanış: fiyat $' + fmtPrice(exs.stop) + (long ? ' seviyesine inerse' : ' seviyesine çıkarsa') +
                      ' (sonuç ' + usdTxt(exs.stopPnl) + ') · stop her ' +
                      (exs.step < 60 ? exs.step + ' dakikada' : 'saat başı') + ' ' + (long ? 'yükselir' : 'düşer') +
                      (exs.beTrigger && !exs.locked ? ' · $' + fmtPrice(exs.beTrigger) + ' olursa stop girişe çekilir' : '') +
                      (exs.beDone ? ' · stop girişin ' + (long ? 'üstünde' : 'altında') + ', zararla kapanmaz' : '') +
                      (exs.lockOn ? ' · kârın %' + Math.round(exs.lockPct * 100) + ' kadarı kilitli' : '') +
                      (exs.tpPrice ? ' · hedef $' + fmtPrice(exs.tpPrice) + ' (' + usdTxt(exs.tpPnl) + ')'
                          : ' · kâr hedefi yok')
                    : 'Trend pozisyonu açık · stop $' + fmtPrice(tp.stop) + ' (borsada)';
            } else if (trendSt.waiting_grid) {
                why = 'Grid\'den kalan pozisyon kapanınca trend modu başlayacak';
            } else if (trendSt.block_reason) {
                sv = 'DURDU';
                sc = 'value loss';
                why = String(trendSt.block_reason);
            } else if (trendSt.high && trendSt.low) {
                why = 'Kırılım bekleniyor · ' + (basketExtras(d).length ? String(d.symbol || '').split('/')[0] + ' ' : '') +
                    'saatlik mum $' + fmtPrice(trendSt.high) + ' üstünde kapanırsa LONG, $' +
                    fmtPrice(trendSt.low) + ' altında kapanırsa SHORT';
            }
            sig.textContent = sv;
            sig.className = sc;
            document.getElementById('signalReason').textContent = why;
        } else {
            const sigVal = d.signal ? d.signal.signal : '-';
            sig.textContent = sigVal;
            let sigClass = 'value muted';
            if (sigVal === 'BUY') sigClass = 'value signal-buy';
            else if (sigVal === 'SELL') sigClass = 'value signal-sell';
            sig.className = sigClass;
            document.getElementById('signalReason').textContent =
                (d.signal ? d.signal.reason : '-') +
                ' | RSI: ' + (d.signal ? d.signal.rsi : '-') +
                ' | Trend: ' + (d.signal ? d.signal.trend : '-');
        }

        // Pozisyon
        if (dcaSt) {
            const rows = openPositionRows(d);
            const longs = rows.filter(function (r) { return r.side === 'long'; }).length;
            const pos = document.getElementById('position');
            pos.textContent = rows.length ? [longs ? longs + ' LONG' : '', rows.length - longs
                ? (rows.length - longs) + ' SHORT' : ''].filter(Boolean).join(' · ') : 'Yok';
            pos.className = 'value ' + (!rows.length ? 'muted' : (longs === rows.length ? 'profit' : (longs ? '' : 'loss')));
            document.getElementById('positionDetail').textContent = rows.length
                ? 'Toplam $' + fmt(dcaSt.total_notional, 2) + ' / en fazla $' + fmt(dcaSt.cap_usd, 2) +
                  ' · ' + usdTxt(dcaSt.open_pnl)
                : 'Pozisyon yok';
        } else if (d.position) {
            const pos = document.getElementById('position');
            pos.textContent = String(d.position.side || '').toUpperCase();
            pos.className = 'value ' + (d.position.side === 'buy' ? 'profit' : 'loss');
            document.getElementById('positionDetail').textContent =
                fmt(d.position.amount, 6) + ' BTC @ $' + fmt(d.position.price, 2);
        } else {
            // Grid pozisyonlari: eski tek-pozisyon alani (position) bos olsa da
            // grid seviyelerinde acik pozisyon olabilir. Eskiden kutu "Yok"
            // yazarken hemen altinda SHORT listeleniyordu.
            const pos = document.getElementById('position');
            const glv = ((d.grid_engine && d.grid_engine.levels) || d.grid_levels || [])
                .filter(l => l && l.open);
            const tpos = trendSt && trendSt.position;
            if (tpos) {
                const long = tpos.side === 'long';
                const tpnl = Number(tpos.pnl_pct || 0);
                const base = String(d.symbol || '').split('/')[0];
                pos.textContent = long ? 'LONG' : 'SHORT';
                pos.className = 'value ' + (long ? 'profit' : 'loss');
                document.getElementById('positionDetail').textContent = 'Trend · ' + fmt(tpos.amount, 4) +
                    (base ? ' ' + base : '') + ' @ $' + fmtPrice(tpos.entry) + ' (' + (tpnl >= 0 ? '+' : '') +
                    tpnl.toFixed(2) + '%) · kapanış: fiyat ' + (long ? '≤' : '≥') + ' $' + fmtPrice(tpos.stop);
            } else if (glv.length) {
                const longs = glv.filter(l => isBuySide(l.side)).length;
                const shorts = glv.length - longs;
                const parts = [];
                if (longs) parts.push((longs > 1 ? longs + ' ' : '') + 'LONG');
                if (shorts) parts.push((shorts > 1 ? shorts + ' ' : '') + 'SHORT');
                pos.textContent = parts.join(' · ');
                pos.className = 'value ' + (shorts && !longs ? 'loss' : (longs && !shorts ? 'profit' : ''));
                document.getElementById('positionDetail').textContent = glv.map(function (l) {
                    const pnl = (l.pnl_pct !== null && l.pnl_pct !== undefined)
                        ? ' (' + (l.pnl_pct >= 0 ? '+' : '') + Number(l.pnl_pct).toFixed(2) + '%)' : '';
                    let txt = (isBuySide(l.side) ? 'Long' : 'Short') + ' @ $' + fmtPrice(l.entry_price) + pnl;
                    if (l.tp_price) {
                        txt += ' · hedef $' + fmtPrice(l.tp_price);
                        if (l.roi_stage) txt += ' (ROI ' + l.roi_stage + '. kademe)';
                        if (l.tp_on_exchange) txt += ' [borsada]';
                    }
                    if (l.stop_price) txt += ' · stop $' + fmtPrice(l.stop_price);
                    if (l.entry_mode === 'maker' || l.entry_mode === 'partial') txt += ' · maker giriş';
                    return txt;
                }).join('  |  ');
            } else {
                pos.textContent = 'Yok';
                pos.className = 'value muted';
                document.getElementById('positionDetail').textContent = 'Pozisyon yok';
            }
        }

        // Acik pozisyon listesi (futures) - kapatma butonu ile
        renderOpenPositions(openPositionRows(d));

        // Risk kutusu
        const lossLimit = risk.daily_loss_limit || 1;
        const lossPct = Math.min(100, ((risk.daily_loss || 0) / lossLimit) * 100);
        const tradePct = Math.min(100, ((risk.daily_trades || 0) / (risk.max_daily_trades || 1)) * 100);
        const consecLimit = risk.max_consecutive_losses || 3;
        const consecPct = Math.min(100, ((risk.consecutive_losses || 0) / consecLimit) * 100);

        document.getElementById('riskBox').innerHTML = (dcaSt ? [dcaRiskHtml(d)] : [
            // Trend modunda grid limitleri kullanilmiyor: soluk goster
            trendSt ? '<div style="opacity:.45">' : '<div>',
            '<div style="margin-bottom:10px">',
            '  <div style="display:flex;justify-content:space-between;font-size:12px">',
            '    <span>Gunluk Kayip</span>',
            '    <span>$' + fmt(risk.daily_loss, 2) + ' / $' + fmt(lossLimit, 2) + '</span>',
            '  </div>',
            '  <div class="progress ' + (lossPct > 70 ? 'danger' : (lossPct > 40 ? 'warn' : '')) + '">',
            '    <div style="width:' + lossPct + '%"></div>',
            '  </div>',
            '</div>',
            '<div style="margin-bottom:10px">',
            '  <div style="display:flex;justify-content:space-between;font-size:12px">',
            '    <span>Gunluk Islem</span>',
            '    <span>' + (risk.daily_trades || 0) + ' / ' + (risk.max_daily_trades || 0) + '</span>',
            '  </div>',
            '  <div class="progress"><div style="width:' + tradePct + '%"></div></div>',
            '</div>',
            '<div style="margin-bottom:10px">',
            '  <div style="display:flex;justify-content:space-between;font-size:12px">',
            '    <span>Ardisik Kayip</span>',
            '    <span>' + (risk.consecutive_losses || 0) + ' / ' + consecLimit + '</span>',
            '  </div>',
            '  <div class="progress ' + (consecPct >= 100 ? 'danger' : '') + '">',
            '    <div style="width:' + consecPct + '%"></div>',
            '  </div>',
            '</div>',
            '</div>',
            '<div class="muted" style="margin-top:8px">Durum: ' +
            (trendSt
                ? (trendSt.block_reason
                    ? '<span class="loss">Trend durdu: ' + escHtml(String(trendSt.block_reason)) + '</span>'
                    : '<span class="profit">İşlem yapabilir (trend modu)</span>') +
                  '<div style="font-size:11px;margin-top:4px">Üstteki soluk çubuklar eski grid moduna ait, trend ' +
                  'modunda kullanılmıyor. Trend kendi limitlerini kullanır: ' + trendLimitsText(trendSt) + '.</div>'
                : (risk.can_trade
                    ? '<span class="profit">Islem yapabilir</span>'
                    : '<span class="loss">Duraklatildi</span>')) +
            '</div>'
        ]).concat([
            (d.permission_error
                ? '<div class="loss" style="margin-top:8px">&#9888; Binance yetki hatasi (-2015): ' +
                  'bakiye okunuyor ama emir gonderilemiyor. Binance panelinde ' +
                  '<b>Enable Spot &amp; Margin Trading</b> acik olmali.</div>'
                : '')
        ]).join('');

        // Grid kutusu
        const g = d.grid || {};
        if (dcaSt) {
            document.getElementById('gridBox').innerHTML =
                '<div style="font-size:12px;line-height:1.9"><span class="warn">Grid kapalı</span>, DCA botu çalışıyor.<br>' +
                'Hedefler ve ek emirler: <b>🤖 DCA Botu</b> kartı ve grafikteki çizgiler.</div>';
        } else if (trendSt) {
            document.getElementById('gridBox').innerHTML =
                '<div style="font-size:12px;line-height:1.9">' +
                '<span class="warn">Grid kapalı</span> — trend modu çalışıyor.<br>' +
                'Giriş seviyeleri ve stop: <b>📈 Trend Modu</b> kartı ve grafikteki kesikli çizgiler.' +
                '</div>';
        } else {
            document.getElementById('gridBox').innerHTML = [
                '<div style="font-size:12px;line-height:1.9">',
                '  Alt: <b>$' + fmt(g.lower, 2) + '</b><br>',
                '  Ust: <b>$' + fmt(g.upper, 2) + '</b><br>',
                '  Seviye: <b>' + ((g.levels || []).length) + '</b><br>',
                '  Trend: <b>' + (d.signal ? d.signal.trend : '-') + '</b><br>',
                '  Volatilite: <b>' + (d.signal ? d.signal.volatility : '-') + '%</b>',
                '</div>'
            ].join('');
        }

        // Gecmisten ogrenme paneli
        try { renderTraining(d); } catch (e) { console.error(e); }
        try { renderScanner(d); } catch (e) { console.error(e); }
        try { renderSimLive(d); } catch (e) { console.error(e); }
        try { renderTrend(d); } catch (e) { console.error(e); }
        try { renderBacktest(d); } catch (e) { console.error(e); }

        // Ogrenme durumu
        const learnBox = document.getElementById('learningBox');
        if (learnBox) {
            const ad = d.adaptive || {};
            const ml = d.learning || {};
            const params = ad.parameters || {};
            // Trend modunda grid sinyal guveni islem kararina girmiyor
            const conf = (!trendSt && !dcaSt && d.signal) ? d.signal.confidence : null;

            let confHtml = '<div class="muted" style="font-size:12px;margin-bottom:6px">Sinyal Güveni</div>';
            if (conf !== undefined && conf !== null) {
                const cls = conf >= 65 ? '' : (conf >= 50 ? 'warn' : 'danger');
                confHtml += '<div class="conf-bar ' + cls + '"><div style="width:' + conf + '%"></div></div>';
                confHtml += '<div class="muted" style="font-size:11px;margin-bottom:10px">' + fmt(conf, 1) + '%</div>';
            } else {
                confHtml += '<div class="muted" style="font-size:11px;margin-bottom:10px">' +
                    (dcaSt ? 'DCA botunda kullanılmıyor (karar: trend yönü + RSI)'
                        : (trendSt ? 'Trend modunda kullanılmıyor (karar: kırılım + ATR stop)' : 'Öğreniliyor...')) + '</div>';
            }

            const lbRows = (ad.leaderboard || []).map(function (s) {
                const cls = s.current ? 'learn-badge active' : 'learn-badge dim';
                return '<div class="learn-row" style="margin-bottom:5px">' +
                    '<span>' + s.name + '</span>' +
                    '<span class="' + cls + '">WR ' + fmt(s.win_rate, 0) + '% | ' +
                    (s.profit >= 0 ? '+' : '') + '$' + fmt(s.profit, 2) + '</span>' +
                    '</div>';
            }).join('');

            learnBox.innerHTML = confHtml +
                '<div class="learn-row"><span>Aktif Strateji</span>' +
                '<span class="learn-badge active">' + (ad.current_strategy || '-') + '</span></div>' +
                '<div class="learn-row" style="margin-top:6px"><span>TP / SL</span><span>' +
                fmt(params.take_profit, 2) + '% / ' + fmt(params.stop_loss, 2) + '%</span></div>' +
                '<div class="learn-row"><span>Örnek Sayısı</span><span>' + (ml.samples || 0) + '</span></div>' +
                '<div class="learn-row"><span>ML Win Rate</span><span>' + fmt(ml.win_rate, 1) + '%</span></div>' +
                '<div style="margin-top:10px;font-size:11px;color:#8b949e">Strateji Sıralaması</div>' +
                lbRows;
        }

        // Performans metrikleri
        const mBox = document.getElementById('metricsBox');
        if (mBox) {
            const m = d.metrics || {};
            const pfRaw = (m.profit_factor === 'inf') ? 999 : parseFloat(m.profit_factor || 0);
            const pfCls = (pfRaw >= 1.5 ? 'profit' : (pfRaw < 1 ? 'loss' : 'warn'));
            const pfTxt = (m.profit_factor === 'inf') ? '∞' : fmt(pfRaw, 2);
            mBox.innerHTML =
                '<div class="learn-row"><span>Toplam İşlem</span><span>' + (m.total_trades || 0) + '</span></div>' +
                '<div class="learn-row"><span>Win Rate</span><span>' + fmt(m.win_rate, 1) + '%</span></div>' +
                '<div class="learn-row"><span>Sharpe</span><span class="' +
                    (m.sharpe >= 1 ? 'profit' : (m.sharpe < 0 ? 'loss' : 'warn')) + '">' + fmt(m.sharpe, 2) + '</span></div>' +
                '<div class="learn-row"><span>Sortino</span><span>' + fmt(m.sortino, 2) + '</span></div>' +
                '<div class="learn-row"><span>Calmar</span><span>' + fmt(m.calmar, 2) + '</span></div>' +
                '<div class="learn-row"><span>Max Drawdown</span><span class="loss">-' + fmt(m.max_drawdown, 2) + '%</span></div>' +
                '<div class="learn-row"><span>Profit Factor</span><span class="' + pfCls + '">' + pfTxt + '</span></div>' +
                '<div class="learn-row"><span>Expectancy</span><span class="' +
                    (m.expectancy >= 0 ? 'profit' : 'loss') + '">$' + fmt(m.expectancy, 3) + '</span></div>' +
                '<div class="learn-row"><span>Ort. Kazanç / Kayıp</span><span>$' +
                    fmt(m.avg_win, 2) + ' / -$' + fmt(m.avg_loss, 2) + '</span></div>';
        }

        // Order book & trailing
        const obBox = document.getElementById('obBox');
        if (obBox) {
            const ob = d.orderbook || {};
            const ge = d.grid_engine || {};
            const ws = d.websocket || {};
            let obHtml = '';
            if (ob.analyzed) {
                const sigCls = ob.signal === 'BUY' ? 'profit' : (ob.signal === 'SELL' ? 'loss' : 'warn');
                obHtml =
                    '<div class="learn-row"><span>OB Sinyal</span><span class="' + sigCls + '">' +
                    ob.signal + ' (' + fmt(ob.strength * 100, 0) + '%)</span></div>' +
                    '<div class="learn-row"><span>Imbalance</span><span>' + fmt(ob.imbalance, 3) + '</span></div>' +
                    '<div class="learn-row"><span>Alış / Satış Hacmi</span><span>' +
                    fmt(ob.bid_volume, 3) + ' / ' + fmt(ob.ask_volume, 3) + '</span></div>' +
                    '<div class="learn-row"><span>Spread</span><span>' + fmt(ob.spread_pct, 3) + '%</span></div>';
            } else {
                obHtml = '<div class="muted" style="font-size:12px">Order book analizi bekleniyor...</div>';
            }
            obHtml +=
                '<div class="learn-row" style="margin-top:6px"><span>Trailing Aktif</span><span>' +
                (ge.trailing_active || 0) + ' / ' + (ge.open_positions || 0) + '</div>' +
                '<div class="learn-row"><span>WebSocket</span><span>' +
                (ws.connected ? 'Bağlı' : (ws.mode || '-')) + '</span></div>';
            obBox.innerHTML = obHtml;
        }

        // Kelly & FIFO
        const kBox = document.getElementById('kellyBox');
        if (kBox) {
            const k = d.kelly || {};
            const f = d.fifo || {};
            kBox.innerHTML =
                '<div class="learn-row"><span>Kelly Çarpanı</span><span>' + fmt(k.fraction, 2) + 'x</span></div>' +
                '<div class="learn-row"><span>Son Emir Tutarı</span><span>$' + fmt(k.last_size, 2) + '</span></div>' +
                '<div class="learn-row"><span>Max Cap</span><span>%' + fmt(k.max_cap_pct * 100, 0) + '</span></div>' +
                '<div class="learn-row" style="margin-top:6px"><span>FIFO Lot</span><span>' + (f.lot_count || 0) + '</span></div>' +
                '<div class="learn-row"><span>Toplam BTC</span><span>' + fmt(f.total_btc, 6) + '</span></div>' +
                '<div class="learn-row"><span>Ort. Giriş</span><span>$' + fmt(f.avg_price, 2) + '</span></div>';
        }

        // Risk korumasi (drawdown / circuit breaker / slippage)
        const gBox = document.getElementById('guardBox');
        if (gBox) {
            const r = d.risk || {};
            const sl = d.slippage || {};
            const dd = parseFloat(r.current_drawdown || 0);
            const ddLimit = parseFloat(r.max_drawdown_limit || 15);
            const ddPct = ddLimit > 0 ? Math.min(100, dd / ddLimit * 100) : 0;
            const ddCls = ddPct >= 80 ? 'danger' : (ddPct >= 40 ? 'warn' : '');
            let guardHtml =
                '<div class="learn-row"><span>Max Drawdown</span><span class="' + ddCls + '">-' +
                fmt(dd, 2) + '% / ' + fmt(ddLimit, 1) + '%</span></div>' +
                '<div class="progress ' + ddCls + '"><div style="width:' + ddPct + '%"></div></div>' +
                '<div class="learn-row" style="margin-top:6px"><span>Equity Tepe</span><span>$' +
                fmt(r.equity_peak, 2) + '</span></div>' +
                '<div class="learn-row"><span>Circuit Breaker</span><span class="' +
                (r.circuit_open ? 'loss' : 'profit') + '">' +
                (r.circuit_open ? 'AÇIK' : 'Kapalı') + '</span></div>' +
                '<div class="learn-row"><span>Son Hatalar</span><span>' + (r.recent_errors || 0) + '</span></div>' +
                '<div class="learn-row" style="margin-top:6px"><span>Spread</span><span>' +
                fmt(sl.last_spread_pct, 3) + '% / ' + fmt(sl.max_spread_pct, 2) + '%</span></div>' +
                '<div class="learn-row"><span>Engellenen Emir</span><span>' + (sl.blocked_count || 0) + '</span></div>';
            if (r.drawdown_paused && !dcaSt) {
                guardHtml += '<div class="loss" style="margin-top:8px;font-size:12px">⛔ Drawdown duraklatması aktif</div>';
            }
            if (r.circuit_open) {
                guardHtml += '<div class="loss" style="margin-top:8px;font-size:12px">🔌 ' +
                    (r.circuit_reason || 'Circuit açık') + '</div>';
            }
            gBox.innerHTML = guardHtml;
        }

        // --- Veri katmani (SQLite) ---
        // Binance = para defteri (sadece okunur)
        // SQLite = bot karar gecmisi + ic durum (kalici)
        const dbBox = document.getElementById('dbBox');
        if (dbBox) {
            const db = d.db_stats || {};
            const evts = d.db_events || [];
            let dbHtml =
                '<div class="learn-row"><span>Toplam Kayıt</span><span>' +
                (db.trades || 0) + '</span></div>' +
                '<div class="learn-row"><span>Borsa Kaydı</span><span>' +
                (db.exchange_trades || 0) + '</span></div>' +
                '<div class="learn-row"><span>Açık Pozisyon</span><span>' +
                (db.open_positions || 0) + '</span></div>' +
                '<div class="learn-row"><span>Toplam Kâr</span><span>$' +
                fmt(db.total_profit, 2) + '</span></div>' +
                '<div class="learn-row"><span>Bot Olayı</span><span>' +
                (db.events || 0) + '</span></div>';

            if (evts.length) {
                dbHtml += '<div style="margin-top:8px;font-size:12px" class="muted">' +
                    'Son kararlar:</div>';
                for (let i = 0; i < Math.min(evts.length, 6); i++) {
                    const e = evts[i];
                    const cat = e.category || 'info';
                    const cls = cat === 'open' ? 'profit'
                        : (cat === 'close' ? 'muted'
                        : (cat === 'block' ? 'warn' : 'muted'));
                    dbHtml += '<div class="learn-row" style="font-size:12px">' +
                        '<span class="' + cls + '">' + srvClock(e.time) + '</span>' +
                        '<span style="max-width:60%;text-align:right">' +
                        (e.message || '') + '</span></div>';
                }
            }
            dbBox.innerHTML = dbHtml;
        }

        // Teknik gostergeler
        const iBox = document.getElementById('indBox');
        if (iBox) {
            const ind = d.indicators || {};
            const bb = ind.bollinger || {};
            const mac = ind.macd || {};
            const mtf = d.mtf || {};
            let indHtml =
                '<div class="learn-row"><span>ATR (14)</span><span>$' + fmt(ind.atr, 2) +
                ' (' + fmt(ind.atr_pct, 2) + '%)</span></div>' +
                '<div class="learn-row"><span>MACD</span><span>' + fmt(mac.macd, 2) +
                ' | Sinyal: ' + fmt(mac.signal, 2) + '</span></div>' +
                '<div class="learn-row"><span>MACD Çapraz</span><span>' + (mac.cross || 'none') + '</span></div>' +
                '<div class="learn-row"><span>Bollinger Üst/Alt</span><span>$' + fmt(bb.upper, 0) +
                ' / $' + fmt(bb.lower, 0) + '</span></div>' +
                '<div class="learn-row"><span>BB %B</span><span>' + fmt(bb.percent_b, 2) + '</span></div>' +
                '<div class="learn-row"><span>BB Bant Genişliği</span><span>' + fmt(bb.bandwidth, 2) + '%</span></div>' +
                '<div class="learn-row"><span>VWAP</span><span>$' + fmt(ind.vwap, 2) + ' (' +
                fmt(ind.vwap_diff_pct, 2) + '%)</span></div>';
            if (mtf.enabled) {
                indHtml +=
                    '<div class="learn-row" style="margin-top:6px"><span>MTF Consensus</span><span class="' +
                    (mtf.consensus === 'BUY' ? 'profit' : (mtf.consensus === 'SELL' ? 'loss' : 'warn')) +
                    '">' + (mtf.consensus || 'NEUTRAL') + ' (' + fmt(mtf.confidence, 0) + '%)</span></div>' +
                    '<div class="learn-row"><span>TF Oyu</span><span>AL ' + (mtf.votes_buy || 0) +
                    ' / SAT ' + (mtf.votes_sell || 0) + '</span></div>';
            }
            if (ind.signals && ind.signals.length) {
                indHtml += '<div style="font-size:11px;color:#8b949e">Sinyaller</div>' +
                    ind.signals.map(function (s) {
                        return '<div style="font-size:11px">• ' + s + '</div>';
                    }).join('');
            }
            iBox.innerHTML = indHtml;
        }

        // Futures & Funding
        const fBox = document.getElementById('futBox');
        const fu = d.futures || {};
        if (fBox) {
            if (!fu.enabled) {
                fBox.innerHTML = '<div class="muted" style="font-size:12px">' +
                    'Futures modu kapali. Aşağıdan açabilir, kaldıraç ve margin ' +
                    'modunu ayarlayabilirsiniz.</div>';
            } else {
                const liq = fu.liquidation || {};
                const fund = fu.funding || {};
                const oi = fu.open_interest || {};
                // balance eskiden nesneydi, artik duz sayi: ikisi de olur
                const bal = (fu.balance && typeof fu.balance === 'object') ? fu.balance
                    : { equity: fu.equity || fu.balance };
                const liqCls = liq.is_dangerous ? 'loss' : 'profit';
                const bias = fu.funding_bias || 0;
                const biasTxt = bias > 0.15 ? 'Long bias'
                    : (bias < -0.15 ? 'Short bias' : 'Notr');
                const biasCls = bias > 0.15 ? 'loss' : (bias < -0.15 ? 'profit' : '');
                lastFuturesBalance = bal;
                const trd = d.trend || {};
                const levTxt = dcaSt
                    ? 'en fazla bakiye × ' + katYazi(dcaSt.cap) +
                        (dcaSt.leverage ? ' <span class="muted">(Binance ' + Number(dcaSt.leverage) + 'x)</span>' : '')
                    : ((trd.enabled && trd.exposure)
                        ? 'bakiye × ' + Number(trd.exposure) + ' <span class="muted">(Binance ' + fmt(fu.leverage, 0) + 'x)</span>'
                        : fmt(fu.leverage, 0) + 'x');
                fBox.innerHTML =
                    '<div class="learn-row"><span>Kaldıraç</span><span>' + levTxt + '</span></div>' +
                    '<div class="learn-row"><span>Margin</span><span>' + (fu.margin_mode || '-') + '</span></div>' +
                    '<div class="learn-row"><span>Equity</span><span>$' + fmt(bal.equity, 2) + '</span></div>' +
                    '<div class="learn-row"><span>Açık Pozisyon</span><span>' +
                    openPositionRows(d).length + '</span></div>' +
                    '<div class="learn-row" style="margin-top:6px"><span>Funding Rate</span><span class="' +
                    (fund.current_pct > 0 ? 'loss' : (fund.current_pct < 0 ? 'profit' : '')) + '">' +
                    fmt(fund.current_pct, 4) + '%</span></div>' +
                    '<div class="learn-row"><span>Funding Yön</span><span>' + (fund.direction || '-') + '</span></div>' +
                    '<div class="learn-row"><span>Sinyal Bias</span><span class="' + biasCls + '">' +
                    biasTxt + ' (' + fmt(bias, 2) + ')</span></div>' +
                    '<div class="learn-row"><span>Open Interest</span><span>' + fmt(oi.open_interest, 2) +
                    ' (' + (oi.trend || '-') + ')</span></div>' +
                    '<div class="learn-row"><span>Liq. Mesafe</span><span class="' + liqCls + '">' +
                    fmt(liq.distance_pct, 2) + '%</span></div>';
                if (fund.interpretation) {
                    fBox.innerHTML += '<div style="margin-top:8px;font-size:11px;color:#8b949e">' +
                        fund.interpretation + '</div>';
                }
                if (oi.interpretation) {
                    fBox.innerHTML += '<div style="font-size:11px;color:#8b949e">' + oi.interpretation + '</div>';
                }
                if (liq.is_dangerous) {
                    fBox.innerHTML += '<div style="margin-top:6px;font-size:11px;color:#f85149">' +
                        '⚠ Liquidation fiyatına yakın! Pozisyon kapatılabilir.</div>';
                } else if (liq.covered_by_stop && liq.liquidation_price) {
                    fBox.innerHTML += '<div style="margin-top:6px;font-size:11px;color:#8b949e">' +
                        'Likidasyon $' + fmtPrice(liq.liquidation_price) + ' · borsadaki stop $' +
                        fmtPrice(liq.covered_by_stop) + ' ondan önce tetiklenir</div>';
                }
            }
        }

        // Futures kontrollerini senkronla (kullanici degistirmedigi surece)
        syncFuturesControls(fu, d.trend);

        // Risk ayarlarini senkronla (kullanici degistirmedigi surece)
        syncRiskControls(d.risk_config);

        // Grid hiz bilgi paneli (adim / bekleme mesafesi / komisyon durumu)
        updateGridInfo(d);

        // LLM piyasa analizi
        const lBox = document.getElementById('llmBox');
        if (lBox) {
            const lm = d.llm || {};
            if (!lm.enabled) {
                lBox.innerHTML = '<div class="muted" style="font-size:12px">' +
                    'LLM analizi kapali. .env dosyasinda LLM_ENABLED=true ve ' +
                    'LLM_API_KEY ayarla.</div>';
            } else {
                const an = lm.analysis || {};
                let lHtml =
                    '<div class="learn-row"><span>Sağlayıcı</span><span>' + (lm.provider || '-') +
                    ' / ' + (lm.model || '-') + '</span></div>' +
                    '<div class="learn-row"><span>Durum</span><span>' +
                    (an.signal ? an.signal : 'Bekliyor') + '</span></div>';
                if (an.signal) {
                    const sCls = an.signal === 'BUY' ? 'profit' : (an.signal === 'SELL' ? 'loss' : 'warn');
                    lHtml +=
                        '<div class="learn-row"><span>Güven</span><span class="' + sCls + '">' +
                        fmt(an.confidence, 0) + '%</span></div>' +
                        '<div style="margin-top:8px;font-size:12px">' +
                        (an.reasoning || '') + '</div>';
                    if (an.risks && an.risks.length) {
                        lHtml += '<div style="margin-top:8px;font-size:11px;color:#8b949e">Riskler</div>' +
                            an.risks.map(function (r) {
                                return '<div style="font-size:11px">⚠ ' + r + '</div>';
                            }).join('');
                    }
                    if (an.suggested_order_usdt) {
                        lHtml += '<div class="learn-row" style="margin-top:6px"><span>Önerilen Emir</span><span>$' +
                            fmt(an.suggested_order_usdt, 0) + '</span></div>';
                    }
                }
                lBox.innerHTML = lHtml;
            }
        }

        // Islem gecmisi
        const tb = document.getElementById('tradesBody');
        if (d.trades && d.trades.length) {
            const stillOpen = openTradeMatcher((d.positions || []).filter(function (x) { return x.mode !== 'dca'; }));
            tb.innerHTML = d.trades.map(function (t) {
                const p = t.profit || 0;
                const cls = p >= 0 ? 'profit' : 'loss';
                // Borsada gercekte yapilan islem: short kapanisi = ALIS
                const execBuy = isCloseTrade(t) ? !isBuySide(t.side) : isBuySide(t.side);
                const sideCls = execBuy ? 'profit' : 'loss';
                // Sonuc rozeti: acik pozisyon mu, kapali mi?
                const isDca = /^DCA_/.test(t.reason || '');
                const isEntry = (isDca || /GRID_L|WATCH_L|OPEN/.test(t.reason || '')) && !t.closed;
                const isOpen = isEntry && (isDca ? dcaTradeOpen(d, t) : stillOpen(t));
                const result = t.closed === true
                    ? '<span class="' + cls + '">KAPANDI</span>'
                    : (isOpen
                        ? '<span class="warn" style="font-weight:600">● AÇIK</span>'
                        : (isEntry ? '<span class="muted">giriş</span>' : '<span class="muted">-</span>'));
                // Miktar ve tutar sutunu
                const amount = t.amount !== undefined && t.amount !== null
                    ? '<td class="muted">' + Number(Number(t.amount).toFixed(6)) + '</td>' : '';
                return '<tr>' +
                    '<td class="muted">' + tradeTime(t) + '</td>' +
                    '<td class="' + sideCls + '" title="' + escapeAttr(tradeKind(t)) + '">' +
                        (execBuy ? '▲ AL' : '▼ SAT') +
                        '<div class="muted" style="font-size:10px">' +
                        escHtml((t.symbol ? String(t.symbol).split('/')[0] + ' · ' : '') + tradeKind(t)) + '</div></td>' +
                    '<td>$' + fmtPrice(t.price) + '</td>' +
                    amount +
                    '<td>' + result + '</td>' +
                    '<td class="muted" style="font-size:11px">' + escHtml(reasonText(t.reason)) + '</td>' +
                    (isDca && isEntry ? '<td class="muted">-</td>'
                        : '<td class="' + cls + '">' + usdTxt(p) + '</td>') +
                    '</tr>';
            }).join('');
        } else {
            tb.innerHTML = '<tr><td colspan="7" class="muted">Henuz islem yok</td></tr>';
        }

        // Loglar
        const lb = document.getElementById('logBox');
        if (d.logs && d.logs.length) {
            lb.innerHTML = d.logs.map(function (l) {
                const lvl = l.level === 'ERROR' ? 'log-ERROR'
                    : l.level === 'WARNING' ? 'log-WARNING'
                    : 'log-info';
                return '<div class="log-item ' + lvl + '">' +
                    '<span class="log-time">' + srvClock(l.time) + '</span>' +
                    '<span>' + (l.message || '') + '</span>' +
                    '</div>';
            }).join('');
        }

        // Grafik
        updateChart(d);

    } catch (e) {
        fetchFailures++;
        // Ilk hatada sessiz kal, sonrasinda uyari goster
        if (fetchFailures === 3) {
            showToast('Sunucu baglantisi sorunu - yeniden deneniyor', 'error');
        }
        // 429 = rate limit. Bu bir hata degil, sunucu cok istek aldigini
        // soyluyor. Agresif backoff yapmak yerine sadece birak ve
        // bir sonraki turda tekrar dene.
        const st = document.getElementById('status');
        if (st && fetchFailures > 5) {
            st.textContent = 'Baglanti hatasi';
            st.className = 'badge stopped';
        }
        const connDot = document.getElementById('connDot');
        const connText = document.getElementById('connText');
        if (connDot && connText) {
            connDot.classList.add('off');
            connText.textContent = 'Baglanti yok';
        }
        console.error(e);
    }
}

/**
 * CSRF token ile POST istegi yapar.
 */
async function postCSRF(url, body) {
    // Sunucu her basarili POST sonrasi token'i yeniler (rotation).
    // Bu yuzden her POST oncesi taze token alinir; 403 gelirse bir kez
    // daha yeni token ile denenir.
    await initCsrf();
    let res = await sendPost(url, body);
    if (res.status === 403) {
        await initCsrf();
        res = await sendPost(url, body);
    }
    let data = {};
    try { data = await res.json(); } catch (e) { /* JSON olmayabilir */ }
    if (res.status === 403) {
        throw new Error(data.error || 'Guvenlik dogrulama basarisiz - sayfayi yenileyin');
    }
    if (res.status === 401) {
        throw new Error('Oturum sona erdi - tekrar giris yapin');
    }
    if (!res.ok) {
        throw new Error(data.error || ('HTTP ' + res.status));
    }
    return data;
}

function sendPost(url, body) {
    const headers = { 'Content-Type': 'application/json' };
    if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
    return fetch(url, {
        method: 'POST',
        headers: headers,
        credentials: 'same-origin',
        body: body ? JSON.stringify(body) : undefined
    });
}

function escapeAttr(v) {
    return String(v).replace(/[&"'<>]/g, function (c) {
        return { '&': '&amp;', '"': '&quot;', "'": '&#39;', '<': '&lt;', '>': '&gt;' }[c];
    });
}

/**
 * CSP (script-src 'self' + nonce) satir ici onclick'leri engeller; bu
 * yuzden tum butonlar data-action ile tek bir dinleyiciden calisir.
 */
const ACTIONS = {
    control: function (arg, el) { return control(arg, el); },
    emergency: function () { return emergency(); },
    closeAllPositions: function () { return closeAllPositions(); },
    closePosition: function (arg) { return closePosition(arg); },
    toggleGridLevels: function () { return toggleGridLevels(); },
    togglePoints: function (arg) { return togglePoints(arg); },
    resetChart: function () { return resetChart(); },
    closeTradeDetail: function () { return closeTradeDetail(); },
    setTimeframe: function (arg) { return setTimeframe(arg); },
    setChartCoin: function (arg) { return setChartCoin(arg); },
    fitChart: function () { return fitChart(); },
    toggleVolume: function () { return toggleVolume(); },
    trainNow: function (arg, el) { return trainNow(arg, el); },
    runBacktest: function (arg, el) { return runBacktest(arg, el); }
};

document.addEventListener('click', function (ev) {
    const el = ev.target && ev.target.closest ? ev.target.closest('[data-action]') : null;
    if (!el) return;
    const fn = ACTIONS[el.getAttribute('data-action')];
    if (!fn) return;
    ev.preventDefault();
    fn(el.getAttribute('data-arg'), el);
});

/**
 * Acik futures pozisyonlarini listele ve kapatma butonu ekle.
 * Her pozisyon icin ayri kapatma butonu + tumunu kapat butonu.
 */
function openPositionRows(d) {
    if (dcaOn(d)) {
        return dcaDeals(d).map(function (c) {
            return { symbol: c.symbol, side: c.deal.side, amount: c.deal.qty, entry: c.deal.entry, pnl: c.deal.pnl,
                note: c.deal.orders + '/' + c.deal.max_orders + ' emir' };
        }).concat(dcaOldPositions(d).map(function (o) {
            return { symbol: o.symbol, side: o.side, amount: o.amount, entry: o.entry, note: 'eski kural' };
        }));
    }
    const fu = d.futures || {};
    return (fu.positions || []).map(function (p) {
        return { symbol: fu.symbol || '', side: p.side || 'long', amount: p.contracts || p.amount,
            entry: p.entry_price || p.entryPrice, liq: p.liquidation_price };
    });
}

function renderOpenPositions(positions) {
    const listEl = document.getElementById('openPositionsList');
    const itemsEl = document.getElementById('openPositionsItems');
    if (!listEl || !itemsEl) return;

    if (!positions.length) {
        listEl.style.display = 'none';
        itemsEl.innerHTML = '';
        return;
    }

    listEl.style.display = 'block';
    itemsEl.innerHTML = '';
    positions.forEach(function (p) {
        const side = p.side;
        const amt = Math.abs(parseFloat(p.amount || 0));
        const entry = parseFloat(p.entry || 0);
        const liq = parseFloat(p.liq || 0);
        const fullSym = p.symbol;
        const sym = fullSym.split(':')[0] || 'COIN';
        const div = document.createElement('div');
        div.style.cssText = 'background:rgba(255,255,255,0.04);padding:6px 8px;margin-bottom:4px;border-radius:4px;font-size:11px;';
        div.innerHTML =
            '<div style="display:flex;justify-content:space-between;align-items:center;">' +
                '<span style="color:' + (side === 'short' ? '#f85149' : '#4dff9e') + '">' +
                    side.toUpperCase() + ' ' + Number(amt.toFixed(4)) + ' ' + sym +
                '</span>' +
                '<button data-action="closePosition" data-arg="' + escapeAttr(fullSym || sym) + '" ' +
                    'style="background:#f85149;color:#fff;border:none;border-radius:3px;padding:3px 8px;cursor:pointer;font-size:10px;">' +
                    'Kapat' +
                '</button>' +
            '</div>' +
            '<div style="color:#8b98a9;margin-top:2px;">' +
                'Giriş: $' + fmtPrice(entry) +
                (p.pnl !== undefined ? ' | ' + usdTxt(p.pnl) : '') + (p.note ? ' | ' + p.note : '') +
                (liq > 0 ? ' | Likidasyon: $' + fmtPrice(liq) : '') +
            '</div>';
        itemsEl.appendChild(div);
    });
}

/**
 * Tek bir pozisyonu kapat (sembol bazli).
 */
// Elle kapatma sorusunun sonu: DCA botu calisiyorsa ayni coinde yeniden islem acabilir
function reopenNote() {
    return dcaOn(window.__lastState)
        ? '\n\nBot çalışmaya devam eder: sonraki sinyalde yeniden işlem açabilir. ' +
          'İstemiyorsan önce Durdur\'a bas.' : '';
}

async function closePosition(symbol) {
    if (!confirm(symbol + ' pozisyonunu kapatmak istediğine emin misin?\n\n' +
                 'Piyasa fiyatından hemen kapatılır.' + reopenNote())) {
        return;
    }
    try {
        // KRITIK: Eskiden "ETH/USDT" + "/USDT:USDT" = "ETH/USDT/USDT:USDT"
        // gonderiliyordu -> sunucu bunu ETHUSDTUSDT sanip HICBIR pozisyonu
        // kapatmiyordu. Artik tam sembol oldugu gibi gonderilir.
        const full = symbol.indexOf('/') >= 0 ? symbol : symbol + '/USDT:USDT';
        const data = await postCSRF('/api/futures/close', {
            symbol: full,
            reason: 'manual_dashboard'
        });
        showToast(data.message || 'Kapatma komutu gonderildi', 'success');
        setTimeout(update, 2000);
    } catch (e) {
        showToast('Hata: ' + e.message, 'error');
        console.error(e);
    }
}

/**
 * Tum acik pozisyonlari kapat.
 */
async function closeAllPositions() {
    if (!confirm('TÜM açık pozisyonları kapatmak istediğine emin misin?\n\n' +
                 'Hepsi piyasa fiyatından hemen kapatılır, geri alınamaz.' + reopenNote())) {
        return;
    }
    try {
        const data = await postCSRF('/api/futures/close', {
            symbol: '',
            reason: 'manual_dashboard_all'
        });
        showToast(data.message || 'Tum pozisyonlar kapatiliyor', 'success');
        setTimeout(update, 2000);
    } catch (e) {
        showToast('Hata: ' + e.message, 'error');
        console.error(e);
    }
}

async function control(action, btn) {
    if (btn) setButtonState(btn, true);
    try {
        await postCSRF('/api/control/' + action);

        const messages = {
            'start': 'Bot baslatildi',
            // Duraklatma saatlik yeniden baslatmada unutulur, Durdur kalicidir (run_bot.py _set_stop_flag)
            'stop': 'Bot durduruldu. Başlat\'a basana kadar işlem açmaz.' + (dcaOn(window.__lastState)
                ? ' Kâr hedefleri borsada kalır, ama trend dönerse pozisyonu kapatmaz.' : ''),
            'pause': 'Bot duraklatıldı. En geç 1 saat içinde kendiliğinden devam eder; kalıcı durdurmak için Durdur.',
            'resume': 'Bot devam ediyor',
            'emergency': 'ACIL DURDURMA - Tum emirler iptal!'
        };

        showToast(messages[action] || action, action === 'emergency' ? 'error' : 'success');

        // Hemen guncelle
        setTimeout(update, 200);
    } catch (e) {
        showToast('Hata: ' + e.message, 'error');
        console.error(e);
    } finally {
        if (btn) setTimeout(function () { setButtonState(btn, false); }, 500);
    }
}

async function emergency() {
    if (!confirm('ACİL DURDURMA\n\nTüm pozisyonlar piyasa fiyatından kapatılacak, tüm emirler iptal edilecek ' +
                 've bot durdurulacak.\nDevam edilsin mi?')) {
        return;
    }
    const btn = document.querySelector('.btn-emergency');
    if (btn) setButtonState(btn, true);
    try {
        await postCSRF('/api/control/emergency');
        showToast('ACIL DURDURMA - Tum emirler iptal!', 'error');
        setTimeout(update, 200);
    } catch (e) {
        showToast('Hata: ' + e.message, 'error');
    } finally {
        if (btn) setTimeout(function () { setButtonState(btn, false); }, 500);
    }
}

/**
 * Sekme arka plandayken guncellemeyi durdurur (pil tasarrufu).
 */
function handleVisibility() {
    visibilityPaused = document.hidden;
    if (!visibilityPaused) {
        update();
    }
}

/**
 * Futures kontrollerini state ile senkronlar.
 * Kullanici degistirmedigi surece (dirty=false) formu guncellemez.
 */
function syncFuturesControls(fu, trend) {
    if (!fu) return;
    lastTrendState = trend || null;
    if (futuresDirty) return;

    const chk = document.getElementById('futEnabled');
    const lev = document.getElementById('futLeverage');
    const mar = document.getElementById('futMargin');
    const sym = document.getElementById('futSymbol');
    if (!chk) return;

    chk.checked = !!fu.enabled;
    // Sunucudaki gercek kaldiraci sakla (.env LEVERAGE degeri)
    const realLev = parseInt(fu.leverage, 10) || 0;
    if (realLev > 0) futRealLev = realLev;
    if (lev) {
        const newLev = String(fu.leverage || 1);
        // ONEMLI: Kaldirac degistiyse coin listesi yeniden hesaplanmali
        // (min margin = notional / kaldirac). Liste ilk yuklemede
        // state sync ONCESI cagrildigi icin yanlis kaldiracla
        // (varsayilan 1x) hesaplaniyordu.
        // futListLev: listenin SU AN hangi kaldirac ile yuklendigini
        // tutar. Gercek kaldirac ile listenin kaldiraci farkliysa
        // liste yeniden yuklenir. (onceki "changed" kontrolu ise
        // DOM degeri zaten esit oldugu icin tetiklenmiyordu.)
        // Trend modunda "Kaldirac" = pozisyon buyuklugu (bakiye x N);
        // Binance kaldiraci bot tarafindan gerektigi kadar ayarlanir.
        let shown = newLev;
        if (trend && trend.enabled && trend.exposure) {
            shown = String(Number(trend.exposure));
            if (!Array.prototype.some.call(lev.options, function (o) { return o.value === shown; })) {
                const o = document.createElement('option');
                o.value = shown;
                o.textContent = shown + 'x';
                lev.appendChild(o);
            }
        }
        lev.value = shown;
        if (futListLev === null || String(futListLev) !== newLev) {
            loadFuturesSymbols();
        }
    }
    if (mar) mar.value = fu.margin_mode || 'isolated';
    if (sym && fu.symbol && sym.options.length > 1) {
        sym.value = fu.symbol;
    }
}

/**
 * Islem yapilabilecek coin listesini Binance API'den ceker ve
 * dropdown'a doldurur. Her coin icin gereken minimum margin ve
 * bakiyeye gore uygunluk gosterilir.
 */
async function loadFuturesSymbols() {
    const sel = document.getElementById('futSymbol');
    if (!sel) return;

    // Kaldirac degistiginde gosterilcek min margin degisir
    // (min margin = notional / kaldirac). Kaldirac sadece BU
    // istege gecirilir - .env yazilmaz (POST yaris kosulu olusturuyordu).
    let url = '/api/futures/symbols';
    const levEl = document.getElementById('futLeverage');
    let reqLev = 0;
    // Kaldirac kaynagi:
    //  - kullanici formu degistirdiyse -> DOM secimi (yeni tercih)
    //  - degistirmediyse -> sunucudaki gercek kaldirac
    //  - henuz bilinmiyorsa -> DOM secimi
    if (!futuresDirty && futRealLev > 0) {
        reqLev = futRealLev;
    } else if (levEl) {
        const v = parseInt(levEl.value, 10);
        if (v > 0) reqLev = v;
    }
    if (reqLev > 0) url += '?leverage=' + reqLev;

    // Yaris durumu korumasi: eski istek yeni istekten sonra
    // donerse yanlis kaldiracla hesaplanmis liste DOM'a yazilir.
    const seq = ++futListSeq;

    try {
        const res = await fetch(url, { credentials: 'same-origin' });
        if (!res.ok) throw new Error('HTTP ' + res.status);
        const data = await res.json();
        if (seq !== futListSeq) return;   // daha yeni istek var, bu sonucu at
        let list = data.symbols || [];
        if (!list.length) return;

        // Listenin hangi kaldirac ile yuklendigini kaydet.
        // Sunucu query ile override ediyor -> data.leverage guvenilir.
        futListLev = parseInt(data.leverage, 10) || reqLev || 1;

        const bal = parseFloat(data.balance) || 0;
        // Kaldirac: sunucudan gelen deger (query ile override edildi)
        const lev = parseInt(data.leverage, 10) || 1;
        const prev = sel.value || data.current || '';

        // Bakiyeye uymayanlari ve bakiye bilinmiyorsa gizle.
        // 500+ coin'in hepsi gosterilirse dropdown kullanilamaz.
        const POPULAR = ['BTC', 'ETH', 'SOL', 'BNB', 'XRP', 'ADA', 'DOGE',
            'AVAX', 'LINK', 'DOT', 'LTC', 'TRX', 'NEAR', 'ATOM', 'APT',
            'ARB', 'OP', 'SUI', 'INJ', 'FIL', 'ICP', 'ETC', 'UNI', 'AAVE',
            'IMX', 'WIF', 'PEPE', 'SHIB', 'TIA', 'SEI'];
        let visible = list.filter(function (s) {
            if (s.active) return true;
            if (s.affordable === false) return false;
            return true;
        });
        // Populer olmayanlar cok fazlaysa sadece populerleri goster
        if (visible.length > 60) {
            const pop = visible.filter(function (s) {
                return POPULAR.indexOf(s.base) !== -1;
            });
            if (pop.length >= 10) visible = pop;
        }

        sel.innerHTML = '';
        visible.forEach(function (s) {
            const opt = document.createElement('option');
            opt.value = s.symbol;

            let label = s.base;
            if (s.price) label += ' @ $' + fmt(s.price, s.price < 1 ? 4 : 2);
            label += '  | min ' + fmt(s.min_margin, 2) + ' USDT';
            if (s.affordable === true) {
                label += '  [OK]';
            } else if (s.affordable === false) {
                label += '  [bakiye yetersiz]';
            }
            if (s.active) label += '  *aktif*';

            opt.textContent = label;
            sel.appendChild(opt);
        });

        if (prev) sel.value = prev;

        const msg = document.getElementById('futMsg');
        if (msg) {
            const aff = visible.filter(function (s) { return s.affordable === true; }).length;
            msg.textContent = bal > 0
                ? 'Bakiye: ' + fmt(bal, 2) + ' USDT · ' + lev + 'x kaldıraç · ' +
                  aff + '/' + visible.length + ' coin uygun'
                : visible.length + ' coin listelendi';
            if (dcaOn(window.__lastState)) {
                const nCoin = (((window.__lastState || {}).dca || {}).coins || []).length || 7;
                msg.textContent = 'DCA botu çalışırken bu coin ve kaldıraç seçimi kullanılmaz: ' + nCoin + ' coinde işlem yapar, ' +
                    'toplam pozisyon en fazla bakiyenin ' + katYazi((window.__lastState.dca || {}).cap) + ' katı olur.';
            }
            msg.style.color = '#8b98a9';
        }
    } catch (e) {
        if (sel && sel.options.length <= 1) {
            // Liste alinamadi: en azindan aktif coini goster ki Uygula coini bosaltmasin
            const st = window.__lastState || {};
            const cur = String((st.futures && st.futures.symbol) || st.symbol || '');
            sel.innerHTML = cur
                ? '<option value="' + escHtml(cur) + '">' + escHtml(cur.split('/')[0]) +
                  '  *aktif* (liste yüklenemedi)</option>'
                : '<option value="">Yuklenemedi</option>';
        }
        console.error('Sembol listesi alinamadi:', e);
    }
}

/**
 * Futures ayarlarini kaydeder (.env guncellenir, bot yeniden baslatilir).
 */
async function applyFuturesConfig(btn) {
    const chk = document.getElementById('futEnabled');
    const lev = document.getElementById('futLeverage');
    const mar = document.getElementById('futMargin');
    const sym = document.getElementById('futSymbol');
    const msg = document.getElementById('futMsg');
    if (!chk) return;

    const enabled = chk.checked;
    const exposure = parseFloat(lev ? lev.value : '1') || 1;
    const leverage = Math.max(1, Math.min(5, Math.round(exposure)));
    const margin = mar ? mar.value : 'isolated';
    const symbol = sym ? sym.value : '';

    if (exposure < 0.5 || exposure > 5) {
        showToast('Kaldıraç 0.5-5 aralığında olmalı', 'error');
        return;
    }

    const tr = lastTrendState || {};
    const equity = Number((lastFuturesBalance && lastFuturesBalance.equity) || 0);
    let riskTxt = '';
    if (dcaOn(window.__lastState)) {
        riskTxt = '• DCA botu çalışırken coin ve kaldıraç seçimi KULLANILMAZ\n' +
            '  (toplam pozisyon en fazla bakiyenin ' + katYazi((window.__lastState.dca || {}).cap) + ' katı olur)\n\n';
    } else if (tr.enabled) {
        riskTxt = '• Pozisyon: bakiye × ' + exposure +
            (equity > 0 ? ' ≈ $' + fmt(equity * exposure, 0) : '') + '\n' +
            '• Binance kaldıracı bot tarafından gerektiği kadar ayarlanır\n\n' +
            'Test (ETH, son 1 yıl, 21 $ başlangıç):\n' +
            '  1.2x → yıl sonu 28 $ (en dip 19 $)\n' +
            '  2x   → yıl sonu 29 $ (en dip 18 $)\n' +
            '  5x   → yıl sonu 14 $ (en dip 8 $)\n\n';
    }
    if (enabled && !confirm(
        'Futures ayarları uygulanacak\n\n' +
        '• Coin: ' + (symbol || 'BTC') + '\n' +
        '• Kaldıraç: ' + exposure + 'x\n' +
        '• Margin: ' + margin + '\n' + riskTxt +
        'Kaldıraçlı işlemler yüksek risklidir.\n' +
        'Devam edilsin mi?')) {
        return;
    }
    if (btn) setButtonState(btn, true);
    if (msg) msg.textContent = 'Kaydediliyor...';

    try {
        const data = await postCSRF('/api/futures/config', {
            enabled: enabled,
            leverage: leverage,
            exposure: exposure,
            margin_mode: margin,
            symbol: symbol
        });

        futuresDirty = false;
        if (msg) {
            var extra = '';
            if (data.auto_adjustments && data.auto_adjustments.length) {
                extra = ' (otomatik: ' + data.auto_adjustments.join(', ') + ')';
            }
            msg.textContent = (data.message || 'Ayarlar guncellendi.') + extra;
            msg.style.color = '#4dff9e';
        }
        showToast('Futures ayarlari guncellendi - bot yeniden baslatilacak', 'success');
        setTimeout(function () {
            update();
            // Kaldirac degisince min margin degisir -> listeyi tazele.
            // NOT: update() state'i cektiginde yeni kaldirac gorunur ve
            // syncFuturesControls listeyi otomatik yeniler (futListLev
            // eski degerle eslesmezse). Yine de dogrula.
            loadFuturesSymbols();
        }, 500);
    } catch (e) {
        if (msg) {
            msg.textContent = 'Hata: ' + e.message;
            msg.style.color = '#f85149';
        }
        showToast('Hata: ' + e.message, 'error');
        console.error(e);
    } finally {
        if (btn) setTimeout(function () { setButtonState(btn, false); }, 500);
    }
}

/**
 * Risk ayarlari formunu mevcut .env degerleriyle doldurur.
 * Kullanici degisiklik yapmadigi surece (dirty=false) guncellemez.
 */
function syncRiskControls(cfg) {
    if (!cfg) return;
    if (riskDirty) return;

    const setVal = function (id, v) {
        const el = document.getElementById(id);
        if (el && v !== undefined && v !== null) el.value = v;
    };
    const setChk = function (id, v) {
        const el = document.getElementById(id);
        if (el && v !== undefined && v !== null) el.checked = !!v;
    };

    setChk('riskWatchMode', cfg.WATCH_MODE);
    setVal('riskOrderAmount', cfg.ORDER_AMOUNT_USDT);
    setVal('riskMaxPosition', cfg.MAX_POSITION_BTC);
    setVal('riskDailyLoss', cfg.DAILY_LOSS_LIMIT_USDT);
    setVal('riskDailyTrades', cfg.MAX_DAILY_TRADES);
    setVal('riskGridPositions', cfg.MAX_GRID_POSITIONS);
    setVal('riskTakeProfit', cfg.TAKE_PROFIT_PERCENT);
    setVal('riskStopLoss', cfg.STOP_LOSS_PERCENT);
    setVal('riskDrawdown', cfg.MAX_DRAWDOWN_PERCENT);
    setVal('riskMinConfidence', cfg.MIN_CONFIDENCE);
    setVal('riskConsecLosses', cfg.MAX_CONSECUTIVE_LOSSES);
    setVal('riskMaxHold', cfg.MAX_HOLD_HOURS !== undefined ? cfg.MAX_HOLD_HOURS : 24);
    setVal('riskGridRange', cfg.GRID_PERCENT_RANGE);
    setVal('riskGridLevels', cfg.GRID_LEVELS);
    setVal('riskGridMinProfit', cfg.GRID_MIN_PROFIT_PCT);
}

/**
 * Grid hiz ayarlarini kaydeder (kacik dokunus icin).
 */
async function applyGridConfig(btn) {
    const msg = document.getElementById('gridMsg');
    const num = function (id) {
        const el = document.getElementById(id);
        if (!el) return undefined;
        const v = parseFloat(el.value);
        return isNaN(v) ? undefined : v;
    };

    const payload = {
        GRID_PERCENT_RANGE: num('riskGridRange'),
        GRID_LEVELS: num('riskGridLevels'),
        GRID_MIN_PROFIT_PCT: num('riskGridMinProfit')
    };
    Object.keys(payload).forEach(function (k) {
        if (payload[k] === undefined) delete payload[k];
    });
    if (Object.keys(payload).length === 0) {
        showToast('Guncellecek grid ayari yok', 'error');
        return;
    }

    if (btn) setButtonState(btn, true);
    if (msg) { msg.textContent = 'Kaydediliyor...'; msg.style.color = '#8b98a9'; }

    try {
        const data = await postCSRF('/api/risk/config', payload);
        if (msg) {
            msg.textContent = Object.keys(data.updated || {}).length + ' grid ayari guncellendi.';
            msg.style.color = '#4dff9e';
        }
        showToast('Grid ayarlari guncellendi - bot yeniden baslatilacak', 'success');
        setTimeout(update, 800);
    } catch (e) {
        if (msg) { msg.textContent = 'Hata: ' + e.message; msg.style.color = '#f85149'; }
        showToast('Hata: ' + e.message, 'error');
        console.error(e);
    } finally {
        if (btn) setTimeout(function () { setButtonState(btn, false); }, 500);
    }
}

/**
 * Grid bilgi panelini guncelle: adim, bekleme mesafesi, komisyon durumu.
 */
function updateGridInfo(d) {
    const box = document.getElementById('gridInfo');
    if (!box) return;
    const g = d.grid || {};
    const price = d.price || 0;
    const levels = g.levels || [];
    if (!levels.length || !price) { box.innerHTML = ''; return; }

    const stepPct = g.step_pct || 0;
    const fee = (d.risk_config && d.risk_config.EXCHANGE_FEE_RATE !== undefined)
        ? parseFloat(d.risk_config.EXCHANGE_FEE_RATE) : 0.001;
    const minProfit = (d.risk_config && d.risk_config.GRID_MIN_PROFIT_PCT !== undefined)
        ? parseFloat(d.risk_config.GRID_MIN_PROFIT_PCT) : 0.08;
    const required = fee * 2 * 100 + minProfit;

    // En yakin seviyeye mesafe
    let nearest = null;
    levels.forEach(function (lv) {
        const dist = Math.abs(lv - price) / price * 100;
        if (nearest === null || dist < nearest.dist) nearest = { price: lv, dist: dist };
    });

    const profitable = stepPct >= required;
    const color = profitable ? '#4dff9e' : '#f85149';

    box.innerHTML =
        '<div>Adım: <b style="color:' + color + '">%' + stepPct.toFixed(3) + '</b> ' +
        '(komisyon eşiği %' + required.toFixed(3) + ') ' +
        (profitable ? '✅ kârlı' : '❌ zararlı — işlem açılmaz') + '</div>' +
        '<div>En yakın seviye: <b>$' + (nearest ? nearest.price.toLocaleString('tr-TR') : '-') + '</b> ' +
        '(mesafe %' + (nearest ? nearest.dist.toFixed(3) : '0') + ')</div>' +
        '<div>Seviye sayısı: <b>' + (g.level_count || levels.length) + '</b> · ' +
        'Bekleme: fiyat <b>%' + (nearest ? nearest.dist.toFixed(2) : '0') + '</b> kadar hareket ederse emir gider</div>';
}

/**
 * Risk ayarlarini kaydeder (.env guncellenir, bot yeniden baslatilir).
 * Sadece sunucu tarafindaki whitelist'e izin verilen anahtarlar gonderilir.
 */
async function applyRiskConfig(btn) {
    const msg = document.getElementById('riskMsg');
    const watchChk = document.getElementById('riskWatchMode');

    const num = function (id) {
        const el = document.getElementById(id);
        if (!el) return undefined;
        const v = parseFloat(el.value);
        return isNaN(v) ? undefined : v;
    };

    const payload = {
        WATCH_MODE: watchChk ? watchChk.checked : undefined,
        ORDER_AMOUNT_USDT: num('riskOrderAmount'),
        MAX_POSITION_BTC: num('riskMaxPosition'),
        DAILY_LOSS_LIMIT_USDT: num('riskDailyLoss'),
        MAX_DAILY_TRADES: num('riskDailyTrades'),
        MAX_GRID_POSITIONS: num('riskGridPositions'),
        TAKE_PROFIT_PERCENT: num('riskTakeProfit'),
        STOP_LOSS_PERCENT: num('riskStopLoss'),
        MAX_DRAWDOWN_PERCENT: num('riskDrawdown'),
        MIN_CONFIDENCE: num('riskMinConfidence'),
        MAX_CONSECUTIVE_LOSSES: num('riskConsecLosses'),
        MAX_HOLD_HOURS: num('riskMaxHold')
    };

    // undefined degerleri temizle
    Object.keys(payload).forEach(function (k) {
        if (payload[k] === undefined) delete payload[k];
    });

    if (Object.keys(payload).length === 0) {
        showToast('Guncellecek ayar yok', 'error');
        return;
    }

    const goingLive = payload.WATCH_MODE === false;
    if (goingLive && !confirm(
        'CANLI ISLEM MODU ACILACAK\n\n' +
        '• Izleme modu kapatilacak, gercek emirler gonderilecek\n' +
        '• Bot yeniden baslatılacak\n\n' +
        'Onaylıyor musunuz?')) {
        return;
    }

    if (btn) setButtonState(btn, true);
    if (msg) { msg.textContent = 'Kaydediliyor...'; msg.style.color = '#8b98a9'; }

    try {
        const data = await postCSRF('/api/risk/config', payload);
        riskDirty = false;
        if (msg) {
            msg.textContent = data.updated
                ? Object.keys(data.updated).length + ' ayar guncellendi.'
                : 'Ayarlar guncellendi.';
            msg.style.color = '#4dff9e';
        }
        showToast('Risk ayarlari guncellendi - bot yeniden baslatilacak', 'success');
        setTimeout(update, 800);
    } catch (e) {
        if (msg) {
            msg.textContent = 'Hata: ' + e.message;
            msg.style.color = '#f85149';
        }
        showToast('Hata: ' + e.message, 'error');
        console.error(e);
    } finally {
        if (btn) setTimeout(function () { setButtonState(btn, false); }, 500);
    }
}

/**
 * Sayfa acilisinda baslat.
 */
document.addEventListener('DOMContentLoaded', function () {
    // ONEMLI: CSRF token once alinir, sonra sembol listesi yuklenir.
    // loadFuturesSymbols() POST istegi yapar ve CSRF token olmadan
    // 403 alir -> dropdown "Yuklenemedi" kalir.
    initCsrf().then(function () {
        loadFuturesSymbols();
    });
    initChart();
    update();

    // Akilli yenileme: hata durumunda yavaslar
    function scheduleUpdate() {
        clearTimeout(refreshTimer);
        // Normal aralik 5 sn (2 sn sunucu rate-limit'ine takiliyordu -> 429)
        const delay = fetchFailures > 0
            ? Math.min(60000, 5000 * Math.pow(2, fetchFailures))
            : 5000;
        refreshTimer = setTimeout(function () {
            if (!visibilityPaused) update();
            scheduleUpdate();
        }, delay);
    }
    scheduleUpdate();

    document.addEventListener('visibilitychange', handleVisibility);

    // --- Responsive: pencere boyutu degisince chart'i yeniden boyutlandir ---
    let resizeTimer;
    window.addEventListener('resize', function () {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(function () {
            if (priceChart) {
                priceChart.resize();
            }
        }, 150);
    });
    // Orientation change (mobil dondurme)
    window.addEventListener('orientationchange', function () {
        setTimeout(function () {
            if (priceChart) {
                priceChart.resize();
            }
        }, 300);
    });

    // --- Futures kontrolleri ---
    const futChk = document.getElementById('futEnabled');
    const futLev = document.getElementById('futLeverage');
    const futMar = document.getElementById('futMargin');
    const futSym = document.getElementById('futSymbol');
    const futApply = document.getElementById('futApply');

    [futChk, futLev, futMar, futSym].forEach(function (el) {
        if (!el) return;
        el.addEventListener('change', function () {
            futuresDirty = true;
            // Kaldirac degisince gereken minimum margin degisir ->
            // coin listesini tazele (min margin = notional / kaldirac)
            if (el === futLev) {
                loadFuturesSymbols();
            }
        });
    });

    if (futApply) {
        futApply.addEventListener('click', function () {
            applyFuturesConfig(futApply);
        });
    }

    // NOT: Coin listesi DOMContentLoaded'da initCsrf() sonrasi yuklenir
    // (CSRF token gerekiyor).

    // --- Risk ayarlari kontrolleri ---
    const riskIds = ['riskWatchMode', 'riskOrderAmount', 'riskMaxPosition',
                     'riskDailyLoss', 'riskDailyTrades', 'riskGridPositions',
                     'riskTakeProfit', 'riskStopLoss', 'riskDrawdown',
                     'riskMinConfidence', 'riskConsecLosses', 'riskMaxHold'];
    riskIds.forEach(function (id) {
        const el = document.getElementById(id);
        if (!el) return;
        el.addEventListener('change', function () { riskDirty = true; });
        el.addEventListener('input', function () { riskDirty = true; });
    });

    const riskApply = document.getElementById('riskApply');
    if (riskApply) {
        riskApply.addEventListener('click', function () {
            applyRiskConfig(riskApply);
        });
    }

    // --- Grid hiz ayarlari ---
    ['riskGridRange', 'riskGridLevels', 'riskGridMinProfit'].forEach(function (id) {
        const el = document.getElementById(id);
        if (!el) return;
        el.addEventListener('change', function () { riskDirty = true; });
        el.addEventListener('input', function () { riskDirty = true; });
    });

    const gridApply = document.getElementById('gridApply');
    if (gridApply) {
        gridApply.addEventListener('click', function () {
            applyGridConfig(gridApply);
        });
    }
});
