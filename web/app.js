function escapeHtml(val) {
  return String(val == null ? "" : val)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function _lsGet(key, fallback = "") {
  try { return localStorage.getItem(key) || fallback; } catch (_) { return fallback; }
}
function _lsSet(key, val) {
  try { localStorage.setItem(key, String(val)); } catch (_) {}
}
function _lsRemove(key) {
  try { localStorage.removeItem(key); } catch (_) {}
}

let allReports = [];
let currentSymbol = _lsGet("tta_last_symbol", "R_10");
let currentTf = _lsGet("tta_last_tf", "M15");
let tfManualOverride = Boolean(_lsGet("tta_last_tf", ""));
let currentView = _lsGet("tta_last_view", "quotes");
let tvChart = null;
let oscChart = null;
let candleSeries = null;
let liveWs = null;
let priceLines = [];
let trendlineSeries = [];
let lastTrendlineSig = "";
let indicatorSeries = [];
let oscSeries = [];
let chartBars = [];
let latestState = null;
let latestAnalysis = null;
let latestOpenTrades = [];
let latestClosedTrades = [];
let latestDnaTrades = [];
let latestAccount = null;
let latestScanners = {};
let lastPrices = {};
let showAnalysisLevels = false;
let showTrendlines = true;
let showEma = true;
let showBB = false;
let showSuperTrend = false;
let showRsi = false;
let showMacd = false;
let webIndManualOverride = false;
let lastWebAutoStratKey = "";
let currentUser = null;
let currentThemePref = "auto";
let ownerViewMode = _lsGet("tta_owner_view_mode", ""); // Persisted per device (Demo / Real) until manually switched
let activeWorkspace = _lsGet("tta_workspace_mode", "day") === "scalp" ? "scalp" : "day"; // "day" | "scalp"
let histSubFilter = "all"; // Day: "all" | "synthetic" | "forex"; Scalp: "all" | "synthetic" | "fx_tech" | "fx_news"
const SCALP_WORKSPACE_SYMBOLS = new Set([
  "1HZ100V", "1HZ75V", "1HZ50V", "1HZ25V", "R_100", "R_75", "R_50", "R_25", "R_10",
  "frxXAUUSD", "frxEURUSD", "frxGBPUSD", "frxUSDJPY",
]);
const workspaceChartState = {
  day: { symbol: null, tf: null },
  scalp: { symbol: "R_50", tf: "M5" },
};
let newsImpactFilter = "all"; // "all" | "high" | "medium" | "low"
let latestScalpStatus = null;
let histRangeFilter = "recent20";
let histOutcomeFilter = "all";
let histMonthVal = "";
let histDateVal = "";

function ownerViewQuery(prefix = "?") {
  if (!currentUser || currentUser.role !== "owner" || !ownerViewMode) return "";
  return `${prefix}view_mode=${encodeURIComponent(ownerViewMode)}`;
}

function updateOwnerViewButtons() {
  const bar = document.getElementById("ownerViewSwitchBar");
  const isOwner = Boolean(currentUser && currentUser.role === "owner");
  const isOwnerOrLocal = !currentUser || currentUser.role === "owner";
  if (bar) bar.style.display = isOwner ? "flex" : "none";
  const wsSwitch = document.getElementById("workspaceModeSwitch");
  if (wsSwitch) wsSwitch.style.display = isOwnerOrLocal ? "inline-flex" : "none";
  if (!isOwnerOrLocal) {
    if (activeWorkspace !== "day" && typeof window.setWorkspaceMode === "function") {
      window.setWorkspaceMode("day", { persist: false, silent: true });
    }
    return;
  }
  if (!isOwner) return;
  const eff = ownerViewMode || ((latestState && latestState.trading_account_mode) || "demo");
  const isRealView = eff === "real";
  const dot = document.getElementById("ownerViewDot");
  const lbl = document.getElementById("ownerViewActiveText");
  const sub = document.getElementById("ownerViewSubText");
  const btn = document.getElementById("btnToggleOwnerView");
  if (dot) dot.className = `active-acc-dot ${isRealView ? "real" : "demo"}`;
  if (lbl) lbl.textContent = isRealView ? "Viewing: Real Money Account" : "Viewing: Demo Lab Account";
  if (sub) sub.textContent = isRealView
    ? (activeWorkspace === "scalp" ? "Live account · Real Scalp A-List" : "Live account · Day A-List winners (55%+ WR)")
    : (activeWorkspace === "scalp" ? "Practice account · 9 Synthetics + 4 Always-On FX" : "Practice account · All active Day markets");
  if (btn) {
    btn.textContent = isRealView ? "Switch View to Demo Lab \u21C4" : "Switch View to Real Money \u21C4";
    btn.className = `pill active-acc-toggle${isRealView ? "" : " danger"}`;
  }
}

const QUOTES_CATALOG = [
  { symbol: "R_10", code: "Vol 10", desc: "Volatility 10 Index", spread: 0.15, dec: 3 },
  { symbol: "R_25", code: "Vol 25", desc: "Volatility 25 Index", spread: 0.18, dec: 3 },
  { symbol: "R_50", code: "Vol 50", desc: "Volatility 50 Index", spread: 0.015, dec: 4 },
  { symbol: "R_75", code: "Vol 75", desc: "Volatility 75 Index", spread: 12.0, dec: 2 },
  { symbol: "R_100", code: "Vol 100", desc: "Volatility 100 Index", spread: 0.40, dec: 2 },
  { symbol: "1HZ25V", code: "Vol 25 (1s)", desc: "Volatility 25 (1s) Index", spread: 0.20, dec: 2 },
  { symbol: "1HZ50V", code: "Vol 50 (1s)", desc: "Volatility 50 (1s) Index", spread: 0.25, dec: 2 },
  { symbol: "1HZ75V", code: "Vol 75 (1s)", desc: "Volatility 75 (1s) Index", spread: 1.50, dec: 2 },
  { symbol: "1HZ100V", code: "Vol 100 (1s)", desc: "Volatility 100 (1s) Index", spread: 0.90, dec: 2 },
  { symbol: "JD50", code: "Jump 50", desc: "Jump 50 Index", spread: 1.20, dec: 2 },
  { symbol: "CRASH500", code: "Crash 500", desc: "Crash 500 Index", spread: 0.50, dec: 4 },
  { symbol: "BOOM500", code: "Boom 500", desc: "Boom 500 Index", spread: 0.50, dec: 4 },
  { symbol: "BOOM1000", code: "Boom 1000", desc: "Boom 1000 Index", spread: 0.60, dec: 4 },
  { symbol: "frxEURUSD", code: "EURUSD", desc: "Euro vs US Dollar", spread: 0.00012, dec: 5 },
  { symbol: "frxGBPUSD", code: "GBPUSD", desc: "British Pound vs USD", spread: 0.00015, dec: 5 },
  { symbol: "frxUSDJPY", code: "USDJPY", desc: "US Dollar vs Japanese Yen", spread: 0.015, dec: 3 },
  { symbol: "frxGBPJPY", code: "GBPJPY", desc: "British Pound vs Yen", spread: 0.025, dec: 3 },
  { symbol: "frxEURJPY", code: "EURJPY", desc: "Euro vs Japanese Yen", spread: 0.020, dec: 3 },
  { symbol: "frxXAUUSD", code: "XAUUSD", desc: "Gold vs US Dollar", spread: 0.35, dec: 2 },
  { symbol: "cryBTCUSD", code: "BTCUSD", desc: "Bitcoin vs US Dollar", spread: 18.0, dec: 2 },
  { symbol: "cryETHUSD", code: "ETHUSD", desc: "Ethereum vs US Dollar", spread: 2.5, dec: 2 },
];

const VIEW_TITLES = {
  quotes: "Quotes",
  chart: "Chart",
  trade: "Trade",
  history: "History",
  bot: "Bot & Lab",
  safety: "Account & Shield",
};

const FRIENDLY_SYMBOLS = {
  R_10: "Volatility 10",
  R_25: "Volatility 25",
  R_50: "Volatility 50",
  R_75: "Volatility 75",
  R_100: "Volatility 100",
  "1HZ25V": "Vol 25 (1s)",
  "1HZ50V": "Vol 50 (1s)",
  "1HZ75V": "Vol 75 (1s)",
  "1HZ100V": "Vol 100 (1s)",
  JD50: "Jump 50",
  CRASH500: "Crash 500",
  BOOM500: "Boom 500",
  BOOM1000: "Boom 1000",
  frxEURUSD: "EURUSD",
  frxGBPUSD: "GBPUSD",
  frxUSDJPY: "USDJPY",
  frxGBPJPY: "GBPJPY",
  frxEURJPY: "EURJPY",
  frxXAUUSD: "XAUUSD",
  cryBTCUSD: "BTCUSD",
  cryETHUSD: "ETHUSD",
};

const FRIENDLY_TFS = { M1: "M1", M5: "M5", M15: "M15", H1: "H1", H4: "H4", D1: "D1" };

function symbolDecimals(sym) {
  const s = String(sym || "");
  if (s.endsWith("JPY")) return 3;
  if (s === "R_50") return 4;
  if (s === "frxXAUUSD" || s.startsWith("cry") || s === "R_100" || s === "R_75" || s.startsWith("1HZ") || s.startsWith("JD")) return 2;
  if (s.startsWith("frx")) return 5;
  return 3;
}

function friendlySymbol(sym) {
  return FRIENDLY_SYMBOLS[sym] || sym;
}

function resolveEffectiveTheme() {
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function applyChartTheme() {
  const eff = resolveEffectiveTheme();
  const isLight = eff === "light";
  if (tvChart) {
    const themeOpts = {
      layout: {
        background: { color: isLight ? "#FFFFFF" : "#0B0E11" },
        textColor: isLight ? "#6B7280" : "#848E9C",
      },
      grid: {
        vertLines: { color: isLight ? "rgba(15,23,42,0.06)" : "rgba(255,255,255,0.06)", style: 3 },
        horzLines: { color: isLight ? "rgba(15,23,42,0.06)" : "rgba(255,255,255,0.06)", style: 3 },
      },
      rightPriceScale: { borderColor: isLight ? "#E1E5EC" : "#232A38" },
      timeScale: { borderColor: isLight ? "#E1E5EC" : "#232A38" },
    };
    tvChart.applyOptions(themeOpts);
    if (oscChart) oscChart.applyOptions(themeOpts);
  }
  if (allReports.length) {
    const sel = document.getElementById("reportSelect");
    const chosen = allReports.find(r => r.run_id === (sel && sel.value)) || allReports[0];
    if (chosen && chosen.metrics) drawEquityCurve(chosen.metrics);
  }
}

function applyTheme() {
  currentThemePref = "auto";
  try { localStorage.removeItem("tta_theme"); } catch (_) {}
  const eff = resolveEffectiveTheme();
  document.documentElement.setAttribute("data-theme", eff);
  const meta = document.getElementById("metaThemeColor");
  if (meta) meta.setAttribute("content", eff === "light" ? "#FFFFFF" : "#131722");
  applyChartTheme();
}

function extractApiError(err) {
  let msg = (err && err.message) ? err.message : "Something went wrong";
  try {
    const parsed = JSON.parse(msg);
    if (parsed && parsed.detail) msg = parsed.detail;
  } catch (_) {}
  return msg;
}

function plainExitReason(code) {
  const map = {
    TP2: "Main Profit Goal Reached",
    TP1_FULL: "1st Profit Goal Reached",
    STOP_LOSS: "Safety Stop Hit",
    BREAKEVEN_SL: "Closed at Break-Even",
    END_OF_DATA: "End of Test Period",
  };
  return map[code] || code || "Closed";
}

function parseShortcodeParts(sc) {
  if (!sc) return { dir: "buy", dirLabel: "buy", sym: "Trade" };
  const m = String(sc).match(/^(MULTUP|MULTDOWN)_(R_\d+|FRX[A-Z]+|CRY[A-Z]+|[A-Z0-9]+)_/i);
  if (!m) return { dir: "buy", dirLabel: "deal", sym: sc };
  const isBuy = m[1].toUpperCase() === "MULTUP";
  let sym = m[2];
  if (sym.toUpperCase().startsWith("FRX")) sym = "frx" + sym.slice(3).toUpperCase();
  else if (sym.toUpperCase().startsWith("CRY")) sym = "cry" + sym.slice(3).toUpperCase();
  return { dir: isBuy ? "buy" : "sell", dirLabel: isBuy ? "buy" : "sell", sym: friendlySymbol(sym) };
}

function formatMt5SplitPrice(price, dec) {
  if (price == null || Number.isNaN(Number(price))) return `<span class="muted">—</span>`;
  const str = Number(price).toFixed(dec);
  if (str.length < 4) return `<span class="big">${str}</span>`;
  const hasPip = dec >= 3;
  if (hasPip) {
    const pip = str.slice(-1);
    const big = str.slice(-3, -1);
    const head = str.slice(0, -3);
    return `${head}<span class="big">${big}</span><span class="pip">${pip}</span>`;
  }
  const big = str.slice(-2);
  const head = str.slice(0, -2);
  return `${head}<span class="big">${big}</span>`;
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

function closeDrawer() {
  const drawer = document.getElementById("mt5Drawer");
  const backdrop = document.getElementById("drawerBackdrop");
  if (drawer) drawer.classList.remove("open");
  if (backdrop) backdrop.classList.remove("open");
}

function openDrawer() {
  const drawer = document.getElementById("mt5Drawer");
  const backdrop = document.getElementById("drawerBackdrop");
  if (drawer) drawer.classList.add("open");
  if (backdrop) backdrop.classList.add("open");
}

function updateTopbarContext() {
  const titleEl = document.getElementById("topbarTitle");
  const pnlEl = document.getElementById("topbarFloatingPnl");
  if (titleEl) {
    titleEl.textContent = currentView === "chart"
      ? `${friendlySymbol(currentSymbol)} · ${currentTf}`
      : (VIEW_TITLES[currentView] || "TradeAnalyzerAI");
  }
  if (pnlEl) {
    if (currentView === "trade") {
      const floating = (latestOpenTrades || []).reduce((acc, t) => acc + Number(t.profit || 0), 0);
      pnlEl.style.display = "inline";
      pnlEl.textContent = `${floating >= 0 ? "+" : "-"}$${Math.abs(floating).toFixed(2)}`;
      pnlEl.className = `topbar-pnl mono ${floating >= 0 ? "mt5-pos" : "mt5-neg"}`;
    } else {
      pnlEl.style.display = "none";
    }
  }
}

function setView(viewName) {
  currentView = viewName;
  _lsSet("tta_last_view", viewName);
  const isChart = viewName === "chart";
  document.documentElement.classList.toggle("chart-mode", isChart);
  document.body.classList.toggle("chart-mode", isChart);
  document.querySelectorAll(".view").forEach(v => v.classList.remove("active"));
  const target = document.getElementById(`view-${viewName}`);
  if (target) target.classList.add("active");

  document.querySelectorAll(".nav-item, .mob-tab").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.view === viewName);
  });
  closeDrawer();
  updateTopbarContext();

  if (isChart) {
    ensureTvChart();
    if (tvChart) {
      requestAnimationFrame(() => {
        resizeWebCharts();
        setTimeout(resizeWebCharts, 100);
      });
    }
    if (!liveWs) connectLiveChart(currentSymbol, currentTf);
  }
  if (viewName === "bot") {
    loadLearningReport();
    if (activeWorkspace === "scalp" && typeof window.refreshScalpLab === "function") {
      window.refreshScalpLab();
    }
    if (allReports.length) renderSelectedReport();
  }
  if (viewName === "history" && allReports.length) {
    renderSelectedReport();
  }
}

function isRealMoneyAListView() {
  if (currentUser && currentUser.role === "owner") {
    const eff = ownerViewMode || ((latestState && latestState.trading_account_mode) || "demo");
    return String(eff).toLowerCase() === "real";
  }
  if (currentUser && currentUser.role === "friend" && currentUser.is_pro) {
    return String(currentUser.account_mode || "demo").toLowerCase() === "real";
  }
  return false;
}

function isSymbolPaused(sym) {
  const sc = latestScanners && latestScanners[sym];
  if (sc && typeof sc.paused === "boolean") return sc.paused;
  return sym === "frxEURJPY" || sym === "frxGBPJPY";
}

function isSymbolHiddenForView(sym) {
  // Always show any instrument currently in an open trade (Demo or Real)
  if (Array.isArray(latestOpenTrades) && latestOpenTrades.some(t => t && t.symbol === sym)) {
    return false;
  }
  // Always show Scalp workspace instruments immediately (even before latestScalpStatus finishes loading)
  if (activeWorkspace === "scalp" && SCALP_WORKSPACE_SYMBOLS.has(sym)) {
    return false;
  }
  // Always show active Scalp Lab instruments for the current view (even if paused in Day Trading)
  if (latestScalpStatus) {
    if (isRealMoneyAListView()) {
      if (latestScalpStatus.scalp_real_enabled && Array.isArray(latestScalpStatus.scalp_real_symbols) && latestScalpStatus.scalp_real_symbols.includes(sym)) {
        return false;
      }
    } else if (latestScalpStatus.enabled && Array.isArray(latestScalpStatus.symbols) && latestScalpStatus.symbols.includes(sym)) {
      return false;
    }
  }
  if (isSymbolPaused(sym)) return true;
  if (isRealMoneyAListView()) {
    const sc = latestScanners && latestScanners[sym];
    if (sc && typeof sc.real_money_approved === "boolean") {
      return !sc.real_money_approved;
    }
  }
  return false;
}

function syncChartSymbolDropdown() {
  const sel = document.getElementById("chartSymbolSelect");
  if (!sel) return;
  const activeItems = QUOTES_CATALOG.filter(item => !isSymbolHiddenForView(item.symbol));
  const curKeys = Array.from(sel.options).map(o => o.value).join(",");
  const nextKeys = activeItems.map(i => i.symbol).join(",");
  if (curKeys !== nextKeys && activeItems.length) {
    sel.innerHTML = activeItems.map(item => {
      const lbl = item.symbol.startsWith("R_") ? `${item.code} (${item.symbol})` : item.code;
      return `<option value="${item.symbol}">${lbl}</option>`;
    }).join("");
  }
  if (activeItems.length && isSymbolHiddenForView(currentSymbol)) {
    selectChartSymbol(activeItems[0].symbol);
  } else {
    sel.value = currentSymbol;
  }
}

function isForexWeekendNow() {
  const now = new Date();
  const day = now.getUTCDay(); // 0=Sun, 5=Fri, 6=Sat
  const hr = now.getUTCHours();
  return day === 6 || (day === 5 && hr >= 22) || (day === 0 && hr < 22);
}

function renderQuotesList() {
  const container = document.getElementById("quotesList");
  if (!container) return;

  const isScalpWs = activeWorkspace === "scalp";
  const activeCatalog = QUOTES_CATALOG.filter(item => {
    if (isScalpWs) return SCALP_WORKSPACE_SYMBOLS.has(item.symbol);
    return !isSymbolHiddenForView(item.symbol);
  });
  const fxWeekend = isForexWeekendNow();
  const isPaused = currentUser && currentUser.role === "friend"
    ? !currentUser.active
    : Boolean(latestState && latestState.emergency_stop);
  const dot = document.getElementById("quotesLiveDot");
  const statusLine = document.getElementById("quotesBotLine");
  if (dot) dot.classList.toggle("paused", isPaused);
  if (statusLine) {
    if (isScalpWs) {
      const scOn = Boolean(latestScalpStatus && latestScalpStatus.enabled);
      const fxOn = latestScalpStatus ? Boolean(latestScalpStatus.fx_scalping_enabled) : true;
      statusLine.textContent = isPaused
        ? "PAUSED — Emergency stop active"
        : (scOn
          ? `Scalp ON · ${activeCatalog.length} markets (9 Synthetics${fxOn ? " + 4 Always-On FX" : ""})`
          : `Scalp OFF · Watching ${activeCatalog.length} scalp markets`);
    } else {
      const modeLabel = (latestState && latestState.execution_mode === "1-Tap Approval")
        ? "Ask Me First"
        : "Auto-Trade ON";
      const isAList = isRealMoneyAListView();
      statusLine.textContent = isPaused
        ? "PAUSED — No new trades will be placed"
        : (isAList
          ? `${modeLabel} · Real Money A-List (${activeCatalog.length} proven markets)`
          : `${modeLabel} · Scanning ${activeCatalog.length} Day markets 24/7`);
    }
  }

  const strengthBySym = {};
  if (isScalpWs && latestScalpStatus && Array.isArray(latestScalpStatus.strength_board)) {
    latestScalpStatus.strength_board.forEach(s => { strengthBySym[s.symbol] = s; });
  }

  container.innerHTML = activeCatalog.map(item => {
    const sc = latestScanners[item.symbol];
    const sb = strengthBySym[item.symbol];
    const price = sc && sc.last_price != null ? Number(sc.last_price) : lastPrices[item.symbol];
    const isFxClosed = item.symbol.startsWith("frx") && fxWeekend && price == null;
    const halfSpread = item.spread / 2;
    const bid = price != null ? price - halfSpread : null;
    const ask = price != null ? price + halfSpread : null;
    const bias = isScalpWs && sb && sb.direction
      ? sb.direction
      : ((sc && sc.h1_bias) ? sc.h1_bias : "NEUTRAL");
    const colorCls = bias === "SHORT" ? "mt5-neg" : "mt5-pos";
    const biasText = isFxClosed ? "Weekend" : (bias === "LONG" ? "Up Trend" : (bias === "SHORT" ? "Down Trend" : "Sideways"));
    const zones = isFxClosed
      ? "Closed"
      : (isScalpWs
        ? (sb ? `Score ${sb.score ?? 0}${(sb.scalp_ready && sb.htf_gate_ok !== false) ? " · READY" : (sb.scalp_ready ? " · WAIT 4H" : "")}` : "M5 Scalp")
        : (sc && sc.active_m15_pools != null ? `${sc.active_m15_pools} zones` : "Live"));
    const activeCls = item.symbol === currentSymbol ? " selected" : "";

    const priceCols = isFxClosed
      ? `<div class="quote-price-col mono" style="grid-column: span 2; text-align:right;">
           <div class="badge status" style="display:inline-block;">WEEKEND · CLOSED</div>
           <div class="quote-hl">Reopens Sun 11 PM WAT</div>
         </div>`
      : `<div class="quote-price-col mono">
           <div class="mt5-price ${colorCls}">${formatMt5SplitPrice(bid, item.dec)}</div>
           <div class="quote-hl">Bid</div>
         </div>
         <div class="quote-price-col mono">
           <div class="mt5-price ${colorCls}">${formatMt5SplitPrice(ask, item.dec)}</div>
           <div class="quote-hl">Ask</div>
         </div>`;

    return `
      <button type="button" class="quote-row${activeCls}" data-quote-symbol="${item.symbol}">
        <div class="quote-sym-col">
          <div class="quote-meta-line mono">
            <span>${biasText}</span>
            <span>·</span>
            <span>${zones}</span>
          </div>
          <div class="quote-code">${item.code}</div>
          <div class="quote-desc">${item.desc}</div>
        </div>
        ${priceCols}
      </button>`;
  }).join("");

  container.querySelectorAll(".quote-row").forEach(row => {
    row.addEventListener("click", () => {
      const sym = row.dataset.quoteSymbol;
      selectChartSymbol(sym);
      setView("chart");
    });
  });
}

function updateWebIndCountUI() {
  const webIndBtn = document.getElementById("webIndBtn");
  const webIndMenu = document.getElementById("webIndMenu");
  if (!webIndBtn || !webIndMenu) return;
  const cnt = webIndMenu.querySelectorAll('input[type="checkbox"]:checked').length;
  webIndBtn.innerHTML = `Indicators (${cnt}) &#9662;`;
}

function applyWebStrategyIndicators(primaryStrat, secondaryStrat, force = false) {
  if (!window.TTAIndicators || !window.TTAIndicators.strategyIndicatorsFor) return;
  const key = `${currentSymbol}|${primaryStrat || ""}|${secondaryStrat || ""}`;
  if (!force && (webIndManualOverride || key === lastWebAutoStratKey)) return;
  lastWebAutoStratKey = key;
  webIndManualOverride = false;

  const preset = window.TTAIndicators.strategyIndicatorsFor(primaryStrat, secondaryStrat);
  const f = preset.flags;
  showTrendlines = Boolean(f.tl);
  showEma = Boolean(f.ema);
  showBB = Boolean(f.bb);
  showSuperTrend = Boolean(f.st);
  showRsi = Boolean(f.rsi);
  showMacd = Boolean(f.macd);
  showAnalysisLevels = Boolean(f.zones);

  const setChk = (id, val) => { const el = document.getElementById(id); if (el) el.checked = val; };
  setChk("toggleTrendlines", showTrendlines);
  setChk("toggleEma", showEma);
  setChk("toggleBB", showBB);
  setChk("toggleSuperTrend", showSuperTrend);
  setChk("toggleRsi", showRsi);
  setChk("toggleMacd", showMacd);
  setChk("toggleOverlays", showAnalysisLevels);

  const lbl = document.getElementById("webIndAutoLabel");
  const rst = document.getElementById("webIndAutoResetBtn");
  if (lbl) lbl.textContent = `Auto: ${preset.label}`;
  if (rst) rst.style.display = "none";
  updateWebIndCountUI();
  updateIndicatorOverlays();
  updateSignalPriceLines();
}

let refreshLiveTelemetryFn = () => {};

function updateChartFooterSummary(analysisOverride) {
  const chartSummary = document.getElementById("chartBotSummary");
  if (!chartSummary) return;
  const s = latestState && latestState.pending_signal;
  if (s && s.symbol === currentSymbol && String(s.status || "").toUpperCase() === "PENDING") {
    const dec = symbolDecimals(s.symbol);
    chartSummary.innerHTML = `<strong>${s.direction === "LONG" ? "BUY" : "SELL"} ${friendlySymbol(s.symbol)}</strong> (${s.score}%) · Entry ${Number(s.entry).toFixed(dec)}`;
    return;
  }
  const ana = analysisOverride || (latestAnalysis && latestAnalysis.symbol === currentSymbol ? latestAnalysis : null);
  const sc = latestScanners && latestScanners[currentSymbol];
  const symName = friendlySymbol(currentSymbol);
  const h4 = String((ana && ana.h4_bias) || (sc && sc.h4_bias) || "NEUTRAL").toUpperCase();
  const h1 = String((ana && ana.h1_bias) || (sc && sc.h1_bias) || "NEUTRAL").toUpperCase();
  const h4Lbl = h4 === "LONG" ? "UP" : (h4 === "SHORT" ? "DOWN" : "FLAT");
  const h1Lbl = h1 === "LONG" ? "UP" : (h1 === "SHORT" ? "DOWN" : "FLAT");
  const ind = ana && ana.indicators;
  const indPart = ind && ind.verdict ? ` · ${ind.verdict}` : "";
  if (latestState && latestState.emergency_stop) {
    chartSummary.innerHTML = `<strong>${symName}</strong> · Emergency Stop ON (Bot Paused)`;
    return;
  }
  chartSummary.innerHTML = `<strong>${symName}</strong> · 4H: ${h4Lbl} · 1H: ${h1Lbl}${indPart} · Scanning for clean setup`;
}

function resizeWebCharts() {
  const stageEl = document.querySelector(".mt5-chart-stage");
  const mainEl = document.getElementById("tvChartContainer");
  const oscEl = document.getElementById("oscChartContainer");
  const showOsc = Boolean(showRsi || showMacd);
  const stageW = stageEl ? Math.floor(stageEl.getBoundingClientRect().width) : 0;
  if (tvChart && mainEl) {
    const r = mainEl.getBoundingClientRect();
    const w = Math.floor(stageW > 0 ? Math.min(r.width || stageW, stageW) : r.width);
    const h = Math.floor(r.height);
    if (w > 40 && h > 80) {
      try { tvChart.resize(w, h); } catch { /* ignore */ }
    }
  }
  if (oscChart && oscEl && showOsc) {
    const r = oscEl.getBoundingClientRect();
    const w = Math.floor(stageW > 0 ? Math.min(r.width || stageW, stageW) : r.width);
    const h = Math.floor(r.height);
    if (w > 40 && h > 40) {
      try { oscChart.resize(w, h); } catch { /* ignore */ }
    }
  }
}

function syncChartTimeframeToBot(setupTf, setupLabel, forceAuto = false) {
  const tf = (setupTf || "M15").toUpperCase();
  const lbl = setupLabel || tf;
  const badge = document.getElementById("chartBotTfBadge");
  if (badge) {
    badge.textContent = `BOT: ${lbl}`;
    badge.title = `Bot watches ${lbl} candles for trade setups on ${friendlySymbol(currentSymbol)}`;
  }
  const tfSel = document.getElementById("chartTfSelect");
  if (tfSel) {
    Array.from(tfSel.options).forEach(opt => {
      const base = opt.dataset.baseLabel || opt.textContent.replace(" ★ Bot", "");
      opt.dataset.baseLabel = base;
      opt.textContent = opt.value === tf ? `${base} ★ Bot` : base;
    });
  }
  if ((forceAuto || !tfManualOverride) && currentTf !== tf) {
    currentTf = tf;
    if (tfSel) tfSel.value = tf;
    connectLiveChart(currentSymbol, currentTf);
  }
}

function selectChartSymbol(sym) {
  currentSymbol = sym;
  _lsSet("tta_last_symbol", sym);
  _lsRemove("tta_last_tf");
  webIndManualOverride = false;
  tfManualOverride = false;
  lastWebAutoStratKey = "";
  const sel = document.getElementById("chartSymbolSelect");
  if (sel) sel.value = sym;
  const sc = latestScanners && latestScanners[sym];
  const targetTf = (sc && sc.setup_timeframe) ? String(sc.setup_timeframe).toUpperCase() : (sym === "cryETHUSD" ? "H1" : "M15");
  const targetLabel = (sc && sc.setup_timeframe_label) ? String(sc.setup_timeframe_label) : targetTf;
  currentTf = targetTf;
  const tfSel = document.getElementById("chartTfSelect");
  if (tfSel) tfSel.value = currentTf;
  syncChartTimeframeToBot(targetTf, targetLabel, true);
  renderQuotesList();
  connectLiveChart(currentSymbol, currentTf);
  if (sc && sc.strategy) {
    applyWebStrategyIndicators(sc.strategy, sc.secondary_strategy, true);
  }
  updateChartFooterSummary(null);
  refreshLiveTelemetryFn();
}

function ensureTvChart() {
  const container = document.getElementById("tvChartContainer");
  if (!container || tvChart || typeof LightweightCharts === "undefined") return;
  const isLight = resolveEffectiveTheme() === "light";
  const initRect = container.getBoundingClientRect();
  tvChart = LightweightCharts.createChart(container, {
    width: Math.max(240, Math.floor(initRect.width || window.innerWidth)),
    height: Math.max(200, Math.floor(initRect.height || 420)),
    layout: {
      background: { color: isLight ? "#FFFFFF" : "#0B0E11" },
      textColor: isLight ? "#6B7280" : "#848E9C",
      fontFamily: "JetBrains Mono, monospace",
    },
    grid: {
      vertLines: { color: isLight ? "rgba(15,23,42,0.06)" : "rgba(255,255,255,0.06)", style: 3 },
      horzLines: { color: isLight ? "rgba(15,23,42,0.06)" : "rgba(255,255,255,0.06)", style: 3 },
    },
    localization: {
      timeFormatter: ts => new Date(ts * 1000).toLocaleString("en-NG", {
        timeZone: "Africa/Lagos",
        month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: true,
      }) + " WAT",
    },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
    kineticScroll: { touch: true, mouse: true },
    handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
    handleScale: { axisPressedMouseMove: true, mouseWheel: true, pinch: true },
    rightPriceScale: { borderColor: isLight ? "#E1E5EC" : "#232A38", minimumWidth: 74 },
    timeScale: {
      borderColor: isLight ? "#E1E5EC" : "#232A38",
      timeVisible: true,
      secondsVisible: false,
      rightOffset: 6,
      tickMarkFormatter: (ts, tickMarkType) => {
        const d = new Date(ts * 1000);
        if (tickMarkType <= 2) {
          return d.toLocaleDateString("en-NG", { timeZone: "Africa/Lagos", month: "short", day: "2-digit" });
        }
        return d.toLocaleTimeString("en-NG", { timeZone: "Africa/Lagos", hour: "2-digit", minute: "2-digit", hour12: true });
      },
    },
  });
  candleSeries = tvChart.addCandlestickSeries({
    upColor: "#26A69A",
    downColor: "#F23645",
    borderVisible: false,
    wickUpColor: "#26A69A",
    wickDownColor: "#F23645",
  });
  const oscEl = document.getElementById("oscChartContainer");
  if (oscEl && !oscChart) {
    oscChart = LightweightCharts.createChart(oscEl, {
      width: Math.max(240, Math.floor(initRect.width || window.innerWidth)),
      height: 104,
      layout: {
        background: { color: isLight ? "#FFFFFF" : "#0B0E11" },
        textColor: isLight ? "#6B7280" : "#848E9C",
      },
      grid: {
        vertLines: { color: isLight ? "rgba(15,23,42,0.06)" : "rgba(255,255,255,0.06)", style: 3 },
        horzLines: { color: isLight ? "rgba(15,23,42,0.06)" : "rgba(255,255,255,0.06)", style: 3 },
      },
      rightPriceScale: { borderColor: isLight ? "#E1E5EC" : "#232A38", minimumWidth: 74 },
      timeScale: { visible: false },
    });
    tvChart.timeScale().subscribeVisibleLogicalRangeChange(r => {
      if (r && oscChart && (showRsi || showMacd)) {
        try { oscChart.timeScale().setVisibleLogicalRange(r); } catch { /* ignore */ }
      }
      if (r && Number.isFinite(r.from) && r.from < 20 && hasMoreOlderBars && !isLoadingOlderBars && chartBars.length >= 20) {
        loadOlderWebBars();
      }
    });
  } else if (tvChart) {
    tvChart.timeScale().subscribeVisibleLogicalRangeChange(r => {
      if (r && Number.isFinite(r.from) && r.from < 20 && hasMoreOlderBars && !isLoadingOlderBars && chartBars.length >= 20) {
        loadOlderWebBars();
      }
    });
  }
  const stageEl = document.querySelector(".mt5-chart-stage");
  if (stageEl && typeof ResizeObserver !== "undefined") {
    try {
      new ResizeObserver(() => requestAnimationFrame(resizeWebCharts)).observe(stageEl);
    } catch { /* ignore */ }
  }
  requestAnimationFrame(resizeWebCharts);
  setTimeout(resizeWebCharts, 100);
}

function snapChartBarTime(epoch) {
  if (!chartBars.length) return null;
  const first = chartBars[0].time, last = chartBars[chartBars.length - 1].time;
  if (epoch < first || epoch > last) return null;
  let lo = 0, hi = chartBars.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (chartBars[mid].time < epoch) lo = mid + 1;
    else hi = mid;
  }
  if (lo > 0 && Math.abs(chartBars[lo - 1].time - epoch) < Math.abs(chartBars[lo].time - epoch)) {
    return chartBars[lo - 1].time;
  }
  return chartBars[lo].time;
}

function padToChartBars(seriesData) {
  if (!chartBars.length || !seriesData || !seriesData.length) return seriesData || [];
  const firstT = seriesData[0].time;
  const out = [];
  for (let i = 0; i < chartBars.length; i++) {
    const t = chartBars[i].time;
    if (t < firstT) out.push({ time: t });
    else break;
  }
  return out.concat(seriesData);
}

function fitLatestWebBars(barsToShow = 90) {
  if (!tvChart || !chartBars.length) return;
  const n = chartBars.length;
  const range = n > barsToShow ? { from: n - barsToShow, to: n + 6 } : { from: -2, to: n + 4 };
  try { tvChart.timeScale().setVisibleLogicalRange(range); } catch { /* ignore */ }
  try { tvChart.priceScale("right").applyOptions({ autoScale: true }); } catch { /* ignore */ }
  if (oscChart && (showRsi || showMacd)) {
    try { oscChart.timeScale().setVisibleLogicalRange(range); } catch { /* ignore */ }
  }
}

function clearAllChartOverlays() {
  indicatorSeries.forEach(s => { try { tvChart && tvChart.removeSeries(s); } catch { /* ignore */ } });
  indicatorSeries = [];
  trendlineSeries.forEach(s => { try { tvChart && tvChart.removeSeries(s); } catch { /* ignore */ } });
  trendlineSeries = [];
  oscSeries.forEach(s => { try { oscChart && oscChart.removeSeries(s); } catch { /* ignore */ } });
  oscSeries = [];
  priceLines.forEach(pl => { try { candleSeries && candleSeries.removePriceLine(pl); } catch { /* ignore */ } });
  priceLines = [];
  lastTrendlineSig = "";
}

function updateIndicatorOverlays(preserveRange = true) {
  if (!tvChart || !window.TTAIndicators) return;
  const prevRange = preserveRange ? tvChart.timeScale().getVisibleLogicalRange() : null;
  indicatorSeries.forEach(s => { try { tvChart.removeSeries(s); } catch { /* ignore */ } });
  indicatorSeries = [];
  if (oscChart) {
    oscSeries.forEach(s => { try { oscChart.removeSeries(s); } catch { /* ignore */ } });
    oscSeries = [];
  }
  const oscEl = document.getElementById("oscChartContainer");
  if (oscEl) oscEl.style.display = (showRsi || showMacd) ? "block" : "none";
  requestAnimationFrame(resizeWebCharts);
  if (!chartBars.length) return;

  const I = window.TTAIndicators;
  if (showEma) {
    [[20, "#2979FF"], [50, "#F59E0B"], [200, "#A855F7"]].forEach(([p, col]) => {
      try {
        const d = I.calcEMA(chartBars, p);
        if (d.length) {
          const s = tvChart.addLineSeries({ color: col, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
          s.setData(d);
          indicatorSeries.push(s);
        }
      } catch { /* ignore */ }
    });
  }
  if (showBB) {
    try {
      const bb = I.calcBollinger(chartBars, 20, 2.0);
      [[bb.upper, "rgba(41,121,255,0.65)"], [bb.mid, "rgba(132,142,156,0.5)"], [bb.lower, "rgba(41,121,255,0.65)"]].forEach(([d, col]) => {
        if (d.length) {
          const s = tvChart.addLineSeries({ color: col, lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
          s.setData(d);
          indicatorSeries.push(s);
        }
      });
    } catch { /* ignore */ }
  }
  if (showSuperTrend) {
    try {
      const st = I.calcSuperTrend(chartBars, 10, 3.0);
      if (st.length) {
        const s = tvChart.addLineSeries({ lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
        s.setData(st);
        indicatorSeries.push(s);
      }
    } catch { /* ignore */ }
  }
  if (oscChart && (showRsi || showMacd)) {
    try {
      if (showRsi) {
        const rsi = I.calcRSI(chartBars, 14);
        const s = oscChart.addLineSeries({ color: "#A855F7", lineWidth: 2, priceLineVisible: false });
        s.setData(padToChartBars(rsi));
        s.createPriceLine({ price: 70, color: "rgba(242,54,69,0.5)", lineWidth: 1, lineStyle: 2, axisLabelVisible: false });
        s.createPriceLine({ price: 30, color: "rgba(38,166,154,0.5)", lineWidth: 1, lineStyle: 2, axisLabelVisible: false });
        oscSeries.push(s);
      } else if (showMacd) {
        const m = I.calcMACD(chartBars, 12, 26, 9);
        const hs = oscChart.addHistogramSeries({ priceLineVisible: false });
        hs.setData(padToChartBars(m.hist));
        const ms = oscChart.addLineSeries({ color: "#2979FF", lineWidth: 1, priceLineVisible: false });
        ms.setData(padToChartBars(m.macd));
        const ss = oscChart.addLineSeries({ color: "#F59E0B", lineWidth: 1, priceLineVisible: false });
        ss.setData(padToChartBars(m.signal));
        oscSeries.push(hs, ms, ss);
      }
    } catch { /* ignore */ }
  }
  const n = chartBars.length;
  const rangeValid = prevRange
    && Number.isFinite(prevRange.from)
    && Number.isFinite(prevRange.to)
    && prevRange.from < n - 3
    && prevRange.to > 3;
  if (preserveRange && rangeValid) {
    try { tvChart.timeScale().setVisibleLogicalRange(prevRange); } catch { /* ignore */ }
    if (oscChart && (showRsi || showMacd)) { try { oscChart.timeScale().setVisibleLogicalRange(prevRange); } catch { /* ignore */ } }
  } else {
    fitLatestWebBars(90);
  }
  setTimeout(() => {
    resizeWebCharts();
    if (!preserveRange || !rangeValid) fitLatestWebBars(90);
  }, 50);
}

function updateOhlcHud(candle, precision) {
  const hud = document.getElementById("chartOhlcText");
  if (!hud || !candle) return;
  hud.textContent = `O ${Number(candle.open).toFixed(precision)}   H ${Number(candle.high).toFixed(precision)}   L ${Number(candle.low).toFixed(precision)}   C ${Number(candle.close).toFixed(precision)}`;
}

function updateTrendlineOverlays(force = false) {
  if (!tvChart || !chartBars.length) return;
  const lines = (showTrendlines && latestAnalysis && latestAnalysis.symbol === currentSymbol) ? (latestAnalysis.trendlines || []) : [];
  const sig = showTrendlines ? `${currentSymbol}|${currentTf}|${JSON.stringify(lines)}` : "OFF";
  if (!force && sig === lastTrendlineSig) return;
  lastTrendlineSig = sig;

  const prevRange = tvChart.timeScale().getVisibleLogicalRange();
  trendlineSeries.forEach(s => {
    try { tvChart.removeSeries(s); } catch { /* ignore */ }
  });
  trendlineSeries = [];

  lines.forEach(tl => {
    try {
      const t1 = snapChartBarTime(Number(tl.p1_epoch));
      const tEnd = snapChartBarTime(Number(tl.end_epoch));
      const p1 = Number(tl.p1_price);
      const pEnd = Number(tl.end_price);
      if (t1 === null || tEnd === null || tEnd <= t1 || !Number.isFinite(p1) || !Number.isFinite(pEnd)) return;

      const pts = [{ time: t1, value: p1 }];
      const t2 = snapChartBarTime(Number(tl.p2_epoch));
      const p2 = Number(tl.p2_price);
      if (t2 !== null && t2 > t1 && t2 < tEnd && Number.isFinite(p2)) {
        pts.push({ time: t2, value: p2 });
      }
      pts.push({ time: tEnd, value: pEnd });

      const color = tl.kind === "SUPPORT" ? "#26A69A" : "#F23645";
      const series = tvChart.addLineSeries({
        color,
        lineWidth: 2,
        lineStyle: 0,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
        autoscaleInfoProvider: () => null,
      });
      series.setData(pts);
      trendlineSeries.push(series);
    } catch { /* ignore */ }
  });
  const nBars = chartBars.length;
  if (prevRange && Number.isFinite(prevRange.from) && Number.isFinite(prevRange.to) && prevRange.from < nBars - 3 && prevRange.to > 3) {
    try { tvChart.timeScale().setVisibleLogicalRange(prevRange); } catch { /* ignore */ }
  }
}

function snapEpochToChartBar(bars, targetEp) {
  if (!bars || !bars.length || !targetEp) return null;
  const firstT = Number(bars[0].time);
  const lastT = Number(bars[bars.length - 1].time);
  if (targetEp < firstT - 86400) return null;
  if (targetEp <= firstT) return firstT;
  if (targetEp >= lastT) return lastT;
  let best = firstT;
  for (let i = 0; i < bars.length; i++) {
    const bt = Number(bars[i].time);
    if (bt <= targetEp) best = bt;
    else break;
  }
  return best;
}

function updateSignalPriceLines() {
  if (!candleSeries) return;
  priceLines.forEach(pl => candleSeries.removePriceLine(pl));
  priceLines = [];
  updateTrendlineOverlays();

  const openOnSym = (latestOpenTrades || []).filter(t => t.symbol === currentSymbol);
  let hasTradeSlTp = openOnSym.length > 0;
  // Auto-Clean Mode: hide orange major zone lines while a trade is open on this symbol so Entry/SL/TP stay crystal clear
  if (!hasTradeSlTp && showAnalysisLevels && latestAnalysis && latestAnalysis.symbol === currentSymbol) {
    (latestAnalysis.liquidity_pools || []).forEach(p => {
      priceLines.push(
        candleSeries.createPriceLine({
          price: p.price,
          color: "rgba(245, 158, 11, 0.78)",
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: `${p.label}${p.touches > 1 ? ` (${p.touches}x)` : ""}`,
        })
      );
    });
    if (latestAnalysis.m5_bos_high != null) {
      priceLines.push(candleSeries.createPriceLine({ price: latestAnalysis.m5_bos_high, color: "#64748B", lineWidth: 1, lineStyle: 3, title: "BOS High" }));
    }
    if (latestAnalysis.m5_bos_low != null) {
      priceLines.push(candleSeries.createPriceLine({ price: latestAnalysis.m5_bos_low, color: "#64748B", lineWidth: 1, lineStyle: 3, title: "BOS Low" }));
    }
  }

  const markers = [];
  const dec = symbolDecimals(currentSymbol);

  openOnSym.forEach(t => {
    const isBuy = t.contract_type === "MULTUP";
    if (t.entry_spot != null) {
      priceLines.push(candleSeries.createPriceLine({
        price: Number(t.entry_spot),
        color: "#2979FF",
        lineWidth: 2,
        lineStyle: 0,
        axisLabelVisible: true,
        title: `Entry (${isBuy ? "BUY" : "SELL"}) ${Number(t.profit || 0) >= 0 ? "+" : ""}$${Number(t.profit || 0).toFixed(2)}`,
      }));
    }
    const barT = snapEpochToChartBar(chartBars, Number(t.purchase_time || 0));
    if (barT != null) {
      markers.push({
        time: barT,
        position: isBuy ? "belowBar" : "aboveBar",
        shape: isBuy ? "arrowUp" : "arrowDown",
        color: isBuy ? "#26A69A" : "#F23645",
        text: `${isBuy ? "BUY" : "SELL"}${t.entry_spot != null ? ` @ ${Number(t.entry_spot).toFixed(dec)}` : ""}`,
      });
    }
    if (t.trailing_active && t.trailing_stop_price != null) {
      hasTradeSlTp = true;
      const flUsd = Number(t.trailing_floor_usd || 0);
      const lockedPos = flUsd > 0;
      priceLines.push(candleSeries.createPriceLine({
        price: Number(t.trailing_stop_price),
        color: lockedPos ? "#10B981" : "#F59E0B",
        lineWidth: 2,
        lineStyle: 0,
        title: lockedPos ? `Stop Loss Locked (+$${flUsd.toFixed(2)})` : "Stop Loss Break-Even ($0)",
      }));
    } else if (t.stop_loss_price != null) {
      hasTradeSlTp = true;
      priceLines.push(candleSeries.createPriceLine({ price: t.stop_loss_price, color: "#F23645", lineWidth: 2, lineStyle: 2, title: "Stop Loss" }));
    }
    if (t.take_profit_price != null) {
      hasTradeSlTp = true;
      priceLines.push(candleSeries.createPriceLine({ price: t.take_profit_price, color: "#26A69A", lineWidth: 2, lineStyle: 2, title: "Take Profit" }));
    }
  });

  // Also mark recent closed trades on this symbol that fall within the visible chart window
  (latestClosedTrades || []).slice(0, 15).forEach(ct => {
    const sc = String(ct.shortcode || "").toUpperCase();
    if (!sc.includes(`_${currentSymbol.toUpperCase()}_`)) return;
    const isBuy = sc.startsWith("MULTUP");
    const barT = snapEpochToChartBar(chartBars, Number(ct.purchase_time || 0));
    if (barT != null && chartBars.length && barT >= Number(chartBars[0].time)) {
      const pnl = Number(ct.profit || 0);
      markers.push({
        time: barT,
        position: isBuy ? "belowBar" : "aboveBar",
        shape: isBuy ? "arrowUp" : "arrowDown",
        color: pnl >= 0 ? "#26A69A" : "#F23645",
        text: `${isBuy ? "BUY" : "SELL"} (${pnl >= 0 ? "+" : "-"}$${Math.abs(pnl).toFixed(0)})`,
      });
    }
  });

  try {
    markers.sort((a, b) => a.time - b.time);
    candleSeries.setMarkers(markers);
  } catch { /* ignore */ }

  // Only draw pending signal lines when there is NO active open trade on this symbol (prevents duplicate Entry line!)
  if (!openOnSym.length && latestState && latestState.pending_signal && latestState.pending_signal.symbol === currentSymbol) {
    const s = latestState.pending_signal;
    hasTradeSlTp = true;
    priceLines.push(
      candleSeries.createPriceLine({ price: s.entry, color: "#2979FF", lineWidth: 1, lineStyle: 2, title: "Entry" }),
      candleSeries.createPriceLine({ price: s.stop_loss, color: "#F23645", lineWidth: 2, lineStyle: 0, title: "SL" }),
      candleSeries.createPriceLine({ price: s.tp1, color: "#26A69A", lineWidth: 1, lineStyle: 2, title: "TP1" }),
      candleSeries.createPriceLine({ price: s.tp2, color: "#26A69A", lineWidth: 2, lineStyle: 0, title: "TP2" })
    );
  }

  // Always show projected Stop Loss & Take Profit reference lines for Owner when no live trade is open on this symbol
  const isProtectedWebView = Boolean(latestAnalysis && latestAnalysis.symbol === currentSymbol && latestAnalysis.strategy === "ai_engine");
  if (!hasTradeSlTp && !isProtectedWebView && chartBars.length >= 15) {
    const lastPx = Number(chartBars[chartBars.length - 1].close);
    let atr = (latestAnalysis && latestAnalysis.symbol === currentSymbol && latestAnalysis.m5_atr != null)
      ? Number(latestAnalysis.m5_atr)
      : 0;
    if (!Number.isFinite(atr) || atr <= 0) {
      let sum = 0;
      const tail = chartBars.slice(-14);
      tail.forEach(b => { sum += Math.abs(Number(b.high) - Number(b.low)); });
      atr = sum / tail.length;
    }
    if (Number.isFinite(lastPx) && lastPx > 0 && Number.isFinite(atr) && atr > 0) {
      const ana = (latestAnalysis && latestAnalysis.symbol === currentSymbol) ? latestAnalysis : null;
      const sc = latestScanners && latestScanners[currentSymbol];
      const h1b = String((ana && ana.h1_bias) || (sc && sc.h1_bias) || "NEUTRAL").toUpperCase();
      const h4b = String((ana && ana.h4_bias) || (sc && sc.h4_bias) || "NEUTRAL").toUpperCase();
      const indV = String((ana && ana.indicators && ana.indicators.verdict) || "").toUpperCase();
      const dir = (h1b === "LONG" || h1b === "SHORT")
        ? h1b
        : ((h4b === "LONG" || h4b === "SHORT") ? h4b : (indV.includes("SELL") ? "SHORT" : "LONG"));
      const rr = Number((latestState && latestState.risk_shield && latestState.risk_shield.target_rr) || 2.0);
      const slDist = atr * 1.5;
      const tpDist = slDist * rr;
      // Predict pullback entry level: nearest key zone in trend direction (0.25..3.0 ATR away), else 0.5 ATR pullback
      let estEntry = dir === "SHORT" ? (lastPx + atr * 0.5) : (lastPx - atr * 0.5);
      const pools = (ana && Array.isArray(ana.liquidity_pools)) ? ana.liquidity_pools : [];
      const candidates = pools
        .map(p => Number(p.price))
        .filter(p => Number.isFinite(p) && Math.abs(p - lastPx) >= atr * 0.25 && Math.abs(p - lastPx) <= atr * 3.0)
        .filter(p => (dir === "SHORT" ? p > lastPx : p < lastPx));
      if (candidates.length) {
        candidates.sort((a, b) => Math.abs(a - lastPx) - Math.abs(b - lastPx));
        estEntry = candidates[0];
      }
      const dirLbl = dir === "SHORT" ? "SELL" : "BUY";
      const estSl = dir === "SHORT" ? (estEntry + slDist) : (estEntry - slDist);
      const estTp = dir === "SHORT" ? (estEntry - tpDist) : (estEntry + tpDist);
      priceLines.push(
        candleSeries.createPriceLine({ price: estSl, color: "rgba(242, 54, 69, 0.85)", lineWidth: 1, lineStyle: 2, title: `Est. Stop Loss` }),
        candleSeries.createPriceLine({ price: estTp, color: "rgba(38, 166, 154, 0.85)", lineWidth: 1, lineStyle: 2, title: `Est. Take Profit (1:${rr})` }),
        candleSeries.createPriceLine({ price: estEntry, color: "#00B0FF", lineWidth: 2, lineStyle: 2, axisLabelVisible: true, title: `Est. Entry (${dirLbl})` })
      );
    }
  }
}

let isLoadingOlderBars = false;
let hasMoreOlderBars = true;

async function loadOlderWebBars() {
  if (isLoadingOlderBars || !hasMoreOlderBars || !chartBars.length || !candleSeries || !tvChart) return;
  const sym = currentSymbol;
  const tf = currentTf;
  const oldestTime = Number(chartBars[0].time);
  if (!Number.isFinite(oldestTime) || oldestTime <= 0) return;
  isLoadingOlderBars = true;
  try {
    const d = await api(`/api/candles/${encodeURIComponent(sym)}?timeframe=${encodeURIComponent(tf)}&before=${oldestTime}&limit=600`);
    if (currentSymbol !== sym || currentTf !== tf) return;
    const incoming = (d && d.candles ? d.candles : [])
      .map(c => ({
        time: Number(c.time != null ? c.time : c.epoch),
        open: Number(c.open),
        high: Number(c.high),
        low: Number(c.low),
        close: Number(c.close),
      }))
      .filter(c => Number.isFinite(c.time) && c.time < oldestTime);
    if (!incoming.length) {
      hasMoreOlderBars = false;
      return;
    }
    const prevRange = tvChart.timeScale().getVisibleLogicalRange();
    const seen = new Map();
    incoming.forEach(c => seen.set(c.time, c));
    chartBars.forEach(c => seen.set(c.time, c));
    const merged = Array.from(seen.values()).sort((a, b) => a.time - b.time);
    const added = merged.length - chartBars.length;
    if (added <= 0) {
      hasMoreOlderBars = false;
      return;
    }
    chartBars = merged;
    candleSeries.setData(chartBars);
    if (prevRange && Number.isFinite(prevRange.from) && Number.isFinite(prevRange.to)) {
      const shifted = { from: prevRange.from + added, to: prevRange.to + added };
      try { tvChart.timeScale().setVisibleLogicalRange(shifted); } catch { /* ignore */ }
      if (oscChart && (showRsi || showMacd)) {
        try { oscChart.timeScale().setVisibleLogicalRange(shifted); } catch { /* ignore */ }
      }
    }
    updateIndicatorOverlays(true);
    updateSignalPriceLines();
    hasMoreOlderBars = Boolean(d.has_more);
  } catch {
    /* ignore transient lazy-load errors */
  } finally {
    isLoadingOlderBars = false;
  }
}

function connectLiveChart(symbol, timeframe, isReconnect = false) {
  ensureTvChart();
  if (liveWs) {
    liveWs.onclose = null;
    liveWs.close();
    liveWs = null;
  }
  // Only wipe bars when switching symbol/timeframe — NEVER on transient reconnects (prevents flickering!)
  if (!isReconnect) {
    chartBars = [];
    isLoadingOlderBars = false;
    hasMoreOlderBars = true;
    clearAllChartOverlays();
    if (candleSeries) {
      try { candleSeries.setData([]); } catch { /* ignore */ }
    }
  }

  const badge = document.getElementById("liveBadge");
  const title = document.getElementById("chartTitle");
  const priceEl = document.getElementById("livePrice");
  const wsPill = document.getElementById("wsStatusPill");
  if (title) title.textContent = `${friendlySymbol(symbol)} · ${FRIENDLY_TFS[timeframe] || timeframe}`;
  if (badge) {
    badge.className = "live-badge";
    badge.innerHTML = `<span class="dot"></span>CONNECTING`;
  }
  updateTopbarContext();

  const precision = symbolDecimals(symbol);
  if (candleSeries) {
    candleSeries.applyOptions({
      priceFormat: { type: "price", precision, minMove: Math.pow(10, -precision) },
    });
  }

  if (timeframe === "M5" && candleSeries) {
    api(`/api/candles/${encodeURIComponent(symbol)}?limit=150`)
      .then(d => {
        if (currentSymbol !== symbol || currentTf !== timeframe) return;
        if (badge && !badge.classList.contains("connected") && d.candles && d.candles.length) {
          const bars = d.candles.map(c => ({ time: c.epoch, open: c.open, high: c.high, low: c.low, close: c.close }));
          chartBars = bars;
          candleSeries.setData(bars);
          updateSignalPriceLines();
          updateIndicatorOverlays(false);
          fitLatestWebBars(90);
          const last = bars[bars.length - 1];
          if (last) {
            lastPrices[symbol] = last.close;
            if (priceEl) priceEl.textContent = last.close.toFixed(precision);
            updateOhlcHud(last, precision);
          }
        }
      })
      .catch(() => {});
  }

  const proto = location.protocol === "https:" ? "wss" : "ws";
  const url = `${proto}://${location.host}/ws/live/${encodeURIComponent(symbol)}?timeframe=${encodeURIComponent(timeframe)}`;
  liveWs = new WebSocket(url);

  liveWs.onmessage = evt => {
    const msg = JSON.parse(evt.data);
    if (msg.type === "history" && candleSeries) {
      const seen = new Map();
      (msg.candles || []).forEach(c => {
        const t = Number(c.time);
        if (Number.isFinite(t)) seen.set(t, { time: t, open: Number(c.open), high: Number(c.high), low: Number(c.low), close: Number(c.close) });
      });
      chartBars = Array.from(seen.values()).sort((a, b) => a.time - b.time);
      lastTrendlineSig = "";
      candleSeries.setData(chartBars);
      updateSignalPriceLines();
      updateIndicatorOverlays(false);
      fitLatestWebBars(90);
      const last = chartBars[chartBars.length - 1];
      if (last) {
        lastPrices[symbol] = last.close;
        if (priceEl) priceEl.textContent = last.close.toFixed(precision);
        updateOhlcHud(last, precision);
      }
      if (badge) {
        badge.className = "live-badge connected";
        badge.innerHTML = `<span class="dot"></span>LIVE`;
      }
      if (wsPill) wsPill.innerHTML = `<span class="dot"></span><span>Live · ${friendlySymbol(symbol)}</span>`;
      renderQuotesList();
    } else if (msg.type === "ohlc" && candleSeries) {
      const c = {
        time: Number(msg.candle.time),
        open: Number(msg.candle.open),
        high: Number(msg.candle.high),
        low: Number(msg.candle.low),
        close: Number(msg.candle.close),
      };
      if (chartBars.length && c.time < chartBars[chartBars.length - 1].time) return;
      const isNewBar = chartBars.length > 0 && c.time > chartBars[chartBars.length - 1].time;
      try { candleSeries.update(c); } catch { /* ignore */ }
      if (!chartBars.length || isNewBar) chartBars.push(c);
      else chartBars[chartBars.length - 1] = c;
      if (isNewBar) {
        updateSignalPriceLines();
        updateIndicatorOverlays();
      }
      lastPrices[symbol] = c.close;
      if (priceEl) priceEl.textContent = msg.candle.close.toFixed(precision);
      updateOhlcHud(msg.candle, precision);
      if (badge) {
        badge.className = "live-badge connected";
        badge.innerHTML = `<span class="dot"></span>LIVE`;
      }
    } else if (msg.type === "error") {
      if (badge) {
        badge.className = "live-badge";
        badge.innerHTML = `<span class="dot"></span>OFFLINE`;
      }
    }
  };

  liveWs.onclose = () => {
    if (badge) {
      badge.className = "live-badge";
      badge.innerHTML = `<span class="dot"></span>RECONNECTING`;
    }
    setTimeout(() => {
      if (currentSymbol === symbol && currentTf === timeframe) connectLiveChart(symbol, timeframe, true);
    }, 3000);
  };
}

function updateLiveEquityReadout() {
  const eqEl = document.getElementById("kpiLiveEquity");
  const floating = (latestOpenTrades || []).reduce((acc, t) => acc + Number(t.profit || 0), 0);
  if (latestAccount && latestAccount.connected) {
    // Deriv Multiplier accounts deduct each open trade's stake (`buy_price`) from cash Balance upfront,
    // so true total account Equity = Cash Balance + Locked Open Stakes + Floating P/L.
    const isPractice = Boolean(latestAccount.is_practice_wallet || latestAccount.account_id === "PRACTICE-10K");
    const lockedStake = isPractice
      ? 0
      : (latestOpenTrades || []).reduce((acc, t) => acc + Number(t.buy_price || 0), 0);
    const liveEq = Number(latestAccount.balance) + lockedStake + floating;
    if (eqEl) {
      eqEl.textContent = `$${liveEq.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
      eqEl.className = `mt5-kv-val ${floating >= 0 ? "mt5-pos" : "mt5-neg"}`;
    }
    const lockedRow = document.getElementById("kpiLockedStakeRow");
    const lockedVal = document.getElementById("kpiLockedStake");
    if (lockedRow && lockedVal) {
      if (lockedStake > 0) {
        lockedRow.style.display = "";
        lockedVal.textContent = `$${lockedStake.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} (max risk)`;
      } else {
        lockedRow.style.display = "none";
      }
    }
  }
  updateTopbarContext();
}

function computeLocalRiskShield(balance, riskPct, riskMode, riskUsd, role, targetRr = 2.0) {
  const bal = Math.max(0, Number(balance || 0));
  const mode = String(riskMode || "pct").toLowerCase() === "fixed_usd" ? "fixed_usd" : "pct";
  const maxPct = String(role || "friend").toLowerCase() === "owner" ? 2.0 : 1.0;
  const clampedPct = Math.round(Math.max(0.25, Math.min(maxPct, Number(riskPct || 0.5))) * 100) / 100;
  const reqUsd = Math.round(Math.max(0, Number(riskUsd || 0)) * 100) / 100;
  const maxAllowedRr = bal <= 0 ? 2.0 : (bal < 50 ? 1.5 : (bal < 200 ? 2.0 : (bal < 500 ? 2.5 : 4.0)));
  const reqRr = Math.round(Math.max(1.5, Math.min(4.0, Number(targetRr || 2.0))) * 100) / 100;
  const rr = bal > 0 ? Math.min(reqRr, maxAllowedRr) : reqRr;
  const momentumWatchR = Math.round(Math.max(1.05, rr * 0.70) * 100) / 100;
  const maxFixedUsd = bal > 0 ? Math.round(Math.max(1, bal * 0.06) * 100) / 100 : Math.max(1, reqUsd || 1);

  let actualUsd = 1.0;
  let wasCapped = false;
  let effPct = clampedPct;
  if (mode === "fixed_usd" && reqUsd > 0) {
    const desired = Math.max(1, reqUsd);
    if (bal > 0 && desired > maxFixedUsd) {
      actualUsd = maxFixedUsd;
      wasCapped = true;
    } else {
      actualUsd = Math.round(desired * 100) / 100;
    }
    effPct = bal > 0 ? Math.round((actualUsd / bal) * 10000) / 100 : clampedPct;
  } else {
    actualUsd = bal > 0 ? Math.round(Math.max(1, bal * (clampedPct / 100)) * 100) / 100 : 1.0;
    effPct = bal > 0 ? Math.round((actualUsd / bal) * 10000) / 100 : clampedPct;
  }

  const dailyPct = Math.round(Math.min(15.0, Math.max(3.0, effPct * 3.0)) * 10) / 10;
  const ddPct = Math.round(Math.min(30.0, Math.max(10.0, effPct * 10.0)) * 10) / 10;
  const dailyUsd = bal > 0 ? Math.round(bal * (dailyPct / 100) * 100) / 100 : Math.round(actualUsd * 3 * 100) / 100;
  const ddUsd = bal > 0 ? Math.round(bal * (ddPct / 100) * 100) / 100 : Math.round(actualUsd * 10 * 100) / 100;
  const maxOpen = bal < 100 ? 2 : (bal < 500 ? 3 : 5);

  let warning = null;
  if (bal > 0 && reqRr > maxAllowedRr) {
    const nextTier = bal < 50 ? "$50 for 1:2.0" : (bal < 200 ? "$200 for 1:2.5" : "$500+ for all goals");
    warning = `Profit Goal auto-locked at 1:${maxAllowedRr} for your $${bal.toFixed(2)} balance (reach ${nextTier}).`;
  } else if (effPct > 2.5) {
    warning = `Aggressive risk (${effPct.toFixed(1)}% per trade). Auto-shields cap daily loss at -$${dailyUsd.toFixed(2)} (${dailyPct.toFixed(1)}%) and max ${maxOpen} open trades.`;
  } else if (wasCapped) {
    warning = `Requested $${reqUsd.toFixed(2)}/trade exceeded the 6% safety ceiling and was capped at $${actualUsd.toFixed(2)}/trade for your $${bal.toFixed(2)} balance.`;
  }
  return {
    balance: Math.round(bal * 100) / 100,
    risk_mode: mode,
    risk_per_trade_usd: actualUsd,
    effective_risk_pct: effPct,
    max_fixed_usd: maxFixedUsd,
    was_capped: wasCapped,
    daily_loss_lock_pct: dailyPct,
    daily_loss_lock_usd: dailyUsd,
    max_drawdown_kill_pct: ddPct,
    max_drawdown_kill_usd: ddUsd,
    max_open_trades: maxOpen,
    target_rr: rr,
    default_target_usd: Math.round(actualUsd * rr * 100) / 100,
    momentum_watch_r: momentumWatchR,
    momentum_watch_usd: Math.round(actualUsd * momentumWatchR * 100) / 100,
    high_risk_warning: warning,
  };
}

function getSelectedTargetRr() {
  const sel = document.getElementById("myTargetRrSelect");
  const cust = document.getElementById("myTargetRrCustom");
  if (!sel) return 2.0;
  const raw = sel.value === "custom" ? Number(cust ? cust.value : 2.0) : Number(sel.value);
  return Math.round(Math.max(1.5, Math.min(4.0, Number.isFinite(raw) ? raw : 2.0)) * 100) / 100;
}

function updateAutoShieldPreview() {
  const box = document.getElementById("autoShieldPreview");
  const modeEl = document.getElementById("myRiskMode");
  const pctLbl = document.getElementById("myRiskPctLabel");
  const usdLbl = document.getElementById("myRiskUsdLabel");
  const pctEl = document.getElementById("myRiskSelect");
  const usdEl = document.getElementById("myRiskUsdInput");
  const rrSel = document.getElementById("myTargetRrSelect");
  const rrCustLbl = document.getElementById("myTargetRrCustomLabel");
  if (!box || !modeEl) return;

  const isFixed = modeEl.value === "fixed_usd";
  if (pctLbl) pctLbl.style.display = isFixed ? "none" : "";
  if (usdLbl) usdLbl.style.display = isFixed ? "" : "none";
  if (rrCustLbl && rrSel) rrCustLbl.style.display = rrSel.value === "custom" ? "" : "none";

  const bal = (latestAccount && latestAccount.connected && Number(latestAccount.balance) > 0)
    ? Number(latestAccount.balance)
    : Number((currentUser && currentUser.deriv_balance) || 100);
  const role = (currentUser && currentUser.role) || "friend";
  const rr = getSelectedTargetRr();
  const sh = computeLocalRiskShield(bal, pctEl ? pctEl.value : 0.5, modeEl.value, usdEl ? usdEl.value : 2, role, rr);

  const warnHtml = sh.high_risk_warning
    ? `<div style="margin-top:6px;padding:6px 8px;border-radius:4px;background:rgba(245,158,11,0.12);color:var(--amber);font-weight:600;">${sh.high_risk_warning}</div>`
    : "";
  const isOwnerUser = !currentUser || currentUser.role === "owner";
  const protectCell = isOwnerUser
    ? `<div>Momentum Guard: <strong class="mt5-pos">Arms at +$${sh.momentum_watch_usd.toFixed(2)} (+${sh.momentum_watch_r}R)</strong></div>`
    : `<div>Profit Protection: <strong class="mt5-pos">Auto-Active</strong></div>`;
  box.innerHTML = `
    <div style="font-weight:700;margin-bottom:6px;">Your Auto-Calculated Safety Shield (on $${sh.balance.toFixed(2)} balance)</div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:4px 12px;" class="mono">
      <div>Risk / Trade: <strong>$${sh.risk_per_trade_usd.toFixed(2)} (${sh.effective_risk_pct.toFixed(1)}%)</strong></div>
      <div>1:${sh.target_rr} Profit Goal: <strong class="mt5-pos">+$${sh.default_target_usd.toFixed(2)}</strong></div>
      <div>Auto Daily Cap: <strong class="mt5-neg">-$${sh.daily_loss_lock_usd.toFixed(2)} (${sh.daily_loss_lock_pct.toFixed(1)}%)</strong></div>
      ${protectCell}
      <div>Account Kill-Switch: <strong class="mt5-neg">-$${sh.max_drawdown_kill_usd.toFixed(2)} (${sh.max_drawdown_kill_pct.toFixed(1)}%)</strong></div>
      <div>Max Open Trades: <strong>${sh.max_open_trades} at once</strong></div>
    </div>
    ${warnHtml}
  `;
}

function renderShieldBarsAndList(shield, liveRisk) {
  if (!shield) return;
  const dailyUsed = Number((liveRisk && liveRisk.daily_loss_pct) || 0);
  const ddUsed = Number((liveRisk && liveRisk.drawdown_pct) || 0);
  const rr = Number(shield.target_rr || shield.default_rr || 2.0);
  const dailyEl = document.getElementById("kpiDailyRisk");
  if (dailyEl) {
    dailyEl.textContent = `${dailyUsed.toFixed(1)}% / ${Number(shield.daily_loss_lock_pct).toFixed(1)}% ($${Number(shield.daily_loss_lock_usd).toFixed(2)})`;
  }
  const ddEl = document.getElementById("kpiDD");
  if (ddEl && shield.max_drawdown_kill_pct) {
    ddEl.textContent = `${ddUsed.toFixed(1)}% / ${Number(shield.max_drawdown_kill_pct).toFixed(1)}% ($${Number(shield.max_drawdown_kill_usd).toFixed(2)})`;
  }
  const riskListEl = document.getElementById("riskConfigList");
  if (riskListEl) {
    const isOwnerUser = !currentUser || currentUser.role === "owner";
    const heroBal = document.getElementById("shieldHeroBalance");
    const heroHint = document.getElementById("shieldHeroUnlockHint");
    if (heroBal && shield.balance != null) {
      heroBal.textContent = `$${Number(shield.balance).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    }
    if (heroHint) {
      heroHint.textContent = shield.rr_locked_hint || `All profit goals (up to 1:4.0) unlocked · Max ${shield.max_open_trades} open trades.`;
    }
    const modeLabel = shield.risk_mode === "fixed_usd"
      ? `$${Number(shield.risk_per_trade_usd).toFixed(2)} Fixed (${Number(shield.effective_risk_pct).toFixed(1)}%)`
      : `${Number(shield.effective_risk_pct).toFixed(2)}% ($${Number(shield.risk_per_trade_usd).toFixed(2)} / trade)`;
    const targetTxt = isOwnerUser
      ? `+$${Number(shield.default_target_usd).toFixed(2)} (BE @ +${Number(shield.be_arm_r || 1.15)}R)`
      : `+$${Number(shield.default_target_usd).toFixed(2)} · Auto-Protected`;
    riskListEl.innerHTML = `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;padding:10px 14px;">
        <div style="background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:10px;">
          <div class="muted" style="font-size:10.5px;">RISK / TRADE</div>
          <strong style="font-size:13.5px;display:block;margin-top:3px;">${modeLabel}</strong>
        </div>
        <div style="background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:10px;">
          <div class="muted" style="font-size:10.5px;">PROFIT GOAL (1:${rr})</div>
          <strong class="mt5-pos" style="font-size:13.5px;display:block;margin-top:3px;">${targetTxt}</strong>
        </div>
        <div style="background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:10px;">
          <div class="muted" style="font-size:10.5px;">AUTO DAILY CAP</div>
          <strong class="mt5-neg" style="font-size:13.5px;display:block;margin-top:3px;">-$${Number(shield.daily_loss_lock_usd).toFixed(2)} (-${Number(shield.daily_loss_lock_pct).toFixed(1)}%)</strong>
        </div>
        <div style="background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:10px;">
          <div class="muted" style="font-size:10.5px;">ACCOUNT KILL-SWITCH</div>
          <strong class="mt5-neg" style="font-size:13.5px;display:block;margin-top:3px;">-$${Number(shield.max_drawdown_kill_usd).toFixed(2)} (-${Number(shield.max_drawdown_kill_pct).toFixed(1)}%)</strong>
        </div>
      </div>
      <div class="risk-row"><span>Max Simultaneous Trades</span><strong>${shield.max_open_trades} open trades max</strong></div>
      <div class="risk-row"><span>Currency Correlation Guard</span><strong>Max 1 trade per currency</strong></div>
    `;
  }
}

function renderState(state) {
  latestState = state;
  updateSignalPriceLines();
  const killBtns = [document.getElementById("killSwitchBtn"), document.getElementById("killSwitchBtn2")];
  const isFriend = currentUser && currentUser.role === "friend";
  killBtns.forEach(btn => {
    if (!btn) return;
    if (isFriend) {
      const paused = !currentUser.active;
      btn.classList.toggle("armed", paused);
      btn.textContent = paused ? "RESUME BOT" : "PAUSE BOT";
    } else {
      btn.classList.toggle("armed", state.emergency_stop);
      btn.textContent = state.emergency_stop ? "RESUME ALL" : "STOP ALL";
    }
  });

  document.querySelectorAll(".mode-btn").forEach(b => {
    b.classList.toggle("active", b.dataset.mode === state.execution_mode);
  });
  const isAskFirst = state.execution_mode === "1-Tap Approval";
  const tExecDot = document.getElementById("tradeExecDot");
  const tExecLbl = document.getElementById("tradeExecLabel");
  const tExecSub = document.getElementById("tradeExecSub");
  const tExecBadge = document.getElementById("tradeExecBadge");
  const sExecBadge = document.getElementById("safetyExecModeBadge");
  const sExecDesc = document.getElementById("safetyExecModeDesc");
  if (tExecDot) tExecDot.className = `active-acc-dot ${isAskFirst ? "demo" : "real"}`;
  if (tExecLbl) tExecLbl.textContent = isAskFirst ? "Ask Me First: ON" : "Auto-Trade: ON";
  if (tExecSub) {
    tExecSub.textContent = isAskFirst
      ? "Sends Telegram & in-app Approve/Skip buttons before entering · Tap to change"
      : "Bot enters qualifying setups automatically · Tap to change";
  }
  if (tExecBadge) {
    tExecBadge.textContent = isAskFirst ? "ASK FIRST" : "AUTO";
    tExecBadge.className = `badge ${isAskFirst ? "status" : "long"}`;
  }
  if (sExecBadge) {
    sExecBadge.textContent = isAskFirst ? "ASK ME FIRST" : "AUTO-TRADE";
    sExecBadge.className = `badge ${isAskFirst ? "status" : "long"}`;
  }
  if (sExecDesc) {
    sExecDesc.textContent = isAskFirst
      ? "Ask Me First: when a setup appears, you get a chart + 1-Tap Approve/Skip button on Telegram and in the Trade tab."
      : "Auto-Trade ON: the bot enters verified setups automatically with Stop Loss, Take Profit & Profit-Lock.";
  }

  // Show 1-tap Unlock Daily Cap / Reset Kill-Switch banner whenever EITHER safety lock is tripped
  const ksBanner = document.getElementById("killSwitchBanner");
  const ksTitle = document.getElementById("killSwitchBannerTitle");
  const ksDesc = document.getElementById("killSwitchBannerDesc");
  const ksBtn = document.getElementById("btnResetKillSwitch");
  const ksTripped = Boolean(state.live_risk && state.live_risk.max_dd_killed);
  const dailyTripped = Boolean(state.live_risk && state.live_risk.daily_locked);
  if (ksBanner) {
    ksBanner.style.display = (ksTripped || dailyTripped) ? "flex" : "none";
    if (ksTripped) {
      if (ksTitle) ksTitle.innerHTML = "&#128680; Account Kill-Switch Triggered";
      if (ksDesc) {
        const ddVal = Number((state.live_risk && state.live_risk.drawdown_pct) || 0).toFixed(1);
        ksDesc.textContent = `Maximum drawdown limit was reached (-${ddVal}%) and new trades were automatically paused to protect your remaining balance. Tap below to recalibrate and resume.`;
      }
      if (ksBtn) ksBtn.textContent = "Reset Kill-Switch & Resume Trading";
    } else if (dailyTripped) {
      if (ksTitle) ksTitle.innerHTML = "&#128737; Daily Loss Cap Triggered";
      if (ksDesc) {
        const dlVal = Number((state.live_risk && state.live_risk.daily_loss_pct) || 0).toFixed(1);
        ksDesc.textContent = `Today's daily loss cap (-${dlVal}%) paused new trades until 1:00 AM WAT. Tap below if you want to unlock today's Daily Cap and resume immediately.`;
      }
      if (ksBtn) ksBtn.textContent = "Unlock Daily Cap & Resume Trading";
    }
  }

  // Practice (Demo) vs Real Money account badge & single toggle button
  const tmBadge = document.getElementById("tradingModeBadge");
  const tmDesc = document.getElementById("tradingModeDesc");
  const tmBox = document.getElementById("tradingModeStatusBox");
  const tmDot = document.getElementById("tradingModeDot");
  const tmHead = document.getElementById("tradingModeHeadline");
  const tmToggleBtn = document.getElementById("btnToggleTradingMode");
  const isRealTrading = state.trading_account_mode === "real";
  if (tmBox) tmBox.className = `trading-mode-status-box ${isRealTrading ? "real" : "demo"}`;
  if (tmDot) tmDot.className = `active-acc-dot ${isRealTrading ? "real" : "demo"}`;
  if (tmHead) tmHead.textContent = isRealTrading ? "Active Account: Real Money (LIVE)" : "Active Account: Practice (Demo)";
  if (tmBadge) {
    tmBadge.textContent = isRealTrading ? "REAL LIVE" : "DEMO ACTIVE";
    tmBadge.className = `badge ${isRealTrading ? "long" : "cyan"}`;
  }
  if (tmDesc) {
    tmDesc.textContent = isRealTrading
      ? `Real Money auto-trading is ACTIVE (${state.owner_risk_pct || 1}% risk/trade · A-List 55%+ winners · Automatic Profit-Lock ON). Demo Lab also runs in the background.`
      : `Your bot is trading safely on Practice (Demo) (${state.owner_risk_pct || 1}% risk/trade · Automatic Profit-Lock ON). Real Money auto-trading is OFF.`;
  }
  if (tmToggleBtn) {
    tmToggleBtn.textContent = isRealTrading ? "Switch Back to Practice (Demo)" : "Switch to Real Money \u2192";
    tmToggleBtn.className = isRealTrading ? "btn-primary sm" : "pill danger";
    tmToggleBtn.style.width = "100%";
    tmToggleBtn.style.padding = "10px 14px";
    tmToggleBtn.style.fontWeight = "700";
    tmToggleBtn.style.fontSize = "13px";
  }

  const s = state.pending_signal;
  const btnApprove = document.getElementById("btnApprove");
  const btnVeto = document.getElementById("btnVeto");
  const chartSummary = document.getElementById("chartBotSummary");

  if (s) {
    const dec = symbolDecimals(s.symbol);
    document.getElementById("sigDir").textContent = s.direction === "LONG" ? "BUY" : "SELL";
    document.getElementById("sigDir").className = `badge ${s.direction === "SHORT" ? "short" : "long"}`;
    document.getElementById("sigSymbol").textContent = friendlySymbol(s.symbol);
    document.getElementById("sigStatus").textContent = s.status;
    document.getElementById("sigScore").textContent = `${s.score}%`;
    document.getElementById("sigLiq").textContent = s.liquidity;
    document.getElementById("sigStr").textContent = s.structure;
    document.getElementById("sigFlow").textContent = s.flow;
    document.getElementById("sigEntry").textContent = Number(s.entry).toFixed(dec);
    document.getElementById("sigSL").textContent = Number(s.stop_loss).toFixed(dec);
    document.getElementById("sigTP1").textContent = Number(s.tp1).toFixed(dec);
    document.getElementById("sigTP2").textContent = Number(s.tp2).toFixed(dec);
    document.getElementById("sigVerdict").textContent = s.supervisor_verdict;
    updateChartFooterSummary();
    btnApprove.disabled = s.status !== "PENDING";
    btnVeto.disabled = s.status !== "PENDING";
  } else {
    document.getElementById("sigDir").textContent = "WAITING";
    document.getElementById("sigDir").className = "badge cyan";
    document.getElementById("sigStatus").textContent = state.emergency_stop ? "PAUSED" : "SCANNING";
    document.getElementById("sigScore").textContent = "—";
    document.getElementById("sigEntry").textContent = "—";
    document.getElementById("sigSL").textContent = "—";
    document.getElementById("sigTP1").textContent = "—";
    document.getElementById("sigTP2").textContent = "—";
    const verdictTxt = state.emergency_stop
      ? "Emergency Stop is ON — no new trades will be placed until you resume."
      : (state.execution_mode === "Demo Autonomous"
          ? "Auto-Trade ON — scanning live candles for high-confidence setups."
          : "Ask Me First ON — waiting for your approval before executing.");
    document.getElementById("sigVerdict").textContent = verdictTxt;
    updateChartFooterSummary();
    btnApprove.disabled = true;
    btnVeto.disabled = true;
  }

  const rc = state.risk_config;
  const activeShield = (latestAccount && latestAccount.risk_shield) || state.risk_shield;
  if (activeShield) {
    renderShieldBarsAndList(activeShield, state.live_risk);
  } else {
    const dailyEl = document.getElementById("kpiDailyRisk");
    if (dailyEl) dailyEl.textContent = `0.0% / ${rc.daily_loss_lock_pct}%`;

    document.getElementById("riskConfigList").innerHTML = `
      <div class="risk-row"><span>Max Risk Per Trade</span><strong>${rc.risk_per_trade_pct}% of Balance</strong></div>
      <div class="risk-row"><span>Daily Loss Pause</span><strong>Stops at -${rc.daily_loss_lock_pct}%</strong></div>
      <div class="risk-row"><span>Total Loss Kill-Switch</span><strong>Full stop at -${rc.max_drawdown_kill_pct}%</strong></div>
      <div class="risk-row"><span>Minimum Reward vs Risk</span><strong>At least ${rc.min_rr_ratio}x profit</strong></div>
      <div class="risk-row"><span>Max Positions Per Market</span><strong>${rc.max_open_trades_per_symbol} trade at a time</strong></div>
      <div class="risk-row"><span>USD Correlation Guard</span><strong>Max 1 USD pair open</strong></div>
    `;
  }

  if (state.open_signup !== undefined) {
    const regBadge = document.getElementById("regModeBadge");
    if (regBadge) {
      regBadge.textContent = state.open_signup ? "OPEN SIGNUP" : "INVITE-ONLY";
      regBadge.className = `badge ${state.open_signup ? "long" : "cyan"}`;
    }
    const urlIn = document.getElementById("ownerDerivSignupUrl");
    if (urlIn && !urlIn.value && state.deriv_signup_url) urlIn.value = state.deriv_signup_url;
  }

  document.getElementById("inviteCodesList").innerHTML = state.invite_codes.length
    ? state.invite_codes
        .map(c => {
          const safeCode = escapeHtml(c.code);
          const safeUsedBy = escapeHtml(c.used_by || "Friend");
          const safeCreated = escapeHtml(c.created_utc || "");
          const link = `${location.origin}/?invite=${encodeURIComponent(c.code)}`;
          return `<div class="invite-row mono">
            <div>
              <strong>${safeCode}</strong>
              <span class="badge ${c.used ? "short" : "long"}" style="margin-left:6px;">${c.used ? `USED (${safeUsedBy})` : "READY"}</span>
            </div>
            ${c.used ? `<span class="muted">${safeCreated}</span>` : `<button type="button" class="pill" onclick="copyInviteLink('${escapeHtml(link)}', this)">Copy Link</button>`}
          </div>`;
        })
        .join("")
    : `<div class="mt5-empty-row">No invite codes yet. Tap "+ Invite Code" to invite a friend.</div>`;

  // Render Free vs Pro upgrade banner & Owner Pro offer inputs
  const offer = state.pro_offer || {};
  const proBan = document.getElementById("proUpgradeBanner");
  if (proBan) {
    const showUpgrade = Boolean(currentUser && currentUser.role !== "owner" && !currentUser.is_pro);
    proBan.style.display = showUpgrade ? "flex" : "none";
    if (showUpgrade) {
      const tEl = document.getElementById("proBannerTitle");
      const iEl = document.getElementById("proBannerInfo");
      const lEl = document.getElementById("proBannerPayLink");
      const cEl = document.getElementById("proBannerCommunityLink");
      const spotTxt = offer.spot_badge ? ` · ${offer.spot_badge}` : "";
      if (tEl) tEl.textContent = `Upgrade to Pro (${offer.price_label || "$15 / month"})${spotTxt}`;
      if (iEl) iEl.textContent = offer.payment_info || "";
      if (lEl) {
        if (offer.payment_url) { lEl.href = offer.payment_url; lEl.style.display = "inline-flex"; }
        else { lEl.style.display = "none"; }
      }
      if (cEl) {
        if (offer.community_url) { cEl.href = offer.community_url; cEl.style.display = "inline-flex"; }
        else { cEl.style.display = "none"; }
      }
    }
  }
  const pPriceIn = document.getElementById("ownerProPriceInput");
  if (pPriceIn && document.activeElement !== pPriceIn && offer.price_label) pPriceIn.value = offer.price_label;
  const pInfoIn = document.getElementById("ownerProInfoInput");
  if (pInfoIn && document.activeElement !== pInfoIn && offer.payment_info != null) pInfoIn.value = offer.payment_info;
  const pUrlIn = document.getElementById("ownerProUrlInput");
  if (pUrlIn && document.activeElement !== pUrlIn && offer.payment_url != null) pUrlIn.value = offer.payment_url;
  const pCommIn = document.getElementById("ownerCommunityUrlInput");
  if (pCommIn && document.activeElement !== pCommIn && offer.community_url != null) pCommIn.value = offer.community_url;

  document.getElementById("membersList").innerHTML = state.members.length
    ? state.members
        .map(m => {
          const isPro = Boolean(m.is_pro);
          const planLbl = escapeHtml(m.pro_label || (isPro ? "Pro" : "Free"));
          const tierTag = m.price_tier === "early_bird_15"
            ? ` <span class="badge status" style="margin-left:4px;">Early-Bird $15</span>`
            : (m.price_tier === "standard_25" ? ` <span class="badge status" style="margin-left:4px;">Std $25</span>` : "");
          const safeName = escapeHtml(m.name || "Member");
          const safeAcc = escapeHtml(m.deriv_account_id || m.email || "");
          const safeMode = escapeHtml((m.account_mode || "demo").toUpperCase());
          const safeId = escapeHtml(m.id || "");
          return `<div class="member-row">
          <div>
            <strong>${safeName}</strong> <span class="badge ${isPro ? "long" : "status"}" style="margin-left:4px;">${planLbl}</span>${tierTag}
            <div class="muted mono" style="font-size:11.5px;">${safeAcc} · ${safeMode} · $${Number(m.deriv_balance || 0).toFixed(2)}</div>
          </div>
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;justify-content:flex-end;">
            <button type="button" class="pill" onclick="setMemberPlan('${safeId}','free',null)" style="${!isPro ? "opacity:0.55;" : ""}">Free</button>
            <button type="button" class="pill" onclick="setMemberPlan('${safeId}','pro',30)">+30d Pro</button>
            <button type="button" class="pill" onclick="setMemberPlan('${safeId}','pro',null)">Lifetime</button>
            <button type="button" class="pill" onclick="toggleMember('${safeId}')">${m.active ? "Pause" : "Resume"}</button>
          </div>
        </div>`;
        })
        .join("")
    : `<div class="mt5-empty-row">No invited friends connected yet.</div>`;

  syncChartSymbolDropdown();
  renderQuotesList();
}

function drawEquityCurve(metrics) {
  const canvas = document.getElementById("equityCanvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const rect = canvas.parentElement.getBoundingClientRect();
  if (rect.width < 40) return;
  canvas.width = Math.max(300, rect.width * devicePixelRatio);
  canvas.height = Math.max(200, rect.height * devicePixelRatio);
  ctx.scale(devicePixelRatio, devicePixelRatio);
  const W = rect.width, H = rect.height;
  ctx.clearRect(0, 0, W, H);

  const pts = metrics.equity_curve || [];
  if (pts.length < 2) {
    ctx.fillStyle = "#848E9C";
    ctx.font = "12px Inter, sans-serif";
    ctx.fillText("Run a simulation to view the balance curve.", 14, 34);
    return;
  }

  const pad = { t: 16, r: 58, b: 20, l: 10 };
  const vals = pts.map(p => p.equity);
  const minV = Math.min(...vals, metrics.initial_balance) * 0.995;
  const maxV = Math.max(...vals, metrics.initial_balance) * 1.005;
  const range = Math.max(maxV - minV, 1);
  const xOf = i => pad.l + (i / (pts.length - 1)) * (W - pad.l - pad.r);
  const yOf = v => pad.t + (1 - (v - minV) / range) * (H - pad.t - pad.b);

  ctx.setLineDash([4, 4]);
  ctx.strokeStyle = "rgba(132,142,156,0.35)";
  const yBase = yOf(metrics.initial_balance);
  ctx.beginPath(); ctx.moveTo(pad.l, yBase); ctx.lineTo(W - pad.r, yBase); ctx.stroke();
  ctx.setLineDash([]);

  const isPos = metrics.final_equity >= metrics.initial_balance;
  ctx.strokeStyle = isPos ? "#2979FF" : "#F23645";
  ctx.lineWidth = 2;
  ctx.beginPath();
  pts.forEach((p, i) => {
    const x = xOf(i), y = yOf(p.equity);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.stroke();

  ctx.fillStyle = "#848E9C";
  ctx.font = "11px JetBrains Mono";
  ctx.fillText(`$${maxV.toFixed(0)}`, W - pad.r + 6, pad.t + 6);
  ctx.fillText(`$${metrics.final_equity.toFixed(0)}`, W - pad.r + 6, yOf(metrics.final_equity) + 4);
  ctx.fillText(`$${minV.toFixed(0)}`, W - pad.r + 6, H - pad.b);
}

async function renderSelectedReport() {
  const sel = document.getElementById("reportSelect");
  const chosen = allReports.find(r => r.run_id === (sel && sel.value)) || allReports[0];
  if (!chosen) return;
  const m = chosen.metrics;

  const pfEl = document.getElementById("kpiPF");
  if (pfEl) pfEl.textContent = m.profit_factor === Infinity ? "∞" : m.profit_factor.toFixed(2);
  const wrEl = document.getElementById("kpiWinRate");
  if (wrEl) wrEl.textContent = `${m.win_rate_pct.toFixed(1)}% wins · ${m.total_trades} deals`;
  const ddEl = document.getElementById("kpiDD");
  if (ddEl) ddEl.textContent = `${m.max_drawdown_pct.toFixed(2)}% / 10%`;
  const ddBar = document.getElementById("kpiDDBar");
  if (ddBar) {
    ddBar.style.width = `${Math.min(100, m.max_drawdown_pct * 10)}%`;
    ddBar.className = `bar-fill ${m.max_drawdown_pct >= 8 ? "coral" : "emerald"}`;
  }
  const runLbl = document.getElementById("activeRunLabel");
  if (runLbl) runLbl.textContent = chosen.run_id;

  drawEquityCurve(m);

  const months = Object.entries(m.monthly_pnl || {});
  document.getElementById("monthlyGrid").innerHTML = months.length
    ? months.map(([ym, pnl]) => `<div class="month-cell mono"><span>${ym}</span><strong class="${pnl >= 0 ? "mt5-pos" : "mt5-neg"}">${pnl >= 0 ? "+" : ""}$${pnl.toFixed(2)}</strong></div>`).join("")
    : `<div class="mt5-empty-row">No monthly data</div>`;

  const tr = await api(`/api/reports/${chosen.run_id}/trades`);
  const rows = (tr.trades || []).slice(-15).reverse();
  document.getElementById("recentTradesBody").innerHTML = rows.length
    ? rows.map(t => `
      <tr class="mono">
        <td>#${t.trade_id}</td>
        <td>${t.exit_utc}</td>
        <td><span class="badge ${t.direction === "LONG" ? "long" : "short"}">${t.direction === "LONG" ? "BUY" : "SELL"}</span></td>
        <td>${Number(t.entry_price).toFixed(symbolDecimals(t.symbol))}</td>
        <td>${Number(t.exit_price).toFixed(symbolDecimals(t.symbol))}</td>
        <td style="font-family:Inter,sans-serif;">${plainExitReason(t.exit_reason)}</td>
        <td class="${Number(t.r_multiple) >= 0 ? "mt5-pos" : "mt5-neg"}">${Number(t.r_multiple) >= 0 ? "+" : ""}${Number(t.r_multiple).toFixed(2)}R</td>
        <td class="${Number(t.pnl) >= 0 ? "mt5-pos" : "mt5-neg"}">${Number(t.pnl) >= 0 ? "+" : ""}$${Number(t.pnl).toFixed(2)}</td>
      </tr>`).join("")
    : `<tr><td colspan="8" class="muted center">No trades in this test run</td></tr>`;
}

function fmtEpochWat(ep) {
  if (!ep) return "—";
  return `${new Date(ep * 1000).toLocaleString("en-NG", {
    timeZone: "Africa/Lagos",
    month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  })} WAT`;
}

function fmtTimeOnlyWat(ep) {
  if (!ep) return "—";
  return `${new Date(ep * 1000).toLocaleTimeString("en-NG", {
    timeZone: "Africa/Lagos",
    hour: "2-digit", minute: "2-digit", hour12: false,
  })} WAT`;
}

function fmtDuration(startEp, endEp) {
  const s = Number(startEp || 0);
  const e = Number(endEp || Math.floor(Date.now() / 1000));
  if (!s || e < s) return "";
  const diff = Math.max(0, Math.floor(e - s));
  if (diff < 60) return `${diff}s`;
  const minsTotal = Math.floor(diff / 60);
  const d = Math.floor(minsTotal / 1440);
  const h = Math.floor((minsTotal % 1440) / 60);
  const m = minsTotal % 60;
  if (d > 0) return `${d}d ${h}h${m > 0 ? ` ${m}m` : ""}`;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m`;
}

function fmtEpochUtc(ep) {
  return fmtEpochWat(ep);
}

async function loadDerivTrades(forceRefresh = false) {
  try {
    const qParts = ["limit=200"];
    if (forceRefresh) qParts.push("refresh=true");
    if (currentUser && currentUser.role === "owner" && ownerViewMode) {
      qParts.push(`view_mode=${encodeURIComponent(ownerViewMode)}`);
    }
    const data = await api(`/api/me/deriv/trades?${qParts.join("&")}`);
    if (data.error && !data.open_trades?.length && (latestOpenTrades.length || latestClosedTrades.length)) {
      return; // Preserve last known good positions on transient broker hiccup
    }
    const open = data.open_trades || [];
    const closed = data.closed_trades || [];
    latestOpenTrades = open;
    latestClosedTrades = closed;
    updateSignalPriceLines();
    updateLiveEquityReadout();

    // Practice Win -> Upgrade to Pro celebration nudge for Free users
    const winNudgeEl = document.getElementById("proWinNudge");
    if (winNudgeEl) {
      const wins = closed.filter(t => Number(t.profit || 0) > 0);
      const totalWon = wins.reduce((acc, t) => acc + Number(t.profit || 0), 0);
      if (currentUser && currentUser.role !== "owner" && !currentUser.is_pro && wins.length > 0) {
        winNudgeEl.style.display = "block";
        winNudgeEl.textContent = `Nice win! Your Practice bot already booked +$${totalWon.toFixed(2)} across ${wins.length} winning trade${wins.length === 1 ? "" : "s"} — upgrade to Pro to run this exact bot 24/7 on your own Deriv account!`;
      } else {
        winNudgeEl.style.display = "none";
      }
    }

    const openList = document.getElementById("openTradesList");
    const isOwnerUser = !currentUser || currentUser.role === "owner";
    const isProUser = isOwnerUser || Boolean(currentUser && currentUser.is_pro);
    const filteredOpen = open.filter(t => {
      const m = String(t.trade_mode || "day").toLowerCase();
      if (activeWorkspace === "scalp") return m === "scalp";
      return m !== "scalp";
    });
    const wsClosedCount = closed.filter(t => {
      const m = String(t.trade_mode || "day").toLowerCase();
      return activeWorkspace === "scalp" ? m === "scalp" : m !== "scalp";
    }).length;
    document.getElementById("openCount").textContent = filteredOpen.length;
    document.getElementById("closedCount").textContent = wsClosedCount;
    const navBadge = document.getElementById("navOpenBadge");
    if (navBadge) navBadge.textContent = filteredOpen.length;
    const openWsTag = document.getElementById("openWsTag");
    if (openWsTag) openWsTag.textContent = activeWorkspace === "scalp" ? "Scalp" : "Day";
    openList.innerHTML = filteredOpen.length
      ? filteredOpen.map(t => {
        const pnlCls = t.profit >= 0 ? "mt5-pos" : "mt5-neg";
        if (t.contract_type === "MASKED" || t.symbol === "PRO_SIGNAL") {
          const minsLeft = Math.max(1, Math.ceil(Number(t.masked_seconds_left || 60) / 60));
          return `
            <div class="mt5-row">
              <div class="mt5-row-left">
                <div class="mt5-row-top">
                  <span class="mt5-row-sym">Pro Signal Active</span>
                  <span class="badge status" style="margin-left:4px;">LIVE PRACTICE</span>
                </div>
                <div class="mt5-row-sub mono">Market &amp; entry unlock in ~${minsLeft}m (or upgrade to Pro for instant live Deriv auto-trades)</div>
              </div>
              <div class="mt5-row-right">
                <div class="mt5-row-pnl mono ${pnlCls}">${t.profit >= 0 ? "+" : "-"}$${Math.abs(t.profit).toFixed(2)}</div>
                <button type="button" class="pill danger" onclick="closeDemoTrade(${t.contract_id}, this)">Close</button>
              </div>
            </div>`;
        }
        const isBuy = t.contract_type === "MULTUP";
        const isScalp = String(t.trade_mode || "day").toLowerCase() === "scalp";
        const modeBadge = isOwnerUser
          ? `<span class="badge ${isScalp ? "cyan" : "status"}" style="font-size:10px;padding:1px 5px;margin-left:4px;">${isScalp ? "⚡ SCALP" : "DAY"}</span>`
          : "";
        const dec = symbolDecimals(t.symbol);
        const entryStr = t.entry_spot != null ? Number(t.entry_spot).toFixed(dec) : "—";
        const curStr = t.current_spot != null ? Number(t.current_spot).toFixed(dec) : "—";
        let trailLine = "";
        if (isOwnerUser) {
          const armR = Number(t.trailing_arm_r || 1.40);
          const guardR = Number(t.momentum_guard_r || 1.40);
          trailLine = t.trailing_active && t.trailing_floor_usd != null
            ? `<div class="mt5-row-sub mono mt5-pos">Trailing Floor Locked: +$${Number(t.trailing_floor_usd).toFixed(2)} (Peak +$${Number(t.trailing_peak_usd || 0).toFixed(2)})${t.momentum_guard_active ? " · Momentum Guard ON" : ""}</div>`
            : `<div class="mt5-row-sub mono">Break-Even locks at +$${(t.buy_price * armR).toFixed(2)} (+${armR}R) · Momentum Guard at +$${(t.buy_price * guardR).toFixed(2)} (+${guardR}R)</div>`;
        } else if (isProUser) {
          trailLine = t.trailing_active && t.trailing_floor_usd != null
            ? `<div class="mt5-row-sub mono mt5-pos">Profit Locked: +$${Number(t.trailing_floor_usd).toFixed(2)} · Trailing Stop ON</div>`
            : `<div class="mt5-row-sub mono">Auto Profit-Protection Active</div>`;
        }
        const openTimeStr = t.purchase_time
          ? `<div class="mt5-row-sub mono">Opened ${fmtEpochWat(t.purchase_time)} · Running ${fmtDuration(t.purchase_time)}</div>`
          : "";
        return `
          <div class="mt5-row" style="cursor:pointer;" title="Click to open ${friendlySymbol(t.symbol)} chart" onclick="openTradeChart('${t.symbol}')">
            <div class="mt5-row-left">
              <div class="mt5-row-top">
                <span class="mt5-row-sym">${friendlySymbol(t.symbol)},</span>
                <span class="mt5-row-dir ${isBuy ? "buy" : "sell"}">${isBuy ? "buy" : "sell"} $${t.buy_price.toFixed(2)}</span>
                ${modeBadge}
                <span style="font-size:11px;color:var(--accent);font-weight:600;margin-left:4px;">Chart &rarr;</span>
              </div>
              <div class="mt5-row-sub mono">${entryStr} &rarr; ${curStr} &nbsp;·&nbsp; ${t.profit_percentage.toFixed(1)}%</div>
              ${openTimeStr}
              ${trailLine}
            </div>
            <div class="mt5-row-right">
              <div class="mt5-row-pnl mono ${pnlCls}">${t.profit >= 0 ? "+" : "-"}$${Math.abs(t.profit).toFixed(2)}</div>
              <button type="button" class="pill danger" onclick="event.stopPropagation(); closeDemoTrade(${t.contract_id}, this)">Close</button>
            </div>
          </div>`;
      }).join("")
      : `<div class="mt5-empty-row">No open positions — Bot is scanning markets</div>`;

    renderClosedHistoryList();
  } catch (e) {
    document.getElementById("openTradesList").innerHTML = `<div class="mt5-empty-row">Unable to load trades: ${escapeHtml(e.message)}</div>`;
  }
}

function _watYmd(ep) {
  if (!ep) return "";
  const d = new Date((Number(ep) + 3600) * 1000);
  const y = d.getUTCFullYear();
  const m = String(d.getUTCMonth() + 1).padStart(2, "0");
  const day = String(d.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function _tradeScalpKind(t) {
  if (t.scalp_kind) return String(t.scalp_kind).toLowerCase();
  const sym = String(t.symbol || "");
  return sym.startsWith("frx") ? "fx_tech" : "synthetic";
}

function renderHistorySubFilterBar(wsClosed) {
  const bar = document.getElementById("histSubFilterBar");
  if (!bar) return;
  const isScalp = activeWorkspace === "scalp";
  let buttons;
  if (isScalp) {
    const synN = wsClosed.filter(t => _tradeScalpKind(t) === "synthetic").length;
    const fxTechN = wsClosed.filter(t => _tradeScalpKind(t) === "fx_tech").length;
    const fxNewsN = wsClosed.filter(t => _tradeScalpKind(t) === "fx_news").length;
    buttons = [
      { key: "all", label: `All (${wsClosed.length})` },
      { key: "synthetic", label: `Synthetics (${synN})` },
      { key: "fx_tech", label: `FX Technical (${fxTechN})` },
      { key: "fx_news", label: `FX News (${fxNewsN})` },
    ];
  } else {
    const synN = wsClosed.filter(t => !String(t.symbol || "").startsWith("frx")).length;
    const fxN = wsClosed.length - synN;
    buttons = [
      { key: "all", label: `All (${wsClosed.length})` },
      { key: "synthetic", label: `Synthetics (${synN})` },
      { key: "forex", label: `Forex (${fxN})` },
    ];
  }
  if (!buttons.some(b => b.key === histSubFilter)) histSubFilter = "all";
  bar.innerHTML =
    `<span class="muted" style="font-size:11.5px;font-weight:600;margin-right:2px;">Filter:</span>` +
    buttons.map(b => {
      const act = b.key === histSubFilter;
      return `<button type="button" class="pill sm${act ? " active" : ""}" data-hsub="${b.key}"${act ? ' style="font-weight:700;"' : ""}>${b.label}</button>`;
    }).join("");
  bar.querySelectorAll("[data-hsub]").forEach(btn => {
    btn.addEventListener("click", () => {
      histSubFilter = btn.dataset.hsub || "all";
      renderClosedHistoryList();
    });
  });
}

function renderClosedHistoryList() {
  const allClosed = latestClosedTrades || [];
  const wsClosed = allClosed.filter(t => {
    const tMode = String(t.trade_mode || "day").toLowerCase();
    return activeWorkspace === "scalp" ? tMode === "scalp" : tMode !== "scalp";
  });
  const closedCountEl = document.getElementById("closedCount");
  if (closedCountEl) closedCountEl.textContent = wsClosed.length;
  renderHistorySubFilterBar(wsClosed);

  const nowSec = Math.floor(Date.now() / 1000);
  const curMonthWat = _watYmd(nowSec).slice(0, 7);

  let filtered = wsClosed.filter(t => {
    if (histSubFilter !== "all") {
      if (activeWorkspace === "scalp") {
        if (_tradeScalpKind(t) !== histSubFilter) return false;
      } else {
        const isFx = String(t.symbol || "").startsWith("frx");
        if (histSubFilter === "forex" && !isFx) return false;
        if (histSubFilter === "synthetic" && isFx) return false;
      }
    }
    const pnl = Number(t.profit || 0);
    if (histOutcomeFilter === "win" && pnl < 0) return false;
    if (histOutcomeFilter === "loss" && pnl >= 0) return false;
    const ep = Number(t.sell_time || t.purchase_time || 0);
    if (histDateVal) {
      return _watYmd(ep) === histDateVal;
    }
    if (histMonthVal) {
      return _watYmd(ep).slice(0, 7) === histMonthVal;
    }
    if (histRangeFilter === "7d") return ep >= (nowSec - 7 * 86400);
    if (histRangeFilter === "month") return _watYmd(ep).slice(0, 7) === curMonthWat;
    if (histRangeFilter === "3m") return ep >= (nowSec - 92 * 86400);
    return true;
  });

  if (histRangeFilter === "recent20" && !histDateVal && !histMonthVal) {
    filtered = filtered.slice(0, 20);
  }

  const totalProfit = filtered.reduce((acc, c) => acc + Number(c.profit || 0), 0);
  const wins = filtered.filter(c => Number(c.profit || 0) >= 0).length;
  const wr = filtered.length ? (wins / filtered.length) * 100 : 0;

  const histProfitEl = document.getElementById("histProfit");
  if (histProfitEl) {
    histProfitEl.textContent = `${totalProfit >= 0 ? "+" : "-"}$${Math.abs(totalProfit).toFixed(2)}`;
    histProfitEl.className = `mt5-kv-val ${totalProfit >= 0 ? "mt5-pos" : "mt5-neg"}`;
  }
  const histCountEl = document.getElementById("histCount");
  if (histCountEl) histCountEl.textContent = `${filtered.length}${wsClosed.length > filtered.length ? ` of ${wsClosed.length}` : ""}`;
  const histWrEl = document.getElementById("histWinRate");
  if (histWrEl) histWrEl.textContent = `${wr.toFixed(1)}% (${wins}W / ${filtered.length - wins}L)`;

  const closedList = document.getElementById("closedTradesList");
  if (!closedList) return;
  closedList.innerHTML = filtered.length
    ? filtered.map(t => {
      const p = parseShortcodeParts(t.shortcode);
      const isWin = t.profit >= 0;
      const isScalpDeal = String(t.trade_mode || "day").toLowerCase() === "scalp";
      const dealModeBadge = (!currentUser || currentUser.role === "owner")
        ? `<span class="badge ${isScalpDeal ? "cyan" : "status"}" style="font-size:10px;padding:1px 5px;margin-left:4px;">${isScalpDeal ? "⚡ SCALP" : "DAY"}</span>`
        : "";
      const cid = String(t.contract_id || "");
      const diag = t.diagnosis || {};
      const peBadge = diag.post_exit_badge
        ? ` · <span class="${diag.post_exit_verdict === "GOOD_SAVE" ? "mt5-pos" : (diag.post_exit_verdict === "CLOSED_TOO_EARLY" ? "mt5-neg" : "")}">${diag.post_exit_badge}</span>`
        : "";
      const durTxt = (t.purchase_time && t.sell_time) ? fmtDuration(t.purchase_time, t.sell_time) : "";
      const timeRangeLine = (t.purchase_time && t.sell_time)
        ? `<div class="mt5-row-sub mono">Opened ${fmtEpochWat(t.purchase_time).replace(" WAT", "")} &rarr; Closed ${fmtTimeOnlyWat(t.sell_time)}${durTxt ? ` · Ran ${durTxt}` : ""}</div>`
        : "";
      return `
        <div class="mt5-row clickable" onclick="window.openTradeDiagnosis('${cid}')">
          <div class="mt5-row-left">
            <div class="mt5-row-top">
              <span class="mt5-row-sym">${p.sym},</span>
              <span class="mt5-row-dir ${p.dir}">${p.dirLabel} $${t.buy_price.toFixed(2)}</span>
              ${dealModeBadge}
            </div>
            <div class="mt5-row-sub mono">Return $${t.sell_price.toFixed(2)} · ${isWin ? "Profit Goal" : "Stop Protected"}${peBadge}</div>
            ${timeRangeLine}
            <div class="diag-tap-hint">Tap for plain-English diagnosis &rsaquo;</div>
          </div>
          <div class="mt5-row-right">
            <div class="mt5-row-time mono">${durTxt ? `Ran ${durTxt}` : fmtEpochWat(t.sell_time)}</div>
            <div class="mt5-row-pnl mono ${isWin ? "mt5-pos" : "mt5-neg"}">${isWin ? "+" : "-"}$${Math.abs(t.profit).toFixed(2)}</div>
          </div>
        </div>`;
    }).join("")
    : `<div class="mt5-empty-row">No deals match this filter</div>`;
}

window.closeTradeDiagnosis = function() {
  const modal = document.getElementById("tradeDiagModal");
  if (modal) modal.style.display = "none";
};

function renderTradeDiagnosisModal(diag) {
  const modal = document.getElementById("tradeDiagModal");
  const badge = document.getElementById("diagBadge");
  const headline = document.getElementById("diagHeadline");
  const body = document.getElementById("diagBody");
  if (!modal || !body) return;

  if (badge) {
    badge.textContent = diag.won ? "WINNING TRADE DIAGNOSIS" : "LOSS POST-MORTEM";
    badge.className = `badge ${diag.won ? "long" : "short"}`;
  }
  if (headline) headline.textContent = diag.headline || "Trade Diagnosis";

  const whyHtml = (diag.why_it_happened || [])
    .map(item => `<li>${item}</li>`)
    .join("");
  const factsHtml = (diag.facts || [])
    .map(f => `<div class="diag-fact-row"><span>${f.label}</span><strong class="mono">${f.value}</strong></div>`)
    .join("");

  body.innerHTML = `
    <div>
      <div class="diag-section-title">What Happened</div>
      <div class="diag-summary">${diag.outcome_summary || ""}</div>
    </div>
    <div>
      <div class="diag-section-title">${diag.won ? "Why This Trade Won" : "Why This Trade Lost"}</div>
      <ul class="diag-bullets">${whyHtml}</ul>
    </div>
    <div>
      <div class="diag-section-title">What Your Bot Learned</div>
      <div class="diag-learned-box">${diag.what_bot_learned || ""}</div>
    </div>
    <div>
      <div class="diag-section-title">Trade &amp; Market Snapshot</div>
      <div class="diag-facts">${factsHtml}</div>
    </div>
  `;
  modal.style.display = "flex";
}

window.openTradeDiagnosis = async function(contractId) {
  const cid = String(contractId || "");
  if (!cid) return;
  const fromClosed = latestClosedTrades.find(t => String(t.contract_id) === cid);
  if (fromClosed && fromClosed.diagnosis) {
    renderTradeDiagnosisModal(fromClosed.diagnosis);
    return;
  }
  const fromDna = latestDnaTrades.find(t => String(t.contract_id) === cid);
  if (fromDna && fromDna.diagnosis) {
    renderTradeDiagnosisModal(fromDna.diagnosis);
    return;
  }
  try {
    const res = await api(`/api/trades/${encodeURIComponent(cid)}/diagnosis`);
    if (res && res.diagnosis) renderTradeDiagnosisModal(res.diagnosis);
  } catch (e) {
    alert("Could not load diagnosis: " + e.message);
  }
};

window.closeDemoTrade = async function(contractId, btnEl) {
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = "Closing..."; }
  try {
    await api(`/api/deriv/trades/${contractId}/close`, { method: "POST" });
    const row = btnEl ? btnEl.closest(".mt5-row") : null;
    if (row) row.remove();
    await Promise.all([loadDerivTrades(true), refreshAccountHeaderFn(true)]);
  } catch (e) {
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = "Close"; }
    alert("Close failed: " + e.message);
  }
};

let refreshAccountHeaderFn = async () => {};
let learnPollTimer = null;

function scheduleLearningPoll(isRunning) {
  if (learnPollTimer) {
    clearTimeout(learnPollTimer);
    learnPollTimer = null;
  }
  if (isRunning) {
    learnPollTimer = setTimeout(() => loadLearningReport(), 5000);
  }
}

async function loadLearningReport() {
  if (currentUser && currentUser.role !== "owner") return;
  try {
    const data = await api("/api/learning/report");
    const attr = data.attribution || {};
    const lastRun = data.last_run_utc ? `Last cycle: ${data.last_run_utc}` : "Ready";
    document.getElementById("learnSubtitle").textContent =
      `Analyzed ${attr.total_analyzed || 0} trades (${attr.overall_win_rate || 0}% win rate) · ${lastRun}`;

    const isRunning = Boolean(data.running);
    const pct = Math.max(0, Math.min(100, Math.round(Number(data.progress_pct || 0))));
    const wrap = document.getElementById("learnProgressWrap");
    const msgEl = document.getElementById("learnProgressMsg");
    const pctEl = document.getElementById("learnProgressPct");
    const barEl = document.getElementById("learnProgressBar");
    const runBtn = document.getElementById("runLearnBtn");
    if (wrap) wrap.style.display = isRunning ? "block" : "none";
    if (msgEl) msgEl.textContent = data.progress_message || "Optimizing strategies in background (safe to close app)...";
    if (pctEl) pctEl.textContent = `${pct}%`;
    if (barEl) barEl.style.width = `${pct}%`;
    if (runBtn) {
      runBtn.disabled = isRunning;
      runBtn.textContent = isRunning ? `Running (${pct}%)...` : "Run Learning Cycle";
    }
    scheduleLearningPoll(isRunning);

    const lbEl = document.getElementById("marketLeaderboardList");
    if (lbEl) {
      const lb = data.market_leaderboard || [];
      lbEl.innerHTML = lb.length
        ? lb.map((m, idx) => {
          const pnl = Number(m.net_pnl_usd || 0);
          const pnlCls = m.total === 0 ? "muted" : (pnl >= 0 ? "mt5-pos" : "mt5-neg");
          const tierCls = m.tier === "REAL A-LIST" ? "long" : (m.tier === "PAUSED" ? "short" : "status");
          const recTxt = m.total > 0
            ? `${m.wins}W / ${m.losses}L (${Number(m.win_rate_pct || 0).toFixed(0)}%)`
            : "Scanning (0 trades yet)";
          const pnlTxt = m.total > 0 ? `${pnl >= 0 ? "+" : "-"}$${Math.abs(pnl).toFixed(2)}` : "—";
          return `
            <div class="risk-row" style="align-items:center;gap:8px;">
              <div style="display:flex;flex-direction:column;gap:2px;">
                <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                  <strong>#${idx + 1} ${m.name}</strong>
                  <span class="badge ${tierCls}" style="font-size:10px;padding:1px 6px;">${m.tier}</span>
                </div>
                <span class="muted" style="font-size:11px;">${recTxt}</span>
              </div>
              <strong class="${pnlCls}">${pnlTxt}</strong>
            </div>`;
        }).join("")
        : `<div class="mt5-empty-row">No live trades recorded yet.</div>`;
    }

    const dna = data.dna_tweaks || {};
    const dnaRec = Number(dna.total_recorded || 0);
    const dnaDiag = Number(dna.total_closed_diagnosed || 0);
    const dnaBadge = document.getElementById("dnaStatusBadge");
    if (dnaBadge) dnaBadge.textContent = `${dnaRec} RECORDED · ${dnaDiag} DIAGNOSED`;
    const dnaListEl = document.getElementById("dnaSummaryList");
    if (dnaListEl) {
      const twKeys = Object.keys(dna.symbol_tweaks || {});
      const recentDna = dna.recent_dna_trades || [];
      latestDnaTrades = recentDna;
      let dnaHtml = `<div class="risk-row"><span>Flight Recorder Status</span><strong>${dnaRec} live trades captured · ${dnaDiag} closed post-mortems</strong></div>`;
      if (twKeys.length) {
        twKeys.forEach(sym => {
          const r = (dna.symbol_tweaks[sym].reasons || []).join(" ");
          dnaHtml += `<div class="risk-row" style="flex-direction:column;align-items:flex-start;gap:3px;"><strong class="mt5-pos">${friendlySymbol(sym)} Auto-Tweaked</strong><span class="muted" style="font-size:12px;">${r}</span></div>`;
        });
      } else {
        dnaHtml += `<div class="risk-row"><span class="muted">Auto-Tweaks unlock automatically per market after ${dna.min_trades_for_tweak || 8} closed live trades with DNA (currently ${dnaDiag}).</span></div>`;
      }
      recentDna.slice(0, 6).forEach(t => {
        const stTxt = t.closed ? `${t.won ? "WIN" : "LOSS"} $${Number(t.pnl_usd || 0).toFixed(2)}` : `LIVE · Peak +$${Number(t.mfe_usd || 0).toFixed(2)}`;
        const tags = (t.diagnosis_tags || []).join(", ") || (t.profit_locked ? "PROFIT LOCK ARMED" : "TRACKING LIVE");
        const clickAttr = t.closed ? `class="risk-row clickable" onclick="window.openTradeDiagnosis('${String(t.contract_id || "")}')"` : `class="risk-row"`;
        const hintHtml = t.closed ? `<span class="diag-tap-hint">Tap for plain-English diagnosis &rsaquo;</span>` : "";
        dnaHtml += `<div ${clickAttr} style="flex-direction:column;align-items:flex-start;gap:2px;">
          <div style="display:flex;justify-content:space-between;width:100%;">
            <strong>${friendlySymbol(t.symbol)} · ${t.direction === "LONG" ? "BUY" : "SELL"} (${t.strategy})</strong>
            <span class="mono ${t.closed ? (t.won ? "mt5-pos" : "mt5-neg") : "muted"}">${stTxt}</span>
          </div>
          <span class="muted mono" style="font-size:11px;">4H: ${t.h4_bias} · 1H: ${t.h1_bias}${t.adx != null ? ` · ADX ${t.adx}` : ""}${t.rsi != null ? ` · RSI ${t.rsi}` : ""} · ${tags}</span>
          ${hintHtml}
        </div>`;
      });
      dnaListEl.innerHTML = dnaHtml;
    }

    const pb = data.playbook || {};
    const coreRules = pb.core_rules || [];
    document.getElementById("coreRulesList").innerHTML = coreRules.length
      ? coreRules.map(r => `<div class="risk-row" style="line-height:1.45;">${r}</div>`).join("")
      : `<div class="mt5-empty-row">No rules loaded yet.</div>`;

    const lessons = pb.lessons_learned || [];
    document.getElementById("lessonsLearnedList").innerHTML = lessons.length
      ? lessons.map(l => `<div class="risk-row" style="line-height:1.45;">${l}</div>`).join("")
      : `<div class="mt5-empty-row">No lessons recorded yet.</div>`;

    const working = attr.whats_working || [];
    document.getElementById("workingList").innerHTML = working.length
      ? working.map(w => `
          <div class="risk-row" style="flex-direction:column;align-items:flex-start;gap:3px;">
            <strong class="mt5-pos">${w.pattern}</strong>
            <span class="muted" style="font-size:12px;">${w.summary}</span>
          </div>`).join("")
      : `<div class="mt5-empty-row">Run a learning cycle or complete more trades to surface winning patterns.</div>`;

    const failing = attr.whats_failing || [];
    document.getElementById("failingList").innerHTML = failing.length
      ? failing.map(f => `
          <div class="risk-row" style="flex-direction:column;align-items:flex-start;gap:3px;">
            <strong class="mt5-neg">${f.pattern}</strong>
            <span class="muted" style="font-size:12px;">${f.summary}</span>
          </div>`).join("")
      : `<div class="mt5-empty-row">No major losing patterns detected yet.</div>`;

    const marketRules = pb.market_rules || [];
    document.getElementById("learnedProfilesList").innerHTML = marketRules.length
      ? marketRules.map(m => `
          <div class="risk-row" style="flex-direction:column;align-items:flex-start;gap:4px;">
            <div>
              <strong>${m.symbol}</strong>
              <span class="badge ${m.status === "ACTIVE" ? "long" : "short"}" style="margin-left:6px;">${m.status}</span>
            </div>
            <span style="font-size:12px;line-height:1.45;">${m.plain_rule}</span>
          </div>`).join("")
      : `<div class="mt5-empty-row">Tap "Run Learning Cycle" to verify live market rules.</div>`;

    const hist = data.history || [];
    document.getElementById("learnHistoryList").innerHTML = hist.length
      ? hist.map(h => `
          <div class="risk-row" style="flex-direction:column;align-items:flex-start;gap:3px;">
            <div><span class="badge ${h.action === "PROMOTED" ? "long" : "short"}">${h.action}</span> <span class="muted mono" style="font-size:11px;margin-left:6px;">${h.utc}</span></div>
            <span style="font-size:12px;">${h.message}</span>
          </div>`).join("")
      : `<div class="mt5-empty-row">No autonomous adjustments logged yet.</div>`;
  } catch (e) {
    document.getElementById("workingList").innerHTML = `<div class="mt5-empty-row">Error loading report: ${escapeHtml(e.message)}</div>`;
  }
}

async function loadReports(selectRunId = null) {
  const data = await api("/api/reports");
  allReports = data.reports || [];
  const sel = document.getElementById("reportSelect");
  if (sel) {
    sel.innerHTML = allReports
      .map(r => {
        const m = r.metrics || {};
        const pf = Number(m.profit_factor || 0);
        const pfTxt = Number.isFinite(pf) ? pf.toFixed(2) : "∞";
        return `<option value="${r.run_id}">${friendlySymbol(m.symbol || r.run_id)} · ${m.total_trades || 0} deals · PF ${pfTxt}</option>`;
      })
      .join("");
    if (selectRunId) sel.value = selectRunId;
  }
  await renderSelectedReport();
}

window.copyInviteLink = async function(link, btnEl) {
  try {
    await navigator.clipboard.writeText(link);
    if (btnEl) {
      btnEl.textContent = "Copied!";
      setTimeout(() => { btnEl.textContent = "Copy Link"; }, 1800);
    }
  } catch {
    prompt("Copy and send this invite link to your friend:", link);
  }
};

window.toggleMember = async function(memberId) {
  try {
    await api(`/api/vault/members/${encodeURIComponent(memberId)}/toggle`, { method: "POST" });
    renderState(await api("/api/state"));
  } catch (err) {
    alert("Could not update member: " + err.message);
  }
};

async function init() {
  // Primary 5-tab & Drawer Navigation
  document.querySelectorAll(".nav-item, .mob-tab").forEach(btn => {
    btn.addEventListener("click", () => setView(btn.dataset.view));
  });
  document.getElementById("drawerOpenBtn").addEventListener("click", openDrawer);
  document.getElementById("drawerBackdrop").addEventListener("click", closeDrawer);
  document.getElementById("jumpToTradeBtn").addEventListener("click", () => setView("trade"));

  // History sub-tabs
  document.querySelectorAll("#historyTabs .mt5-subtab").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#historyTabs .mt5-subtab").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      document.querySelectorAll("#view-history .sub-pane").forEach(p => p.classList.remove("active"));
      document.getElementById(`hpane-${btn.dataset.htab}`).classList.add("active");
    });
  });

  function setWorkspaceMode(mode, opts = {}) {
    const next = mode === "scalp" ? "scalp" : "day";
    const changed = next !== activeWorkspace;
    // Save current workspace's chart symbol/timeframe before switching
    if (changed) {
      workspaceChartState[activeWorkspace] = { symbol: currentSymbol, tf: currentTf };
    }
    activeWorkspace = next;
    histSubFilter = "all";
    document.documentElement.setAttribute("data-workspace", activeWorkspace);
    if (opts.persist !== false) _lsSet("tta_workspace_mode", activeWorkspace);

    document.querySelectorAll("#workspaceModeSwitch .ws-mode-btn").forEach(btn => {
      const act = btn.dataset.ws === activeWorkspace;
      btn.classList.toggle("active", act);
      btn.setAttribute("aria-selected", act ? "true" : "false");
    });

    // Isolate Bot view directly to Day Lab vs Scalp Lab (browser-tab behavior)
    const dayPane = document.getElementById("bpane-learning");
    const scalpPane = document.getElementById("bpane-scalp");
    if (dayPane && scalpPane) {
      dayPane.classList.toggle("active", activeWorkspace === "day");
      scalpPane.classList.toggle("active", activeWorkspace === "scalp");
    }

    updateOwnerViewButtons();
    renderQuotesList();
    renderClosedHistoryList();
    if (!opts.silent) {
      loadDerivTrades(false);
      if (activeWorkspace === "scalp") refreshScalpLab();
    }

    // Restore per-workspace chart symbol & timeframe cleanly
    if (changed) {
      const saved = workspaceChartState[activeWorkspace] || {};
      const targetSym = saved.symbol && (activeWorkspace !== "scalp" || SCALP_WORKSPACE_SYMBOLS.has(saved.symbol))
        ? saved.symbol
        : (activeWorkspace === "scalp" ? "R_50" : currentSymbol);
      const targetTf = saved.tf || (activeWorkspace === "scalp" ? "M5" : currentTf);
      if (targetSym && targetSym !== currentSymbol) {
        currentSymbol = targetSym;
        const sel = document.getElementById("chartSymbolSelect");
        if (sel) sel.value = targetSym;
      }
      if (targetTf && targetTf !== currentTf) {
        currentTf = targetTf;
        document.querySelectorAll("#chartTfBar .tf-btn").forEach(b => {
          b.classList.toggle("active", b.dataset.tf === targetTf);
        });
      }
      if (typeof connectLiveChart === "function") connectLiveChart(currentSymbol, currentTf);
    }
  }
  window.setWorkspaceMode = setWorkspaceMode;

  document.querySelectorAll("#workspaceModeSwitch .ws-mode-btn").forEach(btn => {
    btn.addEventListener("click", () => setWorkspaceMode(btn.dataset.ws || "day"));
  });
  setWorkspaceMode(activeWorkspace, { persist: false, silent: true });

  async function refreshScalpLab() {
    if (currentUser && currentUser.role !== "owner") return;
    try {
      const data = await api("/api/scalp/status");
      latestScalpStatus = data;
      const on = Boolean(data.enabled);
      const badge = document.getElementById("scalpModeBadge");
      const btn = document.getElementById("btnToggleScalpMode");
      const invBtn = document.getElementById("btnToggleScalpInvCut");
      const applyToggleColor = (el, isOn, baseCls = "pill sm") => {
        if (!el) return;
        el.className = `${baseCls} ${isOn ? "toggle-state-on" : "toggle-state-off"}`;
        el.style.background = "";
        el.style.color = "";
        el.style.fontWeight = "";
      };
      if (badge) {
        badge.textContent = on ? "ON (DEMO)" : "OFF";
        badge.className = `badge ${on ? "long" : "short"}`;
      }
      if (btn) {
        btn.textContent = on ? "Scalping: ON" : "Scalping: OFF";
        applyToggleColor(btn, on, "pill sm");
      }
      if (invBtn) {
        const invOn = Boolean(data.enable_invalidation_cut);
        invBtn.textContent = invOn ? "M5 Cut: ON" : "M5 Cut: OFF";
        applyToggleColor(invBtn, invOn, "pill sm");
      }
      const fxOn = data.fx_scalping_enabled !== false;
      const fxBtn = document.getElementById("btnToggleFxScalp");
      if (fxBtn) {
        fxBtn.textContent = fxOn ? "FX Tech: ON" : "FX Tech: OFF";
        applyToggleColor(fxBtn, fxOn, "pill sm");
      }
      const newsOn = Boolean(data.news_scalping_enabled);
      const newsBadge = document.getElementById("newsScalpBadge");
      const newsBtn = document.getElementById("btnToggleNewsScalp");
      if (newsBadge) {
        newsBadge.textContent = newsOn ? "ON (DEMO)" : "OFF";
        newsBadge.className = `badge ${newsOn ? "long" : "short"}`;
      }
      if (newsBtn) {
        newsBtn.textContent = newsOn ? "FX News: ON" : "FX News: OFF";
        applyToggleColor(newsBtn, newsOn, "pill sm");
      }
      const realPilotOn = Boolean(data.scalp_real_enabled);
      const realEarlyOn = data.scalp_real_early_trail !== false;
      const realStake = Number(data.scalp_real_stake_usd || 1.0);
      const realCb = data.scalp_real_circuit_breaker || {};
      const realSyms = (data.scalp_real_symbols || ["R_50", "1HZ50V"]).join(", ");
      const rpBadge = document.getElementById("scalpRealPilotBadge");
      const rpBtn = document.getElementById("btnToggleScalpRealPilot");
      const rpEarlyBtn = document.getElementById("btnToggleScalpRealEarlyTrail");
      const rpSub = document.getElementById("scalpRealPilotSub");
      if (rpBadge) {
        const paused = Number(realCb.global_pause_remaining_sec || 0) > 0;
        rpBadge.textContent = realPilotOn ? (paused ? "PAUSED (2L)" : `LIVE REAL ($${realStake.toFixed(2)})`) : "OFF";
        rpBadge.className = `badge ${realPilotOn ? (paused ? "short" : "long") : "short"}`;
      }
      if (rpBtn) {
        rpBtn.textContent = realPilotOn ? `Real Pilot: LIVE ($${realStake.toFixed(2)})` : `Real Pilot: OFF ($${realStake.toFixed(2)})`;
        applyToggleColor(rpBtn, realPilotOn, "pill sm");
      }
      const safetyRpBadge = document.getElementById("safetyScalpRealBadge");
      const safetyRpBtn = document.getElementById("btnSafetyToggleScalpReal");
      if (safetyRpBadge) {
        safetyRpBadge.textContent = realPilotOn ? `LIVE ($${realStake.toFixed(2)})` : "OFF";
        safetyRpBadge.className = `badge ${realPilotOn ? "long" : "short"}`;
      }
      if (safetyRpBtn) {
        safetyRpBtn.textContent = realPilotOn ? "LIVE" : "OFF";
        applyToggleColor(safetyRpBtn, realPilotOn, "pill sm");
      }
      if (rpEarlyBtn) {
        rpEarlyBtn.textContent = realEarlyOn ? "Early Trail: ON (+0.50R)" : "Early Trail: OFF (+1.35R)";
        applyToggleColor(rpEarlyBtn, realEarlyOn, "pill sm");
      }
      if (rpSub) {
        const dailyUsed = Number(realCb.daily_trades_opened || 0);
        const lossStreak = Number(realCb.global_loss_streak || 0);
        const lockMode = realEarlyOn ? "Locks +0.10R@+0.50R, +0.40R@+0.85R" : "Late-Stage Only (+0.90R@+1.35R)";
        rpSub.textContent = `Symbols: ${realSyms} · $${realStake.toFixed(2)} stake · Max 2 open · Today: ${dailyUsed} (no cap) · Streak: ${lossStreak}/2 · ${lockMode}`;
      }
      renderScalpNewsCalendar();

      const scWrap = document.getElementById("scalpScorecardWrap");
      if (scWrap) {
        const s = data.scalp_scorecard || {};
        const d = data.day_scorecard || {};
        const fmtPnl = v => `${Number(v || 0) >= 0 ? "+" : "-"}$${Math.abs(Number(v || 0)).toFixed(2)}`;
        scWrap.innerHTML = `
          <div class="risk-row">
            <span>⚡ Scalp Lab (Demo)</span>
            <strong class="${Number(s.net_pnl_usd || 0) >= 0 ? "mt5-pos" : "mt5-neg"}">${fmtPnl(s.net_pnl_usd)} · ${s.total_trades || 0}T · ${Number(s.win_rate_pct || 0).toFixed(1)}% WR · PF ${Number(s.profit_factor || 0).toFixed(2)}</strong>
          </div>
          <div class="risk-row">
            <span>Day Trading (Isolated)</span>
            <strong class="${Number(d.net_pnl_usd || 0) >= 0 ? "mt5-pos" : "mt5-neg"}">${fmtPnl(d.net_pnl_usd)} · ${d.total_trades || 0}T · ${Number(d.win_rate_pct || 0).toFixed(1)}% WR · PF ${Number(d.profit_factor || 0).toFixed(2)}</strong>
          </div>
          <div class="risk-row">
            <span>Scalp Avg R / Avg Hold / Max DD</span>
            <strong>${Number(s.avg_r || 0) >= 0 ? "+" : ""}${Number(s.avg_r || 0).toFixed(2)}R · ${Number(s.avg_hold_min || 0).toFixed(1)}m · -$${Number(s.max_drawdown_usd || 0).toFixed(2)}</strong>
          </div>`;
      }

      const slbWrap = document.getElementById("scalpLeaderboardList");
      if (slbWrap) {
        const rows = data.scalp_leaderboard || [];
        slbWrap.innerHTML = rows.length
          ? rows.map(r => {
            const net = Number(r.net_pnl_usd || 0);
            const tierCls = (r.tier === "SCALP_A_LIST" || r.tier === "SCALP_STAR")
              ? "long"
              : ((r.tier === "AUTO_PAUSED" || r.tier === "SCALP_COOLDOWN") ? "short" : "status");
            const tierLbl = r.tier === "SCALP_A_LIST"
              ? "🏆 SCALP A-LIST"
              : (r.tier === "AUTO_PAUSED"
                ? "AUTO-PAUSED"
                : (r.tier === "SCALP_COOLDOWN" ? "COOLDOWN" : (r.total > 0 ? "PROVING" : "WAITING")));
            return `
              <div class="risk-row">
                <div>
                  <strong>${escapeHtml(r.name || r.symbol)}</strong>
                  <span class="badge ${tierCls}" style="font-size:9.5px;margin-left:6px;">${tierLbl}</span>
                  <div class="muted" style="font-size:11px;margin-top:2px;">${escapeHtml(r.tier_reason || "")}</div>
                </div>
                <strong class="${net >= 0 ? "mt5-pos" : "mt5-neg"}">${net >= 0 ? "+" : "-"}$${Math.abs(net).toFixed(2)} · ${r.wins}W/${r.losses}L (${Number(r.win_rate_pct || 0).toFixed(0)}%)</strong>
              </div>`;
          }).join("")
          : `<div class="mt5-empty-row">No scalp trades recorded yet</div>`;
      }

      const sbWrap = document.getElementById("scalpStrengthBoard");
      if (sbWrap) {
        const board = data.strength_board || [];
        sbWrap.innerHTML = board.length
          ? board.map(row => {
            const rawReady = Boolean(row.scalp_ready);
            const htfOk = row.htf_gate_ok !== false;
            const fullyReady = rawReady && htfOk;
            const dirTxt = row.direction === "LONG" ? "UP" : (row.direction === "SHORT" ? "DOWN" : "FLAT");
            const h4Val = String(row.h4_bias || "NEUTRAL").toUpperCase();
            const h4Lbl = h4Val === "LONG" ? "4H UP" : (h4Val === "SHORT" ? "4H DOWN" : "4H FLAT");
            const h4Cls = h4Val === "LONG" ? "long" : (h4Val === "SHORT" ? "short" : "status");
            const indTxt = row.indicator_verdict ? ` · Ind: ${row.indicator_verdict}` : "";
            const adxTxt = row.m15_adx != null ? `ADX ${Number(row.m15_adx).toFixed(1)}` : "Warming";
            const statusBadge = fullyReady
              ? `<span class="badge long" style="font-size:10px;margin-left:6px;">SCALP READY</span>`
              : (rawReady
                ? `<span class="badge status" style="font-size:10px;margin-left:6px;">WAIT 4H/IND</span>`
                : `<span class="badge status" style="font-size:10px;margin-left:6px;">${escapeHtml(row.regime || "WAIT")}</span>`);
            const h4Badge = `<span class="badge ${h4Cls}" style="font-size:10px;margin-left:4px;">${h4Lbl}</span>`;
            const gateNote = (rawReady && !htfOk && row.htf_gate_reason)
              ? ` · Blocked: ${row.htf_gate_reason}`
              : "";
            return `
              <div class="risk-row">
                <div>
                  <strong>${escapeHtml(row.name || row.symbol)}</strong>${statusBadge}${h4Badge}
                  <div class="muted" style="font-size:11px;margin-top:2px;">${escapeHtml((row.reason || "") + indTxt + gateNote)}</div>
                </div>
                <strong class="${fullyReady ? "mt5-pos" : ""}">${row.score || 0}/100 · ${dirTxt} · ${adxTxt}</strong>
              </div>`;
          }).join("")
          : `<div class="mt5-empty-row">No scalp instruments configured</div>`;
      }

      const gWrap = document.getElementById("scalpGuardsList");
      if (gWrap) {
        const cb = data.circuit_breaker || {};
        const dailyPnl = Number(cb.daily_realized_pnl_usd || 0);
        const pauseMin = Math.ceil(Number(cb.global_pause_remaining_sec || 0) / 60);
        const capLabel = Number(data.max_total_open || 0) > 0
          ? `${data.open_scalp_count || 0} / ${data.max_total_open} (Max ${data.max_open_per_symbol || 1}/symbol)`
          : `${data.open_scalp_count || 0} open (No total cap · Max ${data.max_open_per_symbol || 1}/symbol)`;
        gWrap.innerHTML = `
          <div class="risk-row"><span>Open Scalps / Cap</span><strong>${capLabel}</strong></div>
          <div class="risk-row"><span>Risk Per Scalp / Broker TP</span><strong>${Number(data.risk_per_trade_pct || 0.5).toFixed(2)}% Demo · 1:${Number(data.tp_r || 2.0).toFixed(1)}R</strong></div>
          <div class="risk-row"><span>Profit-Extraction Ratchet</span><strong>Locks +0.90R after +1.35R peak · Trails -0.25R after +1.65R</strong></div>
          <div class="risk-row"><span>Scalp Daily P&amp;L / Lock</span><strong class="${dailyPnl >= 0 ? "mt5-pos" : "mt5-neg"}">${dailyPnl >= 0 ? "+" : "-"}$${Math.abs(dailyPnl).toFixed(2)} ${cb.daily_locked ? "(LOCKED TODAY)" : "(Active)"}</strong></div>
          <div class="risk-row"><span>Losing-Streak Circuit Breaker</span><strong>${pauseMin > 0 ? `PAUSED (${pauseMin}m left)` : `Loss Streak: ${cb.global_loss_streak || 0} / 3`}</strong></div>`;
      }

      const sl = data.scalp_learning || {};
      const rules = Object.values(sl.symbol_rules || {}).sort((a, b) => {
        if (Boolean(b.ready) !== Boolean(a.ready)) return (b.ready ? 1 : 0) - (a.ready ? 1 : 0);
        return Number(b.sample_size || 0) - Number(a.sample_size || 0);
      });
      const readyRules = rules.filter(r => Boolean(r.ready));
      const lessons = Array.isArray(sl.lessons) ? sl.lessons : [];

      const renderRuleRow = r => {
        const paused = Boolean(r.auto_paused);
        const badge = paused
          ? `<span class="badge short" style="font-size:9.5px;margin-left:6px;">AUTO-PAUSED</span>`
          : (r.ready
            ? `<span class="badge long" style="font-size:9.5px;margin-left:6px;">LEARNED (${r.sample_size} TRADES)</span>`
            : `<span class="badge status" style="font-size:9.5px;margin-left:6px;">${r.sample_size}/${r.min_required}</span>`);
        const unpauseBtn = paused
          ? `<button type="button" class="pill sm" style="margin-left:8px;" onclick="window.unpauseScalpSymbol('${escapeHtml(r.symbol)}')">Unpause</button>`
          : "";
        const adxVal = Number(r.min_adx_strong || 28);
        const scoreVal = Number(r.min_scalp_score || 70);
        const armR = Number(r.ratchet_arm_r || 1.35);
        const lockR = Number(r.ratchet_lock_r || 0.90);
        const net = Number(r.net_pnl_usd || 0);
        const statsLine = r.sample_size > 0
          ? `WR ${Number(r.win_rate_pct || 0).toFixed(1)}% · PF ${Number(r.profit_factor || 0).toFixed(2)} · ${net >= 0 ? "+" : "-"}$${Math.abs(net).toFixed(2)}`
          : "";
        const sub = (r.reasons || []).join(" · ");
        return `
          <div class="risk-row">
            <div>
              <strong>${escapeHtml(friendlySymbol(r.symbol))}</strong>${badge}
              <div class="muted" style="font-size:11px;margin-top:2px;">${escapeHtml(sub)}</div>
              ${statsLine ? `<div class="muted" style="font-size:10.5px;margin-top:2px;">${escapeHtml(statsLine)} · Score ≥ ${scoreVal} · Lock +${lockR.toFixed(2)}R</div>` : ""}
            </div>
            <div style="display:flex;align-items:center;">
              <strong>ADX ≥ ${adxVal.toFixed(0)} · Ratchet +${armR.toFixed(2)}R → +${lockR.toFixed(2)}R</strong>${unpauseBtn}
            </div>
          </div>`;
      };

      const ovRulesWrap = document.getElementById("scalpOverviewRules");
      if (ovRulesWrap) {
        if (!readyRules.length) {
          const topProg = rules.slice(0, 3).map(r => `${friendlySymbol(r.symbol)} (${r.sample_size}/${r.min_required})`).join(" · ");
          ovRulesWrap.innerHTML = `<div class="mt5-empty-row">No instrument has reached ${sl.min_trades_per_symbol || 10} closed scalps yet.${topProg ? ` Closest: ${escapeHtml(topProg)}` : ""}</div>`;
        } else {
          const lessonBanner = lessons.length
            ? `<div class="risk-row"><div><strong>Active Rule Adjustments</strong><div class="muted" style="font-size:11px;margin-top:2px;">${escapeHtml(lessons.join(" · "))}</div></div><span class="badge cyan">TUNED</span></div>`
            : `<div class="risk-row"><div><strong>All ${readyRules.length} Mature Market(s) Healthy</strong><div class="muted" style="font-size:11px;margin-top:2px;">No penalties or pauses triggered — bot is keeping default ADX ≥ 28, Score ≥ 70, Ratchet +1.35R → +0.90R.</div></div><span class="badge long">HEALTHY</span></div>`;
          ovRulesWrap.innerHTML = lessonBanner + readyRules.map(renderRuleRow).join("");
        }
      }

      const slWrap = document.getElementById("scalpLearnerList");
      if (slWrap) {
        if (!rules.length) {
          slWrap.innerHTML = `<div class="mt5-empty-row">Collecting Demo scalp trades — auto-pause, ADX/Score gate tuning &amp; MFE ratchet tuning activate per market at ${sl.min_trades_per_symbol || 10}+ closed scalps.</div>`;
        } else {
          const lessonBanner = lessons.length
            ? `<div class="risk-row"><div><strong>Learned Adjustments (${lessons.length})</strong><div class="muted" style="font-size:11px;margin-top:2px;">${escapeHtml(lessons.join(" · "))}</div></div><span class="badge cyan">ACTIVE</span></div>`
            : "";
          slWrap.innerHTML = lessonBanner + rules.map(renderRuleRow).join("");
        }
      }
    } catch (e) {
      const slbWrap = document.getElementById("scalpLeaderboardList");
      if (slbWrap) {
        const rows = data.scalp_leaderboard || [];
        slbWrap.innerHTML = rows.length
          ? rows.map(r => {
            const net = Number(r.net_pnl_usd || 0);
            const tierCls = (r.tier === "SCALP_A_LIST" || r.tier === "SCALP_STAR")
              ? "long"
              : ((r.tier === "AUTO_PAUSED" || r.tier === "SCALP_COOLDOWN") ? "short" : "status");
            const tierLbl = r.tier === "SCALP_A_LIST"
              ? "🏆 SCALP A-LIST"
              : (r.tier === "AUTO_PAUSED"
                ? "AUTO-PAUSED"
                : (r.tier === "SCALP_COOLDOWN" ? "COOLDOWN" : (r.total > 0 ? "PROVING" : "WAITING")));
            return `
              <div class="risk-row">
                <div>
                  <strong>${escapeHtml(r.name || r.symbol)}</strong>
                  <span class="badge ${tierCls}" style="font-size:9.5px;margin-left:6px;">${tierLbl}</span>
                  <div class="muted" style="font-size:11px;margin-top:2px;">${escapeHtml(r.tier_reason || "")}</div>
                </div>
                <strong class="${net >= 0 ? "mt5-pos" : "mt5-neg"}">${net >= 0 ? "+" : "-"}$${Math.abs(net).toFixed(2)} · ${r.wins}W/${r.losses}L (${Number(r.win_rate_pct || 0).toFixed(0)}%)</strong>
              </div>`;
          }).join("")
          : `<div class="mt5-empty-row">No scalp trades recorded yet</div>`;
      }

      const sbWrap = document.getElementById("scalpStrengthBoard");
      if (sbWrap) sbWrap.innerHTML = `<div class="mt5-empty-row">Scalp Lab status unavailable: ${escapeHtml(e.message)}</div>`;
    }
  }
  window.refreshScalpLab = refreshScalpLab;

  const toggleFxScalpBtn = document.getElementById("btnToggleFxScalp");
  if (toggleFxScalpBtn) {
    toggleFxScalpBtn.addEventListener("click", async () => {
      const curEn = Boolean(latestScalpStatus && latestScalpStatus.enabled);
      const nextFx = !(latestScalpStatus ? latestScalpStatus.fx_scalping_enabled !== false : true);
      toggleFxScalpBtn.disabled = true;
      try {
        await api("/api/scalp/toggle", {
          method: "POST",
          body: JSON.stringify({ enabled: curEn, fx_scalping_enabled: nextFx }),
        });
        await refreshScalpLab();
        renderQuotesList();
      } catch (e) {
        alert(`Could not toggle Always-On FX Scalp: ${e.message}`);
      } finally {
        toggleFxScalpBtn.disabled = false;
      }
    });
  }

  const safetyScalpRealBtn = document.getElementById("btnSafetyToggleScalpReal");
  if (safetyScalpRealBtn) {
    safetyScalpRealBtn.addEventListener("click", () => {
      const rp = document.getElementById("btnToggleScalpRealPilot");
      if (rp) rp.click();
    });
  }

  const toggleScalpBtn = document.getElementById("btnToggleScalpMode");
  if (toggleScalpBtn) {
    toggleScalpBtn.addEventListener("click", async () => {
      const next = !(latestScalpStatus && latestScalpStatus.enabled);
      toggleScalpBtn.disabled = true;
      try {
        await api("/api/scalp/toggle", {
          method: "POST",
          body: JSON.stringify({ enabled: next }),
        });
        await refreshScalpLab();
      } catch (e) {
        alert(`Could not toggle Scalp Lab: ${e.message}`);
      } finally {
        toggleScalpBtn.disabled = false;
      }
    });
  }

  const toggleInvBtn = document.getElementById("btnToggleScalpInvCut");
  if (toggleInvBtn) {
    toggleInvBtn.addEventListener("click", async () => {
      const curEn = Boolean(latestScalpStatus && latestScalpStatus.enabled);
      const nextInv = !(latestScalpStatus && latestScalpStatus.enable_invalidation_cut);
      toggleInvBtn.disabled = true;
      try {
        await api("/api/scalp/toggle", {
          method: "POST",
          body: JSON.stringify({ enabled: curEn, enable_invalidation_cut: nextInv }),
        });
        await refreshScalpLab();
      } catch (e) {
        alert(`Could not update M5 Invalidation Cut: ${e.message}`);
      } finally {
        toggleInvBtn.disabled = false;
      }
    });
  }

  function renderScalpNewsCalendar() {
    const newsCal = document.getElementById("scalpNewsCalendar");
    if (!newsCal) return;
    const allEvents = (latestScalpStatus && latestScalpStatus.upcoming_news) || [];
    const events = allEvents.filter(ev => {
      if (newsImpactFilter === "all") return true;
      return String(ev.impact || "High").toLowerCase() === newsImpactFilter;
    });
    newsCal.innerHTML = events.length
      ? events.map(ev => {
        const imp = String(ev.impact || "High");
        const impLow = imp.toLowerCase();
        const impBadgeCls = impLow === "high" ? "short" : (impLow === "medium" ? "cyan" : "status");
        const winActive = Boolean(ev.post_news_window);
        const el = Number(ev.elapsed_min || 0);
        const statusTxt = winActive
          ? `POST-NEWS (+${Math.round(el)}m)`
          : (el > 0 ? `+${Math.round(el)}m ago` : (Math.abs(el) >= 120 && ev.epoch ? fmtEpochWat(ev.epoch) : `In ${Math.abs(Math.round(el))}m`));
        const parts = [];
        if (ev.forecast) parts.push(`Fcst ${ev.forecast}`);
        if (ev.actual) parts.push(`Act ${ev.actual}`);
        if (ev.previous) parts.push(`Prev ${ev.previous}`);
        const meta = parts.length ? parts.join(" · ") : "Scheduled economic release";
        return `
          <div class="risk-row">
            <div>
              <strong>${escapeHtml(ev.currency)} · ${escapeHtml(ev.title)}</strong>
              <span class="badge ${impBadgeCls}" style="font-size:9.5px;padding:1px 5px;margin-left:5px;">${escapeHtml(imp.toUpperCase())}</span>
              <div class="muted" style="font-size:11px;margin-top:2px;">${escapeHtml(meta)}${ev.epoch ? ` · ${fmtEpochWat(ev.epoch)}` : ""}</div>
            </div>
            <strong class="${winActive ? "mt5-pos" : ""}">${statusTxt}</strong>
          </div>`;
      }).join("")
      : `<div class="mt5-empty-row">No ${newsImpactFilter === "all" ? "" : newsImpactFilter + "-impact "}economic events in this week's window.</div>`;
  }

  document.querySelectorAll("#newsImpactFilterBar [data-nimp]").forEach(btn => {
    btn.addEventListener("click", () => {
      newsImpactFilter = btn.dataset.nimp || "all";
      document.querySelectorAll("#newsImpactFilterBar [data-nimp]").forEach(b => {
        const active = b === btn;
        b.classList.toggle("active", active);
        b.style.fontWeight = active ? "700" : "";
      });
      renderScalpNewsCalendar();
    });
  });

  window.unpauseScalpSymbol = async function(sym) {
    try {
      await api("/api/scalp/learning/unpause", {
        method: "POST",
        body: JSON.stringify({ symbol: sym }),
      });
      await refreshScalpLab();
    } catch (e) {
      alert(`Could not unpause ${sym}: ${e.message}`);
    }
  };

  const toggleNewsBtn = document.getElementById("btnToggleNewsScalp");
  if (toggleNewsBtn) {
    toggleNewsBtn.addEventListener("click", async () => {
      const curEn = Boolean(latestScalpStatus && latestScalpStatus.enabled);
      const nextNews = !(latestScalpStatus && latestScalpStatus.news_scalping_enabled);
      toggleNewsBtn.disabled = true;
      try {
        await api("/api/scalp/toggle", {
          method: "POST",
          body: JSON.stringify({ enabled: curEn, news_scalping_enabled: nextNews }),
        });
        await refreshScalpLab();
      } catch (e) {
        alert(`Could not toggle FX News Scalp: ${e.message}`);
      } finally {
        toggleNewsBtn.disabled = false;
      }
    });
  }

  const toggleRealPilotBtn = document.getElementById("btnToggleScalpRealPilot");
  if (toggleRealPilotBtn) {
    toggleRealPilotBtn.addEventListener("click", async () => {
      const curEn = Boolean(latestScalpStatus && latestScalpStatus.enabled);
      const nextReal = !(latestScalpStatus && latestScalpStatus.scalp_real_enabled);
      if (nextReal) {
        const ok = confirm(
          "Enable Real-Money Scalp Pilot?\n\n" +
          "• Symbols: Volatility 50 (R_50) & Volatility 50 (1s) (1HZ50V)\n" +
          "• Fixed Stake: $1.00 REAL per trade (1:2.0R target)\n" +
          "• Safety Caps: Max 2 open (1/symbol), no daily cap, 30m cooldown, 2-loss 24h auto-pause\n" +
          "• Early Trail: Locks +0.10R at +0.50R & +0.40R at +0.85R (toggleable anytime)\n" +
          "• Day Trading remains 100% isolated & unaffected."
        );
        if (!ok) return;
      }
      toggleRealPilotBtn.disabled = true;
      try {
        await api("/api/scalp/toggle", {
          method: "POST",
          body: JSON.stringify({ enabled: nextReal ? true : curEn, scalp_real_enabled: nextReal }),
        });
        await refreshScalpLab();
      } catch (e) {
        alert(`Could not toggle Real Scalp Pilot: ${e.message}`);
      } finally {
        toggleRealPilotBtn.disabled = false;
      }
    });
  }

  const toggleRealEarlyBtn = document.getElementById("btnToggleScalpRealEarlyTrail");
  if (toggleRealEarlyBtn) {
    toggleRealEarlyBtn.addEventListener("click", async () => {
      const curEn = Boolean(latestScalpStatus && latestScalpStatus.enabled);
      const nextEarly = !(latestScalpStatus && latestScalpStatus.scalp_real_early_trail !== false);
      toggleRealEarlyBtn.disabled = true;
      try {
        await api("/api/scalp/toggle", {
          method: "POST",
          body: JSON.stringify({ enabled: curEn, scalp_real_early_trail: nextEarly }),
        });
        await refreshScalpLab();
      } catch (e) {
        alert(`Could not toggle Early Trail: ${e.message}`);
      } finally {
        toggleRealEarlyBtn.disabled = false;
      }
    });
  }

  // Bot & Lab sub-tabs
  document.querySelectorAll("#botSubTabs .mt5-subtab").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#botSubTabs .mt5-subtab").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      document.querySelectorAll("#view-bot .sub-pane").forEach(p => p.classList.remove("active"));
      document.getElementById(`bpane-${btn.dataset.btab}`).classList.add("active");
      if (btn.dataset.btab === "simulator" && allReports.length) renderSelectedReport();
      if (btn.dataset.btab === "scalp") refreshScalpLab();
    });
  });

  // Decluttered Scalp Lab 4-tab switcher (Overview | Markets | Learner | FX News)
  document.querySelectorAll("#scalpSubTabs .mt5-subtab").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#scalpSubTabs .mt5-subtab").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      const target = btn.dataset.stab;
      document.querySelectorAll("#bpane-scalp .scalp-sec").forEach(p => {
        p.style.display = p.dataset.ssecPane === target ? "" : "none";
      });
      if (!latestScalpStatus) refreshScalpLab();
    });
  });

  // Manage Accounts & Safety 3-tab sub-navigation (Risk & Safety | Connections | App & Friends)
  const setSafetySubTab = tabName => {
    document.querySelectorAll("#safetySubTabs .mt5-subtab").forEach(b => {
      b.classList.toggle("active", b.dataset.stab === tabName);
    });
    document.querySelectorAll("#view-safety .sub-pane").forEach(p => {
      p.classList.toggle("active", p.id === `spane-${tabName}`);
    });
  };
  document.querySelectorAll("#safetySubTabs .mt5-subtab").forEach(btn => {
    btn.addEventListener("click", () => setSafetySubTab(btn.dataset.stab));
  });

  // Chart Symbol & Timeframe controls
  document.getElementById("chartSymbolSelect").addEventListener("change", e => {
    selectChartSymbol(e.target.value);
  });
  const tfSel = document.getElementById("chartTfSelect");
  if (tfSel) {
    tfSel.addEventListener("change", () => {
      tfManualOverride = true;
      currentTf = tfSel.value || "M15";
      _lsSet("tta_last_tf", currentTf);
      connectLiveChart(currentSymbol, currentTf);
    });
  }
  const webIndDd = document.getElementById("webIndDropdown");
  const webIndBtn = document.getElementById("webIndBtn");
  const webIndMenu = document.getElementById("webIndMenu");
  const updateWebIndCount = () => {
    if (!webIndBtn || !webIndMenu) return;
    const cnt = webIndMenu.querySelectorAll('input[type="checkbox"]:checked').length;
    webIndBtn.innerHTML = `Indicators (${cnt}) &#9662;`;
  };
  if (webIndBtn && webIndMenu) {
    webIndBtn.addEventListener("click", ev => {
      ev.stopPropagation();
      webIndMenu.classList.toggle("open");
    });
    document.addEventListener("click", ev => {
      if (webIndDd && !webIndDd.contains(ev.target)) webIndMenu.classList.remove("open");
    });
    webIndMenu.querySelectorAll('input[type="checkbox"]').forEach(cb => {
      cb.addEventListener("change", updateWebIndCount);
    });
    updateWebIndCount();
  }

  const refreshAll = () => Promise.all([refreshAccountHeaderFn(true), loadDerivTrades(true)]);
  document.getElementById("refreshTradesBtn")?.addEventListener("click", refreshAll);
  document.getElementById("topRefreshBtn")?.addEventListener("click", refreshAll);

  document.getElementById("closeAllTradesBtn").addEventListener("click", async e => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Closing...";
    try {
      await api("/api/deriv/trades/close-all", { method: "POST" });
      await refreshAll();
    } catch (err) {
      alert("Close All failed: " + err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Close All";
    }
  });

  document.getElementById("reportSelect").addEventListener("change", renderSelectedReport);

  const toggleKill = async () => {
    if (currentUser && currentUser.role === "friend") {
      const res = await api("/api/me/settings", {
        method: "POST",
        body: JSON.stringify({ active: !currentUser.active }),
      });
      currentUser = res.user;
      renderState(await api("/api/state"));
      return;
    }
    const st = await api("/api/state");
    await api("/api/risk/emergency-stop", { method: "POST", body: JSON.stringify({ active: !st.emergency_stop }) });
    renderState(await api("/api/state"));
  };
  const killBtnTop = document.getElementById("killSwitchBtn");
  if (killBtnTop) killBtnTop.addEventListener("click", toggleKill);
  const killBtnSafety = document.getElementById("killSwitchBtn2");
  if (killBtnSafety) killBtnSafety.addEventListener("click", toggleKill);

  document.querySelectorAll(".mode-btn").forEach(b => {
    b.addEventListener("click", async () => {
      const nextMode = b.dataset.mode;
      try {
        const res = await api("/api/me/settings", {
          method: "POST",
          body: JSON.stringify({ execution_mode: nextMode }),
        });
        if (res && res.user) currentUser = res.user;
        document.querySelectorAll(".mode-btn").forEach(x => {
          x.classList.toggle("active", x.dataset.mode === nextMode);
        });
        if (currentUser && currentUser.role === "owner") {
          renderState(await api("/api/state"));
        }
        loadMyPendingSignals();
      } catch (err) {
        alert("Could not switch mode: " + err.message);
      }
    });
  });

  window.actOnMyPendingSignal = async function(signalId, action, btnEl) {
    if (btnEl) { btnEl.disabled = true; btnEl.textContent = action === "APPROVE" ? "Placing..." : "Skipping..."; }
    try {
      const res = await api(`/api/me/pending-signals/${encodeURIComponent(signalId)}/action`, {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      await Promise.all([loadMyPendingSignals(), loadDerivTrades(true), refreshAccountHeaderFn(true)]);
      if (action === "APPROVE" && res && res.status === "EXECUTED") {
        alert("Trade approved and placed on your Deriv account!");
      }
    } catch (err) {
      alert(err.message || "Could not process approval.");
      await loadMyPendingSignals();
    }
  };

  async function loadMyPendingSignals() {
    const wrap = document.getElementById("pendingApprovalsWrap");
    const list = document.getElementById("pendingApprovalsList");
    const cnt = document.getElementById("pendingApprovalsCount");
    if (!wrap || !list) return;
    try {
      const res = await api("/api/me/pending-signals");
      const items = res.pending_signals || [];
      if (cnt) cnt.textContent = String(items.length);
      if (!items.length) {
        wrap.style.display = "none";
        list.innerHTML = "";
        return;
      }
      wrap.style.display = "block";
      list.innerHTML = items.map(s => {
        const isBuy = s.direction === "LONG";
        const mins = Math.floor(s.seconds_remaining / 60);
        const secs = String(s.seconds_remaining % 60).padStart(2, "0");
        const dec = symbolDecimals(s.symbol);
        const entryStr = Number(s.entry).toFixed(dec);
        const liveStr = s.current_price != null ? Number(s.current_price).toFixed(dec) : "—";
        const warnHtml = s.entry_still_valid
          ? ""
          : `<div class="mt5-row-sub" style="color:var(--amber);font-weight:600;margin-top:4px;">${s.invalid_reason || "Optimal entry missed"}</div>`;
        return `
          <div class="mt5-row" style="flex-direction:column;align-items:stretch;gap:8px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
              <div>
                <strong class="mt5-row-sym">${friendlySymbol(s.symbol)}</strong>
                <span class="mt5-row-dir ${isBuy ? "buy" : "sell"}" style="margin-left:6px;">${isBuy ? "BUY (Up)" : "SELL (Down)"}</span>
              </div>
              <span class="badge status mono">Expires ${mins}:${secs}</span>
            </div>
            <div class="mt5-row-sub mono">Planned: ${entryStr} · Live: ${liveStr} · Target: ${s.tp2_r}R · Confidence ${s.score}%</div>
            ${warnHtml}
            <div style="display:flex;gap:8px;">
              <button type="button" class="btn-approve" style="flex:1;padding:7px 10px;" ${s.entry_still_valid ? "" : "disabled"} onclick="window.actOnMyPendingSignal('${s.id}','APPROVE',this)">${s.entry_still_valid ? "Approve &amp; Place Trade" : "Entry Window Missed"}</button>
              <button type="button" class="pill" onclick="window.actOnMyPendingSignal('${s.id}','SKIP',this)">Skip</button>
            </div>
          </div>`;
      }).join("");
    } catch { /* ignore when signed out */ }
  }
  setInterval(loadMyPendingSignals, 8000);

  document.getElementById("btnApprove").addEventListener("click", async () => {
    try {
      await api("/api/signal/action", { method: "POST", body: JSON.stringify({ action: "APPROVE" }) });
      renderState(await api("/api/state"));
      await refreshAll();
    } catch (e) {
      alert("Execution notice: " + e.message);
    }
  });

  document.getElementById("btnVeto").addEventListener("click", async () => {
    await api("/api/signal/action", { method: "POST", body: JSON.stringify({ action: "VETO" }) });
    renderState(await api("/api/state"));
  });

  document.getElementById("runLearnBtn").addEventListener("click", async e => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Starting...";
    try {
      await api("/api/learning/run", { method: "POST" });
      await loadLearningReport();
    } catch (err) {
      alert("Learning cycle error: " + err.message);
      btn.disabled = false;
      btn.textContent = "Run Learning Cycle";
    }
  });

  document.getElementById("genInviteBtn").addEventListener("click", async e => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Generating...";
    try {
      await api("/api/invites/generate", { method: "POST" });
      renderState(await api("/api/state"));
    } catch (err) {
      alert("Could not generate invite code: " + err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "+ Invite Code";
    }
  });

  const riskModeSel = document.getElementById("myRiskMode");
  const riskPctSel = document.getElementById("myRiskSelect");
  const riskUsdIn = document.getElementById("myRiskUsdInput");
  const targetRrSel = document.getElementById("myTargetRrSelect");
  const targetRrCustomIn = document.getElementById("myTargetRrCustom");
  if (riskModeSel) riskModeSel.addEventListener("change", updateAutoShieldPreview);
  if (riskPctSel) riskPctSel.addEventListener("change", updateAutoShieldPreview);
  if (riskUsdIn) riskUsdIn.addEventListener("input", updateAutoShieldPreview);
  if (targetRrSel) targetRrSel.addEventListener("change", updateAutoShieldPreview);
  if (targetRrCustomIn) targetRrCustomIn.addEventListener("input", updateAutoShieldPreview);

  document.getElementById("mySettingsForm").addEventListener("submit", async e => {
    e.preventDefault();
    const btn = document.getElementById("mySettingsBtn");
    const fb = document.getElementById("mySettingsFeedback");
    btn.disabled = true;
    btn.textContent = "Saving...";
    try {
      const rMode = document.getElementById("myRiskMode")?.value || "pct";
      const rPct = Number(document.getElementById("myRiskSelect").value);
      const rUsd = Number(document.getElementById("myRiskUsdInput")?.value || 0);
      const tRr = getSelectedTargetRr();
      const res = await api("/api/me/settings", {
        method: "POST",
        body: JSON.stringify({
          risk_mode: rMode,
          risk_pct: rPct,
          risk_usd: rMode === "fixed_usd" ? rUsd : 0,
          target_rr: tRr,
          telegram_chat_id: document.getElementById("myTelegramId").value,
        }),
      });
      currentUser = res.user;
      if (res.risk_shield) {
        if (latestAccount) latestAccount.risk_shield = res.risk_shield;
        renderShieldBarsAndList(res.risk_shield, latestState && latestState.live_risk);
      }
      updateAutoShieldPreview();
      const sh = res.risk_shield;
      fb.className = "card-sub mt5-pos";
      fb.textContent = sh
        ? `Saved! Risking $${sh.risk_per_trade_usd.toFixed(2)}/trade (${sh.effective_risk_pct.toFixed(1)}%) · 1:${sh.target_rr} Target (+$${sh.default_target_usd.toFixed(2)}) · Daily Cap -$${sh.daily_loss_lock_usd.toFixed(2)}.`
        : `Saved! Your max risk is ${currentUser.risk_pct}% per trade (1:${currentUser.target_rr || 2} target).`;
    } catch (err) {
      fb.className = "card-sub mt5-neg";
      fb.textContent = "Could not save settings: " + extractApiError(err);
    } finally {
      btn.disabled = false;
      btn.textContent = "Save Risk & Goal";
    }
  });

  const saveManualTgBtn = document.getElementById("saveManualTgBtn");
  if (saveManualTgBtn) {
    saveManualTgBtn.addEventListener("click", async () => {
      const fb = document.getElementById("tgFeedback");
      saveManualTgBtn.disabled = true;
      try {
        const res = await api("/api/me/settings", {
          method: "POST",
          body: JSON.stringify({ telegram_chat_id: document.getElementById("myTelegramId")?.value || "" }),
        });
        if (res && res.user) currentUser = res.user;
        syncTelegramUi(currentUser);
        if (fb) {
          fb.className = "card-sub mt5-pos";
          fb.textContent = currentUser && currentUser.telegram_connected ? "Manual Telegram Chat ID saved!" : "Telegram Chat ID cleared.";
        }
      } catch (err) {
        if (fb) {
          fb.className = "card-sub mt5-neg";
          fb.textContent = "Could not save Chat ID: " + extractApiError(err);
        }
      } finally {
        saveManualTgBtn.disabled = false;
      }
    });
  }

  // 1-Tap Telegram Alerts Connect / Test / Disconnect
  const syncTelegramUi = user => {
    const badge = document.getElementById("tgStatusBadge");
    const connBtn = document.getElementById("tgConnectBtn");
    const testBtn = document.getElementById("tgTestBtn");
    const discBtn = document.getElementById("tgDisconnectBtn");
    const connBox = document.getElementById("tgConnectedBox");
    const discNote = document.getElementById("tgDisconnectedNote");
    const manDetails = document.getElementById("tgManualDetails");
    const linked = Boolean(user && (user.telegram_connected || user.telegram_chat_id));
    if (badge) {
      badge.textContent = linked ? "CONNECTED" : "NOT LINKED";
      badge.className = `badge ${linked ? "long" : "status"}`;
    }
    if (connBox) connBox.style.display = linked ? "block" : "none";
    if (discNote) discNote.style.display = linked ? "none" : "block";
    if (connBtn) {
      connBtn.style.display = linked ? "none" : "inline-block";
      connBtn.textContent = "Connect Telegram (1-Tap)";
    }
    if (testBtn) testBtn.style.display = linked ? "inline-block" : "none";
    if (discBtn) discBtn.style.display = linked ? "inline-block" : "none";
    if (manDetails) manDetails.style.display = linked ? "none" : "block";
  };

  const tgConnBtn = document.getElementById("tgConnectBtn");
  const tgTestBtn = document.getElementById("tgTestBtn");
  const tgDiscBtn = document.getElementById("tgDisconnectBtn");
  const tgFb = document.getElementById("tgFeedback");

  if (tgConnBtn) {
    tgConnBtn.addEventListener("click", async () => {
      tgConnBtn.disabled = true;
      tgConnBtn.textContent = "Opening Telegram...";
      if (tgFb) { tgFb.className = "card-sub"; tgFb.textContent = ""; }
      try {
        const res = await api("/api/me/telegram/start-link", { method: "POST" });
        window.open(res.connect_url, "_blank", "noopener");
        if (tgFb) {
          tgFb.className = "card-sub mt5-pos";
          tgFb.textContent = `Telegram opened (@${res.bot_username}). Tap START inside Telegram — this page will update automatically!`;
        }
        // Poll briefly while user taps Start in Telegram
        let checks = 0;
        const pollTg = setInterval(async () => {
          checks += 1;
          try {
            const me = await api("/api/auth/me");
            if (me && me.user && me.user.telegram_connected) {
              clearInterval(pollTg);
              currentUser = me.user;
              syncTelegramUi(currentUser);
              const tgIn = document.getElementById("myTelegramId");
              if (tgIn && currentUser.telegram_chat_id) tgIn.value = currentUser.telegram_chat_id;
              if (tgFb) {
                tgFb.className = "card-sub mt5-pos";
                tgFb.textContent = "Connected! Your Telegram alerts are now active. Tap 'Send Test Alert' to verify.";
              }
            }
          } catch { /* ignore */ }
          if (checks >= 25) clearInterval(pollTg);
        }, 3000);
      } catch (err) {
        if (tgFb) {
          tgFb.className = "card-sub mt5-neg";
          tgFb.textContent = "Could not start Telegram link: " + extractApiError(err);
        }
      } finally {
        tgConnBtn.disabled = false;
        syncTelegramUi(currentUser);
      }
    });
  }

  if (tgTestBtn) {
    tgTestBtn.addEventListener("click", async () => {
      tgTestBtn.disabled = true;
      tgTestBtn.textContent = "Sending...";
      try {
        await api("/api/me/telegram/test", { method: "POST" });
        if (tgFb) {
          tgFb.className = "card-sub mt5-pos";
          tgFb.textContent = "Test alert sent! Check your Telegram messages.";
        }
      } catch (err) {
        if (tgFb) {
          tgFb.className = "card-sub mt5-neg";
          tgFb.textContent = "Test failed: " + extractApiError(err);
        }
      } finally {
        tgTestBtn.disabled = false;
        tgTestBtn.textContent = "Send Test Alert";
      }
    });
  }

  if (tgDiscBtn) {
    tgDiscBtn.addEventListener("click", async () => {
      tgDiscBtn.disabled = true;
      try {
        const res = await api("/api/me/telegram/disconnect", { method: "POST" });
        if (res && res.user) currentUser = res.user;
        const tgIn = document.getElementById("myTelegramId");
        if (tgIn) tgIn.value = "";
        syncTelegramUi(currentUser);
        if (tgFb) {
          tgFb.className = "card-sub";
          tgFb.textContent = "Telegram alerts disconnected.";
        }
      } catch (err) {
        if (tgFb) {
          tgFb.className = "card-sub mt5-neg";
          tgFb.textContent = "Disconnect failed: " + extractApiError(err);
        }
      } finally {
        tgDiscBtn.disabled = false;
      }
    });
  }

  // Toggle re-link Deriv OAuth box when already connected
  const derivToggleRelinkBtn = document.getElementById("derivToggleRelinkBtn");
  if (derivToggleRelinkBtn) {
    derivToggleRelinkBtn.addEventListener("click", () => {
      const box = document.getElementById("derivOAuthBox");
      const man = document.getElementById("derivManualDetails");
      if (!box) return;
      const showing = box.style.display !== "none";
      box.style.display = showing ? "none" : "flex";
      if (man) man.style.display = showing ? "none" : "block";
      derivToggleRelinkBtn.textContent = showing ? "Change / Re-link" : "Hide";
    });
  }

  // 1-Click Official Deriv OAuth Connect
  const oauthBtn = document.getElementById("derivOAuthBtn");
  if (oauthBtn) {
    oauthBtn.addEventListener("click", async () => {
      const fb = document.getElementById("oauthFeedback");
      const mode = document.getElementById("oauthAccountMode")?.value || "demo";
      oauthBtn.disabled = true;
      oauthBtn.textContent = "Opening Deriv Login...";
      if (fb) fb.textContent = "";
      try {
        localStorage.setItem("tta_oauth_pref_mode", mode);
        const res = await api("/api/oauth/deriv/start-link", {
          method: "POST",
          body: JSON.stringify({ account_mode: mode, source: "web" }),
        });
        location.href = res.launch_url;
      } catch (err) {
        if (fb) {
          fb.className = "card-sub mt5-neg";
          fb.textContent = "Could not start Deriv login: " + extractApiError(err);
        }
        oauthBtn.disabled = false;
        oauthBtn.textContent = "Connect With Deriv (1-Click)";
      }
    });
  }

  document.getElementById("joinVaultForm").addEventListener("submit", async e => {
    e.preventDefault();
    const btn = document.getElementById("joinSubmitBtn");
    const fb = document.getElementById("joinFeedback");
    btn.disabled = true;
    btn.textContent = "Verifying with Deriv...";
    fb.textContent = "";
    try {
      const res = await api("/api/me/broker", {
        method: "POST",
        body: JSON.stringify({
          deriv_pat: document.getElementById("joinPat").value,
          deriv_app_id: document.getElementById("joinAppId").value,
          account_mode: document.getElementById("joinMode").value,
        }),
      });
      currentUser = res.user;
      fb.className = "card-sub mt5-pos";
      fb.textContent = `Connected Deriv account ${res.user.deriv_account_id} ($${Number(res.user.deriv_balance || 0).toFixed(2)} ${res.user.deriv_currency})!`;
      document.getElementById("joinVaultForm").reset();
      await refreshAll();
    } catch (err) {
      fb.className = "card-sub mt5-neg";
      fb.textContent = "Connection failed: " + extractApiError(err);
    } finally {
      btn.disabled = false;
      btn.textContent = "Verify & Save Deriv Broker";
    }
  });

  // Live Streaming Backtest Simulator
  document.getElementById("backtestForm").addEventListener("submit", async e => {
    e.preventDefault();
    const btn = document.getElementById("btRunBtn");
    const sym = document.getElementById("btSymbol").value;
    const card = document.getElementById("btLiveCard");
    const titleEl = document.getElementById("btLiveTitle");
    const badgeEl = document.getElementById("btLiveBadge");
    const msgEl = document.getElementById("btLiveMsg");
    const pctEl = document.getElementById("btLivePct");
    const barEl = document.getElementById("btLiveBar");
    const eqEl = document.getElementById("btLiveEquity");
    const pnlEl = document.getElementById("btLivePnl");
    const trEl = document.getElementById("btLiveTrades");
    const wrEl = document.getElementById("btLiveWr");
    const feedEl = document.getElementById("btLiveFeed");

    btn.disabled = true;
    btn.textContent = "Running...";
    card.style.display = "block";
    titleEl.textContent = `Testing ${friendlySymbol(sym)} (6 Months)`;
    badgeEl.className = "live-badge connected";
    badgeEl.innerHTML = `<span class="dot"></span>LIVE REPLAY`;
    msgEl.textContent = `Starting replay for ${friendlySymbol(sym)}...`;
    pctEl.textContent = "0%";
    barEl.style.width = "0%";
    barEl.className = "bar-fill cyan";
    eqEl.textContent = "$1,000.00";
    pnlEl.textContent = "$0.00";
    pnlEl.className = "";
    trEl.textContent = "0";
    wrEl.textContent = "0% (0W/0L)";
    feedEl.innerHTML = `<div class="mt5-empty-row">Starting 6-month market replay...</div>`;

    const liveCurve = [{ epoch: 0, equity: 1000.0 }];
    const feedLines = [];

    try {
      const resp = await fetch("/api/backtest/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          symbol: sym,
          strategy: document.getElementById("btStrategy").value,
          months: 6,
          balance: 1000,
          entry_mode: document.getElementById("btEntryMode").value,
          min_confluence_score: Number(document.getElementById("btMinScore").value),
          tp2_r: Number(document.getElementById("btTp2").value),
          use_h1_ema_filter: document.getElementById("btEma").checked,
          use_session_filter: document.getElementById("btSession").checked,
        }),
      });
      if (!resp.ok || !resp.body) throw new Error(await resp.text());

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finalRunId = null;

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split("\n\n");
        buffer = parts.pop() || "";

        for (const chunk of parts) {
          const line = chunk.trim();
          if (!line.startsWith("data:")) continue;
          const ev = JSON.parse(line.slice(5).trim());

          if (ev.type === "status") {
            msgEl.textContent = ev.message;
            pctEl.textContent = `${Math.round(ev.pct || 0)}%`;
            barEl.style.width = `${Math.min(100, ev.pct || 0)}%`;
          } else if (ev.type === "progress") {
            pctEl.textContent = `${Math.round(ev.pct)}%`;
            barEl.style.width = `${Math.min(100, ev.pct)}%`;
            msgEl.textContent = `${ev.current_date} · ${ev.bars_done.toLocaleString()} / ${ev.total_bars.toLocaleString()} bars`;
            eqEl.textContent = `$${Number(ev.equity).toFixed(2)}`;
            pnlEl.textContent = `${ev.net_pnl >= 0 ? "+" : ""}$${Number(ev.net_pnl).toFixed(2)}`;
            pnlEl.className = ev.net_pnl >= 0 ? "mt5-pos" : "mt5-neg";
            trEl.textContent = String(ev.trades);
            wrEl.textContent = `${Number(ev.win_rate_pct).toFixed(1)}% (${ev.wins}W/${ev.losses}L)`;

            if (ev.equity_point) {
              liveCurve.push(ev.equity_point);
              drawEquityCurve({ initial_balance: 1000, final_equity: ev.equity, equity_curve: liveCurve });
            }
            if (ev.latest_trade) {
              const lt = ev.latest_trade;
              const cls = lt.pnl >= 0 ? "mt5-pos" : "mt5-neg";
              feedLines.unshift(
                `<div class="bt-feed-row">
                  <span><strong>${lt.date}</strong> · #${lt.trade_id} · ${lt.direction === "LONG" ? "buy" : "sell"} · ${plainExitReason(lt.exit_reason)}</span>
                  <strong class="mono ${cls}">${lt.pnl >= 0 ? "+" : ""}$${Number(lt.pnl).toFixed(2)}</strong>
                </div>`
              );
              feedEl.innerHTML = feedLines.slice(0, 12).join("");
            }
          } else if (ev.type === "complete") {
            finalRunId = ev.run_id;
            const m = ev.metrics || {};
            pctEl.textContent = "100%";
            barEl.style.width = "100%";
            barEl.className = `bar-fill ${(m.net_pnl || 0) >= 0 ? "cyan" : "coral"}`;
            badgeEl.innerHTML = `<span class="dot"></span>FINISHED`;
            msgEl.textContent = `Completed · ${(m.net_pnl || 0) >= 0 ? "+" : "-"}$${Math.abs(Number(m.net_pnl || 0)).toFixed(2)} across ${m.total_trades} deals (${Number(m.win_rate_pct).toFixed(1)}% wins)`;
          } else if (ev.type === "error") {
            throw new Error(ev.message || "Simulation failed");
          }
        }
      }
      if (finalRunId) await loadReports(finalRunId);
    } catch (err) {
      badgeEl.className = "live-badge";
      badgeEl.innerHTML = `<span class="dot"></span>STOPPED`;
      msgEl.textContent = "Simulation stopped: " + extractApiError(err);
    } finally {
      btn.disabled = false;
      btn.textContent = "Start Simulation";
    }
  });

  // Theme always follows device Light/Dark settings automatically (matches Android APK)
  applyTheme();
  if (window.matchMedia) {
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
      applyTheme();
    });
  }

  // Auth overlay
  const overlay = document.getElementById("authOverlay");
  const ownerForm = document.getElementById("ownerSetupForm");
  const loginForm = document.getElementById("loginForm");
  const friendForm = document.getElementById("friendRegisterForm");
  const authTabs = document.getElementById("authTabs");
  const tabSignIn = document.getElementById("tabSignIn");
  const tabInvite = document.getElementById("tabInvite");

  const showAuthTab = mode => {
    ownerForm.style.display = mode === "owner" ? "flex" : "none";
    loginForm.style.display = mode === "login" ? "flex" : "none";
    friendForm.style.display = mode === "invite" ? "flex" : "none";
    authTabs.style.display = mode === "owner" ? "none" : "flex";
    tabSignIn.classList.toggle("active", mode === "login");
    tabInvite.classList.toggle("active", mode === "invite");
  };
  tabSignIn.addEventListener("click", () => showAuthTab("login"));
  tabInvite.addEventListener("click", () => showAuthTab("invite"));

  document.querySelectorAll("#regRiskCards .risk-card-opt").forEach(card => {
    card.addEventListener("click", () => {
      document.querySelectorAll("#regRiskCards .risk-card-opt").forEach(c => c.classList.remove("selected"));
      card.classList.add("selected");
      document.getElementById("regRiskVal").value = card.dataset.risk;
    });
  });

  const applyRoleUI = user => {
    currentUser = user;
    if (!user) return;
    const isOwner = user.role === "owner";
    document.getElementById("userNameLabel").textContent = user.name;
    document.getElementById("userRoleLabel").textContent = isOwner
      ? `Owner · ${user.deriv_account_id || user.email}`
      : `Friend · ${user.deriv_account_id || user.email}`;
    const tag = document.getElementById("drawerAccTag");
    if (tag) {
      const isReal = (user.account_mode || "demo").toLowerCase() === "real";
      tag.textContent = isReal ? "REAL" : "DEMO";
      tag.className = `mt5-acc-tag${isReal ? " real" : ""}`;
    }
    document.getElementById("logoutBtn").style.display = "block";

    const ownerCard = document.getElementById("ownerFriendsCard");
    if (ownerCard) ownerCard.style.display = isOwner ? "block" : "none";
    const signalCard = document.getElementById("signalCard");
    if (signalCard) signalCard.style.display = isOwner ? "" : "none";
    const ownerModeCard = document.getElementById("ownerTradingModeCard");
    if (ownerModeCard) ownerModeCard.style.display = isOwner ? "" : "none";
    const kpiPfRow = document.getElementById("kpiPfRow");
    if (kpiPfRow) kpiPfRow.style.display = isOwner ? "" : "none";
    const ownerThemeSec = document.getElementById("ownerThemeSection");
    if (ownerThemeSec) ownerThemeSec.style.display = isOwner ? "" : "none";
    const accTabBtn = document.getElementById("safetyAccountTabBtn");
    if (accTabBtn) accTabBtn.textContent = isOwner ? "App & Friends" : "Account";

    const hasPro = isOwner || Boolean(user.is_pro);
    const customRiskBadge = document.getElementById("customRiskBadge");
    if (customRiskBadge) {
      customRiskBadge.textContent = hasPro ? "CUSTOM" : "PRO";
      customRiskBadge.className = `badge ${hasPro ? "cyan" : "status"}`;
    }
    const mySettingsForm = document.getElementById("mySettingsForm");
    if (mySettingsForm) {
      mySettingsForm.style.display = hasPro ? "" : "none";
    }
    if (typeof window._loadProtectionStyle === "function") {
      window._loadProtectionStyle();
    }
    const mySettingsFb = document.getElementById("mySettingsFeedback");
    if (mySettingsFb && !hasPro) {
      mySettingsFb.textContent = "Free Practice accounts use safe Balanced defaults (0.5% risk · 1:2 target). Upgrade to Pro to customize risk & profit goals.";
    }

    const memberAccCard = document.getElementById("memberAccountCard");
    if (memberAccCard) {
      memberAccCard.style.display = isOwner ? "none" : "block";
      if (!isOwner) {
        const badgeEl = document.getElementById("memberPlanBadge");
        const nameEl = document.getElementById("memberAccountName");
        const descEl = document.getElementById("memberAccountPlanDesc");
        if (nameEl) nameEl.textContent = `${user.name || "Member"} · ${user.email || ""}`;
        if (user.is_pro) {
          const daysLeft = user.pro_days_left;
          if (badgeEl) {
            badgeEl.textContent = daysLeft != null ? `PRO · ${daysLeft}d LEFT` : "PRO · LIFETIME";
            badgeEl.className = "badge long";
          }
          if (descEl) descEl.textContent = "Pro active — 24/7 Deriv Auto-Trading, Telegram Live Alerts & Custom Risk unlocked.";
        } else {
          if (badgeEl) {
            badgeEl.textContent = "FREE PLAN";
            badgeEl.className = "badge status";
          }
          if (descEl) descEl.textContent = "Free $10,000 Practice Wallet active. Upgrade to Pro anytime to connect Deriv & Telegram.";
        }
      }
    }

    document.querySelectorAll('[data-view="bot"]').forEach(el => {
      el.style.display = isOwner ? "" : "none";
    });
    const modeSwitch = document.getElementById("modeSwitch");
    if (modeSwitch) {
      modeSwitch.style.display = "inline-flex";
      const myMode = user.execution_mode || "Demo Autonomous";
      modeSwitch.querySelectorAll(".mode-btn").forEach(x => {
        x.classList.toggle("active", x.dataset.mode === myMode);
      });
    }
    const closeAllBtn = document.getElementById("closeAllTradesBtn");
    if (closeAllBtn) closeAllBtn.style.display = isOwner ? "inline-block" : "none";
    const runLearnBtn = document.getElementById("runLearnBtn");
    if (runLearnBtn) runLearnBtn.style.display = isOwner ? "inline-block" : "none";
    loadMyPendingSignals();

    const riskModeEl = document.getElementById("myRiskMode");
    if (riskModeEl) riskModeEl.value = user.risk_mode || "pct";
    const riskSel = document.getElementById("myRiskSelect");
    if (riskSel) riskSel.value = String(user.risk_pct || 0.5);
    const riskUsdEl = document.getElementById("myRiskUsdInput");
    if (riskUsdEl) riskUsdEl.value = String(user.risk_usd && user.risk_usd > 0 ? user.risk_usd : 2);
    const rrVal = Number(user.target_rr || 2.0);
    const rrSel = document.getElementById("myTargetRrSelect");
    const rrCust = document.getElementById("myTargetRrCustom");
    if (rrSel) {
      const presets = ["1.5", "2.0", "2.5", "3.0", "3.5", "4.0"];
      const fixedStr = rrVal.toFixed(1);
      if (presets.includes(fixedStr)) {
        rrSel.value = fixedStr;
      } else {
        rrSel.value = "custom";
      }
    }
    if (rrCust) rrCust.value = String(rrVal);
    updateAutoShieldPreview();
    const tgInput = document.getElementById("myTelegramId");
    if (tgInput) tgInput.value = user.telegram_chat_id || "";
    syncTelegramUi(user);
    const brokerBadge = document.getElementById("myBrokerBadge");
    const derivLinked = Boolean(user.broker_connected || isOwner);
    if (brokerBadge) {
      brokerBadge.textContent = user.broker_connected ? `CONNECTED (${user.deriv_account_id})` : (isOwner ? "OWNER BROKER" : "CONNECT DERIV");
      brokerBadge.className = `badge ${derivLinked ? "long" : "status"}`;
    }
    const derivConnBox = document.getElementById("derivConnectedBox");
    const derivConnTitle = document.getElementById("derivConnectedTitle");
    const derivConnSub = document.getElementById("derivConnectedSub");
    const derivOAuthBox = document.getElementById("derivOAuthBox");
    const derivManual = document.getElementById("derivManualDetails");
    const derivRelinkBtn = document.getElementById("derivToggleRelinkBtn");
    if (derivConnBox) derivConnBox.style.display = derivLinked ? "block" : "none";
    if (derivConnTitle) {
      derivConnTitle.textContent = user.deriv_account_id
        ? `Deriv Connected (${user.deriv_account_id})`
        : "Deriv Account Connected";
    }
    if (derivConnSub) {
      derivConnSub.textContent = isOwner
        ? "Your Owner Deriv profile (Demo Lab + Real Money) is connected and synced."
        : "Your Deriv broker account is connected and ready for 24/7 automated trading.";
    }
    if (derivOAuthBox) derivOAuthBox.style.display = derivLinked ? "none" : "flex";
    if (derivManual) derivManual.style.display = derivLinked ? "none" : "block";
    if (derivRelinkBtn) derivRelinkBtn.textContent = "Change / Re-link";
  };

  refreshAccountHeaderFn = async (force = false) => {
    const qParts = [];
    if (force) qParts.push("refresh=true");
    if (currentUser && currentUser.role === "owner" && ownerViewMode) {
      qParts.push(`view_mode=${encodeURIComponent(ownerViewMode)}`);
    }
    const qs = qParts.length ? `?${qParts.join("&")}` : "";
    const derivAcc = await api(`/api/me/deriv/account${qs}`).catch(() => ({ connected: false }));
    updateOwnerViewButtons();
    latestAccount = derivAcc;
    if (derivAcc && derivAcc.connected) {
      const balStr = `$${Number(derivAcc.balance).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
      document.getElementById("kpiEquity").textContent = balStr;
      document.getElementById("drawerBalance").textContent = balStr;
      document.getElementById("quotesAccBal").textContent = balStr;
      const retEl = document.getElementById("kpiReturn");
      const isPractice = Boolean(derivAcc.is_practice_wallet);
      retEl.textContent = isPractice
        ? `Built-in Practice · ${derivAcc.account_id || "PRACTICE-10K"}`
        : `Deriv ${(derivAcc.account_type || "Demo").toUpperCase()} · ${derivAcc.account_id}`;
      retEl.className = "mt5-kv-val mt5-pos";
      const pBanner = document.getElementById("practiceWalletBanner");
      if (pBanner) {
        pBanner.style.display = isPractice ? "flex" : "none";
        const pLink = document.getElementById("practiceCreateDerivLink");
        if (pLink && derivAcc.deriv_signup_url) pLink.href = derivAcc.deriv_signup_url;
      }
      const wsPill = document.getElementById("wsStatusPill");
      if (wsPill) wsPill.innerHTML = `<span class="dot"></span><span>${derivAcc.account_id} · ${balStr}</span>`;
      const tag = document.getElementById("drawerAccTag");
      if (tag) {
        const isReal = String(derivAcc.account_type || "").toLowerCase() === "live" || String(derivAcc.account_type || "").toLowerCase() === "real";
        tag.textContent = isReal ? "REAL" : "DEMO";
        tag.className = `mt5-acc-tag${isReal ? " real" : ""}`;
      }
      updateLiveEquityReadout();
      if (derivAcc.risk_shield) {
        renderShieldBarsAndList(derivAcc.risk_shield, latestState && latestState.live_risk);
      }
      updateAutoShieldPreview();
    } else if (currentUser && currentUser.role === "friend") {
      document.getElementById("kpiEquity").textContent = "Not Connected";
      document.getElementById("drawerBalance").textContent = "—";
      document.getElementById("kpiReturn").textContent = "Link Deriv in Manage Accounts";
      if (derivAcc && derivAcc.risk_shield) {
        renderShieldBarsAndList(derivAcc.risk_shield, latestState && latestState.live_risk);
      }
      updateAutoShieldPreview();
    }
  };

  const completeSignIn = async user => {
    overlay.style.display = "none";
    applyRoleUI(user);
    const st = await api("/api/state");
    renderState(st);
    await Promise.all([refreshAccountHeaderFn(true), loadDerivTrades(true)]);
  };

  ownerForm.addEventListener("submit", async e => {
    e.preventDefault();
    const errEl = document.getElementById("ownerSetupErr");
    errEl.textContent = "";
    try {
      const res = await api("/api/auth/setup-owner", {
        method: "POST",
        body: JSON.stringify({
          name: document.getElementById("ownerName").value,
          email: document.getElementById("ownerEmail").value,
          password: document.getElementById("ownerPass").value,
        }),
      });
      await completeSignIn(res.user);
    } catch (err) {
      errEl.textContent = extractApiError(err);
    }
  });

  loginForm.addEventListener("submit", async e => {
    e.preventDefault();
    const errEl = document.getElementById("loginErr");
    errEl.textContent = "";
    try {
      const res = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: document.getElementById("loginEmail").value,
          password: document.getElementById("loginPass").value,
        }),
      });
      await completeSignIn(res.user);
    } catch (err) {
      errEl.textContent = extractApiError(err);
    }
  });

  friendForm.addEventListener("submit", async e => {
    e.preventDefault();
    const errEl = document.getElementById("regErr");
    const btn = document.getElementById("regSubmitBtn");
    errEl.textContent = "";
    btn.disabled = true;
    btn.textContent = "Creating Account...";
    try {
      const res = await api("/api/auth/register-friend", {
        method: "POST",
        body: JSON.stringify({
          invite_code: (document.getElementById("regInviteCode")?.value || "").trim(),
          name: document.getElementById("regName").value,
          email: document.getElementById("regEmail").value,
          password: document.getElementById("regPass").value,
          risk_pct: 0.5,
          account_mode: "demo",
          accepted_disclosure: true,
        }),
      });
      await completeSignIn(res.user);
    } catch (err) {
      errEl.textContent = extractApiError(err);
    } finally {
      btn.disabled = false;
      btn.textContent = "Create Account & Start Practice";
    }
  });

  // Wire Practice Wallet buttons & Owner Registration Mode controls
  const pConnBtn = document.getElementById("practiceConnectDerivBtn");
  if (pConnBtn) pConnBtn.addEventListener("click", () => { setView("safety"); setSafetySubTab("connections"); });
  const pResetBtn = document.getElementById("practiceResetBtn");
  if (pResetBtn) pResetBtn.addEventListener("click", async () => {
    await api("/api/me/practice/reset", { method: "POST" });
    await refreshAccountAndTrades(true);
  });
  const saveRegMode = async (openFlag, urlVal) => {
    const fb = document.getElementById("regModeFeedback");
    try {
      const payload = { open_signup: openFlag };
      if (urlVal !== undefined) payload.deriv_signup_url = urlVal;
      const r = await api("/api/admin/registration-mode", { method: "POST", body: JSON.stringify(payload) });
      if (latestState) { latestState.open_signup = r.open_signup; latestState.deriv_signup_url = r.deriv_signup_url; renderState(latestState); }
      if (fb) fb.textContent = `Saved! Registration is now ${r.open_signup ? "Open Public Signup" : "Invite-Only"}.`;
    } catch (err) {
      if (fb) fb.textContent = extractApiError(err);
    }
  };
  const btnRegInv = document.getElementById("btnRegInviteOnly");
  if (btnRegInv) btnRegInv.addEventListener("click", () => saveRegMode(false));
  const btnRegOpen = document.getElementById("btnRegOpenPublic");
  if (btnRegOpen) btnRegOpen.addEventListener("click", () => saveRegMode(true));
  const btnSaveUrl = document.getElementById("saveDerivSignupUrlBtn");
  if (btnSaveUrl) btnSaveUrl.addEventListener("click", () => {
    const curOpen = Boolean(latestState && latestState.open_signup);
    const val = (document.getElementById("ownerDerivSignupUrl")?.value || "").trim();
    saveRegMode(curOpen, val);
  });

  window.openTradeChart = sym => {
    if (!sym) return;
    selectChartSymbol(sym);
    setView("chart");
  };

  window.setMemberPlan = async (memberId, plan, days) => {
    try {
      const payload = { plan };
      if (days != null) payload.days = days;
      await api(`/api/admin/members/${encodeURIComponent(memberId)}/plan`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      renderState(await api("/api/state"));
    } catch (err) {
      alert("Plan update failed: " + extractApiError(err));
    }
  };
  const saveProOfferBtn = document.getElementById("saveProOfferBtn");
  if (saveProOfferBtn) saveProOfferBtn.addEventListener("click", async () => {
    const fb = document.getElementById("proOfferFeedback");
    try {
      const r = await api("/api/admin/pro-offer", {
        method: "POST",
        body: JSON.stringify({
          price_label: (document.getElementById("ownerProPriceInput")?.value || "").trim(),
          payment_info: (document.getElementById("ownerProInfoInput")?.value || "").trim(),
          payment_url: (document.getElementById("ownerProUrlInput")?.value || "").trim(),
          community_url: (document.getElementById("ownerCommunityUrlInput")?.value || "").trim(),
        }),
      });
      if (latestState) { latestState.pro_offer = r.pro_offer; renderState(latestState); }
      if (fb) fb.textContent = "Saved Pro offer!";
    } catch (err) {
      if (fb) fb.textContent = extractApiError(err);
    }
  });
  const proCopyEmailBtn = document.getElementById("proCopyEmailBtn");
  if (proCopyEmailBtn) proCopyEmailBtn.addEventListener("click", () => {
    if (!currentUser || !currentUser.email) return;
    navigator.clipboard?.writeText(currentUser.email).catch(() => {});
    proCopyEmailBtn.textContent = `Copied: ${currentUser.email}`;
    setTimeout(() => { proCopyEmailBtn.textContent = "Copy My Account Email"; }, 2200);
  });

  const doLogout = async () => {
    await api("/api/auth/logout", { method: "POST" });
    location.reload();
  };
  document.getElementById("logoutBtn").addEventListener("click", doLogout);
  const safetyLogoutBtn = document.getElementById("safetyLogoutBtn");
  if (safetyLogoutBtn) safetyLogoutBtn.addEventListener("click", doLogout);

  // Check session
  const auth = await api("/api/auth/me").catch(() => ({ has_owner: false, authenticated: false }));
  if (auth && auth.open_signup) {
    const invLbl = document.getElementById("regInviteLabel");
    const invIn = document.getElementById("regInviteCode");
    if (invLbl) invLbl.style.display = "none";
    if (invIn) invIn.required = false;
    const tInv = document.getElementById("tabInvite");
    if (tInv) tInv.textContent = "Create Free Account";
    const tTitle = document.getElementById("regCardTitle");
    if (tTitle) tTitle.textContent = "Create Your Free Account";
  }
  const urlParams = new URLSearchParams(location.search);
  const urlInvite = urlParams.get("invite");

  // Capture Deriv OAuth redirect params if Deriv redirected to root (`/?acct1=...&token1=...`)
  const oauthAccounts = [];
  for (let i = 1; i <= 15; i++) {
    const acct = urlParams.get(`acct${i}`);
    const tok = urlParams.get(`token${i}`);
    const cur = urlParams.get(`cur${i}`) || "USD";
    if (acct && tok) oauthAccounts.push({ acct, token: tok, cur });
  }
  const oauthStatus = urlParams.get("oauth");
  const oauthAccount = urlParams.get("account");

  if (!auth.has_owner) {
    overlay.style.display = "flex";
    showAuthTab("owner");
  } else if (!auth.authenticated) {
    overlay.style.display = "flex";
    if (urlInvite) {
      document.getElementById("regInviteCode").value = urlInvite;
      showAuthTab("invite");
    } else {
      showAuthTab("login");
    }
  } else {
    applyRoleUI(auth.user);
    if (oauthAccounts.length) {
      history.replaceState({}, document.title, location.pathname);
      try {
        const prefMode = localStorage.getItem("tta_oauth_pref_mode") || "demo";
        const res = await api("/api/me/broker/oauth", {
          method: "POST",
          body: JSON.stringify({ accounts: oauthAccounts, preferred_mode: prefMode }),
        });
        currentUser = res.user;
        applyRoleUI(currentUser);
        const fb = document.getElementById("oauthFeedback");
        if (fb) {
          fb.className = "card-sub mt5-pos";
          fb.textContent = `Connected Deriv ${res.user.deriv_account_id} ($${Number(res.user.deriv_balance || 0).toFixed(2)} ${res.user.deriv_currency}) via 1-Click OAuth!`;
        }
        setView("safety");
        setSafetySubTab("connections");
      } catch (err) {
        const fb = document.getElementById("oauthFeedback");
        if (fb) {
          fb.className = "card-sub mt5-neg";
          fb.textContent = "Deriv OAuth failed: " + extractApiError(err);
        }
        setView("safety");
        setSafetySubTab("connections");
      }
    } else if (oauthStatus) {
      history.replaceState({}, document.title, location.pathname);
      const fb = document.getElementById("oauthFeedback");
      if (fb) {
        if (oauthStatus === "connected") {
          fb.className = "card-sub mt5-pos";
          fb.textContent = `Connected Deriv account ${oauthAccount || ""} via 1-Click OAuth!`;
        } else {
          const errDetail = urlParams.get("msg");
          fb.className = "card-sub mt5-neg";
          fb.textContent = oauthStatus === "cancelled"
            ? "Deriv sign-in was cancelled."
            : (errDetail ? `Deriv sign-in error: ${errDetail}` : "Could not complete Deriv sign-in.");
        }
      }
      setView("safety");
      setSafetySubTab("connections");
    }
  }

  renderQuotesList();
  connectLiveChart(currentSymbol, currentTf);

  const [state] = await Promise.all([
    api("/api/state"),
    refreshAccountHeaderFn(false),
    loadReports(),
  ]);
  renderState(state);
  if (activeWorkspace === "scalp" && currentUser && currentUser.role === "owner") {
    refreshScalpLab();
  }

  const openRealModeConfirmModal = () => new Promise(resolve => {
    const modal = document.getElementById("realModeConfirmModal");
    const closeBtn = document.getElementById("realModalCloseBtn");
    const cancelBtn = document.getElementById("realModalCancelBtn");
    const confirmBtn = document.getElementById("realModalConfirmBtn");
    const noteEl = document.getElementById("realModalNote");
    if (!modal || !confirmBtn || !cancelBtn) {
      resolve(true);
      return;
    }
    if (noteEl) {
      noteEl.textContent = (typeof currentUser !== "undefined" && currentUser && currentUser.role === "owner")
        ? "Dual-Run Note: Your Demo Lab keeps scanning and testing all 18 markets in the background while your Real account trades only proven A-List winners."
        : "Tip: Make sure you have tested your setup on Practice Demo first and only trade funds you are comfortable risking.";
    }
    const cleanup = (accepted) => {
      modal.style.display = "none";
      modal.setAttribute("aria-hidden", "true");
      confirmBtn.removeEventListener("click", onConfirm);
      cancelBtn.removeEventListener("click", onCancel);
      if (closeBtn) closeBtn.removeEventListener("click", onCancel);
      modal.removeEventListener("click", onBackdrop);
      document.removeEventListener("keydown", onKeyDown);
      resolve(accepted);
    };
    const onConfirm = () => cleanup(true);
    const onCancel = () => cleanup(false);
    const onBackdrop = (ev) => { if (ev.target === modal) cleanup(false); };
    const onKeyDown = (ev) => { if (ev.key === "Escape") cleanup(false); };

    confirmBtn.addEventListener("click", onConfirm);
    cancelBtn.addEventListener("click", onCancel);
    if (closeBtn) closeBtn.addEventListener("click", onCancel);
    modal.addEventListener("click", onBackdrop);
    document.addEventListener("keydown", onKeyDown);

    modal.style.display = "flex";
    modal.setAttribute("aria-hidden", "false");
    confirmBtn.focus();
  });

  const switchTradingAccount = async mode => {
    const fb = document.getElementById("tradingModeFeedback");
    if (mode === "real") {
      const ok = await openRealModeConfirmModal();
      if (!ok) return;
    }
    if (fb) fb.textContent = `Switching to ${mode.toUpperCase()} account...`;
    try {
      const res = await api("/api/trading/account-mode", {
        method: "POST",
        body: JSON.stringify({ mode, confirm_real: mode === "real" }),
      });
      if (fb) {
        fb.className = "card-sub mt5-pos";
        fb.textContent = `Switched to ${mode.toUpperCase()} account ${res.account.account_id} ($${Number(res.account.balance).toFixed(2)} ${res.account.currency}).`;
      }
      if (currentUser && currentUser.role === "owner") {
        ownerViewMode = mode;
        _lsSet("tta_owner_view_mode", mode);
        updateOwnerViewButtons();
      }
      renderState(await api("/api/state"));
      syncChartSymbolDropdown();
      renderQuotesList();
      await refreshAll();
    } catch (err) {
      if (fb) {
        fb.className = "card-sub mt5-neg";
        fb.textContent = "Could not switch account: " + extractApiError(err);
      }
    }
  };
  const tradeExecBar = document.getElementById("tradeExecModeBar");
  if (tradeExecBar) {
    tradeExecBar.addEventListener("click", () => {
      setView("safety");
      setSafetySubTab("risk");
    });
  }

  const doResetRiskLocks = async (btnEl, fbEl, defaultLbl) => {
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "Unlocking...";
    }
    try {
      await api("/api/me/risk/reset-kill-switch", { method: "POST" });
      if (fbEl) {
        fbEl.className = "card-sub mt5-pos";
        fbEl.textContent = "Daily Cap & Kill-Switch unlocked! Trading resumed cleanly.";
      }
      renderState(await api("/api/state"));
      await refreshAll();
    } catch (err) {
      if (fbEl) {
        fbEl.className = "card-sub mt5-neg";
        fbEl.textContent = "Could not unlock safety shield: " + extractApiError(err);
      }
    } finally {
      if (btnEl) {
        btnEl.disabled = false;
        btnEl.textContent = defaultLbl;
      }
    }
  };

  const resetKsBtn = document.getElementById("btnResetKillSwitch");
  if (resetKsBtn) {
    resetKsBtn.addEventListener("click", () => {
      doResetRiskLocks(resetKsBtn, document.getElementById("killSwitchFeedback"), "Unlock Daily Cap / Reset Kill-Switch");
    });
  }
  const permUnlockBtn = document.getElementById("btnUnlockShieldPerm");
  if (permUnlockBtn) {
    permUnlockBtn.addEventListener("click", () => {
      doResetRiskLocks(permUnlockBtn, document.getElementById("permUnlockFeedback"), "Unlock Daily Cap / Reset Kill-Switch");
    });
  }

  // Owner-only Protection Style (Strict / Balanced / Patient + Per-Market Overrides)
  async function loadProtectionStyle() {
    const card = document.getElementById("ownerProtectionStyleCard");
    if (!card) return;
    if (!currentUser || currentUser.role !== "owner") {
      card.style.display = "none";
      return;
    }
    try {
      const data = await api("/api/owner/protection-style");
      card.style.display = "";
      const defStyle = String(data.default || "balanced").toLowerCase();
      const badge = document.getElementById("protStyleBadge");
      if (badge) badge.textContent = defStyle.toUpperCase();
      document.querySelectorAll("#protStyleBtnGroup [data-pstyle]").forEach(btn => {
        btn.classList.toggle("active", btn.dataset.pstyle === defStyle);
      });
      const ovs = data.overrides || {};
      const ovCount = Object.keys(ovs).length;
      const countEl = document.getElementById("protOverrideCount");
      if (countEl) countEl.textContent = `(${ovCount} custom)`;
      const listEl = document.getElementById("protOverridesList");
      if (listEl) {
        const mkts = Array.isArray(data.markets) ? data.markets : [];
        listEl.innerHTML = mkts.map(m => {
          const curVal = m.override || "default";
          const sugHtml = m.suggested_style
            ? `<div style="font-size:11px;color:#10b981;margin-top:2px;">Suggested: <b>${escapeHtml(m.suggested_style.toUpperCase())}</b> — ${escapeHtml(m.suggestion_reason)}</div>`
            : "";
          return `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:6px 0;border-bottom:1px solid var(--border);">
            <div style="min-width:0;flex:1;">
              <div style="font-size:12.5px;font-weight:700;">${escapeHtml(m.name)}</div>
              ${sugHtml}
            </div>
            <select data-prot-sym="${escapeHtml(m.symbol)}" style="width:128px;font-size:12px;padding:5px 8px;border-radius:6px;background:var(--bg);color:var(--text);border:1px solid var(--border);">
              <option value="default"${curVal === "default" ? " selected" : ""}>Default (${defStyle})</option>
              <option value="strict"${curVal === "strict" ? " selected" : ""}>Strict</option>
              <option value="balanced"${curVal === "balanced" ? " selected" : ""}>Balanced</option>
              <option value="patient"${curVal === "patient" ? " selected" : ""}>Patient</option>
            </select>
          </div>`;
        }).join("");
        listEl.querySelectorAll("select[data-prot-sym]").forEach(sel => {
          sel.addEventListener("change", async () => {
            const sym = sel.dataset.protSym;
            const val = sel.value;
            const fb = document.getElementById("protStyleFeedback");
            try {
              await api("/api/owner/protection-style", {
                method: "POST",
                body: JSON.stringify({ overrides: { [sym]: val } }),
              });
              if (fb) {
                fb.className = "card-sub mt5-pos";
                fb.textContent = `${friendlySymbol(sym)} set to ${val === "default" ? "Default" : val.toUpperCase()}.`;
              }
              loadProtectionStyle();
            } catch (err) {
              if (fb) {
                fb.className = "card-sub mt5-neg";
                fb.textContent = "Save failed: " + extractApiError(err);
              }
            }
          });
        });
      }
    } catch { /* ignore if non-owner */ }
  }

  document.querySelectorAll("#protStyleBtnGroup [data-pstyle]").forEach(btn => {
    btn.addEventListener("click", async () => {
      const style = btn.dataset.pstyle;
      const fb = document.getElementById("protStyleFeedback");
      try {
        await api("/api/owner/protection-style", {
          method: "POST",
          body: JSON.stringify({ default: style }),
        });
        if (fb) {
          fb.className = "card-sub mt5-pos";
          fb.textContent = `Default Protection Style saved: ${style.toUpperCase()}.`;
        }
        loadProtectionStyle();
      } catch (err) {
        if (fb) {
          fb.className = "card-sub mt5-neg";
          fb.textContent = "Could not save Protection Style: " + extractApiError(err);
        }
      }
    });
  });
  window._loadProtectionStyle = loadProtectionStyle;

  const tmToggleBtnEl = document.getElementById("btnToggleTradingMode");
  if (tmToggleBtnEl) {
    tmToggleBtnEl.addEventListener("click", () => {
      const currentlyReal = Boolean(latestState && latestState.trading_account_mode === "real");
      switchTradingAccount(currentlyReal ? "demo" : "real");
    });
  }

  const markWebIndCustom = () => {
    webIndManualOverride = true;
    const lbl = document.getElementById("webIndAutoLabel");
    const rst = document.getElementById("webIndAutoResetBtn");
    if (lbl) lbl.textContent = "Custom Selection";
    if (rst) rst.style.display = "inline";
    updateWebIndCountUI();
  };
  const webAutoResetBtn = document.getElementById("webIndAutoResetBtn");
  if (webAutoResetBtn) {
    webAutoResetBtn.addEventListener("click", ev => {
      ev.stopPropagation();
      const strat = (latestAnalysis && latestAnalysis.strategy) || (latestScanners[currentSymbol] && latestScanners[currentSymbol].strategy);
      const sec = (latestAnalysis && latestAnalysis.secondary_strategy) || (latestScanners[currentSymbol] && latestScanners[currentSymbol].secondary_strategy);
      if (strat) applyWebStrategyIndicators(strat, sec, true);
    });
  }
  document.getElementById("toggleOverlays").addEventListener("change", e => {
    showAnalysisLevels = e.target.checked;
    markWebIndCustom();
    updateSignalPriceLines();
  });
  document.getElementById("toggleTrendlines").addEventListener("change", e => {
    showTrendlines = e.target.checked;
    markWebIndCustom();
    updateTrendlineOverlays(true);
  });
  document.getElementById("toggleEma").addEventListener("change", e => {
    showEma = e.target.checked;
    markWebIndCustom();
    updateIndicatorOverlays();
  });
  document.getElementById("toggleBB").addEventListener("change", e => {
    showBB = e.target.checked;
    markWebIndCustom();
    updateIndicatorOverlays();
  });
  document.getElementById("toggleSuperTrend").addEventListener("change", e => {
    showSuperTrend = e.target.checked;
    markWebIndCustom();
    updateIndicatorOverlays();
  });
  document.getElementById("toggleRsi").addEventListener("change", e => {
    showRsi = e.target.checked;
    if (showRsi) { showMacd = false; document.getElementById("toggleMacd").checked = false; }
    markWebIndCustom();
    updateIndicatorOverlays();
  });
  document.getElementById("toggleMacd").addEventListener("change", e => {
    showMacd = e.target.checked;
    if (showMacd) { showRsi = false; document.getElementById("toggleRsi").checked = false; }
    markWebIndCustom();
    updateIndicatorOverlays();
  });

  const refreshLiveTelemetry = async () => {
    try {
      const sym = encodeURIComponent(currentSymbol);
      const [live, analysis] = await Promise.all([
        api(`/api/live/status?symbol=${sym}`),
        api(`/api/live/analysis?symbol=${sym}`),
      ]);
      latestAnalysis = analysis;
      if (analysis && analysis.strategy) {
        applyWebStrategyIndicators(analysis.strategy, analysis.secondary_strategy, false);
      }
      if (analysis && analysis.setup_timeframe) {
        syncChartTimeframeToBot(analysis.setup_timeframe, analysis.setup_timeframe_label, false);
      }
      const setBias = (elId, label, b) => {
        const el = document.getElementById(elId);
        if (!el) return;
        const u = String(b || "NEUTRAL").toUpperCase();
        el.textContent = `${label}: ${u === "LONG" ? "UP" : u === "SHORT" ? "DOWN" : "FLAT"}`;
        el.className = `badge mono ${u === "LONG" ? "long" : u === "SHORT" ? "short" : "cyan"}`;
      };
      const isProtectedWeb = Boolean(analysis && analysis.strategy === "ai_engine");
      ["chartH4Badge", "chartH1Badge"].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.style.display = isProtectedWeb ? "none" : "";
      });
      if (!isProtectedWeb) {
        setBias("chartH4Badge", "4H", analysis.h4_bias);
        setBias("chartH1Badge", "1H", analysis.h1_bias);
      }
      if (live && live.scanners) {
        latestScanners = live.scanners;
        syncChartSymbolDropdown();
        renderQuotesList();
      }
      updateChartFooterSummary(analysis);
      updateSignalPriceLines();

      if (live.running && live.warmed_up) {
        document.getElementById("sigSymbol").textContent = friendlySymbol(live.symbol);
        const activeList = (live.active_symbols || [live.symbol]).map(friendlySymbol).join(", ");
        const trendTxt = live.h1_bias === "LONG" ? "Going Up" : (live.h1_bias === "SHORT" ? "Going Down" : "Sideways");
        const pricePrec = symbolDecimals(live.symbol);
        document.getElementById("sigLiq").textContent = `Watching ${live.active_m15_pools} price zones on ${friendlySymbol(live.symbol)} (${activeList})`;
        document.getElementById("sigStr").textContent = `H1 Trend Direction: ${trendTxt}`;
        if (analysis.m5_atr != null && (!latestState || !latestState.pending_signal)) {
          document.getElementById("sigFlow").textContent = `ATR Volatility: ±${analysis.m5_atr.toFixed(pricePrec)} · Ready`;
        }
      }

      const logRows = analysis.analysis_log || [];
      document.getElementById("analysisTraceBody").innerHTML = logRows.length
        ? logRows.map(ev => `
          <tr class="mono">
            <td>${ev.time}</td>
            <td><span class="badge ${ev.stage === "TRADE FOUND" ? "long" : ev.stage === "OPPORTUNITY" ? "status" : "cyan"}">${ev.symbol ? `${friendlySymbol(ev.symbol)} · ` : ""}${ev.stage}</span></td>
            <td style="font-family:Inter,sans-serif;white-space:normal;min-width:220px;">${ev.message}</td>
          </tr>`).join("")
        : `<tr><td colspan="3" class="muted center">Waiting for the bot's next market check...</td></tr>`;
    } catch { /* ignore transient poll errors */ }
  };

  refreshLiveTelemetryFn = refreshLiveTelemetry;

  // Live 1-second Quotes WebSocket stream (MT5-style real-time Bid/Ask ticking from DerivStreamHub RAM)
  let quotesWs = null;
  function connectLiveQuotes() {
    try {
      if (quotesWs) { quotesWs.onclose = null; quotesWs.close(); }
      const proto = location.protocol === "https:" ? "wss" : "ws";
      quotesWs = new WebSocket(`${proto}://${location.host}/ws/quotes`);
      quotesWs.onmessage = ev => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "quotes" && msg.prices) {
            let changed = false;
            Object.entries(msg.prices).forEach(([sym, px]) => {
              const num = Number(px);
              if (!Number.isFinite(num)) return;
              lastPrices[sym] = num;
              if (latestScanners[sym]) latestScanners[sym].last_price = num;
              changed = true;
            });
            if (changed && document.getElementById("view-quotes")?.classList.contains("active")) {
              renderQuotesList();
            }
          }
        } catch (_) {}
      };
      quotesWs.onclose = () => { setTimeout(connectLiveQuotes, 4000); };
    } catch (_) {}
  }
  connectLiveQuotes();

  // Wire Owner independent per-device Demo/Real single toggle button (INSTANT cached swap!)
  const ownerToggleBtn = document.getElementById("btnToggleOwnerView");
  if (ownerToggleBtn) {
    ownerToggleBtn.addEventListener("click", async () => {
      const eff = ownerViewMode || ((latestState && latestState.trading_account_mode) || "demo");
      ownerViewMode = eff === "real" ? "demo" : "real";
      _lsSet("tta_owner_view_mode", ownerViewMode);
      updateOwnerViewButtons();
      syncChartSymbolDropdown();
      renderQuotesList();
      // Pass force=false so server returns warm in-memory Demo/Real cache in <50ms!
      await Promise.all([refreshAccountHeaderFn(false), loadDerivTrades(false)]);
    });
  }
  const syncFilterButtons = () => {
    document.querySelectorAll("[data-hrange]").forEach(b => {
      const act = !histDateVal && !histMonthVal && b.dataset.hrange === histRangeFilter;
      b.style.background = act ? "var(--accent)" : "";
      b.style.color = act ? "#fff" : "";
    });
    document.querySelectorAll("[data-houtcome]").forEach(b => {
      const act = b.dataset.houtcome === histOutcomeFilter;
      b.style.background = act ? "var(--accent)" : "";
      b.style.color = act ? "#fff" : "";
    });
  };
  document.querySelectorAll("[data-hrange]").forEach(b => {
    b.addEventListener("click", () => {
      histRangeFilter = b.dataset.hrange;
      histMonthVal = "";
      histDateVal = "";
      const mEl = document.getElementById("histMonthFilter");
      const dEl = document.getElementById("histDateFilter");
      if (mEl) mEl.value = "";
      if (dEl) dEl.value = "";
      syncFilterButtons();
      renderClosedHistoryList();
    });
  });
  document.querySelectorAll("[data-houtcome]").forEach(b => {
    b.addEventListener("click", () => {
      histOutcomeFilter = b.dataset.houtcome;
      syncFilterButtons();
      renderClosedHistoryList();
    });
  });
  const histM = document.getElementById("histMonthFilter");
  const histD = document.getElementById("histDateFilter");
  if (histM) histM.addEventListener("change", () => { histMonthVal = histM.value; histDateVal = ""; if (histD) histD.value = ""; syncFilterButtons(); renderClosedHistoryList(); });
  if (histD) histD.addEventListener("change", () => { histDateVal = histD.value; histMonthVal = ""; if (histM) histM.value = ""; syncFilterButtons(); renderClosedHistoryList(); });
  syncFilterButtons();

  // Wire compact Learning sub-pills (Leaderboard | DNA & Lessons | Market Rules)
  document.querySelectorAll("[data-lsec]").forEach(btn => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.lsec;
      document.querySelectorAll("[data-lsec]").forEach(b => {
        const act = b.dataset.lsec === target;
        b.style.background = act ? "var(--accent)" : "";
        b.style.color = act ? "#fff" : "";
        b.style.borderColor = act ? "var(--accent)" : "";
      });
      document.querySelectorAll("[data-lsec-pane]").forEach(p => {
        p.style.display = p.dataset.lsecPane === target ? "" : "none";
      });
    });
  });

  if (currentView && currentView !== "quotes") {
    setView(currentView);
  }
  // Instant 0ms cache hydration + single-round-trip /api/bootstrap prefetch
  try {
    const rawBoot = localStorage.getItem("tta_boot_cache");
    if (rawBoot) {
      const b = JSON.parse(rawBoot);
      if (b && b.scanners && Object.keys(b.scanners).length) {
        latestScanners = b.scanners;
        Object.entries(b.scanners).forEach(([sym, sc]) => {
          if (sc && sc.last_price != null) lastPrices[sym] = Number(sc.last_price);
        });
        syncChartSymbolDropdown();
        renderQuotesList();
      }
      if (b && Array.isArray(b.open_trades)) latestOpenTrades = b.open_trades;
      if (b && Array.isArray(b.closed_trades)) {
        latestClosedTrades = b.closed_trades;
        renderClosedHistoryList();
      }
    }
  } catch (_) {}

  (async () => {
    try {
      const vq = ownerViewMode ? `&view_mode=${encodeURIComponent(ownerViewMode)}` : "";
      const boot = await api(`/api/bootstrap?symbol=${encodeURIComponent(currentSymbol)}&timeframe=${encodeURIComponent(currentTf)}${vq}`);
      if (boot && boot.authenticated) {
        if (boot.scanners && Object.keys(boot.scanners).length) {
          latestScanners = boot.scanners;
          Object.entries(boot.scanners).forEach(([sym, sc]) => {
            if (sc && sc.last_price != null) lastPrices[sym] = Number(sc.last_price);
          });
          syncChartSymbolDropdown();
          renderQuotesList();
        }
        if (Array.isArray(boot.open_trades)) latestOpenTrades = boot.open_trades;
        if (Array.isArray(boot.closed_trades)) {
          latestClosedTrades = boot.closed_trades;
          renderClosedHistoryList();
        }
        if (boot.scalp_status) latestScalpStatus = boot.scalp_status;
        try {
          localStorage.setItem("tta_boot_cache", JSON.stringify({
            ts: Date.now(),
            scanners: boot.scanners || {},
            open_trades: (boot.open_trades || []).slice(0, 20),
            closed_trades: (boot.closed_trades || []).slice(0, 30),
          }));
        } catch (_) {}
      }
    } catch (_) {}
  })();

  refreshLiveTelemetry();
  loadDerivTrades(false);
  setInterval(refreshLiveTelemetry, 10000);
  setInterval(() => {
    loadDerivTrades(false);
    refreshAccountHeaderFn(false);
  }, 15000);

  window.addEventListener("resize", () => {
    resizeWebCharts();
    if (allReports.length) renderSelectedReport();
  });
}

init();
