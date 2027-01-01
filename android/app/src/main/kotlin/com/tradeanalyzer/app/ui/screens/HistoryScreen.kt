package com.tradeanalyzer.app.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.data.ClosedTrade
import com.tradeanalyzer.app.data.PlainEnglish
import com.tradeanalyzer.app.data.TradeDiagnosis
import com.tradeanalyzer.app.data.TradeDiagnosisFact
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import com.tradeanalyzer.app.ui.theme.ThemeMode
import com.tradeanalyzer.app.ui.theme.TradeAnalyzerTheme
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.abs

@Composable
fun HistoryScreen(
    state: AppUiState,
    onOpenDrawer: () -> Unit,
    onRefresh: () -> Unit,
) {
    val c = LocalBrandColors.current
    val isOwner = state.user?.isOwner == true
    val isScalpWs = isOwner && state.workspaceMode.equals("scalp", ignoreCase = true)
    val allDeals = remember(state.closedTrades, isScalpWs) {
        state.closedTrades.filter { d ->
            val isScalp = d.tradeMode.equals("scalp", ignoreCase = true)
            if (isScalpWs) isScalp else !isScalp
        }
    }
    var subFilter by remember(isScalpWs) { mutableStateOf("all") }
    var rangeFilter by remember { mutableStateOf("recent20") }
    var outcomeFilter by remember { mutableStateOf("all") }
    var selectedMonth by remember { mutableStateOf<String?>(null) }

    fun scalpKindOf(d: ClosedTrade): String {
        val k = d.scalpKind?.lowercase(Locale.US)
        if (!k.isNullOrBlank()) return k
        val up = d.shortcode.uppercase(Locale.US)
        return if (up.contains("FRX")) "fx_tech" else "synthetic"
    }

    val subFilterOptions = remember(allDeals, isScalpWs) {
        if (isScalpWs) {
            val synN = allDeals.count { scalpKindOf(it) == "synthetic" }
            val fxTechN = allDeals.count { scalpKindOf(it) == "fx_tech" }
            val fxNewsN = allDeals.count { scalpKindOf(it) == "fx_news" }
            listOf(
                "all" to "All (${allDeals.size})",
                "synthetic" to "Synthetics ($synN)",
                "fx_tech" to "FX Tech ($fxTechN)",
                "fx_news" to "FX News ($fxNewsN)",
            )
        } else {
            val fxN = allDeals.count { it.shortcode.uppercase(Locale.US).contains("FRX") }
            val synN = allDeals.size - fxN
            listOf(
                "all" to "All (${allDeals.size})",
                "synthetic" to "Synthetics ($synN)",
                "forex" to "Forex ($fxN)",
            )
        }
    }

    val watTz = remember { java.util.TimeZone.getTimeZone("Africa/Lagos") }
    val monthFmt = remember {
        SimpleDateFormat("yyyy-MM", Locale.US).apply { timeZone = watTz }
    }
    val monthLabelFmt = remember {
        SimpleDateFormat("MMM yy", Locale.US).apply { timeZone = watTz }
    }
    val recent3Months = remember {
        (0..2).map { offset ->
            val cal = java.util.Calendar.getInstance(watTz)
            cal.add(java.util.Calendar.MONTH, -offset)
            monthFmt.format(cal.time) to monthLabelFmt.format(cal.time)
        }
    }

    val nowSec = System.currentTimeMillis() / 1000L
    val deals = remember(allDeals, subFilter, rangeFilter, outcomeFilter, selectedMonth, isScalpWs) {
        val base = allDeals.filter { d ->
            if (subFilter != "all") {
                if (isScalpWs) {
                    if (scalpKindOf(d) != subFilter) return@filter false
                } else {
                    val isFx = d.shortcode.uppercase(Locale.US).contains("FRX")
                    if (subFilter == "forex" && !isFx) return@filter false
                    if (subFilter == "synthetic" && isFx) return@filter false
                }
            }
            val outcomeOk = when (outcomeFilter) {
                "win" -> d.profit >= 0.0
                "loss" -> d.profit < 0.0
                else -> true
            }
            if (!outcomeOk) return@filter false
            val ep = if (d.sellTime > 0L) d.sellTime else d.purchaseTime
            if (selectedMonth != null) {
                return@filter ep > 0L && monthFmt.format(Date(ep * 1000L)) == selectedMonth
            }
            when (rangeFilter) {
                "7d" -> ep >= nowSec - 7L * 86400L
                "3m" -> ep >= nowSec - 92L * 86400L
                else -> true
            }
        }
        if (rangeFilter == "recent20" && selectedMonth == null) base.take(20) else base
    }

    val totalProfit = deals.sumOf { it.profit }
    val wins = deals.count { it.profit >= 0 }
    val losses = deals.size - wins
    val winRate = if (deals.isNotEmpty()) (wins * 100.0 / deals.size) else 0.0
    val profitColor = if (totalProfit >= 0) c.mt5Blue else c.mt5Red
    var selectedDiagnosis by remember { mutableStateOf<TradeDiagnosis?>(null) }

    selectedDiagnosis?.let { diag ->
        TradeDiagnosisDialog(
            diagnosis = diag,
            onDismiss = { selectedDiagnosis = null },
        )
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
    ) {
        Mt5TopBar(
            title = "History",
            onOpenDrawer = onOpenDrawer,
            actions = {},
        )

        LazyColumn(modifier = Modifier.fillMaxSize()) {
            // 1. Signature MT5 Dotted History Summary Block
            item {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(c.bg)
                        .padding(vertical = 8.dp),
                ) {
                    Mt5KvRow(
                        label = "Profit",
                        value = "${if (totalProfit >= 0) "+" else "-"}$${"%.2f".format(abs(totalProfit))}",
                        valueColor = profitColor,
                    )
                    Mt5KvRow(
                        label = "Total Deals",
                        value = if (allDeals.size > deals.size) "${deals.size} of ${allDeals.size}" else "${deals.size}",
                    )
                    Mt5KvRow(
                        label = "Win Rate",
                        value = "${"%.1f".format(winRate)}% (${wins}W / ${losses}L)",
                        valueColor = if (winRate >= 50.0) c.mt5Blue else c.textPrimary,
                    )
                    Mt5KvRow(
                        label = "Balance",
                        value = if (state.account.connected) "$${"%,.2f".format(state.account.balance)}" else "—",
                    )
                }
                HorizontalDivider(color = c.border, thickness = 1.dp)
            }

            // 1b. Clean Engine (All / Day / Scalp) + 3-Month / Date / Month / Win-Loss Filter Bar
            item {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(c.surface)
                        .padding(horizontal = 12.dp, vertical = 8.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        subFilterOptions.forEach { (key, lbl) ->
                            val active = subFilter == key
                            Surface(
                                color = if (active) c.mt5Blue else c.bg,
                                shape = RoundedCornerShape(4.dp),
                                border = BorderStroke(1.dp, if (active) c.mt5Blue else c.border),
                                modifier = Modifier.clickable { subFilter = key },
                            ) {
                                Text(
                                    text = lbl,
                                    color = if (active) Color.White else c.textPrimary,
                                    fontSize = 11.sp,
                                    fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 5.dp),
                                )
                            }
                        }
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        listOf("recent20" to "Recent 20", "7d" to "7 Days", "3m" to "3 Months", "all" to "All").forEach { (key, lbl) ->
                            val active = selectedMonth == null && rangeFilter == key
                            Surface(
                                color = if (active) c.mt5Blue else c.bg,
                                shape = RoundedCornerShape(4.dp),
                                border = BorderStroke(1.dp, if (active) c.mt5Blue else c.border),
                                modifier = Modifier.clickable {
                                    rangeFilter = key
                                    selectedMonth = null
                                },
                            ) {
                                Text(
                                    text = lbl,
                                    color = if (active) Color.White else c.textPrimary,
                                    fontSize = 11.sp,
                                    fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 5.dp),
                                )
                            }
                        }
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        listOf("all" to "All", "win" to "Wins", "loss" to "Losses").forEach { (key, lbl) ->
                            val active = outcomeFilter == key
                            Surface(
                                color = if (active) c.mt5Blue else c.bg,
                                shape = RoundedCornerShape(4.dp),
                                border = BorderStroke(1.dp, if (active) c.mt5Blue else c.border),
                                modifier = Modifier.clickable { outcomeFilter = key },
                            ) {
                                Text(
                                    text = lbl,
                                    color = if (active) Color.White else c.textPrimary,
                                    fontSize = 11.sp,
                                    fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 5.dp),
                                )
                            }
                        }
                        recent3Months.forEach { (ym, lbl) ->
                            val active = selectedMonth == ym
                            Surface(
                                color = if (active) c.mt5Green else c.bg,
                                shape = RoundedCornerShape(4.dp),
                                border = BorderStroke(1.dp, if (active) c.mt5Green else c.border),
                                modifier = Modifier.clickable {
                                    selectedMonth = if (active) null else ym
                                },
                            ) {
                                Text(
                                    text = lbl,
                                    color = if (active) Color.White else c.textMuted,
                                    fontSize = 10.5.sp,
                                    fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                                    modifier = Modifier.padding(horizontal = 7.dp, vertical = 5.dp),
                                )
                            }
                        }
                    }
                }
                HorizontalDivider(color = c.border, thickness = 1.dp)
            }

            // 2. Deals Section Bar
            item {
                Mt5SectionBar(title = "Deals (${deals.size})")
            }

            // 3. Edge-to-Edge MT5 Deal Rows
            if (deals.isEmpty()) {
                item {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 16.dp, vertical = 32.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        Text(
                            text = "No completed deals yet",
                            color = c.textPrimary,
                            fontSize = 14.sp,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Text(
                            text = "Closed trades from your Deriv account will appear here automatically.",
                            color = c.textMuted,
                            fontSize = 12.sp,
                            textAlign = TextAlign.Center,
                        )
                    }
                }
            } else {
                items(deals, key = { it.contractId }) { deal ->
                    Mt5ClosedDealRow(
                        deal = deal,
                        onClick = {
                            selectedDiagnosis = deal.diagnosis ?: fallbackDiagnosisFor(deal)
                        },
                    )
                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                }
            }
        }
    }
}

private fun fallbackDiagnosisFor(deal: ClosedTrade): TradeDiagnosis {
    val isWin = deal.profit >= 0.0
    val label = PlainEnglish.shortcodeLabel(deal.shortcode)
    val pnlStr = "${if (isWin) "+" else "-"}$${"%.2f".format(abs(deal.profit))}"
    return TradeDiagnosis(
        hasDna = false,
        won = isWin,
        headline = if (isWin) "Winning Trade · $label ($pnlStr)" else "Protected Loss · $label ($pnlStr)",
        outcomeSummary = "You risked $${"%.2f".format(deal.buyPrice)} and received $${"%.2f".format(deal.sellPrice)} back ($pnlStr).",
        whyItHappened = listOf(
            if (isWin) "Price moved in the trade direction and closed in profit."
            else "Price moved against this trade and the Safety Stop closed it automatically to protect your balance.",
        ),
        whatBotLearned = "Saved to your trade history. All new live trades capture full 4H/1H trend, ADX, RSI, and Peak Profit DNA automatically.",
        facts = listOf(
            TradeDiagnosisFact("Trade", label),
            TradeDiagnosisFact("Amount Risked", "$${"%.2f".format(deal.buyPrice)}"),
            TradeDiagnosisFact("Payout Returned", "$${"%.2f".format(deal.sellPrice)}"),
            TradeDiagnosisFact("Result", pnlStr),
        ),
    )
}

@Composable
fun TradeDiagnosisDialog(
    diagnosis: TradeDiagnosis,
    onDismiss: () -> Unit,
) {
    val c = LocalBrandColors.current
    val badgeColor = if (diagnosis.won) c.mt5Green else c.mt5Red

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = c.surface,
        titleContentColor = c.textPrimary,
        textContentColor = c.textPrimary,
        title = {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Mt5TagPill(
                    text = if (diagnosis.won) "WINNING TRADE DIAGNOSIS" else "LOSS POST-MORTEM",
                    color = badgeColor,
                )
                Text(
                    text = diagnosis.headline,
                    color = c.textPrimary,
                    fontSize = 15.sp,
                    fontWeight = FontWeight.Bold,
                    lineHeight = 20.sp,
                )
            }
        },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(
                        text = "WHAT HAPPENED",
                        color = c.textMuted,
                        fontSize = 10.5.sp,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 0.7.sp,
                    )
                    Text(
                        text = diagnosis.outcomeSummary,
                        color = c.textPrimary,
                        fontSize = 13.sp,
                        lineHeight = 19.sp,
                    )
                }

                Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
                    Text(
                        text = if (diagnosis.won) "WHY THIS TRADE WON" else "WHY THIS TRADE LOST",
                        color = c.textMuted,
                        fontSize = 10.5.sp,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 0.7.sp,
                    )
                    diagnosis.whyItHappened.forEach { reason ->
                        Text(
                            text = "• $reason",
                            color = c.textPrimary,
                            fontSize = 12.8.sp,
                            lineHeight = 18.sp,
                        )
                    }
                }

                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(c.mt5Blue.copy(alpha = 0.10f), RoundedCornerShape(6.dp))
                        .border(1.dp, c.mt5Blue.copy(alpha = 0.35f), RoundedCornerShape(6.dp))
                        .padding(10.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text(
                        text = "WHAT YOUR BOT LEARNED",
                        color = c.mt5Blue,
                        fontSize = 10.5.sp,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 0.7.sp,
                    )
                    Text(
                        text = diagnosis.whatBotLearned,
                        color = c.textPrimary,
                        fontSize = 12.5.sp,
                        lineHeight = 18.sp,
                    )
                }

                if (diagnosis.facts.isNotEmpty()) {
                    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        Text(
                            text = "TRADE & MARKET SNAPSHOT",
                            color = c.textMuted,
                            fontSize = 10.5.sp,
                            fontWeight = FontWeight.Bold,
                            letterSpacing = 0.7.sp,
                        )
                        Spacer(Modifier.height(2.dp))
                        diagnosis.facts.forEach { f ->
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(vertical = 4.dp),
                                horizontalArrangement = Arrangement.SpaceBetween,
                            ) {
                                Text(text = f.label, color = c.textMuted, fontSize = 12.sp)
                                Text(
                                    text = f.value,
                                    color = c.textPrimary,
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    fontFamily = FontFamily.Monospace,
                                )
                            }
                            HorizontalDivider(color = c.border, thickness = 0.6.dp)
                        }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) {
                Text("Close", color = c.mt5Blue, fontWeight = FontWeight.Bold)
            }
        },
    )
}

@Composable
private fun Mt5ClosedDealRow(
    deal: ClosedTrade,
    onClick: () -> Unit,
) {
    val c = LocalBrandColors.current
    val isWin = deal.profit >= 0
    val isBuy = deal.shortcode.uppercase().startsWith("MULTUP")
    val dirColor = if (isBuy) c.mt5Blue else c.mt5Red
    val pnlColor = if (isWin) c.mt5Blue else c.mt5Red
    val label = PlainEnglish.shortcodeLabel(deal.shortcode)
    val symPart = label.substringAfter("· ", label)
    val durStr = if (deal.purchaseTime > 0L && deal.sellTime > 0L) {
        PlainEnglish.formatDuration(deal.purchaseTime, deal.sellTime)
    } else ""
    val timeStr = if (durStr.isNotEmpty()) {
        "Ran $durStr"
    } else {
        PlainEnglish.formatWatDateTime(deal.sellTime)
    }
    val openCloseRange = if (deal.purchaseTime > 0L && deal.sellTime > 0L) {
        val openShort = PlainEnglish.formatWatDateTime(deal.purchaseTime).removeSuffix(" WAT")
        val closeShort = PlainEnglish.formatWatTimeOnly(deal.sellTime)
        "Opened $openShort → Closed $closeShort"
    } else if (deal.sellTime > 0L) {
        "Closed ${PlainEnglish.formatWatDateTime(deal.sellTime)}"
    } else ""

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(c.bg)
            .clickable(onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 11.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Column(
            modifier = Modifier
                .weight(1f)
                .padding(end = 8.dp),
            verticalArrangement = Arrangement.spacedBy(3.dp),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Text(
                    text = "$symPart,",
                    color = c.textPrimary,
                    fontSize = 14.5.sp,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                )
                Text(
                    text = "${if (isBuy) "buy" else "sell"} $${"%.2f".format(deal.buyPrice)}",
                    color = dirColor,
                    fontSize = 12.5.sp,
                    fontWeight = FontWeight.Bold,
                    fontFamily = FontFamily.Monospace,
                )
                val isScalpDeal = deal.tradeMode.equals("scalp", ignoreCase = true)
                Mt5TagPill(
                    text = if (isScalpDeal) "SCALP" else "DAY",
                    color = if (isScalpDeal) c.mt5Blue else c.textMuted,
                )
            }
            Text(
                text = "Return $${"%.2f".format(deal.sellPrice)} · ${if (isWin) "Profit Goal" else "Stop Protected"}",
                color = c.textMuted,
                fontSize = 11.5.sp,
                fontFamily = FontFamily.Monospace,
                maxLines = 1,
            )
            if (openCloseRange.isNotEmpty()) {
                Text(
                    text = openCloseRange,
                    color = c.textMuted,
                    fontSize = 10.5.sp,
                    fontFamily = FontFamily.Monospace,
                    maxLines = 1,
                )
            }
            Text(
                text = "Tap for plain-English diagnosis ›",
                color = c.mt5Blue,
                fontSize = 11.sp,
                fontWeight = FontWeight.SemiBold,
            )
        }

        Column(
            horizontalAlignment = Alignment.End,
            verticalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            Text(
                text = timeStr,
                color = c.textMuted,
                fontSize = 11.sp,
                fontFamily = FontFamily.Monospace,
            )
            Text(
                text = "${if (isWin) "+" else "-"}${"%.2f".format(abs(deal.profit))}",
                color = pnlColor,
                fontSize = 15.5.sp,
                fontWeight = FontWeight.ExtraBold,
                fontFamily = FontFamily.Monospace,
            )
        }
    }
}

@Preview(name = "MT5 History Dark", showBackground = true, widthDp = 390, heightDp = 780)
@Composable
private fun HistoryDarkPreview() {
    TradeAnalyzerTheme(ThemeMode.DARK) {
        HistoryScreen(
            state = AppUiState(
                closedTrades = listOf(
                    ClosedTrade(101, "MULTUP_CRYBTCUSD_20_100", 20.0, 38.40, 18.40, 1734000000L),
                    ClosedTrade(102, "MULTDOWN_FRXEURUSD_15_100", 15.0, 27.10, 12.10, 1733900000L),
                    ClosedTrade(103, "MULTUP_R_25_10_50", 10.0, 4.50, -5.50, 1733800000L),
                ),
            ),
            onOpenDrawer = {},
            onRefresh = {},
        )
    }
}
