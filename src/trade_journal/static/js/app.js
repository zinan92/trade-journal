(() => {
  const BIAS_OPTIONS = [
    '踏空犹豫', '不敢下注', '怕回撤', '低估反转幅度', '没等确认',
    'FOMO追高', '盯盘干扰', '止损太紧', '拿不住利润', '报复性交易', '完美执行',
  ];

  const KIND_META = {
    buy:     { text: '🟢 买入',   color: '#15803d', pos: 'belowBar', shape: 'arrowUp' },
    sell:    { text: '🔴 卖出',   color: '#b91c1c', pos: 'aboveBar', shape: 'arrowDown' },
    missed:  { text: '🟡 Should', color: '#d97706', pos: 'belowBar', shape: 'circle' },
    mistake: { text: '🟣 破纪律', color: '#7e22ce', pos: 'aboveBar', shape: 'square' },
  };

  // 上涨绿色空心阳线 + 下跌红色实心阴线
  const HOLLOW_CANDLE_OPTS = {
    upColor: '#ffffff',
    downColor: '#dc2626',
    borderVisible: true,
    borderUpColor: '#16a34a',
    borderDownColor: '#dc2626',
    wickUpColor: '#16a34a',
    wickDownColor: '#dc2626',
  };

  // 四条核心均线：EMA 20 / 50 / 100 / 200
  const EMA_LINES = [
    { period: 20,  color: '#ef4444', width: 1.2 }, // 红
    { period: 50,  color: '#d97706', width: 1.2 }, // 橙
    { period: 100, color: '#0891b2', width: 1.2 }, // 青
    { period: 200, color: '#2563eb', width: 1.4 }, // 蓝
  ];

  // 全图支持滚轮/双指缩放 + 拖动横轴与纵轴 + 双击坐标轴重置
  const FULL_CHART_INTERACTION = {
    handleScroll: {
      mouseWheel: true,
      pressedMouseMove: true,
      horzTouchDrag: true,
      vertTouchDrag: true,
    },
    handleScale: {
      axisPressedMouseMove: { time: true, price: true },
      axisDoubleClickReset: { time: true, price: true },
      mouseWheel: true,
      pinch: true,
    },
  };

  const S = {
    today: '',
    entries: [],
    rules: [],
    cache: [],
    quickSymbols: [],
    intervals: ['5m', '15m', '30m', '1h', '4h', '1d', '1wk'],
    stats: {},
    activeEntryId: null,
    symbol: 'NVDA',
    interval: '15m',
    pinKind: 'missed',
    chartMode: 'snapshot', // snapshot | single | none
    snapDays: 14,
    showEma: true,
    hideEmptyStruct: false,
    chartData: null,
    snapData: null,
    radarData: null,
    coachMessages: [],
    bannerDismissed: false,
    todayPlan: null,
    planStreak: { streak: 0, totalSigned: 0, totalReviewed: 0 },
    authEnabled: false,
    isAdmin: true,
    canEdit: true,
    aiModels: { fast: 'gemini-3.8-flash', pro: 'gemini-4-neon', proThinking: 'high' },
    morningInterval: '4h',
    morningEma: true,
    morningExt: false,
    morningSummary: null,
    morningChartsCache: {},
    morningLoaded: false,
    briefingMode: 'daily', // daily | review | weekly | backtest | playbook
    briefingVersion: 'machine', // machine | human
    briefingDate: null,
    latestTradingDate: '',
    briefingItems: [],
    briefingCurrent: null,
    reviewItems: [],
    reviewCurrent: null,
    reviewAssetFilter: 'ALL',
    reviewOnly4h: false,
    reviewShowIgnored: false,
    weeklyData: null,
    weeklySelected: '',
    backtestData: null,
    backtestLoading: false,
    backtestParams: {
      days: 30,
      universe: 'all',
      mode: 'matrix',
      tp_r: 2.0,
      skip_btc_long: true,
    },
    backtestAssetFilter: 'ALL',
    backtestAssetQuery: '',
    briefingPlaybook: '',
    briefingEditing: false,
    zoomSymbol: null,
    zoomInterval: 'mtf',
    zoomSide: 'auto',
    mtfShowMacd: false,
    chartStyle: localStorage.getItem('tj_chart_style') === 'line' ? 'line' : 'candle',
    alertsEnabled: true,
    activeAlerts: [],
    lastSyncedAt: null,
    lastDeskRefreshAt: 0,
    lastScanMeta: null,
    signalTimer: null,
    autoRefresh: localStorage.getItem('tj_auto_refresh') !== '0',
    autoTimer: null,
    autoTickCount: 0,
    saveTimer: null,
    priceLines: [],
  };

  let morningChartInstances = [];
  let morningObserver = null;
  let inlineThumbCharts = [];
  let zoomChart = null;
  let zoomCandleSeries = null;
  let zoomEmaSeriesList = [];
  let zoomCandles = [];
  let zoomPriceLines = [];
  let mtfCharts = [];
  let briefingCharts = [];
  let backtestChartInstance = null;

  const $ = (id) => document.getElementById(id);

  function isDarkTheme() {
    return document.documentElement.dataset.theme === 'dark';
  }

  function chartThemeOpts(fontSize = 10) {
    const dark = isDarkTheme();
    return {
      layout: {
        background: { color: dark ? '#161b22' : '#ffffff' },
        textColor: dark ? '#9fb0c7' : '#374151',
        fontSize,
        fontFamily: 'SF Mono, ui-monospace, Menlo, monospace',
      },
      grid: {
        vertLines: { color: dark ? '#1f2733' : '#f3f2ee' },
        horzLines: { color: dark ? '#1f2733' : '#f3f2ee' },
      },
      rightPriceScale: { borderColor: dark ? '#283141' : '#e4e1d8' },
      timeScale: { borderColor: dark ? '#283141' : '#e4e1d8' },
    };
  }

  function candleThemeOpts(extra = {}) {
    const dark = isDarkTheme();
    return {
      ...HOLLOW_CANDLE_OPTS,
      upColor: dark ? '#161b22' : '#ffffff',
      ...extra,
    };
  }

  function lineSeriesColor() {
    return isDarkTheme() ? '#38bdf8' : '#1d4ed8';
  }

  function addMainPriceSeries(chart, bars, extraOpts = {}) {
    if (S.chartStyle === 'line') {
      const s = chart.addLineSeries({
        color: lineSeriesColor(),
        lineWidth: 2,
        crosshairMarkerVisible: true,
        ...extraOpts,
      });
      s.setData((bars || []).map((b) => ({ time: b.time, value: b.close })));
      return s;
    }
    const s = chart.addCandlestickSeries(candleThemeOpts(extraOpts));
    s.setData(bars || []);
    return s;
  }

  function utc8Parts(t) {
    if (t && typeof t === 'object' && 'year' in t) {
      return { y: t.year, mo: t.month, d: t.day, hh: 0, mm: 0, isBizDay: true };
    }
    const dt = new Date((Number(t) + 8 * 3600) * 1000);
    return {
      y: dt.getUTCFullYear(),
      mo: dt.getUTCMonth() + 1,
      d: dt.getUTCDate(),
      hh: dt.getUTCHours(),
      mm: dt.getUTCMinutes(),
      isBizDay: false,
    };
  }

  function pad2(n) {
    return String(n).padStart(2, '0');
  }

  function fmtUtc8Crosshair(t, isIntraday = true) {
    const p = utc8Parts(t);
    if (p.isBizDay || !isIntraday) return `${p.y}-${pad2(p.mo)}-${pad2(p.d)}`;
    return `${pad2(p.mo)}-${pad2(p.d)} ${pad2(p.hh)}:${pad2(p.mm)} UTC+8`;
  }

  function fmtUtc8Tick(t, tickMarkType, isIntraday = true) {
    const p = utc8Parts(t);
    if (tickMarkType === 0) return String(p.y);
    if (tickMarkType === 1) return `${p.y}-${pad2(p.mo)}`;
    if (!isIntraday) return `${pad2(p.mo)}-${pad2(p.d)}`;
    if (tickMarkType === 2) {
      return (p.hh === 0 && p.mm === 0)
        ? `${pad2(p.mo)}-${pad2(p.d)}`
        : `${pad2(p.mo)}-${pad2(p.d)} ${pad2(p.hh)}:${pad2(p.mm)}`;
    }
    return `${pad2(p.hh)}:${pad2(p.mm)}`;
  }

  function utc8ChartOpts(isIntraday = true) {
    return {
      localization: {
        timeFormatter: (t) => fmtUtc8Crosshair(t, isIntraday),
      },
    };
  }

  function syncChartStyleButtons() {
    document.querySelectorAll('#morningStyleSeg [data-cstyle], #zoomStyleSeg [data-cstyle]').forEach((b) => {
      b.classList.toggle('on', b.dataset.cstyle === S.chartStyle);
    });
  }

  function setChartStyle(style) {
    const next = style === 'line' ? 'line' : 'candle';
    if (S.chartStyle === next) return;
    S.chartStyle = next;
    try { localStorage.setItem('tj_chart_style', next); } catch {}
    syncChartStyleButtons();
    if (S.morningChartsCache[morningCacheKey()]) {
      renderMorningSections(S.morningChartsCache[morningCacheKey()]);
    }
    if (S.zoomSymbol && !$('zoomModal').classList.contains('hidden')) {
      if (S.zoomInterval === 'mtf') renderMtfModal(S.zoomSymbol, S.zoomSide);
      else openZoomModal(S.zoomSymbol, S.zoomInterval);
    }
  }

  function applyTheme(mode) {
    const dark = mode === 'dark';
    if (dark) document.documentElement.dataset.theme = 'dark';
    else delete document.documentElement.dataset.theme;
    try { localStorage.setItem('tj_theme', dark ? 'dark' : 'light'); } catch {}
    const btn = $('btnThemeToggle');
    if (btn) btn.textContent = dark ? '☀ 浅色' : '🌙 深色';

    const upFill = dark ? '#161b22' : '#ffffff';
    const lineClr = dark ? '#38bdf8' : '#1d4ed8';
    const rethemeSeries = (s) => {
      if (!s) return;
      if (S.chartStyle === 'line') s.applyOptions({ color: lineClr });
      else s.applyOptions({ upColor: upFill });
    };
    morningChartInstances.forEach((item) => {
      try {
        item.chart.applyOptions(chartThemeOpts(10));
        rethemeSeries(item.series);
      } catch {}
    });
    mtfCharts.forEach((item) => {
      try {
        item.chart.applyOptions(chartThemeOpts(11));
        rethemeSeries(item.series);
      } catch {}
    });
    briefingCharts.forEach((item) => {
      try {
        item.chart.applyOptions(chartThemeOpts(10));
        rethemeSeries(item.series);
      } catch {}
    });
    inlineThumbCharts.forEach((item) => {
      try {
        const ch = item.chart || item;
        ch.applyOptions({
          layout: { background: { color: dark ? '#161b22' : '#ffffff' }, textColor: dark ? '#93a1b5' : '#9ca3af' },
          grid: { vertLines: { visible: false }, horzLines: { color: dark ? '#1f2733' : '#f5f4f0' } },
        });
        if (item.series) item.series.applyOptions({ upColor: upFill });
      } catch {}
    });
    if (zoomChart) {
      try {
        zoomChart.applyOptions(chartThemeOpts(11));
        rethemeSeries(zoomCandleSeries);
      } catch {}
    }
  }

  async function api(method, url, body) {
    const opts = { method, headers: { 'Content-Type': 'application/json' } };
    if (body !== undefined) opts.body = JSON.stringify(body);
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    return data;
  }

  function toast(msg) {
    const el = $('toast');
    el.textContent = msg;
    el.classList.remove('hidden');
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.add('hidden'), 2800);
  }

  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function fmtTs(ts) {
    const d = new Date(ts * 1000);
    const pad = (n) => String(n).padStart(2, '0');
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function activeEntry() {
    return S.entries.find((e) => e.id === S.activeEntryId) || null;
  }

  // 标准 TradingView 口径 EMA：前 period 根均值起算，K 线不足 period 根时不画伪均线
  function calcEma(candles, period = 20) {
    if (!candles || candles.length < period) return [];
    const k = 2 / (period + 1);
    let sum = 0;
    for (let i = 0; i < period; i += 1) sum += candles[i].close;
    let ema = sum / period;
    const out = [{ time: candles[period - 1].time, value: Number(ema.toFixed(4)) }];
    for (let i = period; i < candles.length; i += 1) {
      ema = candles[i].close * k + ema * (1 - k);
      out.push({ time: candles[i].time, value: Number(ema.toFixed(4)) });
    }
    return out;
  }

  function autoGrowTextarea(el) {
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.max(46, el.scrollHeight)}px`;
  }

  function autoGrowAllProse() {
    document.querySelectorAll(".prose-in").forEach(autoGrowTextarea);
  }

  function setDictationCollapsed(collapsed) {
    S.dictationCollapsed = collapsed;
    $("rawBodyWrap")?.classList.toggle("hidden", collapsed);
    const ic = $("dictToggleIcon");
    const lb = $("dictToggleLabel");
    if (ic) ic.textContent = collapsed ? "▸" : "▾";
    if (lb) {
      lb.textContent = collapsed
        ? "🎙 原始口述已归类（点击展开原话或补充口述）"
        : "🎙 口述 / 自由输入（写完点右侧一键归类成文章）";
    }
  }

  function destroyInlineThumbCharts() {
    inlineThumbCharts.forEach((item) => { try { (item.chart || item).remove(); } catch {} });
    inlineThumbCharts = [];
  }

  // ---------- Slash Command Bar ----------
  function renderCmdMenu(query) {
    const q = (query || '').trim().replace(/^[/$\s]+/, '').toUpperCase();
    const menu = $('cmdMenu');
    const items = [
      ...S.quickSymbols.map((x) => ({ cmd: `/${x.symbol}`, desc: `${x.label} · 15m K 线` })),
      { cmd: `/${q || 'NVDA'} 1d`, desc: '日线大结构 K 线' },
      { cmd: `/${q || 'QQQ'} 5m`, desc: '5 分钟超短日内 K 线' },
      { cmd: `/${q || 'NDX'} 1h`, desc: '1 小时波段 K 线' },
      { cmd: '/tv', desc: '粘贴 TradingView 截图到当前复盘' },
    ].filter((it) => !q || it.cmd.toUpperCase().includes(q) || it.desc.toUpperCase().includes(q));

    if (q && !items.some((x) => x.cmd.toUpperCase() === `/${q}`)) {
      items.unshift({ cmd: `/${q}`, desc: `直接查询 ${q} 实时 K 线并写入本地库` });
    }

    menu.innerHTML = items.slice(0, 10).map((it, idx) => `
      <div class="cmd-item ${idx === 0 ? 'active' : ''}" data-cmd="${esc(it.cmd)}">
        <code>${esc(it.cmd)}</code>
        <span class="muted">${esc(it.desc)}</span>
      </div>
    `).join('');
    menu.classList.remove('hidden');

    menu.querySelectorAll('.cmd-item').forEach((el) => {
      el.addEventListener('mousedown', (ev) => {
        ev.preventDefault();
        runSlashCommand(el.dataset.cmd);
      });
    });
  }

  async function runSlashCommand(raw) {
    const text = (raw || '').trim();
    if (!text) return;
    $('cmdMenu').classList.add('hidden');
    $('cmdInput').value = '';
    try {
      const res = await api('POST', '/api/command', { command: text });
      if (res.action === 'tv') { toast(res.hint); return; }
      const ch = res.chart;
      S.symbol = ch.symbol;
      S.interval = ch.interval;
      const hasExplicitIv = /\b(1wk|1w|1d|4h|1h|30m|15m|5m)\b/i.test(text);
      openZoomModal(ch.symbol, hasExplicitIv ? ch.interval : 'mtf');
    } catch (e) {
      toast(e.message);
    }
  }

  // ---------- Gemini Auto-Organize ----------
  async function organizeCurrentEntry() {
    const cur = await ensureEntryForCurrentChart();
    const raw = ($('edRaw').value || '').trim();
    if (!raw) { toast('请先在口述框里写下或粘贴你的复盘'); return; }
    const btn = $('btnOrganize');
    const prevTxt = btn.textContent;
    btn.disabled = true;
    btn.textContent = '✦ Gemini 归类整理中…';
    try {
      const res = await api('POST', `/api/entries/${cur.id}/organize`, { raw_note: raw });
      replaceEntry(res.entry);
      S.stats = res.stats;
      S.symbol = res.entry.symbol;
      renderEntryList();
      renderEditor({ autoCollapseRaw: true });
      toast(`Gemini (${res.model || S.aiModels.fast}) 已归类整理成文章 ✓`);
    } catch (e) {
      toast(`整理失败：${e.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = prevTxt;
    }
  }

  // ---------- Entries CRUD ----------
  function replaceEntry(entry) {
    const idx = S.entries.findIndex((x) => x.id === entry.id);
    if (idx >= 0) S.entries[idx] = entry;
    else S.entries.unshift(entry);
  }

  async function ensureEntryForCurrentChart() {
    let cur = activeEntry();
    if (cur) return cur;
    const res = await api('POST', '/api/entries', {
      trade_date: S.today, symbol: S.symbol, interval: S.interval,
      title: `${S.today} 交易复盘`,
    });
    S.entries.unshift(res.entry);
    S.activeEntryId = res.entry.id;
    S.stats = res.stats;
    renderEntryList();
    renderEditor();
    return res.entry;
  }

  async function createNewEntry() {
    switchView('journal');
    const res = await api('POST', '/api/entries', {
      trade_date: S.today, symbol: S.symbol, interval: S.interval,
      title: `${S.today} 交易复盘`,
    });
    S.entries.unshift(res.entry);
    S.activeEntryId = res.entry.id;
    S.stats = res.stats;
    renderEntryList();
    renderEditor();
    setDictationCollapsed(false);
    $('edRaw').focus();
    toast('已新建复盘，直接口述或分段写作即可');
  }

  function renderEntryList() {
    const q = ($('searchInput').value || '').trim().toLowerCase();
    const list = S.entries.filter((e) => !q || `${e.title} ${e.symbol} ${e.raw_note} ${e.context_note} ${e.execution_note} ${e.did_right_note || ''} ${e.should_have_note} ${e.takeaway_note}`.toLowerCase().includes(q));
    const box = $('entryList');
    if (!list.length) {
      box.innerHTML = `<div class="muted" style="padding:14px 8px">还没有复盘记录。点上方「+ 新建复盘」开始写。</div>`;
      return;
    }
    box.innerHTML = list.map((e) => {
      const syms = (e.symbols && e.symbols.length) ? e.symbols.slice(0, 3).join('·') : e.symbol;
      const pnlCls = (e.pnl || '').startsWith('-') ? 'pnl-neg' : ((e.pnl || '').startsWith('+') ? 'pnl-pos' : '');
      const tagPreview = (e.bias_tags || []).slice(0, 2).map((t) => `#${t}`).join(' ');
      return `
        <div class="entry-card ${e.id === S.activeEntryId ? 'on' : ''}" data-eid="${e.id}">
          <div class="ec-top">
            <span class="ec-sym">${esc(syms)}</span>
            <span class="ec-date">${esc(e.trade_date)}</span>
          </div>
          <div class="ec-title">${esc(e.title)}</div>
          <div class="ec-foot">
            <span>${esc(tagPreview || e.outcome)}</span>
            <span class="${pnlCls}">${esc(e.pnl || '')}</span>
          </div>
        </div>
      `;
    }).join('');

    box.querySelectorAll('[data-eid]').forEach((el) => {
      el.addEventListener('click', () => {
        S.activeEntryId = Number(el.dataset.eid);
        const cur = activeEntry();
        if (cur) { S.symbol = cur.symbol; S.interval = cur.interval; }
        renderEntryList();
        renderEditor();
      });
    });
  }

  async function renderInlineChartThumbs(entry) {
    destroyInlineThumbCharts();
    const grid = $('inlineChartsGrid');
    if (!grid) return;
    const syms = [...new Set((entry.symbols && entry.symbols.length) ? entry.symbols : (entry.symbol ? [entry.symbol] : []))].slice(0, 12);
    if (!syms.length) {
      grid.innerHTML = '';
      return;
    }
    grid.innerHTML = syms.map((sym) => `
      <div class="inline-chart-thumb" data-ithumb="${esc(sym)}" title="点击放大查看 ${esc(sym)} 交互 K 线">
        <div class="ict-head">
          <span class="ict-sym">${esc(sym)}</span>
          <span style="display:flex;align-items:center;gap:5px">
            <span class="muted" data-ipx="${esc(sym)}">--</span>
            <button class="ict-rm" data-irmsym="${esc(sym)}" title="从本文移除">×</button>
          </span>
        </div>
        <div class="ict-canvas" data-icanvas="${esc(sym)}"></div>
        <div class="ict-foot">
          <span data-ichg="${esc(sym)}">日线缩略</span>
          <span>点击放大 ⤢</span>
        </div>
      </div>
    `).join('');

    grid.querySelectorAll('[data-irmsym]').forEach((btn) => {
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        const cur = activeEntry();
        if (!cur) return;
        const target = btn.dataset.irmsym;
        const next = ((cur.symbols && cur.symbols.length) ? cur.symbols : [cur.symbol]).filter((s) => s !== target);
        cur.symbols = next;
        renderEditor();
        scheduleSave();
      });
    });
    grid.querySelectorAll('[data-ithumb]').forEach((card) => {
      card.addEventListener('click', () => openZoomModal(card.dataset.ithumb, 'mtf'));
    });

    // 异步渲染每张小缩略图（本地缓存命中毫秒级出图）
    const entryIdSnap = entry.id;
    await Promise.all(syms.map(async (sym) => {
      try {
        const data = await api('GET', `/api/candles?symbol=${encodeURIComponent(sym)}&interval=1d`);
        if (S.activeEntryId !== entryIdSnap) return;
        const pxEl = grid.querySelector(`[data-ipx="${CSS.escape(sym)}"]`);
        const chgEl = grid.querySelector(`[data-ichg="${CSS.escape(sym)}"]`);
        const canvasEl = grid.querySelector(`[data-icanvas="${CSS.escape(sym)}"]`);
        if (pxEl) pxEl.textContent = fmtPrice(data.lastPrice);
        if (chgEl) {
          const sign = data.changePct >= 0 ? '+' : '';
          chgEl.textContent = `${sign}${data.changePct}%`;
          chgEl.className = data.changePct >= 0 ? 'sc-up' : 'sc-dn';
        }
        if (canvasEl && data.candles?.length) {
          const bars = data.candles.slice(-60);
          const c = LightweightCharts.createChart(canvasEl, {
            width: canvasEl.clientWidth || 190,
            height: 96,
            layout: { background: { color: isDarkTheme() ? '#161b22' : '#ffffff' }, textColor: isDarkTheme() ? '#93a1b5' : '#9ca3af', fontSize: 9 },
            grid: { vertLines: { visible: false }, horzLines: { color: isDarkTheme() ? '#1f2733' : '#f5f4f0' } },
            rightPriceScale: { visible: false },
            timeScale: { visible: false },
            crosshair: { mode: LightweightCharts.CrosshairMode.Hidden },
            handleScroll: false,
            handleScale: false,
          });
          const cs = c.addCandlestickSeries(candleThemeOpts({ priceLineVisible: false }));
          cs.setData(bars);
          EMA_LINES.slice(0, 2).forEach((cfg) => {
            const pts = calcEma(data.candles, cfg.period).slice(-bars.length);
            if (!pts.length) return;
            const ln = c.addLineSeries({ color: cfg.color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
            ln.setData(pts);
          });
          c.timeScale().fitContent();
          inlineThumbCharts.push({ chart: c, series: cs });
        }
      } catch {
        // Ignore single thumbnail load error
      }
    }));
  }

  function renderHashtags(e) {
    const active = e.bias_tags || [];
    $('biasWrap').innerHTML = active.length
      ? active.map((t) => `<span class="hashtag-item" data-rmtag="${esc(t)}" title="点击移除">#${esc(t)}</span>`).join('')
      : `<span class="muted">暂无标签（点右侧 + #标签，或让 Gemini 归类自动生成）</span>`;

    $('biasWrap').querySelectorAll('[data-rmtag]').forEach((el) => {
      el.addEventListener('click', () => {
        const cur = activeEntry();
        if (!cur) return;
        cur.bias_tags = (cur.bias_tags || []).filter((x) => x !== el.dataset.rmtag);
        renderHashtags(cur);
        scheduleSave();
      });
    });

    const activeSet = new Set(active);
    const allPresets = [...new Set([...BIAS_OPTIONS, ...active])];
    $('tagPresets').innerHTML = allPresets.map((t) =>
      `<button type="button" class="tag-preset-btn ${activeSet.has(t) ? 'on' : ''}" data-ptag="${esc(t)}">#${esc(t)}</button>`
    ).join('');
    $('tagPresets').querySelectorAll('[data-ptag]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const cur = activeEntry();
        if (!cur) return;
        const set = new Set(cur.bias_tags || []);
        if (set.has(btn.dataset.ptag)) set.delete(btn.dataset.ptag);
        else set.add(btn.dataset.ptag);
        cur.bias_tags = [...set];
        renderHashtags(cur);
        scheduleSave();
      });
    });
  }

  function applyAuthUi() {
    document.body.classList.toggle('readonly-mode', !S.canEdit);
    const pill = $('authModePill');
    const btn = $('btnAdminAuth');
    if (pill && btn) {
      if (!S.authEnabled) {
        pill.classList.add('hidden');
        btn.classList.add('hidden');
      } else if (S.isAdmin) {
        pill.classList.remove('hidden');
        pill.className = 'auth-pill admin';
        pill.textContent = '✓ 管理员';
        btn.classList.remove('hidden');
        btn.textContent = '退出';
      } else {
        pill.classList.remove('hidden');
        pill.className = 'auth-pill';
        pill.textContent = '👀 只读围观';
        btn.classList.remove('hidden');
        btn.textContent = '🔒 登录';
      }
    }
    ['edTitle', 'edDate', 'edOutcome', 'edPnl', 'edRaw', 'edContext', 'edExec', 'edDidRight', 'edShould', 'edTakeaway'].forEach((id) => {
      const el = $(id);
      if (!el) return;
      if (el.tagName === 'SELECT') el.disabled = !S.canEdit;
      else el.readOnly = !S.canEdit;
    });
    document.querySelectorAll('.step-note-in').forEach((el) => { el.readOnly = !S.canEdit; });
    const ss = $('saveState');
    if (ss && !S.canEdit) ss.textContent = '只读模式';
  }

  function openLoginModal() {
    const m = $('loginModal');
    if (!m) return;
    $('loginErr')?.classList.add('hidden');
    if ($('loginPwdIn')) $('loginPwdIn').value = '';
    m.classList.remove('hidden');
    setTimeout(() => $('loginPwdIn')?.focus(), 40);
  }

  function closeLoginModal() {
    $('loginModal')?.classList.add('hidden');
  }

  function renderEditor({ autoCollapseRaw = false } = {}) {
    const e = activeEntry();
    if (!e) {
      if ($('edTitle')) $('edTitle').value = '';
      if ($('edDate')) $('edDate').value = S.today;
      ['edPnl', 'edRaw', 'edContext', 'edExec', 'edDidRight', 'edShould', 'edTakeaway'].forEach((id) => {
        if ($(id)) $(id).value = '';
      });
      if ($('saveState')) $('saveState').textContent = S.canEdit ? '未创建' : '只读模式（暂无复盘）';
      applyAuthUi();
      return;
    }
    $('edTitle').value = e.title || '';
    $('edDate').value = e.trade_date || S.today;
    $('edOutcome').value = e.outcome || 'review';
    $('edPnl').value = e.pnl || '';
    $('edRaw').value = e.raw_note || '';
    $('edContext').value = e.context_note || '';
    $('edExec').value = e.execution_note || '';
    $('edDidRight').value = e.did_right_note || '';
    $('edShould').value = e.should_have_note || '';
    $('edTakeaway').value = e.takeaway_note || '';

    const hasStructured = Boolean(
      (e.context_note || '').trim() || (e.execution_note || '').trim() ||
      (e.did_right_note || '').trim() || (e.should_have_note || '').trim() || (e.takeaway_note || '').trim()
    );
    setDictationCollapsed(autoCollapseRaw || hasStructured);
    requestAnimationFrame(autoGrowAllProse);

    renderArticlePlanSnapshot(e.trade_date || S.today);
    renderHashtags(e);
    renderInlineChartThumbs(e);

    const atts = e.attachments || [];
    $('attGrid').innerHTML = atts.length ? atts.map((a) => `
      <div class="att-item">
        <img src="${esc(a.url)}" alt="${esc(a.caption)}" data-zoom="${esc(a.url)}">
        <button class="att-del" data-attdel="${a.id}" title="删除截图">×</button>
      </div>
    `).join('') : '';

    $('attGrid').querySelectorAll('[data-zoom]').forEach((img) => {
      img.addEventListener('click', () => {
        $('lightboxImg').src = img.dataset.zoom;
        $('lightbox').classList.remove('hidden');
      });
    });
    $('attGrid').querySelectorAll('[data-attdel]').forEach((btn) => {
      btn.addEventListener('click', async (ev) => {
        ev.stopPropagation();
        const res = await api('DELETE', `/api/attachments/${btn.dataset.attdel}`);
        replaceEntry(res.entry);
        renderEditor();
      });
    });
    applyAuthUi();
  }

  async function renderArticlePlanSnapshot(tradeDate) {
    const card = $('articlePlanCard');
    if (!card || !tradeDate) return;
    let plan = (S.todayPlan && S.todayPlan.plan_date === tradeDate) ? S.todayPlan : null;
    if (!plan) {
      try {
        const res = await api('GET', `/api/packages/${encodeURIComponent(tradeDate)}`);
        plan = res.plan;
      } catch {
        plan = null;
      }
    }
    if (!plan || !plan.has_plan) {
      card.classList.add('hidden');
      card.innerHTML = '';
      return;
    }
    const ms = plan.market_snapshot || {};
    const mktParts = [];
    if (ms.vixPrice !== undefined) mktParts.push(`VIX ${ms.vixPrice}`);
    if (ms.medianPct !== undefined) {
      const s = Number(ms.medianPct) >= 0 ? '+' : '';
      mktParts.push(`自选中位数 ${s}${Number(ms.medianPct).toFixed(2)}%`);
    }
    if (ms.extremeDaysInYear && ms.tradingDaysInYear) {
      mktParts.push(`1年排位 ${ms.extremeDaysInYear}/${ms.tradingDaysInYear}天`);
    }
    const rows = [];
    if (plan.step1_note) rows.push(`<div class="aps-row"><b>Step 1 大盘</b><span>${esc(plan.step1_note)}</span></div>`);
    if (plan.step2_note) rows.push(`<div class="aps-row"><b>Step 2 板块</b><span>${esc(plan.step2_note)}</span></div>`);
    const finalPlan = plan.step3_note || plan.plan_note;
    if (finalPlan) rows.push(`<div class="aps-row"><b>Step 3 决策</b><span>${esc(finalPlan)}</span></div>`);
    if (!rows.length) {
      card.classList.add('hidden');
      return;
    }
    card.innerHTML = `
      <div class="aps-head">
        <strong>☀ ${esc(tradeDate)} 盘前计划快照</strong>
        <span class="aps-mkt">${esc(mktParts.join(' · '))}</span>
      </div>
      <div class="aps-rows">${rows.join('')}</div>
    `;
    card.classList.remove('hidden');
  }

  function scheduleSave() {
    if (!S.canEdit) return;
    const cur = activeEntry();
    if (!cur) return;
    $('saveState').textContent = '保存中…';
    clearTimeout(S.saveTimer);
    S.saveTimer = setTimeout(async () => {
      try {
        const res = await api('PATCH', `/api/entries/${cur.id}`, {
          title: $('edTitle').value,
          trade_date: $('edDate').value,
          outcome: $('edOutcome').value,
          pnl: $('edPnl').value,
          bias_tags: cur.bias_tags || [],
          symbols: cur.symbols || [],
          raw_note: $('edRaw').value,
          context_note: $('edContext').value,
          execution_note: $('edExec').value,
          did_right_note: $('edDidRight').value,
          should_have_note: $('edShould').value,
          takeaway_note: $('edTakeaway').value,
        });
        replaceEntry(res.entry);
        S.stats = res.stats;
        $('saveState').textContent = '已保存 ✓';
        renderEntryList();
      } catch (e) {
        $('saveState').textContent = '保存失败';
      }
    }, 380);
  }

  // ---------- Views: Rules & Cache ----------
  function renderRulesView() {
    const st = S.stats || {};
    const mks = st.markers || {};
    $('kpiRow').innerHTML = `
      <div class="kpi"><div class="muted">累计复盘日记</div><div class="k-num">${st.totalEntries || 0}</div></div>
      <div class="kpi"><div class="muted">实际买卖打点</div><div class="k-num" style="color:var(--buy)">${(mks.buy || 0) + (mks.sell || 0)}</div></div>
      <div class="kpi"><div class="muted">Should have done</div><div class="k-num" style="color:var(--missed)">${mks.missed || 0}</div></div>
      <div class="kpi"><div class="muted">破纪律 / 冲动单</div><div class="k-num" style="color:var(--mistake)">${mks.mistake || 0}</div></div>
    `;

    const rBox = $('rulesList');
    rBox.innerHTML = S.rules.length ? S.rules.map((r) => `
      <div class="rule-item">
        <div>
          <div style="font-weight:600">${esc(r.rule_text)}</div>
          <div class="muted">${r.symbol ? `${esc(r.symbol)} · ` : ''}已提醒 ${r.hit_count} 次</div>
        </div>
        <div style="display:flex;gap:6px">
          <button class="btn xs" data-rhit="${r.id}">+1 再次触发</button>
          <button class="btn xs danger-ghost" data-rdel="${r.id}">删</button>
        </div>
      </div>
    `).join('') : `<div class="muted">在右侧复盘点「★ 收入纪律库」，这里会自动累计你的交易铁律。</div>`;

    rBox.querySelectorAll('[data-rhit]').forEach((b) => b.addEventListener('click', async () => {
      const res = await api('POST', `/api/rules/${b.dataset.rhit}/hit`);
      const idx = S.rules.findIndex((x) => x.id === res.rule.id);
      if (idx >= 0) S.rules[idx] = res.rule;
      renderRulesView();
    }));
    rBox.querySelectorAll('[data-rdel]').forEach((b) => b.addEventListener('click', async () => {
      await api('DELETE', `/api/rules/${b.dataset.rdel}`);
      S.rules = S.rules.filter((x) => x.id !== Number(b.dataset.rdel));
      renderRulesView();
    }));

    const biases = st.topBiases || [];
    const maxB = Math.max(1, ...biases.map((b) => b.count));
    $('biasChart').innerHTML = biases.length ? biases.map((b) => `
      <div class="bar-row">
        <div style="display:flex;justify-content:space-between"><b>${esc(b.tag)}</b><span class="muted">${b.count} 次</span></div>
        <div class="bar-track"><div class="bar-fill" style="width:${Math.round((b.count / maxB) * 100)}%"></div></div>
      </div>
    `).join('') : `<div class="muted">AI 归类或手动打上心魔/偏差标签后，这里会自动统计哪类失误最值钱。</div>`;
  }

  function renderCacheView() {
    $('cacheTotal').textContent = `${S.cache.length} 组`;
    $('cacheTable').innerHTML = S.cache.length ? S.cache.map((c) => `
      <div class="cache-row">
        <div>
          <b style="font-family:var(--mono)">${esc(c.symbol)} · ${esc(c.interval)}</b>
          <span class="muted" style="margin-left:8px">${c.bar_count} 根 · ${esc(c.exchange || c.yahoo_sym)}</span>
        </div>
        <button class="btn xs" data-opench="${esc(c.symbol)}|${esc(c.interval)}">打开 K 线</button>
      </div>
    `).join('') : `<div class="muted">暂无缓存，输入 /SPX 即可自动拉取并写入本地 SQLite。</div>`;

    $('cacheTable').querySelectorAll('[data-opench]').forEach((b) => b.addEventListener('click', () => {
      const [sym, iv] = b.dataset.opench.split('|');
      closeCacheModal();
      openZoomModal(sym, iv);
    }));
  }

  function openCacheModal() {
    renderCacheView();
    $('cacheModal').classList.remove('hidden');
  }

  function closeCacheModal() {
    $('cacheModal').classList.add('hidden');
  }

  // ---------- Unified Freshness & Slide-Out Proactive Coach Drawer ----------
  function computeFreshnessInfo(summary) {
    if (!summary) return { text: '🕒 Last updated: 正在加载…', stale: false, shortTime: '--' };
    const iso = summary.lastUpdatedAt || summary.freshness?.lastUpdatedAt || summary.scannedAt || '';
    const eqDate = summary.freshness?.equityDate || summary.thermometer?.latestDate || summary.today || '--';
    let mins = 0;
    if (iso) {
      const parsed = Date.parse(iso);
      if (!Number.isNaN(parsed)) {
        mins = Math.max(0, Math.floor((Date.now() - parsed) / 60000));
      }
    }
    const stale = mins >= 120;
    const agoTxt = mins < 1 ? '刚刚' : (mins < 60 ? `${mins} 分钟前` : `${Math.floor(mins / 60)} 小时前`);
    const fullTs = iso ? iso.replace('T', ' ').slice(0, 19) : '--';
    const shortTime = iso ? iso.slice(11, 19) : '--';
    const text = stale
      ? `⚠ Last updated: ${fullTs}（${agoTxt} · 美股截至 ${eqDate}）· 点此重扫`
      : `● Last updated: ${fullTs}（${agoTxt}）· 美股日线截至 ${eqDate}`;
    return { text, stale, shortTime };
  }

  function setFreshnessLoading(isLoading) {
    const mf = $('morningFreshness');
    const btn = $('btnMorningRefresh');
    if (isLoading) {
      if (mf) {
        mf.className = 'fresh-pill loading';
        mf.textContent = '↻ 正在拉取 Yahoo 最新行情（48 标的）…';
      }
      if (btn) {
        btn.disabled = true;
        btn.textContent = '刷新中…';
      }
    } else {
      if (btn) {
        btn.disabled = false;
        btn.textContent = '↻ 刷新全盘';
      }
      syncCoachBadgeAndFreshness();
    }
  }

  function syncCoachBadgeAndFreshness() {
    const sum = S.morningSummary;
    const { text, stale } = computeFreshnessInfo(sum);
    const mf = $('morningFreshness');
    if (mf && !mf.classList.contains('loading') && !mf.classList.contains('err')) {
      mf.textContent = text;
      mf.className = `fresh-pill${stale ? ' stale' : ''}`;
    }
    const cf = $('coachFreshness');
    if (cf) {
      cf.textContent = text;
      cf.classList.toggle('stale', stale);
    }

    const trigger = $('btnOpenCoach');
    const badge = $('coachBadge');
    if (!sum || !badge || !trigger) return;
    const reg = sum.regime || 'calm';
    trigger.classList.remove('alert-hot', 'alert-squeeze');
    badge.className = 'coach-badge';
    if (reg === 'extreme') {
      trigger.classList.add('alert-hot');
      badge.textContent = '极端日';
      badge.classList.remove('hidden');
    } else if (reg === 'squeeze') {
      trigger.classList.add('alert-squeeze');
      badge.textContent = '冰点变盘';
      badge.classList.add('squeeze');
      badge.classList.remove('hidden');
    } else if (reg === 'elevated') {
      badge.textContent = '高波动';
      badge.classList.remove('hidden');
    } else {
      badge.classList.add('hidden');
    }
  }

  function openCoachDrawer() {
    $('coachBackdrop').classList.remove('hidden');
    $('coachDrawer').classList.remove('hidden');
    if (!S.coachMessages.length) {
      loadCoachState(false);
    } else {
      renderCoachDrawer();
    }
  }

  function closeCoachDrawer() {
    $('coachBackdrop').classList.add('hidden');
    $('coachDrawer').classList.add('hidden');
  }

  async function loadCoachState(force = false) {
    try {
      const res = await api('GET', `/api/coach/state?force=${force}`);
      if (res.summary) {
        S.morningSummary = res.summary;
        if (res.summary.plan) S.todayPlan = res.summary.plan;
        if (res.summary.streak) S.planStreak = res.summary.streak;
        syncPlanNavDot();
        renderThermometer();
      }
      S.coachMessages = res.messages || [];
      syncCoachBadgeAndFreshness();
      if (!$('coachDrawer').classList.contains('hidden')) {
        renderCoachDrawer();
      }
    } catch (e) {
      if (!$('coachDrawer').classList.contains('hidden')) {
        toast(`加载波动教练失败：${e.message}`);
      }
    }
  }

  function fmtMd(s) {
    return esc(s).replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  }

  function renderCoachDrawer() {
    const sum = S.morningSummary;
    syncCoachBadgeAndFreshness();
    if (sum) {
      const rl = $('coachRegimeLabel');
      rl.textContent = sum.regimeLabel || '扫描中…';
      rl.className = `radar-regime ${sum.regime || 'calm'}`;

      const t = sum.thermometer || {};
      const v = sum.vix;
      const med = Number(t.medianPct || 0);
      const chips = [];
      if (v) {
        chips.push(`<span class="cd-sync-chip">VIX <strong>${v.price}</strong> <span class="muted">60日${v.percentile60d}%</span></span>`);
      }
      if (t.totalCount) {
        chips.push(`<span class="cd-sync-chip">自选中位数 <strong class="${med >= 0 ? 'sc-up' : 'sc-dn'}">${med >= 0 ? '+' : ''}${med.toFixed(2)}%</strong></span>`);
        chips.push(`<span class="cd-sync-chip">1年罕见度 <strong>${t.extremeDaysInYear}/${t.tradingDaysInYear}天</strong></span>`);
      }
      $('coachSyncStrip').innerHTML = chips.join('');
    }

    const feed = $('coachFeed');
    feed.innerHTML = (S.coachMessages || []).map((m) => `
      <div class="c-msg ${m.role}">
        <div class="c-meta">${m.role === 'agent' ? '🔥 Proactive Volatility Coach' : '我'}${m.created_at ? ` · ${esc(m.created_at.slice(11, 16))}` : ''}</div>
        <div class="c-body">${fmtMd(m.content)}</div>
      </div>
    `).join('');
    feed.scrollTop = feed.scrollHeight;
  }

  async function sendCoachMessage(overrideText) {
    const inp = $('coachInput');
    const text = (overrideText !== undefined ? overrideText : inp.value).trim();
    if (!text) return;
    inp.value = '';
    S.coachMessages.push({ role: 'user', content: text });
    S.coachMessages.push({ role: 'agent', content: `正在用 ${S.aiModels.pro}（深度思考）结合当前实时体温计与你的交易铁律推演方案…` });
    renderCoachDrawer();
    const btn = $('btnCoachSend');
    btn.disabled = true;
    try {
      const res = await api('POST', '/api/coach/reply', { message: text });
      if (res.summary) {
        S.morningSummary = res.summary;
        renderThermometer();
      }
      S.coachMessages = res.messages;
      renderCoachDrawer();
    } catch (e) {
      S.coachMessages.pop();
      toast(`教练回复失败：${e.message}`);
      renderCoachDrawer();
    } finally {
      btn.disabled = false;
    }
  }

  function applyCoachToTodayPlan() {
    const userMsgs = (S.coachMessages || []).filter((m) => m.role === 'user');
    const lastUser = userMsgs[userMsgs.length - 1]?.content || '';
    const lastAgent = (S.coachMessages || []).slice().reverse().find((m) => m.role === 'agent')?.content || '';
    const snippet = (lastUser || lastAgent.split('\n').find((l) => l.trim() && !l.startsWith('🕒')) || '').replace(/\*\*/g, '').slice(0, 140);
    closeCoachDrawer();
    switchView('morning');
    const el = $('planStep3');
    if (el && snippet) {
      el.value = el.value.trim() ? `${el.value.trim()}\n${snippet}` : snippet;
      autoGrowTextarea(el);
      schedulePlanSave();
      el.scrollIntoView({ behavior: 'smooth', block: 'center' });
      el.focus();
      toast('已写入 Step 3 今日交易决策并自动保存 ✓');
    }
  }

  // ---------- Morning Desk (Pre-trading: 2-Card Thermometer & 3-Step Auto-Save Plan) ----------
  function fmtPrice(px) {
    if (px === null || px === undefined || Number.isNaN(Number(px))) return '--';
    const n = Number(px);
    if (n >= 10000) return n.toLocaleString('en-US', { maximumFractionDigits: 1 });
    if (n >= 1000) return n.toLocaleString('en-US', { maximumFractionDigits: 2 });
    if (n >= 10) return n.toFixed(2);
    return n.toFixed(3);
  }

  function destroyMorningCharts() {
    if (morningObserver) {
      morningObserver.disconnect();
      morningObserver = null;
    }
    morningChartInstances.forEach((inst) => {
      try { inst.ro?.disconnect(); } catch {}
      try { inst.chart?.remove(); } catch {}
    });
    morningChartInstances = [];
  }

  function syncPlanNavDot() {
    const dot = $('planNavDot');
    if (!dot) return;
    const hasPlan = Boolean(S.todayPlan?.has_plan || S.todayPlan?.is_signed);
    dot.classList.toggle('signed', hasPlan);
    dot.title = hasPlan ? '今日盘前计划已记录 ✓' : '今日盘前计划尚未填写';
  }

  function captureMarketSnapshot() {
    const sum = S.morningSummary;
    if (!sum) return {};
    const t = sum.thermometer || {};
    const v = sum.vix || {};
    return {
      latestDate: t.latestDate || sum.today || '',
      medianPct: t.medianPct,
      meanPct: t.meanPct,
      upCount: t.upCount,
      downCount: t.downCount,
      totalCount: t.totalCount,
      extremeDaysInYear: t.extremeDaysInYear,
      tradingDaysInYear: t.tradingDaysInYear,
      extremePctRank: t.extremePctRank,
      vixPrice: v.price,
      vixPct60d: v.percentile60d,
      regime: sum.regime || 'calm',
    };
  }

  function schedulePlanSave() {
    if (!S.canEdit) return;
    const statusEls = document.querySelectorAll('.plan-save-hint');
    statusEls.forEach((el) => { el.textContent = '保存中…'; });
    clearTimeout(S.planSaveTimer);
    S.planSaveTimer = setTimeout(async () => {
      const s1 = $('planStep1')?.value ?? (S.todayPlan?.step1_note || '');
      const s2 = $('planStep2')?.value ?? (S.todayPlan?.step2_note || '');
      const s3 = $('planStep3')?.value ?? (S.todayPlan?.step3_note || '');
      try {
        const res = await api('POST', '/api/plans/today', {
          step1_note: s1,
          step2_note: s2,
          step3_note: s3,
          plan_note: s3,
          market_snapshot: captureMarketSnapshot(),
        });
        S.todayPlan = res.plan;
        S.planStreak = res.streak;
        syncPlanNavDot();
        document.querySelectorAll('.plan-save-hint').forEach((el) => { el.textContent = '已自动保存 ✓'; });
      } catch (e) {
        document.querySelectorAll('.plan-save-hint').forEach((el) => { el.textContent = '保存失败'; });
      }
    }, 450);
  }

  function renderThermometer() {
    const sum = S.morningSummary;
    if (!sum) return;
    const t = sum.thermometer || {};
    const v = sum.vix;

    const med = Number(t.medianPct || 0);
    const avg = Number(t.meanPct || 0);
    const tot = Math.max(1, t.totalCount || 0);
    const upW = Math.round(((t.upCount || 0) / tot) * 100);
    const flatW = Math.round(((t.flatCount || 0) / tot) * 100);
    const fmtSign = (x) => `${x >= 0 ? '+' : ''}${Number(x).toFixed(2)}%`;

    const groupPills = (t.groupStats || []).map((g) => {
      const cls = g.medianPct >= 0 ? 'sc-up' : 'sc-dn';
      const shortName = g.shortTitle || g.title || g.id;
      return `<a class="tc-gpill" href="#msec-${esc(g.id)}" style="text-decoration:none;color:inherit"><span>${esc(shortName)}</span><strong class="${cls}">${fmtSign(g.medianPct)}</strong></a>`;
    }).join('');

    const moversHtml = [
      ...(t.topLosers || []).slice(0, 3).map((m) => `<span class="tc-mover dn" data-zsym="${esc(m.symbol)}">${esc(m.symbol)} ${fmtSign(m.pct)}</span>`),
      ...(t.topGainers || []).slice(0, 3).map((m) => `<span class="tc-mover up" data-zsym="${esc(m.symbol)}">${esc(m.symbol)} ${fmtSign(m.pct)}</span>`),
    ].join('');

    const sevLabel = t.severity === 'extreme'
      ? (t.direction === 'down' ? '🔥 极端普跌日' : '🔥 极端普涨日')
      : (t.severity === 'elevated' ? '⚡ 显著波动日' : '🟢 常规交易日');

    const showCoachCta = sum.regime === 'extreme' || sum.regime === 'squeeze' || sum.regime === 'elevated';
    const coachCtaLabel = sum.regime === 'squeeze'
      ? '🧊 变盘窗口 · 问波动教练 ›'
      : (sum.regime === 'extreme' ? '🔥 极端波动 · 问教练定 Bet ›' : '🔥 问盘前波动教练 ›');

    const vixCard = v ? `
      <div class="thermo-card vix-dark ${esc(v.state)}" data-zsym="VIX" style="cursor:pointer">
        <div class="tc-head">
          <span class="tc-label">VIX 波动中枢</span>
          <span class="vh-state">${esc(v.stateLabel)}</span>
        </div>
        <div class="tc-nums-row">
          <span class="tc-big">${v.price}</span>
          <div class="tc-sub-stat">
            <span class="${v.dayPct >= 0 ? 'sc-dn' : 'sc-up'}">日 ${fmtSign(v.dayPct)}</span>
            <span class="muted">5日 ${fmtSign(v.weekPct)}</span>
          </div>
          <button class="vix-coach-cta" data-open-coach="1" type="button">${showCoachCta ? coachCtaLabel : '🔥 问波动教练 ›'}</button>
        </div>
        <div class="vh-bar-wrap">
          <div class="vh-labels"><span>低位 ${v.low60d}</span><span>60日 ${v.percentile60d}% · 1年 ${v.percentile1y}%</span><span>高位 ${v.high60d}</span></div>
          <div class="vh-track"><div class="vh-pin" style="left:${Math.max(3, Math.min(97, v.percentile60d))}%"></div></div>
        </div>
        <div class="vh-meta">
          <span>1年区间 ${v.low1y} – ${v.high1y}</span>
          <span>压缩比 ${v.squeezeRatio}×</span>
        </div>
      </div>
    ` : `<div class="thermo-card vix-dark"><div class="tc-label">VIX 暂无数据</div></div>`;

    const secExpanded = !!S.thermoSectorsOpen;
    $('thermoGrid').innerHTML = `
      <div class="thermo-card ${t.severity === 'extreme' ? 'extreme' : ''}">
        <div class="tc-head">
          <span class="tc-label">昨日自选股票池（${t.totalCount || 0} 只 · ${esc(t.latestDate || '--')}）</span>
          <span class="tc-head-right">
            <span class="muted">${t.upCount || 0} 涨 / ${t.downCount || 0} 跌</span>
            <span class="rarity-pill ${esc(t.severity || 'normal')}" title="按中位数涨跌幅：过去 1 年仅 ${t.extremeDaysInYear ?? '--'} / ${t.tradingDaysInYear || 252} 天达到此幅度（前 ${t.extremePctRank ?? '--'}%）">${sevLabel} · 1年前${t.extremePctRank ?? '--'}%</span>
          </span>
        </div>
        <div class="tc-nums-row">
          <div class="tc-big ${med >= 0 ? 'up' : 'dn'}">${fmtSign(med)}</div>
          <div class="tc-sub-stat">
            <span class="muted">中位数 · 均值 <strong class="${avg >= 0 ? 'sc-up' : 'sc-dn'}">${fmtSign(avg)}</strong></span>
            <span class="muted">1年排位 ${t.extremeDaysInYear ?? '--'}/${t.tradingDaysInYear || 252} 天</span>
          </div>
          <button id="btnToggleThermoSectors" class="btn xs tc-sec-toggle" type="button">${secExpanded ? '收起 9 赛道 ▴' : '9 赛道分布 ▾'}</button>
        </div>
        <div class="breadth-bar">
          <div class="bb-up" style="width:${upW}%"></div>
          <div class="bb-flat" style="width:${flatW}%"></div>
        </div>
        <div class="tc-movers">${moversHtml}</div>
        <div id="tcGroupPillsWrap" class="tc-group-pills${secExpanded ? '' : ' hidden'}">${groupPills}</div>
      </div>

      ${vixCard}
    `;

    $('btnToggleThermoSectors')?.addEventListener('click', () => {
      S.thermoSectorsOpen = !S.thermoSectorsOpen;
      const wrap = $('tcGroupPillsWrap');
      wrap?.classList.toggle('hidden', !S.thermoSectorsOpen);
      const btn = $('btnToggleThermoSectors');
      if (btn) btn.textContent = S.thermoSectorsOpen ? '收起 9 赛道 ▴' : '9 赛道分布 ▾';
    });

    $('thermoGrid').querySelectorAll('[data-open-coach]').forEach((btn) => {
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        openCoachDrawer();
      });
    });
    $('thermoGrid').querySelectorAll('[data-zsym]').forEach((el) => {
      el.addEventListener('click', () => openZoomModal(el.dataset.zsym, 'mtf'));
    });
    renderGlobalMacroStrip();
    renderCatalystRadar();
    syncCoachBadgeAndFreshness();
  }

  function renderGlobalMacroStrip() {
    const box = $('globalMacroStrip');
    if (!box) return;
    const items = S.morningSummary?.globalMacro || [];
    if (!items.length) {
      box.classList.add('hidden');
      return;
    }
    const fmtPx = (v, unit) => {
      if (v == null) return '--';
      const n = Number(v);
      const s = n >= 1000 ? Math.round(n).toLocaleString('en-US') : n.toFixed(2);
      return `${s}${unit || ''}`;
    };
    const shortNames = {
      DXY: 'DXY', US2Y: '2Y', US10Y: '10Y', USDJPY: '日元',
      SSEC: '上证', N225: '日经', KOSPI: '韩国', HSI: '恒生',
    };
    const parts = [];
    let lastGroup = '';
    items.forEach((m) => {
      if (lastGroup && m.group !== lastGroup) {
        parts.push('<span class="gm-sep">|</span>');
      }
      lastGroup = m.group;
      const pct = m.changePct;
      const cls = pct != null ? (pct >= 0 ? 'up' : 'dn') : '';
      const pctTxt = pct != null ? `${pct >= 0 ? '+' : ''}${Number(pct).toFixed(2)}%` : '--';
      const labelTxt = shortNames[m.symbol] || m.name;
      parts.push(`
        <span class="gm-pill" data-zsym="${esc(m.symbol)}" title="点击打开 ${esc(m.name)} (${esc(m.symbol)}) 四联图">
          <span class="gm-name">${esc(labelTxt)}</span>
          <span class="gm-px">${esc(fmtPx(m.lastPrice, m.unit))}</span>
          <span class="gm-chg ${cls}">${esc(pctTxt)}</span>
        </span>
      `);
    });
    box.innerHTML = `<span class="gm-label">🌍 宏观</span>${parts.join('')}`;
    box.classList.remove('hidden');
    box.querySelectorAll('[data-zsym]').forEach((el) => {
      el.addEventListener('click', () => openZoomModal(el.dataset.zsym, 'mtf'));
    });
  }

  function renderCatalystRadar() {
    const box = $('catalystRadar');
    if (!box) return;
    const cat = S.morningSummary?.catalysts;
    if (!cat) {
      box.classList.add('hidden');
      return;
    }
    const bm = cat.bigMove || {};
    const sess = cat.session || {};
    const todayEvs = cat.todayEvents || [];
    const upcoming = cat.upcomingEvents || [];
    const allTimeline = [...todayEvs, ...upcoming].slice(0, 8);
    const expanded = !!S.catalystExpanded;
    const timeline = expanded ? allTimeline : allTimeline.slice(0, 4);
    const hiddenCount = Math.max(0, allTimeline.length - 4);

    const reasonsHtml = (bm.reasons || []).map((r) => `<li>${esc(r)}</li>`).join('');
    const timelineHtml = timeline.length ? timeline.map((ev) => {
      const clickable = ev.symbol ? `data-zsym="${esc(ev.symbol)}" style="cursor:pointer"` : '';
      const isToday = ev.daysAway === 0;
      const dateShort = (ev.event_date || '').slice(5);
      return `
        <div class="cr-ev-chip cat-${esc(ev.category)} ${ev.impact === 'high' ? 'high' : ''} ${isToday ? 'is-today' : ''}" ${clickable} title="${esc(ev.note || ev.title)}">
          <div class="cr-ev-top">
            <span class="cr-ev-when">${esc(ev.countdown || dateShort)}</span>
            <span class="cr-ev-date">${esc(dateShort)}</span>
          </div>
          <div class="cr-ev-title">${esc(ev.icon || '📌')} ${esc(ev.title)}</div>
          <div class="cr-ev-meta">${esc(ev.time_label || ev.categoryLabel || '')}${ev.symbol ? ` · ${esc(ev.symbol)}` : ''}</div>
        </div>
      `;
    }).join('') : `<div class="muted" style="font-size:12px">未来 30 天暂无高影响催化事件</div>`;

    box.className = `catalyst-radar level-${esc(bm.level || 'low')}`;
    box.innerHTML = `
      <div class="cr-head">
        <div class="cr-head-left">
          <span class="cr-badge level-${esc(bm.level || 'low')}">${esc(bm.badge || '🟢 常规波动日')}</span>
          <span class="cr-score" title="综合 VIX 分位、自选股广度极端度、假日半天盘与当日/临近催化计算">大波动 <strong>${bm.score ?? '--'}</strong>/100</span>
          <span class="cr-session kind-${esc(sess.kind || 'regular')}">${esc(sess.label || '')}</span>
        </div>
        <div class="cr-head-acts">
          ${(hiddenCount > 0 || reasonsHtml) ? `<button id="btnCrToggleMore" class="btn xs" type="button">${expanded ? '收起详情 ▴' : `展开详情${hiddenCount > 0 ? ` (+${hiddenCount} 事件)` : ''} ▾`}</button>` : ''}
          <button id="btnCrOpenCal" class="btn xs" type="button">📅 完整日历 ›</button>
        </div>
      </div>
      <div id="crDetailDrawer" class="cr-detail-drawer${expanded ? '' : ' hidden'}">
        <div class="cr-headline">${esc(bm.headline || '')}</div>
        ${reasonsHtml ? `<ul class="cr-reasons">${reasonsHtml}</ul>` : ''}
      </div>
      <div class="cr-timeline">${timelineHtml}</div>
    `;

    $('btnCrToggleMore')?.addEventListener('click', () => {
      S.catalystExpanded = !S.catalystExpanded;
      renderCatalystRadar();
    });
    $('btnCrOpenCal')?.addEventListener('click', () => {
      S.selectedCalDate = S.today;
      switchView('rules');
    });
    box.querySelectorAll('[data-zsym]').forEach((el) => {
      el.addEventListener('click', () => openZoomModal(el.dataset.zsym, 'mtf'));
    });
  }

  function zoomChartRange(c, factor) {
    if (!c) return;
    const ts = c.timeScale();
    const r = ts.getVisibleLogicalRange();
    if (!r) return;
    const span = Math.max(8, r.to - r.from);
    const nextSpan = Math.max(10, Math.min(400, span * factor));
    ts.setVisibleLogicalRange({ from: r.to - nextSpan, to: r.to });
  }

  function resetChartAxes(c, barCount, defaultBars = 68, rightPad = 2) {
    if (!c) return;
    try { c.priceScale('right').applyOptions({ autoScale: true }); } catch {}
    if (barCount > defaultBars + 4) {
      c.timeScale().setVisibleLogicalRange({ from: barCount - defaultBars, to: barCount + rightPad });
    } else {
      c.timeScale().setVisibleLogicalRange({ from: -1, to: barCount + rightPad });
    }
  }

  function mountMiniChart(el, card, interval, chartRegistry) {
    if (!el || el.dataset.mounted === '1') return;
    el.dataset.mounted = '1';
    const bars = card.candles || [];
    if (!bars.length) return;
    const isIntraday = ['5m', '15m', '30m', '1h', '4h'].includes(interval);
    const th = chartThemeOpts(10);
    const c = LightweightCharts.createChart(el, {
      width: el.clientWidth || 295,
      height: el.clientHeight || 195,
      layout: th.layout,
      grid: th.grid,
      crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
      rightPriceScale: {
        borderVisible: true,
        borderColor: th.rightPriceScale.borderColor,
        autoScale: true,
        scaleMargins: { top: 0.08, bottom: 0.08 },
      },
      timeScale: {
        borderVisible: true,
        borderColor: th.timeScale.borderColor,
        timeVisible: isIntraday,
        secondsVisible: false,
        rightOffset: 3,
        tickMarkFormatter: (t, type) => fmtUtc8Tick(t, type, isIntraday),
      },
      ...utc8ChartOpts(isIntraday),
      ...FULL_CHART_INTERACTION,
    });
    const cs = addMainPriceSeries(c, bars, { priceLineVisible: false });
    if (S.morningEma) {
      EMA_LINES.forEach((cfg) => {
        const pts = calcEma(bars, cfg.period);
        if (!pts.length) return;
        const line = c.addLineSeries({
          color: cfg.color,
          lineWidth: cfg.width,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        });
        line.setData(pts);
      });
    }
    resetChartAxes(c, bars.length, 68);
    const ro = new ResizeObserver(() => {
      if (el.clientWidth > 0 && el.clientHeight > 0) {
        c.applyOptions({ width: el.clientWidth, height: el.clientHeight });
      }
    });
    ro.observe(el);
    const entry = { chart: c, series: cs, ro, barCount: bars.length };
    morningChartInstances.push(entry);
    if (chartRegistry && el.dataset.chartkey) {
      chartRegistry[el.dataset.chartkey] = entry;
    }
  }

  function renderMorningSections(chartBundle) {
    destroyMorningCharts();
    const wrap = $('morningSections');
    const sections = chartBundle?.sections || [];
    const iv = chartBundle?.interval || S.morningInterval;
    const gMap = {};
    (S.morningSummary?.thermometer?.groupStats || []).forEach((g) => { gMap[g.id] = g; });

    const cardLookup = {};
    const chartRegistry = {};
    const jumpsEl = $('morningJumps');
    if (jumpsEl && sections.length) {
      jumpsEl.innerHTML = sections.map((sec) => `<a href="#msec-${esc(sec.id)}">${esc(sec.shortTitle || `${sec.step} ${sec.title}`)}</a>`).join('');
    }
    wrap.innerHTML = sections.map((sec, secIdx) => {
      const g = gMap[sec.id];
      const statBadge = g
        ? `<span class="msec-stat ${g.medianPct >= 0 ? 'sc-up' : 'sc-dn'}">分组中位数 ${g.medianPct >= 0 ? '+' : ''}${g.medianPct}% · ${g.upCount}涨/${g.downCount}跌</span>`
        : `<span class="muted">${sec.cards.length} 个标的</span>`;

      const cardsHtml = sec.cards.map((card) => {
        const key = `${sec.id}__${card.symbol}`;
        cardLookup[key] = card;
        const pct = card.dayPct;
        const pctCls = pct === null || pct === undefined ? '' : (pct >= 0 ? 'up' : 'dn');
        const pctTxt = pct === null || pct === undefined ? '--' : `${pct >= 0 ? '+' : ''}${Number(pct).toFixed(2)}%`;
        const posLabel = iv === '1wk' ? '1W' : iv.toUpperCase();
        let bgHtml = '';
        if (iv !== '1wk' && card.wkBg && card.wkBg.posPct !== null && card.wkBg.posPct !== undefined) {
          const wp = card.wkBg.posPct;
          const wkEdgeCls = wp <= 22 ? 'mc-wk-edge low' : (wp >= 78 ? 'mc-wk-edge high' : '');
          const roomTxt = wp <= 25 && card.wkBg.distLowPct != null
            ? `(距底${card.wkBg.distLowPct}%)`
            : (wp >= 75 && card.wkBg.distHighPct != null ? `(距顶${card.wkBg.distHighPct}%)` : '');
          bgHtml = `<span class="${wkEdgeCls}" title="周线静态背景：${card.wkBg.low}–${card.wkBg.high}">W ${wp}%${roomTxt}</span> · `;
        }
        const posTxt = card.posPct !== null && card.posPct !== undefined
          ? `${bgHtml}${posLabel} ${card.posPct}%`
          : '暂无数据';
        const sigBadgesHtml = (card.signalBadges || []).length
          ? `<div class="mc-sig-pills">${card.signalBadges.map((b) => `<span class="mc-sig-pill ${esc(b.tone || '')}">${esc(b.text)}</span>`).join('')}</div>`
          : '';
        return `
          <article class="m-card" data-ckey="${esc(key)}" data-sym="${esc(card.symbol)}">
            <div class="mc-head" data-zsym="${esc(card.symbol)}" title="点击放大查看四联图（1W/4H/15M/5M）">
              <div class="mc-left">
                <div class="mc-sym-row">
                  <span class="mc-sym">${esc(card.symbol)}</span>
                  <span class="mc-subtag">${esc(card.subtag)}</span>
                  ${sigBadgesHtml}
                </div>
                <span class="mc-name">${esc(card.name)}</span>
              </div>
              <div class="mc-right">
                <span class="mc-px">${fmtPrice(card.lastPrice)}</span>
                <span class="mc-pct ${pctCls}">${pctTxt}</span>
              </div>
            </div>
            <div class="mc-chart-wrap" title="滚轮/双指缩放 · 拖动横轴/纵轴可自由拉伸 · 双击坐标轴重置">
              ${card.available
                ? `<div class="mc-chart-el" data-chartkey="${esc(key)}"></div>`
                : `<div class="mc-empty">暂无 ${esc(iv)} K 线数据</div>`}
            </div>
            <div class="mc-foot">
              <span>${posTxt}</span>
              <div class="mc-foot-acts">
                <button class="mc-zoom-btn" data-mzoom="in" data-mkey="${esc(key)}" title="放大 K 线">＋</button>
                <button class="mc-zoom-btn" data-mzoom="out" data-mkey="${esc(key)}" title="缩小 K 线">－</button>
                <button class="mc-zoom-btn" data-mzoom="reset" data-mkey="${esc(key)}" title="重置横纵轴">↺</button>
                <button class="mc-zoom-btn" data-zsym="${esc(card.symbol)}">放大 ⤢</button>
              </div>
            </div>
          </article>
        `;
      }).join('');

      const p = S.todayPlan || {};
      let stepNoteHtml = '';
      if (sec.id === 'indices') {
        stepNoteHtml = `
          <div class="step-note-box">
            <div class="snb-head">
              <span class="snb-title">✎ Step 1 结论 · 大盘定调</span>
              <span class="muted plan-save-hint">${p.step1_note ? '已保存' : '输入自动保存'}</span>
            </div>
            <textarea id="planStep1" class="step-note-in" rows="2" placeholder="看完标普 / 道指 / 纳指 / 黄金 / BTC 的周线与日线，大盘整体处于什么位置？今天大方向偏多、偏空还是震荡？">${esc(p.step1_note || '')}</textarea>
          </div>
        `;
      } else if (sec.id === 'etfs') {
        stepNoteHtml = `
          <div class="step-note-box">
            <div class="snb-head">
              <span class="snb-title">✎ Step 2 结论 · 板块轮动与强弱</span>
              <span class="muted plan-save-hint">${p.step2_note ? '已保存' : '输入自动保存'}</span>
            </div>
            <textarea id="planStep2" class="step-note-in" rows="2" placeholder="对比 SMH / QQQ / BUG / IGV / XBI / UFO / URA / SCHD：网安 vs SaaS 谁强？资金切去防御还是创新药/算力？">${esc(p.step2_note || '')}</textarea>
          </div>
        `;
      } else if (secIdx === sections.length - 1) {
        stepNoteHtml = `
          <div class="step-note-box final-decision">
            <div class="snb-head">
              <span class="snb-title">🎯 Step 3 结论 · 今日交易决策</span>
              <div class="snb-acts">
                <span class="muted plan-save-hint">${(p.step3_note || p.plan_note) ? '已保存' : '输入自动保存'}</span>
                <button id="btnStepCoach" class="btn xs accent" type="button">🔥 问盘前波动教练</button>
                <button id="btnGoAfterReview" class="btn xs" type="button">去写盘后复盘 ›</button>
              </div>
            </div>
            <textarea id="planStep3" class="step-note-in" rows="2" placeholder="写下今天的最终交易决策（哪怕只是 Do Nothing 也是完整计划）：准备做哪一只？15m 等什么信号入场？最大亏损上限是多少？">${esc(p.step3_note || p.plan_note || '')}</textarea>
          </div>
        `;
      }

      return `
        <section class="msec" id="msec-${esc(sec.id)}">
          <div class="msec-head">
            <div class="msec-title-wrap">
              <span class="msec-step">${esc(sec.step)}</span>
              <h3>${esc(sec.title)}</h3>
              <span class="muted">${esc(sec.subtitle)}</span>
            </div>
            ${statBadge}
          </div>
          <div class="mcard-grid">${cardsHtml}</div>
          ${stepNoteHtml}
        </section>
      `;
    }).join('');

    ['planStep1', 'planStep2', 'planStep3'].forEach((id) => {
      const ta = $(id);
      if (!ta) return;
      autoGrowTextarea(ta);
      ta.addEventListener('input', () => {
        autoGrowTextarea(ta);
        if (S.todayPlan) {
          if (id === 'planStep1') S.todayPlan.step1_note = ta.value;
          if (id === 'planStep2') S.todayPlan.step2_note = ta.value;
          if (id === 'planStep3') { S.todayPlan.step3_note = ta.value; S.todayPlan.plan_note = ta.value; }
        }
        schedulePlanSave();
      });
    });
    $('btnStepCoach')?.addEventListener('click', openCoachDrawer);
    $('btnGoAfterReview')?.addEventListener('click', () => openOrCreateEntryForDate(S.today));

    wrap.querySelectorAll('[data-zsym]').forEach((el) => {
      el.addEventListener('click', () => openZoomModal(el.dataset.zsym, 'mtf'));
    });
    wrap.querySelectorAll('[data-mzoom]').forEach((btn) => {
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        const entry = chartRegistry[btn.dataset.mkey];
        if (!entry) return;
        if (btn.dataset.mzoom === 'in') zoomChartRange(entry.chart, 0.7);
        else if (btn.dataset.mzoom === 'out') zoomChartRange(entry.chart, 1.45);
        else resetChartAxes(entry.chart, entry.barCount, 68);
      });
    });

    // 视口懒加载 LightweightCharts，48 张交互图丝滑零卡顿
    morningObserver = new IntersectionObserver((entries) => {
      entries.forEach((ent) => {
        if (!ent.isIntersecting) return;
        const chartEl = ent.target;
        const card = cardLookup[chartEl.dataset.chartkey];
        if (card) mountMiniChart(chartEl, card, iv, chartRegistry);
        morningObserver?.unobserve(chartEl);
      });
    }, { rootMargin: '260px 0px' });

    wrap.querySelectorAll('.mc-chart-el').forEach((el) => morningObserver.observe(el));
    applyAuthUi();
  }

  function morningCacheKey(interval = S.morningInterval) {
    return `${interval}:${S.morningExt ? 'ext' : 'rth'}`;
  }

  async function loadMorningCharts(interval = S.morningInterval, { force = false } = {}) {
    S.morningInterval = interval;
    document.querySelectorAll('#morningIvSeg [data-miv]').forEach((b) => {
      b.classList.toggle('on', b.dataset.miv === interval);
    });
    const ckey = morningCacheKey(interval);
    if (!force && S.morningChartsCache[ckey]) {
      renderMorningSections(S.morningChartsCache[ckey]);
      return;
    }
    $('morningSections').innerHTML = `<div class="morning-skeleton">正在并发加载全部 48 个标的的 <strong>${esc(interval)}</strong> K 线（首次拉取约 3–5 秒，之后本地缓存秒开）…</div>`;
    try {
      const res = await api('GET', `/api/morning/charts?interval=${encodeURIComponent(interval)}&extended=${S.morningExt ? 'true' : 'false'}&force=${force ? 'true' : 'false'}`);
      S.morningChartsCache[ckey] = res;
      renderMorningSections(res);
    } catch (e) {
      $('morningSections').innerHTML = `<div class="morning-skeleton">K 线加载失败：${esc(e.message)}</div>`;
    }
  }

  async function loadMorningDesk({ force = false } = {}) {
    if (force) S.morningChartsCache = {};
    setFreshnessLoading(true);
    let sumErr = null;
    try {
      const sumPromise = api('GET', `/api/morning/summary?force=${force ? 'true' : 'false'}`).then((res) => {
        S.morningSummary = res;
        if (res.plan) S.todayPlan = res.plan;
        if (res.streak) S.planStreak = res.streak;
        syncPlanNavDot();
        renderThermometer();
        return res;
      }).catch((e) => {
        sumErr = e;
        toast(`晨间摘要刷新失败：${e.message}`);
      });
      const chartPromise = loadMorningCharts(S.morningInterval, { force });
      await Promise.all([sumPromise, chartPromise]);
      if (S.morningChartsCache[morningCacheKey()]) {
        renderMorningSections(S.morningChartsCache[morningCacheKey()]);
      }
      S.morningLoaded = true;
      S.lastDeskRefreshAt = Date.now();
    } finally {
      const mf = $('morningFreshness');
      if (mf) mf.classList.remove('loading');
      setFreshnessLoading(false);
      if (sumErr && mf) {
        mf.className = 'fresh-pill err';
        mf.textContent = `✕ 刷新失败：${sumErr.message} · 点此重试`;
      } else if (force && S.morningSummary) {
        const info = computeFreshnessInfo(S.morningSummary);
        toast(`全盘数据已更新（Last updated: ${info.shortTime}）✓`);
      }
    }
  }

  // ---------- Zoom Modal: Default 4-Timeframe Top-Down Workspace + Single-Chart Pin Mode ----------
  function destroyMtfCharts() {
    mtfCharts.forEach((item) => {
      try { item.chart.remove(); } catch {}
    });
    mtfCharts = [];
  }

  function closeZoomModal() {
    $('zoomModal').classList.add('hidden');
    destroyMtfCharts();
    if (zoomChart) {
      try { zoomChart.remove(); } catch {}
      zoomChart = null;
      zoomCandleSeries = null;
      zoomEmaSeriesList = [];
    }
  }

  function renderMtfPlanBar(plan) {
    const bar = $('mtfPlanBar');
    if (!bar) return;
    if (!plan) {
      bar.classList.add('hidden');
      bar.innerHTML = '';
      return;
    }
    bar.classList.remove('hidden');
    const isLong = plan.side === 'long';
    const entryTxt = plan.entryLow !== plan.entryHigh
      ? `${fmtPrice(plan.entryLow)} – ${fmtPrice(plan.entryHigh)}`
      : fmtPrice(plan.entry);
    bar.innerHTML = `
      <div class="mtf-plan-top">
        <span class="mtf-side-tag ${isLong ? 'long' : 'short'}">${isLong ? '▲ 做多方案' : '▼ 做空方案'}</span>
        <span class="mtf-kv entry">Entry <b>${esc(entryTxt)}</b></span>
        <span class="mtf-kv sl">SL <b>${fmtPrice(plan.sl)}</b> (${plan.slPct > 0 ? '+' : ''}${plan.slPct}%)</span>
        <span class="mtf-kv tp">TP1 <b>${fmtPrice(plan.tp1)}</b> (${plan.tp1Pct > 0 ? '+' : ''}${plan.tp1Pct}% · ${plan.rr1}R)</span>
        <span class="mtf-kv tp">TP2 <b>${fmtPrice(plan.tp2)}</b> (${plan.tp2Pct > 0 ? '+' : ''}${plan.tp2Pct}% · ${plan.rr2}R)</span>
        <span class="mtf-kv rr">综合 ${plan.blendedRR}R</span>
      </div>
      <div class="mtf-plan-reasons">
        <span><b>Entry 依据：</b>${esc(plan.entryReason || '')}</span>
        <span><b>SL 依据：</b>${esc(plan.slReason || '')}</span>
        <span><b>TP 依据：</b>${esc(plan.tpReason || '')}</span>
      </div>
    `;
  }

  async function renderMtfModal(symbol, side = S.zoomSide) {
    const card = document.querySelector('#zoomModal .zoom-card');
    const grid = $('mtfGrid');
    const singleEl = $('zoomChartEl');
    const pinBar = $('zoomPinBar');
    const sideSeg = $('zoomSideSeg');
    const planBar = $('mtfPlanBar');

    if (card) card.classList.add('mtf-mode');
    singleEl.classList.add('hidden');
    pinBar.classList.add('hidden');
    if (sideSeg) sideSeg.classList.remove('hidden');
    grid.classList.remove('hidden');

    if (zoomChart) {
      try { zoomChart.remove(); } catch {}
      zoomChart = null;
    }
    destroyMtfCharts();
    grid.innerHTML = `<div class="mtf-loading">正在加载 ${esc(symbol)} 四级别联图（1W · 4H · 15M · 5M）与结构分析…</div>`;
    if (planBar) { planBar.classList.add('hidden'); planBar.innerHTML = ''; }

    try {
      const data = await api(
        'GET',
        `/api/analysis/mtf?symbol=${encodeURIComponent(symbol)}&extended=${S.morningExt ? 'true' : 'false'}&side=${encodeURIComponent(side || 'auto')}`,
      );
      $('zoomSym').textContent = data.symbol;
      $('zoomName').textContent = data.label || '';
      $('zoomPrice').textContent = data.lastPrice != null ? fmtPrice(data.lastPrice) : '--';
      const chg = Number(data.changePct || 0);
      const sign = chg >= 0 ? '+' : '';
      $('zoomPct').textContent = `${sign}${chg.toFixed(2)}%`;
      $('zoomPct').className = `chg-tag ${chg >= 0 ? 'sc-up' : 'sc-dn'}`;

      const plan = data.plan;
      if (plan) {
        S.zoomSide = plan.side;
        document.querySelectorAll('#zoomSideSeg [data-zside]').forEach((b) => {
          b.classList.toggle('on', b.dataset.zside === plan.side);
        });
      }
      renderMtfPlanBar(plan);

      const order = ['1wk', '4h', '15m', '5m'];
      $('btnMtfMacd')?.classList.remove('hidden');
      $('btnMtfMacd')?.classList.toggle('on', S.mtfShowMacd);
      grid.innerHTML = order.map((iv) => {
        const f = (data.frames || {})[iv] || {};
        const a = f.analysis || {};
        const isMacro = iv === '1wk' || iv === '4h';
        let badgesHtml = '';
        if (isMacro) {
          const posCls = a.positionPct >= 70 ? 'bear' : (a.positionPct <= 30 ? 'bull' : '');
          const regCls = a.bias === 'bullish' ? 'bull' : (a.bias === 'bearish' ? 'bear' : '');
          badgesHtml = `
            <span class="mtf-badge ${posCls}">${esc(a.positionLabel || '--')} ${a.positionPct ?? '--'}%</span>
            <span class="mtf-badge ${regCls}">${esc(a.regimeLabel || '--')}</span>
          `;
          if (iv === '1wk' && a.distLowPct != null && a.positionPct <= 30) {
            badgesHtml += `<span class="mtf-badge bull">距大低 ${a.distLowPct}%</span>`;
          } else if (iv === '1wk' && a.distHighPct != null && a.positionPct >= 70) {
            badgesHtml += `<span class="mtf-badge bear">距大高 ${a.distHighPct}%</span>`;
          }
          if (iv === '4h' && (a.wicks || []).length) {
            const lw = a.wicks[a.wicks.length - 1];
            badgesHtml += `<span class="mtf-badge ${lw.bias === 'short' ? 'bear' : 'bull'}">${esc(lw.label)}</span>`;
          }
          if (iv === '4h' && a.fade) {
            badgesHtml += `<span class="mtf-badge ${a.fade.bias === 'short' ? 'bear' : 'bull'}">${esc(a.fade.label)}</span>`;
          }
        } else {
          const pat = a.pattern;
          badgesHtml = pat
            ? `<span class="mtf-badge pat">✦ ${esc(pat.name)}</span>`
            : `<span class="mtf-badge muted">暂无明显经典形态</span>`;
          if (iv === '15m' && (a.wicks || []).length) {
            const lw = a.wicks[a.wicks.length - 1];
            badgesHtml += `<span class="mtf-badge ${lw.bias === 'short' ? 'bear' : 'bull'}">🎯 ${esc(lw.label)}</span>`;
          }
          if (iv === '15m' && a.fade) {
            badgesHtml += `<span class="mtf-badge ${a.fade.bias === 'short' ? 'bear' : 'bull'}">${esc(a.fade.label)}</span>`;
          }
          if (plan) {
            badgesHtml += `<span class="mtf-badge ${plan.side === 'long' ? 'bull' : 'bear'}">已标 Entry / SL / TP</span>`;
          }
        }
        const subParts = [];
        if (isMacro) {
          subParts.push(a.summary || '');
          if (a.fade && a.fade.detail) subParts.push(a.fade.detail);
        } else {
          subParts.push(a.pattern ? a.pattern.description : `15m/5m 区间 ${a.rangeLow ?? '--'} – ${a.rangeHigh ?? '--'} · ${a.regimeLabel || ''}`);
          if (a.fade && a.fade.detail) subParts.push(a.fade.detail);
        }
        const subText = subParts.filter(Boolean).join(' ｜ ');
        const showMacdPane = S.mtfShowMacd && (iv === '4h' || iv === '15m');
        return `
          <div class="mtf-pane">
            <div class="mtf-pane-head">
              <div class="mtf-pane-row">
                <div class="mtf-pane-title">
                  <span>${esc(f.title || iv)}</span>
                  ${badgesHtml}
                </div>
                <button class="btn xs" data-mtf-expand="${esc(iv)}" title="切到单图大图并支持 K 线打点">单图 ↗</button>
              </div>
              <div class="mtf-pane-sub" title="${esc(subText)}">${esc(subText)}</div>
            </div>
            <div class="mtf-pane-chart" id="mtfChart_${esc(iv)}"></div>
            ${showMacdPane ? `<div class="mtf-macd-chart" id="mtfMacd_${esc(iv)}"></div>` : ''}
          </div>
        `;
      }).join('');

      grid.querySelectorAll('[data-mtf-expand]').forEach((btn) => {
        btn.addEventListener('click', () => openZoomModal(data.symbol, btn.dataset.mtfExpand));
      });

      order.forEach((iv) => {
        const f = (data.frames || {})[iv];
        const container = $(`mtfChart_${iv}`);
        if (!f || !container) return;
        const bars = f.candles || [];
        if (!bars.length) {
          container.innerHTML = `<div class="mc-empty">${esc(f.error || '暂无该周期 K 线数据')}</div>`;
          return;
        }
        const a = f.analysis || {};
        const isIntraday = iv !== '1wk';
        const rightPad = (iv === '15m' || iv === '5m') ? 24 : (iv === '4h' ? 16 : 12);
        const th = chartThemeOpts(11);
        const chartHeight = container.clientHeight || 340;
        const chart = LightweightCharts.createChart(container, {
          width: container.clientWidth || 700,
          height: chartHeight,
          layout: th.layout,
          grid: th.grid,
          crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
          rightPriceScale: {
            borderColor: th.rightPriceScale.borderColor,
            borderVisible: true,
            autoScale: true,
            minimumWidth: 74,
            scaleMargins: { top: 0.05, bottom: 0.06 },
          },
          timeScale: {
            borderColor: th.timeScale.borderColor,
            borderVisible: true,
            timeVisible: isIntraday,
            secondsVisible: false,
            rightOffset: rightPad,
            tickMarkFormatter: (t, type) => fmtUtc8Tick(t, type, isIntraday),
          },
          ...utc8ChartOpts(isIntraday),
          ...FULL_CHART_INTERACTION,
        });
        const seriesExtra = {};
        if ((iv === '15m' || iv === '5m') && plan) {
          const planVals = iv === '15m'
            ? [plan.sl, plan.entry, plan.tp1, plan.tp2]
            : [plan.sl, plan.entry, plan.tp1];
          seriesExtra.autoscaleInfoProvider = (original) => {
            const res = original();
            if (!res || !res.priceRange) return res;
            return {
              priceRange: {
                minValue: Math.min(res.priceRange.minValue, ...planVals),
                maxValue: Math.max(res.priceRange.maxValue, ...planVals),
              },
              margins: res.margins,
            };
          };
        }
        const series = addMainPriceSeries(chart, bars, seriesExtra);

        EMA_LINES.forEach((cfg) => {
          const pts = calcEma(bars, cfg.period);
          if (!pts.length) return;
          const ls = chart.addLineSeries({
            color: cfg.color,
            lineWidth: cfg.width,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
          });
          ls.setData(pts);
        });

        const barTimeSet = new Set(bars.map((b) => b.time));
        const markers = [];

        if (iv === '1wk' || iv === '4h') {
          const hiTitle = iv === '1wk' ? '周线大高' : '4H中高';
          const loTitle = iv === '1wk' ? '周线大低' : '4H中低';
          if (a.rangeHigh != null) {
            series.createPriceLine({
              price: a.rangeHigh,
              color: '#dc2626',
              lineWidth: 1,
              lineStyle: LightweightCharts.LineStyle.Dashed,
              axisLabelVisible: true,
              title: `${hiTitle} ${fmtPrice(a.rangeHigh)}`,
            });
            if (a.rangeHighTime && barTimeSet.has(a.rangeHighTime)) {
              markers.push({ time: a.rangeHighTime, position: 'aboveBar', color: '#dc2626', shape: 'arrowDown', text: `${hiTitle} ${fmtPrice(a.rangeHigh)}` });
            }
          }
          if (a.rangeLow != null) {
            series.createPriceLine({
              price: a.rangeLow,
              color: '#16a34a',
              lineWidth: 1,
              lineStyle: LightweightCharts.LineStyle.Dashed,
              axisLabelVisible: true,
              title: `${loTitle} ${fmtPrice(a.rangeLow)}`,
            });
            if (a.rangeLowTime && barTimeSet.has(a.rangeLowTime)) {
              markers.push({ time: a.rangeLowTime, position: 'belowBar', color: '#16a34a', shape: 'arrowUp', text: `${loTitle} ${fmtPrice(a.rangeLow)}` });
            }
          }
        } else {
          // 15M & 5M: 标注经典形态（有才标）+ Entry / SL / TP1 / TP2
          const pat = a.pattern;
          if (pat && Array.isArray(pat.points)) {
            pat.points.forEach((pt) => {
              if (barTimeSet.has(pt.time)) {
                markers.push({
                  time: pt.time,
                  position: pt.pos || 'belowBar',
                  color: '#9333ea',
                  shape: pt.pos === 'aboveBar' ? 'arrowDown' : 'arrowUp',
                  text: `${pt.label} ${fmtPrice(pt.price)}`,
                });
              }
            });
            if (pat.neckline != null) {
              series.createPriceLine({
                price: pat.neckline,
                color: '#9333ea',
                lineWidth: 1,
                lineStyle: LightweightCharts.LineStyle.Dotted,
                axisLabelVisible: true,
                title: `${pat.name}颈线`,
              });
            }
          }
          if (plan) {
            series.createPriceLine({
              price: plan.entry,
              color: '#2563eb',
              lineWidth: 2,
              lineStyle: LightweightCharts.LineStyle.Solid,
              axisLabelVisible: true,
              title: `Entry ${fmtPrice(plan.entry)}`,
            });
            series.createPriceLine({
              price: plan.sl,
              color: '#dc2626',
              lineWidth: 2,
              lineStyle: LightweightCharts.LineStyle.Dashed,
              axisLabelVisible: true,
              title: `SL ${plan.slPct}%`,
            });
            series.createPriceLine({
              price: plan.tp1,
              color: '#16a34a',
              lineWidth: 1,
              lineStyle: LightweightCharts.LineStyle.Dashed,
              axisLabelVisible: true,
              title: `TP1 ${plan.tp1Pct > 0 ? '+' : ''}${plan.tp1Pct}%`,
            });
            series.createPriceLine({
              price: plan.tp2,
              color: '#059669',
              lineWidth: 2,
              lineStyle: LightweightCharts.LineStyle.Solid,
              axisLabelVisible: true,
              title: `TP2 ${plan.tp2Pct > 0 ? '+' : ''}${plan.tp2Pct}%`,
            });
          }
        }

        // 在 4H 与 15M 标出有效长影线回收、大尺寸吞没 + 抛物线减速/MACD 背离拐点
        if ((iv === '4h' || iv === '15m') && Array.isArray(a.wicks)) {
          a.wicks.forEach((w) => {
            if (!barTimeSet.has(w.time)) return;
            const isShort = w.bias === 'short';
            const isEngulf = String(w.kind || '').includes('engulf');
            const lbl = isEngulf
              ? (isShort ? `看跌吞没 ${fmtPrice(w.high)}` : `看涨吞没 ${fmtPrice(w.low)}`)
              : (isShort ? `长上影 ${fmtPrice(w.high)}` : `长下影 ${fmtPrice(w.low)}`);
            markers.push({
              time: w.time,
              position: isShort ? 'aboveBar' : 'belowBar',
              color: isShort ? '#ea580c' : '#0d9488',
              shape: isShort ? 'arrowDown' : 'arrowUp',
              text: lbl,
            });
          });
        }
        if ((iv === '4h' || iv === '15m') && a.fade && barTimeSet.has(a.fade.time)) {
          const isShort = a.fade.bias === 'short';
          markers.push({
            time: a.fade.time,
            position: isShort ? 'aboveBar' : 'belowBar',
            color: '#9333ea',
            shape: 'circle',
            text: a.fade.label,
          });
        }

        if (markers.length) {
          markers.sort((x, y) => x.time - y.time);
          series.setMarkers(markers);
        }

        const defaultVisible = iv === '1wk' ? 80 : (iv === '4h' ? 76 : (iv === '15m' ? 96 : 88));
        resetChartAxes(chart, bars.length, defaultVisible, rightPad);
        mtfCharts.push({ chart, series, count: bars.length, visible: defaultVisible, rightPad });

        // 可选同步 MACD 副图（与主图 1:1 时间轴逻辑区间锁死，右侧留白与 K 线终点精确对齐）
        if (S.mtfShowMacd && (iv === '4h' || iv === '15m')) {
          const mEl = $(`mtfMacd_${iv}`);
          const mData = f.macd || [];
          if (mEl && mData.length) {
            const mByTime = new Map(mData.map((p) => [p.time, p]));
            const histAligned = bars.map((b) => {
              const p = mByTime.get(b.time);
              if (!p) return { time: b.time };
              return {
                time: b.time,
                value: p.hist,
                color: p.hist >= 0 ? 'rgba(34,197,94,0.72)' : 'rgba(239,68,68,0.72)',
              };
            });
            const difAligned = bars.map((b) => {
              const p = mByTime.get(b.time);
              return p ? { time: b.time, value: p.dif } : { time: b.time };
            });
            const deaAligned = bars.map((b) => {
              const p = mByTime.get(b.time);
              return p ? { time: b.time, value: p.dea } : { time: b.time };
            });

            const mChart = LightweightCharts.createChart(mEl, {
              width: mEl.clientWidth || 700,
              height: mEl.clientHeight || 136,
              layout: th.layout,
              grid: th.grid,
              crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
              rightPriceScale: {
                borderColor: th.rightPriceScale.borderColor,
                borderVisible: true,
                autoScale: true,
                minimumWidth: 74,
                scaleMargins: { top: 0.08, bottom: 0.08 },
              },
              timeScale: {
                borderColor: th.timeScale.borderColor,
                borderVisible: true,
                timeVisible: true,
                secondsVisible: false,
                rightOffset: rightPad,
                tickMarkFormatter: (t, type) => fmtUtc8Tick(t, type, true),
              },
              ...utc8ChartOpts(true),
              handleScroll: false,
              handleScale: false,
            });
            const hSeries = mChart.addHistogramSeries({ priceLineVisible: false, lastValueVisible: false });
            hSeries.setData(histAligned);
            const difS = mChart.addLineSeries({ color: '#3b82f6', lineWidth: 1.6, priceLineVisible: false, lastValueVisible: false });
            difS.setData(difAligned);
            const deaS = mChart.addLineSeries({ color: '#f59e0b', lineWidth: 1.6, priceLineVisible: false, lastValueVisible: false });
            deaS.setData(deaAligned);
            const syncLogical = (lr) => {
              const range = lr || chart.timeScale().getVisibleLogicalRange();
              if (range) {
                try { mChart.timeScale().setVisibleLogicalRange(range); } catch {}
              }
            };
            chart.timeScale().subscribeVisibleLogicalRangeChange(syncLogical);
            syncLogical();
            mtfCharts.push({ chart: mChart, series: null, count: bars.length, visible: defaultVisible, rightPad, isMacd: true });
          }
        }
      });
    } catch (e) {
      grid.innerHTML = `<div class="mc-empty">加载 ${esc(symbol)} 四级别联图失败：${esc(e.message)}</div>`;
    }
  }

  async function openZoomModal(symbol, interval = 'mtf') {
    const mode = interval || 'mtf';
    if (S.zoomSymbol !== symbol) {
      S.zoomSide = 'auto';
    }
    S.zoomSymbol = symbol;
    S.zoomInterval = mode;
    $('zoomModal').classList.remove('hidden');
    $('zoomSym').textContent = symbol;
    $('zoomName').textContent = '加载中…';
    $('zoomPrice').textContent = '--';
    $('zoomPct').textContent = '--';
    document.querySelectorAll('#zoomIvSeg [data-ziv]').forEach((b) => {
      b.classList.toggle('on', b.dataset.ziv === mode);
    });

    if (mode === 'mtf') {
      await renderMtfModal(symbol, S.zoomSide);
      return;
    }

    const card = document.querySelector('#zoomModal .zoom-card');
    if (card) card.classList.remove('mtf-mode');
    $('mtfGrid').classList.add('hidden');
    $('mtfPlanBar').classList.add('hidden');
    $('zoomSideSeg')?.classList.add('hidden');
    $('btnMtfMacd')?.classList.add('hidden');
    $('zoomChartEl').classList.remove('hidden');
    $('zoomPinBar').classList.toggle('hidden', !S.canEdit);
    destroyMtfCharts();

    const el = $('zoomChartEl');
    if (zoomChart) {
      try { zoomChart.remove(); } catch {}
      zoomChart = null;
    }
    el.innerHTML = '';
    try {
      const data = await api('GET', `/api/candles?symbol=${encodeURIComponent(symbol)}&interval=${encodeURIComponent(mode)}&extended=${S.morningExt ? 'true' : 'false'}`);
      $('zoomSym').textContent = data.symbol;
      $('zoomName').textContent = data.label || '';
      $('zoomPrice').textContent = fmtPrice(data.lastPrice);
      const sign = data.changePct >= 0 ? '+' : '';
      $('zoomPct').textContent = `${sign}${data.changePct}%`;
      $('zoomPct').className = `chg-tag ${data.changePct >= 0 ? 'sc-up' : 'sc-dn'}`;

      const isIntraday = ['5m', '15m', '30m', '1h', '4h'].includes(mode);
      const th = chartThemeOpts(11);
      zoomChart = LightweightCharts.createChart(el, {
        width: el.clientWidth || 880,
        height: 480,
        layout: th.layout,
        grid: th.grid,
        crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
        rightPriceScale: {
          borderColor: th.rightPriceScale.borderColor,
          borderVisible: true,
          autoScale: true,
          scaleMargins: { top: 0.06, bottom: 0.07 },
        },
        timeScale: {
          borderColor: th.timeScale.borderColor,
          borderVisible: true,
          timeVisible: isIntraday,
          secondsVisible: false,
          rightOffset: 14,
          tickMarkFormatter: (t, type) => fmtUtc8Tick(t, type, isIntraday),
        },
        ...utc8ChartOpts(isIntraday),
        ...FULL_CHART_INTERACTION,
      });
      const bars = data.candles || [];
      zoomCandleSeries = addMainPriceSeries(zoomChart, bars);
      zoomEmaSeriesList = [];
      EMA_LINES.forEach((cfg) => {
        const pts = calcEma(bars, cfg.period);
        if (!pts.length) return;
        const s = zoomChart.addLineSeries({
          color: cfg.color,
          lineWidth: cfg.width + 0.2,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        });
        s.setData(pts);
        zoomEmaSeriesList.push(s);
      });
      S.zoomBarCount = bars.length;
      zoomCandles = bars;
      renderZoomMarkers();
      zoomChart.subscribeClick(async (param) => {
        if (!S.canEdit) return;
        if (!param || !param.time || !zoomCandles.length) return;
        const ts = Number(param.time);
        const bar = zoomCandles.find((c) => c.time === ts);
        if (!bar) return;
        const entry = await ensureEntryForCurrentChart();
        const defaultNote = S.pinKind === 'missed'
          ? `在 ${bar.close} 看到信号但没下单`
          : (S.pinKind === 'mistake' ? `在 ${bar.close} 违背纪律` : '');
        try {
          const res = await api('POST', `/api/entries/${entry.id}/markers`, {
            kind: S.pinKind, ts, price: bar.close, note: defaultNote,
          });
          replaceEntry(res.entry);
          S.stats = res.stats;
          renderZoomMarkers();
          renderEntryList();
          toast(`已打点：${KIND_META[S.pinKind].text} @ ${bar.close}`);
        } catch (e) {
          toast(`打点失败：${e.message}`);
        }
      });
      resetChartAxes(zoomChart, bars.length, 100, 14);
    } catch (e) {
      el.innerHTML = `<div class="mc-empty">加载 ${esc(symbol)} (${esc(mode)}) 失败：${esc(e.message)}</div>`;
    }
  }

  function renderZoomMarkers() {
    if (!zoomCandleSeries) return;
    zoomPriceLines.forEach((pl) => { try { zoomCandleSeries.removePriceLine(pl); } catch {} });
    zoomPriceLines = [];
    const cur = activeEntry();
    const markers = (cur && cur.markers) ? cur.markers : [];
    const sorted = [...markers].sort((a, b) => a.ts - b.ts);
    const barTimes = new Set(zoomCandles.map((c) => c.time));
    const visible = sorted.filter((m) => barTimes.has(m.ts));
    zoomCandleSeries.setMarkers(visible.map((m) => {
      const meta = KIND_META[m.kind] || KIND_META.missed;
      return { time: m.ts, position: meta.pos, color: meta.color, shape: meta.shape, text: meta.text };
    }));
    visible.forEach((m) => {
      const meta = KIND_META[m.kind] || KIND_META.missed;
      zoomPriceLines.push(zoomCandleSeries.createPriceLine({
        price: m.price,
        color: meta.color,
        lineWidth: 1,
        lineStyle: LightweightCharts.LineStyle.Dashed,
        axisLabelVisible: true,
        title: meta.text,
      }));
    });
    const cntEl = $('zoomMarkerCount');
    if (cntEl) cntEl.textContent = visible.length ? `当前图 ${visible.length} 个锚点` : '';
  }

  // ---------- Tab 3: Monthly Daily Package Calendar ----------
  async function openOrCreateEntryForDate(dateStr) {
    const existing = S.entries.find((e) => e.trade_date === dateStr);
    if (existing) {
      S.activeEntryId = existing.id;
      renderEntryList();
      switchView('journal');
      return;
    }
    const res = await api('POST', '/api/entries', {
      trade_date: dateStr,
      symbol: 'SPX',
      interval: '15m',
      title: `${dateStr} 盘后复盘`,
    });
    S.entries.unshift(res.entry);
    S.activeEntryId = res.entry.id;
    S.stats = res.stats;
    renderEntryList();
    switchView('journal');
    setDictationCollapsed(false);
    $('edRaw')?.focus();
  }

  function shiftMonth(ym, delta) {
    const [y, m] = ym.split('-').map(Number);
    const d = new Date(y, m - 1 + delta, 1);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
  }

  async function loadCalendarMonth(ym) {
    S.calMonth = ym || (S.today ? S.today.slice(0, 7) : new Date().toISOString().slice(0, 7));
    const [y, m] = S.calMonth.split('-');
    $('calMonthLabel').textContent = `${y} 年 ${Number(m)} 月`;
    try {
      const res = await api('GET', `/api/calendar?month=${encodeURIComponent(S.calMonth)}`);
      S.calDays = res.days || {};
      renderCalendarGrid();
      const datesWithData = Object.keys(S.calDays).sort();
      if (!S.selectedCalDate || !S.selectedCalDate.startsWith(S.calMonth)) {
        if (S.today && S.today.startsWith(S.calMonth)) S.selectedCalDate = S.today;
        else if (datesWithData.length) S.selectedCalDate = datesWithData[datesWithData.length - 1];
        else S.selectedCalDate = `${S.calMonth}-01`;
      }
      renderCalendarGrid();
      renderPackageDetail(S.selectedCalDate);
    } catch (e) {
      $('calendarGrid').innerHTML = `<div class="muted" style="grid-column:1/-1;padding:16px">日历加载失败：${esc(e.message)}</div>`;
    }
  }

  function pnlToneClass(txt, numVal = null) {
    if (numVal !== null && numVal !== undefined && !Number.isNaN(Number(numVal))) {
      if (Number(numVal) > 0) return 'pos';
      if (Number(numVal) < 0) return 'neg';
      return 'neu';
    }
    const s = String(txt || '').trim();
    if (!s) return 'neu';
    if (s.startsWith('+') || /\+\s*[\d$]/.test(s)) return 'pos';
    if (s.startsWith('-') || /-\s*[\d$]/.test(s)) return 'neg';
    return 'neu';
  }

  function openBriefingOrReview(dateStr, mode = 'daily', version = 'machine') {
    S.briefingDate = dateStr || S.latestTradingDate || S.today;
    S.briefingMode = mode;
    S.briefingVersion = version;
    S.briefingEditing = false;
    switchView('briefing');
    if (mode === 'review') {
      loadReviewDate(S.briefingDate, false);
    } else {
      loadBriefingDate(S.briefingDate, false);
    }
  }

  function renderCalendarGrid() {
    const grid = $('calendarGrid');
    if (!grid || !S.calMonth) return;
    const [y, m] = S.calMonth.split('-').map(Number);
    const firstDow = (new Date(y, m - 1, 1).getDay() + 6) % 7; // Mon=0..Sun=6
    const daysInMonth = new Date(y, m, 0).getDate();
    const cells = [];
    for (let i = 0; i < firstDow; i += 1) {
      cells.push(`<div class="cal-cell empty"></div>`);
    }
    for (let day = 1; day <= daysInMonth; day += 1) {
      const dstr = `${y}-${String(m).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
      const pkg = S.calDays?.[dstr];
      const isToday = dstr === S.today;
      const isSel = dstr === S.selectedCalDate;
      const dots = [];
      if (pkg?.hasPlan || pkg?.hasBriefing) dots.push(`<span class="cc-dot plan" title="有当日早报 / 交易计划"></span>`);
      if (pkg?.hasReview || pkg?.hasReviewDoc) dots.push(`<span class="cc-dot ${esc(pkg.primaryOutcome || 'review')}" title="有当日复盘"></span>`);

      // 状态与 PnL 标签行：早报/人工计划 + 复盘 + 实盘/系统 PnL
      const badges = [];
      if (pkg?.hasHumanPlan) {
        badges.push(`<span class="cc-tag plan-human" title="已写人工调整版交易计划">人工计划</span>`);
      } else if (pkg?.hasBriefing || pkg?.hasPlan) {
        badges.push(`<span class="cc-tag plan" title="有当日早报/计划">早报</span>`);
      }
      if (pkg?.hasReviewDoc || pkg?.hasReview) {
        badges.push(`<span class="cc-tag rev" title="${pkg?.hasManualReview ? '含自动复盘 + 手动复盘' : '含当日系统复盘'}">${pkg?.hasManualReview ? '复盘✓' : '复盘'}</span>`);
      }

      const pnlPills = [];
      if (pkg?.actualPnl) {
        const tone = pnlToneClass(pkg.actualPnl);
        pnlPills.push(`<span class="cc-pnl ${tone}" title="实盘 Actual P&L">实盘 ${esc(pkg.actualPnl)}</span>`);
      }
      if (pkg?.sysNetR !== null && pkg?.sysNetR !== undefined) {
        const rNum = Number(pkg.sysNetR);
        const rStr = `${rNum >= 0 ? '+' : ''}${rNum.toFixed(1)}R`;
        const tone = pnlToneClass('', rNum);
        pnlPills.push(`<span class="cc-pnl sys ${tone}" title="系统 24h Hypothetical P&L (${pkg.sysTotal || 0} 笔, 胜率 ${pkg.sysWinRate || 0}%)">系统 ${rStr}</span>`);
      }

      const evs = pkg?.events || [];
      const evHtml = evs.slice(0, 2).map((ev) => {
        const shortT = ev.title.replace(/（.*?）/g, '').slice(0, 14);
        return `<div class="cc-ev-pill cat-${esc(ev.category)}" title="${esc(ev.title)}${ev.note ? ' — ' + ev.note : ''}">${esc(ev.icon || '📌')} ${esc(shortT)}</div>`;
      }).join('') + (evs.length > 2 ? `<div class="cc-ev-more">+${evs.length - 2} 项</div>` : '');
      const hasHighEv = pkg?.highImpactEvent;
      const hasPkg = Boolean(pkg?.hasPlan || pkg?.hasBriefing || pkg?.hasReview || pkg?.hasReviewDoc);
      cells.push(`
        <div class="cal-cell ${isToday ? 'today' : ''} ${isSel ? 'selected' : ''} ${hasPkg ? 'has-pkg' : ''} ${hasHighEv ? 'has-catalyst' : ''}" data-cdate="${dstr}">
          <div class="cc-top">
            <span class="cc-day">${day}</span>
            <span class="cc-dots">${dots.join('')}</span>
          </div>
          ${badges.length ? `<div class="cc-badges">${badges.join('')}</div>` : ''}
          ${pnlPills.length ? `<div class="cc-pnls">${pnlPills.join('')}</div>` : ''}
          ${evHtml ? `<div class="cc-evs">${evHtml}</div>` : ''}
        </div>
      `);
    }
    grid.innerHTML = cells.join('');
    grid.querySelectorAll('[data-cdate]').forEach((el) => {
      el.addEventListener('click', () => {
        S.selectedCalDate = el.dataset.cdate;
        renderCalendarGrid();
        renderPackageDetail(S.selectedCalDate);
      });
    });
  }

  function renderPackageDetail(dstr) {
    const box = $('pkgDetail');
    if (!box) return;
    const pkg = S.calDays?.[dstr];
    const plan = pkg?.plan;
    const bf = pkg?.briefing;
    const rv = pkg?.review;
    const entries = pkg?.entries || [];
    const evs = pkg?.events || [];
    const ms = pkg?.marketSnapshot || {};

    const sysOv = rv?.overall || {};
    const hasSysStats = Number(sysOv.total || 0) > 0;
    const sysR = hasSysStats ? `${Number(sysOv.netR) >= 0 ? '+' : ''}${Number(sysOv.netR).toFixed(1)}R` : '--';
    const sysPct = hasSysStats ? `${Number(sysOv.netPct) >= 0 ? '+' : ''}${Number(sysOv.netPct).toFixed(2)}%` : '';
    const sysTone = hasSysStats ? pnlToneClass('', sysOv.netR) : 'neu';
    const actualPnl = pkg?.actualPnl || '';
    const actualTrades = pkg?.actualTrades;
    const actualTone = pnlToneClass(actualPnl);

    const mktChips = [];
    if (ms.vixPrice !== undefined) mktChips.push(`VIX ${ms.vixPrice}`);
    if (ms.medianPct !== undefined) mktChips.push(`自选中位数 ${Number(ms.medianPct) >= 0 ? '+' : ''}${Number(ms.medianPct).toFixed(2)}%`);
    if (ms.extremeDaysInYear && ms.tradingDaysInYear) mktChips.push(`1年排位 ${ms.extremeDaysInYear}/${ms.tradingDaysInYear}天`);

    const eventsHtml = evs.length ? evs.map((ev) => `
      <div class="pkg-event-card cat-${esc(ev.category)}">
        <div class="pkg-ev-top">
          <strong>${esc(ev.icon || '📌')} ${esc(ev.title)}</strong>
          <div class="pkg-ev-acts">
            ${ev.impact === 'high' ? '<span class="ev-imp high">高波动</span>' : (ev.impact === 'medium' ? '<span class="ev-imp med">中影响</span>' : '')}
            ${ev.symbol ? `<button class="btn xs" data-ev-sym="${esc(ev.symbol)}" type="button">${esc(ev.symbol)} 图 ›</button>` : ''}
            ${ev.editable && ev.db_id ? `<button class="btn xs danger-ghost" data-del-ev="${ev.db_id}" type="button">删</button>` : ''}
          </div>
        </div>
        ${ev.time_label ? `<div class="pkg-ev-time">🕒 ${esc(ev.time_label)} · ${esc(ev.categoryLabel || '')}</div>` : ''}
        ${ev.note ? `<div class="pkg-ev-note">${esc(ev.note)}</div>` : ''}
      </div>
    `).join('') : `<div class="pkg-box muted">当日暂无预设关键事件，可点击下方添加自定义提醒。</div>`;

    const planRows = [];
    if (bf) {
      planRows.push(`
        <div class="pkg-bf-head">
          <strong>${esc(bf.has_human_version ? (bf.human_title || bf.title) : bf.title)}</strong>
          <div class="pkg-bf-badges">
            <span class="bs-tag bf">🤖 机器原版</span>
            ${bf.has_human_version ? '<span class="bs-tag human">✍️ 人工调整版</span>' : ''}
          </div>
        </div>
      `);
      if (bf.summary) planRows.push(`<div class="muted" style="font-size:12px">${esc(bf.summary.replace(/[*`]/g, '').slice(0, 180))}</div>`);
      if (bf.has_human_version && bf.human_preview) {
        planRows.push(`<div class="pkg-human-note"><b>✍️ 人工调整摘要：</b>${esc(bf.human_preview.replace(/[#>*`]/g, '').slice(0, 140))}</div>`);
      }
    }
    if (plan?.step1_note) planRows.push(`<div><b>Step 1 大盘：</b>${esc(plan.step1_note)}</div>`);
    if (plan?.step2_note) planRows.push(`<div><b>Step 2 板块：</b>${esc(plan.step2_note)}</div>`);
    const p3 = plan?.step3_note || plan?.plan_note;
    if (p3) planRows.push(`<div><b>Step 3 决策：</b>${esc(p3)}</div>`);

    const reviewParts = [];
    if (rv) {
      reviewParts.push(`<div><strong>${esc(rv.title)}</strong></div>`);
      if (rv.summary) reviewParts.push(`<div class="muted" style="font-size:12px">${esc(rv.summary.replace(/[*`]/g, '').slice(0, 180))}</div>`);
      if (rv.manual_review) {
        reviewParts.push(`<div class="pkg-manual-quote"><b>✍️ 我的手动复盘：</b>${esc(rv.manual_review.slice(0, 260))}${rv.manual_review.length > 260 ? '…' : ''}</div>`);
      } else {
        reviewParts.push(`<div class="muted" style="font-size:12px">尚未填写当日手动复盘笔记，点击上方「🌙 当日复盘」即可补充。</div>`);
      }
    }

    const outcomeLabel = { win: '✅ 盈利', loss: '❌ 亏损', missed: '🟡 踏空', review: '📝 观察' };
    const entriesHtml = entries.length ? `
      <div class="pkg-sec">
        <div class="pkg-sec-label">🗂 历史自由复盘笔记（${entries.length}）</div>
        ${entries.map((e) => `
          <div class="pkg-entry-card">
            <div class="pkg-entry-top">
              <strong>${esc(e.title)}</strong>
              <span class="muted">${esc(outcomeLabel[e.outcome] || e.outcome)} ${esc(e.pnl || '')}</span>
            </div>
            ${e.did_right_note ? `<div style="font-size:12.5px"><b>做对了：</b>${esc(e.did_right_note.slice(0, 120))}</div>` : ''}
            ${e.should_have_note ? `<div style="font-size:12.5px"><b>Should have：</b>${esc(e.should_have_note.slice(0, 120))}</div>` : ''}
            ${e.takeaway_note ? `<div style="font-size:12.5px;color:var(--buy)"><b>学到了：</b>${esc(e.takeaway_note.slice(0, 120))}</div>` : ''}
            ${(e.bias_tags || []).length ? `<div class="pkg-tags">${e.bias_tags.map((t) => `#${esc(t)}`).join(' ')}</div>` : ''}
          </div>
        `).join('')}
      </div>
    ` : '';

    box.innerHTML = `
      <div class="pkg-head">
        <h3>${esc(dstr)}</h3>
        <div class="pkg-head-acts">
          <button class="btn xs" id="btnPkgOpenBriefing" type="button">☀ 早报</button>
          <button class="btn xs primary" id="btnPkgOpenReview" type="button">🌙 复盘 &amp; P&amp;L</button>
        </div>
      </div>

      <div class="pkg-pnl-grid">
        <div class="pkg-pnl-card ${actualTone}">
          <span>实盘 Actual P&amp;L</span>
          <strong>${actualPnl ? esc(actualPnl) : '未记录'}</strong>
          <small>${actualTrades !== null && actualTrades !== undefined ? `实盘 ${actualTrades} 笔` : '可在当日复盘填写'}</small>
        </div>
        <div class="pkg-pnl-card ${sysTone}">
          <span>系统 Hypothetical P&amp;L</span>
          <strong>${hasSysStats ? `${sysR}` : '暂无'}</strong>
          <small>${hasSysStats ? `${sysPct} · ${sysOv.total} 笔 · 胜率 ${sysOv.winRate}%` : '工作日 24h 自动回测'}</small>
        </div>
      </div>

      <div class="pkg-sec">
        <div class="pkg-sec-row">
          <div class="pkg-sec-label">☀ 当日早报 &amp; 交易计划</div>
          <div style="display:flex;gap:8px">
            ${bf?.has_human_version ? '<button class="quiet-link" id="btnPkgOpenHumanPlan" type="button">看人工调整版 ›</button>' : ''}
            <button class="quiet-link" id="btnPkgOpenBriefingLink" type="button">${bf ? '打开早报 ›' : '生成/查看早报 ›'}</button>
          </div>
        </div>
        <div class="pkg-box">${planRows.length ? planRows.join('') : '<span class="muted">当日暂无早报或盘前计划记录。</span>'}</div>
      </div>

      <div class="pkg-sec">
        <div class="pkg-sec-row">
          <div class="pkg-sec-label">🌙 当日复盘（自动台账 + 手动复盘）</div>
          <button class="quiet-link" id="btnPkgOpenReviewLink" type="button">${rv ? '打开复盘 & 编辑笔记 ›' : '+ 打开复盘页'}</button>
        </div>
        <div class="pkg-box">${reviewParts.length ? reviewParts.join('') : '<span class="muted">当日暂无日终复盘记录。</span>'}</div>
      </div>

      ${mktChips.length ? `
        <div class="pkg-sec">
          <div class="pkg-sec-label">当日市场快照</div>
          <div class="pkg-box" style="font-family:var(--mono);font-size:12px">${esc(mktChips.join(' · '))}</div>
        </div>
      ` : ''}

      <div class="pkg-sec">
        <div class="pkg-sec-row">
          <div class="pkg-sec-label">📌 关键市场事件 &amp; 波动催化</div>
          <button class="quiet-link" id="btnToggleAddEv" type="button">+ 添加提醒事件</button>
        </div>
        ${eventsHtml}
        <form id="addEvForm" class="pkg-add-ev hidden">
          <input id="evTitleIn" type="text" placeholder="事件名称，如：NVDA GTC 主题演讲 / 关税截止日" required>
          <div class="pkg-add-ev-row">
            <select id="evCatIn">
              <option value="earnings">📊 核心财报</option>
              <option value="fomc">🏦 美联储 FOMC</option>
              <option value="macro">📈 宏观数据</option>
              <option value="holiday">🗓 假日 / 半天盘</option>
              <option value="custom" selected>📌 自定义提醒</option>
            </select>
            <select id="evImpIn">
              <option value="high" selected>高波动</option>
              <option value="medium">中影响</option>
              <option value="low">常规提示</option>
            </select>
            <input id="evSymIn" type="text" placeholder="关联标的 如 NVDA" style="max-width:110px">
          </div>
          <div class="pkg-add-ev-row">
            <input id="evTimeIn" type="text" placeholder="时间如 盘后 AMC / 08:30 ET">
            <button class="btn xs primary" type="submit">保存事件</button>
          </div>
          <input id="evNoteIn" type="text" placeholder="备注：为什么重要 / 需要盯什么（可选）">
        </form>
      </div>
      ${entriesHtml}
    `;

    $('btnPkgOpenBriefing')?.addEventListener('click', () => openBriefingOrReview(dstr, 'daily', bf?.has_human_version ? 'human' : 'machine'));
    $('btnPkgOpenBriefingLink')?.addEventListener('click', () => openBriefingOrReview(dstr, 'daily', 'machine'));
    $('btnPkgOpenHumanPlan')?.addEventListener('click', () => openBriefingOrReview(dstr, 'daily', 'human'));
    $('btnPkgOpenReview')?.addEventListener('click', () => openBriefingOrReview(dstr, 'review'));
    $('btnPkgOpenReviewLink')?.addEventListener('click', () => openBriefingOrReview(dstr, 'review'));
    $('btnToggleAddEv')?.addEventListener('click', () => {
      const f = $('addEvForm');
      if (f) {
        f.classList.toggle('hidden');
        if (!f.classList.contains('hidden')) $('evTitleIn')?.focus();
      }
    });
    $('addEvForm')?.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const title = ($('evTitleIn')?.value || '').trim();
      if (!title) return;
      try {
        await api('POST', '/api/events', {
          event_date: dstr,
          title,
          category: $('evCatIn')?.value || 'custom',
          impact: $('evImpIn')?.value || 'high',
          symbol: ($('evSymIn')?.value || '').trim(),
          time_label: ($('evTimeIn')?.value || '').trim(),
          note: ($('evNoteIn')?.value || '').trim(),
        });
        toast('已添加到事件日历 ✓');
        await loadCalendarMonth(S.calMonth);
        if (S.morningSummary) {
          const evRes = await api('GET', '/api/events');
          S.morningSummary.catalysts = {
            ...S.morningSummary.catalysts,
            todayEvents: evRes.todayEvents,
            upcomingEvents: evRes.upcomingEvents,
          };
          renderCatalystRadar();
        }
      } catch (e) {
        toast(`添加失败：${e.message}`);
      }
    });
    box.querySelectorAll('[data-del-ev]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          await api('DELETE', `/api/events/${btn.dataset.delEv}`);
          toast('已删除自定义事件');
          await loadCalendarMonth(S.calMonth);
        } catch (e) {
          toast(`删除失败：${e.message}`);
        }
      });
    });
    box.querySelectorAll('[data-ev-sym]').forEach((btn) => {
      btn.addEventListener('click', () => openZoomModal(btn.dataset.evSym, 'mtf'));
    });
  }

  function destroyBriefingCharts() {
    briefingCharts.forEach((item) => {
      try { item.chart.remove(); } catch {}
    });
    briefingCharts = [];
  }

  const SEMANTIC_HL_MAP = new Map([
    ['全球同步收紧（Synchronized Tightening）', 'hl-tight'],
    ['偏紧缩（Tightening）', 'hl-tight'],
    ['全球流动性紧缩', 'hl-tight'],
    ['同步收紧', 'hl-tight'],
    ['流动性收紧', 'hl-tight'],
    ['有条件 Risk-Off', 'hl-tight'],
    ['Risk-Off', 'hl-tight'],
    ['偏空定调', 'hl-tight'],
    ['加息 25bp', 'hl-tight'],
    ['长期下跌', 'hl-tight'],
    ['持续失血', 'hl-tight'],
    ['全球流动性宽松', 'hl-ease'],
    ['偏放松（Easing）', 'hl-ease'],
    ['流动性宽松', 'hl-ease'],
    ['Risk-On', 'hl-ease'],
    ['偏多定调', 'hl-ease'],
    ['降息 25bp', 'hl-ease'],
    ['强势吸金', 'hl-ease'],
    ['高度一致 Consistent', 'hl-ease'],
    ['切忌情绪化追高', 'hl-warn'],
    ['不做多 BTC', 'hl-warn'],
    ['等待 15M 空信号', 'hl-warn'],
    ['等待 15M 多信号', 'hl-warn'],
  ]);
  const SEMANTIC_HL_RE = new RegExp(
    [...SEMANTIC_HL_MAP.keys()]
      .sort((a, b) => b.length - a.length)
      .map((s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
      .join('|'),
    'g',
  );

  function applySemanticHighlights(html) {
    // 仅替换 HTML 标签之外的纯文本段，单次最长优先匹配，避免嵌套 span
    return String(html || '').split(/(<[^>]+>)/g).map((seg) => {
      if (!seg || seg.startsWith('<')) return seg;
      return seg.replace(SEMANTIC_HL_RE, (m) => `<span class="${SEMANTIC_HL_MAP.get(m)}">${m}</span>`);
    }).join('');
  }

  // ---------- Daily Market Write-up / Newsletter & Playbook ----------
  function renderSimpleMarkdown(md) {
    const src = String(md || '').replace(/\r\n/g, '\n');
    const inlineFmt = (s) => applySemanticHighlights(
      esc(s)
        .replace(/`([^`]+)`/g, '<code>$1</code>')
        .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    );
    const lines = src.split('\n');
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const ln = lines[i];
      const tr = ln.trim();
      if (!tr) { i += 1; continue; }
      const cm = tr.match(/^\[\[(CHARTS|REVIEW_CHARTS):([^\]]+)\]\]$/);
      if (cm) {
        const isRev = cm[1] === 'REVIEW_CHARTS';
        const specs = cm[2].split(',').map((x) => x.trim()).filter(Boolean);
        const colCls = specs.length >= 3 ? 'cols-3' : (specs.length === 2 ? 'cols-2' : 'cols-1');
        const cards = specs.map((sp) => {
          const cleanSp = sp.split('@')[0];
          const [sym, iv] = cleanSp.split(':');
          return `
            <div class="bf-chart-card" data-bf-spec="${esc(sp)}"${isRev ? ' data-bf-review="1"' : ''}>
              <div class="bf-chart-head">
                <span class="bf-chart-title" data-zsym="${esc(sym)}" title="点击打开 ${esc(sym)} 四联图">${esc(sym)} · ${esc((iv || '').toUpperCase())}</span>
                <span class="bf-chart-sub" data-bf-sub="${esc(sp)}">加载中…</span>
                <span class="bf-chart-acts">
                  <button class="btn xs" type="button" data-bf-shot="${esc(sp)}" title="保存当前标注图为 PNG">📷 存图</button>
                </span>
              </div>
              <div class="bf-chart-canvas" data-bf-canvas="${esc(sp)}"></div>
              <img class="bf-print-img" data-bf-print="${esc(sp)}" alt="${esc(sym)} ${esc(iv || '')}">
            </div>
          `;
        }).join('');
        out.push(`<div class="bf-chart-grid ${colCls}">${cards}</div>`);
        i += 1;
        continue;
      }
      if (tr === '---' || tr === '***') { out.push('<hr>'); i += 1; continue; }
      if (tr.startsWith('### ')) { out.push(`<h3>${inlineFmt(tr.slice(4))}</h3>`); i += 1; continue; }
      if (tr.startsWith('## ')) { out.push(`<h2>${inlineFmt(tr.slice(3))}</h2>`); i += 1; continue; }
      if (tr.startsWith('# ')) { out.push(`<h1>${inlineFmt(tr.slice(2))}</h1>`); i += 1; continue; }
      if (tr.startsWith('>')) {
        const bq = [];
        while (i < lines.length && lines[i].trim().startsWith('>')) {
          bq.push(inlineFmt(lines[i].trim().replace(/^>\s?/, '')));
          i += 1;
        }
        out.push(`<blockquote>${bq.join('<br>')}</blockquote>`);
        continue;
      }
      if (tr.startsWith('|') && i + 1 < lines.length && lines[i + 1].trim().startsWith('|') && lines[i + 1].includes('---')) {
        const parseCells = (row) => row.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => inlineFmt(c.trim()));
        const headers = parseCells(lines[i]);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim().startsWith('|')) {
          rows.push(parseCells(lines[i]));
          i += 1;
        }
        out.push(`<table><thead><tr>${headers.map((h) => `<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table>`);
        continue;
      }
      if (/^[-*]\s+/.test(tr)) {
        const items = [];
        while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
          const rawItem = lines[i].trim().replace(/^[-*]\s+/, '');
          const isCallout = /^\*\*(大方向结论|核心结论|跨资产资金流向结论|盘面检验|执行底线|结论)/.test(rawItem);
          let cls = '';
          if (isCallout) {
            const isTight = /收紧|紧缩|Risk-Off|偏空/.test(rawItem);
            const isEase = /宽松|放松|Risk-On|偏多/.test(rawItem) && !isTight;
            cls = ` class="bf-callout${isTight ? ' tone-tight' : (isEase ? ' tone-ease' : '')}"`;
          }
          items.push(`<li${cls}>${inlineFmt(rawItem)}</li>`);
          i += 1;
        }
        out.push(`<ul>${items.join('')}</ul>`);
        continue;
      }
      if (/^\d+\.\s+/.test(tr)) {
        const items = [];
        while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
          items.push(`<li>${inlineFmt(lines[i].trim().replace(/^\d+\.\s+/, ''))}</li>`);
          i += 1;
        }
        out.push(`<ol>${items.join('')}</ol>`);
        continue;
      }
      out.push(`<p>${inlineFmt(tr)}</p>`);
      i += 1;
    }
    return out.join('\n');
  }

  function focusSignalOnReviewChart(sig) {
    if (!sig) return;
    const match = briefingCharts.find((it) => it.isReview15m && it.symbol === sig.symbol);
    if (!match) return;
    try {
      (match.priceLines || []).forEach((pl) => {
        try { match.series.removePriceLine(pl); } catch {}
      });
      match.priceLines = [
        match.series.createPriceLine({
          price: sig.entry_price, color: '#2563eb', lineWidth: 2,
          lineStyle: LightweightCharts.LineStyle.Solid, axisLabelVisible: true,
          title: `Entry ${fmtPrice(sig.entry_price)}`,
        }),
        match.series.createPriceLine({
          price: sig.sl_price, color: '#dc2626', lineWidth: 2,
          lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: true,
          title: `SL -${sig.risk_pct}%`,
        }),
        match.series.createPriceLine({
          price: sig.tp_price, color: '#16a34a', lineWidth: 1,
          lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: true,
          title: `TP +2R`,
        }),
      ];
      match.card?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      toast(`已在 ${sig.symbol} 15M 图上标出 ${sig.close_time_cn} Entry / SL / TP ✓`);
    } catch {}
  }

  function renderReviewLedger() {
    const mount = $('bfLedgerMount');
    if (!mount) return;
    if (S.briefingMode === 'weekly') {
      renderWeeklyDashboard();
      return;
    }
    if (S.briefingMode !== 'review' || !S.reviewCurrent) {
      mount.classList.add('hidden');
      mount.innerHTML = '';
      return;
    }
    const rev = S.reviewCurrent;
    const allSigs = rev.signals || [];
    const st = rev.stats || {};
    const ov = st.overall || { total: 0, win: 0, loss: 0, flat: 0, winRate: 0, netR: 0, netPct: 0 };
    const al = st.aligned4h || { total: 0, win: 0, loss: 0, winRate: 0, netR: 0 };
    const ht = st.humanTake || { total: 0, win: 0, loss: 0, winRate: 0, netR: 0 };
    const ignCnt = Number(st.ignoredCount || 0);
    const assets = ['ALL', 'GOLD', 'SPX', 'NDX', 'DJI', 'SILVER', 'WTI', 'BTC', 'ETH'];
    const filtered = allSigs.filter((s) => {
      const isExec = (s.exec_status || 'executed') === 'executed';
      if (!S.reviewShowIgnored && !isExec) return false;
      if (S.reviewAssetFilter !== 'ALL' && s.symbol !== S.reviewAssetFilter) return false;
      if (S.reviewOnly4h && !s.aligned_4h) return false;
      return true;
    });
    const fmtR = (r) => `${r >= 0 ? '+' : ''}${Number(r || 0).toFixed(1)}R`;
    const fmtPct = (p) => `${p >= 0 ? '+' : ''}${Number(p || 0).toFixed(2)}%`;

    const rowsHtml = filtered.length ? filtered.map((s) => {
      const isExec = (s.exec_status || 'executed') === 'executed';
      const dirCls = s.direction === 'short' ? 'sell' : 'buy';
      const dirTxt = s.direction === 'short' ? '空' : '多';
      const outCls = !isExec ? 'flat' : (s.outcome === 'win' ? 'win' : (s.outcome === 'loss' ? 'loss' : 'flat'));
      const ignTxt = s.exec_status === 'ignored_opp' ? '持仓中·反向' : '持仓中·忽略';
      const outTxt = !isExec
        ? ignTxt
        : (s.outcome === 'win' ? `✓ ${fmtR(s.pnl_r)}` : (s.outcome === 'loss' ? '✕ -1.0R' : '➖ 平'));
      const vTake = s.user_verdict === 'take';
      const vSkip = s.user_verdict === 'skip';
      return `
        <tr data-rev-sig-id="${s.id}" class="rl-row${isExec ? '' : ' is-ignored'}" title="${isExec ? '点击此行在下方 15M 图标出该笔 Entry / SL / TP' : '前 1 笔同标的仓位仍在途中，不重复开仓、不计入 Hypothetical P&L'}">
          <td class="mono">${esc((s.close_time_cn || '').slice(6))}</td>
          <td class="mono"><strong>${esc(s.symbol)}</strong></td>
          <td><span class="rl-dir ${dirCls}">${dirTxt}</span>${s.aligned_4h ? ' <span class="rl-al">4H共振</span>' : ''}</td>
          <td class="rl-pat">${esc(s.pattern_4h || '—')}</td>
          <td class="rl-pat"><strong>${esc(s.signal_cat)}</strong> · ${esc(s.pattern_15m)}</td>
          <td class="mono">${fmtPrice(s.entry_price)}</td>
          <td class="mono muted">${fmtPrice(s.sl_price)} <small>(${s.risk_pct}%)</small></td>
          <td class="mono muted">${fmtPrice(s.tp_price)}</td>
          <td class="mono">${fmtPrice(s.exit_price)} <small class="muted">${esc((s.exit_time_cn || '').slice(6))}</small></td>
          <td class="mono"><span class="rl-out ${outCls}">${outTxt}</span>${isExec ? ` <small class="muted">${fmtPct(s.pnl_pct)}</small>` : ''}</td>
          <td class="mono muted">+${Number(s.mfe_pct).toFixed(2)}% / -${Number(s.mae_pct).toFixed(2)}%</td>
          <td class="rl-verdict-cell">
            ${isExec ? `
              <button type="button" class="rl-vbtn take${vTake ? ' on' : ''}" data-verdict="take" data-sid="${s.id}"${S.canEdit ? '' : ' disabled'}>✓ 会进</button>
              <button type="button" class="rl-vbtn skip${vSkip ? ' on' : ''}" data-verdict="skip" data-sid="${s.id}"${S.canEdit ? '' : ' disabled'}>✕ 跳过</button>
            ` : '<span class="muted" style="font-size:10.5px">不叠加</span>'}
          </td>
        </tr>
      `;
    }).join('') : `<tr><td colspan="12" class="muted" style="text-align:center;padding:14px">当前筛选条件下无信号记录</td></tr>`;

    mount.innerHTML = `
      <div class="rl-kpi-grid">
        <div class="rl-kpi">
          <span>24h 真实单仓（单标的≤1仓）</span>
          <strong>${ov.total} 笔</strong>
          <small>${ov.win}赢 / ${ov.loss}亏 / ${ov.flat}平 · 胜率 ${ov.winRate}%（已滤除 ${ignCnt} 条重叠）</small>
        </div>
        <div class="rl-kpi ${ov.netR >= 0 ? 'pos' : 'neg'}">
          <span>Hypothetical P&amp;L</span>
          <strong>${fmtR(ov.netR)}</strong>
          <small>累计幅度 ${fmtPct(ov.netPct)}（同点共振合并为 1 仓）</small>
        </div>
        <div class="rl-kpi ${al.netR >= 0 ? 'pos' : 'neg'}">
          <span>4H 同向共振</span>
          <strong>${al.winRate}% (${fmtR(al.netR)})</strong>
          <small>${al.total} 笔 · ${al.win}赢 / ${al.loss}亏</small>
        </div>
        <div class="rl-kpi">
          <span>人工复核「✓ 会进」</span>
          <strong>${ht.total ? `${ht.winRate}% (${fmtR(ht.netR)})` : '待你勾选'}</strong>
          <small>${ht.total ? `${ht.total} 笔已选 · 对照盘感` : '点下方表格行标出图上 Entry/SL/TP'}</small>
        </div>
      </div>
      <div class="rl-filter-bar">
        <div class="rl-pills">
          ${assets.map((a) => `<button type="button" class="rl-fpill${S.reviewAssetFilter === a ? ' on' : ''}" data-rfilter="${a}">${a === 'ALL' ? `全部单仓 (${ov.total})` : a}</button>`).join('')}
        </div>
        <div class="rl-checks">
          <label class="rl-check"><input type="checkbox" id="chkReview4hOnly" ${S.reviewOnly4h ? 'checked' : ''}> 仅看 4H 共振</label>
          ${ignCnt > 0 ? `<label class="rl-check"><input type="checkbox" id="chkReviewShowIgnored" ${S.reviewShowIgnored ? 'checked' : ''}> 显示持仓重叠 (${ignCnt})</label>` : ''}
        </div>
      </div>
      <div class="rl-table-wrap">
        <table class="rl-table">
          <thead>
            <tr>
              <th>时间</th><th>资产</th><th>方向</th><th>4H 形态</th><th>15M 形态</th>
              <th>Entry</th><th>SL (风险%)</th><th>TP (2R)</th><th>Exit</th>
              <th>Hypothetical P&amp;L</th><th>MFE / MAE</th><th>你会进吗?</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    `;
    mount.classList.remove('hidden');

    mount.querySelectorAll('[data-rfilter]').forEach((b) => {
      b.addEventListener('click', () => {
        S.reviewAssetFilter = b.dataset.rfilter;
        renderReviewLedger();
      });
    });
    $('chkReview4hOnly')?.addEventListener('change', (ev) => {
      S.reviewOnly4h = !!ev.target.checked;
      renderReviewLedger();
    });
    $('chkReviewShowIgnored')?.addEventListener('change', (ev) => {
      S.reviewShowIgnored = !!ev.target.checked;
      renderReviewLedger();
    });
    mount.querySelectorAll('.rl-row').forEach((tr) => {
      tr.addEventListener('click', (ev) => {
        if (ev.target.closest('.rl-vbtn')) return;
        const sid = Number(tr.dataset.revSigId);
        const sig = allSigs.find((x) => x.id === sid);
        if (sig) focusSignalOnReviewChart(sig);
      });
    });
    mount.querySelectorAll('.rl-vbtn').forEach((btn) => {
      btn.addEventListener('click', async (ev) => {
        ev.stopPropagation();
        if (!S.canEdit) { toast('请先登录管理员再保存人工标注'); return; }
        const sid = Number(btn.dataset.sid);
        const curSig = allSigs.find((x) => x.id === sid);
        const nextV = curSig && curSig.user_verdict === btn.dataset.verdict ? '' : btn.dataset.verdict;
        try {
          const res = await api('PATCH', `/api/reviews/signals/${sid}`, { user_verdict: nextV });
          if (curSig) curSig.user_verdict = res.signal.user_verdict;
          S.reviewCurrent.stats = res.stats;
          renderReviewLedger();
        } catch (e) {
          toast(`保存失败：${e.message}`);
        }
      });
    });
  }

  function renderWeeklyDashboard() {
    const mount = $('bfLedgerMount');
    if (!mount) return;
    const wk = S.weeklyData;
    if (!wk) {
      mount.innerHTML = '<div class="muted" style="padding:14px">正在汇总本周复盘台账…</div>';
      mount.classList.remove('hidden');
      return;
    }
    const st = wk.stats || {};
    const ov = st.overall || { total: 0, win: 0, loss: 0, flat: 0, winRate: 0, netR: 0, netPct: 0 };
    const al = st.aligned4h || { total: 0, win: 0, loss: 0, winRate: 0, netR: 0 };
    const ht = st.humanTake || { total: 0, win: 0, loss: 0, winRate: 0, netR: 0 };
    const fmtR = (r) => `${r >= 0 ? '+' : ''}${Number(r || 0).toFixed(1)}R`;
    const fmtPct = (p) => `${p >= 0 ? '+' : ''}${Number(p || 0).toFixed(2)}%`;

    const assetRows = Object.entries(st.byAsset || {}).map(([sym, a]) => `
      <tr>
        <td class="mono"><strong>${esc(sym)}</strong></td>
        <td class="mono">${a.total}</td>
        <td class="mono">${a.win} / ${a.loss} / ${a.flat}</td>
        <td class="mono">${a.winRate}%</td>
        <td class="mono"><span class="rl-out ${a.netR >= 0 ? 'win' : 'loss'}">${fmtR(a.netR)}</span></td>
        <td class="mono muted">${fmtPct(a.netPct)}</td>
      </tr>
    `).join('');

    const catRows = Object.entries(st.byCategory || {}).map(([cat, a]) => `
      <tr>
        <td><strong>${esc(cat)}</strong></td>
        <td class="mono">${a.total}</td>
        <td class="mono">${a.win} / ${a.loss} / ${a.flat}</td>
        <td class="mono">${a.winRate}%</td>
        <td class="mono"><span class="rl-out ${a.netR >= 0 ? 'win' : 'loss'}">${fmtR(a.netR)}</span></td>
      </tr>
    `).join('');

    const reflHtml = (wk.reflections || []).length ? wk.reflections.map((d) => `
      <div class="wk-refl-day">
        <div class="wk-refl-date">${esc(d.date)}</div>
        <ol>${(d.items || []).map((x) => `<li>${esc(x)}</li>`).join('')}</ol>
      </div>
    `).join('') : '<div class="muted" style="font-size:13px">本周暂无每日候选反思记录。</div>';

    const wkOpts = (wk.availableWeeks || []).map((w) => `<option value="${esc(w)}"${w === wk.week ? ' selected' : ''}>${esc(w)}</option>`).join('');
    mount.innerHTML = `
      <div class="wk-head">
        <div>
          <h2 style="margin:0 0 4px;border:0;padding:0">📊 每周系统迭代汇总 · ${esc(wk.week)}</h2>
          <div class="muted" style="font-size:12.5px">日记录、周验证：拉通整周 Hypothetical P&amp;L 与每日反思池，只把跨多日验证有效的规律升级进 Playbook 与规则引擎。</div>
        </div>
        <select id="selWeeklyKey" class="wk-sel">${wkOpts}</select>
      </div>
      <div class="rl-kpi-grid">
        <div class="rl-kpi"><span>本周复盘天数</span><strong>${(wk.days || []).length} 天</strong><small>共 ${ov.total} 笔 15M 信号</small></div>
        <div class="rl-kpi ${ov.netR >= 0 ? 'pos' : 'neg'}"><span>本周 Hypothetical P&amp;L</span><strong>${fmtR(ov.netR)}</strong><small>胜率 ${ov.winRate}% · 累计 ${fmtPct(ov.netPct)}</small></div>
        <div class="rl-kpi ${al.netR >= 0 ? 'pos' : 'neg'}"><span>4H 共振表现</span><strong>${al.winRate}% (${fmtR(al.netR)})</strong><small>${al.total} 笔 (${al.win}赢/${al.loss}亏)</small></div>
        <div class="rl-kpi"><span>人工「✓ 会进」对照</span><strong>${ht.total ? `${ht.winRate}% (${fmtR(ht.netR)})` : '待勾选'}</strong><small>${ht.total} 笔已标注</small></div>
      </div>
      <div class="wk-grid">
        <div>
          <h3>按资产统计</h3>
          <table class="rl-table">
            <thead><tr><th>资产</th><th>信号数</th><th>赢/亏/平</th><th>胜率</th><th>净 R</th><th>净 %</th></tr></thead>
            <tbody>${assetRows || '<tr><td colspan="6" class="muted">暂无数据</td></tr>'}</tbody>
          </table>
        </div>
        <div>
          <h3>按信号形态统计</h3>
          <table class="rl-table">
            <thead><tr><th>形态</th><th>信号数</th><th>赢/亏/平</th><th>胜率</th><th>净 R</th></tr></thead>
            <tbody>${catRows}</tbody>
          </table>
        </div>
      </div>
      <div class="wk-refl-box">
        <h3>🧪 本周每日候选反思池（周末筛选升级入 Playbook）</h3>
        ${reflHtml}
      </div>
    `;
    mount.classList.remove('hidden');
    $('selWeeklyKey')?.addEventListener('change', (ev) => loadWeeklyReview(ev.target.value));
  }

  function destroyBacktestChart() {
    if (backtestChartInstance) {
      try { backtestChartInstance.remove(); } catch {}
      backtestChartInstance = null;
    }
  }

  function buildBacktestQueryString(p = S.backtestParams, extra = {}) {
    const q = new URLSearchParams({
      days: String(p.days || 30),
      universe: p.universe || 'all',
      mode: p.mode || 'matrix',
      tp_r: String(p.tp_r || 2.0),
      skip_btc_long: p.skip_btc_long ? 'true' : 'false',
      ...extra,
    });
    return q.toString();
  }

  async function loadBacktest(force = false) {
    S.briefingMode = 'backtest';
    S.briefingEditing = false;
    S.backtestLoading = true;
    renderBriefingView();
    try {
      const qs = buildBacktestQueryString(S.backtestParams, force ? { force: 'true' } : {});
      const res = await api('GET', `/api/backtest?${qs}`);
      S.backtestData = res;
    } catch (e) {
      toast(`回测失败：${e.message}`);
    } finally {
      S.backtestLoading = false;
      renderBriefingView();
    }
  }

  function mountBacktestEquityChart(curve) {
    destroyBacktestChart();
    const el = $('btEquityChart');
    if (!el || !curve || !curve.length || typeof LightweightCharts === 'undefined') return;
    const th = chartThemeOpts(11);
    const chart = LightweightCharts.createChart(el, {
      width: el.clientWidth || 820,
      height: el.clientHeight || 250,
      layout: th.layout,
      grid: th.grid,
      crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
      rightPriceScale: {
        borderColor: th.rightPriceScale.borderColor,
        borderVisible: true,
        scaleMargins: { top: 0.12, bottom: 0.18 },
      },
      timeScale: {
        borderColor: th.timeScale.borderColor,
        borderVisible: true,
        timeVisible: false,
      },
      ...FULL_CHART_INTERACTION,
    });
    const finalR = Number(curve[curve.length - 1]?.cumR || 0);
    const isPos = finalR >= 0;
    const hist = chart.addHistogramSeries({
      priceScaleId: '',
      priceFormat: { type: 'price', precision: 1, minMove: 0.1 },
    });
    hist.priceScale().applyOptions({ scaleMargins: { top: 0.72, bottom: 0 } });
    hist.setData(curve.map((pt) => ({
      time: pt.date,
      value: Number(pt.dayR || 0),
      color: Number(pt.dayR || 0) >= 0 ? 'rgba(22, 163, 74, 0.45)' : 'rgba(220, 38, 38, 0.45)',
    })));
    const area = chart.addAreaSeries({
      lineColor: isPos ? '#16a34a' : '#dc2626',
      topColor: isPos ? 'rgba(22, 163, 74, 0.28)' : 'rgba(220, 38, 38, 0.28)',
      bottomColor: isPos ? 'rgba(22, 163, 74, 0.02)' : 'rgba(220, 38, 38, 0.02)',
      lineWidth: 2,
      priceFormat: { type: 'custom', formatter: (v) => `${v >= 0 ? '+' : ''}${Number(v).toFixed(1)}R` },
    });
    area.setData(curve.map((pt) => ({ time: pt.date, value: Number(pt.cumR || 0) })));
    area.createPriceLine({
      price: 0,
      color: '#64748b',
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dashed,
      axisLabelVisible: false,
      title: '0R',
    });
    chart.timeScale().fitContent();
    backtestChartInstance = chart;
  }

  function renderBacktestDashboard() {
    const mount = $('bfLedgerMount');
    if (!mount) return;
    destroyBacktestChart();
    const p = S.backtestParams;
    const bt = S.backtestData;
    const fmtR = (r) => `${Number(r || 0) >= 0 ? '+' : ''}${Number(r || 0).toFixed(1)}R`;
    const fmtPct = (v) => `${Number(v || 0) >= 0 ? '+' : ''}${Number(v || 0).toFixed(2)}%`;

    const controlsHtml = `
      <div class="bt-head">
        <div>
          <h2 style="margin:0 0 4px;border:0;padding:0">🧪 策略回测（Full-Universe Backtest）</h2>
          <div class="muted" style="font-size:12.5px">
            零前视逐根 15M 收盘回放 · 同点共振合并 1 仓 + 单标的最多 1 笔在途仓位 · 覆盖 8 大宏观 + 11 只 ETF + 9 大赛道 57 只个股。
          </div>
        </div>
        <div class="bt-head-acts">
          <button id="btnBtRun" class="btn xs primary" type="button" ${S.backtestLoading ? 'disabled' : ''}>${S.backtestLoading ? '⏳ 计算中…' : '▶ 运行回测'}</button>
        </div>
      </div>
      <div class="bt-controls">
        <label class="bt-ctrl">
          <span>回测周期</span>
          <select id="btDaysSel">
            <option value="7" ${p.days === 7 ? 'selected' : ''}>近 7 天</option>
            <option value="14" ${p.days === 14 ? 'selected' : ''}>近 14 天</option>
            <option value="30" ${p.days === 30 ? 'selected' : ''}>近 1 个月 (30天)</option>
          </select>
        </label>
        <label class="bt-ctrl">
          <span>信号对齐口径</span>
          <select id="btModeSel">
            <option value="matrix" ${p.mode === 'matrix' ? 'selected' : ''}>⚡ 实盘矩阵口径（宏观不逆4H + ETF/个股严4H共振）</option>
            <option value="strict_4h" ${p.mode === 'strict_4h' ? 'selected' : ''}>🎯 全盘严格 4H + 15M 同向共振</option>
            <option value="non_counter" ${p.mode === 'non_counter' ? 'selected' : ''}>🌐 全盘不逆 4H（含 4H 空窗纯 15M）</option>
          </select>
        </label>
        <label class="bt-ctrl">
          <span>资产范围</span>
          <select id="btUniSel">
            <option value="all" ${p.universe === 'all' ? 'selected' : ''}>全盘 76 标的（宏观+ETF+个股）</option>
            <option value="macro" ${p.universe === 'macro' ? 'selected' : ''}>仅 8 大宏观资产</option>
            <option value="etfs" ${p.universe === 'etfs' ? 'selected' : ''}>仅 11 只板块 ETF</option>
            <option value="stocks" ${p.universe === 'stocks' ? 'selected' : ''}>仅 9 大赛道个股 (57只)</option>
          </select>
        </label>
        <label class="bt-ctrl">
          <span>止盈目标</span>
          <select id="btTpSel">
            <option value="1.5" ${Number(p.tp_r) === 1.5 ? 'selected' : ''}>1.5R</option>
            <option value="2" ${Number(p.tp_r) === 2 ? 'selected' : ''}>2.0R（默认）</option>
            <option value="2.5" ${Number(p.tp_r) === 2.5 ? 'selected' : ''}>2.5R</option>
            <option value="3" ${Number(p.tp_r) === 3 ? 'selected' : ''}>3.0R</option>
          </select>
        </label>
        <label class="bt-chk">
          <input id="btSkipBtcChk" type="checkbox" ${p.skip_btc_long ? 'checked' : ''}>
          <span>BTC 不做多纪律</span>
        </label>
      </div>
    `;

    if (S.backtestLoading || !bt) {
      mount.innerHTML = `${controlsHtml}<div class="bt-loading">⏳ 正在逐根回放过去 ${p.days} 天全盘 4H × 15M 历史 K 线（零前视计算中，约 1–3 秒）…</div>`;
      mount.classList.remove('hidden');
      return;
    }

    const meta = bt.meta || {};
    const ov = bt.overall || {};
    const dirL = bt.byDirection?.long || {};
    const dirS = bt.byDirection?.short || {};
    const groups = bt.byGroup || [];
    const sectors = bt.bySector || [];
    const cats = bt.byCategory || [];
    const allAssets = bt.byAsset || [];
    const curve = bt.equityCurve || [];
    const recent = bt.recentTrades || [];

    const filteredAssets = allAssets.filter((a) => {
      if (S.backtestAssetFilter !== 'ALL' && a.group !== S.backtestAssetFilter) return false;
      const q = (S.backtestAssetQuery || '').trim().toUpperCase();
      if (q && !a.symbol.toUpperCase().includes(q) && !(a.name || '').toUpperCase().includes(q) && !(a.sectorLabel || '').toUpperCase().includes(q)) return false;
      return true;
    });

    const grpRows = groups.map((g) => `
      <tr>
        <td><strong>${esc(g.label)}</strong> <span class="muted">(${g.symbolCount}只)</span></td>
        <td class="mono">${g.total}</td>
        <td class="mono">${g.win}/${g.loss}/${g.flat}</td>
        <td class="mono">${g.winRate}%</td>
        <td class="mono"><span class="rl-out ${g.netR >= 0 ? 'win' : 'loss'}">${fmtR(g.netR)}</span></td>
        <td class="mono muted">${fmtPct(g.netPct)}</td>
        <td class="mono">${g.avgR >= 0 ? '+' : ''}${Number(g.avgR).toFixed(2)}R</td>
        <td class="mono">${g.profitFactor}</td>
      </tr>
    `).join('');

    const catRows = cats.map((c) => `
      <tr>
        <td><strong>${esc(c.category)}</strong></td>
        <td class="mono">${c.total}</td>
        <td class="mono">${c.win}/${c.loss}/${c.flat}</td>
        <td class="mono">${c.winRate}%</td>
        <td class="mono"><span class="rl-out ${c.netR >= 0 ? 'win' : 'loss'}">${fmtR(c.netR)}</span></td>
        <td class="mono">${c.avgR >= 0 ? '+' : ''}${Number(c.avgR).toFixed(2)}R</td>
      </tr>
    `).join('');

    const secRows = sectors.map((s) => `
      <tr>
        <td><strong>${esc(s.label)}</strong> <span class="muted">(${s.symbolCount})</span></td>
        <td class="mono">${s.total}</td>
        <td class="mono">${s.win}/${s.loss}/${s.flat}</td>
        <td class="mono">${s.winRate}%</td>
        <td class="mono"><span class="rl-out ${s.netR >= 0 ? 'win' : 'loss'}">${fmtR(s.netR)}</span></td>
        <td class="mono muted">${fmtPct(s.netPct)}</td>
        <td class="mono">${s.avgR >= 0 ? '+' : ''}${Number(s.avgR).toFixed(2)}R</td>
      </tr>
    `).join('');

    const assetRows = filteredAssets.map((a) => `
      <tr class="rl-row" data-bt-sym="${esc(a.symbol)}" title="点击打开 ${esc(a.symbol)} 四联 K 线图">
        <td class="mono"><strong>${esc(a.symbol)}</strong> <span class="muted" style="font-family:inherit">${esc(a.name)}</span></td>
        <td><span class="bt-grp-tag g-${esc(a.group)}">${esc(a.sectorLabel)}</span></td>
        <td class="mono">${a.total}</td>
        <td class="mono">${a.win}/${a.loss}/${a.flat}</td>
        <td class="mono">${a.winRate}%</td>
        <td class="mono"><span class="rl-out ${a.netR > 0 ? 'win' : (a.netR < 0 ? 'loss' : 'flat')}">${fmtR(a.netR)}</span></td>
        <td class="mono muted">${fmtPct(a.netPct)}</td>
        <td class="mono">${a.avgR >= 0 ? '+' : ''}${Number(a.avgR).toFixed(2)}R</td>
      </tr>
    `).join('');

    const recentRows = recent.slice(0, 80).map((r) => {
      const dirCls = r.direction === 'short' ? 'sell' : 'buy';
      const outCls = r.outcome === 'win' ? 'win' : (r.outcome === 'loss' ? 'loss' : 'flat');
      const outTxt = r.outcome === 'win' ? `✓ ${fmtR(r.pnl_r)}` : (r.outcome === 'loss' ? '✕ -1.0R' : '➖ 平');
      return `
        <tr class="rl-row" data-bt-sym="${esc(r.symbol)}">
          <td class="mono">${esc(r.trade_date)} ${esc(r.close_time_cn.slice(6))}</td>
          <td class="mono"><strong>${esc(r.symbol)}</strong></td>
          <td><span class="bt-grp-tag g-${esc(r.group)}">${esc(r.group_label.slice(0, 4))}</span></td>
          <td><span class="rl-dir ${dirCls}">${r.direction === 'short' ? '空' : '多'}</span>${r.aligned_4h ? ' <span class="rl-al">4H</span>' : ''}</td>
          <td class="rl-pat">${esc(r.signal_cat)} · ${esc(r.pattern_15m)}</td>
          <td class="mono">${fmtPrice(r.entry_price)}</td>
          <td class="mono muted">${fmtPrice(r.sl_price)} <small>(${r.risk_pct}%)</small></td>
          <td class="mono">${fmtPrice(r.exit_price)}</td>
          <td class="mono"><span class="rl-out ${outCls}">${outTxt}</span> <small class="muted">${fmtPct(r.pnl_pct)}</small></td>
        </tr>
      `;
    }).join('');

    mount.innerHTML = `
      ${controlsHtml}
      <div class="bt-meta-bar">
        <span>区间：<b>${esc(meta.startDate)}</b> → <b>${esc(meta.endDate)}</b>（${ov.activeDays || 0} 个有信号交易日）</span>
        <span>扫描标的：<b>${meta.symbolCount || 0}</b> 只（${meta.activeSymbolCount || 0} 只触发信号）</span>
        <span>耗时：<b>${meta.elapsedMs || 0} ms</b></span>
      </div>
      <div class="bt-kpi-grid">
        <div class="rl-kpi ${ov.netR >= 0 ? 'pos' : 'neg'}">
          <span>总净盈亏 (Net P&amp;L)</span>
          <strong>${fmtR(ov.netR)}</strong>
          <small>累计单利 ${fmtPct(ov.netPct)} · TP ${meta.tpR}R</small>
        </div>
        <div class="rl-kpi">
          <span>真实单仓 &amp; 胜率</span>
          <strong>${ov.total} 笔 · ${ov.winRate}%</strong>
          <small>${ov.win}赢 / ${ov.loss}亏 / ${ov.flat}平（滤除 ${ov.ignoredCount || 0} 重叠）</small>
        </div>
        <div class="rl-kpi ${ov.avgR >= 0 ? 'pos' : 'neg'}">
          <span>单笔期望 / 盈亏因子</span>
          <strong>${ov.avgR >= 0 ? '+' : ''}${Number(ov.avgR || 0).toFixed(2)}R</strong>
          <small>Profit Factor: ${ov.profitFactor || 0}</small>
        </div>
        <div class="rl-kpi neg">
          <span>最大回撤 (Max DD)</span>
          <strong>${Number(ov.maxDrawdownR || 0).toFixed(1)}R</strong>
          <small>${ov.bestDay ? `最佳 ${ov.bestDay.date.slice(5)} ${fmtR(ov.bestDay.dayR)}` : ''}${ov.worstDay ? ` · 最差 ${ov.worstDay.date.slice(5)} ${fmtR(ov.worstDay.dayR)}` : ''}</small>
        </div>
        <div class="rl-kpi">
          <span>多空方向对照</span>
          <strong style="font-size:13.5px">多 ${fmtR(dirL.netR)} / 空 ${fmtR(dirS.netR)}</strong>
          <small>多 ${dirL.total || 0}笔(${dirL.winRate || 0}%) · 空 ${dirS.total || 0}笔(${dirS.winRate || 0}%)</small>
        </div>
      </div>

      <div class="bt-chart-box">
        <div class="bt-chart-head">
          <strong>📈 累计收益曲线（按交易日 R 净值 + 每日盈亏柱）</strong>
          <span class="muted" style="font-size:11.5px">绿/红面积为累计 R，下方柱子为当日净 R</span>
        </div>
        <div id="btEquityChart" class="bt-equity-canvas"></div>
      </div>

      <div class="wk-grid">
        <div>
          <h3>一、三大资产类别对比（宏观 vs ETF vs 个股）</h3>
          <div class="rl-table-wrap" style="max-height:260px">
            <table class="rl-table">
              <thead><tr><th>大类</th><th>笔数</th><th>赢/亏/平</th><th>胜率</th><th>净 R</th><th>净 %</th><th>期望</th><th>PF</th></tr></thead>
              <tbody>${grpRows || '<tr><td colspan="8" class="muted">暂无数据</td></tr>'}</tbody>
            </table>
          </div>
        </div>
        <div>
          <h3>二、按 15M 信号形态拆解</h3>
          <div class="rl-table-wrap" style="max-height:260px">
            <table class="rl-table">
              <thead><tr><th>形态分类</th><th>笔数</th><th>赢/亏/平</th><th>胜率</th><th>净 R</th><th>期望</th></tr></thead>
              <tbody>${catRows || '<tr><td colspan="6" class="muted">暂无数据</td></tr>'}</tbody>
            </table>
          </div>
        </div>
      </div>

      <div>
        <h3>三、9 大赛道与宏观/ETF 细分表现</h3>
        <div class="rl-table-wrap" style="max-height:340px">
          <table class="rl-table">
            <thead><tr><th>赛道 / 分组</th><th>笔数</th><th>赢/亏/平</th><th>胜率</th><th>净 R</th><th>净 %</th><th>单笔期望</th></tr></thead>
            <tbody>${secRows}</tbody>
          </table>
        </div>
      </div>

      <div>
        <div class="rl-filter-bar" style="margin-bottom:8px">
          <h3 style="margin:0">四、全标的盈亏排行榜（${filteredAssets.length} 只 · 点击任意行看 4 联 K 线）</h3>
          <div class="bt-asset-tools">
            <div class="rl-pills">
              <button type="button" class="rl-fpill${S.backtestAssetFilter === 'ALL' ? ' on' : ''}" data-bt-af="ALL">全部</button>
              <button type="button" class="rl-fpill${S.backtestAssetFilter === 'macro' ? ' on' : ''}" data-bt-af="macro">宏观</button>
              <button type="button" class="rl-fpill${S.backtestAssetFilter === 'etfs' ? ' on' : ''}" data-bt-af="etfs">ETF</button>
              <button type="button" class="rl-fpill${S.backtestAssetFilter === 'stocks' ? ' on' : ''}" data-bt-af="stocks">个股</button>
            </div>
            <input id="btAssetSearch" class="bt-search" type="text" placeholder="搜索代码/赛道…" value="${esc(S.backtestAssetQuery)}">
          </div>
        </div>
        <div class="rl-table-wrap" style="max-height:360px">
          <table class="rl-table">
            <thead><tr><th>标的</th><th>赛道</th><th>笔数</th><th>赢/亏/平</th><th>胜率</th><th>净 R</th><th>净 %</th><th>期望</th></tr></thead>
            <tbody>${assetRows || '<tr><td colspan="8" class="muted" style="text-align:center;padding:12px">无匹配标的</td></tr>'}</tbody>
          </table>
        </div>
      </div>

      <details class="bt-trades-details">
        <summary>📋 查看最近 ${Math.min(80, recent.length)} 笔回测成交明细（共 ${ov.total} 笔，点右上角「📥 导出 Excel」下载全量 CSV）</summary>
        <div class="rl-table-wrap" style="max-height:360px;margin-top:8px">
          <table class="rl-table">
            <thead><tr><th>入场时间</th><th>标的</th><th>大类</th><th>方向</th><th>15M 形态</th><th>Entry</th><th>SL(风险)</th><th>Exit</th><th>P&amp;L</th></tr></thead>
            <tbody>${recentRows}</tbody>
          </table>
        </div>
      </details>
    `;
    mount.classList.remove('hidden');

    mountBacktestEquityChart(curve);

    const syncAndRun = () => {
      S.backtestParams = {
        days: Number($('btDaysSel')?.value || 30),
        mode: $('btModeSel')?.value || 'matrix',
        universe: $('btUniSel')?.value || 'all',
        tp_r: Number($('btTpSel')?.value || 2.0),
        skip_btc_long: Boolean($('btSkipBtcChk')?.checked),
      };
      loadBacktest(false);
    };
    $('btnBtRun')?.addEventListener('click', () => {
      S.backtestParams = {
        days: Number($('btDaysSel')?.value || 30),
        mode: $('btModeSel')?.value || 'matrix',
        universe: $('btUniSel')?.value || 'all',
        tp_r: Number($('btTpSel')?.value || 2.0),
        skip_btc_long: Boolean($('btSkipBtcChk')?.checked),
      };
      loadBacktest(true);
    });
    ['btDaysSel', 'btModeSel', 'btUniSel', 'btTpSel', 'btSkipBtcChk'].forEach((id) => {
      $(id)?.addEventListener('change', syncAndRun);
    });
    mount.querySelectorAll('[data-bt-af]').forEach((b) => {
      b.addEventListener('click', () => {
        S.backtestAssetFilter = b.dataset.btAf;
        renderBacktestDashboard();
      });
    });
    $('btAssetSearch')?.addEventListener('input', (ev) => {
      S.backtestAssetQuery = ev.target.value || '';
      const pos = ev.target.selectionStart || S.backtestAssetQuery.length;
      renderBacktestDashboard();
      const inp = $('btAssetSearch');
      if (inp) { inp.focus(); inp.setSelectionRange(pos, pos); }
    });
    mount.querySelectorAll('[data-bt-sym]').forEach((tr) => {
      tr.addEventListener('click', () => openZoomModal(tr.dataset.btSym, 'mtf'));
    });
  }

  function renderManualReviewBox() {
    const mount = $('bfManualReviewMount');
    if (!mount) return;
    if (S.briefingMode !== 'review' || !S.reviewCurrent || S.briefingEditing) {
      mount.classList.add('hidden');
      mount.innerHTML = '';
      return;
    }
    const rev = S.reviewCurrent;
    const manualTxt = rev.manual_review || '';
    const actualPnl = rev.actual_pnl || '';
    const actualTrades = rev.actual_trades !== null && rev.actual_trades !== undefined ? String(rev.actual_trades) : '';
    const updStr = rev.manual_updated_at ? `上次保存：${rev.manual_updated_at.replace('T', ' ').slice(0, 19)}` : '尚未保存手动复盘';

    if (!S.canEdit) {
      if (!manualTxt && !actualPnl && !actualTrades) {
        mount.innerHTML = `
          <div class="mr-card readonly">
            <div class="mr-head">
              <strong>✍️ 我的手动复盘 &amp; 实盘记录</strong>
              <span class="muted" style="font-size:11.5px">只读围观模式（管理员登录后可填写）</span>
            </div>
            <div class="muted" style="font-size:13px">当日暂未填写手动复盘笔记。</div>
          </div>
        `;
      } else {
        mount.innerHTML = `
          <div class="mr-card readonly">
            <div class="mr-head">
              <strong>✍️ 我的手动复盘 &amp; 实盘记录</strong>
              <span class="muted" style="font-size:11.5px">${esc(updStr)}</span>
            </div>
            <div class="mr-readonly-pills">
              ${actualTrades !== '' ? `<span class="mr-pill">实盘笔数：<b>${esc(actualTrades)} 笔</b></span>` : ''}
              ${actualPnl ? `<span class="mr-pill ${pnlToneClass(actualPnl)}">实盘 P&amp;L：<b>${esc(actualPnl)}</b></span>` : ''}
            </div>
            ${manualTxt ? `<div class="mr-readonly-body">${esc(manualTxt).replace(/\n/g, '<br>')}</div>` : ''}
          </div>
        `;
      }
      mount.classList.remove('hidden');
      return;
    }

    mount.innerHTML = `
      <div class="mr-card">
        <div class="mr-head">
          <div>
            <strong>✍️ 我的手动复盘 &amp; 实盘 P&amp;L</strong>
            <span class="muted" style="font-size:11.5px;margin-left:8px">${esc(updStr)}</span>
          </div>
          <button id="btnSaveManualReview" class="btn xs primary" type="button">💾 保存手动复盘</button>
        </div>
        <div class="mr-inputs-row">
          <label class="mr-field">
            <span>实盘交易笔数</span>
            <input id="rvActualTradesIn" type="number" min="0" step="1" placeholder="0" value="${esc(actualTrades)}">
          </label>
          <label class="mr-field grow">
            <span>实盘盈亏 (Actual P&amp;L，同步显示在日历中)</span>
            <input id="rvActualPnlIn" type="text" placeholder="例如：$0 (空仓观望) / +$850 / -0.5R" value="${esc(actualPnl)}">
          </label>
        </div>
        <textarea id="rvManualReviewIn" class="mr-textarea" rows="4" placeholder="写下今天的手动复盘 Comment：实际做了或没做什么、为什么覆盖/跳过某信号、盘中体感与下次纪律提醒…（与机器自动复盘互不覆盖）">${esc(manualTxt)}</textarea>
      </div>
    `;
    mount.classList.remove('hidden');

    $('btnSaveManualReview')?.addEventListener('click', async () => {
      if (!S.briefingDate || !S.canEdit) return;
      const btn = $('btnSaveManualReview');
      const rawTrades = ($('rvActualTradesIn')?.value || '').trim();
      const parsedTrades = rawTrades === '' ? null : Number(rawTrades);
      const pnlVal = ($('rvActualPnlIn')?.value || '').trim();
      const noteVal = ($('rvManualReviewIn')?.value || '').trim();
      try {
        if (btn) { btn.disabled = true; btn.textContent = '保存中…'; }
        const res = await api('PUT', `/api/reviews/${encodeURIComponent(S.briefingDate)}/manual`, {
          manual_review: noteVal,
          actual_pnl: pnlVal,
          actual_trades: Number.isFinite(parsedTrades) ? parsedTrades : null,
        });
        S.reviewCurrent = res.item;
        S.reviewItems = res.items || S.reviewItems;
        renderBriefingView();
        toast('手动复盘与实盘 P&L 已保存（同步到日历） ✓');
      } catch (e) {
        toast(`保存失败：${e.message}`);
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '💾 保存手动复盘'; }
      }
    });
  }

  function renderBriefingView() {
    const mode = S.briefingMode;
    const isPb = mode === 'playbook';
    const isWk = mode === 'weekly';
    const isBt = mode === 'backtest';
    const isRev = mode === 'review';
    const isDaily = mode === 'daily';

    $('btnShowPlaybook')?.classList.toggle('on', isPb);
    $('btnShowWeekly')?.classList.toggle('on', isWk);
    $('btnShowBacktest')?.classList.toggle('on', isBt);
    $('bfModeSeg')?.classList.toggle('hidden', isPb || isWk || isBt);
    $('bfVerSeg')?.classList.toggle('hidden', !isDaily);
    document.querySelectorAll('#bfModeSeg [data-bfmode]').forEach((b) => {
      b.classList.toggle('on', b.dataset.bfmode === mode);
    });
    document.querySelectorAll('#bfVerSeg [data-bfver]').forEach((b) => {
      b.classList.toggle('on', b.dataset.bfver === S.briefingVersion);
    });

    // 合并早报与复盘的所有日期存档
    const dateSet = new Set([
      ...(S.briefingItems || []).map((x) => x.brief_date),
      ...(S.reviewItems || []).map((x) => x.review_date),
    ]);
    const dates = [...dateSet].sort().reverse();
    const bfByDate = new Map((S.briefingItems || []).map((x) => [x.brief_date, x]));
    const rvByDate = new Map((S.reviewItems || []).map((x) => [x.review_date, x]));

    const list = $('briefingArchiveList');
    if (list) {
      list.innerHTML = dates.length ? dates.map((d) => {
        const bf = bfByDate.get(d);
        const rv = rvByDate.get(d);
        const active = (isDaily || isRev) && S.briefingDate === d;
        const ov = rv?.overall || {};
        const rTag = ov.total ? `复盘 ${ov.netR >= 0 ? '+' : ''}${Number(ov.netR).toFixed(1)}R` : (rv ? '复盘' : '');
        const subTitle = isRev ? (rv?.title || bf?.title || d) : (bf?.has_human_version && bf?.human_title ? bf.human_title : (bf?.title || rv?.title || d));
        return `
          <button class="bs-item${active ? ' on' : ''}" data-bf-date="${esc(d)}" type="button">
            <span class="bs-item-date">
              <span>${esc(d)}</span>
              <span class="bs-tags">
                ${bf ? '<i class="bs-tag bf">早报</i>' : ''}
                ${bf?.has_human_version ? '<i class="bs-tag human">人工</i>' : ''}
                ${rTag ? `<i class="bs-tag rv">${esc(rTag)}</i>` : ''}
                ${rv?.has_manual_review ? '<i class="bs-tag manual">手评</i>' : ''}
              </span>
            </span>
            <span class="bs-item-title">${esc(subTitle)}</span>
          </button>
        `;
      }).join('') : '<div class="muted" style="padding:10px;font-size:12px">暂无存档</div>';
      list.querySelectorAll('[data-bf-date]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const d = btn.dataset.bfDate;
          if (S.briefingMode === 'review') loadReviewDate(d, false);
          else loadBriefingDate(d, false);
        });
      });
    }

    const cur = isRev ? S.reviewCurrent : S.briefingCurrent;
    const isHumanVer = isDaily && S.briefingVersion === 'human';
    const hasHuman = Boolean(isDaily && cur?.has_human_version);
    $('bfHumanDot')?.classList.toggle('hidden', !hasHuman);

    const machineMd = cur?.machine_markdown || cur?.markdown || '';
    const humanMd = cur?.human_markdown || '';
    const activeTitle = isHumanVer ? (cur?.human_title || `人工调整计划 · ${S.briefingDate || ''}`) : (cur?.title || '');
    const md = isPb ? S.briefingPlaybook : (isWk ? '' : (isHumanVer ? humanMd : (isDaily ? machineMd : (cur?.markdown || ''))));

    const dateBadge = $('bfDateBadge');
    const updTxt = $('bfUpdatedTxt');
    if (dateBadge) {
      dateBadge.textContent = isPb
        ? '📖 Playbook'
        : (isWk
          ? `📊 ${S.weeklyData?.week || 'Weekly'}`
          : (isBt ? '🧪 Backtest' : (S.briefingDate || '--')));
    }
    if (updTxt) {
      if (isPb) updTxt.textContent = '个人交易系统与赛道逻辑基准（100% 源自你确立的规则）';
      else if (isWk) updTxt.textContent = '周度汇总验证，防止按单日行情过度拟合';
      else if (isBt) {
        const bm = S.backtestData?.meta;
        updTxt.textContent = bm
          ? `${bm.startDate} → ${bm.endDate} · ${bm.symbolCount} 只标的 · 耗时 ${bm.elapsedMs}ms`
          : '全盘 76 只标的（宏观 + ETF + 个股）零前视回测';
      } else if (isHumanVer) {
        updTxt.textContent = hasHuman
          ? `人工调整版 · 更新于 ${(cur.human_updated_at || '').replace('T', ' ').slice(0, 19)}`
          : '人工调整版（尚未创建，可从机器原版一键拷贝）';
      } else if (cur) {
        updTxt.textContent = isDaily
          ? `🤖 机器原版 · 更新于 ${(cur.updated_at || '').replace('T', ' ').slice(0, 19)}`
          : `更新于 ${(cur.updated_at || '').replace('T', ' ').slice(0, 19)}${cur.edited_by_user ? ' · 已润色' : ' · 自动生成'}`;
      } else updTxt.textContent = '加载中…';
    }

    // 双版本早报提示条（保护机器原版不被误覆盖）
    const verBanner = $('bfVersionBanner');
    if (verBanner) {
      if (isDaily && cur && !S.briefingEditing) {
        if (!isHumanVer) {
          verBanner.innerHTML = `
            <span>🤖 当前为 <b>机器原版</b>（系统自动生成，永久保留不被人工覆盖）。</span>
            <div class="bf-vb-acts">
              ${hasHuman
                ? `<button id="btnBannerToHuman" class="btn xs primary" type="button">✍️ 查看人工调整版</button>`
                : (S.canEdit ? `<button id="btnBannerCopyToHuman" class="btn xs primary" type="button">✍️ 拷贝到人工版并修改</button>` : '<span class="muted" style="font-size:11.5px">当日暂无人工调整版</span>')}
            </div>
          `;
        } else if (!hasHuman) {
          verBanner.innerHTML = `
            <span>✍️ 当前日期尚未创建 <b>人工调整版</b>，不会影响机器原版。</span>
            <div class="bf-vb-acts">
              ${S.canEdit ? `
                <button id="btnBannerCopyToHuman" class="btn xs primary" type="button">📋 从机器原版拷贝并修改</button>
                <button id="btnBannerBlankHuman" class="btn xs" type="button">✎ 空白撰写人工计划</button>
              ` : '<span class="muted" style="font-size:11.5px">仅管理员可创建人工调整版</span>'}
            </div>
          `;
        } else {
          verBanner.innerHTML = `
            <span>✍️ 当前为 <b>人工调整版</b>（记录你的 Override、删减或仓位计划；随时可切回「🤖 机器原版」对照）。</span>
            <div class="bf-vb-acts">
              <button id="btnBannerToMachine" class="btn xs" type="button">🤖 对照机器原版</button>
              ${S.canEdit ? `<button id="btnBannerEditHuman" class="btn xs primary" type="button">✎ 编辑人工版</button>` : ''}
            </div>
          `;
        }
        verBanner.classList.remove('hidden');
        $('btnBannerToHuman')?.addEventListener('click', () => { S.briefingVersion = 'human'; S.briefingEditing = false; renderBriefingView(); });
        $('btnBannerToMachine')?.addEventListener('click', () => { S.briefingVersion = 'machine'; S.briefingEditing = false; renderBriefingView(); });
        $('btnBannerEditHuman')?.addEventListener('click', () => { S.briefingVersion = 'human'; S.briefingEditing = true; renderBriefingView(); });
        $('btnBannerCopyToHuman')?.addEventListener('click', () => {
          S.briefingVersion = 'human';
          S.briefingEditing = true;
          renderBriefingView();
          if ($('bfTitleIn') && !$('bfTitleIn').value.trim()) {
            $('bfTitleIn').value = `人工调整计划 · ${S.briefingDate || ''}`;
          }
          if ($('bfMarkdownIn') && !$('bfMarkdownIn').value.trim()) {
            $('bfMarkdownIn').value = `> **人工调整 / Override 说明**：在此记录今天对机器早报的修正、方向取舍或特殊事件过滤。\n\n` + machineMd;
          }
          toast('已从机器原版拷贝到人工调整版，修改后点「💾 保存」即可 ✓');
        });
        $('btnBannerBlankHuman')?.addEventListener('click', () => {
          S.briefingVersion = 'human';
          S.briefingEditing = true;
          renderBriefingView();
          if ($('bfTitleIn')) $('bfTitleIn').value = `人工调整计划 · ${S.briefingDate || ''}`;
          if ($('bfMarkdownIn')) $('bfMarkdownIn').value = `# 人工调整交易计划 · ${S.briefingDate || ''}\n\n## 今日核心判断与 Override\n- \n\n## 重点盯盘资产与价位\n- \n\n## 今日风控底线\n- \n`;
        });
      } else {
        verBanner.classList.add('hidden');
        verBanner.innerHTML = '';
      }
    }

    const canWrite = S.canEdit && (isDaily || isRev);
    $('btnBriefingCsv')?.classList.toggle('hidden', !(isRev || isWk || isBt));
    $('btnBriefingPdf')?.classList.toggle('hidden', isBt);
    $('btnBriefingCopy')?.classList.toggle('hidden', isWk || isBt);
    $('btnBriefingRegen')?.classList.toggle('hidden', !(canWrite && (!isDaily || !isHumanVer)));
    $('btnBriefingEditToggle')?.classList.toggle('hidden', !canWrite);
    $('btnBriefingSave')?.classList.toggle('hidden', !(canWrite && S.briefingEditing));
    if ($('btnBriefingEditToggle')) {
      $('btnBriefingEditToggle').textContent = S.briefingEditing ? '👁 预览' : (isDaily && !isHumanVer ? '✍️ 调整计划' : '✎ 编辑');
    }

    $('bfReader').classList.toggle('hidden', isWk || isBt || (S.briefingEditing && canWrite));
    $('bfEditorWrap').classList.toggle('hidden', !(S.briefingEditing && canWrite));
    if (S.briefingEditing && canWrite) {
      destroyBriefingCharts();
      destroyBacktestChart();
      $('bfLedgerMount')?.classList.add('hidden');
      $('bfManualReviewMount')?.classList.add('hidden');
      $('bfTitleIn').value = activeTitle;
      $('bfMarkdownIn').value = md;
    } else if (isBt) {
      destroyBriefingCharts();
      $('bfManualReviewMount')?.classList.add('hidden');
      renderBacktestDashboard();
    } else if (isWk) {
      destroyBriefingCharts();
      destroyBacktestChart();
      $('bfManualReviewMount')?.classList.add('hidden');
      renderWeeklyDashboard();
    } else {
      destroyBriefingCharts();
      destroyBacktestChart();
      renderReviewLedger();
      renderManualReviewBox();
      if (isHumanVer && !humanMd) {
        $('bfReader').innerHTML = `<div class="muted" style="padding:26px 8px;text-align:center">今日尚未创建人工调整版交易计划。点击上方「📋 从机器原版拷贝并修改」即可在不改动机器原版的前提下记录你的调整。</div>`;
      } else {
        $('bfReader').innerHTML = renderSimpleMarkdown(md);
        mountBriefingCharts();
      }
    }
  }

  async function mountBriefingCharts() {
    const reader = $('bfReader');
    if (!reader) return;
    const nodes = [...reader.querySelectorAll('[data-bf-spec]')];
    if (!nodes.length) return;
    const specs = [...new Set(nodes.map((n) => n.dataset.bfSpec).filter(Boolean))];
    reader.querySelectorAll('[data-zsym]').forEach((el) => {
      el.addEventListener('click', () => openZoomModal(el.dataset.zsym, 'mtf'));
    });
    const isReviewCharts = nodes.some((n) => n.dataset.bfReview === '1');
    const revDate = S.briefingDate || S.reviewCurrent?.review_date || S.today;
    try {
      const url = isReviewCharts
        ? `/api/reviews/charts?review_date=${encodeURIComponent(revDate)}&specs=${encodeURIComponent(specs.join(','))}`
        : `/api/briefings/charts?specs=${encodeURIComponent(specs.join(','))}&extended=${S.morningExt ? 'true' : 'false'}`;
      const res = await api('GET', url);
      const map = res.charts || {};
      nodes.forEach((card) => {
        const sp = card.dataset.bfSpec;
        const item = map[sp];
        const canvasEl = card.querySelector(`[data-bf-canvas="${CSS.escape(sp)}"]`);
        const subEl = card.querySelector(`[data-bf-sub="${CSS.escape(sp)}"]`);
        if (!canvasEl || !item || !(item.candles || []).length) {
          if (subEl) subEl.textContent = '暂无缓存';
          return;
        }
        const bars = item.candles;
        const iv = item.interval;
        const isIntraday = iv !== '1wk' && iv !== '1d';
        const rng = item.range || {};
        const pct = item.changePct;
        const pctStr = pct != null ? `${pct >= 0 ? '+' : ''}${Number(pct).toFixed(2)}%` : '';
        if (subEl) {
          const posStr = rng.posPct != null ? `区间 ${rng.posPct}%` : '';
          subEl.textContent = `${fmtPrice(item.lastPrice)} ${pctStr} · ${posStr}`.trim();
        }
        const th = chartThemeOpts(10);
        const rightPad = iv === '15m' ? 22 : (iv === '4h' ? 20 : 12);
        const chart = LightweightCharts.createChart(canvasEl, {
          width: canvasEl.clientWidth || 420,
          height: canvasEl.clientHeight || 296,
          layout: th.layout,
          grid: th.grid,
          crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
          rightPriceScale: {
            borderColor: th.rightPriceScale.borderColor,
            borderVisible: true,
            autoScale: true,
            scaleMargins: { top: 0.11, bottom: 0.11 },
          },
          timeScale: {
            borderColor: th.timeScale.borderColor,
            borderVisible: true,
            timeVisible: isIntraday,
            secondsVisible: false,
            rightOffset: rightPad,
            tickMarkFormatter: (t, type) => fmtUtc8Tick(t, type, isIntraday),
          },
          ...utc8ChartOpts(isIntraday),
          ...FULL_CHART_INTERACTION,
        });
        const seriesExtra = {};
        if (iv === '15m' && item.plan) {
          const pVals = [item.plan.sl, item.plan.entry, item.plan.tp1];
          seriesExtra.autoscaleInfoProvider = (orig) => {
            const r = orig();
            if (!r || !r.priceRange) return r;
            return {
              priceRange: {
                minValue: Math.min(r.priceRange.minValue, ...pVals),
                maxValue: Math.max(r.priceRange.maxValue, ...pVals),
              },
              margins: r.margins,
            };
          };
        }
        const series = addMainPriceSeries(chart, bars, seriesExtra);

        EMA_LINES.forEach((cfg) => {
          const pts = calcEma(bars, cfg.period);
          if (!pts.length) return;
          const ls = chart.addLineSeries({
            color: cfg.color,
            lineWidth: cfg.width,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
            // 不让远端 EMA200 拉歪纵轴，保证 K 线始终居中填满 75%–80% 高度
            autoscaleInfoProvider: () => null,
          });
          ls.setData(pts);
        });

        const barTimes = new Set(bars.map((b) => b.time));
        const markers = [];
        if ((iv === '1wk' || iv === '4h') && rng.high != null && rng.low != null) {
          const hiLbl = iv === '1wk' ? '周高' : '4H高';
          const loLbl = iv === '1wk' ? '周低' : '4H低';
          series.createPriceLine({
            price: rng.high, color: '#dc2626', lineWidth: 1,
            lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: true,
            title: `${hiLbl} ${fmtPrice(rng.high)}`,
          });
          series.createPriceLine({
            price: rng.low, color: '#16a34a', lineWidth: 1,
            lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: true,
            title: `${loLbl} ${fmtPrice(rng.low)}`,
          });
        }
        if (iv === '15m' && item.plan) {
          const pl = item.plan;
          series.createPriceLine({ price: pl.entry, color: '#2563eb', lineWidth: 2, lineStyle: LightweightCharts.LineStyle.Solid, axisLabelVisible: true, title: `Entry ${fmtPrice(pl.entry)}` });
          series.createPriceLine({ price: pl.sl, color: '#dc2626', lineWidth: 2, lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: true, title: `SL ${pl.slPct}%` });
          series.createPriceLine({ price: pl.tp1, color: '#16a34a', lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: true, title: `TP1 ${pl.tp1Pct > 0 ? '+' : ''}${pl.tp1Pct}%` });
        }
        (item.wicks || []).forEach((w) => {
          if (!barTimes.has(w.time)) return;
          const isShort = w.bias === 'short';
          const isEngulf = String(w.kind || '').includes('engulf');
          const lbl = isEngulf
            ? (isShort ? `看跌吞没 ${fmtPrice(w.high)}` : `看涨吞没 ${fmtPrice(w.low)}`)
            : (isShort ? `长上影 ${fmtPrice(w.high)}` : `长下影 ${fmtPrice(w.low)}`);
          markers.push({
            time: w.time,
            position: isShort ? 'aboveBar' : 'belowBar',
            color: isShort ? '#ea580c' : '#0d9488',
            shape: isShort ? 'arrowDown' : 'arrowUp',
            text: lbl,
          });
        });
        if (item.fade && barTimes.has(item.fade.time)) {
          markers.push({
            time: item.fade.time,
            position: item.fade.bias === 'short' ? 'aboveBar' : 'belowBar',
            color: '#9333ea',
            shape: 'circle',
            text: item.fade.label,
          });
        }
        const revSigs = Array.isArray(item.reviewSignals) ? item.reviewSignals : [];
        const priceLines = [];
        if (iv === '15m' && revSigs.length) {
          // 标出当日每笔 15M 信号触发点与结果（✓+2R / ✕-1R / 平），并在图上画出代表信号的 Entry/SL/TP
          revSigs.forEach((rs) => {
            const tMark = barTimes.has(rs.signal_ts) ? rs.signal_ts : (barTimes.has(rs.close_ts - 900) ? rs.close_ts - 900 : null);
            if (!tMark) return;
            const isShort = rs.direction === 'short';
            const clr = rs.outcome === 'win' ? '#16a34a' : (rs.outcome === 'loss' ? '#dc2626' : '#64748b');
            const outTag = rs.outcome === 'win' ? `✓+${Number(rs.pnl_r).toFixed(1)}R` : (rs.outcome === 'loss' ? '✕-1R' : '平');
            markers.push({
              time: tMark,
              position: isShort ? 'aboveBar' : 'belowBar',
              color: clr,
              shape: isShort ? 'arrowDown' : 'arrowUp',
              text: `${isShort ? '空' : '多'}${outTag}`,
            });
          });
          // 默认把最新一条 4H共振（或最新一条）信号的 Entry / SL / TP 画在 15M 图上；点击上方台账任意行可切换
          const focal = [...revSigs].reverse().find((x) => x.aligned_4h) || revSigs[revSigs.length - 1];
          if (focal) {
            priceLines.push(
              series.createPriceLine({ price: focal.entry_price, color: '#2563eb', lineWidth: 2, lineStyle: LightweightCharts.LineStyle.Solid, axisLabelVisible: true, title: `Entry ${fmtPrice(focal.entry_price)}` }),
              series.createPriceLine({ price: focal.sl_price, color: '#dc2626', lineWidth: 2, lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: true, title: `SL -${focal.risk_pct}%` }),
              series.createPriceLine({ price: focal.tp_price, color: '#16a34a', lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: true, title: `TP +2R` }),
            );
          }
        }
        if (markers.length) {
          markers.sort((a, b) => a.time - b.time);
          series.setMarkers(markers);
        }
        const defVis = iv === '1wk' ? 78 : (iv === '4h' ? 115 : (revSigs.length ? Math.min(bars.length, 120) : 88));
        resetChartAxes(chart, bars.length, defVis, rightPad);
        briefingCharts.push({ chart, series, spec: sp, card, symbol: item.symbol, isReview15m: iv === '15m' && isReviewCharts, priceLines });

        const shotBtn = card.querySelector(`[data-bf-shot="${CSS.escape(sp)}"]`);
        shotBtn?.addEventListener('click', () => {
          try {
            const shot = chart.takeScreenshot();
            const link = document.createElement('a');
            link.download = `${item.symbol}_${iv}_${S.briefingDate || 'chart'}.png`;
            link.href = shot.toDataURL('image/png');
            link.click();
            toast(`已保存 ${item.symbol} ${iv.toUpperCase()} 标注图 ✓`);
          } catch {
            toast('截图保存失败');
          }
        });
      });
    } catch {}
  }

  async function loadBriefingIndex() {
    try {
      const [bfRes, rvRes] = await Promise.all([
        api('GET', '/api/briefings'),
        api('GET', '/api/reviews').catch(() => ({ items: [], current: null })),
      ]);
      S.briefingItems = bfRes.items || [];
      S.briefingPlaybook = bfRes.playbook || '';
      S.reviewItems = rvRes.items || [];
      S.latestTradingDate = bfRes.latestTradingDate || rvRes.latestTradingDate || bfRes.today;
      if (!S.briefingCurrent || S.briefingDate === S.latestTradingDate) {
        S.briefingCurrent = bfRes.current;
      }
      if (!S.reviewCurrent && rvRes.current) {
        S.reviewCurrent = rvRes.current;
      }
      if (!S.briefingDate) {
        S.briefingDate = S.briefingMode === 'review'
          ? (rvRes.current?.review_date || bfRes.current?.brief_date || S.latestTradingDate)
          : (bfRes.current?.brief_date || rvRes.current?.review_date || S.latestTradingDate);
      }
      if (S.briefingMode === 'backtest') {
        await loadBacktest(false);
        return;
      }
      if (S.briefingMode === 'weekly') {
        await loadWeeklyReview(S.weeklySelected);
        return;
      }
      if (S.briefingMode === 'review' && S.briefingDate && S.reviewCurrent?.review_date !== S.briefingDate) {
        await loadReviewDate(S.briefingDate, false);
        return;
      }
      if (S.briefingMode === 'daily' && S.briefingDate && S.briefingCurrent?.brief_date !== S.briefingDate) {
        await loadBriefingDate(S.briefingDate, false);
        return;
      }
      renderBriefingView();
    } catch (e) {
      toast(`早报/复盘加载失败：${e.message}`);
    }
  }

  async function loadBriefingDate(dateStr, regenerate = false) {
    S.briefingMode = 'daily';
    S.briefingEditing = false;
    S.briefingDate = dateStr;
    try {
      const res = await api('GET', `/api/briefings/${encodeURIComponent(dateStr)}?regenerate=${regenerate ? 'true' : 'false'}`);
      S.briefingCurrent = res.item;
      S.briefingItems = res.items || S.briefingItems;
      renderBriefingView();
      if (regenerate) toast('已按当前最新行情重新生成每日早报 ✓');
    } catch (e) {
      toast(`早报读取失败：${e.message}`);
    }
  }

  async function loadReviewDate(dateStr, regenerate = false) {
    S.briefingMode = 'review';
    S.briefingEditing = false;
    S.briefingDate = dateStr;
    S.reviewAssetFilter = 'ALL';
    try {
      const res = await api('GET', `/api/reviews/${encodeURIComponent(dateStr)}?regenerate=${regenerate ? 'true' : 'false'}`);
      S.reviewCurrent = res.item;
      S.reviewItems = res.items || S.reviewItems;
      renderBriefingView();
      if (regenerate) toast('已按 24h 收盘 K 线重新回测生成当日复盘 ✓');
    } catch (e) {
      toast(`复盘读取失败：${e.message}`);
    }
  }

  async function loadWeeklyReview(weekKey = '') {
    S.briefingMode = 'weekly';
    S.briefingEditing = false;
    S.weeklySelected = weekKey;
    try {
      const res = await api('GET', `/api/reviews/weekly?week=${encodeURIComponent(weekKey || '')}`);
      S.weeklyData = res;
      S.weeklySelected = res.week || weekKey;
      renderBriefingView();
    } catch (e) {
      toast(`每周汇总加载失败：${e.message}`);
    }
  }

  function switchView(name) {
    const view = ['morning', 'briefing', 'journal', 'rules'].includes(name) ? name : 'morning';
    document.querySelectorAll('.nav-btn').forEach((b) => b.classList.toggle('on', b.dataset.view === view));
    $('viewMorning').classList.toggle('hidden', view !== 'morning');
    $('viewBriefing').classList.toggle('hidden', view !== 'briefing');
    $('viewJournal').classList.toggle('hidden', view !== 'journal');
    $('viewRules').classList.toggle('hidden', view !== 'rules');
    // 盘前波动教练只属于盘前计划，切走时自动收起抽屉
    if (view !== 'morning') closeCoachDrawer();
    if (view === 'morning') {
      syncPlanNavDot();
      if (!S.morningLoaded) loadMorningDesk({ force: false });
      else syncCoachBadgeAndFreshness();
    }
    if (view === 'briefing') {
      loadBriefingIndex();
    }
    if (view === 'journal') {
      renderEditor();
    }
    if (view === 'rules') {
      renderRulesView();
      loadCalendarMonth(S.calMonth);
    }
  }

  // ---------- Events & Boot ----------
  function bindEvents() {
    document.querySelectorAll('.nav-btn').forEach((b) => b.addEventListener('click', () => switchView(b.dataset.view)));

    $('btnNewEntry').addEventListener('click', createNewEntry);
    $('btnOrganize').addEventListener('click', organizeCurrentEntry);
    $('btnToggleDictation').addEventListener('click', () => setDictationCollapsed(!S.dictationCollapsed));
    $('searchInput').addEventListener('input', renderEntryList);

    // Inline Hashtag Picker
    $('btnToggleTagPicker').addEventListener('click', (ev) => {
      ev.stopPropagation();
      $('tagPickerPop').classList.toggle('hidden');
      if (!$('tagPickerPop').classList.contains('hidden')) $('customTagIn').focus();
    });
    $('customTagIn').addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') {
        ev.preventDefault();
        const raw = ($('customTagIn').value || '').trim().replace(/^#+/, '');
        if (!raw) return;
        const cur = activeEntry();
        if (!cur) return;
        const set = new Set(cur.bias_tags || []);
        set.add(raw);
        cur.bias_tags = [...set];
        $('customTagIn').value = '';
        renderHashtags(cur);
        scheduleSave();
      }
    });
    document.addEventListener('click', (ev) => {
      const pop = $('tagPickerPop');
      if (pop && !pop.classList.contains('hidden') && !pop.contains(ev.target) && ev.target !== $('btnToggleTagPicker')) {
        pop.classList.add('hidden');
      }
      const spop = $('symPickerPop');
      if (spop && !spop.classList.contains('hidden') && !spop.contains(ev.target) && ev.target !== $('btnInsertSym')) {
        spop.classList.add('hidden');
      }
    });

    // Insert Inline K-Line Thumbnail Popover
    const QUICK_CHART_SYMS = ['SPX', 'NDX', 'NVDA', 'SMH', 'QQQ', 'MU', 'TSLA', 'AAPL', 'GOOG', 'AMZN', 'GOLD', 'BTC', 'VIX'];
    const addInlineSym = (rawInput) => {
      const raw = (rawInput || '').trim().replace(/^[/$\s]+/, '').toUpperCase();
      if (!raw) { toast('请输入标的代码或点击下方常用标的'); $('insertSymIn').focus(); return; }
      const cur = activeEntry();
      if (!cur) return;
      const existing = [...new Set((cur.symbols && cur.symbols.length) ? cur.symbols : (cur.symbol ? [cur.symbol] : []))];
      if (existing.includes(raw)) {
        toast(`${raw} 小图已在文章底部`);
        $('symPickerPop').classList.add('hidden');
        return;
      }
      cur.symbols = [...existing, raw].slice(0, 12);
      $('insertSymIn').value = '';
      $('symPickerPop').classList.add('hidden');
      renderInlineChartThumbs(cur);
      scheduleSave();
      toast(`已插入 ${raw} K 线小图 ✓`);
    };
    const renderSymPicker = () => {
      const cur = activeEntry();
      const existing = new Set((cur?.symbols && cur.symbols.length) ? cur.symbols : (cur?.symbol ? [cur.symbol] : []));
      $('symPresets').innerHTML = QUICK_CHART_SYMS.map((s) =>
        `<button type="button" class="tag-preset-btn ${existing.has(s) ? 'on' : ''}" data-qsym="${s}">${s}</button>`
      ).join('');
      $('symPresets').querySelectorAll('[data-qsym]').forEach((b) => {
        b.addEventListener('click', () => addInlineSym(b.dataset.qsym));
      });
    };
    $('btnInsertSym').addEventListener('click', (ev) => {
      ev.stopPropagation();
      renderSymPicker();
      $('symPickerPop').classList.toggle('hidden');
      if (!$('symPickerPop').classList.contains('hidden')) $('insertSymIn').focus();
    });
    $('btnInsertSymConfirm').addEventListener('click', () => addInlineSym($('insertSymIn').value));
    $('insertSymIn').addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') { ev.preventDefault(); addInlineSym($('insertSymIn').value); }
    });

    document.querySelectorAll('.pin-btn').forEach((b) => {
      b.addEventListener('click', () => {
        S.pinKind = b.dataset.kind;
        document.querySelectorAll('.pin-btn').forEach((x) => x.classList.toggle('on', x.dataset.kind === S.pinKind));
      });
    });

    const cmd = $('cmdInput');
    cmd.addEventListener('focus', () => renderCmdMenu(cmd.value));
    cmd.addEventListener('input', () => renderCmdMenu(cmd.value));
    cmd.addEventListener('blur', () => setTimeout(() => $('cmdMenu').classList.add('hidden'), 150));
    cmd.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') { ev.preventDefault(); runSlashCommand(cmd.value); }
      else if (ev.key === 'Escape') { $('cmdMenu').classList.add('hidden'); cmd.blur(); }
    });

    window.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape') {
        if (!$('zoomModal').classList.contains('hidden')) { closeZoomModal(); return; }
        if (!$('cacheModal').classList.contains('hidden')) { closeCacheModal(); return; }
        if (!$('coachDrawer').classList.contains('hidden')) { closeCoachDrawer(); return; }
        if (!$('tagPickerPop').classList.contains('hidden')) { $('tagPickerPop').classList.add('hidden'); return; }
        if (!$('symPickerPop').classList.contains('hidden')) { $('symPickerPop').classList.add('hidden'); return; }
      }
      if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === 'k') {
        ev.preventDefault(); cmd.focus(); cmd.select(); return;
      }
      const tag = (document.activeElement?.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
      if (ev.key === '/') { ev.preventDefault(); cmd.focus(); }
      else if (['1', '2', '3', '4'].includes(ev.key)) {
        const map = { '1': 'buy', '2': 'sell', '3': 'missed', '4': 'mistake' };
        S.pinKind = map[ev.key];
        document.querySelectorAll('.pin-btn').forEach((x) => x.classList.toggle('on', x.dataset.kind === S.pinKind));
      }
    });

    ['edTitle', 'edDate', 'edOutcome', 'edPnl', 'edRaw', 'edContext', 'edExec', 'edDidRight', 'edShould', 'edTakeaway'].forEach((id) => {
      const el = $(id);
      if (!el) return;
      el.addEventListener('input', () => {
        if (el.classList.contains('prose-in')) autoGrowTextarea(el);
        scheduleSave();
      });
      el.addEventListener('change', scheduleSave);
    });
    ['edRaw', 'edContext', 'edExec', 'edDidRight', 'edShould'].forEach((id) => {
      const el = $(id);
      if (!el) return;
      el.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter' && !ev.shiftKey) {
          const before = el.value.slice(0, el.selectionStart);
          const line = before.split('\n').pop().trim();
          if (/^\/[A-Za-z0-9._^-]{1,12}(\s+(5m|15m|30m|1h|4h|1d|1wk))?$/i.test(line)) {
            ev.preventDefault();
            runSlashCommand(line);
          }
        }
      });
    });

    $('btnDelEntry').addEventListener('click', async () => {
      const cur = activeEntry();
      if (!cur || !confirm(`确定删除「${cur.title}」吗？`)) return;
      const res = await api('DELETE', `/api/entries/${cur.id}`);
      S.entries = S.entries.filter((x) => x.id !== cur.id);
      S.activeEntryId = S.entries[0]?.id || null;
      S.stats = res.stats;
      renderEntryList();
      if (S.activeEntryId) renderEditor();
      else await createNewEntry();
    });

    $('btnPromoteRule').addEventListener('click', async () => {
      const cur = activeEntry();
      const text = ($('edTakeaway').value || '').trim();
      if (!text) { toast('请先在「下次学到了什么」里写一句规则'); return; }
      const res = await api('POST', '/api/rules', { entry_id: cur?.id || null, symbol: cur?.symbol || S.symbol, rule_text: text });
      S.rules.unshift(res.rule);
      toast('已收入交易纪律库 ★');
    });

    $('btnAddRule').addEventListener('click', async () => {
      const text = ($('newRuleIn').value || '').trim();
      if (!text) return;
      const res = await api('POST', '/api/rules', { rule_text: text });
      S.rules.unshift(res.rule);
      $('newRuleIn').value = '';
      renderRulesView();
    });

    $('btnAiReview').addEventListener('click', async () => {
      const box = $('aiReviewBox');
      box.classList.remove('hidden');
      box.textContent = `正在用 ${S.aiModels.pro}（深度思考）审计你近期的交易复盘与 Should have done 模式…`;
      try {
        const res = await api('POST', '/api/ai/review', {});
        box.textContent = res.model ? `${res.reply}\n\n— 模型：${res.model}` : res.reply;
      } catch (e) {
        box.textContent = `分析失败：${e.message}`;
      }
    });

    // Slide-Out Coach Drawer & Cache Modal & Calendar events
    $('btnCoachClose').addEventListener('click', closeCoachDrawer);
    $('coachBackdrop').addEventListener('click', closeCoachDrawer);
    $('btnCoachToPlan').addEventListener('click', applyCoachToTodayPlan);
    $('btnOpenCache').addEventListener('click', openCacheModal);
    $('btnThemeToggle')?.addEventListener('click', () => {
      applyTheme(isDarkTheme() ? 'light' : 'dark');
    });
    applyTheme(isDarkTheme() ? 'dark' : 'light');

    $('btnMtfMacd')?.addEventListener('click', () => {
      S.mtfShowMacd = !S.mtfShowMacd;
      $('btnMtfMacd').classList.toggle('on', S.mtfShowMacd);
      if (S.zoomSymbol && S.zoomInterval === 'mtf') {
        renderMtfModal(S.zoomSymbol, S.zoomSide);
      }
    });

    const triggerSoundCheck = async () => {
      playSignalChime('sniper');
      if (typeof Notification !== 'undefined' && Notification.permission === 'default') {
        try { await Notification.requestPermission(); } catch {}
      }
      if (S.view !== 'morning') switchView('morning');
      $('signalRail')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      toast(S.activeAlerts.length
        ? `🔔 声音提醒已就绪，左侧栏共 ${S.activeAlerts.length} 条信号（最新在最上）`
        : '🔔 声音提醒已常开（当前 6 大资产暂无新触发信号）');
    };
    $('btnAlertToggle')?.addEventListener('click', triggerSoundCheck);
    $('btnSignalSoundTest')?.addEventListener('click', triggerSoundCheck);
    $('btnCacheClose').addEventListener('click', closeCacheModal);
    $('cacheModal').addEventListener('click', (ev) => {
      if (ev.target === $('cacheModal')) closeCacheModal();
    });
    $('morningFreshness').addEventListener('click', () => {
      loadMorningDesk({ force: true });
    });
    $('edDate').addEventListener('change', () => {
      renderArticlePlanSnapshot($('edDate').value);
    });
    $('btnCalPrev').addEventListener('click', () => loadCalendarMonth(shiftMonth(S.calMonth || S.today.slice(0, 7), -1)));
    $('btnCalNext').addEventListener('click', () => loadCalendarMonth(shiftMonth(S.calMonth || S.today.slice(0, 7), 1)));
    $('btnCalToday').addEventListener('click', () => {
      S.selectedCalDate = S.today;
      loadCalendarMonth(S.today.slice(0, 7));
    });

    $('btnCoachSend').addEventListener('click', () => sendCoachMessage());
    $('coachInput').addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); sendCoachMessage(); }
    });
    document.querySelectorAll('.q-chip').forEach((b) => {
      b.addEventListener('click', () => sendCoachMessage(b.dataset.qmsg));
    });
    $('btnCoachReset').addEventListener('click', async () => {
      const btn = $('btnCoachReset');
      btn.disabled = true;
      try {
        const res = await api('POST', '/api/coach/reset');
        if (res.summary) {
          S.morningSummary = res.summary;
          renderThermometer();
        }
        S.coachMessages = res.messages;
        renderCoachDrawer();
        toast('已按最新实时行情重扫并更新提问 ✓');
      } catch (e) {
        toast(`重扫失败：${e.message}`);
      } finally {
        btn.disabled = false;
      }
    });
    $('btnCoachCommit').addEventListener('click', async () => {
      try {
        const res = await api('POST', '/api/coach/commit');
        S.entries.unshift(res.entry);
        S.activeEntryId = res.entry.id;
        S.stats = res.stats;
        renderEntryList();
        renderEditor();
        closeCoachDrawer();
        switchView('journal');
        toast('已将本次推演存入复盘日记，可点「✦ Gemini 一键归类」结构化！');
      } catch (e) {
        toast(e.message);
      }
    });

    $('btnImportCsv').addEventListener('click', async () => {
      try {
        const res = await api('POST', '/api/candles/import-csv', {
          symbol: $('csvSym').value, interval: $('csvIv').value, csv_text: $('csvText').value,
        });
        S.cache = res.cache;
        renderCacheView();
        toast(`已导入 ${res.barCount} 根 K 线到本地 SQLite`);
      } catch (e) {
        toast(e.message);
      }
    });

    window.addEventListener('paste', async (ev) => {
      if (!S.canEdit) return;
      const items = ev.clipboardData?.items || [];
      for (const it of items) {
        if (it.type && it.type.startsWith('image/')) {
          ev.preventDefault();
          const file = it.getAsFile();
          if (file) await uploadImageFile(file);
          break;
        }
      }
    });
    $('imgFileIn').addEventListener('change', async (ev) => {
      const file = ev.target.files?.[0];
      if (file) await uploadImageFile(file);
      ev.target.value = '';
    });
    $('lightbox').addEventListener('click', () => $('lightbox').classList.add('hidden'));

    // Daily Briefing / Newsletter events
    $('btnBriefingPdf')?.addEventListener('click', async () => {
      const btn = $('btnBriefingPdf');
      if (S.briefingEditing) {
        S.briefingEditing = false;
        renderBriefingView();
        await new Promise((r) => setTimeout(r, 400));
      }
      const reader = $('bfReader');
      if (!reader) return;
      const origTxt = btn?.textContent || '📄 保存 PDF';
      if (btn) { btn.disabled = true; btn.textContent = '⏳ 生成 PDF…'; }
      try {
        // 先将所有实盘 Canvas 图表烘焙成高清 PNG，并克隆一份干净 DOM 发往后端直接生成 .pdf 下载
        const shotMap = new Map();
        briefingCharts.forEach((it) => {
          try {
            shotMap.set(it.spec, it.chart.takeScreenshot().toDataURL('image/png'));
          } catch {}
        });
        const clone = reader.cloneNode(true);
        clone.querySelectorAll('.bf-chart-card').forEach((card) => {
          const sp = card.dataset.bfSpec || '';
          const img = card.querySelector('.bf-print-img');
          if (img && shotMap.has(sp)) img.setAttribute('src', shotMap.get(sp));
          else if (img) img.remove();
          card.querySelectorAll('.bf-chart-canvas, .bf-chart-acts').forEach((el) => el.remove());
        });
        // 复盘 / 周度模式一并把台账 KPI、手动复盘与表格拼入 PDF
        const ledger = $('bfLedgerMount');
        let ledgerHtml = '';
        if (ledger && !ledger.classList.contains('hidden')) {
          const lClone = ledger.cloneNode(true);
          lClone.querySelectorAll('.rl-filter-bar, .wk-sel').forEach((el) => el.remove());
          ledgerHtml = lClone.innerHTML;
        }
        let manualHtml = '';
        if (S.briefingMode === 'review' && S.reviewCurrent && (S.reviewCurrent.manual_review || S.reviewCurrent.actual_pnl)) {
          const rv = S.reviewCurrent;
          manualHtml = `<blockquote><b>✍️ 我的手动复盘 &amp; 实盘记录</b>`
            + (rv.actual_pnl ? ` · 实盘 P&amp;L：<code>${esc(rv.actual_pnl)}</code>` : '')
            + (rv.actual_trades !== null && rv.actual_trades !== undefined ? `（${esc(rv.actual_trades)} 笔）` : '')
            + (rv.manual_review ? `<br>${esc(rv.manual_review).replace(/\n/g, '<br>')}` : '')
            + `</blockquote>`;
        }
        const fileBase = S.briefingMode === 'playbook'
          ? 'Trading-Playbook'
          : (S.briefingMode === 'weekly'
            ? `Weekly-Iteration-${S.weeklyData?.week || S.today}`
            : (S.briefingMode === 'review'
              ? `Daily-Review-${S.briefingDate || S.today}`
              : (S.briefingVersion === 'human'
                ? `Human-Plan-${S.briefingDate || S.today}`
                : `Daily-Market-Writeup-${S.briefingDate || S.today}`)));
        const res = await fetch('/api/briefings/export-pdf', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            title: fileBase,
            html: `${ledgerHtml}${manualHtml}${S.briefingMode === 'weekly' ? '' : clone.innerHTML}`,
            dark_charts: document.documentElement.dataset.theme === 'dark',
          }),
        });
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `${fileBase}.pdf`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1500);
        toast(`已直接下载 ${fileBase}.pdf ✓`);
      } catch (e) {
        // 若本地开发未装 WeasyPrint，则平滑回退到浏览器打印
        toast('后端 PDF 引擎不可用，已切回打印导出');
        briefingCharts.forEach((it) => {
          try {
            const img = it.card?.querySelector(`[data-bf-print="${CSS.escape(it.spec)}"]`);
            if (img) img.src = it.chart.takeScreenshot().toDataURL('image/png');
          } catch {}
        });
        window.print();
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = origTxt; }
      }
    });
    $('btnShowPlaybook')?.addEventListener('click', () => {
      S.briefingMode = 'playbook';
      S.briefingEditing = false;
      renderBriefingView();
    });
    $('btnShowWeekly')?.addEventListener('click', () => {
      loadWeeklyReview(S.weeklySelected);
    });
    $('btnShowBacktest')?.addEventListener('click', () => {
      loadBacktest(false);
    });
    document.querySelectorAll('#bfModeSeg [data-bfmode]').forEach((b) => {
      b.addEventListener('click', () => {
        const targetMode = b.dataset.bfmode;
        const d = S.briefingDate || S.latestTradingDate || S.today;
        if (targetMode === 'review') loadReviewDate(d, false);
        else loadBriefingDate(d, false);
      });
    });
    document.querySelectorAll('#bfVerSeg [data-bfver]').forEach((b) => {
      b.addEventListener('click', () => {
        S.briefingVersion = b.dataset.bfver === 'human' ? 'human' : 'machine';
        S.briefingEditing = false;
        renderBriefingView();
      });
    });
    $('btnBriefingCsv')?.addEventListener('click', () => {
      if (S.briefingMode === 'backtest') {
        const qs = buildBacktestQueryString(S.backtestParams);
        window.location.href = `/api/backtest/export-csv?${qs}`;
        toast('正在下载全盘回测 Excel 兼容 CSV 明细 ✓');
        return;
      }
      const qs = S.briefingMode === 'weekly'
        ? `week=${encodeURIComponent(S.weeklyData?.week || '')}`
        : `review_date=${encodeURIComponent(S.briefingDate || S.latestTradingDate || S.today)}`;
      window.location.href = `/api/reviews/export-csv?${qs}`;
      toast('正在下载 Excel 兼容 CSV 台账 ✓');
    });
    $('btnBriefingCopy')?.addEventListener('click', async () => {
      const curObj = S.briefingMode === 'review' ? S.reviewCurrent : S.briefingCurrent;
      const isHuman = S.briefingMode === 'daily' && S.briefingVersion === 'human';
      const rawMd = S.briefingMode === 'playbook'
        ? S.briefingPlaybook
        : (S.briefingEditing ? $('bfMarkdownIn').value : (isHuman ? (curObj?.human_markdown || '') : (curObj?.machine_markdown || curObj?.markdown || '')));
      if (!rawMd) return;
      const md = rawMd.replace(/^\[\[(?:CHARTS|REVIEW_CHARTS):([^\]]+)\]\]$/gm, (_, g) => `> [配图：${g.split(',').map((x) => x.trim().split('@')[0].replace(':', ' ').toUpperCase()).join(' / ')}]`);
      try {
        await navigator.clipboard.writeText(md);
        toast('已复制完整 Markdown ✓');
      } catch {
        toast('复制失败，请进入编辑框手动复制');
      }
    });
    $('btnBriefingRegen')?.addEventListener('click', () => {
      if (!S.briefingDate) return;
      if (S.briefingMode === 'review') loadReviewDate(S.briefingDate, true);
      else loadBriefingDate(S.briefingDate, true);
    });
    $('btnBriefingEditToggle')?.addEventListener('click', () => {
      // 在早报「机器原版」下点编辑时，自动切到「人工调整版」并预填机器原版（永不覆盖机器原版）
      if (!S.briefingEditing && S.briefingMode === 'daily' && S.briefingVersion === 'machine') {
        const cur = S.briefingCurrent;
        const machineMd = cur?.machine_markdown || cur?.markdown || '';
        const hasH = Boolean(cur?.has_human_version);
        S.briefingVersion = 'human';
        S.briefingEditing = true;
        renderBriefingView();
        if (!hasH && $('bfMarkdownIn') && !$('bfMarkdownIn').value.trim()) {
          $('bfTitleIn').value = `人工调整计划 · ${S.briefingDate || ''}`;
          $('bfMarkdownIn').value = `> **人工调整 / Override 说明**：\n\n` + machineMd;
          toast('已切换至「✍️ 人工调整版」并拷贝机器原版，原版保持不变 ✓');
        }
        return;
      }
      S.briefingEditing = !S.briefingEditing;
      renderBriefingView();
    });
    $('btnBriefingSave')?.addEventListener('click', async () => {
      if (!S.briefingDate || !S.canEdit) return;
      try {
        if (S.briefingMode === 'review') {
          const res = await api('PUT', `/api/reviews/${encodeURIComponent(S.briefingDate)}`, {
            title: $('bfTitleIn').value,
            markdown: $('bfMarkdownIn').value,
          });
          S.reviewCurrent = res.item;
          S.reviewItems = res.items || S.reviewItems;
          S.briefingEditing = false;
          renderBriefingView();
          toast('当日复盘已保存 ✓');
        } else if (S.briefingVersion === 'human') {
          const res = await api('PUT', `/api/briefings/${encodeURIComponent(S.briefingDate)}/human`, {
            title: $('bfTitleIn').value,
            markdown: $('bfMarkdownIn').value,
          });
          S.briefingCurrent = res.item;
          S.briefingItems = res.items || S.briefingItems;
          S.briefingEditing = false;
          renderBriefingView();
          toast('人工调整版早报已保存（机器原版完整保留） ✓');
        } else {
          const res = await api('PUT', `/api/briefings/${encodeURIComponent(S.briefingDate)}`, {
            title: $('bfTitleIn').value,
            markdown: $('bfMarkdownIn').value,
          });
          S.briefingCurrent = res.item;
          S.briefingItems = res.items || S.briefingItems;
          S.briefingEditing = false;
          renderBriefingView();
          toast('今日早报已保存 ✓');
        }
      } catch (e) {
        toast(`保存失败：${e.message}`);
      }
    });

    // Morning Desk & Daily Plan events
    $('btnMorningControlsToggle')?.addEventListener('click', () => {
      const dr = $('morningControlsDrawer');
      if (!dr) return;
      const nowCollapsed = dr.classList.toggle('collapsed');
      $('btnMorningControlsToggle').textContent = nowCollapsed ? '⚙ 周期 / 筛选 / 跳转 ▾' : '⚙ 收起控制栏 ▴';
    });
    document.querySelectorAll('#morningIvSeg [data-miv]').forEach((b) => {
      b.addEventListener('click', () => loadMorningCharts(b.dataset.miv));
    });
    $('btnMorningEma').addEventListener('click', () => {
      S.morningEma = !S.morningEma;
      $('btnMorningEma').classList.toggle('on', S.morningEma);
      if (S.morningChartsCache[morningCacheKey()]) {
        renderMorningSections(S.morningChartsCache[morningCacheKey()]);
      }
    });
    document.querySelectorAll('#morningStyleSeg [data-cstyle], #zoomStyleSeg [data-cstyle]').forEach((b) => {
      b.addEventListener('click', () => setChartStyle(b.dataset.cstyle));
    });
    syncChartStyleButtons();
    document.querySelectorAll('#morningExtSeg [data-mext]').forEach((b) => {
      b.addEventListener('click', () => {
        const wantExt = b.dataset.mext === 'true';
        if (S.morningExt === wantExt) return;
        S.morningExt = wantExt;
        document.querySelectorAll('#morningExtSeg [data-mext]').forEach((x) => {
          x.classList.toggle('on', (x.dataset.mext === 'true') === S.morningExt);
        });
        loadMorningCharts(S.morningInterval, { force: false });
      });
    });
    $('btnMorningRefresh').addEventListener('click', () => loadMorningDesk({ force: true }));

    // Zoom Modal events
    document.querySelectorAll('#zoomIvSeg [data-ziv]').forEach((b) => {
      b.addEventListener('click', () => {
        if (S.zoomSymbol) openZoomModal(S.zoomSymbol, b.dataset.ziv);
      });
    });
    document.querySelectorAll('#zoomSideSeg [data-zside]').forEach((b) => {
      b.addEventListener('click', () => {
        S.zoomSide = b.dataset.zside;
        if (S.zoomSymbol && S.zoomInterval === 'mtf') {
          renderMtfModal(S.zoomSymbol, S.zoomSide);
        }
      });
    });
    $('btnZoomToJournal').addEventListener('click', async () => {
      const sym = S.zoomSymbol;
      closeZoomModal();
      openBriefingOrReview(S.briefingDate || S.latestTradingDate || S.today, 'review');
      if (sym) {
        setTimeout(() => {
          const ta = $('rvManualReviewIn');
          if (ta) {
            const prefix = ta.value.trim() ? `${ta.value.trim()}\n` : '';
            ta.value = `${prefix}- [${sym}] `;
            ta.focus();
            ta.scrollIntoView({ behavior: 'smooth', block: 'center' });
          }
          toast(`已跳转到「🌙 复盘」手动复盘框（已填入 ${sym}） ✓`);
        }, 380);
      }
    });
    $('btnZoomReset').addEventListener('click', () => {
      if (S.zoomInterval === 'mtf') {
        mtfCharts.forEach((item) => resetChartAxes(item.chart, item.count || 100, item.visible || 85, item.rightPad || 16));
      } else if (zoomChart) {
        resetChartAxes(zoomChart, S.zoomBarCount || 100, 100, 14);
      }
    });
    $('btnZoomClose').addEventListener('click', closeZoomModal);
    $('zoomModal').addEventListener('click', (ev) => {
      if (ev.target === $('zoomModal')) closeZoomModal();
    });

    // Admin Login / Logout events
    $('btnAdminAuth')?.addEventListener('click', async () => {
      if (S.isAdmin) {
        try {
          const res = await api('POST', '/api/auth/logout', {});
          S.authEnabled = !!res.authEnabled;
          S.isAdmin = !!res.isAdmin;
          S.canEdit = !!res.canEdit;
          applyAuthUi();
          toast('已切换回只读围观模式');
        } catch (e) {
          toast(`退出失败：${e.message}`);
        }
      } else {
        openLoginModal();
      }
    });
    $('btnLoginClose')?.addEventListener('click', closeLoginModal);
    $('loginModal')?.addEventListener('click', (ev) => {
      if (ev.target === $('loginModal')) closeLoginModal();
    });
    $('loginForm')?.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const pwd = ($('loginPwdIn')?.value || '').trim();
      const errEl = $('loginErr');
      const btn = $('btnLoginSubmit');
      if (!pwd) return;
      if (btn) btn.disabled = true;
      errEl?.classList.add('hidden');
      try {
        const res = await api('POST', '/api/auth/login', { password: pwd });
        S.authEnabled = !!res.authEnabled;
        S.isAdmin = !!res.isAdmin;
        S.canEdit = !!res.canEdit;
        closeLoginModal();
        applyAuthUi();
        if (S.morningChartsCache[morningCacheKey()]) {
          renderMorningSections(S.morningChartsCache[morningCacheKey()]);
        }
        renderEditor();
        renderRulesView();
        toast('管理员已登录，已解锁编辑与 AI 功能 ✓');
      } catch (e) {
        if (errEl) {
          errEl.textContent = e.message || '密码错误';
          errEl.classList.remove('hidden');
        }
      } finally {
        if (btn) btn.disabled = false;
      }
    });
  }

  async function uploadImageFile(file) {
    const entry = await ensureEntryForCurrentChart();
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const res = await api('POST', `/api/entries/${entry.id}/attachments`, { data_url: reader.result, caption: file.name || 'TradingView 截图' });
        replaceEntry(res.entry);
        renderEditor();
        toast('截图已保存到当前复盘 ✓');
      } catch (e) {
        toast(e.message);
      }
    };
    reader.readAsDataURL(file);
  }

  // ---------- Always-ON 4H/15m Signal Radar & Top-Right Sound Notification ----------
  let sharedAudioCtx = null;

  function playSignalChime(priority = 'high') {
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      if (!sharedAudioCtx) sharedAudioCtx = new AC();
      if (sharedAudioCtx.state === 'suspended') sharedAudioCtx.resume().catch(() => {});
      const now = sharedAudioCtx.currentTime;
      const notes = priority === 'sniper' ? [1046.5, 1318.5, 1568.0] : [880.0, 1174.7];
      notes.forEach((freq, idx) => {
        const osc = sharedAudioCtx.createOscillator();
        const gain = sharedAudioCtx.createGain();
        osc.type = 'sine';
        osc.frequency.setValueAtTime(freq, now + idx * 0.12);
        gain.gain.setValueAtTime(0.0001, now + idx * 0.12);
        gain.gain.exponentialRampToValueAtTime(0.18, now + idx * 0.12 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.12 + 0.28);
        osc.connect(gain);
        gain.connect(sharedAudioCtx.destination);
        osc.start(now + idx * 0.12);
        osc.stop(now + idx * 0.12 + 0.3);
      });
    } catch {}
  }

  function loadSeenSignalIds() {
    try {
      const raw = JSON.parse(localStorage.getItem('tj_seen_signals') || '[]');
      return new Set(Array.isArray(raw) ? raw.slice(-200) : []);
    } catch {
      return new Set();
    }
  }

  function saveSeenSignalIds(set) {
    try {
      localStorage.setItem('tj_seen_signals', JSON.stringify([...set].slice(-200)));
    } catch {}
  }

  function fireNativeNotification(alert) {
    if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
      try {
        const n = new Notification(alert.title, { body: alert.body, tag: alert.id });
        n.onclick = () => {
          window.focus();
          openZoomModal(alert.symbol, 'mtf');
        };
      } catch {}
    }
  }

  function renderSignalRailStatus(res, newCount = 0) {
    const box = $('signalRailStatus');
    if (!box || !res) return;
    const age = res.syncAgeMinutes;
    const stale = typeof age === 'number' && age > 15;
    box.classList.toggle('stale', stale);
    const stateTxt = stale ? `同步延迟 ${age}m` : '每 5m 自动同步';
    const ageTxt = typeof age === 'number' ? (age < 1 ? '刚刚' : `${age}m前`) : '已同步';
    const bar15 = res.latest15mBarCn ? res.latest15mBarCn.slice(6) : '--';
    const scanTime = res.scannedAtCn ? res.scannedAtCn.slice(0, 5) : '--';
    const hitHtml = newCount > 0
      ? `<span class="sr-st-verdict hit">命中 ${newCount} 条新信号</span>`
      : `<span>扫描 ${esc(scanTime)}</span>`;
    const totScan = res.totalScanned || 8;
    const dynCnt = res.dynamicCount || 0;
    box.innerHTML = `
      <div class="sr-st-top">
        <span class="sr-st-state"><span class="sr-live-dot"></span>${esc(stateTxt)}</span>
        <span class="sr-st-time">${hitHtml}</span>
      </div>
      <div class="sr-st-meta">${esc(ageTxt)}更新 · 15m ${esc(bar15)} · 扫 ${totScan} 标的（+${dynCnt} 触发）</div>
    `;
  }

  function renderSignalRail(matrix, alerts, newIdSet = new Set()) {
    const list = $('signalRailList');
    const cnt = $('signalRailCount');
    if (cnt) cnt.textContent = String((alerts || []).length);
    if (!list) return;
    const rows = Array.isArray(matrix) ? matrix : [];
    if (!rows.length) {
      list.innerHTML = '<div class="sr-empty">正在加载 8 大宏观资产 4H / 15M 信号矩阵…</div>';
      return;
    }

    const renderCell = (items, emptyText, isWaiting = false) => {
      if (!items || !items.length) {
        return `<div class="srm-cell placeholder${isWaiting ? ' waiting' : ''}">${esc(emptyText)}</div>`;
      }
      const pills = items.map((it) => {
        const isNew = newIdSet.has(it.id);
        const tone = it.bias === 'short' ? 'bear' : 'bull';
        const tfTag = it.tf ? `<span class="srm-tf">${esc(it.tf)}</span>` : '';
        return `
          <div class="srm-pill ${tone}${isNew ? ' is-new' : ''}" title="${esc(it.detail || it.badge)}">
            <div class="srm-pill-title">${tfTag}${esc(it.badge)}</div>
            <div class="srm-pill-time">${esc(it.timeCn || '--')}${isNew ? ' · NEW' : ''}</div>
          </div>
        `;
      }).join('');
      return `<div class="srm-cell">${pills}</div>`;
    };

    const renderRow = (row) => {
      const has4h = row.col4h && row.col4h.length > 0;
      const has15m = row.col15m && row.col15m.length > 0;
      const hasSniper = Boolean(row.hasSniper || (has15m && row.col15m.some((x) => x.aligned)));
      const posTxt = row.pos4h != null ? `4H ${Math.round(row.pos4h)}%` : '--';
      const empty15 = has4h ? (row.waitHint || '等 15m 信号…') : '—';
      const grpBadge = row.pinned === false && row.group ? `<em class="srm-grp">${esc(row.group)}</em>` : '';
      return `
        <div class="srm-row${hasSniper ? ' has-sniper' : ''}${row.pinned === false ? ' is-dynamic' : ''}" data-sr-sym="${esc(row.symbol)}" title="点击打开 ${esc(row.symbol)} 四联图">
          <div class="srm-sym">
            <strong>${esc(row.symbol)}${grpBadge}</strong>
            <span>${esc(posTxt)}</span>
          </div>
          ${renderCell(row.col4h, '—', false)}
          ${renderCell(row.col15m, empty15, has4h && !has15m)}
        </div>
      `;
    };

    const pinnedRows = rows.filter((r) => r.pinned !== false);
    const dynRows = rows.filter((r) => r.pinned === false);
    const sniperCnt = dynRows.filter((r) => r.hasSniper).length;
    const dynHeader = dynRows.length ? `
      <div class="srm-divider">
        <span>⚡ 自选池 4H 定调触发 (${dynRows.length})</span>
        ${sniperCnt ? `<span class="srm-sniper-tag">🎯 ${sniperCnt} 橙框共振</span>` : '<span class="muted">等待 15m 对齐</span>'}
      </div>
    ` : `
      <div class="srm-divider muted">
        <span>⚡ 自选池暂无 4H 信号（有 4H 定调才出现）</span>
      </div>
    `;
    list.innerHTML = pinnedRows.map(renderRow).join('') + dynHeader + dynRows.map(renderRow).join('');
    list.querySelectorAll('[data-sr-sym]').forEach((el) => {
      el.addEventListener('click', () => openZoomModal(el.dataset.srSym, 'mtf'));
    });
  }

  let _silentRefreshing = false;
  async function silentRefreshMorningDesk() {
    if (_silentRefreshing || !S.morningLoaded) return;
    _silentRefreshing = true;
    try {
      const [sumRes, chartRes] = await Promise.all([
        api('GET', '/api/morning/summary?force=false').catch(() => null),
        api('GET', `/api/morning/charts?interval=${encodeURIComponent(S.morningInterval)}&extended=${S.morningExt ? 'true' : 'false'}&force=false`).catch(() => null),
      ]);
      if (sumRes) {
        S.morningSummary = sumRes;
        if (sumRes.plan) S.todayPlan = sumRes.plan;
        if (sumRes.streak) S.planStreak = sumRes.streak;
        syncPlanNavDot();
        renderThermometer();
        syncCoachBadgeAndFreshness();
      }
      if (chartRes) {
        S.morningChartsCache[morningCacheKey(S.morningInterval)] = chartRes;
        renderMorningSections(chartRes);
      }
      S.lastDeskRefreshAt = Date.now();
    } finally {
      _silentRefreshing = false;
    }
  }

  async function pollSignalRadar({ initial = false } = {}) {
    if (!S.alertsEnabled) return;
    try {
      const res = await api('GET', `/api/signals/radar?extended=${S.morningExt ? 'true' : 'false'}`);
      const alerts = res.alerts || [];
      S.activeAlerts = alerts;
      S.lastScanMeta = res;
      const btn = $('btnAlertToggle');
      if (btn) {
        btn.textContent = alerts.length ? `🔔 提醒开 (${alerts.length})` : '🔔 提醒开';
      }
      const seen = loadSeenSignalIds();
      const newIds = new Set();
      let topNew = null;
      alerts.forEach((a) => {
        if (!seen.has(a.id)) {
          seen.add(a.id);
          newIds.add(a.id);
          if (!topNew) topNew = a;
        }
      });
      renderSignalRailStatus(res, initial ? 0 : newIds.size);
      renderSignalRail(res.matrix, alerts, newIds);
      if (newIds.size) {
        saveSeenSignalIds(seen);
        const nowSec = Math.floor(Date.now() / 1000);
        const freshNew = alerts.filter((a) => newIds.has(a.id) && (!initial || (nowSec - Number(a.time || 0)) <= 6 * 3600));
        if (freshNew.length) {
          playSignalChime(freshNew.some((a) => a.priority === 'sniper') ? 'sniper' : 'high');
          freshNew.slice(0, 2).forEach((a) => fireNativeNotification(a));
        }
      }
      // 当检测到云端收到了新一轮 5 分钟行情同步，或距上次刷新超过 5 分钟，自动无感刷新全盘 K 线与 Last updated
      const syncChanged = Boolean(res.latestSyncAt && S.lastSyncedAt && res.latestSyncAt !== S.lastSyncedAt);
      if (res.latestSyncAt) S.lastSyncedAt = res.latestSyncAt;
      const overdue = S.morningLoaded && (Date.now() - S.lastDeskRefreshAt) >= 5 * 60 * 1000;
      if (!initial && S.autoRefresh && !document.hidden && (syncChanged || overdue)) {
        silentRefreshMorningDesk();
      }
    } catch {}
  }

  function startAutoRefreshLoop() {
    clearInterval(S.autoTimer);
    S.autoTimer = setInterval(() => {
      if (document.hidden) return;
      syncCoachBadgeAndFreshness();
    }, 30000);
    clearInterval(S.signalTimer);
    S.signalTimer = setInterval(() => {
      pollSignalRadar({ initial: false });
    }, 60000);
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) {
        pollSignalRadar({ initial: false });
        if (S.autoRefresh && S.morningLoaded && (Date.now() - S.lastDeskRefreshAt) >= 3 * 60 * 1000) {
          silentRefreshMorningDesk();
        }
      }
    });
  }

  async function boot() {
    bindEvents();
    const b = await api('GET', '/api/bootstrap');
    S.today = b.today;
    S.entries = b.entries || [];
    S.rules = b.rules || [];
    S.cache = b.cache || [];
    S.quickSymbols = b.quickSymbols || [];
    S.intervals = b.intervals || S.intervals;
    S.stats = b.stats || {};
    S.todayPlan = b.todayPlan || null;
    S.planStreak = b.planStreak || { streak: 0, totalSigned: 0, totalReviewed: 0 };
    S.authEnabled = !!b.authEnabled;
    S.isAdmin = b.isAdmin !== undefined ? !!b.isAdmin : true;
    S.canEdit = b.canEdit !== undefined ? !!b.canEdit : true;
    if (b.aiModels) S.aiModels = { ...S.aiModels, ...b.aiModels };
    applyAuthUi();
    syncPlanNavDot();

    if (!S.entries.length) {
      if (S.canEdit) await createNewEntry();
      else renderEntryList();
    } else {
      S.activeEntryId = S.entries[0].id;
      S.symbol = S.entries[0].symbol;
      S.interval = S.entries[0].interval;
      renderEntryList();
    }

    const params = new URLSearchParams(window.location.search);
    const rawView = params.get('view') || 'morning';
    if (rawView === 'review') {
      S.briefingMode = 'review';
      if (params.get('date')) S.briefingDate = params.get('date');
      switchView('briefing');
    } else if (rawView === 'weekly') {
      S.briefingMode = 'weekly';
      switchView('briefing');
    } else if (rawView === 'backtest') {
      S.briefingMode = 'backtest';
      if (params.get('days')) S.backtestParams.days = Number(params.get('days')) || 30;
      if (params.get('mode')) S.backtestParams.mode = params.get('mode');
      if (params.get('universe')) S.backtestParams.universe = params.get('universe');
      switchView('briefing');
    } else if (rawView === 'briefing') {
      S.briefingMode = 'daily';
      if (params.get('date')) S.briefingDate = params.get('date');
      if (params.get('ver') === 'human') S.briefingVersion = 'human';
      switchView('briefing');
    } else {
      if (rawView === 'rules' && params.get('date')) {
        S.selectedCalDate = params.get('date');
        S.calMonth = params.get('date').slice(0, 7);
      }
      switchView(rawView === 'journal' ? 'briefing' : rawView);
    }
    startAutoRefreshLoop();
    pollSignalRadar({ initial: true });
  }

  boot().catch((e) => toast(`初始化失败：${e.message}`));
})();
