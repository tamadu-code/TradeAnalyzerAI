# Autonomous Trade Analyzer AI (L.S.F. Framework) — Saved Plan

> **Saved:** December 7, 2026  
> **Reminder Scheduled:** Monday, December 21, 2026 (2 weeks)  
> **Reference ChatGPT Share:** `https://chatgpt.com/share/6b1702e4-9138-83e9-8c84-e2b3b11f71c7`

---

## Core Goal
Build an **Autonomous Forex & Deriv Synthetic Indices (Volatility 10 Index, etc.) Trading Agent** using the **L.S.F. (Liquidity, Structure, Flow)** framework with **automated trade execution**, strict hardcoded risk guardrails, and an Android/Web remote control dashboard.

---

## Recommended Architecture (Zero-Hallucination Execution)
1. **Live Market Data (No Screenshots for Execution):**
   - Stream live OHLC price candles 24/7 directly from the broker API (not TradingView screenshots).
   - **Deriv Synthetic Indices (`R_10` / V10, V25, V50, V75, V100):** Deriv Official WebSocket API (free, native Demo + Live execution).
   - **Forex & Deriv MT5 CFDs:** MetaTrader 5 (MT5) on a 24/7 Windows VPS or via MetaApi.cloud.
2. **3-Layer Execution Engine (Python Decides & Executes; AI Only Audits):**
   - **Layer 1 — Deterministic Python L.S.F. Engine (₦0 AI cost per scan):** Mathematically detects Equal Highs/Lows & Sweeps (**Liquidity**), BOS/CHoCH (**Structure**), and Displacement/Momentum (**Flow**) on live M5/M15/H1 candles, computing exact Entry, SL, TP1, and TP2.
   - **Layer 2 — Optional AI Supervisor (Low Cost):** Triggered *only* when Layer 1 finds a valid setup (2–5×/day) to check higher-timeframe context, skip high-impact Forex news (NFP/CPI), and return `APPROVE` or `VETO` + explanation.
   - **Layer 3 — Hardcoded Risk Guardian & Kill-Switch (AI Cannot Override):**
     - Fixed **0.5%–1%** risk per trade (lot size calculated from exact SL distance).
     - Mandatory broker-side **Stop Loss & Take Profit** on every trade.
     - **Daily Loss Lock** (e.g., 3%/day auto-pause) & **Max Drawdown Kill-Switch** (8–10%).
     - Max 1 open trade per symbol (duplicate-order guard).
     - **1-Tap Emergency "STOP ALL TRADING"** switch on Android/Web dashboard.

---

## 4-Stage Safe Rollout Plan
1. **Stage 1 — Historical Backtest (1–2 weeks):** Replay 6–12 months of Volatility 10 & EURUSD candles with realistic spreads/fees to verify positive edge before risking real money.
2. **Stage 2 — Live Demo Autonomous Bot (30+ days):** Run 24/7 on a Deriv / MT5 Demo Account with live Telegram/Push trade logs.
3. **Stage 3 — 1-Tap Approval Mode (1–2 weeks):** Phone alerts you on valid L.S.F. setups; tap **Approve** to execute automatically.
4. **Stage 4 — Live Micro-Capital:** Start with small capital (\$50–\$200 at 0.5% risk) with all kill-switches active.

---

## Decisions Ready for When We Resume (Dec 21, 2026)
1. **First target broker & instruments:** Deriv WebSocket API (`Volatility 10`) vs. MT5 (Forex + Deriv CFDs)?
2. **Exact mechanical L.S.F. rules:** Primary timeframes (e.g., H1 bias + M15 liquidity/structure + M5 entry), exact sweep/BOS confirmation criteria, and SL/TP rules.
3. **Personal bot only** vs. **commercial multi-user platform** -> **DECIDED:** Multi-user **invite-only (non-commercial)** bot for owner + closest friends (private invite codes, isolated encrypted broker API keys, per-user risk limits & 1-tap kill-switch; no billing/subscription layer).
