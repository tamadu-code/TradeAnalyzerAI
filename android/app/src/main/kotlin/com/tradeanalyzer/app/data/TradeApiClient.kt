package com.tradeanalyzer.app.data

import android.content.Context
import android.content.SharedPreferences
import android.webkit.CookieManager
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Cookie
import okhttp3.CookieJar
import okhttp3.HttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

private class PersistentCookieJar(
    context: Context,
    private val baseUrl: String,
) : CookieJar {
    private val prefs: SharedPreferences = createSecurePrefs(context)

    private fun createSecurePrefs(context: Context): SharedPreferences {
        return runCatching {
            val masterKey = MasterKey.Builder(context)
                .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
                .build()
            val enc = EncryptedSharedPreferences.create(
                context,
                "tta_cookies_enc",
                masterKey,
                EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
                EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
            )
            // One-time migration from legacy plaintext SharedPreferences -> encrypted store
            val legacy = context.getSharedPreferences("tta_cookies", Context.MODE_PRIVATE)
            val legacyTok = legacy.getString("tta_session", null)
            if (!legacyTok.isNullOrBlank() && enc.getString("tta_session", null).isNullOrBlank()) {
                enc.edit().putString("tta_session", legacyTok).apply()
            }
            if (!legacyTok.isNullOrBlank()) {
                legacy.edit().clear().apply()
            }
            enc
        }.getOrElse {
            context.getSharedPreferences("tta_cookies", Context.MODE_PRIVATE)
        }
    }

    init {
        syncToWebView(prefs.getString("tta_session", null))
    }

    private fun syncToWebView(token: String?) {
        runCatching {
            val cm = CookieManager.getInstance()
            cm.setAcceptCookie(true)
            if (token.isNullOrBlank()) {
                cm.setCookie(baseUrl, "tta_session=; Path=/; Max-Age=0; Secure; SameSite=Lax")
            } else {
                cm.setCookie(baseUrl, "tta_session=$token; Path=/; Secure; HttpOnly; SameSite=Lax")
            }
            cm.flush()
        }
    }

    override fun saveFromResponse(url: HttpUrl, cookies: List<Cookie>) {
        val editor = prefs.edit()
        var updatedToken: String? = null
        var touched = false
        for (c in cookies) {
            if (c.name == "tta_session") {
                touched = true
                if (c.value.isBlank() || c.expiresAt < System.currentTimeMillis()) {
                    editor.remove("tta_session")
                    updatedToken = null
                } else {
                    editor.putString("tta_session", c.value)
                    updatedToken = c.value
                }
            }
        }
        editor.apply()
        if (touched) syncToWebView(updatedToken)
    }

    override fun loadForRequest(url: HttpUrl): List<Cookie> {
        val token = prefs.getString("tta_session", null) ?: return emptyList()
        return listOf(
            Cookie.Builder()
                .name("tta_session")
                .value(token)
                .domain(url.host)
                .path("/")
                .build()
        )
    }

    fun hasSession(): Boolean = !prefs.getString("tta_session", null).isNullOrBlank()

    fun clear() {
        prefs.edit().remove("tta_session").apply()
        syncToWebView(null)
    }
}

class TradeApiClient(
    context: Context,
    val baseUrl: String = "https://trade-analyzer-ai-production.up.railway.app",
) {
    private val cookieJar = PersistentCookieJar(context.applicationContext, baseUrl)
    fun hasSessionCookie(): Boolean = cookieJar.hasSession()
    private val jsonMedia = "application/json; charset=utf-8".toMediaType()

    private val client = OkHttpClient.Builder()
        .cookieJar(cookieJar)
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(120, TimeUnit.SECONDS)
        .writeTimeout(30, TimeUnit.SECONDS)
        .build()

    private fun parseError(body: String, code: Int): String {
        return try {
            val j = JSONObject(body)
            j.optString("detail").ifBlank { j.optString("message").ifBlank { "Request failed ($code)" } }
        } catch (_: Exception) {
            body.ifBlank { "Server error ($code)" }
        }
    }

    private fun getJson(path: String): JSONObject {
        val req = Request.Builder().url("$baseUrl$path").get().build()
        client.newCall(req).execute().use { resp ->
            val body = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) throw IOException(parseError(body, resp.code))
            return JSONObject(body)
        }
    }

    private fun postJson(path: String, payload: JSONObject = JSONObject()): JSONObject {
        val req = Request.Builder()
            .url("$baseUrl$path")
            .post(payload.toString().toRequestBody(jsonMedia))
            .build()
        client.newCall(req).execute().use { resp ->
            val body = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) throw IOException(parseError(body, resp.code))
            return JSONObject(body)
        }
    }

    private fun parseUser(j: JSONObject?): UserProfile? {
        if (j == null) return null
        return UserProfile(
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
            riskMode = j.optString("risk_mode", "pct").ifBlank { "pct" },
            riskUsd = j.optDouble("risk_usd", 0.0),
            targetRr = j.optDouble("target_rr", 2.0).coerceIn(1.5, 4.0),
            plan = j.optString("plan", if (j.optString("role") == "owner") "pro" else "free"),
            isPro = j.optBoolean("is_pro", j.optString("role") == "owner"),
            proLabel = j.optString("pro_label", if (j.optString("role") == "owner") "Owner" else "Free"),
            proDaysLeft = if (j.isNull("pro_days_left")) null else j.optInt("pro_days_left"),
        )
    }

    private fun parseProOffer(o: JSONObject?): ProOffer {
        if (o == null) return ProOffer()
        return ProOffer(
            priceLabel = o.optString("price_label", "$15 / month").ifBlank { "$15 / month" },
            paymentInfo = o.optString("payment_info", ""),
            paymentUrl = o.optString("payment_url", ""),
            communityUrl = o.optString("community_url", ""),
        )
    }

    private fun parseRiskShield(s: JSONObject?): RiskShieldSummary? {
        if (s == null) return null
        return RiskShieldSummary(
            balance = s.optDouble("balance", 0.0),
            riskMode = s.optString("risk_mode", "pct"),
            riskPerTradeUsd = s.optDouble("risk_per_trade_usd", 1.0),
            effectiveRiskPct = s.optDouble("effective_risk_pct", 1.0),
            maxFixedUsd = s.optDouble("max_fixed_usd", 1.0),
            wasCapped = s.optBoolean("was_capped", false),
            dailyLossLockPct = s.optDouble("daily_loss_lock_pct", 3.0),
            dailyLossLockUsd = s.optDouble("daily_loss_lock_usd", 3.0),
            maxDrawdownKillPct = s.optDouble("max_drawdown_kill_pct", 10.0),
            maxDrawdownKillUsd = s.optDouble("max_drawdown_kill_usd", 10.0),
            maxOpenTrades = s.optInt("max_open_trades", 3),
            targetRr = s.optDouble("target_rr", s.optDouble("default_rr", 2.0)),
            defaultTargetUsd = s.optDouble("default_target_usd", 2.0),
            momentumWatchR = s.optDouble("momentum_watch_r", 1.5),
            momentumWatchUsd = s.optDouble("momentum_watch_usd", 1.5),
            highRiskWarning = if (s.isNull("high_risk_warning")) null else s.optString("high_risk_warning").ifBlank { null },
        )
    }

    suspend fun getAuthMe(): AuthStatus = withContext(Dispatchers.IO) {
        val j = getJson("/api/auth/me")
        AuthStatus(
            hasOwner = j.optBoolean("has_owner", false),
            authenticated = j.optBoolean("authenticated", false),
            user = parseUser(j.optJSONObject("user")),
            dbBackend = j.optString("db_backend", "postgres"),
            openSignup = j.optBoolean("open_signup", false),
            derivSignupUrl = j.optString("deriv_signup_url", "https://deriv.com/signup/").ifBlank { "https://deriv.com/signup/" },
            proOffer = parseProOffer(j.optJSONObject("pro_offer")),
        )
    }

    suspend fun setMemberPlan(memberId: String, plan: String, days: Int? = null): UserProfile? =
        withContext(Dispatchers.IO) {
            val payload = JSONObject().put("plan", plan)
            if (days != null) payload.put("days", days)
            val j = postJson("/api/admin/members/$memberId/plan", payload)
            parseUser(j.optJSONObject("member"))
        }

    suspend fun updateProOffer(priceLabel: String, paymentInfo: String, paymentUrl: String, communityUrl: String = ""): ProOffer =
        withContext(Dispatchers.IO) {
            val payload = JSONObject()
                .put("price_label", priceLabel)
                .put("payment_info", paymentInfo)
                .put("payment_url", paymentUrl)
                .put("community_url", communityUrl)
            val j = postJson("/api/admin/pro-offer", payload)
            parseProOffer(j.optJSONObject("pro_offer"))
        }

    suspend fun setRegistrationMode(openSignup: Boolean, derivSignupUrl: String? = null): Pair<Boolean, String> =
        withContext(Dispatchers.IO) {
            val payload = JSONObject().put("open_signup", openSignup)
            if (derivSignupUrl != null) payload.put("deriv_signup_url", derivSignupUrl)
            val j = postJson("/api/admin/registration-mode", payload)
            Pair(
                j.optBoolean("open_signup", openSignup),
                j.optString("deriv_signup_url", "https://deriv.com/signup/"),
            )
        }

    suspend fun resetPracticeWallet(): Double = withContext(Dispatchers.IO) {
        val j = postJson("/api/me/practice/reset")
        j.optDouble("balance", 10000.0)
    }

    suspend fun setupOwner(name: String, email: String, password: String): UserProfile = withContext(Dispatchers.IO) {
        val j = postJson(
            "/api/auth/setup-owner",
            JSONObject().put("name", name).put("email", email).put("password", password)
        )
        parseUser(j.optJSONObject("user")) ?: throw IOException("Owner account response missing")
    }

    suspend fun login(email: String, password: String): UserProfile = withContext(Dispatchers.IO) {
        val j = postJson("/api/auth/login", JSONObject().put("email", email).put("password", password))
        parseUser(j.optJSONObject("user")) ?: throw IOException("Login response missing user")
    }

    suspend fun registerFriend(
        inviteCode: String,
        name: String,
        email: String,
        password: String,
        riskPct: Double,
        accountMode: String,
        derivPat: String,
        derivAppId: String,
    ): UserProfile = withContext(Dispatchers.IO) {
        val j = postJson(
            "/api/auth/register-friend",
            JSONObject()
                .put("invite_code", inviteCode)
                .put("name", name)
                .put("email", email)
                .put("password", password)
                .put("risk_pct", riskPct)
                .put("account_mode", accountMode)
                .put("deriv_pat", derivPat)
                .put("deriv_app_id", derivAppId)
                .put("accepted_disclosure", true)
        )
        parseUser(j.optJSONObject("user")) ?: throw IOException("Registration failed")
    }

    suspend fun logout() = withContext(Dispatchers.IO) {
        try {
            postJson("/api/auth/logout")
        } finally {
            cookieJar.clear()
        }
    }

    suspend fun getState(): Triple<Boolean, String, Pair<List<UserProfile>, List<InviteItem>>> =
        withContext(Dispatchers.IO) {
            val j = getJson("/api/state")
            val stop = j.optBoolean("emergency_stop", false)
            val mode = j.optString("execution_mode", "Demo Autonomous")
            val membersArr = j.optJSONArray("members") ?: JSONArray()
            val members = (0 until membersArr.length()).mapNotNull { parseUser(membersArr.optJSONObject(it)) }
            val invArr = j.optJSONArray("invite_codes") ?: JSONArray()
            val invites = (0 until invArr.length()).mapNotNull { i ->
                val o = invArr.optJSONObject(i) ?: return@mapNotNull null
                InviteItem(
                    code = o.optString("code"),
                    used = o.optBoolean("used", false),
                    usedBy = o.optString("used_by").ifBlank { null },
                    createdUtc = o.optString("created_utc"),
                )
            }
            Triple(stop, mode, members to invites)
        }

    suspend fun getTradingAccountMode(): String = withContext(Dispatchers.IO) {
        val j = getJson("/api/state")
        j.optString("trading_account_mode", "demo")
    }

    suspend fun setTradingAccountMode(mode: String, confirmReal: Boolean): String = withContext(Dispatchers.IO) {
        val j = postJson(
            "/api/trading/account-mode",
            JSONObject().put("mode", mode).put("confirm_real", confirmReal)
        )
        j.optString("trading_account_mode", mode)
    }

    suspend fun getMyAccount(refresh: Boolean = false, viewMode: String? = null): AccountSummary = withContext(Dispatchers.IO) {
        val qp = buildList {
            if (refresh) add("refresh=true")
            if (!viewMode.isNullOrBlank()) add("view_mode=$viewMode")
        }.joinToString("&")
        val j = getJson("/api/me/deriv/account${if (qp.isNotEmpty()) "?$qp" else ""}")
        AccountSummary(
            connected = j.optBoolean("connected", false),
            accountId = j.optString("account_id"),
            accountType = j.optString("account_type", "demo"),
            currency = j.optString("currency", "USD"),
            balance = j.optDouble("balance", 0.0),
            reason = j.optString("reason").ifBlank { null },
            riskShield = parseRiskShield(j.optJSONObject("risk_shield")),
            isPracticeWallet = j.optBoolean("is_practice_wallet", false),
            derivSignupUrl = j.optString("deriv_signup_url", "https://deriv.com/signup/").ifBlank { "https://deriv.com/signup/" },
        )
    }

    private fun parseDiagnosis(d: JSONObject?): TradeDiagnosis? {
        if (d == null) return null
        val whyArr = d.optJSONArray("why_it_happened")
        val why = if (whyArr == null) emptyList() else (0 until whyArr.length()).map { whyArr.optString(it) }
        val factsArr = d.optJSONArray("facts")
        val facts = if (factsArr == null) emptyList() else (0 until factsArr.length()).mapNotNull { i ->
            val f = factsArr.optJSONObject(i) ?: return@mapNotNull null
            TradeDiagnosisFact(label = f.optString("label"), value = f.optString("value"))
        }
        return TradeDiagnosis(
            hasDna = d.optBoolean("has_dna", false),
            won = d.optBoolean("won", false),
            headline = d.optString("headline"),
            outcomeSummary = d.optString("outcome_summary"),
            whyItHappened = why,
            whatBotLearned = d.optString("what_bot_learned"),
            facts = facts,
        )
    }

    suspend fun getMyTrades(refresh: Boolean = false, viewMode: String? = null): Pair<List<OpenTrade>, List<ClosedTrade>> =
        withContext(Dispatchers.IO) {
            val qp = buildList {
                add("limit=200")
                if (refresh) add("refresh=true")
                if (!viewMode.isNullOrBlank()) add("view_mode=$viewMode")
            }.joinToString("&")
            val j = getJson("/api/me/deriv/trades?$qp")
            val oArr = j.optJSONArray("open_trades") ?: JSONArray()
            val cArr = j.optJSONArray("closed_trades") ?: JSONArray()
            val errMsg = j.optString("error").ifBlank { j.optString("reason") }
            if (errMsg.isNotBlank() && oArr.length() == 0 && cArr.length() == 0) {
                throw IOException(errMsg)
            }
            val open = (0 until oArr.length()).mapNotNull { i ->
                val t = oArr.optJSONObject(i) ?: return@mapNotNull null
                OpenTrade(
                    contractId = t.optLong("contract_id"),
                    symbol = t.optString("symbol"),
                    contractType = t.optString("contract_type"),
                    buyPrice = t.optDouble("buy_price"),
                    entrySpot = if (t.isNull("entry_spot")) null else t.optDouble("entry_spot"),
                    currentSpot = if (t.isNull("current_spot")) null else t.optDouble("current_spot"),
                    profit = t.optDouble("profit"),
                    profitPct = t.optDouble("profit_percentage"),
                    trailingActive = t.optBoolean("trailing_active", false),
                    trailingArmR = t.optDouble("trailing_arm_r", 1.15),
                    momentumGuardActive = t.optBoolean("momentum_guard_active", false),
                    momentumGuardR = t.optDouble("momentum_guard_r", 1.5),
                    trailingFloorUsd = if (t.isNull("trailing_floor_usd")) null else t.optDouble("trailing_floor_usd"),
                    trailingPeakUsd = if (t.isNull("trailing_peak_usd")) null else t.optDouble("trailing_peak_usd"),
                    purchaseTime = t.optLong("purchase_time", 0L),
                    tradeMode = t.optString("trade_mode", "day"),
                    scalpKind = if (t.isNull("scalp_kind")) null else t.optString("scalp_kind", "").ifBlank { null },
                )
            }
            val closed = (0 until cArr.length()).mapNotNull { i ->
                val t = cArr.optJSONObject(i) ?: return@mapNotNull null
                ClosedTrade(
                    contractId = t.optLong("contract_id"),
                    shortcode = t.optString("shortcode"),
                    buyPrice = t.optDouble("buy_price"),
                    sellPrice = t.optDouble("sell_price"),
                    profit = t.optDouble("profit"),
                    sellTime = t.optLong("sell_time"),
                    diagnosis = parseDiagnosis(t.optJSONObject("diagnosis")),
                    purchaseTime = t.optLong("purchase_time", 0L),
                    tradeMode = t.optString("trade_mode", "day"),
                    scalpKind = if (t.isNull("scalp_kind")) null else t.optString("scalp_kind", "").ifBlank { null },
                )
            }
            open to closed
        }

    suspend fun getLiveScanners(symbol: String): Map<String, ScannerInfo> = withContext(Dispatchers.IO) {
        val j = getJson("/api/live/status?symbol=$symbol")
        val scObj = j.optJSONObject("scanners") ?: return@withContext emptyMap()
        val out = linkedMapOf<String, ScannerInfo>()
        val keys = scObj.keys()
        while (keys.hasNext()) {
            val k = keys.next()
            val s = scObj.optJSONObject(k) ?: continue
            out[k] = ScannerInfo(
                symbol = s.optString("symbol", k),
                strategy = s.optString("strategy", "lsf"),
                running = s.optBoolean("running", false),
                warmedUp = s.optBoolean("warmed_up", false),
                bias = s.optString("h1_bias", "NEUTRAL"),
                activeZones = s.optInt("active_m15_pools", 0),
                lastPrice = if (s.isNull("last_price")) null else s.optDouble("last_price"),
                secondaryStrategy = if (s.isNull("secondary_strategy")) null else s.optString("secondary_strategy").ifBlank { null },
                setupTimeframe = s.optString("setup_timeframe", if (k == "cryETHUSD") "H1" else "M15").ifBlank { "M15" },
                setupTimeframeLabel = s.optString("setup_timeframe_label", if (k == "cryETHUSD") "H1" else "M15").ifBlank { "M15" },
                paused = s.optBoolean("paused", false),
                realMoneyApproved = s.optBoolean("real_money_approved", true),
            )
        }
        out
    }

    suspend fun getBotJournal(symbol: String): List<JournalEntry> = withContext(Dispatchers.IO) {
        val j = getJson("/api/live/analysis?symbol=$symbol")
        val arr = j.optJSONArray("analysis_log") ?: return@withContext emptyList()
        (0 until arr.length()).mapNotNull { i ->
            val o = arr.optJSONObject(i) ?: return@mapNotNull null
            JournalEntry(
                time = o.optString("time"),
                symbol = o.optString("symbol"),
                stage = o.optString("stage", "CHECKING"),
                message = o.optString("message"),
            )
        }
    }

    suspend fun getCandles(symbol: String, limit: Int = 80): List<CandlePoint> = withContext(Dispatchers.IO) {
        val j = getJson("/api/candles/$symbol?limit=$limit")
        val arr = j.optJSONArray("candles") ?: return@withContext emptyList()
        (0 until arr.length()).mapNotNull { i ->
            val c = arr.optJSONObject(i) ?: return@mapNotNull null
            CandlePoint(
                epoch = c.optLong("epoch"),
                open = c.optDouble("open"),
                high = c.optDouble("high"),
                low = c.optDouble("low"),
                close = c.optDouble("close"),
            )
        }
    }

    suspend fun toggleEmergencyStop(active: Boolean): Boolean = withContext(Dispatchers.IO) {
        val j = postJson("/api/risk/emergency-stop", JSONObject().put("active", active))
        j.optBoolean("emergency_stop", active)
    }

    suspend fun setOwnerMode(mode: String): String = withContext(Dispatchers.IO) {
        val j = postJson("/api/mode", JSONObject().put("mode", mode))
        j.optString("execution_mode", mode)
    }

    suspend fun updateMySettings(
        active: Boolean? = null,
        riskPct: Double? = null,
        riskMode: String? = null,
        riskUsd: Double? = null,
        targetRr: Double? = null,
        executionMode: String? = null,
        telegramChatId: String? = null,
    ): UserProfile = withContext(Dispatchers.IO) {
        val body = JSONObject()
        if (active != null) body.put("active", active)
        if (riskPct != null) body.put("risk_pct", riskPct)
        if (riskMode != null) body.put("risk_mode", riskMode)
        if (riskUsd != null) body.put("risk_usd", riskUsd)
        if (targetRr != null) body.put("target_rr", targetRr)
        if (executionMode != null) body.put("execution_mode", executionMode)
        if (telegramChatId != null) body.put("telegram_chat_id", telegramChatId)
        val j = postJson("/api/me/settings", body)
        parseUser(j.optJSONObject("user")) ?: throw IOException("Could not update settings")
    }

    suspend fun getMyPendingSignals(): List<PendingSignalItem> = withContext(Dispatchers.IO) {
        val j = getJson("/api/me/pending-signals")
        val arr = j.optJSONArray("pending_signals") ?: return@withContext emptyList()
        (0 until arr.length()).mapNotNull { i ->
            val o = arr.optJSONObject(i) ?: return@mapNotNull null
            PendingSignalItem(
                id = o.optString("id"),
                symbol = o.optString("symbol"),
                direction = o.optString("direction"),
                entry = o.optDouble("entry"),
                stopLoss = o.optDouble("stop_loss"),
                tp1 = o.optDouble("tp1"),
                tp2 = o.optDouble("tp2"),
                tp2R = o.optDouble("tp2_r", 2.0),
                score = o.optInt("score", 80),
                reason = o.optString("reason"),
                secondsRemaining = o.optInt("seconds_remaining", 0),
                currentPrice = if (o.isNull("current_price")) null else o.optDouble("current_price"),
                entryStillValid = o.optBoolean("entry_still_valid", true),
                invalidReason = o.optString("invalid_reason").ifBlank { null },
            )
        }
    }

    suspend fun actOnPendingSignal(signalId: String, action: String): String = withContext(Dispatchers.IO) {
        val j = postJson(
            "/api/me/pending-signals/$signalId/action",
            JSONObject().put("action", action)
        )
        j.optString("status", action)
    }

    suspend fun getProtectionStyle(): ProtectionStyleConfig = withContext(Dispatchers.IO) {
        val j = getJson("/api/owner/protection-style")
        val def = j.optString("default", "balanced").lowercase()
        val ovObj = j.optJSONObject("overrides")
        val ovMap = mutableMapOf<String, String>()
        if (ovObj != null) {
            val keys = ovObj.keys()
            while (keys.hasNext()) {
                val k = keys.next()
                val v = ovObj.optString(k, "").lowercase()
                if (v.isNotBlank()) ovMap[k] = v
            }
        }
        val mArr = j.optJSONArray("markets")
        val mkts = if (mArr != null) {
            (0 until mArr.length()).mapNotNull { i ->
                val o = mArr.optJSONObject(i) ?: return@mapNotNull null
                ProtectionStyleMarket(
                    symbol = o.optString("symbol"),
                    name = o.optString("name"),
                    effectiveStyle = o.optString("effective_style", def).lowercase(),
                    overrideStyle = if (o.isNull("override")) null else o.optString("override").ifBlank { null },
                    goodSaves = o.optInt("good_saves", 0),
                    closedTooEarly = o.optInt("closed_too_early", 0),
                    suggestedStyle = if (o.isNull("suggested_style")) null else o.optString("suggested_style").ifBlank { null },
                    suggestionReason = o.optString("suggestion_reason", ""),
                )
            }
        } else {
            emptyList()
        }
        ProtectionStyleConfig(
            defaultStyle = def,
            overrides = ovMap,
            markets = mkts,
            globalRecommendation = j.optString("global_recommendation", ""),
        )
    }

    suspend fun setProtectionStyle(
        defaultStyle: String? = null,
        overrides: Map<String, String>? = null,
    ): Unit = withContext(Dispatchers.IO) {
        val body = JSONObject()
        if (defaultStyle != null) body.put("default", defaultStyle)
        if (overrides != null) {
            val ov = JSONObject()
            overrides.forEach { (k, v) -> ov.put(k, v) }
            body.put("overrides", ov)
        }
        postJson("/api/owner/protection-style", body)
    }

    suspend fun resetRiskLocks(): String = withContext(Dispatchers.IO) {
        val j = postJson("/api/me/risk/reset-kill-switch", JSONObject())
        j.optString("message", "Daily Cap & Kill-Switch unlocked! Trading resumed.")
    }

    suspend fun connectMyBroker(pat: String, appId: String, mode: String): UserProfile = withContext(Dispatchers.IO) {
        val j = postJson(
            "/api/me/broker",
            JSONObject().put("deriv_pat", pat).put("deriv_app_id", appId).put("account_mode", mode)
        )
        parseUser(j.optJSONObject("user")) ?: throw IOException("Could not connect broker")
    }

    suspend fun startDerivOAuth(mode: String): String = withContext(Dispatchers.IO) {
        val cleanMode = if (mode.equals("real", ignoreCase = true)) "real" else "demo"
        val j = postJson(
            "/api/oauth/deriv/start-link",
            JSONObject().put("account_mode", cleanMode).put("source", "android")
        )
        j.optString("launch_url").ifBlank { throw IOException("Deriv OAuth launch URL missing") }
    }

    suspend fun startTelegramLink(): String = withContext(Dispatchers.IO) {
        val j = postJson("/api/me/telegram/start-link")
        j.optString("connect_url").ifBlank { throw IOException("Telegram link URL missing") }
    }

    suspend fun sendTelegramTest(): Boolean = withContext(Dispatchers.IO) {
        val j = postJson("/api/me/telegram/test")
        j.optBoolean("sent", false)
    }

    suspend fun disconnectTelegram(): UserProfile = withContext(Dispatchers.IO) {
        val j = postJson("/api/me/telegram/disconnect")
        parseUser(j.optJSONObject("user")) ?: throw IOException("Could not disconnect Telegram")
    }

    suspend fun closeTrade(contractId: Long) = withContext(Dispatchers.IO) {
        postJson("/api/deriv/trades/$contractId/close")
    }

    suspend fun generateInvite(): InviteItem = withContext(Dispatchers.IO) {
        val j = postJson("/api/invites/generate")
        val inv = j.getJSONObject("invite")
        InviteItem(
            code = inv.optString("code"),
            used = inv.optBoolean("used", false),
            usedBy = null,
            createdUtc = inv.optString("created_utc"),
        )
    }

    suspend fun toggleMember(memberId: String) = withContext(Dispatchers.IO) {
        postJson("/api/vault/members/$memberId/toggle")
    }

    suspend fun getLearningReport(): LearningReport = withContext(Dispatchers.IO) {
        val j = getJson("/api/learning/report")
        val attr = j.optJSONObject("attribution") ?: JSONObject()
        val pb = j.optJSONObject("playbook") ?: JSONObject()

        fun strList(arr: JSONArray?): List<String> =
            if (arr == null) emptyList() else (0 until arr.length()).map { arr.optString(it) }

        fun parsePatterns(arr: JSONArray?): List<PatternInsight> =
            if (arr == null) emptyList() else (0 until arr.length()).mapNotNull { i ->
                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                PatternInsight(
                    pattern = o.optString("pattern"),
                    trades = o.optInt("trades"),
                    winRate = o.optDouble("win_rate"),
                    netPnl = o.optDouble("net_pnl"),
                    summary = o.optString("summary"),
                )
            }

        val mrArr = pb.optJSONArray("market_rules")
        val rules = if (mrArr == null) emptyList() else (0 until mrArr.length()).mapNotNull { i ->
            val o = mrArr.optJSONObject(i) ?: return@mapNotNull null
            MarketRuleItem(
                symbol = o.optString("symbol"),
                status = o.optString("status"),
                headline = o.optString("headline"),
                plainRule = o.optString("plain_rule"),
            )
        }

        val dnaObj = j.optJSONObject("dna_tweaks") ?: JSONObject()
        val dnaRecentArr = dnaObj.optJSONArray("recent_dna_trades")
        val dnaRecent = if (dnaRecentArr == null) emptyList() else (0 until dnaRecentArr.length()).mapNotNull { i ->
            val o = dnaRecentArr.optJSONObject(i) ?: return@mapNotNull null
            TradeDnaItem(
                contractId = o.optString("contract_id"),
                symbol = o.optString("symbol"),
                direction = o.optString("direction"),
                strategy = o.optString("strategy", "unknown"),
                h4Bias = o.optString("h4_bias", "NEUTRAL"),
                h1Bias = o.optString("h1_bias", "NEUTRAL"),
                adx = if (o.isNull("adx")) null else o.optDouble("adx"),
                rsi = if (o.isNull("rsi")) null else o.optDouble("rsi"),
                mfeUsd = o.optDouble("mfe_usd", 0.0),
                maeUsd = o.optDouble("mae_usd", 0.0),
                profitLocked = o.optBoolean("profit_locked", false),
                closed = o.optBoolean("closed", false),
                won = if (o.isNull("won")) null else o.optBoolean("won"),
                pnlUsd = if (o.isNull("pnl_usd")) null else o.optDouble("pnl_usd"),
                diagnosisTags = strList(o.optJSONArray("diagnosis_tags")),
                diagnosis = parseDiagnosis(o.optJSONObject("diagnosis")),
            )
        }
        val dnaSummary = TradeDnaSummary(
            totalRecorded = dnaObj.optInt("total_recorded", 0),
            totalClosedDiagnosed = dnaObj.optInt("total_closed_diagnosed", 0),
            minTradesForTweak = dnaObj.optInt("min_trades_for_tweak", 8),
            dnaLessons = strList(dnaObj.optJSONArray("dna_lessons")),
            recentTrades = dnaRecent,
        )

        val lbArr = j.optJSONArray("market_leaderboard")
        val leaderboard = if (lbArr == null) emptyList() else (0 until lbArr.length()).mapNotNull { i ->
            val o = lbArr.optJSONObject(i) ?: return@mapNotNull null
            MarketLeaderboardItem(
                symbol = o.optString("symbol"),
                name = o.optString("name").ifBlank { o.optString("symbol") },
                wins = o.optInt("wins", 0),
                losses = o.optInt("losses", 0),
                total = o.optInt("total", 0),
                winRatePct = o.optDouble("win_rate_pct", 0.0),
                netPnlUsd = o.optDouble("net_pnl_usd", 0.0),
                tier = o.optString("tier", "DEMO LAB"),
                tierReason = o.optString("tier_reason", ""),
            )
        }

        LearningReport(
            enabled = j.optBoolean("enabled", true),
            lastRunUtc = j.optString("last_run_utc").ifBlank { null },
            totalAnalyzed = attr.optInt("total_analyzed", 0),
            overallWinRate = attr.optDouble("overall_win_rate", 0.0),
            coreRules = strList(pb.optJSONArray("core_rules")),
            marketRules = rules,
            lessons = strList(pb.optJSONArray("lessons_learned")),
            working = parsePatterns(attr.optJSONArray("whats_working")),
            failing = parsePatterns(attr.optJSONArray("whats_failing")),
            running = j.optBoolean("running", false),
            progressPct = j.optDouble("progress_pct", 0.0).toFloat(),
            progressMessage = j.optString("progress_message"),
            dna = dnaSummary,
            marketLeaderboard = leaderboard,
        )
    }

    suspend fun runLearningNow() = withContext(Dispatchers.IO) {
        postJson("/api/learning/run")
    }

    suspend fun streamBacktest(
        symbol: String,
        strategy: String = "auto",
        entryMode: String,
        tp2R: Double,
        useTrend: Boolean,
        onEvent: (JSONObject) -> Unit,
    ) = withContext(Dispatchers.IO) {
        val payload = JSONObject()
            .put("symbol", symbol)
            .put("strategy", strategy)
            .put("months", 6)
            .put("balance", 1000.0)
            .put("entry_mode", entryMode)
            .put("min_confluence_score", 75)
            .put("tp2_r", tp2R)
            .put("use_h1_ema_filter", useTrend)
            .put("use_session_filter", true)

        val req = Request.Builder()
            .url("$baseUrl/api/backtest/stream")
            .post(payload.toString().toRequestBody(jsonMedia))
            .build()

        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) {
                throw IOException(parseError(resp.body?.string().orEmpty(), resp.code))
            }
            val source = resp.body?.source() ?: throw IOException("Empty stream")
            while (!source.exhausted()) {
                val line = source.readUtf8Line() ?: break
                if (line.startsWith("data:")) {
                    val jsonStr = line.removePrefix("data:").trim()
                    if (jsonStr.isNotEmpty()) {
                        onEvent(JSONObject(jsonStr))
                    }
                }
            }
        }
    }

    suspend fun getScalpStatus(): ScalpLabStatus = withContext(Dispatchers.IO) {
        val j = getJson("/api/scalp/status")
        fun parseCard(o: JSONObject?): ScalpModeScorecard {
            if (o == null) return ScalpModeScorecard()
            return ScalpModeScorecard(
                totalTrades = o.optInt("total_trades", 0),
                wins = o.optInt("wins", 0),
                losses = o.optInt("losses", 0),
                winRatePct = o.optDouble("win_rate_pct", 0.0),
                profitFactor = o.optDouble("profit_factor", 0.0),
                netPnlUsd = o.optDouble("net_pnl_usd", 0.0),
                avgR = o.optDouble("avg_r", 0.0),
                avgHoldMin = o.optDouble("avg_hold_min", 0.0),
                maxDrawdownUsd = o.optDouble("max_drawdown_usd", 0.0),
            )
        }
        val cb = j.optJSONObject("circuit_breaker")
        val sbArr = j.optJSONArray("strength_board") ?: JSONArray()
        val board = (0 until sbArr.length()).mapNotNull { i ->
            val r = sbArr.optJSONObject(i) ?: return@mapNotNull null
            ScalpStrengthRow(
                symbol = r.optString("symbol"),
                name = r.optString("name", r.optString("symbol")),
                score = r.optInt("score", 0),
                regime = r.optString("regime", "WAIT"),
                direction = r.optString("direction", "NEUTRAL"),
                m15Adx = if (r.isNull("m15_adx")) null else r.optDouble("m15_adx"),
                scalpReady = r.optBoolean("scalp_ready", false),
                reason = r.optString("reason", ""),
                h4Bias = r.optString("h4_bias", "NEUTRAL"),
                indicatorVerdict = r.optString("indicator_verdict", ""),
                htfGateOk = r.optBoolean("htf_gate_ok", true),
                htfGateReason = if (r.isNull("htf_gate_reason")) null else r.optString("htf_gate_reason").ifBlank { null },
            )
        }
        val newsArr = j.optJSONArray("upcoming_news") ?: JSONArray()
        val newsList = (0 until newsArr.length()).mapNotNull { i ->
            val ev = newsArr.optJSONObject(i) ?: return@mapNotNull null
            ScalpNewsEvent(
                currency = ev.optString("currency"),
                title = ev.optString("title"),
                impact = ev.optString("impact", "High"),
                epoch = ev.optLong("epoch", 0L),
                forecast = ev.optString("forecast", ""),
                previous = ev.optString("previous", ""),
                actual = ev.optString("actual", ""),
                elapsedMin = ev.optDouble("elapsed_min", 0.0),
                postNewsWindow = ev.optBoolean("post_news_window", false),
            )
        }
        val slObj = j.optJSONObject("scalp_learning")
        val slMin = slObj?.optInt("min_trades_per_symbol", 10) ?: 10
        val srObj = slObj?.optJSONObject("symbol_rules")
        val learnedList = mutableListOf<ScalpLearnedRule>()
        if (srObj != null) {
            val keys = srObj.keys()
            while (keys.hasNext()) {
                val k = keys.next()
                val r = srObj.optJSONObject(k) ?: continue
                val rArr = r.optJSONArray("reasons") ?: JSONArray()
                val reasons = (0 until rArr.length()).mapNotNull { idx ->
                    rArr.optString(idx).takeIf { it.isNotBlank() }
                }
                learnedList.add(
                    ScalpLearnedRule(
                        symbol = r.optString("symbol", k),
                        sampleSize = r.optInt("sample_size", 0),
                        minRequired = r.optInt("min_required", slMin),
                        ready = r.optBoolean("ready", false),
                        winRatePct = r.optDouble("win_rate_pct", 0.0),
                        profitFactor = r.optDouble("profit_factor", 0.0),
                        netPnlUsd = r.optDouble("net_pnl_usd", 0.0),
                        autoPaused = r.optBoolean("auto_paused", false),
                        minAdxStrong = r.optDouble("min_adx_strong", 28.0),
                        minScalpScore = r.optInt("min_scalp_score", 70),
                        ratchetArmR = r.optDouble("ratchet_arm_r", 1.35),
                        ratchetLockR = r.optDouble("ratchet_lock_r", 0.90),
                        reasons = reasons,
                    )
                )
            }
        }
        val lbArr = j.optJSONArray("scalp_leaderboard") ?: JSONArray()
        val scalpLb = (0 until lbArr.length()).mapNotNull { i ->
            val r = lbArr.optJSONObject(i) ?: return@mapNotNull null
            ScalpLeaderboardRow(
                symbol = r.optString("symbol"),
                name = r.optString("name", r.optString("symbol")),
                wins = r.optInt("wins", 0),
                losses = r.optInt("losses", 0),
                total = r.optInt("total", 0),
                winRatePct = r.optDouble("win_rate_pct", 0.0),
                profitFactor = r.optDouble("profit_factor", 0.0),
                netPnlUsd = r.optDouble("net_pnl_usd", 0.0),
                tier = r.optString("tier", "WAITING"),
                tierReason = r.optString("tier_reason", ""),
            )
        }
        val realCb = j.optJSONObject("scalp_real_circuit_breaker")
        val realSymsArr = j.optJSONArray("scalp_real_symbols")
        val realSyms = mutableListOf<String>()
        if (realSymsArr != null) {
            for (i in 0 until realSymsArr.length()) {
                val s = realSymsArr.optString(i, "")
                if (s.isNotBlank()) realSyms.add(s)
            }
        }
        ScalpLabStatus(
            enabled = j.optBoolean("enabled", false),
            fxScalpingEnabled = j.optBoolean("fx_scalping_enabled", true),
            newsScalpingEnabled = j.optBoolean("news_scalping_enabled", false),
            scalpRealEnabled = j.optBoolean("scalp_real_enabled", false),
            scalpRealEarlyTrail = j.optBoolean("scalp_real_early_trail", true),
            scalpRealStakeUsd = j.optDouble("scalp_real_stake_usd", 1.0),
            scalpRealSymbols = if (realSyms.isNotEmpty()) realSyms else listOf("R_50", "1HZ50V"),
            scalpRealDailyTrades = realCb?.optInt("daily_trades_opened", 0) ?: 0,
            scalpRealLossStreak = realCb?.optInt("global_loss_streak", 0) ?: 0,
            scalpRealPauseRemainingSec = realCb?.optInt("global_pause_remaining_sec", 0) ?: 0,
            enableInvalidationCut = j.optBoolean("enable_invalidation_cut", false),
            riskPerTradePct = j.optDouble("risk_per_trade_pct", 0.5),
            tpR = j.optDouble("tp_r", 2.0),
            openScalpCount = j.optInt("open_scalp_count", 0),
            maxTotalOpen = j.optInt("max_total_open", 0),
            maxOpenPerSymbol = j.optInt("max_open_per_symbol", 1),
            dailyRealizedPnlUsd = cb?.optDouble("daily_realized_pnl_usd", 0.0) ?: 0.0,
            dailyLocked = cb?.optBoolean("daily_locked", false) ?: false,
            globalLossStreak = cb?.optInt("global_loss_streak", 0) ?: 0,
            globalPauseRemainingSec = cb?.optInt("global_pause_remaining_sec", 0) ?: 0,
            scalpScorecard = parseCard(j.optJSONObject("scalp_scorecard")),
            dayScorecard = parseCard(j.optJSONObject("day_scorecard")),
            scalpLeaderboard = scalpLb,
            strengthBoard = board,
            upcomingNews = newsList,
            scalpLearningMinTrades = slMin,
            scalpLearnedRules = learnedList,
        )
    }

    suspend fun unpauseScalpSymbol(symbol: String): Boolean = withContext(Dispatchers.IO) {
        val resp = postJson("/api/scalp/learning/unpause", JSONObject().put("symbol", symbol))
        resp.optBoolean("ok", true)
    }

    suspend fun toggleScalpMode(
        enabled: Boolean,
        enableInvalidationCut: Boolean? = null,
        newsScalpingEnabled: Boolean? = null,
        scalpRealEnabled: Boolean? = null,
        scalpRealEarlyTrail: Boolean? = null,
        fxScalpingEnabled: Boolean? = null,
    ): Boolean =
        withContext(Dispatchers.IO) {
            val body = JSONObject().put("enabled", enabled)
            if (enableInvalidationCut != null) {
                body.put("enable_invalidation_cut", enableInvalidationCut)
            }
            if (fxScalpingEnabled != null) {
                body.put("fx_scalping_enabled", fxScalpingEnabled)
            }
            if (newsScalpingEnabled != null) {
                body.put("news_scalping_enabled", newsScalpingEnabled)
            }
            if (scalpRealEnabled != null) {
                body.put("scalp_real_enabled", scalpRealEnabled)
            }
            if (scalpRealEarlyTrail != null) {
                body.put("scalp_real_early_trail", scalpRealEarlyTrail)
            }
            val resp = postJson("/api/scalp/toggle", body)
            resp.optBoolean("enabled", enabled)
        }

    fun openQuotesWebSocket(
        onPrices: (Map<String, Double>) -> Unit,
        onClosed: () -> Unit,
    ): WebSocket {
        val wsBase = baseUrl.replaceFirst("https://", "wss://").replaceFirst("http://", "ws://")
        val req = Request.Builder().url("$wsBase/ws/quotes").build()
        return client.newWebSocket(
            req,
            object : WebSocketListener() {
                override fun onMessage(webSocket: WebSocket, text: String) {
                    runCatching {
                        val obj = JSONObject(text)
                        if (obj.optString("type") == "quotes") {
                            val pricesObj = obj.optJSONObject("prices") ?: return
                            val out = HashMap<String, Double>(pricesObj.length())
                            val keys = pricesObj.keys()
                            while (keys.hasNext()) {
                                val sym = keys.next()
                                val px = pricesObj.optDouble(sym, Double.NaN)
                                if (!px.isNaN() && px > 0.0) out[sym] = px
                            }
                            if (out.isNotEmpty()) onPrices(out)
                        }
                    }
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    onClosed()
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    onClosed()
                }
            },
        )
    }
}
