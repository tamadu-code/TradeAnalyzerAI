// Shared zero-dependency technical indicator suite (FreeChart / MT5 style)
// Used by both the Web/PWA terminal and Android's embedded Lightweight Charts WebView.
window.TTAIndicators = (function () {
  function calcEMA(candles, period) {
    if (!candles || candles.length < period) return [];
    const k = 2 / (period + 1);
    let ema = 0;
    for (let i = 0; i < period; i++) ema += Number(candles[i].close);
    ema /= period;
    const out = [{ time: candles[period - 1].time, value: ema }];
    for (let i = period; i < candles.length; i++) {
      ema = Number(candles[i].close) * k + ema * (1 - k);
      out.push({ time: candles[i].time, value: ema });
    }
    return out;
  }

  function calcBollinger(candles, period = 20, mult = 2.0) {
    const upper = [], mid = [], lower = [];
    if (!candles || candles.length < period) return { upper, mid, lower };
    for (let i = period - 1; i < candles.length; i++) {
      let sum = 0;
      for (let j = i - period + 1; j <= i; j++) sum += Number(candles[j].close);
      const mean = sum / period;
      let varSum = 0;
      for (let j = i - period + 1; j <= i; j++) {
        const d = Number(candles[j].close) - mean;
        varSum += d * d;
      }
      const sd = Math.sqrt(varSum / period);
      const t = candles[i].time;
      mid.push({ time: t, value: mean });
      upper.push({ time: t, value: mean + mult * sd });
      lower.push({ time: t, value: mean - mult * sd });
    }
    return { upper, mid, lower };
  }

  function calcSuperTrend(candles, atrPeriod = 10, mult = 3.0) {
    if (!candles || candles.length < atrPeriod + 2) return [];
    const trs = [];
    for (let i = 0; i < candles.length; i++) {
      const h = Number(candles[i].high), l = Number(candles[i].low);
      if (i === 0) {
        trs.push(h - l);
      } else {
        const pc = Number(candles[i - 1].close);
        trs.push(Math.max(h - l, Math.abs(h - pc), Math.abs(l - pc)));
      }
    }
    let atr = 0;
    for (let i = 0; i < atrPeriod; i++) atr += trs[i];
    atr /= atrPeriod;

    let finalUpper = null, finalLower = null, dir = 1;
    const out = [];
    for (let i = atrPeriod; i < candles.length; i++) {
      atr = (atr * (atrPeriod - 1) + trs[i]) / atrPeriod;
      const c = candles[i];
      const pc = Number(candles[i - 1].close);
      const hl2 = (Number(c.high) + Number(c.low)) * 0.5;
      const basicUpper = hl2 + mult * atr;
      const basicLower = hl2 - mult * atr;

      if (finalUpper === null) {
        finalUpper = basicUpper;
        finalLower = basicLower;
        dir = Number(c.close) >= hl2 ? 1 : -1;
      } else {
        if (basicUpper < finalUpper || pc > finalUpper) finalUpper = basicUpper;
        if (basicLower > finalLower || pc < finalLower) finalLower = basicLower;
        if (dir === 1 && Number(c.close) < finalLower) dir = -1;
        else if (dir === -1 && Number(c.close) > finalUpper) dir = 1;
      }
      out.push({
        time: c.time,
        value: dir === 1 ? finalLower : finalUpper,
        color: dir === 1 ? "#26A69A" : "#F23645",
      });
    }
    return out;
  }

  function calcRSI(candles, period = 14) {
    if (!candles || candles.length <= period) return [];
    let avgGain = 0, avgLoss = 0;
    for (let i = 1; i <= period; i++) {
      const diff = Number(candles[i].close) - Number(candles[i - 1].close);
      if (diff >= 0) avgGain += diff;
      else avgLoss -= diff;
    }
    avgGain /= period;
    avgLoss /= period;
    const out = [];
    // Leading whitespace points keep oscChart logical bar indices 1:1 aligned with main candlestick chart
    for (let i = 0; i < period; i++) out.push({ time: candles[i].time });
    const rs0 = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
    out.push({ time: candles[period].time, value: rs0 });
    for (let i = period + 1; i < candles.length; i++) {
      const diff = Number(candles[i].close) - Number(candles[i - 1].close);
      const gain = diff > 0 ? diff : 0;
      const loss = diff < 0 ? -diff : 0;
      avgGain = (avgGain * (period - 1) + gain) / period;
      avgLoss = (avgLoss * (period - 1) + loss) / period;
      const rsi = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
      out.push({ time: candles[i].time, value: rsi });
    }
    return out;
  }

  function calcMACD(candles, fast = 12, slow = 26, sigPeriod = 9) {
    const macd = [], signal = [], hist = [];
    if (!candles || candles.length < slow + sigPeriod) return { macd, signal, hist };
    const kF = 2 / (fast + 1), kS = 2 / (slow + 1), kSig = 2 / (sigPeriod + 1);
    let emaF = Number(candles[0].close), emaS = Number(candles[0].close);
    let sigEma = null;
    const rawMacd = [];
    for (let i = 0; i < candles.length; i++) {
      const cl = Number(candles[i].close);
      emaF = i === 0 ? cl : cl * kF + emaF * (1 - kF);
      emaS = i === 0 ? cl : cl * kS + emaS * (1 - kS);
      if (i >= slow - 1) {
        const m = emaF - emaS;
        rawMacd.push({ time: candles[i].time, value: m });
      }
    }
    const leadCount = slow + sigPeriod - 2;
    for (let i = 0; i < leadCount && i < candles.length; i++) {
      const ws = { time: candles[i].time };
      macd.push(ws);
      signal.push(ws);
      hist.push(ws);
    }
    for (let i = 0; i < rawMacd.length; i++) {
      const m = rawMacd[i].value;
      const t = rawMacd[i].time;
      if (i < sigPeriod - 1) continue;
      if (sigEma === null) {
        let sum = 0;
        for (let j = i - sigPeriod + 1; j <= i; j++) sum += rawMacd[j].value;
        sigEma = sum / sigPeriod;
      } else {
        sigEma = m * kSig + sigEma * (1 - kSig);
      }
      const h = m - sigEma;
      macd.push({ time: t, value: m });
      signal.push({ time: t, value: sigEma });
      hist.push({
        time: t,
        value: h,
        color: h >= 0 ? "rgba(38,166,154,0.72)" : "rgba(242,54,69,0.72)",
      });
    }
    return { macd, signal, hist };
  }

  function strategyIndicatorsFor(primaryStrategy, secondaryStrategy) {
    const base = { tl: false, ema: false, bb: false, st: false, rsi: false, macd: false, zones: false };
    const names = [];
    const applyOne = (strat, isPrimary) => {
      const s = String(strat || "").trim().toLowerCase();
      if (!s) return;
      if (s === "mt5_trendline") {
        base.tl = true; base.ema = true;
        names.push("Trendlines");
      } else if (s === "mt5_mean_reversion") {
        base.bb = true;
        if (isPrimary || !base.macd) base.rsi = true;
        names.push("BB + RSI");
      } else if (s === "mt5_squeeze_macd") {
        base.bb = true; base.ema = true;
        if (isPrimary || !base.rsi) { base.macd = true; if (isPrimary) base.rsi = false; }
        names.push("Squeeze + MACD");
      } else if (s === "mt5_supertrend") {
        base.st = true; base.ema = true;
        names.push("SuperTrend");
      } else if (s === "h4_breakout_retest") {
        base.zones = true; base.ema = true; base.st = true;
        names.push("H4 Breakout");
      } else if (s === "forex_trend_pullback") {
        base.ema = true; base.st = true;
        names.push("Trend Pullback");
      } else if (s === "forex_asian_breakout") {
        base.zones = true; base.ema = true;
        names.push("Asian Breakout");
      } else if (s === "lsf") {
        base.zones = true; base.ema = true;
        names.push("Smart Money Zones");
      }
    };
    applyOne(primaryStrategy, true);
    if (secondaryStrategy && String(secondaryStrategy) !== String(primaryStrategy)) {
      applyOne(secondaryStrategy, false);
    }
    if (String(primaryStrategy || "").trim().toLowerCase() === "ai_engine") {
      return { flags: base, label: "Clean Chart" };
    }
    if (!Object.values(base).some(Boolean)) {
      base.tl = true; base.ema = true;
      names.push("Default");
    }
    return { flags: base, label: names.join(" + ") };
  }

  return { calcEMA, calcBollinger, calcSuperTrend, calcRSI, calcMACD, strategyIndicatorsFor };
})();
