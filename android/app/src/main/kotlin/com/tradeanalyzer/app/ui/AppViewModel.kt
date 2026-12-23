package com.tradeanalyzer.app.ui

import android.app.Application
import android.content.Context
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.tradeanalyzer.app.data.AccountSummary
import com.tradeanalyzer.app.data.CandlePoint
import com.tradeanalyzer.app.data.ClosedTrade
import com.tradeanalyzer.app.data.InviteItem
import com.tradeanalyzer.app.data.JournalEntry
import com.tradeanalyzer.app.data.LearningReport
import com.tradeanalyzer.app.data.OpenTrade
import com.tradeanalyzer.app.data.PendingSignalItem
import com.tradeanalyzer.app.data.PlainEnglish
import com.tradeanalyzer.app.data.ScannerInfo
import com.tradeanalyzer.app.data.SimTradeEvent
import com.tradeanalyzer.app.data.SimulationProgress
import com.tradeanalyzer.app.data.TradeApiClient
import com.tradeanalyzer.app.data.UserProfile
import com.tradeanalyzer.app.ui.theme.ThemeMode
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

data class AppUiState(
    val initializing: Boolean = true,
    val themeMode: ThemeMode = ThemeMode.AUTO,
    val hasOwner: Boolean = true,
    val authenticated: Boolean = false,
    val user: UserProfile? = null,
    val authError: String? = null,
    val authBusy: Boolean = false,

    val emergencyStop: Boolean = false,
    val executionMode: String = "Demo Autonomous",
    val tradingAccountMode: String = "demo",
    val account: AccountSummary = AccountSummary(connected = false),
    val selectedSymbol: String = "cryBTCUSD",
    val selectedTimeframe: String = "M5",
    val candles: List<CandlePoint> = emptyList(),
    val scanners: Map<String, ScannerInfo> = emptyMap(),
    val openTrades: List<OpenTrade> = emptyList(),
    val closedTrades: List<ClosedTrade> = emptyList(),
    val pendingSignals: List<PendingSignalItem> = emptyList(),

    val learning: LearningReport? = null,
    val learningBusy: Boolean = false,
    val journal: List<JournalEntry> = emptyList(),

    val simulation: SimulationProgress = SimulationProgress(),

    val members: List<UserProfile> = emptyList(),
    val invites: List<InviteItem> = emptyList(),
    val bannerMessage: String? = null,
)

class AppViewModel(application: Application) : AndroidViewModel(application) {
    private val prefs = application.getSharedPreferences("tta_prefs", Context.MODE_PRIVATE)
    val api = TradeApiClient(application)

    private val _ui = MutableStateFlow(
        AppUiState(themeMode = loadThemeMode())
    )
    val ui: StateFlow<AppUiState> = _ui.asStateFlow()

    private var pollJob: Job? = null

    init {
        bootstrap()
    }

    private fun loadThemeMode(): ThemeMode {
        val raw = prefs.getString("theme_mode", ThemeMode.AUTO.name)
        return runCatching { ThemeMode.valueOf(raw ?: "AUTO") }.getOrDefault(ThemeMode.AUTO)
    }

    fun setThemeMode(mode: ThemeMode) {
        prefs.edit().putString("theme_mode", mode.name).apply()
        _ui.update { it.copy(themeMode = mode) }
    }

    fun cycleThemeMode() {
        val next = when (_ui.value.themeMode) {
            ThemeMode.AUTO -> ThemeMode.LIGHT
            ThemeMode.LIGHT -> ThemeMode.DARK
            ThemeMode.DARK -> ThemeMode.AUTO
        }
        setThemeMode(next)
    }

    fun clearBanner() {
        _ui.update { it.copy(bannerMessage = null) }
    }

    fun bootstrap() {
        viewModelScope.launch {
            _ui.update { it.copy(initializing = true, authError = null) }
            try {
                val me = api.getAuthMe()
                _ui.update {
                    it.copy(
                        initializing = false,
                        hasOwner = me.hasOwner,
                        authenticated = me.authenticated,
                        user = me.user,
                    )
                }
                if (me.authenticated) {
                    refreshDashboard(forceRefresh = true)
                    startPolling()
                }
            } catch (e: Exception) {
                _ui.update {
                    it.copy(
                        initializing = false,
                        authError = "Could not reach TradeAnalyzerAI server: ${e.message}",
                    )
                }
            }
        }
    }

    fun setupOwner(name: String, email: String, password: String) {
        viewModelScope.launch {
            _ui.update { it.copy(authBusy = true, authError = null) }
            try {
                val u = api.setupOwner(name.trim(), email.trim(), password)
                _ui.update { it.copy(authBusy = false, hasOwner = true, authenticated = true, user = u) }
                refreshDashboard(forceRefresh = true)
                startPolling()
            } catch (e: Exception) {
                _ui.update { it.copy(authBusy = false, authError = e.message) }
            }
        }
    }

    fun login(email: String, password: String) {
        viewModelScope.launch {
            _ui.update { it.copy(authBusy = true, authError = null) }
            try {
                val u = api.login(email.trim(), password)
                _ui.update { it.copy(authBusy = false, authenticated = true, user = u) }
                refreshDashboard(forceRefresh = true)
                startPolling()
            } catch (e: Exception) {
                _ui.update { it.copy(authBusy = false, authError = e.message) }
            }
        }
    }

    fun registerFriend(
        inviteCode: String,
        name: String,
        email: String,
        password: String,
        riskPct: Double,
        accountMode: String,
        pat: String,
        appId: String,
    ) {
        viewModelScope.launch {
            _ui.update { it.copy(authBusy = true, authError = null) }
            try {
                val u = api.registerFriend(
                    inviteCode = inviteCode.trim(),
                    name = name.trim(),
                    email = email.trim(),
                    password = password,
                    riskPct = riskPct,
                    accountMode = accountMode,
                    derivPat = pat.trim(),
                    derivAppId = appId.trim(),
                )
                _ui.update { it.copy(authBusy = false, authenticated = true, user = u) }
                refreshDashboard(forceRefresh = true)
                startPolling()
            } catch (e: Exception) {
                _ui.update { it.copy(authBusy = false, authError = e.message) }
            }
        }
    }

    fun logout() {
        pollJob?.cancel()
        viewModelScope.launch {
            runCatching { api.logout() }
            _ui.update {
                it.copy(
                    authenticated = false,
                    user = null,
                    openTrades = emptyList(),
                    closedTrades = emptyList(),
                    members = emptyList(),
                    invites = emptyList(),
                )
            }
        }
    }

    private fun startPolling() {
        pollJob?.cancel()
        pollJob = viewModelScope.launch {
            while (isActive) {
                delay(15_000)
                if (_ui.value.authenticated) {
                    refreshDashboard(forceRefresh = false)
                }
            }
        }
    }

    fun selectSymbol(symbol: String) {
        _ui.update { it.copy(selectedSymbol = symbol) }
        viewModelScope.launch {
            runCatching { api.getCandles(symbol, 200) }.onSuccess { bars ->
                _ui.update { it.copy(candles = bars) }
            }
        }
    }

    fun selectTimeframe(tf: String) {
        _ui.update { it.copy(selectedTimeframe = tf) }
    }

    fun refreshDashboard(forceRefresh: Boolean = false) {
        viewModelScope.launch {
            val sym = _ui.value.selectedSymbol
            if (forceRefresh) {
                runCatching { api.getAuthMe() }.onSuccess { me ->
                    if (me.user != null) {
                        _ui.update { it.copy(user = me.user) }
                    }
                }
            }
            runCatching { api.getState() }.onSuccess { (stop, mode, lists) ->
                _ui.update {
                    it.copy(
                        emergencyStop = stop,
                        executionMode = mode,
                        members = lists.first,
                        invites = lists.second,
                    )
                }
            }
            runCatching { api.getTradingAccountMode() }.onSuccess { tm ->
                _ui.update { it.copy(tradingAccountMode = tm) }
            }
            runCatching { api.getMyAccount(forceRefresh) }.onSuccess { acc ->
                _ui.update { prev ->
                    if (!acc.connected && prev.account.connected && !forceRefresh && acc.reason != null) {
                        prev
                    } else {
                        prev.copy(account = acc)
                    }
                }
            }
            runCatching { api.getMyTrades(forceRefresh) }.onSuccess { (open, closed) ->
                _ui.update { it.copy(openTrades = open, closedTrades = closed) }
            }
            runCatching { api.getLiveScanners(sym) }.onSuccess { sc ->
                _ui.update { it.copy(scanners = sc) }
            }
            runCatching { api.getMyPendingSignals() }.onSuccess { pending ->
                _ui.update { it.copy(pendingSignals = pending) }
            }
            val isOwnerUser = _ui.value.user?.isOwner == true
            if (isOwnerUser) {
                runCatching { api.getBotJournal(sym) }.onSuccess { logs ->
                    if (logs.isNotEmpty() || forceRefresh) {
                        _ui.update { it.copy(journal = logs) }
                    }
                }
            }
            runCatching { api.getCandles(sym, 200) }.onSuccess { bars ->
                _ui.update { it.copy(candles = bars) }
            }
            if (isOwnerUser && (_ui.value.learning == null || forceRefresh)) {
                runCatching { api.getLearningReport() }.onSuccess { rep ->
                    _ui.update { it.copy(learning = rep, learningBusy = rep.running) }
                    if (rep.running) startLearningPolling()
                }
            }
        }
    }

    fun togglePauseOrStop() {
        viewModelScope.launch {
            val u = _ui.value.user ?: return@launch
            try {
                if (u.isOwner) {
                    val next = api.toggleEmergencyStop(!_ui.value.emergencyStop)
                    _ui.update {
                        it.copy(
                            emergencyStop = next,
                            bannerMessage = if (next) "Emergency Stop ON — all trading paused." else "Trading resumed.",
                        )
                    }
                } else {
                    val updated = api.updateMySettings(active = !u.active)
                    _ui.update {
                        it.copy(
                            user = updated,
                            bannerMessage = if (updated.active) "Your personal bot is ACTIVE." else "Your personal bot is PAUSED.",
                        )
                    }
                }
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Could not update pause state: ${e.message}") }
            }
        }
    }

    fun switchTradingAccountMode(mode: String, confirmReal: Boolean) {
        viewModelScope.launch {
            try {
                val res = api.setTradingAccountMode(mode, confirmReal)
                _ui.update {
                    it.copy(
                        tradingAccountMode = res,
                        bannerMessage = if (res == "real") "Switched to REAL MONEY account!" else "Switched to Practice (Demo) account.",
                    )
                }
                refreshDashboard(forceRefresh = true)
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Could not switch account: ${e.message}") }
            }
        }
    }

    fun toggleOwnerMode() {
        viewModelScope.launch {
            val u = _ui.value.user
            val curMode = if (u?.isOwner == true) _ui.value.executionMode else (u?.executionMode ?: "Demo Autonomous")
            val nextMode = if (curMode == "Demo Autonomous") "1-Tap Approval" else "Demo Autonomous"
            try {
                val updated = api.updateMySettings(executionMode = nextMode)
                _ui.update {
                    it.copy(
                        user = updated,
                        executionMode = if (updated.isOwner) nextMode else it.executionMode,
                        bannerMessage = if (nextMode == "1-Tap Approval") {
                            "Switched to Ask Me First — bot will request your approval before entering."
                        } else {
                            "Switched to Auto-Trade ON."
                        },
                    )
                }
                refreshDashboard(forceRefresh = false)
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Could not switch mode: ${e.message}") }
            }
        }
    }

    fun actOnPendingSignal(signalId: String, action: String) {
        viewModelScope.launch {
            try {
                api.actOnPendingSignal(signalId, action)
                _ui.update {
                    it.copy(
                        bannerMessage = if (action.equals("APPROVE", ignoreCase = true)) {
                            "Trade approved and placed on your Deriv account!"
                        } else {
                            "Trade skipped."
                        },
                    )
                }
                refreshDashboard(forceRefresh = true)
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = e.message ?: "Approval could not be completed.") }
                refreshDashboard(forceRefresh = false)
            }
        }
    }

    fun closeTrade(contractId: Long) {
        viewModelScope.launch {
            try {
                api.closeTrade(contractId)
                _ui.update { it.copy(bannerMessage = "Closed trade #$contractId.") }
                refreshDashboard(forceRefresh = true)
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Close failed: ${e.message}") }
            }
        }
    }

    private var learnPollJob: Job? = null

    fun loadLearning() {
        viewModelScope.launch {
            runCatching { api.getLearningReport() }.onSuccess { rep ->
                _ui.update { it.copy(learning = rep, learningBusy = rep.running) }
                if (rep.running) startLearningPolling()
            }
        }
    }

    fun loadJournal() {
        viewModelScope.launch {
            val sym = _ui.value.selectedSymbol
            runCatching { api.getBotJournal(sym) }.onSuccess { logs ->
                _ui.update { it.copy(journal = logs) }
            }
        }
    }

    private fun startLearningPolling() {
        if (learnPollJob?.isActive == true) return
        learnPollJob = viewModelScope.launch {
            while (isActive) {
                delay(5_000)
                val rep = runCatching { api.getLearningReport() }.getOrNull() ?: continue
                _ui.update { it.copy(learning = rep, learningBusy = rep.running) }
                if (!rep.running) {
                    _ui.update { it.copy(bannerMessage = "Autonomous learning cycle complete!") }
                    break
                }
            }
        }
    }

    fun runLearningCycle() {
        viewModelScope.launch {
            _ui.update { it.copy(learningBusy = true) }
            try {
                api.runLearningNow()
                val rep = api.getLearningReport()
                _ui.update {
                    it.copy(
                        learning = rep,
                        learningBusy = rep.running,
                        bannerMessage = "Learning started in cloud — safe to close the app!",
                    )
                }
                if (rep.running) startLearningPolling()
            } catch (e: Exception) {
                _ui.update { it.copy(learningBusy = false, bannerMessage = "Learning error: ${e.message}") }
            }
        }
    }

    fun saveMySettings(riskPct: Double, riskMode: String, riskUsd: Double, targetRr: Double, telegramId: String) {
        viewModelScope.launch {
            try {
                val cleanRr = targetRr.coerceIn(1.5, 4.0)
                val updated = api.updateMySettings(
                    riskPct = riskPct,
                    riskMode = riskMode,
                    riskUsd = if (riskMode == "fixed_usd") riskUsd else 0.0,
                    targetRr = cleanRr,
                    telegramChatId = telegramId,
                )
                val rrTxt = "1:${"%.1f".format(updated.targetRr).removeSuffix(".0")}"
                val summary = if (updated.riskMode == "fixed_usd" && updated.riskUsd > 0.0) {
                    "Saved! Fixed $${"%.2f".format(updated.riskUsd)}/trade · Target $rrTxt."
                } else {
                    "Saved! Risk ${updated.riskPct}%/trade · Target $rrTxt."
                }
                _ui.update { it.copy(user = updated, bannerMessage = summary) }
                refreshDashboard(forceRefresh = true)
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Could not save: ${e.message}") }
            }
        }
    }

    fun connectBroker(pat: String, appId: String, mode: String) {
        viewModelScope.launch {
            try {
                val updated = api.connectMyBroker(pat.trim(), appId.trim(), mode)
                _ui.update { it.copy(user = updated, bannerMessage = "Connected Deriv ${updated.derivAccountId}!") }
                refreshDashboard(forceRefresh = true)
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Broker error: ${e.message}") }
            }
        }
    }

    fun startDerivOAuth(mode: String, onLaunchUrl: (String) -> Unit) {
        viewModelScope.launch {
            try {
                val url = api.startDerivOAuth(mode)
                onLaunchUrl(url)
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Could not start Deriv login: ${e.message}") }
            }
        }
    }

    fun startTelegramLink(onLaunchUrl: (String) -> Unit) {
        viewModelScope.launch {
            try {
                val url = api.startTelegramLink()
                onLaunchUrl(url)
                _ui.update { it.copy(bannerMessage = "Tap START in Telegram to finish linking alerts!") }
                // Poll briefly so badge flips to CONNECTED automatically when user returns from Telegram
                repeat(15) {
                    delay(3_000)
                    val me = runCatching { api.getAuthMe() }.getOrNull()
                    if (me?.user != null && !me.user.telegramChatId.isNullOrBlank()) {
                        _ui.update {
                            it.copy(
                                user = me.user,
                                bannerMessage = "Telegram alerts connected! Tap 'Send Test Alert' to verify.",
                            )
                        }
                        return@launch
                    }
                }
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Telegram connect error: ${e.message}") }
            }
        }
    }

    fun sendTelegramTest() {
        viewModelScope.launch {
            try {
                api.sendTelegramTest()
                _ui.update { it.copy(bannerMessage = "Test alert sent! Check your Telegram.") }
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Test failed: ${e.message}") }
            }
        }
    }

    fun disconnectTelegram() {
        viewModelScope.launch {
            try {
                val updated = api.disconnectTelegram()
                _ui.update { it.copy(user = updated, bannerMessage = "Telegram alerts disconnected.") }
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Disconnect failed: ${e.message}") }
            }
        }
    }

    fun onOAuthDeepLinkReturned(status: String?, account: String?) {
        viewModelScope.launch {
            if (status == "connected") {
                runCatching { api.getAuthMe() }.onSuccess { me ->
                    if (me.user != null) {
                        _ui.update { it.copy(user = me.user) }
                    }
                }
                refreshDashboard(forceRefresh = true)
                _ui.update {
                    it.copy(
                        bannerMessage = "Connected Deriv ${account.orEmpty().ifBlank { "account" }} via 1-Click OAuth!",
                    )
                }
            } else if (status == "cancelled") {
                _ui.update { it.copy(bannerMessage = "Deriv sign-in cancelled.") }
            } else if (status == "error") {
                _ui.update { it.copy(bannerMessage = "Could not verify Deriv sign-in. Try again.") }
            }
        }
    }

    fun generateInvite(onCreated: (String) -> Unit) {
        viewModelScope.launch {
            try {
                val inv = api.generateInvite()
                refreshDashboard(false)
                val link = "${api.baseUrl}/?invite=${inv.code}"
                _ui.update { it.copy(bannerMessage = "Invite ready: ${inv.code}") }
                onCreated(link)
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Invite failed: ${e.message}") }
            }
        }
    }

    fun toggleMember(memberId: String) {
        viewModelScope.launch {
            runCatching { api.toggleMember(memberId) }.onSuccess {
                refreshDashboard(false)
            }
        }
    }

    fun runLiveSimulation(
        symbol: String,
        strategy: String = "auto",
        entryMode: String,
        tp2R: Double,
        useTrend: Boolean,
    ) {
        viewModelScope.launch {
            _ui.update {
                it.copy(
                    simulation = SimulationProgress(
                        running = true,
                        pct = 2f,
                        message = "Starting 6-month replay for ${PlainEnglish.marketName(symbol)}...",
                        equityCurve = listOf(1000.0),
                    )
                )
            }
            try {
                api.streamBacktest(symbol, strategy, entryMode, tp2R, useTrend) { ev ->
                    when (ev.optString("type")) {
                        "status" -> _ui.update { st ->
                            st.copy(
                                simulation = st.simulation.copy(
                                    pct = ev.optDouble("pct", 5.0).toFloat(),
                                    message = ev.optString("message"),
                                )
                            )
                        }
                        "progress" -> {
                            val eq = ev.optDouble("equity", 1000.0)
                            val lt = ev.optJSONObject("latest_trade")
                            val newTrade = lt?.let {
                                SimTradeEvent(
                                    tradeId = it.optInt("trade_id"),
                                    date = it.optString("date"),
                                    direction = it.optString("direction"),
                                    exitReason = it.optString("exit_reason"),
                                    pnl = it.optDouble("pnl"),
                                )
                            }
                            _ui.update { st ->
                                val prev = st.simulation
                                val tradesList = if (newTrade != null) {
                                    (listOf(newTrade) + prev.recentTrades).take(12)
                                } else prev.recentTrades
                                st.copy(
                                    simulation = prev.copy(
                                        pct = ev.optDouble("pct", prev.pct.toDouble()).toFloat(),
                                        message = "Replaying ${ev.optString("current_date")} · ${ev.optInt("bars_done")} / ${ev.optInt("total_bars")} bars",
                                        equity = eq,
                                        netPnl = ev.optDouble("net_pnl", 0.0),
                                        trades = ev.optInt("trades", 0),
                                        wins = ev.optInt("wins", 0),
                                        losses = ev.optInt("losses", 0),
                                        winRatePct = ev.optDouble("win_rate_pct", 0.0),
                                        equityCurve = (prev.equityCurve + eq).takeLast(120),
                                        recentTrades = tradesList,
                                    )
                                )
                            }
                        }
                        "complete" -> {
                            val m = ev.optJSONObject("metrics")
                            val pnl = m?.optDouble("net_pnl") ?: _ui.value.simulation.netPnl
                            val tr = m?.optInt("total_trades") ?: _ui.value.simulation.trades
                            val wr = m?.optDouble("win_rate_pct") ?: _ui.value.simulation.winRatePct
                            val pf = m?.optDouble("profit_factor") ?: 0.0
                            val summary = if (pnl >= 0) {
                                "Finished! Made +$${"%.2f".format(pnl)} across $tr trades (${"%.1f".format(wr)}% wins · Score ${"%.2f".format(pf)})"
                            } else {
                                "Finished — lost $${"%.2f".format(-pnl)} across $tr trades (${"%.1f".format(wr)}% wins · Score ${"%.2f".format(pf)})"
                            }
                            _ui.update { st ->
                                st.copy(
                                    simulation = st.simulation.copy(
                                        running = false,
                                        finished = true,
                                        pct = 100f,
                                        message = summary,
                                    )
                                )
                            }
                        }
                        "error" -> _ui.update { st ->
                            st.copy(
                                simulation = st.simulation.copy(
                                    running = false,
                                    error = ev.optString("message", "Simulation error"),
                                )
                            )
                        }
                    }
                }
            } catch (e: Exception) {
                _ui.update { st ->
                    st.copy(simulation = st.simulation.copy(running = false, error = e.message))
                }
            }
        }
    }
}
