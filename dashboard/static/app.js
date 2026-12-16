/**
 * BTC Trading Bot - Dashboard istemci kodu
 */
let priceChart = null;
let lastUpdate = 0;
const chartData = {
    labels: [],
    datasets: [{
        label: 'BTC Fiyat (USDT)',
        data: [],
        borderColor: '#3fb950',
        backgroundColor: 'rgba(63, 185, 80, 0.1)',
        fill: true,
        tension: 0.3,
        pointRadius: 0
    }]
};

function initChart() {
    const ctx = document.getElementById('priceChart');
    if (!ctx || typeof Chart === 'undefined') return;

    priceChart = new Chart(ctx.getContext('2d'), {
        type: 'line',
        data: chartData,
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: { legend: { display: false } },
            scales: {
                x: {
                    ticks: { color: '#6e7681', maxTicksLimit: 10 },
                    grid: { color: '#21262d' }
                },
                y: {
                    ticks: { color: '#6e7681' },
                    grid: { color: '#21262d' }
                }
            }
        }
    });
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
    }, 2500);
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
        const res = await fetch('/api/status');
        const d = await res.json();
        lastUpdate = Date.now();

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

        // Fiyat
        document.getElementById('price').textContent =
            d.price ? '$' + fmt(d.price, 2) : '-';
        const updated = (d.updated_at || '').split('T');
        document.getElementById('priceTime').textContent =
            updated.length > 1 ? 'Guncellendi: ' + updated[1].slice(0, 8) : '-';

        // Bakiye
        document.getElementById('balance').textContent =
            '$' + fmt(d.balance, 2);
        document.getElementById('balanceSub').textContent =
            'Baslangic: $' + fmt(d.initial_balance, 2);

        // Kar
        const p = document.getElementById('profit');
        const profit = d.profit || 0;
        p.textContent = (profit >= 0 ? '+$' : '-$') + fmt(Math.abs(profit), 2);
        p.className = 'value ' + (profit >= 0 ? 'profit' : 'loss');
        document.getElementById('profitPct').textContent =
            (profit >= 0 ? '+' : '') + fmt(d.profit_pct || 0, 2) + '%';

        // Win rate
        const risk = d.risk || {};
        const wr = document.getElementById('winrate');
        const winRate = risk.win_rate || 0;
        wr.textContent = fmt(winRate, 1) + '%';
        wr.className = 'value ' + (winRate >= 50 ? 'profit' : 'loss');
        document.getElementById('tradesCount').textContent =
            (risk.daily_trades || 0) + ' bugun / ' + (risk.max_daily_trades || 0) + ' max';

        // Sinyal
        const sig = document.getElementById('signal');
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

        // Pozisyon
        if (d.position) {
            const pos = document.getElementById('position');
            pos.textContent = String(d.position.side || '').toUpperCase();
            pos.className = 'value ' + (d.position.side === 'buy' ? 'profit' : 'loss');
            document.getElementById('positionDetail').textContent =
                fmt(d.position.amount, 6) + ' BTC @ $' + fmt(d.position.price, 2);
        } else {
            const pos = document.getElementById('position');
            pos.textContent = 'Yok';
            pos.className = 'value muted';
            document.getElementById('positionDetail').textContent = 'Pozisyon yok';
        }

        // Risk kutusu
        const lossLimit = risk.daily_loss_limit || 1;
        const lossPct = Math.min(100, ((risk.daily_loss || 0) / lossLimit) * 100);
        const tradePct = Math.min(100, ((risk.daily_trades || 0) / (risk.max_daily_trades || 1)) * 100);
        const consecLimit = risk.max_consecutive_losses || 3;
        const consecPct = Math.min(100, ((risk.consecutive_losses || 0) / consecLimit) * 100);

        document.getElementById('riskBox').innerHTML = [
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
            '<div class="muted" style="margin-top:8px">Durum: ' +
            (risk.can_trade
                ? '<span class="profit">Islem yapabilir</span>'
                : '<span class="loss">Duraklatildi</span>') +
            '</div>'
        ].join('');

        // Grid kutusu
        const g = d.grid || {};
        document.getElementById('gridBox').innerHTML = [
            '<div style="font-size:12px;line-height:1.9">',
            '  Alt: <b>$' + fmt(g.lower, 2) + '</b><br>',
            '  Ust: <b>$' + fmt(g.upper, 2) + '</b><br>',
            '  Seviye: <b>' + ((g.levels || []).length) + '</b><br>',
            '  Trend: <b>' + (d.signal ? d.signal.trend : '-') + '</b><br>',
            '  Volatilite: <b>' + (d.signal ? d.signal.volatility : '-') + '%</b>',
            '</div>'
        ].join('');

        // Ogrenme durumu
        const learnBox = document.getElementById('learningBox');
        if (learnBox) {
            const ad = d.adaptive || {};
            const ml = d.learning || {};
            const params = ad.parameters || {};
            const conf = d.signal ? d.signal.confidence : null;

            let confHtml = '<div class="muted" style="font-size:12px;margin-bottom:6px">Sinyal Güveni</div>';
            if (conf !== undefined && conf !== null) {
                const cls = conf >= 65 ? '' : (conf >= 50 ? 'warn' : 'danger');
                confHtml += '<div class="conf-bar ' + cls + '"><div style="width:' + conf + '%"></div></div>';
                confHtml += '<div class="muted" style="font-size:11px;margin-bottom:10px">' + fmt(conf, 1) + '%</div>';
            } else {
                confHtml += '<div class="muted" style="font-size:11px;margin-bottom:10px">Öğreniliyor...</div>';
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
            if (r.drawdown_paused) {
                guardHtml += '<div class="loss" style="margin-top:8px;font-size:12px">⛔ Drawdown duraklatması aktif</div>';
            }
            if (r.circuit_open) {
                guardHtml += '<div class="loss" style="margin-top:8px;font-size:12px">🔌 ' +
                    (r.circuit_reason || 'Circuit açık') + '</div>';
            }
            gBox.innerHTML = guardHtml;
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
        if (fBox) {
            const fu = d.futures || {};
            if (!fu.enabled) {
                fBox.innerHTML = '<div class="muted" style="font-size:12px">' +
                    'Futures modu kapali. .env dosyasinda FUTURES_ENABLED=true yapip ' +
                    'LEVERAGE ayarlayabilirsin.</div>';
            } else {
                const liq = fu.liquidation || {};
                const fund = fu.funding || {};
                const oi = fu.open_interest || {};
                const liqCls = liq.is_dangerous ? 'loss' : 'profit';
                fBox.innerHTML =
                    '<div class="learn-row"><span>Sembol</span><span>' + (fu.symbol || '-') + '</span></div>' +
                    '<div class="learn-row"><span>Kaldıraç</span><span>' + fmt(fu.leverage, 0) +
                    'x / ' + fmt(fu.max_leverage, 0) + 'x</span></div>' +
                    '<div class="learn-row"><span>Margin</span><span>' + (fu.margin_mode || '-') + '</span></div>' +
                    '<div class="learn-row"><span>Equity</span><span>$' + fmt(fu.equity, 2) + '</span></div>' +
                    '<div class="learn-row"><span>Açık Pozisyon</span><span>' + (fu.open_positions || 0) + '</span></div>' +
                    '<div class="learn-row" style="margin-top:6px"><span>Funding Rate</span><span class="' +
                    (fund.current_pct > 0 ? 'loss' : (fund.current_pct < 0 ? 'profit' : '')) + '">' +
                    fmt(fund.current_pct, 4) + '%</span></div>' +
                    '<div class="learn-row"><span>Funding Yön</span><span>' + (fund.direction || '-') + '</span></div>' +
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
            }
        }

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
            tb.innerHTML = d.trades.map(function (t) {
                const cls = (t.profit || 0) >= 0 ? 'profit' : 'loss';
                const sideCls = t.side === 'buy' ? 'profit' : 'loss';
                const sign = (t.profit || 0) >= 0 ? '+' : '';
                return '<tr>' +
                    '<td class="muted">' + (t.time || '') + '</td>' +
                    '<td class="' + sideCls + '">' + String(t.side || '').toUpperCase() + '</td>' +
                    '<td>$' + fmt(t.price, 2) + '</td>' +
                    '<td class="muted">' + (t.reason || '') + '</td>' +
                    '<td class="' + cls + '">' + sign + '$' + fmt(t.profit, 2) + '</td>' +
                    '</tr>';
            }).join('');
        } else {
            tb.innerHTML = '<tr><td colspan="5" class="muted">Henuz islem yok</td></tr>';
        }

        // Loglar
        const lb = document.getElementById('logBox');
        if (d.logs && d.logs.length) {
            lb.innerHTML = d.logs.map(function (l) {
                const lvl = l.level === 'ERROR' ? 'log-ERROR'
                    : l.level === 'WARNING' ? 'log-WARNING'
                    : 'log-info';
                return '<div class="log-item ' + lvl + '">' +
                    '<span class="log-time">' + (l.time || '') + '</span>' +
                    '<span>' + (l.message || '') + '</span>' +
                    '</div>';
            }).join('');
        }

        // Grafik
        if (d.price_history && d.price_history.length && priceChart) {
            priceChart.data.labels = d.price_history.map(function (p) { return p.time; });
            priceChart.data.datasets[0].data = d.price_history.map(function (p) { return p.price; });
            priceChart.update('none');
        }

    } catch (e) {
        console.error(e);
    }
}

async function control(action, btn) {
    if (btn) setButtonState(btn, true);
    try {
        const res = await fetch('/api/control/' + action, { method: 'POST' });
        const data = await res.json();

        const messages = {
            'start': 'Bot baslatildi',
            'stop': 'Bot durduruldu',
            'pause': 'Bot duraklatildi',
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
    if (!confirm('ACIL DURDURMA\n\nTum acik emirler iptal edilecek ve bot durdurulacak.\nDevam edilsin mi?')) {
        return;
    }
    const btn = document.querySelector('.btn-emergency');
    if (btn) setButtonState(btn, true);
    try {
        await fetch('/api/control/emergency', { method: 'POST' });
        showToast('ACIL DURDURMA - Tum emirler iptal!', 'error');
        setTimeout(update, 200);
    } catch (e) {
        showToast('Hata: ' + e.message, 'error');
    } finally {
        if (btn) setTimeout(function () { setButtonState(btn, false); }, 500);
    }
}

document.addEventListener('DOMContentLoaded', function () {
    initChart();
    update();
    setInterval(update, 2000);
});
