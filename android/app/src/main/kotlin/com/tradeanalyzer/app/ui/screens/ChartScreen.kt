package com.tradeanalyzer.app.ui.screens

import android.graphics.Paint
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.data.CandlePoint
import com.tradeanalyzer.app.data.OpenTrade
import com.tradeanalyzer.app.data.PlainEnglish
import com.tradeanalyzer.app.data.ScannerInfo
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import com.tradeanalyzer.app.ui.theme.ThemeMode
import com.tradeanalyzer.app.ui.theme.TradeAnalyzerTheme
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

private val CHART_TFS = listOf("M5", "M15", "H1", "H4")

@Composable
fun ChartScreen(
    state: AppUiState,
    onOpenDrawer: () -> Unit,
    onSelectSymbol: (String) -> Unit,
    onSelectTimeframe: (String) -> Unit,
    onRefresh: () -> Unit,
    onOpenTradeTab: () -> Unit,
) {
    val c = LocalBrandColors.current
    val spec = mt5SymbolSpec(state.selectedSymbol)
    val scanner = state.scanners[state.selectedSymbol]
    val resampled = remember(state.candles, state.selectedTimeframe) {
        resampleCandles(state.candles, state.selectedTimeframe)
    }
    val lastBar = resampled.lastOrNull()
    val livePrice = scanner?.lastPrice ?: lastBar?.close
    val symbolTrades = state.openTrades.filter { it.symbol.equals(state.selectedSymbol, ignoreCase = true) }
    var showTrendlines by remember { mutableStateOf(true) }

    val strategyLabel = when (scanner?.strategy) {
        "mt5_trendline" -> "MT5 Trendlines"
        "mt5_mean_reversion" -> "MT5 BB+RSI"
        "mt5_squeeze_macd" -> "MT5 Squeeze+MACD"
        "forex_trend_pullback" -> "MT5 Trend Pullback"
        "forex_asian_breakout" -> "Asian Breakout"
        else -> "L.S.F. Smart Money"
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
    ) {
        // 1. MT5 Top Chart Bar
        Mt5TopBar(
            title = "${spec.code} · ${state.selectedTimeframe}",
            onOpenDrawer = onOpenDrawer,
            actions = {
                Surface(
                    color = if (showTrendlines) c.mt5Blue.copy(alpha = 0.16f) else Color.Transparent,
                    shape = RoundedCornerShape(4.dp),
                    modifier = Modifier
                        .border(
                            1.dp,
                            if (showTrendlines) c.mt5Blue else c.border,
                            RoundedCornerShape(4.dp),
                        )
                        .clickable { showTrendlines = !showTrendlines },
                ) {
                    Text(
                        text = "TL",
                        color = if (showTrendlines) c.mt5Blue else c.textMuted,
                        fontSize = 10.5.sp,
                        fontWeight = FontWeight.Bold,
                        fontFamily = FontFamily.Monospace,
                        modifier = Modifier.padding(horizontal = 7.dp, vertical = 3.dp),
                    )
                }
                Spacer(Modifier.width(6.dp))
                Mt5TagPill(text = "LIVE", color = c.mt5Green)
                IconButton(onClick = onRefresh) {
                    Icon(
                        imageVector = Icons.Rounded.Refresh,
                        contentDescription = "Refresh Chart",
                        tint = c.textPrimary,
                        modifier = Modifier.size(20.dp),
                    )
                }
            },
        )

        // 2. Symbol & Timeframe Compact Toolbar (Classic MT5)
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(c.surface)
                .padding(horizontal = 10.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Row(
                modifier = Modifier
                    .weight(1f)
                    .horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(5.dp),
            ) {
                MT5_SYMBOLS.forEach { item ->
                    val active = item.symbol == state.selectedSymbol
                    Surface(
                        color = if (active) c.mt5Blue else c.bg,
                        shape = RoundedCornerShape(4.dp),
                        modifier = Modifier
                            .border(
                                1.dp,
                                if (active) c.mt5Blue else c.border,
                                RoundedCornerShape(4.dp),
                            )
                            .clickable { onSelectSymbol(item.symbol) },
                    ) {
                        Text(
                            text = item.code,
                            color = if (active) Color.White else c.textPrimary,
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.Bold,
                            modifier = Modifier.padding(horizontal = 9.dp, vertical = 5.dp),
                        )
                    }
                }
            }

            Spacer(Modifier.width(8.dp))

            Row(
                modifier = Modifier
                    .background(c.bg, RoundedCornerShape(4.dp))
                    .border(1.dp, c.border, RoundedCornerShape(4.dp))
                    .padding(2.dp),
                horizontalArrangement = Arrangement.spacedBy(2.dp),
            ) {
                CHART_TFS.forEach { tf ->
                    val active = tf == state.selectedTimeframe
                    Box(
                        modifier = Modifier
                            .background(
                                if (active) c.mt5Blue else Color.Transparent,
                                RoundedCornerShape(3.dp),
                            )
                            .clickable { onSelectTimeframe(tf) }
                            .padding(horizontal = 7.dp, vertical = 4.dp),
                    ) {
                        Text(
                            text = tf,
                            color = if (active) Color.White else c.textMuted,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Bold,
                            fontFamily = FontFamily.Monospace,
                        )
                    }
                }
            }
        }
        HorizontalDivider(color = c.border, thickness = 1.dp)

        // 3. Full-bleed MT5 Candlestick Canvas with OHLC HUD & Right Price Axis
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
                .background(c.bg),
        ) {
            Mt5CandlestickCanvas(
                symbol = state.selectedSymbol,
                candles = resampled,
                openTrades = symbolTrades,
                livePrice = livePrice,
                showTrendlines = showTrendlines,
                modifier = Modifier.fillMaxSize(),
            )

            // MT5 Classic Top-Left OHLC Watermark HUD
            Column(
                modifier = Modifier
                    .align(Alignment.TopStart)
                    .padding(horizontal = 10.dp, vertical = 8.dp)
                    .background(c.bg.copy(alpha = 0.78f), RoundedCornerShape(4.dp))
                    .padding(horizontal = 6.dp, vertical = 4.dp),
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = "${spec.code}, ${state.selectedTimeframe}",
                        color = c.textPrimary,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        text = livePrice?.let { formatMt5Price(state.selectedSymbol, it) } ?: "—",
                        color = c.mt5Blue,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.ExtraBold,
                        fontFamily = FontFamily.Monospace,
                    )
                }
                if (lastBar != null) {
                    Text(
                        text = "O ${formatMt5Price(state.selectedSymbol, lastBar.open)}  " +
                            "H ${formatMt5Price(state.selectedSymbol, lastBar.high)}  " +
                            "L ${formatMt5Price(state.selectedSymbol, lastBar.low)}  " +
                            "C ${formatMt5Price(state.selectedSymbol, lastBar.close)}",
                        color = c.textMuted,
                        fontSize = 10.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                }
            }
        }

        HorizontalDivider(color = c.border, thickness = 1.dp)

        // 4. Bottom Compact MT5 Auto-Bot Info Strip
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(c.surface)
                .padding(horizontal = 14.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = "$strategyLabel · H1 ${PlainEnglish.trendLabel(scanner?.bias ?: "NEUTRAL")}",
                    color = c.textPrimary,
                    fontSize = 12.5.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Text(
                    text = if (state.openTrades.isNotEmpty()) {
                        "${state.openTrades.size} open position(s) active on your account"
                    } else {
                        "Bot scanning live candles for high-confidence setups"
                    },
                    color = c.textMuted,
                    fontSize = 11.sp,
                )
            }
            Spacer(Modifier.width(8.dp))
            Surface(
                color = c.mt5Blue.copy(alpha = 0.14f),
                shape = RoundedCornerShape(4.dp),
                modifier = Modifier
                    .border(1.dp, c.mt5Blue.copy(alpha = 0.45f), RoundedCornerShape(4.dp))
                    .clickable { onOpenTradeTab() },
            ) {
                Text(
                    text = "Trade (${state.openTrades.size})",
                    color = c.mt5Blue,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                )
            }
        }
    }
}

@Composable
private fun Mt5CandlestickCanvas(
    symbol: String,
    candles: List<CandlePoint>,
    openTrades: List<OpenTrade>,
    livePrice: Double?,
    showTrendlines: Boolean = true,
    modifier: Modifier = Modifier,
) {
    val c = LocalBrandColors.current
    if (candles.size < 2) {
        Box(modifier = modifier, contentAlignment = Alignment.Center) {
            Text(
                text = "Loading live candles...",
                color = c.textMuted,
                fontSize = 13.sp,
                fontFamily = FontFamily.Monospace,
            )
        }
        return
    }

    val visible = candles.takeLast(52)
    val tradePrices = openTrades.mapNotNull { it.entrySpot }
    val minLow = min(visible.minOf { it.low }, tradePrices.minOrNull() ?: Double.MAX_VALUE)
    val maxHigh = max(visible.maxOf { it.high }, tradePrices.maxOrNull() ?: Double.MIN_VALUE)
    val padSpan = max((maxHigh - minLow) * 0.08, 1e-6)
    val lo = minLow - padSpan
    val hi = maxHigh + padSpan
    val range = max(hi - lo, 1e-6)

    val gridColor = c.border.copy(alpha = 0.75f)
    val bullColor = c.mt5Green
    val bearColor = c.mt5Red
    val blueColor = c.mt5Blue
    val axisTextArgb = c.textMuted.toArgb()
    val axisBgColor = c.surface

    Canvas(modifier = modifier) {
        val axisWidth = 72.dp.toPx()
        val chartW = (size.width - axisWidth).coerceAtLeast(100f)
        val chartH = size.height
        val dash = PathEffect.dashPathEffect(floatArrayOf(5f, 7f), 0f)
        val priceDash = PathEffect.dashPathEffect(floatArrayOf(8f, 6f), 0f)

        fun yOf(price: Double): Float {
            val norm = ((price - lo) / range).toFloat()
            return chartH - (norm * (chartH * 0.86f) + chartH * 0.07f)
        }

        // Right price axis separator
        drawLine(
            color = gridColor,
            start = Offset(chartW, 0f),
            end = Offset(chartW, chartH),
            strokeWidth = 1.2f,
        )

        val textPaint = Paint().apply {
            isAntiAlias = true
            color = axisTextArgb
            textSize = 10.sp.toPx()
            typeface = android.graphics.Typeface.MONOSPACE
        }

        // Horizontal dotted MT5 grid + price axis labels
        val gridRows = 5
        for (i in 0..gridRows) {
            val p = lo + (range * i / gridRows.toDouble())
            val y = yOf(p)
            drawLine(
                color = gridColor,
                start = Offset(0f, y),
                end = Offset(chartW, y),
                strokeWidth = 1f,
                pathEffect = dash,
            )
            drawIntoCanvas { canvas ->
                canvas.nativeCanvas.drawText(
                    formatMt5Price(symbol, p),
                    chartW + 6.dp.toPx(),
                    y + 4.dp.toPx(),
                    textPaint,
                )
            }
        }

        // Vertical dotted MT5 time gridlines
        val vCols = 4
        for (i in 1 until vCols) {
            val x = chartW * (i / vCols.toFloat())
            drawLine(
                color = gridColor.copy(alpha = 0.55f),
                start = Offset(x, 0f),
                end = Offset(x, chartH),
                strokeWidth = 1f,
                pathEffect = dash,
            )
        }

        // Candles
        val step = chartW / (visible.size + 2)
        val bodyWidth = (step * 0.62f).coerceIn(3f, 12f)
        visible.forEachIndexed { idx, bar ->
            val cx = idx * step + step / 2f
            val isBull = bar.close >= bar.open
            val col = if (isBull) bullColor else bearColor

            val highY = yOf(bar.high)
            val lowY = yOf(bar.low)
            val openY = yOf(bar.open)
            val closeY = yOf(bar.close)

            drawLine(
                color = col,
                start = Offset(cx, highY),
                end = Offset(cx, lowY),
                strokeWidth = 1.8f,
            )
            val top = min(openY, closeY)
            val bodyH = max(abs(closeY - openY), 2f)
            drawRect(
                color = col,
                topLeft = Offset(cx - bodyWidth / 2f, top),
                size = Size(bodyWidth, bodyH),
            )
        }

        // Automated MT5 Causal Support & Resistance Trendlines
        if (showTrendlines && visible.size >= 10) {
            val pivotLows = mutableListOf<Pair<Int, Double>>()
            val pivotHighs = mutableListOf<Pair<Int, Double>>()
            for (i in 2 until visible.size - 2) {
                val cur = visible[i]
                if (cur.low <= visible[i - 1].low && cur.low <= visible[i - 2].low &&
                    cur.low < visible[i + 1].low && cur.low < visible[i + 2].low
                ) {
                    pivotLows.add(i to cur.low)
                }
                if (cur.high >= visible[i - 1].high && cur.high >= visible[i - 2].high &&
                    cur.high > visible[i + 1].high && cur.high > visible[i + 2].high
                ) {
                    pivotHighs.add(i to cur.high)
                }
            }
            val lastIdx = visible.lastIndex
            // Rising Support Trendline (MT5 Green)
            if (pivotLows.size >= 2) {
                val p2 = pivotLows.last()
                val p1 = pivotLows.dropLast(1).lastOrNull { p2.first - it.first >= 3 && p2.second > it.second }
                if (p1 != null) {
                    val slope = (p2.second - p1.second) / (p2.first - p1.first).toDouble()
                    val endPrice = p1.second + slope * (lastIdx - p1.first)
                    val x1 = p1.first * step + step / 2f
                    val x2 = lastIdx * step + step / 2f
                    drawLine(
                        color = bullColor.copy(alpha = 0.9f),
                        start = Offset(x1, yOf(p1.second).coerceIn(0f, chartH)),
                        end = Offset(x2, yOf(endPrice).coerceIn(0f, chartH)),
                        strokeWidth = 2.4f,
                    )
                }
            }
            // Falling Resistance Trendline (MT5 Red)
            if (pivotHighs.size >= 2) {
                val p2 = pivotHighs.last()
                val p1 = pivotHighs.dropLast(1).lastOrNull { p2.first - it.first >= 3 && p2.second < it.second }
                if (p1 != null) {
                    val slope = (p2.second - p1.second) / (p2.first - p1.first).toDouble()
                    val endPrice = p1.second + slope * (lastIdx - p1.first)
                    val x1 = p1.first * step + step / 2f
                    val x2 = lastIdx * step + step / 2f
                    drawLine(
                        color = bearColor.copy(alpha = 0.9f),
                        start = Offset(x1, yOf(p1.second).coerceIn(0f, chartH)),
                        end = Offset(x2, yOf(endPrice).coerceIn(0f, chartH)),
                        strokeWidth = 2.4f,
                    )
                }
            }
        }

        // Open Trade Entry Lines
        openTrades.forEach { tr ->
            val entry = tr.entrySpot ?: return@forEach
            val ey = yOf(entry)
            drawLine(
                color = blueColor,
                start = Offset(0f, ey),
                end = Offset(chartW, ey),
                strokeWidth = 1.5f,
                pathEffect = priceDash,
            )
        }

        // Current Live Price Dashed Horizontal Line + Right Axis Highlight Tag (Classic MT5)
        val lastClose = livePrice ?: visible.last().close
        val lastBar = visible.last()
        val liveCol = if (lastBar.close >= lastBar.open) blueColor else bearColor
        val ly = yOf(lastClose).coerceIn(14.dp.toPx(), chartH - 14.dp.toPx())
        drawLine(
            color = liveCol,
            start = Offset(0f, ly),
            end = Offset(chartW, ly),
            strokeWidth = 1.5f,
            pathEffect = priceDash,
        )
        // Highlight tag on right axis
        val tagH = 18.dp.toPx()
        drawRect(
            color = liveCol,
            topLeft = Offset(chartW + 1f, ly - tagH / 2f),
            size = Size(axisWidth - 2f, tagH),
        )
        val pillTextPaint = Paint().apply {
            isAntiAlias = true
            color = android.graphics.Color.WHITE
            textSize = 10.sp.toPx()
            isFakeBoldText = true
            typeface = android.graphics.Typeface.MONOSPACE
        }
        drawIntoCanvas { canvas ->
            canvas.nativeCanvas.drawText(
                formatMt5Price(symbol, lastClose),
                chartW + 5.dp.toPx(),
                ly + 3.5.dp.toPx(),
                pillTextPaint,
            )
        }
    }
}

@Preview(name = "MT5 Chart Dark", showBackground = true, widthDp = 390, heightDp = 780)
@Composable
private fun ChartDarkPreview() {
    val sample = listOf(
        CandlePoint(1, 45120.0, 45320.0, 45050.0, 45290.0),
        CandlePoint(2, 45290.0, 45350.0, 45140.0, 45190.0),
        CandlePoint(3, 45190.0, 45480.0, 45150.0, 45410.0),
        CandlePoint(4, 45410.0, 45510.0, 45300.0, 45460.0),
        CandlePoint(5, 45460.0, 45490.0, 45250.0, 45310.0),
        CandlePoint(6, 45310.0, 45560.0, 45290.0, 45520.0),
        CandlePoint(7, 45520.0, 45710.0, 45480.0, 45650.0),
        CandlePoint(8, 45650.0, 45690.0, 45450.0, 45510.0),
        CandlePoint(9, 45510.0, 45760.0, 45490.0, 45720.0),
        CandlePoint(10, 45720.0, 45810.0, 45540.0, 45690.0),
    )
    TradeAnalyzerTheme(ThemeMode.DARK) {
        ChartScreen(
            state = AppUiState(
                selectedSymbol = "cryBTCUSD",
                candles = sample,
                scanners = mapOf("cryBTCUSD" to ScannerInfo("cryBTCUSD", "crypto", true, true, "LONG", 4, 45690.0)),
            ),
            onOpenDrawer = {},
            onSelectSymbol = {},
            onSelectTimeframe = {},
            onRefresh = {},
            onOpenTradeTab = {},
        )
    }
}
