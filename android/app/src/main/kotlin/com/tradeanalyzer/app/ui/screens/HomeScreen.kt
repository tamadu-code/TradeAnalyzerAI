package com.tradeanalyzer.app.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowDownward
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.BrightnessAuto
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.DarkMode
import androidx.compose.material.icons.rounded.LightMode
import androidx.compose.material.icons.rounded.PauseCircle
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material.icons.rounded.SmartToy
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.R
import com.tradeanalyzer.app.data.AccountSummary
import com.tradeanalyzer.app.data.CandlePoint
import com.tradeanalyzer.app.data.ClosedTrade
import com.tradeanalyzer.app.data.OpenTrade
import com.tradeanalyzer.app.data.PlainEnglish
import com.tradeanalyzer.app.data.ScannerInfo
import com.tradeanalyzer.app.data.UserProfile
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import com.tradeanalyzer.app.ui.theme.ThemeMode
import com.tradeanalyzer.app.ui.theme.TradeAnalyzerTheme
import kotlin.math.max
import kotlin.math.min

@Composable
fun HomeScreen(
    state: AppUiState,
    onCycleTheme: () -> Unit,
    onRefresh: () -> Unit,
    onSelectSymbol: (String) -> Unit,
    onToggleOwnerMode: () -> Unit,
    onTogglePauseOrStop: () -> Unit,
    onCloseTrade: (Long) -> Unit,
    onOpenSafety: () -> Unit,
) {
    val c = LocalBrandColors.current
    val user = state.user
    val isOwner = user?.isOwner == true
    val isPaused = if (isOwner) state.emergencyStop else (user?.active == false)
    val scanner = state.scanners[state.selectedSymbol]
    val livePrice = scanner?.lastPrice ?: state.candles.lastOrNull()?.close

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
        contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        // 1. Top Header Bar matching Stitch Mobile Design
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Box(
                        modifier = Modifier
                            .size(36.dp)
                            .clip(RoundedCornerShape(10.dp))
                            .background(Color(0xFF0B0E14))
                            .border(1.dp, c.emerald.copy(alpha = 0.35f), RoundedCornerShape(10.dp)),
                        contentAlignment = Alignment.Center,
                    ) {
                        Image(
                            painter = painterResource(id = R.drawable.ic_launcher_foreground),
                            contentDescription = "TradeAnalyzerAI Logo",
                            modifier = Modifier.size(44.dp),
                        )
                    }
                    Text(
                        text = "TradeAnalyzerAI",
                        color = c.textPrimary,
                        fontSize = 17.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Surface(
                        color = (if (isPaused) c.coral else c.emerald).copy(alpha = 0.16f),
                        shape = RoundedCornerShape(999.dp),
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(4.dp),
                        ) {
                            Box(
                                modifier = Modifier
                                    .size(6.dp)
                                    .clip(CircleShape)
                                    .background(if (isPaused) c.coral else c.emerald),
                            )
                            Text(
                                text = if (isPaused) "PAUSED" else "LIVE",
                                color = if (isPaused) c.coral else c.emerald,
                                fontSize = 10.sp,
                                fontWeight = FontWeight.ExtraBold,
                            )
                        }
                    }
                }

                Row(verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = onRefresh, modifier = Modifier.size(36.dp)) {
                        Icon(
                            imageVector = Icons.Rounded.Refresh,
                            contentDescription = "Refresh",
                            tint = c.textMuted,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                    IconButton(onClick = onCycleTheme, modifier = Modifier.size(36.dp)) {
                        Icon(
                            imageVector = when (state.themeMode) {
                                ThemeMode.AUTO -> Icons.Rounded.BrightnessAuto
                                ThemeMode.LIGHT -> Icons.Rounded.LightMode
                                ThemeMode.DARK -> Icons.Rounded.DarkMode
                            },
                            contentDescription = "Theme: ${state.themeMode.label}",
                            tint = c.textPrimary,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                    Spacer(Modifier.width(4.dp))
                    Box(
                        modifier = Modifier
                            .size(34.dp)
                            .clip(CircleShape)
                            .background(c.cyan.copy(alpha = 0.18f))
                            .border(1.dp, c.cyan.copy(alpha = 0.5f), CircleShape)
                            .clickable { onOpenSafety() },
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(
                            text = user?.initials ?: "AI",
                            color = c.cyan,
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                }
            }
        }

        // 2. Hero Balance & Safety Shields Card
        item {
            val acc = state.account
            val balanceTitle = if (acc.accountType == "live") "My Real Balance" else "My Demo Balance"
            val openPnl = state.openTrades.sumOf { it.profit }

            Card(
                colors = CardDefaults.cardColors(containerColor = c.surface),
                border = BorderStroke(1.dp, c.border),
                shape = RoundedCornerShape(20.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(18.dp),
                    verticalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.Top,
                    ) {
                        Column {
                            Text(
                                text = balanceTitle,
                                color = c.textMuted,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.Medium,
                            )
                            Spacer(Modifier.height(4.dp))
                            Text(
                                text = if (acc.connected) {
                                    "$${"%,.2f".format(acc.balance)}"
                                } else {
                                    "Not Connected"
                                },
                                color = c.textPrimary,
                                fontSize = 31.sp,
                                fontWeight = FontWeight.ExtraBold,
                                fontFamily = FontFamily.Monospace,
                            )
                            if (acc.connected && acc.accountId.isNotBlank()) {
                                Text(
                                    text = "Deriv ${acc.accountType.replaceFirstChar { it.uppercase() }} · ${acc.accountId}",
                                    color = c.textMuted,
                                    fontSize = 11.sp,
                                )
                            } else if (!acc.connected) {
                                Text(
                                    text = "Tap Safety tab to connect your Deriv account",
                                    color = c.cyan,
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.Medium,
                                    modifier = Modifier.clickable { onOpenSafety() },
                                )
                            }
                        }

                        // Open P/L or Safe badge
                        val pillColor = if (openPnl >= 0) c.emerald else c.coral
                        Surface(
                            color = pillColor.copy(alpha = 0.16f),
                            shape = RoundedCornerShape(12.dp),
                        ) {
                            Text(
                                text = if (state.openTrades.isNotEmpty()) {
                                    val sign = if (openPnl >= 0) "+" else "-"
                                    "$sign$${"%.2f".format(kotlin.math.abs(openPnl))} open"
                                } else {
                                    "Shield Active"
                                },
                                color = pillColor,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.Bold,
                                fontFamily = FontFamily.Monospace,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                            )
                        }
                    }

                    // Daily Shield & Total Shield meters
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(14.dp))
                            .background(c.surfaceElevated)
                            .border(1.dp, c.border, RoundedCornerShape(14.dp))
                            .padding(12.dp),
                        horizontalArrangement = Arrangement.spacedBy(14.dp),
                    ) {
                        ShieldMeter(
                            label = "Daily Shield",
                            valueText = "0% / 3%",
                            progress = 0.04f,
                            color = c.emerald,
                            modifier = Modifier.weight(1f),
                        )
                        ShieldMeter(
                            label = "Total Shield",
                            valueText = "Safe / 10%",
                            progress = 0.12f,
                            color = c.cyan,
                            modifier = Modifier.weight(1f),
                        )
                    }
                }
            }
        }

        // 3. Prominent 2-Button Control Row
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                val autoOn = state.executionMode == "Demo Autonomous"
                Button(
                    onClick = { if (isOwner) onToggleOwnerMode() else onOpenSafety() },
                    colors = ButtonDefaults.buttonColors(
                        containerColor = c.emerald,
                        contentColor = if (c.isDark) Color(0xFF04130C) else Color.White,
                    ),
                    shape = RoundedCornerShape(14.dp),
                    contentPadding = PaddingValues(horizontal = 12.dp, vertical = 14.dp),
                    modifier = Modifier.weight(1f),
                ) {
                    Box(
                        modifier = Modifier
                            .size(8.dp)
                            .clip(CircleShape)
                            .background(if (c.isDark) Color(0xFF04130C) else Color.White),
                    )
                    Spacer(Modifier.width(7.dp))
                    Text(
                        text = if (isOwner) {
                            if (autoOn) "Auto-Trade: ON" else "Ask Me First"
                        } else {
                            "Risk: ${user?.riskPct ?: 0.5}% / trade"
                        },
                        fontWeight = FontWeight.Bold,
                        fontSize = 13.sp,
                        maxLines = 1,
                    )
                }

                Button(
                    onClick = onTogglePauseOrStop,
                    colors = ButtonDefaults.buttonColors(
                        containerColor = if (isPaused) c.cyan else c.coral,
                        contentColor = Color.White,
                    ),
                    shape = RoundedCornerShape(14.dp),
                    contentPadding = PaddingValues(horizontal = 12.dp, vertical = 14.dp),
                    modifier = Modifier.weight(1f),
                ) {
                    Icon(
                        imageVector = if (isPaused) Icons.Rounded.PlayArrow else Icons.Rounded.PauseCircle,
                        contentDescription = null,
                        modifier = Modifier.size(18.dp),
                    )
                    Spacer(Modifier.width(6.dp))
                    Text(
                        text = when {
                            isOwner && isPaused -> "RESUME ALL"
                            isOwner -> "STOP ALL"
                            isPaused -> "RESUME BOT"
                            else -> "PAUSE BOT"
                        },
                        fontWeight = FontWeight.Bold,
                        fontSize = 13.sp,
                        maxLines = 1,
                    )
                }
            }
        }

        // 4. Live Market Chart Card with Horizontal Market Chips + Native Canvas Candles
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = c.surface),
                border = BorderStroke(1.dp, c.border),
                shape = RoundedCornerShape(20.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column {
                            Text(
                                text = "${PlainEnglish.marketName(state.selectedSymbol)} · 5m",
                                color = c.textPrimary,
                                fontSize = 16.sp,
                                fontWeight = FontWeight.Bold,
                            )
                            Text(
                                text = livePrice?.let { formatPrice(state.selectedSymbol, it) } ?: "Loading price...",
                                color = c.textPrimary,
                                fontSize = 24.sp,
                                fontWeight = FontWeight.ExtraBold,
                                fontFamily = FontFamily.Monospace,
                            )
                        }
                        Surface(
                            color = c.cyan.copy(alpha = 0.16f),
                            shape = RoundedCornerShape(999.dp),
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(5.dp),
                            ) {
                                Box(
                                    modifier = Modifier
                                        .size(6.dp)
                                        .clip(CircleShape)
                                        .background(c.cyan),
                                )
                                Text(
                                    text = "Live Feed",
                                    color = c.cyan,
                                    fontSize = 11.sp,
                                    fontWeight = FontWeight.Bold,
                                )
                            }
                        }
                    }

                    // Horizontal Market Chips
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        PlainEnglish.MARKETS.forEach { (code, shortLabel) ->
                            val selected = code == state.selectedSymbol
                            Surface(
                                color = if (selected) c.emerald else c.surfaceElevated,
                                shape = RoundedCornerShape(999.dp),
                                border = BorderStroke(1.dp, if (selected) c.emerald else c.border),
                                modifier = Modifier.clickable { onSelectSymbol(code) },
                            ) {
                                Text(
                                    text = shortLabel,
                                    color = if (selected) {
                                        if (c.isDark) Color(0xFF04130C) else Color.White
                                    } else {
                                        c.textPrimary
                                    },
                                    fontSize = 12.sp,
                                    fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                                    modifier = Modifier.padding(horizontal = 13.dp, vertical = 7.dp),
                                )
                            }
                        }
                    }

                    // Native Candlestick Chart
                    CandlestickChartBox(
                        candles = state.candles,
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(170.dp),
                    )
                }
            }
        }

        // 5. Bot Status & Active / Past Trades Card
        item {
            val activeScanners = state.scanners.values.count { it.running }.coerceAtLeast(state.scanners.size)
            val directionText = PlainEnglish.trendLabel(scanner?.bias ?: "NEUTRAL")

            Card(
                colors = CardDefaults.cardColors(containerColor = c.surface),
                border = BorderStroke(1.dp, c.border),
                shape = RoundedCornerShape(20.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = "Bot Status & Latest Trades",
                            color = c.textPrimary,
                            fontSize = 16.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        Icon(
                            imageVector = Icons.Rounded.SmartToy,
                            contentDescription = null,
                            tint = c.emerald,
                            modifier = Modifier.size(22.dp),
                        )
                    }

                    Surface(
                        color = c.surfaceElevated,
                        shape = RoundedCornerShape(14.dp),
                        border = BorderStroke(1.dp, c.border),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Column(
                            modifier = Modifier.padding(12.dp),
                            verticalArrangement = Arrangement.spacedBy(4.dp),
                        ) {
                            Text(
                                text = "Watching ${if (activeScanners > 0) activeScanners else 7} markets 24/7 · Direction: $directionText",
                                color = c.textPrimary,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                            Text(
                                text = if (isPaused) {
                                    "Bot is currently paused — no new trades will be placed until you resume."
                                } else {
                                    "Waiting patiently for high-confidence setups (75%+ score) before entering."
                                },
                                color = c.textMuted,
                                fontSize = 12.sp,
                                lineHeight = 17.sp,
                            )
                        }
                    }

                    // Active Open Trades
                    if (state.openTrades.isNotEmpty()) {
                        Text(
                            text = "Active Trades (${state.openTrades.size})",
                            color = c.cyan,
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        state.openTrades.forEach { tr ->
                            OpenTradeRow(trade = tr, onClose = { onCloseTrade(tr.contractId) })
                        }
                    }

                    // Recent Closed Trades
                    Text(
                        text = "Recent Completed Trades (${state.closedTrades.size})",
                        color = c.textMuted,
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    if (state.closedTrades.isEmpty()) {
                        Text(
                            text = "No completed trades yet. When the bot finishes a trade, you'll see the plain-English result right here.",
                            color = c.textMuted,
                            fontSize = 12.sp,
                            lineHeight = 18.sp,
                        )
                    } else {
                        state.closedTrades.take(8).forEachIndexed { idx, ct ->
                            ClosedTradeRow(trade = ct)
                            if (idx < min(state.closedTrades.size, 8) - 1) {
                                HorizontalDivider(color = c.border.copy(alpha = 0.6f))
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ShieldMeter(
    label: String,
    valueText: String,
    progress: Float,
    color: Color,
    modifier: Modifier = Modifier,
) {
    val c = LocalBrandColors.current
    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(5.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    imageVector = Icons.Rounded.Shield,
                    contentDescription = null,
                    tint = color,
                    modifier = Modifier.size(13.dp),
                )
                Spacer(Modifier.width(4.dp))
                Text(text = label, color = c.textMuted, fontSize = 11.sp)
            }
            Text(
                text = valueText,
                color = c.textPrimary,
                fontSize = 11.sp,
                fontWeight = FontWeight.Bold,
                fontFamily = FontFamily.Monospace,
            )
        }
        LinearProgressIndicator(
            progress = { progress.coerceIn(0f, 1f) },
            color = color,
            trackColor = c.border,
            modifier = Modifier
                .fillMaxWidth()
                .height(6.dp)
                .clip(RoundedCornerShape(999.dp)),
        )
    }
}

@Composable
private fun CandlestickChartBox(
    candles: List<CandlePoint>,
    modifier: Modifier = Modifier,
) {
    val c = LocalBrandColors.current
    val chartBg = if (c.isDark) Color(0xFF0A0F18) else Color(0xFFF8FAFC)

    Box(
        modifier = modifier
            .clip(RoundedCornerShape(14.dp))
            .background(chartBg)
            .border(1.dp, c.border, RoundedCornerShape(14.dp))
            .padding(10.dp),
        contentAlignment = Alignment.Center,
    ) {
        if (candles.size < 2) {
            Text(
                text = "Loading live market candles...",
                color = c.textMuted,
                fontSize = 12.sp,
            )
            return@Box
        }

        val visible = candles.takeLast(42)
        val minLow = visible.minOf { it.low }
        val maxHigh = visible.maxOf { it.high }
        val range = max(maxHigh - minLow, 1e-6)
        val gridColor = c.border.copy(alpha = 0.7f)
        val bullColor = c.emerald
        val bearColor = c.coral

        Canvas(modifier = Modifier.fillMaxSize()) {
            val w = size.width
            val h = size.height
            val dash = PathEffect.dashPathEffect(floatArrayOf(8f, 8f), 0f)

            // Subtle horizontal gridlines
            for (i in 1..3) {
                val y = h * (i / 4f)
                drawLine(
                    color = gridColor,
                    start = Offset(0f, y),
                    end = Offset(w, y),
                    strokeWidth = 1.2f,
                    pathEffect = dash,
                )
            }

            val step = w / visible.size
            val bodyWidth = (step * 0.56f).coerceIn(3f, 14f)

            fun yOf(price: Double): Float {
                val norm = ((price - minLow) / range).toFloat()
                return h - (norm * (h * 0.88f) + h * 0.06f)
            }

            visible.forEachIndexed { i, bar ->
                val cx = i * step + step / 2f
                val isBull = bar.close >= bar.open
                val col = if (isBull) bullColor else bearColor

                val highY = yOf(bar.high)
                val lowY = yOf(bar.low)
                val openY = yOf(bar.open)
                val closeY = yOf(bar.close)

                // Wick
                drawLine(
                    color = col,
                    start = Offset(cx, highY),
                    end = Offset(cx, lowY),
                    strokeWidth = 2f,
                )
                // Body
                val top = min(openY, closeY)
                val bodyHeight = max(kotlin.math.abs(closeY - openY), 2.5f)
                drawRect(
                    color = col,
                    topLeft = Offset(cx - bodyWidth / 2f, top),
                    size = Size(bodyWidth, bodyHeight),
                )
            }
        }
    }
}

@Composable
private fun OpenTradeRow(
    trade: OpenTrade,
    onClose: () -> Unit,
) {
    val c = LocalBrandColors.current
    val isBuy = trade.contractType.uppercase().contains("UP")
    val pnlColor = if (trade.profit >= 0) c.emerald else c.coral

    Surface(
        color = c.surfaceElevated,
        shape = RoundedCornerShape(12.dp),
        border = BorderStroke(1.dp, pnlColor.copy(alpha = 0.4f)),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Row(
            modifier = Modifier.padding(12.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Box(
                    modifier = Modifier
                        .size(34.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .background((if (isBuy) c.emerald else c.coral).copy(alpha = 0.16f)),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(
                        imageVector = if (isBuy) Icons.Rounded.ArrowUpward else Icons.Rounded.ArrowDownward,
                        contentDescription = null,
                        tint = if (isBuy) c.emerald else c.coral,
                        modifier = Modifier.size(18.dp),
                    )
                }
                Column {
                    Text(
                        text = "${PlainEnglish.directionLabel(trade.contractType)} · ${PlainEnglish.marketName(trade.symbol)}",
                        color = c.textPrimary,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        text = "Stake $${"%.2f".format(trade.buyPrice)} · Live P/L ${"%.1f".format(trade.profitPct)}%",
                        color = c.textMuted,
                        fontSize = 11.sp,
                    )
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = "${if (trade.profit >= 0) "+" else "-"}$${"%.2f".format(kotlin.math.abs(trade.profit))}",
                    color = pnlColor,
                    fontSize = 14.sp,
                    fontWeight = FontWeight.ExtraBold,
                    fontFamily = FontFamily.Monospace,
                )
                Spacer(Modifier.width(6.dp))
                IconButton(onClick = onClose, modifier = Modifier.size(30.dp)) {
                    Icon(
                        imageVector = Icons.Rounded.Close,
                        contentDescription = "Close Trade",
                        tint = c.coral,
                        modifier = Modifier.size(18.dp),
                    )
                }
            }
        }
    }
}

@Composable
private fun ClosedTradeRow(trade: ClosedTrade) {
    val c = LocalBrandColors.current
    val isWin = trade.profit >= 0
    val col = if (isWin) c.emerald else c.coral

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            modifier = Modifier.weight(1f),
        ) {
            Box(
                modifier = Modifier
                    .size(34.dp)
                    .clip(RoundedCornerShape(10.dp))
                    .background(col.copy(alpha = 0.14f)),
                contentAlignment = Alignment.Center,
            ) {
                Icon(
                    imageVector = if (isWin) Icons.Rounded.ArrowUpward else Icons.Rounded.ArrowDownward,
                    contentDescription = null,
                    tint = col,
                    modifier = Modifier.size(18.dp),
                )
            }
            Column {
                Text(
                    text = PlainEnglish.shortcodeLabel(trade.shortcode),
                    color = c.textPrimary,
                    fontSize = 13.sp,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                )
                Text(
                    text = if (isWin) "Profit Goal Reached" else "Safety Stop Protected Balance",
                    color = c.textMuted,
                    fontSize = 11.sp,
                )
            }
        }
        Text(
            text = "${if (isWin) "+" else "-"}$${"%.2f".format(kotlin.math.abs(trade.profit))}",
            color = col,
            fontSize = 14.sp,
            fontWeight = FontWeight.Bold,
            fontFamily = FontFamily.Monospace,
        )
    }
}

private fun formatPrice(symbol: String, price: Double): String = when {
    symbol.startsWith("frx") && !symbol.contains("JPY") -> "%.5f".format(price)
    symbol.contains("JPY") -> "%.3f".format(price)
    else -> "$%,.2f".format(price)
}

private fun sampleHomeState(): AppUiState {
    val sampleCandles = listOf(
        CandlePoint(1, 45120.0, 45320.0, 45050.0, 45290.0),
        CandlePoint(2, 45290.0, 45350.0, 45140.0, 45190.0),
        CandlePoint(3, 45190.0, 45480.0, 45150.0, 45410.0),
        CandlePoint(4, 45410.0, 45510.0, 45300.0, 45460.0),
        CandlePoint(5, 45460.0, 45490.0, 45250.0, 45310.0),
        CandlePoint(6, 45310.0, 45560.0, 45290.0, 45520.0),
        CandlePoint(7, 45520.0, 45710.0, 45480.0, 45650.0),
        CandlePoint(8, 45650.0, 45690.0, 45450.0, 45510.0),
        CandlePoint(9, 45510.0, 45760.0, 45490.0, 45720.0),
        CandlePoint(10, 45720.0, 45810.0, 45540.0, 45586.92),
    )
    return AppUiState(
        initializing = false,
        authenticated = true,
        user = UserProfile(
            id = "u1",
            email = "owner@tradeanalyzer.ai",
            name = "Alex Owner",
            role = "owner",
            active = true,
            riskPct = 0.5,
            executionMode = "Demo Autonomous",
            accountMode = "demo",
            derivAccountId = "VRTC93666948",
            derivCurrency = "USD",
            derivBalance = 1248.50,
            brokerConnected = true,
            telegramChatId = null,
        ),
        account = AccountSummary(
            connected = true,
            accountId = "VRTC93666948",
            accountType = "demo",
            currency = "USD",
            balance = 1248.50,
        ),
        selectedSymbol = "cryBTCUSD",
        candles = sampleCandles,
        scanners = mapOf(
            "cryBTCUSD" to ScannerInfo("cryBTCUSD", "crypto_pullback", true, true, "LONG", 4, 45586.92),
        ),
        closedTrades = listOf(
            ClosedTrade(101, "MULTUP_CRYBTCUSD_20_100", 20.0, 38.40, 18.40, 1734000000L),
            ClosedTrade(102, "MULTDOWN_FRXEURUSD_15_100", 15.0, 27.10, 12.10, 1733900000L),
        ),
    )
}

@Preview(name = "Home Dark", showBackground = true, widthDp = 390, heightDp = 820)
@Composable
private fun HomeScreenDarkPreview() {
    TradeAnalyzerTheme(ThemeMode.DARK) {
        HomeScreen(
            state = sampleHomeState(),
            onCycleTheme = {},
            onRefresh = {},
            onSelectSymbol = {},
            onToggleOwnerMode = {},
            onTogglePauseOrStop = {},
            onCloseTrade = {},
            onOpenSafety = {},
        )
    }
}

@Preview(name = "Home Light", showBackground = true, widthDp = 390, heightDp = 820)
@Composable
private fun HomeScreenLightPreview() {
    TradeAnalyzerTheme(ThemeMode.LIGHT) {
        HomeScreen(
            state = sampleHomeState(),
            onCycleTheme = {},
            onRefresh = {},
            onSelectSymbol = {},
            onToggleOwnerMode = {},
            onTogglePauseOrStop = {},
            onCloseTrade = {},
            onOpenSafety = {},
        )
    }
}
