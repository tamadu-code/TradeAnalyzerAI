package com.tradeanalyzer.app.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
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
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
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
        contentPadding = PaddingValues(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        // Header
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column {
                    Text(
                        text = "Bot Self-Learning",
                        color = c.textPrimary,
                        fontSize = 22.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        text = "How your assistant reviews past trades & gets smarter",
                        color = c.textMuted,
                        fontSize = 13.sp,
                    )
                }
                Icon(
                    imageVector = Icons.Rounded.Psychology,
                    contentDescription = null,
                    tint = c.cyan,
                    modifier = Modifier.size(30.dp),
                )
            }
        }

        // Summary Stats + Owner Action
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = c.surface),
                border = BorderStroke(1.dp, c.border),
                shape = RoundedCornerShape(18.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        LearningStatBox(
                            label = "Trades Studied",
                            value = "${report?.totalAnalyzed ?: 0}",
                            accent = c.cyan,
                            modifier = Modifier.weight(1f),
                        )
                        LearningStatBox(
                            label = "Overall Win Rate",
                            value = "${"%.1f".format(report?.overallWinRate ?: 0.0)}%",
                            accent = c.emerald,
                            modifier = Modifier.weight(1f),
                        )
                    }

                    Text(
                        text = "Every 24 hours, the bot reviews all finished demo trades, measures which markets are winning, and automatically pauses any market that starts losing.",
                        color = c.textMuted,
                        fontSize = 12.sp,
                        lineHeight = 18.sp,
                    )

                    if (isOwner) {
                        Button(
                            onClick = onRunCycle,
                            enabled = !state.learningBusy,
                            colors = ButtonDefaults.buttonColors(
                                containerColor = c.cyan,
                                contentColor = if (c.isDark) Color(0xFF041318) else Color.White,
                            ),
                            shape = RoundedCornerShape(12.dp),
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(46.dp),
                        ) {
                            if (state.learningBusy) {
                                CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                                Spacer(Modifier.width(8.dp))
                                Text("Running Learning Cycle...", fontWeight = FontWeight.Bold)
                            } else {
                                Icon(Icons.Rounded.Refresh, contentDescription = null, modifier = Modifier.size(18.dp))
                                Spacer(Modifier.width(6.dp))
                                Text("Run Learning Cycle Now", fontWeight = FontWeight.Bold)
                            }
                        }
                    }
                }
            }
        }

        // Plain-English 5-Step Strategy Rules
        item {
            val rules = report?.coreRules?.takeIf { it.isNotEmpty() } ?: listOf(
                "1. Only trade in the direction of the bigger 4-hour trend.",
                "2. Wait patiently for price to pull back into a strong support or resistance zone.",
                "3. Require at least 75% confidence score before placing any trade.",
                "4. Take half your profit early and move the Safety Stop to break-even so a winner never turns into a loser.",
                "5. Automatically pause any market that underperforms until its health recovers.",
            )
            Card(
                colors = CardDefaults.cardColors(containerColor = c.surface),
                border = BorderStroke(1.dp, c.border),
                shape = RoundedCornerShape(18.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(
                        text = "How the Bot Decides Every Trade",
                        color = c.textPrimary,
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    rules.forEach { rule ->
                        Row(
                            verticalAlignment = Alignment.Top,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Icon(
                                imageVector = Icons.Rounded.AutoGraph,
                                contentDescription = null,
                                tint = c.emerald,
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
                    }
                }
            }
        }

        // Active Learned Rules Per Market
        val marketRules = report?.marketRules.orEmpty()
        if (marketRules.isNotEmpty()) {
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = c.surface),
                    border = BorderStroke(1.dp, c.border),
                    shape = RoundedCornerShape(18.dp),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(
                        modifier = Modifier.padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Text(
                            text = "Active Rules Per Market",
                            color = c.textPrimary,
                            fontSize = 15.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        marketRules.forEach { mr ->
                            val isActive = mr.status.equals("ACTIVE", ignoreCase = true)
                            val badgeColor = if (isActive) c.emerald else c.amber
                            Surface(
                                color = c.surfaceElevated,
                                shape = RoundedCornerShape(12.dp),
                                border = BorderStroke(1.dp, c.border),
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Column(
                                    modifier = Modifier.padding(12.dp),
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
                                        Surface(
                                            color = badgeColor.copy(alpha = 0.16f),
                                            shape = RoundedCornerShape(999.dp),
                                        ) {
                                            Text(
                                                text = if (isActive) "ACTIVE" else "PAUSED",
                                                color = badgeColor,
                                                fontSize = 10.sp,
                                                fontWeight = FontWeight.ExtraBold,
                                                modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
                                            )
                                        }
                                    }
                                    if (mr.headline.isNotBlank()) {
                                        Text(
                                            text = mr.headline,
                                            color = c.textPrimary,
                                            fontSize = 12.sp,
                                            fontWeight = FontWeight.Medium,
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
                            }
                        }
                    }
                }
            }
        }

        // What's Working & Where It Struggled
        val workingPatterns = report?.working.orEmpty()
        val failingPatterns = report?.failing.orEmpty()
        if (workingPatterns.isNotEmpty() || failingPatterns.isNotEmpty()) {
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = c.surface),
                    border = BorderStroke(1.dp, c.border),
                    shape = RoundedCornerShape(18.dp),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(
                        modifier = Modifier.padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Text(
                            text = "What's Working vs. What Was Filtered Out",
                            color = c.textPrimary,
                            fontSize = 15.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        workingPatterns.take(4).forEach { p ->
                            InsightRow(insight = p, positive = true)
                        }
                        failingPatterns.take(4).forEach { p ->
                            InsightRow(insight = p, positive = false)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun LearningStatBox(
    label: String,
    value: String,
    accent: Color,
    modifier: Modifier = Modifier,
) {
    val c = LocalBrandColors.current
    Surface(
        color = c.surfaceElevated,
        shape = RoundedCornerShape(14.dp),
        border = BorderStroke(1.dp, c.border),
        modifier = modifier,
    ) {
        Column(modifier = Modifier.padding(12.dp)) {
            Text(text = label, color = c.textMuted, fontSize = 11.sp)
            Spacer(Modifier.height(4.dp))
            Text(
                text = value,
                color = accent,
                fontSize = 22.sp,
                fontWeight = FontWeight.ExtraBold,
                fontFamily = FontFamily.Monospace,
            )
        }
    }
}

@Composable
private fun InsightRow(insight: PatternInsight, positive: Boolean) {
    val c = LocalBrandColors.current
    val col = if (positive) c.emerald else c.coral
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 4.dp),
        verticalAlignment = Alignment.Top,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(
            imageVector = if (positive) Icons.Rounded.CheckCircle else Icons.Rounded.WarningAmber,
            contentDescription = null,
            tint = col,
            modifier = Modifier
                .padding(top = 2.dp)
                .size(18.dp),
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

@Preview(name = "Learning Dark", showBackground = true, widthDp = 390, heightDp = 780)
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
