package com.tradeanalyzer.app.ui

import android.app.Application
import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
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
import com.tradeanalyzer.app.data.ProOffer
import com.tradeanalyzer.app.data.ProtectionStyleConfig
import com.tradeanalyzer.app.data.ScalpLabStatus
import com.tradeanalyzer.app.data.ScannerInfo
import com.tradeanalyzer.app.data.SimTradeEvent
import com.tradeanalyzer.app.data.SimulationProgress
import com.tradeanalyzer.app.data.TradeApiClient
import com.tradeanalyzer.app.data.UserProfile
import com.tradeanalyzer.app.ui.theme.ThemeMode
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.WebSocket
import org.json.JSONArray
import org.json.JSONObject

data class AppUiState(
    val initializing: Boolean = true,
    val themeMode: ThemeMode = ThemeMode.AUTO,
    val isOffline: Boolean = false,
    val lastSyncedAtMs: Long = 0L,
    val openSignup: Boolean = false,
    val derivSignupUrl: String = "https://deriv.com/signup/",
    val proOffer: ProOffer = ProOffer(),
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
    val selectedTimeframe: String = "M15",
    val candles: List<CandlePoint> = emptyList(),
    val scanners: Map<String, ScannerInfo> = emptyMap(),
    val openTrades: List<OpenTrade> = emptyList(),
    val closedTrades: List<ClosedTrade> = emptyList(),
    val pendingSignals: List<PendingSignalItem> = emptyList(),

    val learning: LearningReport? = null,
    val learningBusy: Boolean = false,
    val scalpStatus: ScalpLabStatus? = null,
    val scalpBusy: Boolean = false,
    val journal: List<JournalEntry> = emptyList(),

    val simulation: SimulationProgress = SimulationProgress(),

    val members: List<UserProfile> = emptyList(),
    val invites: List<InviteItem> = emptyList(),
    val protectionStyle: ProtectionStyleConfig = ProtectionStyleConfig(),
    val ownerViewMode: String = "",
    val workspaceMode: String = "day", // "day" | "scalp"
    val bannerMessage: String? = null,
)

class AppViewModel(application: Application) : AndroidViewModel(application) {
    private val prefs = application.getSharedPreferences("tta_prefs", Context.MODE_PRIVATE)
    private val cachePrefs = application.getSharedPreferences("tta_offline_cache", Context.MODE_PRIVATE)
    private val connectivityManager =
        application.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
    val api = TradeApiClient(application)

    private val _ui = MutableStateFlow(
        AppUiState(
            themeMode = ThemeMode.AUTO,
            isOffline = !checkNetworkAvailable(),
            lastSyncedAtMs = cachePrefs.getLong("last_synced_ms", 0L),
            ownerViewMode = prefs.getString("owner_view_mode", "") ?: "",
            workspaceMode = if (prefs.getString("workspace_mode", "day") == "scalp") "scalp" else "day",
            selectedSymbol = prefs.getString("last_symbol", "cryBTCUSD") ?: "cryBTCUSD",
            selectedTimeframe = prefs.getString("last_tf", "M15") ?: "M15",
        )
    )
    val ui: StateFlow<AppUiState> = _ui.asStateFlow()

    private var pollJob: Job? = null
    private var viewSwitchJob: Job? = null
    private var quotesWs: WebSocket? = null
    private var quotesReconnectJob: Job? = null
    private var networkCallbackRegistered = false
    private var tfManualOverride = prefs.contains("last_tf")
    private val accountCacheByMode = mutableMapOf<String, AccountSummary>()
    private val tradesCacheByMode = mutableMapOf<String, Pair<List<OpenTrade>, List<ClosedTrade>>>()
    private var prewarmedOtherMode = false

    private val networkCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            val wasOffline = _ui.value.isOffline
            _ui.update { it.copy(isOffline = false) }
            if (wasOffline) {
                if (_ui.value.authenticated) {
                    refreshDashboard(forceRefresh = true)
                } else {
                    bootstrap()
                }
            }
        }

        override fun onLost(network: Network) {
            val stillUp = checkNetworkAvailable()
            _ui.update { it.copy(isOffline = !stillUp) }
        }
    }

    init {
        try {
            connectivityManager.registerDefaultNetworkCallback(networkCallback)
            networkCallbackRegistered = true
        } catch (_: Exception) {
        }
        bootstrap()
    }

    override fun onCleared() {
        super.onCleared()
        quotesReconnectJob?.cancel()
        runCatching { quotesWs?.close(1000, "cleared") }
        quotesWs = null
        if (networkCallbackRegistered) {
            runCatching { connectivityManager.unregisterNetworkCallback(networkCallback) }
        }
    }

    private fun checkNetworkAvailable(): Boolean {
        return try {
            val net = connectivityManager.activeNetwork ?: return false
            val caps = connectivityManager.getNetworkCapabilities(net) ?: return false
            caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
        } catch (_: Exception) {
            true
        }
    }

    private fun saveOfflineCache(
        user: UserProfile? = _ui.value.user,
        account: AccountSummary = _ui.value.account,
        openTrades: List<OpenTrade> = _ui.value.openTrades,
        closedTrades: List<ClosedTrade> = _ui.value.closedTrades,
    ) {
        try {
            val ed = cachePrefs.edit()
            if (user != null) {
                ed.putString(
                    "user_json",
                    JSONObject()
                        .put("id", user.id)
                        .put("email", user.email)
                        .put("name", user.name)
                        .put("role", user.role)
                        .put("active", user.active)
                        .put("risk_pct", user.riskPct)
                        .put("execution_mode", user.executionMode)
                        .put("account_mode", user.accountMode)
                        .put("deriv_account_id", user.derivAccountId ?: "")
                        .put("deriv_currency", user.derivCurrency)
                        .put("deriv_balance", user.derivBalance)
                        .put("broker_connected", user.brokerConnected)
                        .put("telegram_chat_id", user.telegramChatId ?: "")
                        .put("risk_mode", user.riskMode)
                        .put("risk_usd", user.riskUsd)
                        .put("target_rr", user.targetRr)
                        .toString()
                )
            }
            if (account.connected) {
                ed.putString(
                    "account_json",
                    JSONObject()
                        .put("connected", true)
                        .put("account_id", account.accountId)
                        .put("account_type", account.accountType)
                        .put("currency", account.currency)
                        .put("balance", account.balance)
                        .put("is_practice_wallet", account.isPracticeWallet)
                        .put("deriv_signup_url", account.derivSignupUrl)
                        .toString()
                )
            }
            val openArr = JSONArray()
            openTrades.take(15).forEach { t ->
                openArr.put(
                    JSONObject()
                        .put("contract_id", t.contractId)
                        .put("symbol", t.symbol)
                        .put("contract_type", t.contractType)
                        .put("buy_price", t.buyPrice)
                        .put("entry_spot", t.entrySpot ?: JSONObject.NULL)
                        .put("current_spot", t.currentSpot ?: JSONObject.NULL)
                        .put("profit", t.profit)
                        .put("profit_pct", t.profitPct)
                        .put("trailing_active", t.trailingActive)
                        .put("trailing_floor_usd", t.trailingFloorUsd ?: JSONObject.NULL)
                        .put("trailing_peak_usd", t.trailingPeakUsd ?: JSONObject.NULL)
                )
            }
            ed.putString("open_trades_json", openArr.toString())
            val closedArr = JSONArray()
            closedTrades.take(30).forEach { c ->
                closedArr.put(
                    JSONObject()
                        .put("contract_id", c.contractId)
                        .put("shortcode", c.shortcode)
                        .put("buy_price", c.buyPrice)
                        .put("sell_price", c.sellPrice)
                        .put("profit", c.profit)
                        .put("sell_time", c.sellTime)
                )
            }
            ed.putString("closed_trades_json", closedArr.toString())
            val nowMs = System.currentTimeMillis()
            ed.putLong("last_synced_ms", nowMs)
            ed.apply()
            _ui.update { it.copy(lastSyncedAtMs = nowMs) }
        } catch (_: Exception) {
        }
    }

    private fun loadCachedUser(): UserProfile? {
        val raw = cachePrefs.getString("user_json", null) ?: return null
        return runCatching {
            val j = JSONObject(raw)
            UserProfile(
                id = j.optString("id"),
                email = j.optString("email"),
                name = j.optString("name"),
                role = j.optString("role", "friend"),
                active = j.optBoolean("active", true),
                riskPct = j.optDouble("risk_pct", 0.5),
                executionMode = j.optString("execution_mode", "Demo Autonomous"),
                accountMode = j.optString("account_mode", "demo"),
                derivAccountId = j.optString("deriv_account_id").ifBlank { null },
                derivCurrency = j.optString("deriv_currency", "USD"),
                derivBalance = j.optDouble("deriv_balance", 0.0),
                brokerConnected = j.optBoolean("broker_connected", false),
                telegramChatId = j.optString("telegram_chat_id").ifBlank { null },
                riskMode = j.optString("risk_mode", "pct"),
                riskUsd = j.optDouble("risk_usd", 0.0),
                targetRr = j.optDouble("target_rr", 2.0),
            )
        }.getOrNull()
    }

    private fun hydrateOfflineSnapshot() {
        val accRaw = cachePrefs.getString("account_json", null)
        val acc = accRaw?.let {
            runCatching {
                val j = JSONObject(it)
                AccountSummary(
                    connected = j.optBoolean("connected", false),
                    accountId = j.optString("account_id"),
                    accountType = j.optString("account_type", "demo"),
                    currency = j.optString("currency", "USD"),
                    balance = j.optDouble("balance", 0.0),
                    isPracticeWallet = j.optBoolean("is_practice_wallet", false),
                    derivSignupUrl = j.optString("deriv_signup_url", "https://deriv.com/signup/"),
                )
            }.getOrNull()
        }
        val openList = runCatching {
            val arr = JSONArray(cachePrefs.getString("open_trades_json", "[]") ?: "[]")
            (0 until arr.length()).mapNotNull { i ->
                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                OpenTrade(
                    contractId = o.optLong("contract_id"),
                    symbol = o.optString("symbol"),
                    contractType = o.optString("contract_type"),
                    buyPrice = o.optDouble("buy_price"),
                    entrySpot = if (o.isNull("entry_spot")) null else o.optDouble("entry_spot"),
                    currentSpot = if (o.isNull("current_spot")) null else o.optDouble("current_spot"),
                    profit = o.optDouble("profit"),
                    profitPct = o.optDouble("profit_pct"),
                    trailingActive = o.optBoolean("trailing_active", false),
                    trailingFloorUsd = if (o.isNull("trailing_floor_usd")) null else o.optDouble("trailing_floor_usd"),
                    trailingPeakUsd = if (o.isNull("trailing_peak_usd")) null else o.optDouble("trailing_peak_usd"),
                )
            }
        }.getOrDefault(emptyList())
        val closedList = runCatching {
            val arr = JSONArray(cachePrefs.getString("closed_trades_json", "[]") ?: "[]")
            (0 until arr.length()).mapNotNull { i ->
                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                ClosedTrade(
                    contractId = o.optLong("contract_id"),
                    shortcode = o.optString("shortcode"),
                    buyPrice = o.optDouble("buy_price"),
                    sellPrice = o.optDouble("sell_price"),
                    profit = o.optDouble("profit"),
                    sellTime = o.optLong("sell_time"),
                )
            }
        }.getOrDefault(emptyList())
        val cachedScanners = runCatching {
            val arr = JSONArray(cachePrefs.getString("scanners_json", "[]") ?: "[]")
            val m = linkedMapOf<String, ScannerInfo>()
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val sym = o.optString("symbol").takeIf { it.isNotBlank() } ?: continue
                m[sym] = ScannerInfo(
                    symbol = sym,
                    strategy = o.optString("strategy", "lsf"),
                    running = o.optBoolean("running", true),
                    warmedUp = o.optBoolean("warmed_up", true),
                    bias = o.optString("bias", "NEUTRAL"),
                    activeZones = o.optInt("active_zones", 0),
                    lastPrice = if (o.isNull("last_price")) null else o.optDouble("last_price"),
                    setupTimeframe = o.optString("setup_timeframe", "M15"),
                    setupTimeframeLabel = o.optString("setup_timeframe_label", "M15"),
                    paused = o.optBoolean("paused", false),
                    realMoneyApproved = o.optBoolean("real_money_approved", true),
                )
            }
            m
        }.getOrDefault(emptyMap())
        _ui.update {
            it.copy(
                account = acc ?: it.account,
                openTrades = openList,
                closedTrades = closedList,
                scanners = if (cachedScanners.isNotEmpty()) cachedScanners else it.scanners,
                lastSyncedAtMs = cachePrefs.getLong("last_synced_ms", 0L),
            )
        }
    }

    fun setThemeMode(@Suppress("UNUSED_PARAMETER") mode: ThemeMode) {
        // Always follows the phone's system Dark / Light theme automatically
        _ui.update { it.copy(themeMode = ThemeMode.AUTO) }
    }

    fun cycleThemeMode() {
        _ui.update { it.copy(themeMode = ThemeMode.AUTO) }
    }

    fun clearBanner() {
        _ui.update { it.copy(bannerMessage = null) }
    }

    fun setOwnerViewMode(mode: String) {
        val clean = if (mode.equals("real", ignoreCase = true)) "real" else "demo"
        prefs.edit().putString("owner_view_mode", clean).apply()
        val cachedAcc = accountCacheByMode[clean]
        val cachedTrades = tradesCacheByMode[clean]
        // 0ms instant UI swap from warm phone cache
        _ui.update { prev ->
            prev.copy(
                ownerViewMode = clean,
                account = cachedAcc ?: prev.account,
                openTrades = cachedTrades?.first ?: prev.openTrades,
                closedTrades = cachedTrades?.second ?: prev.closedTrades,
            )
        }
        // Lightweight parallel background sync of ONLY account + trades (skips full dashboard waterfall!)
        viewSwitchJob?.cancel()
        viewSwitchJob = viewModelScope.launch {
            val accDef = async { runCatching { api.getMyAccount(false, clean) }.getOrNull() }
            val trDef = async { runCatching { api.getMyTrades(false, clean) }.getOrNull() }
            val acc = accDef.await()
            val tr = trDef.await()
            if (acc != null) accountCacheByMode[clean] = acc
            if (tr != null) tradesCacheByMode[clean] = tr
            _ui.update { prev ->
                val curEff = prev.ownerViewMode.ifBlank { prev.tradingAccountMode }
                if (!curEff.equals(clean, ignoreCase = true)) {
                    prev
                } else {
                    prev.copy(
                        account = acc ?: prev.account,
                        openTrades = tr?.first ?: prev.openTrades,
                        closedTrades = tr?.second ?: prev.closedTrades,
                    )
                }
            }
        }
    }

    fun bootstrap() {
        viewModelScope.launch {
            // 0ms Instant Cache-First Startup: paint cached Quotes, Balance, Trades & History immediately!
            val cachedUser = loadCachedUser()
            val hydratedInstant = api.hasSessionCookie() && cachedUser != null
            if (hydratedInstant) {
                hydrateOfflineSnapshot()
                _ui.update {
                    it.copy(
                        initializing = false,
                        isOffline = !checkNetworkAvailable(),
                        authenticated = true,
                        user = cachedUser,
                        authError = null,
                    )
                }
                startPolling()
            } else {
                _ui.update { it.copy(initializing = true, authError = null) }
            }
            try {
                val me = api.getAuthMe()
                _ui.update {
                    it.copy(
                        initializing = false,
                        isOffline = false,
                        hasOwner = me.hasOwner,
                        authenticated = me.authenticated,
                        user = me.user,
                        openSignup = me.openSignup,
                        derivSignupUrl = me.derivSignupUrl,
                    )
                }
                if (me.authenticated) {
                    saveOfflineCache(user = me.user)
                    refreshDashboard(forceRefresh = false)
                    if (!hydratedInstant) startPolling()
                }
            } catch (e: Exception) {
                if (hydratedInstant) {
                    _ui.update { it.copy(isOffline = true, authError = null) }
                } else {
                    _ui.update {
                        it.copy(
                            initializing = false,
                            isOffline = true,
                            authError = "No internet connection. Turn on mobile data or Wi-Fi and tap retry.",
                        )
                    }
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
        cachePrefs.edit().clear().apply()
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

    fun setRegistrationMode(openSignup: Boolean, derivSignupUrl: String? = null) {
        if (_ui.value.isOffline) {
            _ui.update { it.copy(bannerMessage = "Reconnect to internet to change registration mode.") }
            return
        }
        viewModelScope.launch {
            try {
                val (enabled, url) = api.setRegistrationMode(openSignup, derivSignupUrl)
                _ui.update {
                    it.copy(
                        openSignup = enabled,
                        derivSignupUrl = url,
                        bannerMessage = if (enabled) "Open Public Signup is now ON." else "Registration set to Invite-Only.",
                    )
                }
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Could not update registration mode: ${e.message}") }
            }
        }
    }

    fun resetPracticeWallet() {
        if (_ui.value.isOffline) {
            _ui.update { it.copy(bannerMessage = "Reconnect to internet to reset Practice Wallet.") }
            return
        }
        viewModelScope.launch {
            try {
                api.resetPracticeWallet()
                _ui.update { it.copy(bannerMessage = "Practice Wallet reset to $10,000.00!") }
                refreshDashboard(forceRefresh = true)
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Could not reset Practice Wallet: ${e.message}") }
            }
        }
    }

    fun setMemberPlan(memberId: String, plan: String, days: Int? = null) {
        if (_ui.value.isOffline) {
            _ui.update { it.copy(bannerMessage = "Reconnect to internet to change user plans.") }
            return
        }
        viewModelScope.launch {
            try {
                val updated = api.setMemberPlan(memberId, plan, days)
                val lbl = updated?.proLabel ?: plan.uppercase()
                _ui.update { it.copy(bannerMessage = "Updated ${updated?.name ?: "user"} to $lbl!") }
                refreshDashboard(forceRefresh = true)
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Plan update failed: ${e.message}") }
            }
        }
    }

    fun updateProOffer(priceLabel: String, paymentInfo: String, paymentUrl: String, communityUrl: String = "") {
        if (_ui.value.isOffline) {
            _ui.update { it.copy(bannerMessage = "Reconnect to internet to save Pro offer.") }
            return
        }
        viewModelScope.launch {
            try {
                val saved = api.updateProOffer(priceLabel, paymentInfo, paymentUrl, communityUrl)
                _ui.update { it.copy(proOffer = saved, bannerMessage = "Saved Pro Plan price & payment info!") }
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = "Could not save Pro offer: ${e.message}") }
            }
        }
    }

    private fun startQuotesStream() {
        quotesReconnectJob?.cancel()
        runCatching { quotesWs?.close(1000, "reconnecting") }
        quotesWs = null
        if (!_ui.value.authenticated || _ui.value.isOffline) return
        quotesWs = api.openQuotesWebSocket(
            onPrices = { prices ->
                _ui.update { st ->
                    val updatedScanners = if (st.scanners.isNotEmpty()) {
                        val m = st.scanners.toMutableMap()
                        var changed = false
                        for ((sym, px) in prices) {
                            val cur = m[sym]
                            if (cur != null && cur.lastPrice != px) {
                                m[sym] = cur.copy(lastPrice = px)
                                changed = true
                            }
                        }
                        if (changed) m else st.scanners
                    } else st.scanners

                    val updatedOpen = if (st.openTrades.isNotEmpty()) {
                        var tChanged = false
                        val list = st.openTrades.map { t ->
                            val livePx = prices[t.symbol]
                            if (livePx != null && livePx != t.currentSpot) {
                                tChanged = true
                                val entry = t.entrySpot
                                val prevSpot = t.currentSpot
                                var nextProfit = t.profit
                                if (entry != null && prevSpot != null && kotlin.math.abs(prevSpot - entry) > 1e-9 && kotlin.math.abs(t.profit) > 0.01) {
                                    val dir = if (t.contractType == "MULTDOWN") -1.0 else 1.0
                                    val prevDelta = (prevSpot - entry) * dir
                                    val newDelta = (livePx - entry) * dir
                                    if (kotlin.math.abs(prevDelta) > 1e-9) {
                                        val est = t.profit * (newDelta / prevDelta)
                                        if (est.isFinite() && est > -t.buyPrice * 1.05) {
                                            nextProfit = (kotlin.math.round(est * 100.0) / 100.0).coerceAtLeast(-t.buyPrice)
                                        }
                                    }
                                }
                                val nextPct = if (t.buyPrice > 0.0) (nextProfit / t.buyPrice) * 100.0 else t.profitPct
                                t.copy(currentSpot = livePx, profit = nextProfit, profitPct = nextPct)
                            } else t
                        }
                        if (tChanged) list else st.openTrades
                    } else st.openTrades

                    if (updatedScanners === st.scanners && updatedOpen === st.openTrades) st
                    else st.copy(scanners = updatedScanners, openTrades = updatedOpen)
                }
            },
            onClosed = {
                quotesWs = null
                quotesReconnectJob?.cancel()
                quotesReconnectJob = viewModelScope.launch {
                    delay(4_000)
                    if (isActive && _ui.value.authenticated && !_ui.value.isOffline) {
                        startQuotesStream()
                    }
                }
            },
        )
    }

    private fun startPolling() {
        startQuotesStream()
        pollJob?.cancel()
        pollJob = viewModelScope.launch {
            while (isActive) {
                delay(8_000)
                if (_ui.value.authenticated) {
                    refreshDashboard(forceRefresh = false)
                }
            }
        }
    }

    fun selectSymbol(symbol: String) {
        tfManualOverride = false
        val targetTf = _ui.value.scanners[symbol]?.setupTimeframe
            ?: if (symbol == "cryETHUSD") "H1" else "M15"
        prefs.edit().putString("last_symbol", symbol).remove("last_tf").apply()
        _ui.update { it.copy(selectedSymbol = symbol, selectedTimeframe = targetTf) }
        viewModelScope.launch {
            runCatching { api.getCandles(symbol, 200) }.onSuccess { bars ->
                _ui.update { it.copy(candles = bars) }
            }
        }
    }

    fun selectTimeframe(tf: String) {
        tfManualOverride = true
        prefs.edit().putString("last_tf", tf).apply()
        _ui.update { it.copy(selectedTimeframe = tf) }
    }

    fun refreshDashboard(forceRefresh: Boolean = false) {
        if (!checkNetworkAvailable()) {
            _ui.update { it.copy(isOffline = true) }
            return
        }
        viewModelScope.launch {
            var anySuccess = false
            val sym = _ui.value.selectedSymbol
            val curViewParam = _ui.value.ownerViewMode.ifBlank { null }

            // Fire ALL dashboard requests in TRUE PARALLEL (1 round-trip instead of 7 sequential calls!)
            val meDef = if (forceRefresh) async { runCatching { api.getAuthMe() }.getOrNull() } else null
            val stateDef = async { runCatching { api.getState() }.getOrNull() }
            val tmDef = async { runCatching { api.getTradingAccountMode() }.getOrNull() }
            val accDef = async { runCatching { api.getMyAccount(forceRefresh, curViewParam) }.getOrNull() }
            val trDef = async { runCatching { api.getMyTrades(forceRefresh, curViewParam) }.getOrNull() }
            val scDef = async { runCatching { api.getLiveScanners(sym) }.getOrNull() }
            val pendDef = async { runCatching { api.getMyPendingSignals() }.getOrNull() }
            val candlesDef = if (_ui.value.candles.isEmpty()) async { runCatching { api.getCandles(sym, 200) }.getOrNull() } else null

            meDef?.await()?.let { me ->
                anySuccess = true
                _ui.update {
                    it.copy(
                        user = me.user ?: it.user,
                        openSignup = me.openSignup,
                        derivSignupUrl = me.derivSignupUrl,
                        proOffer = me.proOffer,
                    )
                }
            }
            stateDef.await()?.let { (stop, mode, lists) ->
                anySuccess = true
                _ui.update {
                    it.copy(
                        emergencyStop = stop,
                        executionMode = mode,
                        members = lists.first,
                        invites = lists.second,
                    )
                }
            }
            tmDef.await()?.let { tm ->
                anySuccess = true
                _ui.update { it.copy(tradingAccountMode = tm) }
            }
            val effView = _ui.value.ownerViewMode.ifBlank { _ui.value.tradingAccountMode }
            accDef.await()?.let { acc ->
                anySuccess = true
                accountCacheByMode[effView] = acc
                _ui.update { prev ->
                    if (!acc.connected && prev.account.connected && !forceRefresh && acc.reason != null) {
                        prev
                    } else {
                        prev.copy(account = acc)
                    }
                }
            }
            trDef.await()?.let { (open, closed) ->
                anySuccess = true
                tradesCacheByMode[effView] = open to closed
                _ui.update { it.copy(openTrades = open, closedTrades = closed) }
            }
            candlesDef?.await()?.let { bars ->
                if (bars.isNotEmpty()) _ui.update { it.copy(candles = bars) }
            }
            // Quietly pre-warm the opposite Owner view (Demo <-> Real) once so even the first tap is 0ms instant!
            if (_ui.value.user?.isOwner == true && !prewarmedOtherMode) {
                prewarmedOtherMode = true
                val otherMode = if (effView == "real") "demo" else "real"
                viewModelScope.launch {
                    val oAcc = async { runCatching { api.getMyAccount(false, otherMode) }.getOrNull() }
                    val oTr = async { runCatching { api.getMyTrades(false, otherMode) }.getOrNull() }
                    oAcc.await()?.let { accountCacheByMode[otherMode] = it }
                    oTr.await()?.let { tradesCacheByMode[otherMode] = it }
                }
            }
            scDef.await()?.let { sc ->
                anySuccess = true
                // Persist scanners snapshot for 0ms instant quotes on next launch
                runCatching {
                    val arr = JSONArray()
                    sc.values.forEach { s ->
                        arr.put(
                            JSONObject()
                                .put("symbol", s.symbol)
                                .put("strategy", s.strategy)
                                .put("running", s.running)
                                .put("warmed_up", s.warmedUp)
                                .put("bias", s.bias)
                                .put("active_zones", s.activeZones)
                                .put("last_price", s.lastPrice ?: JSONObject.NULL)
                                .put("setup_timeframe", s.setupTimeframe)
                                .put("setup_timeframe_label", s.setupTimeframeLabel)
                                .put("paused", s.paused)
                                .put("real_money_approved", s.realMoneyApproved)
                        )
                    }
                    cachePrefs.edit().putString("scanners_json", arr.toString()).apply()
                }
                _ui.update { prev ->
                    val hasOpenTradeOnSym = prev.openTrades.any { it.symbol == prev.selectedSymbol }
                    val isScalpWorkspace = prev.workspaceMode.equals("scalp", ignoreCase = true)
                    val isScalpSym = prev.scalpStatus?.strengthBoard?.any { it.symbol == prev.selectedSymbol } == true ||
                        prev.scalpStatus?.scalpRealSymbols?.contains(prev.selectedSymbol) == true
                    val curPaused = !isScalpWorkspace && !hasOpenTradeOnSym && !isScalpSym &&
                        sc[prev.selectedSymbol]?.paused == true
                    val nextSym = if (curPaused) {
                        sc.values.firstOrNull { !it.paused }?.symbol ?: "cryBTCUSD"
                    } else {
                        prev.selectedSymbol
                    }
                    val autoTf = if (isScalpWorkspace) "M5" else sc[nextSym]?.setupTimeframe
                    val nextTf = if ((!tfManualOverride || curPaused) && !autoTf.isNullOrBlank()) {
                        autoTf
                    } else {
                        prev.selectedTimeframe
                    }
                    prev.copy(scanners = sc, selectedSymbol = nextSym, selectedTimeframe = nextTf)
                }
            }
            pendDef.await()?.let { pending ->
                anySuccess = true
                _ui.update { it.copy(pendingSignals = pending) }
            }
            val isOwnerUser = _ui.value.user?.isOwner == true
            if (isOwnerUser) {
                runCatching { api.getProtectionStyle() }.onSuccess { ps ->
                    _ui.update { it.copy(protectionStyle = ps) }
                }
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
            if (anySuccess) {
                _ui.update { it.copy(isOffline = false) }
                saveOfflineCache()
            } else {
                _ui.update { it.copy(isOffline = !checkNetworkAvailable()) }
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

    fun setProtectionStyle(defaultStyle: String? = null, overrides: Map<String, String>? = null) {
        viewModelScope.launch {
            try {
                api.setProtectionStyle(defaultStyle = defaultStyle, overrides = overrides)
                val updated = api.getProtectionStyle()
                val msg = when {
                    defaultStyle != null -> "Protection Style saved: ${defaultStyle.uppercase()}"
                    overrides != null && overrides.size == 1 -> {
                        val (k, v) = overrides.entries.first()
                        "${PlainEnglish.marketName(k)} set to ${if (v == "default") "Default" else v.uppercase()}"
                    }
                    else -> "Protection Style updated."
                }
                _ui.update { it.copy(protectionStyle = updated, bannerMessage = msg) }
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = e.message ?: "Could not save Protection Style") }
            }
        }
    }

    fun resetRiskLocks() {
        viewModelScope.launch {
            try {
                val msg = api.resetRiskLocks()
                _ui.update { it.copy(bannerMessage = msg) }
                refreshDashboard(forceRefresh = true)
            } catch (e: Exception) {
                _ui.update { it.copy(bannerMessage = e.message ?: "Could not unlock Daily Cap / Kill-Switch") }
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
                        ownerViewMode = if (it.user?.isOwner == true) res else it.ownerViewMode,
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

    fun setWorkspaceMode(mode: String) {
        val next = if (mode.equals("scalp", ignoreCase = true)) "scalp" else "day"
        if (_ui.value.workspaceMode == next) return
        prefs.edit().putString("workspace_mode", next).apply()
        val scalpSyms = setOf(
            "1HZ100V", "1HZ75V", "1HZ50V", "1HZ25V",
            "R_100", "R_75", "R_50", "R_25", "R_10",
            "frxXAUUSD", "frxEURUSD", "frxGBPUSD", "frxUSDJPY",
        )
        val curSym = _ui.value.selectedSymbol
        val nextSym = if (next == "scalp" && curSym !in scalpSyms) "R_50" else curSym
        val nextTf = if (next == "scalp") "M5" else _ui.value.selectedTimeframe
        _ui.update {
            it.copy(
                workspaceMode = next,
                selectedSymbol = nextSym,
                selectedTimeframe = nextTf,
            )
        }
        if (next == "scalp") {
            loadScalpStatus()
        }
        if (nextSym != curSym) {
            selectSymbol(nextSym)
        }
    }

    fun loadScalpStatus() {
        if (_ui.value.user?.isOwner != true) return
        viewModelScope.launch {
            runCatching { api.getScalpStatus() }.onSuccess { status ->
                _ui.update { it.copy(scalpStatus = status) }
            }
        }
    }

    fun toggleScalpMode(
        enabled: Boolean,
        enableInvalidationCut: Boolean? = null,
        newsScalpingEnabled: Boolean? = null,
        scalpRealEnabled: Boolean? = null,
        scalpRealEarlyTrail: Boolean? = null,
        fxScalpingEnabled: Boolean? = null,
    ) {
        if (_ui.value.user?.isOwner != true) return
        viewModelScope.launch {
            _ui.update { it.copy(scalpBusy = true) }
            runCatching {
                api.toggleScalpMode(
                    enabled,
                    enableInvalidationCut,
                    newsScalpingEnabled,
                    scalpRealEnabled,
                    scalpRealEarlyTrail,
                    fxScalpingEnabled,
                )
                api.getScalpStatus()
            }.onSuccess { status ->
                _ui.update {
                    it.copy(
                        scalpStatus = status,
                        scalpBusy = false,
                        bannerMessage = "Scalp Lab settings updated — Day Trading stays unaffected",
                    )
                }
            }.onFailure { err ->
                _ui.update { it.copy(scalpBusy = false, bannerMessage = err.message ?: "Scalp toggle failed") }
            }
        }
    }

    fun unpauseScalpSymbol(symbol: String) {
        if (_ui.value.user?.isOwner != true) return
        viewModelScope.launch {
            _ui.update { it.copy(scalpBusy = true) }
            runCatching {
                api.unpauseScalpSymbol(symbol)
                api.getScalpStatus()
            }.onSuccess { status ->
                _ui.update {
                    it.copy(
                        scalpStatus = status,
                        scalpBusy = false,
                        bannerMessage = "Unpaused $symbol in Scalp Lab",
                    )
                }
            }.onFailure { err ->
                _ui.update { it.copy(scalpBusy = false, bannerMessage = err.message ?: "Unpause failed") }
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
