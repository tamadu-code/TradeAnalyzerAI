let allReports = [];
let currentSymbol = "R_10";
let currentTf = "M5";
let tvChart = null;
let candleSeries = null;
let liveWs = null;
let priceLines = [];
let latestState = null;
let latestAnalysis = null;
let latestOpenTrades = [];
let showAnalysisLevels = false;

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

function setView(viewName) {
  document.querySelectorAll(".view").forEach(v => v.classList.remove("active"));
  document.getElementById(`view-${viewName}`).classList.add("active");
  document.querySelectorAll(".nav-item, .mob-tab").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.view === viewName);
  });
  if (viewName === "command" && tvChart) {
    const el = document.getElementById("tvChartContainer");
    tvChart.applyOptions({ width: el.clientWidth, height: el.clientHeight });
  }
  if (viewName === "backtest" && allReports.length) renderSelectedReport();
  if (viewName === "learning") loadLearningReport();
}

function ensureTvChart() {
  const container = document.getElementById("tvChartContainer");
  if (!container || tvChart || typeof LightweightCharts === "undefined") return;
  tvChart = LightweightCharts.createChart(container, {
    autoSize: true,
    layout: {
      background: { color: "#0B0E14" },
      textColor: "#94A3B8",
      fontFamily: "JetBrains Mono, monospace",
    },
    grid: {
      vertLines: { color: "rgba(148,163,184,0.08)" },
      horzLines: { color: "rgba(148,163,184,0.08)" },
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
    rightPriceScale: { borderColor: "#1F2937" },
    timeScale: {
      borderColor: "#1F2937",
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
    upColor: "#10B981",
    downColor: "#EF4444",
    borderVisible: false,
    wickUpColor: "#10B981",
    wickDownColor: "#EF4444",
  });
}

function updateSignalPriceLines() {
  if (!candleSeries) return;
  priceLines.forEach(pl => candleSeries.removePriceLine(pl));
  priceLines = [];

  // 1. Optional analysis levels (M15 BSL/SSL pools + M5 BOS triggers) — OFF by default
  if (showAnalysisLevels && latestAnalysis && latestAnalysis.symbol === currentSymbol) {
    (latestAnalysis.liquidity_pools || []).forEach(p => {
      priceLines.push(
        candleSeries.createPriceLine({
          price: p.price,
          color: "rgba(245, 158, 11, 0.75)",
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: `${p.label}${p.touches > 1 ? ` (${p.touches}x)` : ""}`,
        })
      );
    });
    if (latestAnalysis.m5_bos_high != null) {
      priceLines.push(
        candleSeries.createPriceLine({
          price: latestAnalysis.m5_bos_high,
          color: "rgba(100, 116, 139, 0.7)",
          lineWidth: 1,
          lineStyle: 3,
          title: "M5 BOS HIGH",
        })
      );
    }
    if (latestAnalysis.m5_bos_low != null) {
      priceLines.push(
        candleSeries.createPriceLine({
          price: latestAnalysis.m5_bos_low,
          color: "rgba(100, 116, 139, 0.7)",
          lineWidth: 1,
          lineStyle: 3,
          title: "M5 BOS LOW",
        })
      );
    }
    if (latestAnalysis.pending_sweep) {
      priceLines.push(
        candleSeries.createPriceLine({
          price: latestAnalysis.pending_sweep.sweep_extreme,
          color: "#A855F7",
          lineWidth: 1,
          lineStyle: 2,
          title: `SWEEP EXT (${latestAnalysis.pending_sweep.direction})`,
        })
      );
    }
  }

  // 2. Plot currently OPEN live Deriv Demo trades (Entry, SL, TP) on this symbol
  (latestOpenTrades || [])
    .filter(t => t.symbol === currentSymbol)
    .forEach(t => {
      if (t.entry_spot != null) {
        priceLines.push(
          candleSeries.createPriceLine({
            price: t.entry_spot,
            color: "#06B6D4",
            lineWidth: 2,
            lineStyle: 0,
            title: `OPEN #${t.contract_id} ENTRY (${t.profit >= 0 ? "+" : ""}$${t.profit.toFixed(2)})`,
          })
        );
      }
      if (t.stop_loss_price != null) {
        priceLines.push(
          candleSeries.createPriceLine({
            price: t.stop_loss_price,
            color: "#EF4444",
            lineWidth: 2,
            lineStyle: 0,
            title: `SL (#${t.contract_id})`,
          })
        );
      }
      if (t.take_profit_price != null) {
        priceLines.push(
          candleSeries.createPriceLine({
            price: t.take_profit_price,
            color: "#10B981",
            lineWidth: 2,
            lineStyle: 0,
            title: `TP (#${t.contract_id})`,
          })
        );
      }
    });

  // 3. Plot active pending L.S.F. signal (Entry, SL, TP1, TP2)
  if (latestState && latestState.pending_signal && latestState.pending_signal.symbol === currentSymbol) {
    const s = latestState.pending_signal;
    priceLines.push(
      candleSeries.createPriceLine({ price: s.entry, color: "#06B6D4", lineWidth: 1, lineStyle: 2, title: "SIG ENTRY" }),
      candleSeries.createPriceLine({ price: s.stop_loss, color: "#EF4444", lineWidth: 1, lineStyle: 0, title: "SIG SL" }),
      candleSeries.createPriceLine({ price: s.tp1, color: "#10B981", lineWidth: 1, lineStyle: 2, title: "SIG TP1" }),
      candleSeries.createPriceLine({ price: s.tp2, color: "#10B981", lineWidth: 2, lineStyle: 0, title: "SIG TP2" })
    );
  }
}

function connectLiveChart(symbol, timeframe) {
  ensureTvChart();
  if (liveWs) {
    liveWs.onclose = null;
    liveWs.close();
    liveWs = null;
  }
  const badge = document.getElementById("liveBadge");
  const title = document.getElementById("chartTitle");
  const priceEl = document.getElementById("livePrice");
  const wsPill = document.getElementById("wsStatusPill");
  title.textContent = `${symbol} · ${timeframe}`;
  badge.className = "live-badge";
  badge.innerHTML = `<span class="dot"></span>CONNECTING`;

  const precision = symbol.startsWith("frx") ? 5 : 3;
  if (candleSeries) {
    candleSeries.applyOptions({
      priceFormat: { type: "price", precision, minMove: symbol.startsWith("frx") ? 0.00001 : 0.001 },
    });
  }

  // Instant pre-render from local cache (< 25ms) while live WS handshake finishes
  if (timeframe === "M5" && candleSeries) {
    api(`/api/candles/${encodeURIComponent(symbol)}?limit=150`)
      .then(d => {
        if (currentSymbol !== symbol || currentTf !== timeframe) return;
        if (!badge.classList.contains("connected") && d.candles && d.candles.length) {
          candleSeries.setData(d.candles.map(c => ({ time: c.epoch, open: c.open, high: c.high, low: c.low, close: c.close })));
          tvChart.timeScale().fitContent();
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
      candleSeries.setData(msg.candles);
      const n = msg.candles.length;
      if (n > 100) {
        tvChart.timeScale().setVisibleLogicalRange({ from: n - 100, to: n + 6 });
      } else {
        tvChart.timeScale().fitContent();
      }
      updateSignalPriceLines();
      const last = msg.candles[msg.candles.length - 1];
      if (last) priceEl.textContent = last.close.toFixed(precision);
      badge.className = "live-badge connected";
      badge.innerHTML = `<span class="dot"></span>LIVE`;
      if (wsPill) wsPill.innerHTML = `<span class="dot"></span><span>Deriv WS · Live (${symbol})</span>`;
    } else if (msg.type === "ohlc" && candleSeries) {
      candleSeries.update(msg.candle);
      priceEl.textContent = msg.candle.close.toFixed(precision);
      badge.className = "live-badge connected";
      badge.innerHTML = `<span class="dot"></span>LIVE`;
    } else if (msg.type === "error") {
      badge.className = "live-badge";
      badge.innerHTML = `<span class="dot"></span>OFFLINE`;
    }
  };

  liveWs.onclose = () => {
    badge.className = "live-badge";
    badge.innerHTML = `<span class="dot"></span>RECONNECTING`;
    setTimeout(() => {
      if (currentSymbol === symbol && currentTf === timeframe) connectLiveChart(symbol, timeframe);
    }, 3000);
  };
}

function renderState(state) {
  latestState = state;
  updateSignalPriceLines();
  const killBtns = [document.getElementById("killSwitchBtn"), document.getElementById("killSwitchBtn2")];
  killBtns.forEach(btn => {
    if (!btn) return;
    btn.classList.toggle("armed", state.emergency_stop);
    btn.textContent = state.emergency_stop ? "TRADING HALTED (RESUME)" : "STOP ALL TRADING";
  });

  document.querySelectorAll(".mode-btn").forEach(b => {
    b.classList.toggle("active", b.dataset.mode === state.execution_mode);
  });

  const s = state.pending_signal;
  const btnApprove = document.getElementById("btnApprove");
  const btnVeto = document.getElementById("btnVeto");
  if (s) {
    document.getElementById("sigDir").textContent = s.direction === "LONG" ? "BUY (UP)" : "SELL (DOWN)";
    document.getElementById("sigDir").className = `badge ${s.direction === "SHORT" ? "short" : "long"}`;
    document.getElementById("sigSymbol").textContent = s.symbol;
    document.getElementById("sigStatus").textContent = s.status;
    document.getElementById("sigScore").textContent = `${s.score}%`;
    document.getElementById("sigGrade").textContent = `Confidence`;
    document.getElementById("sigLiq").textContent = s.liquidity;
    document.getElementById("sigStr").textContent = s.structure;
    document.getElementById("sigFlow").textContent = s.flow;
    document.getElementById("sigEntry").textContent = Number(s.entry).toFixed(s.symbol.startsWith("frx") ? 5 : 3);
    document.getElementById("sigSL").textContent = Number(s.stop_loss).toFixed(s.symbol.startsWith("frx") ? 5 : 3);
    document.getElementById("sigTP1").textContent = Number(s.tp1).toFixed(s.symbol.startsWith("frx") ? 5 : 3);
    document.getElementById("sigTP2").textContent = Number(s.tp2).toFixed(s.symbol.startsWith("frx") ? 5 : 3);
    document.getElementById("sigVerdict").textContent = s.supervisor_verdict;
    btnApprove.disabled = s.status !== "PENDING";
    btnVeto.disabled = s.status !== "PENDING";
  } else {
    document.getElementById("sigDir").textContent = "WAITING";
    document.getElementById("sigDir").className = "badge cyan";
    document.getElementById("sigStatus").textContent = state.emergency_stop ? "PAUSED" : "WATCHING MARKET";
    document.getElementById("sigScore").textContent = "—";
    document.getElementById("sigGrade").textContent = "Confidence";
    document.getElementById("sigEntry").textContent = "—";
    document.getElementById("sigSL").textContent = "—";
    document.getElementById("sigTP1").textContent = "—";
    document.getElementById("sigTP2").textContent = "—";
    document.getElementById("sigVerdict").textContent = state.emergency_stop
      ? "Emergency Stop is ON — the bot will not place any trades until you resume."
      : (state.execution_mode === "Demo Autonomous"
          ? "Auto-Trade is ON — watching prices every 5 minutes and will automatically place a safe Demo trade when a strong opportunity appears."
          : "Ask Me First is ON — the bot will alert you here before placing any trade.");
    btnApprove.disabled = true;
    btnVeto.disabled = true;
  }

  const rc = state.risk_config;
  const dailyEl = document.getElementById("kpiDailyRisk");
  if (dailyEl) dailyEl.innerHTML = `0.0% <span class="muted">/ ${rc.daily_loss_lock_pct}%</span>`;

  document.getElementById("riskConfigList").innerHTML = `
    <div class="risk-row"><span>Risk Per Trade (Fixed)</span><strong>${rc.risk_per_trade_pct}%</strong></div>
    <div class="risk-row"><span>Daily Loss Lock</span><strong>${rc.daily_loss_lock_pct}% (UTC Reset)</strong></div>
    <div class="risk-row"><span>Max Drawdown Kill-Switch</span><strong>${rc.max_drawdown_kill_pct}% (Hard Halt)</strong></div>
    <div class="risk-row"><span>Min Risk-to-Reward</span><strong>${rc.min_rr_ratio}R</strong></div>
    <div class="risk-row"><span>Max Open Per Symbol</span><strong>${rc.max_open_trades_per_symbol}</strong></div>
  `;

  document.getElementById("inviteCodesList").innerHTML = state.invite_codes.length
    ? state.invite_codes
        .map(c => {
          const link = `${location.origin}/?invite=${encodeURIComponent(c.code)}`;
          return `<div class="invite-row mono">
            <div>
              <strong>${c.code}</strong>
              <span class="badge ${c.used ? "short" : "long"}" style="margin-left:6px;">${c.used ? `USED (${c.used_by || "Friend"})` : "READY"}</span>
            </div>
            ${c.used ? `<span class="muted">${c.created_utc}</span>` : `<button type="button" class="pill" onclick="copyInviteLink('${link}', this)">Copy Link</button>`}
          </div>`;
        })
        .join("")
    : `<div class="muted" style="font-size:12px;">No invite codes generated yet. Click "+ Invite Code" to create one for a friend.</div>`;

  document.getElementById("membersList").innerHTML = state.members.length
    ? state.members
        .map(m => `<div class="member-row">
          <div>
            <strong>${m.name}</strong>
            <span class="muted mono"> (${m.account_id} · ${(m.account_mode || "demo").toUpperCase()} · $${Number(m.balance || 0).toFixed(2)})</span>
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            <span class="badge cyan">${m.risk_pct}% Risk</span>
            <button type="button" class="pill" onclick="toggleMember('${m.id}')">${m.active ? "Pause" : "Resume"}</button>
          </div>
        </div>`)
        .join("")
    : `<div class="muted" style="font-size:12px;">Only your live Deriv Demo account is connected so far.</div>`;
}

async function drawCandles(symbol) {
  const canvas = document.getElementById("candleCanvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const rect = canvas.parentElement.getBoundingClientRect();
  canvas.width = Math.max(300, rect.width * devicePixelRatio);
  canvas.height = Math.max(240, rect.height * devicePixelRatio);
  ctx.scale(devicePixelRatio, devicePixelRatio);
  const W = rect.width, H = rect.height;

  ctx.clearRect(0, 0, W, H);
  let data;
  try {
    data = await api(`/api/candles/${symbol}?limit=90`);
  } catch {
    ctx.fillStyle = "#94A3B8";
    ctx.fillText("No cached candles found for " + symbol, 20, 40);
    return;
  }
  const candles = data.candles || [];
  if (!candles.length) return;

  const pad = { t: 16, r: 58, b: 22, l: 12 };
  const minP = Math.min(...candles.map(c => c.low));
  const maxP = Math.max(...candles.map(c => c.high));
  const range = Math.max(maxP - minP, 1e-6);
  const yOf = p => pad.t + (1 - (p - minP) / range) * (H - pad.t - pad.b);

  // Grid lines
  ctx.strokeStyle = "rgba(148,163,184,0.12)";
  ctx.fillStyle = "#94A3B8";
  ctx.font = "11px JetBrains Mono";
  for (let i = 0; i <= 4; i++) {
    const p = minP + (range * i) / 4;
    const y = yOf(p);
    ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
    ctx.fillText(p.toFixed(symbol === "frxEURUSD" ? 5 : 2), W - pad.r + 5, y + 4);
  }

  const slot = (W - pad.l - pad.r) / candles.length;
  const bw = Math.max(2, slot * 0.65);
  candles.forEach((c, idx) => {
    const x = pad.l + idx * slot + slot / 2;
    const bull = c.close >= c.open;
    const col = bull ? "#10B981" : "#EF4444";
    ctx.strokeStyle = col;
    ctx.fillStyle = col;
    ctx.beginPath();
    ctx.moveTo(x, yOf(c.high));
    ctx.lineTo(x, yOf(c.low));
    ctx.stroke();

    const y1 = yOf(Math.max(c.open, c.close));
    const y2 = yOf(Math.min(c.open, c.close));
    ctx.fillRect(x - bw / 2, y1, bw, Math.max(1.5, y2 - y1));
  });
}

function drawEquityCurve(metrics) {
  const canvas = document.getElementById("equityCanvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const rect = canvas.parentElement.getBoundingClientRect();
  canvas.width = Math.max(300, rect.width * devicePixelRatio);
  canvas.height = Math.max(240, rect.height * devicePixelRatio);
  ctx.scale(devicePixelRatio, devicePixelRatio);
  const W = rect.width, H = rect.height;
  ctx.clearRect(0, 0, W, H);

  const pts = metrics.equity_curve || [];
  if (pts.length < 2) {
    ctx.fillStyle = "#94A3B8";
    ctx.fillText("Run a fresh backtest to generate interactive equity curve data.", 20, 40);
    return;
  }

  const pad = { t: 18, r: 62, b: 24, l: 14 };
  const vals = pts.map(p => p.equity);
  const minV = Math.min(...vals, metrics.initial_balance) * 0.995;
  const maxV = Math.max(...vals, metrics.initial_balance) * 1.005;
  const range = Math.max(maxV - minV, 1);
  const xOf = i => pad.l + (i / (pts.length - 1)) * (W - pad.l - pad.r);
  const yOf = v => pad.t + (1 - (v - minV) / range) * (H - pad.t - pad.b);

  // Baseline dashed
  ctx.setLineDash([4, 4]);
  ctx.strokeStyle = "rgba(148,163,184,0.35)";
  const yBase = yOf(metrics.initial_balance);
  ctx.beginPath(); ctx.moveTo(pad.l, yBase); ctx.lineTo(W - pad.r, yBase); ctx.stroke();
  ctx.setLineDash([]);

  // Curve
  const isPos = metrics.final_equity >= metrics.initial_balance;
  ctx.strokeStyle = isPos ? "#10B981" : "#06B6D4";
  ctx.lineWidth = 2;
  ctx.beginPath();
  pts.forEach((p, i) => {
    const x = xOf(i), y = yOf(p.equity);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.stroke();

  ctx.fillStyle = "#94A3B8";
  ctx.font = "11px JetBrains Mono";
  ctx.fillText(`$${maxV.toFixed(0)}`, W - pad.r + 6, pad.t + 6);
  ctx.fillText(`$${metrics.final_equity.toFixed(0)}`, W - pad.r + 6, yOf(metrics.final_equity) + 4);
  ctx.fillText(`$${minV.toFixed(0)}`, W - pad.r + 6, H - pad.b);
}

async function renderSelectedReport() {
  const sel = document.getElementById("reportSelect");
  const chosen = allReports.find(r => r.run_id === sel.value) || allReports[0];
  if (!chosen) return;
  const m = chosen.metrics;

  document.getElementById("kpiEquity").textContent = `$${m.final_equity.toFixed(2)}`;
  const retEl = document.getElementById("kpiReturn");
  retEl.textContent = `${m.total_return_pct >= 0 ? "+" : ""}${m.total_return_pct.toFixed(2)}% (${chosen.run_id})`;
  retEl.className = `kpi-sub ${m.total_return_pct >= 0 ? "pos" : "neg"}`;

  document.getElementById("kpiPF").textContent = m.profit_factor === Infinity ? "∞" : m.profit_factor.toFixed(2);
  document.getElementById("kpiWinRate").textContent = `Win Rate ${m.win_rate_pct.toFixed(1)}% · ${m.total_trades} trades`;
  document.getElementById("kpiDD").innerHTML = `${m.max_drawdown_pct.toFixed(2)}% <span class="muted">/ 10%</span>`;
  const ddBar = document.getElementById("kpiDDBar");
  ddBar.style.width = `${Math.min(100, m.max_drawdown_pct * 10)}%`;
  ddBar.className = `bar-fill ${m.max_drawdown_pct >= 8 ? "coral" : "emerald"}`;
  document.getElementById("activeRunLabel").textContent = chosen.run_id;

  drawEquityCurve(m);

  const months = Object.entries(m.monthly_pnl || {});
  document.getElementById("monthlyGrid").innerHTML = months.length
    ? months.map(([ym, pnl]) => `<div class="month-cell mono"><span>${ym}</span><strong class="${pnl >= 0 ? "pos" : "neg"}">${pnl >= 0 ? "+" : ""}$${pnl.toFixed(2)}</strong></div>`).join("")
    : `<div class="muted">No monthly data</div>`;

  const tr = await api(`/api/reports/${chosen.run_id}/trades`);
  const rows = (tr.trades || []).slice(-12).reverse();
  document.getElementById("recentTradesBody").innerHTML = rows.length
    ? rows.map(t => `
      <tr class="mono">
        <td>#${t.trade_id}</td>
        <td>${t.exit_utc}</td>
        <td><span class="badge ${t.direction === "LONG" ? "long" : "short"}">${t.direction}</span></td>
        <td>${Number(t.entry_price).toFixed(t.symbol === "frxEURUSD" ? 5 : 2)}</td>
        <td>${Number(t.exit_price).toFixed(t.symbol === "frxEURUSD" ? 5 : 2)}</td>
        <td>${t.exit_reason}</td>
        <td class="${Number(t.r_multiple) >= 0 ? "pos" : "neg"}">${Number(t.r_multiple) >= 0 ? "+" : ""}${Number(t.r_multiple).toFixed(2)}R</td>
        <td class="${Number(t.pnl) >= 0 ? "pos" : "neg"}">${Number(t.pnl) >= 0 ? "+" : ""}$${Number(t.pnl).toFixed(2)}</td>
      </tr>`).join("")
    : `<tr><td colspan="8" class="muted center">No trades in this run</td></tr>`;
}

function fmtEpochUtc(ep) {
  if (!ep) return "—";
  return new Date(ep * 1000).toLocaleString("en-NG", {
    timeZone: "Africa/Lagos",
    month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true,
  }) + " WAT";
}

async function loadDerivTrades(forceRefresh = false) {
  try {
    const data = await api(`/api/deriv/trades${forceRefresh ? "?refresh=true" : ""}`);
    const open = data.open_trades || [];
    const closed = data.closed_trades || [];
    latestOpenTrades = open;
    updateSignalPriceLines();
    document.getElementById("openCount").textContent = open.length;
    document.getElementById("closedCount").textContent = closed.length;

    document.getElementById("openTradesBody").innerHTML = open.length
      ? open.map(t => `
        <tr class="mono">
          <td>#${t.contract_id}</td>
          <td>${t.symbol}</td>
          <td><span class="badge ${t.contract_type === "MULTUP" ? "long" : "short"}">${t.contract_type === "MULTUP" ? "BUY (UP)" : "SELL (DOWN)"}</span></td>
          <td>$${t.buy_price.toFixed(2)}</td>
          <td>${t.entry_spot != null ? Number(t.entry_spot).toFixed(3) : "—"}</td>
          <td>${t.current_spot != null ? Number(t.current_spot).toFixed(3) : "—"}</td>
          <td class="${t.profit >= 0 ? "pos" : "neg"}">${t.profit >= 0 ? "+" : ""}$${t.profit.toFixed(2)} (${t.profit_percentage.toFixed(1)}%)</td>
          <td><button class="pill" onclick="closeDemoTrade(${t.contract_id}, this)">Close</button></td>
        </tr>`).join("")
      : `<tr><td colspan="8" class="muted center">No open positions on Deriv Demo account</td></tr>`;

    document.getElementById("closedTradesBody").innerHTML = closed.length
      ? closed.map(t => `
        <tr class="mono">
          <td>#${t.contract_id}</td>
          <td>${t.shortcode}</td>
          <td>$${t.buy_price.toFixed(2)}</td>
          <td>$${t.sell_price.toFixed(2)}</td>
          <td class="${t.profit >= 0 ? "pos" : "neg"}">${t.profit >= 0 ? "+" : ""}$${t.profit.toFixed(2)}</td>
          <td>${fmtEpochUtc(t.sell_time)}</td>
        </tr>`).join("")
      : `<tr><td colspan="6" class="muted center">No closed trades yet on Deriv Demo account</td></tr>`;
  } catch (e) {
    document.getElementById("openTradesBody").innerHTML = `<tr><td colspan="8" class="muted center">Unable to load live trades: ${e.message}</td></tr>`;
  }
}

window.closeDemoTrade = async function(contractId, btnEl) {
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = "Closing..."; }
  try {
    await api(`/api/deriv/trades/${contractId}/close`, { method: "POST" });
    await Promise.all([
      loadDerivTrades(true),
      api("/api/deriv/account?refresh=true").then(acc => {
        if (acc && acc.connected) {
          document.getElementById("kpiEquity").textContent = `$${Number(acc.balance).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
        }
      }).catch(() => {}),
    ]);
  } catch (e) {
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = "Close"; }
    alert("Close failed: " + e.message);
  }
};

async function loadLearningReport() {
  try {
    const data = await api("/api/learning/report");
    const attr = data.attribution || {};
    const lastRun = data.last_run_utc ? `Last learning cycle: ${data.last_run_utc}` : "Ready to run first learning cycle";
    document.getElementById("learnSubtitle").textContent =
      `Analyzed ${attr.total_analyzed || 0} past trades (${attr.overall_win_rate || 0}% overall win rate) · ${lastRun}.`;

    const pb = data.playbook || {};
    const coreRules = pb.core_rules || [];
    document.getElementById("coreRulesList").innerHTML = coreRules.length
      ? coreRules.map(r => `<div class="risk-row" style="font-size:13px;line-height:1.5;">${r}</div>`).join("")
      : `<div class="muted" style="font-size:12px;">No rules loaded yet.</div>`;

    const lessons = pb.lessons_learned || [];
    document.getElementById("lessonsLearnedList").innerHTML = lessons.length
      ? lessons.map(l => `<div class="risk-row" style="font-size:13px;line-height:1.5;">${l}</div>`).join("")
      : `<div class="muted" style="font-size:12px;">No lessons recorded yet.</div>`;

    const working = attr.whats_working || [];
    document.getElementById("workingList").innerHTML = working.length
      ? working.map(w => `
          <div class="risk-row" style="flex-direction:column;align-items:flex-start;gap:4px;">
            <strong class="pos">${w.pattern}</strong>
            <span style="font-size:12px;color:var(--muted);">${w.summary}</span>
          </div>`).join("")
      : `<div class="muted" style="font-size:12px;">Run a learning cycle or complete more trades to surface winning patterns.</div>`;

    const failing = attr.whats_failing || [];
    document.getElementById("failingList").innerHTML = failing.length
      ? failing.map(f => `
          <div class="risk-row" style="flex-direction:column;align-items:flex-start;gap:4px;">
            <strong class="neg">${f.pattern}</strong>
            <span style="font-size:12px;color:var(--muted);">${f.summary}</span>
          </div>`).join("")
      : `<div class="muted" style="font-size:12px;">No major losing patterns detected yet.</div>`;

    const marketRules = pb.market_rules || [];
    document.getElementById("learnedProfilesList").innerHTML = marketRules.length
      ? marketRules.map(m => `
          <div class="risk-row" style="flex-direction:column;align-items:flex-start;gap:6px;font-family:Inter,sans-serif;">
            <div>
              <strong>${m.symbol}</strong>
              <span class="badge ${m.status === "ACTIVE" ? "long" : "short"}" style="margin-left:6px;">${m.status}</span>
            </div>
            <span style="font-size:12px;color:var(--text);line-height:1.5;">${m.plain_rule}</span>
          </div>`).join("")
      : `<div class="muted" style="font-size:12px;">Click "Run Learning Cycle Now" to verify &amp; save live market rules.</div>`;

    const hist = data.history || [];
    document.getElementById("learnHistoryList").innerHTML = hist.length
      ? hist.map(h => `
          <div class="risk-row" style="flex-direction:column;align-items:flex-start;gap:4px;">
            <div><span class="badge ${h.action === "PROMOTED" ? "long" : "short"}">${h.action}</span> <span class="muted mono" style="font-size:11px;margin-left:6px;">${h.utc}</span></div>
            <span style="font-size:12px;">${h.message}</span>
          </div>`).join("")
      : `<div class="muted" style="font-size:12px;">No autonomous adjustments logged yet.</div>`;
  } catch (e) {
    document.getElementById("workingList").innerHTML = `<div class="muted">Error loading report: ${e.message}</div>`;
  }
}

async function loadReports(selectRunId = null) {
  const data = await api("/api/reports");
  allReports = data.reports || [];
  const sel = document.getElementById("reportSelect");
  sel.innerHTML = allReports
    .map(r => `<option value="${r.run_id}">${r.run_id} (${r.metrics.total_trades}t · PF ${Number(r.metrics.profit_factor).toFixed(2)})</option>`)
    .join("");
  if (selectRunId) sel.value = selectRunId;
  await renderSelectedReport();
}

async function init() {
  document.querySelectorAll(".nav-item, .mob-tab").forEach(btn => {
    btn.addEventListener("click", () => setView(btn.dataset.view));
  });

  document.querySelectorAll("#symbolPills .pill").forEach(p => {
    p.addEventListener("click", () => {
      document.querySelectorAll("#symbolPills .pill").forEach(x => x.classList.remove("active"));
      p.classList.add("active");
      currentSymbol = p.dataset.symbol;
      connectLiveChart(currentSymbol, currentTf);
    });
  });

  document.querySelectorAll("#tfPills .pill").forEach(p => {
    p.addEventListener("click", () => {
      document.querySelectorAll("#tfPills .pill").forEach(x => x.classList.remove("active"));
      p.classList.add("active");
      currentTf = p.dataset.tf;
      connectLiveChart(currentSymbol, currentTf);
    });
  });

  document.querySelectorAll("#blotterTabs .pill").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#blotterTabs .pill").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      document.querySelectorAll(".blotter-pane").forEach(p => { p.style.display = "none"; });
      document.getElementById(`pane-${btn.dataset.tab}`).style.display = "block";
    });
  });

  document.getElementById("refreshTradesBtn").addEventListener("click", () => loadDerivTrades(true));
  document.getElementById("closeAllTradesBtn").addEventListener("click", async e => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Closing...";
    try {
      await api("/api/deriv/trades/close-all", { method: "POST" });
      await Promise.all([
        loadDerivTrades(true),
        api("/api/deriv/account?refresh=true").then(acc => {
          if (acc && acc.connected) {
            document.getElementById("kpiEquity").textContent = `$${Number(acc.balance).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
          }
        }).catch(() => {}),
      ]);
    } catch (err) {
      alert("Close All failed: " + err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Close All";
    }
  });

  document.getElementById("reportSelect").addEventListener("change", renderSelectedReport);

  const toggleKill = async () => {
    const st = await api("/api/state");
    await api("/api/risk/emergency-stop", { method: "POST", body: JSON.stringify({ active: !st.emergency_stop }) });
    renderState(await api("/api/state"));
  };
  document.getElementById("killSwitchBtn").addEventListener("click", toggleKill);
  document.getElementById("killSwitchBtn2").addEventListener("click", toggleKill);

  document.querySelectorAll(".mode-btn").forEach(b => {
    b.addEventListener("click", async () => {
      await api("/api/mode", { method: "POST", body: JSON.stringify({ mode: b.dataset.mode }) });
      renderState(await api("/api/state"));
    });
  });

  document.getElementById("btnApprove").addEventListener("click", async () => {
    try {
      await api("/api/signal/action", { method: "POST", body: JSON.stringify({ action: "APPROVE" }) });
      const [st, acc] = await Promise.all([
        api("/api/state"),
        api("/api/deriv/account?refresh=true").catch(() => null),
      ]);
      renderState(st);
      if (acc && acc.connected) {
        document.getElementById("kpiEquity").textContent = `$${Number(acc.balance).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
      }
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
    btn.textContent = "Learning & Verifying...";
    try {
      await api("/api/learning/run", { method: "POST" });
      await loadLearningReport();
    } catch (err) {
      alert("Learning cycle error: " + err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Run Learning Cycle Now";
    }
  });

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

  document.getElementById("joinVaultForm").addEventListener("submit", async e => {
    e.preventDefault();
    const btn = document.getElementById("joinSubmitBtn");
    const fb = document.getElementById("joinFeedback");
    btn.disabled = true;
    btn.textContent = "Verifying with Deriv...";
    fb.textContent = "";
    try {
      const res = await api("/api/vault/join", {
        method: "POST",
        body: JSON.stringify({
          invite_code: document.getElementById("joinCode").value,
          name: document.getElementById("joinName").value,
          deriv_pat: document.getElementById("joinPat").value,
          deriv_app_id: document.getElementById("joinAppId").value,
          account_mode: document.getElementById("joinMode").value,
          risk_pct: Number(document.getElementById("joinRisk").value),
        }),
      });
      fb.className = "card-sub pos";
      fb.textContent = `Connected ${res.member.name} (${res.member.account_id} · $${res.member.balance.toFixed(2)} ${res.member.currency})!`;
      document.getElementById("joinVaultForm").reset();
      renderState(await api("/api/state"));
    } catch (err) {
      fb.className = "card-sub neg";
      fb.textContent = "Connection failed: " + err.message;
    } finally {
      btn.disabled = false;
      btn.textContent = "Verify & Connect Account";
    }
  });

  // If opened via an ?invite=LSF-INV-... link, jump directly to Safety & Friends and prefill code
  const urlInvite = new URLSearchParams(location.search).get("invite");
  if (urlInvite) {
    document.getElementById("joinCode").value = urlInvite;
    setView("vault");
  }

  document.getElementById("backtestForm").addEventListener("submit", async e => {
    e.preventDefault();
    const btn = document.getElementById("btRunBtn");
    btn.disabled = true;
    btn.textContent = "Fetching & Running...";
    try {
      const res = await api("/api/backtest/run", {
        method: "POST",
        body: JSON.stringify({
          symbol: document.getElementById("btSymbol").value,
          months: 6,
          balance: 1000,
          entry_mode: document.getElementById("btEntryMode").value,
          min_confluence_score: Number(document.getElementById("btMinScore").value),
          tp2_r: Number(document.getElementById("btTp2").value),
          use_h1_ema_filter: document.getElementById("btEma").checked,
          use_session_filter: document.getElementById("btSession").checked,
        }),
      });
      await loadReports(res.run_id);
    } catch (err) {
      let msg = err.message || "Backtest failed";
      try {
        const parsed = JSON.parse(msg);
        if (parsed && parsed.detail) msg = parsed.detail;
      } catch (_) {}
      alert("Backtest error: " + msg);
    } finally {
      btn.disabled = false;
      btn.textContent = "Run Backtest";
    }
  });

  // Connect live chart FIRST so candles paint immediately without waiting on REST calls
  connectLiveChart(currentSymbol, currentTf);

  const [state, derivAcc] = await Promise.all([
    api("/api/state"),
    api("/api/deriv/account").catch(() => ({ connected: false })),
    loadReports(),
  ]);
  renderState(state);
  if (derivAcc && derivAcc.connected) {
    document.getElementById("kpiEquity").textContent = `$${Number(derivAcc.balance).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    const retEl = document.getElementById("kpiReturn");
    retEl.textContent = `Deriv Demo · ${derivAcc.account_id} (${derivAcc.currency})`;
    retEl.className = "kpi-sub pos";
    const wsPill = document.getElementById("wsStatusPill");
    if (wsPill) wsPill.innerHTML = `<span class="dot"></span><span>Demo ${derivAcc.account_id} · $${Number(derivAcc.balance).toFixed(0)}</span>`;
  }
  document.getElementById("toggleOverlays").addEventListener("change", e => {
    showAnalysisLevels = e.target.checked;
    updateSignalPriceLines();
  });

  const refreshLiveTelemetry = async () => {
    try {
      const sym = encodeURIComponent(currentSymbol);
      const [live, analysis] = await Promise.all([
        api(`/api/live/status?symbol=${sym}`),
        api(`/api/live/analysis?symbol=${sym}`),
      ]);
      latestAnalysis = analysis;
      updateSignalPriceLines();
      if (live.running && live.warmed_up) {
        document.getElementById("sigSymbol").textContent = live.symbol;
        const activeList = (live.active_symbols || [live.symbol]).join(", ");
        const trendTxt = live.h1_bias === "LONG" ? "Going Up" : (live.h1_bias === "SHORT" ? "Going Down" : "Sideways");
        document.getElementById("sigLiq").textContent = `Watching ${live.active_m15_pools} key price zones on ${live.symbol} (Active: ${activeList})`;
        document.getElementById("sigStr").textContent = `Overall 1-Hour Trend: ${trendTxt}`;
        if (analysis.m5_atr != null && (!latestState || !latestState.pending_signal)) {
          document.getElementById("sigFlow").textContent = `Typical 5-min price move: ±${analysis.m5_atr.toFixed(2)} · Auto-Trade Ready`;
        }
      }
      const logRows = analysis.analysis_log || [];
      document.getElementById("analysisTraceBody").innerHTML = logRows.length
        ? logRows.map(ev => `
          <tr class="mono">
            <td>${ev.time}</td>
            <td><span class="badge ${ev.stage === "SIGNAL" ? "long" : ev.stage === "LIQUIDITY" ? "status" : "cyan"}">${ev.symbol ? `${ev.symbol} · ` : ""}${ev.stage}</span></td>
            <td style="font-family:Inter,sans-serif;white-space:normal;min-width:220px;">${ev.message}</td>
          </tr>`).join("")
        : `<tr><td colspan="3" class="muted center">Waiting for live scanner events...</td></tr>`;
    } catch { /* ignore transient poll errors */ }
  };
  refreshLiveTelemetry();
  loadDerivTrades(false);
  setInterval(refreshLiveTelemetry, 10000);
  setInterval(() => loadDerivTrades(false), 15000);

  window.addEventListener("resize", () => {
    if (allReports.length) renderSelectedReport();
  });
}

init();
