package com.tradeanalyzer.app.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoGraph
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.data.LearningReport
import com.tradeanalyzer.app.data.MarketRuleItem
import com.tradeanalyzer.app.data.PatternInsight
import com.tradeanalyzer.app.data.PlainEnglish
import com.tradeanalyzer.app.data.TradeDiagnosis
import com.tradeanalyzer.app.data.TradeDnaItem
import com.tradeanalyzer.app.data.TradeDnaSummary
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import com.tradeanalyzer.app.ui.theme.ThemeMode
import com.tradeanalyzer.app.ui.theme.TradeAnalyzerTheme

@Composable
fun LearningScreen(
    state: AppUiState,
    onLoadLearning: () -> Unit,
    onRunCycle: () -> Unit,
) {
    val c = LocalBrandColors.current
    val report = state.learning
    val isOwner = state.user?.isOwner == true
    var selectedDiagnosis by remember { mutableStateOf<TradeDiagnosis?>(null) }
    var activeSection by remember { mutableStateOf("leaderboard") }

    selectedDiagnosis?.let { diag ->
        TradeDiagnosisDialog(
            diagnosis = diag,
            onDismiss = { selectedDiagnosis = null },
        )
    }

    LaunchedEffect(Unit) {
        onLoadLearning()
    }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
    ) {
        // 1. MT5 Dotted Learning Summary
        item {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(c.bg)
                    .padding(vertical = 8.dp),
            ) {
                Mt5KvRow(
                    label = "Trades Studied",
                    value = "${report?.totalAnalyzed ?: 0}",
                    valueColor = c.mt5Blue,
                )
                Mt5KvRow(
                    label = "Overall Win Rate",
                    value = "${"%.1f".format(report?.overallWinRate ?: 0.0)}%",
                    valueColor = c.mt5Green,
                )
                Mt5KvRow(
                    label = "Last Cycle",
                    value = report?.lastRunUtc ?: "Ready",
                    valueColor = c.textMuted,
                )
            }
            if (isOwner) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 8.dp),
                ) {
                    Button(
                        onClick = onRunCycle,
                        enabled = !state.learningBusy,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = c.mt5Blue,
                            contentColor = Color.White,
                        ),
                        shape = RoundedCornerShape(5.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(42.dp),
                    ) {
                        if (state.learningBusy || report?.running == true) {
                            val pct = (report?.progressPct ?: 0f).toInt().coerceIn(0, 100)
                            CircularProgressIndicator(
                                color = Color.White,
                                modifier = Modifier.size(16.dp),
                                strokeWidth = 2.dp,
                            )
                            Spacer(Modifier.width(8.dp))
                            Text("Learning in Cloud ($pct%)...", fontWeight = FontWeight.Bold, fontSize = 13.sp)
                        } else {
                            Icon(Icons.Rounded.Refresh, contentDescription = null, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("Run Learning Cycle Now", fontWeight = FontWeight.Bold, fontSize = 13.sp)
                        }
                    }
                    if (state.learningBusy || report?.running == true) {
                        Spacer(Modifier.height(8.dp))
                        LinearProgressIndicator(
                            progress = { ((report?.progressPct ?: 2f) / 100f).coerceIn(0.02f, 1f) },
                            color = c.mt5Blue,
                            trackColor = c.border,
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(4.dp),
                        )
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = report?.progressMessage?.ifBlank { "Optimizing 13 markets in background (safe to close app)..." }
                                ?: "Optimizing 13 markets in background (safe to close app)...",
                            color = c.textMuted,
                            fontSize = 11.5.sp,
                        )
                    }
                }
            }
            HorizontalDivider(color = c.border, thickness = 1.dp)
        }

        // Compact Section Pill Switcher (eliminates endless vertical scrolling!)
        item {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(c.surface)
                    .padding(horizontal = 12.dp, vertical = 8.dp),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                listOf("leaderboard" to "Leaderboard", "dna" to "DNA & Lessons", "rules" to "Market Rules").forEach { (key, lbl) ->
                    val act = activeSection == key
                    Surface(
                        color = if (act) c.mt5Blue else c.bg,
                        shape = RoundedCornerShape(4.dp),
                        border = BorderStroke(1.dp, if (act) c.mt5Blue else c.border),
                        modifier = Modifier.clickable { activeSection = key },
                    ) {
                        Text(
                            text = lbl,
                            color = if (act) Color.White else c.textPrimary,
                            fontSize = 11.5.sp,
                            fontWeight = if (act) FontWeight.Bold else FontWeight.Medium,
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                        )
                    }
                }
            }
            HorizontalDivider(color = c.border, thickness = 1.dp)
        }

        // 1b. Owner Live Market Leaderboard (Top Performers & Real-Money A-List)
        val leaderboard = report?.marketLeaderboard.orEmpty()
        if (activeSection == "leaderboard" && isOwner && leaderboard.isNotEmpty()) {
            item {
                Mt5SectionBar(
                    title = "Live Market Leaderboard (${leaderboard.size})",
                    trailing = { Mt5TagPill(text = "TOP PERFORMERS", color = c.mt5Green) },
                )
            }
            items(leaderboard.size) { idx ->
                val m = leaderboard[idx]
                val tierColor = when (m.tier) {
                    "REAL A-LIST" -> c.mt5Green
                    "PAUSED" -> c.mt5Red
                    else -> c.amber
                }
                val pnlColor = when {
                    m.total == 0 -> c.textMuted
                    m.netPnlUsd >= 0 -> c.mt5Blue
                    else -> c.mt5Red
                }
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(c.bg)
                        .padding(horizontal = 16.dp, vertical = 9.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    Column(
                        modifier = Modifier.weight(1f),
                        verticalArrangement = Arrangement.spacedBy(2.dp),
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Text(
                                text = "#${idx + 1} ${m.name}",
                                color = c.textPrimary,
                                fontSize = 13.5.sp,
                                fontWeight = FontWeight.Bold,
                            )
                            Mt5TagPill(text = m.tier, color = tierColor)
                        }
                        Text(
                            text = if (m.total > 0) {
                                "${m.wins}W / ${m.losses}L · ${"%.0f".format(m.winRatePct)}% win rate"
                            } else {
                                "Scanning (0 closed trades yet)"
                            },
                            color = c.textMuted,
                            fontSize = 11.5.sp,
                            fontFamily = FontFamily.Monospace,
                        )
                    }
                    Text(
                        text = if (m.total > 0) {
                            "${if (m.netPnlUsd >= 0) "+" else "-"}$${"%.2f".format(kotlin.math.abs(m.netPnlUsd))}"
                        } else "—",
                        color = pnlColor,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.Bold,
                        fontFamily = FontFamily.Monospace,
                    )
                }
                HorizontalDivider(color = c.border, thickness = 0.7.dp)
            }
        }

        // 1b. Trade DNA Flight Recorder & Auto-Tweaks
        if (activeSection == "dna") {
        item {
            val dna = report?.dna ?: TradeDnaSummary()
            Mt5SectionBar(title = "Trade DNA Flight Recorder & Self-Tweaks")
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(c.bg)
                    .padding(vertical = 6.dp),
            ) {
                Mt5KvRow(
                    label = "Live Trades Captured",
                    value = "${dna.totalRecorded}",
                    valueColor = c.mt5Blue,
                )
                Mt5KvRow(
                    label = "Closed Post-Mortems",
                    value = "${dna.totalClosedDiagnosed}",
                    valueColor = c.mt5Green,
                )
                Mt5KvRow(
                    label = "Active DNA Auto-Tweaks",
                    value = "${dna.dnaLessons.size}",
                    valueColor = if (dna.dnaLessons.isNotEmpty()) c.mt5Green else c.textMuted,
                )
            }
            if (dna.dnaLessons.isNotEmpty()) {
                dna.dnaLessons.forEach { lesson ->
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 16.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.Top,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.CheckCircle,
                            contentDescription = null,
                            tint = c.mt5Green,
                            modifier = Modifier
                                .padding(top = 2.dp)
                                .size(16.dp),
                        )
                        Text(
                            text = lesson,
                            color = c.textPrimary,
                            fontSize = 12.5.sp,
                            lineHeight = 18.sp,
                        )
                    }
                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                }
            } else {
                Text(
                    text = "Every live trade records 4H/1H trend, ADX, RSI, and Peak Profit (MFE). Auto-tweaks unlock per market after ${dna.minTradesForTweak} closed live trades with DNA.",
                    color = c.textMuted,
                    fontSize = 12.sp,
                    lineHeight = 17.sp,
                    modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp),
                )
                HorizontalDivider(color = c.border, thickness = 0.8.dp)
            }

            if (dna.recentTrades.isNotEmpty()) {
                dna.recentTrades.take(8).forEach { t ->
                    val statusTag = when {
                        t.closed -> t.diagnosisTags.firstOrNull()?.replace("_", " ")
                            ?: if (t.won == true) "WIN" else "LOSS"
                        t.profitLocked -> "PROFIT LOCK"
                        else -> "TRACKING LIVE"
                    }
                    val tagColor = when {
                        t.closed && t.won == true -> c.mt5Green
                        t.closed -> c.mt5Red
                        t.profitLocked -> c.mt5Green
                        else -> c.mt5Blue
                    }
                    val stratLabel = when (t.strategy) {
                        "mt5_supertrend" -> "SuperTrend"
                        "h4_breakout_retest" -> "H4 Breakout & Retest"
                        "mt5_trendline" -> "Trendline"
                        "mt5_mean_reversion" -> "BB+RSI"
                        "mt5_squeeze_macd" -> "Squeeze+MACD"
                        "forex_trend_pullback" -> "Trend Pullback"
                        "forex_asian_breakout" -> "Asian Breakout"
                        "lsf" -> "L.S.F."
                        else -> t.strategy
                    }
                    val adxStr = t.adx?.let { "ADX ${"%.0f".format(it)}" } ?: "ADX --"
                    val rsiStr = t.rsi?.let { "RSI ${"%.0f".format(it)}" } ?: "RSI --"
                    val pnlText = if (t.closed && t.pnlUsd != null) {
                        val sign = if (t.pnlUsd >= 0) "+" else ""
                        "$sign$${"%.2f".format(t.pnlUsd)}"
                    } else {
                        "Peak +$${"%.2f".format(t.mfeUsd)}"
                    }
                    val pnlColor = if (t.closed && t.pnlUsd != null) {
                        if (t.pnlUsd >= 0) c.mt5Blue else c.mt5Red
                    } else {
                        c.mt5Green
                    }

                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .let { m ->
                                val d = t.diagnosis
                                if (t.closed && d != null) m.clickable { selectedDiagnosis = d } else m
                            }
                            .padding(horizontal = 16.dp, vertical = 9.dp),
                        verticalArrangement = Arrangement.spacedBy(3.dp),
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = "${PlainEnglish.marketName(t.symbol)} · ${PlainEnglish.directionLabel(t.direction)}",
                                color = c.textPrimary,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.Bold,
                            )
                            Text(
                                text = pnlText,
                                color = pnlColor,
                                fontSize = 12.5.sp,
                                fontWeight = FontWeight.Bold,
                                fontFamily = FontFamily.Monospace,
                            )
                        }
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = "$stratLabel · 4H ${t.h4Bias} · $adxStr · $rsiStr",
                                color = c.textMuted,
                                fontSize = 11.5.sp,
                                modifier = Modifier.weight(1f),
                            )
                            Spacer(Modifier.width(8.dp))
                            Mt5TagPill(text = statusTag, color = tagColor)
                        }
                        if (t.closed && t.diagnosis != null) {
                            Text(
                                text = "Tap for plain-English diagnosis ›",
                                color = c.mt5Blue,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                    }
                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                }
            }
        }

        }

        // 2. Plain-English 5-Step Strategy Rules
        if (activeSection == "rules") {
        item {
            val rules = report?.coreRules?.takeIf { it.isNotEmpty() } ?: listOf(
                "1. Only trade in the direction of the bigger 4-hour trend.",
                "2. Wait patiently for price to pull back into a strong support or resistance zone.",
                "3. Require at least 75% confidence score before placing any trade.",
                "4. Take half your profit early and move the Safety Stop to break-even.",
                "5. Automatically pause any market that underperforms until its health recovers.",
            )
            Mt5SectionBar(title = "5-Step Trading Rules")
            rules.forEach { rule ->
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.Top,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Icon(
                        imageVector = Icons.Rounded.AutoGraph,
                        contentDescription = null,
                        tint = c.mt5Blue,
                        modifier = Modifier
                            .padding(top = 2.dp)
                            .size(16.dp),
                    )
                    Text(
                        text = rule,
                        color = c.textPrimary,
                        fontSize = 13.sp,
                        lineHeight = 19.sp,
                    )
                }
                HorizontalDivider(color = c.border, thickness = 0.8.dp)
            }
        }

        // 3. Active Learned Rules Per Market
        val marketRules = report?.marketRules.orEmpty()
        if (marketRules.isNotEmpty()) {
            item {
                Mt5SectionBar(title = "Active Market Rules (${marketRules.size})")
                marketRules.forEach { mr ->
                    val isActive = mr.status.equals("ACTIVE", ignoreCase = true)
                    val badgeColor = if (isActive) c.mt5Green else c.amber
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 16.dp, vertical = 10.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = PlainEnglish.marketName(mr.symbol),
                                color = c.textPrimary,
                                fontSize = 14.sp,
                                fontWeight = FontWeight.Bold,
                            )
                            Mt5TagPill(
                                text = if (isActive) "ACTIVE" else "PAUSED",
                                color = badgeColor,
                            )
                        }
                        if (mr.headline.isNotBlank()) {
                            Text(
                                text = mr.headline,
                                color = c.mt5Blue,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                        if (mr.plainRule.isNotBlank()) {
                            Text(
                                text = mr.plainRule,
                                color = c.textMuted,
                                fontSize = 12.sp,
                                lineHeight = 17.sp,
                            )
                        }
                    }
                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                }
            }
        }

        // 4. What's Working vs Filtered Out
        val workingPatterns = report?.working.orEmpty()
        val failingPatterns = report?.failing.orEmpty()
        if (workingPatterns.isNotEmpty() || failingPatterns.isNotEmpty()) {
            item {
                Mt5SectionBar(title = "Working vs. Filtered Out")
                workingPatterns.take(4).forEach { p ->
                    InsightRow(insight = p, positive = true)
                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                }
                failingPatterns.take(4).forEach { p ->
                    InsightRow(insight = p, positive = false)
                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                }
            }
        }
        }
    }
}

@Composable
private fun InsightRow(insight: PatternInsight, positive: Boolean) {
    val c = LocalBrandColors.current
    val col = if (positive) c.mt5Blue else c.mt5Red
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.Top,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(
            imageVector = if (positive) Icons.Rounded.CheckCircle else Icons.Rounded.WarningAmber,
            contentDescription = null,
            tint = col,
            modifier = Modifier
                .padding(top = 2.dp)
                .size(17.dp),
        )
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = insight.pattern,
                color = c.textPrimary,
                fontSize = 13.sp,
                fontWeight = FontWeight.SemiBold,
            )
            Text(
                text = insight.summary.ifBlank {
                    "${insight.trades} trades · ${"%.1f".format(insight.winRate)}% win rate"
                },
                color = c.textMuted,
                fontSize = 12.sp,
            )
        }
    }
}

@Preview(name = "MT5 Learning Dark", showBackground = true, widthDp = 390, heightDp = 780)
@Composable
private fun LearningPreviewDark() {
    TradeAnalyzerTheme(ThemeMode.DARK) {
        LearningScreen(
            state = AppUiState(
                learning = LearningReport(
                    enabled = true,
                    lastRunUtc = "2026-12-22",
                    totalAnalyzed = 148,
                    overallWinRate = 76.4,
                    coreRules = emptyList(),
                    marketRules = listOf(
                        MarketRuleItem("cryBTCUSD", "ACTIVE", "Profit Score 1.82", "Trading trend pullbacks with 0.85R early profit lock."),
                        MarketRuleItem("R_25", "ACTIVE", "Profit Score 1.64", "High-probability zone bounce setups only."),
                    ),
                    lessons = emptyList(),
                    working = listOf(PatternInsight("Bitcoin Trend Pullback", 42, 78.5, 240.0, "Strongest win rate during London/NY overlap.")),
                    failing = listOf(PatternInsight("Counter-Trend Entries", 18, 31.0, -75.0, "Automatically blocked by higher-timeframe filter.")),
                ),
            ),
            onLoadLearning = {},
            onRunCycle = {},
        )
    }
}
