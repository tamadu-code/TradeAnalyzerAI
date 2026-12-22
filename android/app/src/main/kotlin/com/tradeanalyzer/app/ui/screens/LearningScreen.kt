package com.tradeanalyzer.app.ui.screens

import androidx.compose.foundation.background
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
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.data.LearningReport
import com.tradeanalyzer.app.data.MarketRuleItem
import com.tradeanalyzer.app.data.PatternInsight
import com.tradeanalyzer.app.data.PlainEnglish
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

    LaunchedEffect(Unit) {
        if (report == null) onLoadLearning()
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

        // 2. Plain-English 5-Step Strategy Rules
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
