package com.tradeanalyzer.app.data

data class UserProfile(
    val id: String,
    val email: String,
    val name: String,
    val role: String, // "owner" | "friend"
    val active: Boolean,
    val riskPct: Double,
    val executionMode: String,
    val accountMode: String,
    val derivAccountId: String?,
    val derivCurrency: String,
    val derivBalance: Double,
    val brokerConnected: Boolean,
    val telegramChatId: String?,
    val riskMode: String = "pct",
    val riskUsd: Double = 0.0,
    val targetRr: Double = 2.0,
    val plan: String = "free",
    val isPro: Boolean = false,
    val proLabel: String = "Free",
    val proDaysLeft: Int? = null,
) {
    val isOwner: Boolean get() = role == "owner"
    val hasProAccess: Boolean get() = isOwner || isPro
    val initials: String
        get() = name.split(" ").filter { it.isNotBlank() }.take(2)
            .joinToString("") { it.first().uppercase() }.ifEmpty { "AI" }
}

data class ProOffer(
    val priceLabel: String = "$15 / month",
    val paymentInfo: String = "Early-Bird Launch ($15/mo locked forever — regular $25/mo). Option 1: Pay $15/mo (or Naira equivalent) & send your account email for instant Pro activation. Option 2: Open & fund a Deriv account via 'Create Free Deriv' and send your Deriv ID + email to get your first 30 days of Pro FREE!",
    val paymentUrl: String = "",
    val communityUrl: String = "",
)

data class AuthStatus(
    val hasOwner: Boolean,
    val authenticated: Boolean,
    val user: UserProfile?,
    val dbBackend: String,
    val openSignup: Boolean = false,
    val derivSignupUrl: String = "https://deriv.com/signup/",
    val proOffer: ProOffer = ProOffer(),
)

data class RiskShieldSummary(
    val balance: Double = 0.0,
    val riskMode: String = "pct",
    val riskPerTradeUsd: Double = 1.0,
    val effectiveRiskPct: Double = 1.0,
    val maxFixedUsd: Double = 1.0,
    val wasCapped: Boolean = false,
    val dailyLossLockPct: Double = 3.0,
    val dailyLossLockUsd: Double = 3.0,
    val maxDrawdownKillPct: Double = 10.0,
    val maxDrawdownKillUsd: Double = 10.0,
    val maxOpenTrades: Int = 3,
    val targetRr: Double = 2.0,
    val defaultTargetUsd: Double = 2.0,
    val momentumWatchR: Double = 1.5,
    val momentumWatchUsd: Double = 1.5,
    val highRiskWarning: String? = null,
)

data class AccountSummary(
    val connected: Boolean,
    val accountId: String = "",
    val accountType: String = "demo",
    val currency: String = "USD",
    val balance: Double = 0.0,
    val reason: String? = null,
    val riskShield: RiskShieldSummary? = null,
    val isPracticeWallet: Boolean = false,
    val derivSignupUrl: String = "https://deriv.com/signup/",
)

data class OpenTrade(
    val contractId: Long,
    val symbol: String,
    val contractType: String,
    val buyPrice: Double,
    val entrySpot: Double?,
    val currentSpot: Double?,
    val profit: Double,
    val profitPct: Double,
    val trailingActive: Boolean = false,
    val trailingArmR: Double = 1.15,
    val momentumGuardActive: Boolean = false,
    val momentumGuardR: Double = 1.5,
    val trailingFloorUsd: Double? = null,
    val trailingPeakUsd: Double? = null,
    val purchaseTime: Long = 0L,
    val tradeMode: String = "day",
    val scalpKind: String? = null,
)

data class TradeDiagnosisFact(
    val label: String,
    val value: String,
)

data class TradeDiagnosis(
    val hasDna: Boolean,
    val won: Boolean,
    val headline: String,
    val outcomeSummary: String,
    val whyItHappened: List<String>,
    val whatBotLearned: String,
    val facts: List<TradeDiagnosisFact>,
)

data class ClosedTrade(
    val contractId: Long,
    val shortcode: String,
    val buyPrice: Double,
    val sellPrice: Double,
    val profit: Double,
    val sellTime: Long,
    val diagnosis: TradeDiagnosis? = null,
    val purchaseTime: Long = 0L,
    val tradeMode: String = "day",
    val scalpKind: String? = null,
)

data class CandlePoint(
    val epoch: Long,
    val open: Double,
    val high: Double,
    val low: Double,
    val close: Double,
)

data class ScannerInfo(
    val symbol: String,
    val strategy: String,
    val running: Boolean,
    val warmedUp: Boolean,
    val bias: String,
    val activeZones: Int,
    val lastPrice: Double?,
    val secondaryStrategy: String? = null,
    val setupTimeframe: String = "M15",
    val setupTimeframeLabel: String = "M15",
    val paused: Boolean = false,
    val realMoneyApproved: Boolean = true,
)

data class JournalEntry(
    val time: String,
    val symbol: String,
    val stage: String,
    val message: String,
)

data class PendingSignalItem(
    val id: String,
    val symbol: String,
    val direction: String,
    val entry: Double,
    val stopLoss: Double,
    val tp1: Double,
    val tp2: Double,
    val tp2R: Double,
    val score: Int,
    val reason: String,
    val secondsRemaining: Int,
    val currentPrice: Double?,
    val entryStillValid: Boolean,
    val invalidReason: String?,
)

data class MarketRuleItem(
    val symbol: String,
    val status: String,
    val headline: String,
    val plainRule: String,
)

data class PatternInsight(
    val pattern: String,
    val trades: Int,
    val winRate: Double,
    val netPnl: Double,
    val summary: String,
)

data class TradeDnaItem(
    val contractId: String,
    val symbol: String,
    val direction: String,
    val strategy: String,
    val h4Bias: String,
    val h1Bias: String,
    val adx: Double?,
    val rsi: Double?,
    val mfeUsd: Double,
    val maeUsd: Double,
    val profitLocked: Boolean,
    val closed: Boolean,
    val won: Boolean?,
    val pnlUsd: Double?,
    val diagnosisTags: List<String>,
    val diagnosis: TradeDiagnosis? = null,
)

data class TradeDnaSummary(
    val totalRecorded: Int = 0,
    val totalClosedDiagnosed: Int = 0,
    val minTradesForTweak: Int = 8,
    val dnaLessons: List<String> = emptyList(),
    val recentTrades: List<TradeDnaItem> = emptyList(),
)

data class MarketLeaderboardItem(
    val symbol: String,
    val name: String,
    val wins: Int,
    val losses: Int,
    val total: Int,
    val winRatePct: Double,
    val netPnlUsd: Double,
    val tier: String,
    val tierReason: String = "",
)

data class LearningReport(
    val enabled: Boolean,
    val lastRunUtc: String?,
    val totalAnalyzed: Int,
    val overallWinRate: Double,
    val coreRules: List<String>,
    val marketRules: List<MarketRuleItem>,
    val lessons: List<String>,
    val working: List<PatternInsight>,
    val failing: List<PatternInsight>,
    val running: Boolean = false,
    val progressPct: Float = 0f,
    val progressMessage: String = "",
    val dna: TradeDnaSummary = TradeDnaSummary(),
    val marketLeaderboard: List<MarketLeaderboardItem> = emptyList(),
)

data class InviteItem(
    val code: String,
    val used: Boolean,
    val usedBy: String?,
    val createdUtc: String,
)

data class SimTradeEvent(
    val tradeId: Int,
    val date: String,
    val direction: String,
    val exitReason: String,
    val pnl: Double,
)

data class SimulationProgress(
    val running: Boolean = false,
    val finished: Boolean = false,
    val pct: Float = 0f,
    val message: String = "",
    val equity: Double = 1000.0,
    val netPnl: Double = 0.0,
    val trades: Int = 0,
    val wins: Int = 0,
    val losses: Int = 0,
    val winRatePct: Double = 0.0,
    val equityCurve: List<Double> = emptyList(),
    val recentTrades: List<SimTradeEvent> = emptyList(),
    val error: String? = null,
)

object PlainEnglish {
    val MARKETS = listOf(
        "R_10" to "Vol 10",
        "R_25" to "Vol 25",
        "R_50" to "Vol 50",
        "R_75" to "Vol 75",
        "R_100" to "Vol 100",
        "1HZ25V" to "Vol 25 (1s)",
        "1HZ50V" to "Vol 50 (1s)",
        "1HZ75V" to "Vol 75 (1s)",
        "1HZ100V" to "Vol 100 (1s)",
        "JD50" to "Jump 50",
        "frxEURUSD" to "EUR/USD",
        "frxGBPUSD" to "GBP/USD",
        "frxUSDJPY" to "USD/JPY",
        "frxGBPJPY" to "GBP/JPY",
        "frxEURJPY" to "EUR/JPY",
        "frxXAUUSD" to "Gold",
        "cryBTCUSD" to "Bitcoin",
        "cryETHUSD" to "Ethereum",
    )

    fun marketName(sym: String): String = when (sym) {
        "R_10" -> "Volatility 10"
        "R_25" -> "Volatility 25"
        "R_50" -> "Volatility 50"
        "R_75" -> "Volatility 75"
        "R_100" -> "Volatility 100"
        "1HZ25V" -> "Volatility 25 (1s)"
        "1HZ50V" -> "Volatility 50 (1s)"
        "1HZ75V" -> "Volatility 75 (1s)"
        "1HZ100V" -> "Volatility 100 (1s)"
        "JD50" -> "Jump 50"
        "frxEURUSD" -> "EUR / USD"
        "frxGBPUSD" -> "GBP / USD"
        "frxUSDJPY" -> "USD / JPY"
        "frxGBPJPY" -> "GBP / JPY"
        "frxEURJPY" -> "EUR / JPY"
        "frxXAUUSD" -> "Gold / USD"
        "cryBTCUSD" -> "Bitcoin / USD"
        "cryETHUSD" -> "Ethereum / USD"
        else -> sym
    }

    fun directionLabel(dir: String): String = when (dir.uppercase()) {
        "LONG", "MULTUP" -> "BUY (Up)"
        "SHORT", "MULTDOWN" -> "SELL (Down)"
        else -> dir
    }

    fun trendLabel(bias: String): String = when (bias.uppercase()) {
        "LONG" -> "Going Up"
        "SHORT" -> "Going Down"
        else -> "Sideways"
    }

    fun exitReason(code: String): String = when (code) {
        "TP2" -> "Main Profit Goal Reached"
        "TP1_FULL" -> "1st Profit Goal Reached"
        "STOP_LOSS" -> "Safety Stop Hit"
        "BREAKEVEN_SL" -> "Closed at Break-Even"
        "END_OF_DATA" -> "End of Test Period"
        else -> code
    }

    fun shortcodeLabel(sc: String): String {
        val m = Regex("^(MULTUP|MULTDOWN)_(R_\\d+|FRX[A-Z]+|CRY[A-Z]+|[A-Z0-9]+)_", RegexOption.IGNORE_CASE).find(sc)
            ?: return sc
        val dir = directionLabel(m.groupValues[1])
        val raw = m.groupValues[2]
        val sym = when {
            raw.uppercase().startsWith("FRX") -> "frx" + raw.substring(3).uppercase()
            raw.uppercase().startsWith("CRY") -> "cry" + raw.substring(3).uppercase()
            else -> raw.uppercase()
        }
        return "$dir · ${marketName(sym)}"
    }

    fun computeLocalRiskShield(
        balance: Double,
        riskPct: Double,
        riskMode: String,
        riskUsd: Double,
        isOwner: Boolean,
        targetRr: Double = 2.0,
    ): RiskShieldSummary {
        val bal = balance.coerceAtLeast(0.0)
        val mode = if (riskMode.equals("fixed_usd", ignoreCase = true)) "fixed_usd" else "pct"
        val maxPct = if (isOwner) 2.0 else 1.0
        val clampedPct = riskPct.coerceIn(0.25, maxPct)
        val reqUsd = riskUsd.coerceAtLeast(0.0)
        val maxAllowedRr = when {
            bal <= 0.0 -> 2.0
            bal < 50.0 -> 1.5
            bal < 200.0 -> 2.0
            bal < 500.0 -> 2.5
            else -> 4.0
        }
        val reqRr = targetRr.coerceIn(1.5, 4.0)
        val rr = if (bal > 0.0) minOf(reqRr, maxAllowedRr) else reqRr
        val watchR = (rr * 0.70).coerceAtLeast(1.05)
        val maxFixed = if (bal > 0.0) (bal * 0.06).coerceAtLeast(1.0) else reqUsd.coerceAtLeast(1.0)

        var actualUsd: Double
        var wasCapped = false
        val effPct: Double
        if (mode == "fixed_usd" && reqUsd > 0.0) {
            val desired = reqUsd.coerceAtLeast(1.0)
            if (bal > 0.0 && desired > maxFixed) {
                actualUsd = maxFixed
                wasCapped = true
            } else {
                actualUsd = desired
            }
            effPct = if (bal > 0.0) (actualUsd / bal) * 100.0 else clampedPct
        } else {
            actualUsd = if (bal > 0.0) (bal * (clampedPct / 100.0)).coerceAtLeast(1.0) else 1.0
            effPct = if (bal > 0.0) (actualUsd / bal) * 100.0 else clampedPct
        }

        val dailyPct = (effPct * 3.0).coerceIn(3.0, 15.0)
        val ddPct = (effPct * 10.0).coerceIn(10.0, 30.0)
        val dailyUsd = if (bal > 0.0) bal * (dailyPct / 100.0) else actualUsd * 3.0
        val ddUsd = if (bal > 0.0) bal * (ddPct / 100.0) else actualUsd * 10.0
        val maxOpen = when {
            bal < 100.0 -> 2
            bal < 500.0 -> 3
            else -> 5
        }
        val warn = when {
            bal > 0.0 && reqRr > maxAllowedRr -> {
                val nextTier = if (bal < 50.0) "$50 for 1:2.0" else if (bal < 200.0) "$200 for 1:2.5" else "$500+ for all goals"
                "Profit Goal auto-locked at 1:$maxAllowedRr for your $${"%.2f".format(bal)} balance (reach $nextTier)."
            }
            effPct > 2.5 -> "Aggressive risk (${"%.1f".format(effPct)}% / trade). Auto-shields cap daily loss at -$${"%.2f".format(dailyUsd)} (${"%.1f".format(dailyPct)}%) and max $maxOpen open trades."
            wasCapped -> "Requested $${"%.2f".format(reqUsd)} exceeded the 6% safety ceiling and was capped at $${"%.2f".format(actualUsd)}/trade."
            else -> null
        }
        return RiskShieldSummary(
            balance = bal,
            riskMode = if (mode == "fixed_usd" && reqUsd > 0.0) "fixed_usd" else "pct",
            riskPerTradeUsd = actualUsd,
            effectiveRiskPct = effPct,
            maxFixedUsd = maxFixed,
            wasCapped = wasCapped,
            dailyLossLockPct = dailyPct,
            dailyLossLockUsd = dailyUsd,
            maxDrawdownKillPct = ddPct,
            maxDrawdownKillUsd = ddUsd,
            maxOpenTrades = maxOpen,
            targetRr = rr,
            defaultTargetUsd = actualUsd * rr,
            momentumWatchR = watchR,
            momentumWatchUsd = actualUsd * watchR,
            highRiskWarning = warn,
        )
    }

    private val watTz: java.util.TimeZone = java.util.TimeZone.getTimeZone("Africa/Lagos")

    fun formatWatDateTime(epochSec: Long): String {
        if (epochSec <= 0L) return "—"
        val fmt = java.text.SimpleDateFormat("MMM dd, HH:mm", java.util.Locale.US)
        fmt.timeZone = watTz
        return "${fmt.format(java.util.Date(epochSec * 1000L))} WAT"
    }

    fun formatWatTimeOnly(epochSec: Long): String {
        if (epochSec <= 0L) return "—"
        val fmt = java.text.SimpleDateFormat("HH:mm", java.util.Locale.US)
        fmt.timeZone = watTz
        return "${fmt.format(java.util.Date(epochSec * 1000L))} WAT"
    }

    fun formatDuration(startEpochSec: Long, endEpochSec: Long = System.currentTimeMillis() / 1000L): String {
        if (startEpochSec <= 0L || endEpochSec < startEpochSec) return ""
        val diff = (endEpochSec - startEpochSec).coerceAtLeast(0L)
        if (diff < 60L) return "${diff}s"
        val minsTotal = diff / 60L
        val d = minsTotal / 1440L
        val h = (minsTotal % 1440L) / 60L
        val m = minsTotal % 60L
        return when {
            d > 0L -> if (m > 0L) "${d}d ${h}h ${m}m" else "${d}d ${h}h"
            h > 0L -> "${h}h ${m}m"
            else -> "${m}m"
        }
    }
}

data class ProtectionStyleMarket(
    val symbol: String,
    val name: String,
    val effectiveStyle: String = "balanced",
    val overrideStyle: String? = null,
    val goodSaves: Int = 0,
    val closedTooEarly: Int = 0,
    val suggestedStyle: String? = null,
    val suggestionReason: String = "",
)

data class ProtectionStyleConfig(
    val defaultStyle: String = "balanced",
    val overrides: Map<String, String> = emptyMap(),
    val markets: List<ProtectionStyleMarket> = emptyList(),
    val globalRecommendation: String = "",
)

data class ScalpStrengthRow(
    val symbol: String,
    val name: String,
    val score: Int,
    val regime: String,
    val direction: String,
    val m15Adx: Double?,
    val scalpReady: Boolean,
    val reason: String,
    val h4Bias: String = "NEUTRAL",
    val indicatorVerdict: String = "",
    val htfGateOk: Boolean = true,
    val htfGateReason: String? = null,
)

data class ScalpModeScorecard(
    val totalTrades: Int = 0,
    val wins: Int = 0,
    val losses: Int = 0,
    val winRatePct: Double = 0.0,
    val profitFactor: Double = 0.0,
    val netPnlUsd: Double = 0.0,
    val avgR: Double = 0.0,
    val avgHoldMin: Double = 0.0,
    val maxDrawdownUsd: Double = 0.0,
)

data class ScalpNewsEvent(
    val currency: String,
    val title: String,
    val impact: String = "High",
    val epoch: Long = 0L,
    val forecast: String = "",
    val previous: String = "",
    val actual: String = "",
    val elapsedMin: Double = 0.0,
    val postNewsWindow: Boolean = false,
)

data class ScalpLearnedRule(
    val symbol: String,
    val sampleSize: Int = 0,
    val minRequired: Int = 10,
    val ready: Boolean = false,
    val winRatePct: Double = 0.0,
    val profitFactor: Double = 0.0,
    val netPnlUsd: Double = 0.0,
    val autoPaused: Boolean = false,
    val minAdxStrong: Double = 28.0,
    val minScalpScore: Int = 70,
    val ratchetArmR: Double = 1.35,
    val ratchetLockR: Double = 0.90,
    val reasons: List<String> = emptyList(),
)

data class ScalpLeaderboardRow(
    val symbol: String,
    val name: String,
    val wins: Int = 0,
    val losses: Int = 0,
    val total: Int = 0,
    val winRatePct: Double = 0.0,
    val profitFactor: Double = 0.0,
    val netPnlUsd: Double = 0.0,
    val tier: String = "WAITING",
    val tierReason: String = "",
)

data class ScalpLabStatus(
    val enabled: Boolean = false,
    val fxScalpingEnabled: Boolean = true,
    val newsScalpingEnabled: Boolean = false,
    val scalpRealEnabled: Boolean = false,
    val scalpRealEarlyTrail: Boolean = true,
    val scalpRealStakeUsd: Double = 1.0,
    val scalpRealSymbols: List<String> = listOf("R_50", "1HZ50V"),
    val scalpRealDailyTrades: Int = 0,
    val scalpRealLossStreak: Int = 0,
    val scalpRealPauseRemainingSec: Int = 0,
    val enableInvalidationCut: Boolean = false,
    val riskPerTradePct: Double = 0.5,
    val tpR: Double = 2.0,
    val openScalpCount: Int = 0,
    val maxTotalOpen: Int = 0,
    val maxOpenPerSymbol: Int = 1,
    val dailyRealizedPnlUsd: Double = 0.0,
    val dailyLocked: Boolean = false,
    val globalLossStreak: Int = 0,
    val globalPauseRemainingSec: Int = 0,
    val scalpScorecard: ScalpModeScorecard = ScalpModeScorecard(),
    val dayScorecard: ScalpModeScorecard = ScalpModeScorecard(),
    val scalpLeaderboard: List<ScalpLeaderboardRow> = emptyList(),
    val strengthBoard: List<ScalpStrengthRow> = emptyList(),
    val upcomingNews: List<ScalpNewsEvent> = emptyList(),
    val scalpLearningMinTrades: Int = 10,
    val scalpLearnedRules: List<ScalpLearnedRule> = emptyList(),
)
