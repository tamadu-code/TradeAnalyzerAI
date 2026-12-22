package com.tradeanalyzer.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.data.ClosedTrade
import com.tradeanalyzer.app.data.PlainEnglish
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
    val deals = state.closedTrades
    val totalProfit = deals.sumOf { it.profit }
    val wins = deals.count { it.profit >= 0 }
    val losses = deals.size - wins
    val winRate = if (deals.isNotEmpty()) (wins * 100.0 / deals.size) else 0.0
    val profitColor = if (totalProfit >= 0) c.mt5Blue else c.mt5Red

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
    ) {
        Mt5TopBar(
            title = "History",
            onOpenDrawer = onOpenDrawer,
            actions = {
                IconButton(onClick = onRefresh) {
                    Icon(
                        imageVector = Icons.Rounded.Refresh,
                        contentDescription = "Refresh History",
                        tint = c.textPrimary,
                        modifier = Modifier.size(20.dp),
                    )
                }
            },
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
                        value = "${deals.size}",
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
                    Mt5ClosedDealRow(deal = deal)
                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                }
            }
        }
    }
}

@Composable
private fun Mt5ClosedDealRow(deal: ClosedTrade) {
    val c = LocalBrandColors.current
    val isWin = deal.profit >= 0
    val isBuy = deal.shortcode.uppercase().startsWith("MULTUP")
    val dirColor = if (isBuy) c.mt5Blue else c.mt5Red
    val pnlColor = if (isWin) c.mt5Blue else c.mt5Red
    val label = PlainEnglish.shortcodeLabel(deal.shortcode)
    val symPart = label.substringAfter("· ", label)
    val timeStr = if (deal.sellTime > 0L) {
        SimpleDateFormat("MMM dd, HH:mm", Locale.getDefault()).format(Date(deal.sellTime * 1000L))
    } else "—"

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(c.bg)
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
            }
            Text(
                text = "Return $${"%.2f".format(deal.sellPrice)} · ${if (isWin) "Profit Goal" else "Stop Protected"}",
                color = c.textMuted,
                fontSize = 11.5.sp,
                fontFamily = FontFamily.Monospace,
                maxLines = 1,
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
