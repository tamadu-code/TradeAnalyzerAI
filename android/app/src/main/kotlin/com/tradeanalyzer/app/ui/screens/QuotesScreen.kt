package com.tradeanalyzer.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.data.AccountSummary
import com.tradeanalyzer.app.data.PlainEnglish
import com.tradeanalyzer.app.data.ScannerInfo
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import com.tradeanalyzer.app.ui.theme.ThemeMode
import com.tradeanalyzer.app.ui.theme.TradeAnalyzerTheme

@Composable
fun QuotesScreen(
    state: AppUiState,
    onOpenDrawer: () -> Unit,
    onRefresh: () -> Unit,
    onSelectSymbolForChart: (String) -> Unit,
) {
    val c = LocalBrandColors.current
    val user = state.user
    val isPaused = if (user?.isOwner == true) state.emergencyStop else (user?.active == false)
    val isRealAListView = if (user?.isOwner == true) {
        state.ownerViewMode.ifBlank { state.tradingAccountMode }.equals("real", ignoreCase = true)
    } else {
        user?.isPro == true && user.accountMode.equals("real", ignoreCase = true)
    }

    val isScalpWs = user?.isOwner == true && state.workspaceMode.equals("scalp", ignoreCase = true)
    val openTradeSymbols = state.openTrades.filter {
        val m = it.tradeMode.equals("scalp", ignoreCase = true)
        if (isScalpWs) m else !m
    }.map { it.symbol }.toSet()
    val scalpSt = state.scalpStatus
    val visibleSymbols = if (isScalpWs) {
        MT5_SYMBOLS.filter { it.symbol in SCALP_WORKSPACE_SYMBOLS }
    } else {
        MT5_SYMBOLS.filter { item ->
            if (item.symbol in openTradeSymbols) {
                true
            } else {
                val sc = state.scanners[item.symbol]
                if (sc != null) {
                    !sc.paused && (!isRealAListView || sc.realMoneyApproved)
                } else {
                    item.symbol != "frxEURJPY" && item.symbol != "frxGBPJPY"
                }
            }
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
    ) {
        Mt5TopBar(
            title = "Quotes",
            onOpenDrawer = onOpenDrawer,
            actions = {
                Mt5TagPill(
                    text = if (isPaused) "PAUSED" else "LIVE",
                    color = if (isPaused) c.mt5Red else c.mt5Green,
                )
            },
        )

        // Compact Bot Status Strip
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(c.surface)
                .padding(horizontal = 16.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.weight(1f),
            ) {
                Box(
                    modifier = Modifier
                        .size(7.dp)
                        .clip(CircleShape)
                        .background(if (isPaused) c.mt5Red else c.mt5Green),
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    text = if (isPaused) {
                        "Bot Paused — Tap Trade tab to resume"
                    } else if (isScalpWs) {
                        val scOn = scalpSt?.enabled == true
                        val fxOn = scalpSt?.fxScalpingEnabled != false
                        if (scOn) {
                            "Scalp ON · ${visibleSymbols.size} markets (9 Synthetics${if (fxOn) " + 4 FX" else ""})"
                        } else {
                            "Scalp OFF · Watching ${visibleSymbols.size} scalp markets"
                        }
                    } else {
                        val modeTxt = if (state.executionMode == "1-Tap Approval") "Ask Me First" else "Auto-Trade ON"
                        if (isRealAListView) {
                            "$modeTxt · Real Money A-List (${visibleSymbols.size} proven markets)"
                        } else {
                            "$modeTxt · Watching ${visibleSymbols.size} Day markets"
                        }
                    },
                    color = c.textMuted,
                    fontSize = 12.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            if (state.account.connected) {
                Spacer(Modifier.width(8.dp))
                Text(
                    text = "$${"%,.2f".format(state.account.balance)}",
                    color = c.textPrimary,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Bold,
                    fontFamily = FontFamily.Monospace,
                )
            }
        }
        HorizontalDivider(color = c.border, thickness = 1.dp)

        // Column Header Row: Symbol | Bid | Ask
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(c.sectionBg)
                .padding(horizontal = 16.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = "Symbol",
                color = c.textMuted,
                fontSize = 11.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.weight(1.3f),
            )
            Text(
                text = "Bid",
                color = c.textMuted,
                fontSize = 11.sp,
                fontWeight = FontWeight.SemiBold,
                textAlign = TextAlign.End,
                modifier = Modifier.weight(0.95f),
            )
            Text(
                text = "Ask",
                color = c.textMuted,
                fontSize = 11.sp,
                fontWeight = FontWeight.SemiBold,
                textAlign = TextAlign.End,
                modifier = Modifier.weight(0.95f),
            )
        }
        HorizontalDivider(color = c.border, thickness = 1.dp)

        // Full-bleed MT5 Quote Rows (active non-paused markets only)
        val utcCal = java.util.Calendar.getInstance(java.util.TimeZone.getTimeZone("UTC"))
        val utcDow = utcCal.get(java.util.Calendar.DAY_OF_WEEK)
        val utcHour = utcCal.get(java.util.Calendar.HOUR_OF_DAY)
        val isForexWeekend = utcDow == java.util.Calendar.SATURDAY ||
            (utcDow == java.util.Calendar.FRIDAY && utcHour >= 22) ||
            (utcDow == java.util.Calendar.SUNDAY && utcHour < 22)

        LazyColumn(modifier = Modifier.fillMaxSize()) {
            items(visibleSymbols, key = { it.symbol }) { spec ->
                val scanner = state.scanners[spec.symbol]
                val midPrice = scanner?.lastPrice
                    ?: if (spec.symbol == state.selectedSymbol) state.candles.lastOrNull()?.close else null
                val isFxClosed = spec.symbol.startsWith("frx") && isForexWeekend && midPrice == null
                val halfSpread = spec.spread / 2.0
                val bid = midPrice?.minus(halfSpread)
                val ask = midPrice?.plus(halfSpread)
                val bias = scanner?.bias ?: "NEUTRAL"
                val priceColor = if (bias.equals("SHORT", ignoreCase = true)) c.mt5Red else c.mt5Blue
                val isSelected = spec.symbol == state.selectedSymbol

                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(if (isSelected) c.mt5Blue.copy(alpha = 0.08f) else c.bg)
                        .clickable { onSelectSymbolForChart(spec.symbol) }
                        .padding(horizontal = 16.dp, vertical = 11.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(
                        modifier = Modifier
                            .weight(1.3f)
                            .padding(end = 6.dp),
                        verticalArrangement = Arrangement.spacedBy(2.dp),
                    ) {
                        Text(
                            text = if (isFxClosed) "Weekend · Closed" else "${PlainEnglish.trendLabel(bias)} · ${scanner?.activeZones ?: 0} zones",
                            color = if (isFxClosed) c.amber else c.textMuted,
                            fontSize = 10.5.sp,
                            fontFamily = FontFamily.Monospace,
                            maxLines = 1,
                        )
                        Text(
                            text = spec.code,
                            color = c.textPrimary,
                            fontSize = 15.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                        )
                        Text(
                            text = spec.description,
                            color = c.textMuted,
                            fontSize = 11.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }

                    if (isFxClosed) {
                        Column(
                            modifier = Modifier.weight(1.9f),
                            horizontalAlignment = Alignment.End,
                            verticalArrangement = Arrangement.spacedBy(3.dp),
                        ) {
                            Mt5TagPill(text = "WEEKEND · CLOSED", color = c.amber)
                            Text(
                                text = "Reopens Sun 11 PM WAT",
                                color = c.textMuted,
                                fontSize = 10.sp,
                            )
                        }
                    } else {
                        Column(
                            modifier = Modifier.weight(0.95f),
                            horizontalAlignment = Alignment.End,
                        ) {
                            Mt5SplitPriceText(price = bid, decimals = spec.decimals, color = priceColor)
                            Text(
                                text = "Bid",
                                color = c.textMuted,
                                fontSize = 10.sp,
                            )
                        }

                        Column(
                            modifier = Modifier.weight(0.95f),
                            horizontalAlignment = Alignment.End,
                        ) {
                            Mt5SplitPriceText(price = ask, decimals = spec.decimals, color = priceColor)
                            Text(
                                text = "Ask",
                                color = c.textMuted,
                                fontSize = 10.sp,
                            )
                        }
                    }
                }
                HorizontalDivider(color = c.border, thickness = 0.8.dp)
            }
        }
    }
}

@Preview(name = "MT5 Quotes Dark", showBackground = true, widthDp = 390, heightDp = 780)
@Composable
private fun QuotesDarkPreview() {
    TradeAnalyzerTheme(ThemeMode.DARK) {
        QuotesScreen(
            state = AppUiState(
                account = AccountSummary(connected = true, balance = 1248.50),
                selectedSymbol = "cryBTCUSD",
                scanners = mapOf(
                    "R_10" to ScannerInfo("R_10", "lsf", true, true, "LONG", 3, 6412.455),
                    "R_25" to ScannerInfo("R_25", "lsf", true, true, "SHORT", 4, 2198.312),
                    "frxEURUSD" to ScannerInfo("frxEURUSD", "fx", true, true, "LONG", 2, 1.08425),
                    "cryBTCUSD" to ScannerInfo("cryBTCUSD", "crypto", true, true, "LONG", 5, 45586.92),
                ),
            ),
            onOpenDrawer = {},
            onRefresh = {},
            onSelectSymbolForChart = {},
        )
    }
}
