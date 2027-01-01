package com.tradeanalyzer.app.ui.screens

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Menu
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.BaselineShift
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.R
import com.tradeanalyzer.app.data.CandlePoint
import com.tradeanalyzer.app.ui.theme.LocalBrandColors

data class Mt5SymbolSpec(
    val symbol: String,
    val code: String,
    val description: String,
    val decimals: Int,
    val spread: Double,
)

val MT5_SYMBOLS = listOf(
    Mt5SymbolSpec("R_10", "Vol 10", "Volatility 10 Index", 3, 0.15),
    Mt5SymbolSpec("R_25", "Vol 25", "Volatility 25 Index", 3, 0.18),
    Mt5SymbolSpec("R_50", "Vol 50", "Volatility 50 Index", 4, 0.015),
    Mt5SymbolSpec("R_75", "Vol 75", "Volatility 75 Index", 2, 12.0),
    Mt5SymbolSpec("R_100", "Vol 100", "Volatility 100 Index", 2, 0.40),
    Mt5SymbolSpec("1HZ25V", "Vol 25 (1s)", "Volatility 25 (1s) Index", 2, 0.20),
    Mt5SymbolSpec("1HZ50V", "Vol 50 (1s)", "Volatility 50 (1s) Index", 2, 0.25),
    Mt5SymbolSpec("1HZ75V", "Vol 75 (1s)", "Volatility 75 (1s) Index", 2, 1.50),
    Mt5SymbolSpec("1HZ100V", "Vol 100 (1s)", "Volatility 100 (1s) Index", 2, 0.90),
    Mt5SymbolSpec("JD50", "Jump 50", "Jump 50 Index", 2, 1.20),
    Mt5SymbolSpec("frxEURUSD", "EURUSD", "Euro vs US Dollar", 5, 0.00012),
    Mt5SymbolSpec("frxGBPUSD", "GBPUSD", "British Pound vs USD", 5, 0.00015),
    Mt5SymbolSpec("frxUSDJPY", "USDJPY", "US Dollar vs Japanese Yen", 3, 0.015),
    Mt5SymbolSpec("frxGBPJPY", "GBPJPY", "British Pound vs Yen", 3, 0.025),
    Mt5SymbolSpec("frxEURJPY", "EURJPY", "Euro vs Japanese Yen", 3, 0.020),
    Mt5SymbolSpec("frxXAUUSD", "XAUUSD", "Gold vs US Dollar", 2, 0.35),
    Mt5SymbolSpec("cryBTCUSD", "BTCUSD", "Bitcoin vs US Dollar", 2, 18.0),
    Mt5SymbolSpec("cryETHUSD", "ETHUSD", "Ethereum vs US Dollar", 2, 2.5),
)

fun mt5SymbolSpec(symbol: String): Mt5SymbolSpec =
    MT5_SYMBOLS.find { it.symbol.equals(symbol, ignoreCase = true) }
        ?: Mt5SymbolSpec(symbol, symbol, symbol, if (symbol.startsWith("frx")) 5 else 2, 0.1)

fun formatMt5Price(symbol: String, price: Double): String {
    val dec = mt5SymbolSpec(symbol).decimals
    return "%.${dec}f".format(price)
}

fun resampleCandles(m5Candles: List<CandlePoint>, timeframe: String): List<CandlePoint> {
    val groupSize = when (timeframe) {
        "M15" -> 3
        "H1" -> 12
        "H4" -> 48
        else -> 1
    }
    if (groupSize <= 1 || m5Candles.size < groupSize) return m5Candles
    return m5Candles.chunked(groupSize).map { chunk ->
        CandlePoint(
            epoch = chunk.first().epoch,
            open = chunk.first().open,
            high = chunk.maxOf { it.high },
            low = chunk.minOf { it.low },
            close = chunk.last().close,
        )
    }
}

val SCALP_WORKSPACE_SYMBOLS: Set<String> = setOf(
    "1HZ100V", "1HZ75V", "1HZ50V", "1HZ25V",
    "R_100", "R_75", "R_50", "R_25", "R_10",
    "frxXAUUSD", "frxEURUSD", "frxGBPUSD", "frxUSDJPY",
)

data class WorkspaceSwitcherState(
    val mode: String = "day",
    val visible: Boolean = false,
    val onSelect: (String) -> Unit = {},
)

val LocalWorkspaceSwitcher = compositionLocalOf { WorkspaceSwitcherState() }

@Composable
fun Mt5WorkspaceSwitchPill(
    current: String,
    onSelect: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = LocalBrandColors.current
    val trackBg = if (c.isDark) c.bg else c.surfaceElevated
    Row(
        modifier = modifier
            .clip(RoundedCornerShape(8.dp))
            .background(trackBg)
            .border(1.dp, c.border, RoundedCornerShape(8.dp))
            .padding(2.dp),
        horizontalArrangement = Arrangement.spacedBy(2.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        listOf("day" to "Day", "scalp" to "Scalp").forEach { (key, lbl) ->
            val active = current.equals(key, ignoreCase = true)
            val accent = if (key == "scalp") c.amber else c.mt5Blue
            val activeBg = accent.copy(alpha = if (c.isDark) 0.22f else 0.16f)
            val activeBorder = accent.copy(alpha = if (c.isDark) 0.65f else 0.55f)
            val activeText = if (c.isDark) Color.White else accent
            Row(
                modifier = Modifier
                    .clip(RoundedCornerShape(6.dp))
                    .background(if (active) activeBg else Color.Transparent)
                    .then(
                        if (active) Modifier.border(1.dp, activeBorder, RoundedCornerShape(6.dp)) else Modifier
                    )
                    .clickable { onSelect(key) }
                    .padding(horizontal = 10.dp, vertical = 5.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(5.dp),
            ) {
                if (active) {
                    Box(
                        modifier = Modifier
                            .size(5.dp)
                            .clip(CircleShape)
                            .background(accent),
                    )
                }
                Text(
                    text = lbl,
                    color = if (active) activeText else c.textMuted,
                    fontSize = 11.5.sp,
                    fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                    maxLines = 1,
                )
            }
        }
    }
}

@Composable
fun Mt5TopBar(
    title: String,
    onOpenDrawer: () -> Unit,
    subtitle: String? = null,
    titleTrail: (@Composable RowScope.() -> Unit)? = null,
    actions: @Composable RowScope.() -> Unit = {},
) {
    val c = LocalBrandColors.current
    Column(modifier = Modifier.fillMaxWidth().background(c.surface)) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .height(52.dp)
                .padding(horizontal = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.weight(1f),
            ) {
                IconButton(onClick = onOpenDrawer) {
                    Icon(
                        imageVector = Icons.Rounded.Menu,
                        contentDescription = "Open Menu",
                        tint = c.textPrimary,
                        modifier = Modifier.size(22.dp),
                    )
                }
                Column {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text(
                            text = title,
                            color = c.textPrimary,
                            fontSize = 17.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                        )
                        if (titleTrail != null) titleTrail()
                    }
                    if (!subtitle.isNullOrBlank()) {
                        Text(
                            text = subtitle,
                            color = c.textMuted,
                            fontSize = 11.sp,
                            maxLines = 1,
                        )
                    }
                }
            }
            val wsState = LocalWorkspaceSwitcher.current
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier.padding(end = 6.dp),
            ) {
                if (wsState.visible) {
                    Mt5WorkspaceSwitchPill(
                        current = wsState.mode,
                        onSelect = wsState.onSelect,
                    )
                }
                actions()
            }
        }
        HorizontalDivider(color = c.border, thickness = 1.dp)
    }
}

@Composable
fun Mt5SectionBar(
    title: String,
    trailing: (@Composable () -> Unit)? = null,
) {
    val c = LocalBrandColors.current
    Column(modifier = Modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(c.sectionBg)
                .padding(horizontal = 16.dp, vertical = 7.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                text = title.uppercase(),
                color = c.textMuted,
                fontSize = 11.sp,
                fontWeight = FontWeight.Bold,
                letterSpacing = 0.6.sp,
            )
            if (trailing != null) trailing()
        }
        HorizontalDivider(color = c.border, thickness = 1.dp)
    }
}

@Composable
fun Mt5KvRow(
    label: String,
    value: String,
    valueColor: Color = LocalBrandColors.current.textPrimary,
) {
    val c = LocalBrandColors.current
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 5.dp),
        verticalAlignment = Alignment.Bottom,
    ) {
        Text(
            text = "$label:",
            color = c.textMuted,
            fontSize = 13.5.sp,
            fontWeight = FontWeight.Medium,
        )
        Spacer(Modifier.width(6.dp))
        Canvas(
            modifier = Modifier
                .weight(1f)
                .height(10.dp)
                .padding(bottom = 3.dp),
        ) {
            drawLine(
                color = c.border,
                start = Offset(0f, size.height),
                end = Offset(size.width, size.height),
                strokeWidth = 1.2f,
                pathEffect = PathEffect.dashPathEffect(floatArrayOf(4f, 6f), 0f),
            )
        }
        Spacer(Modifier.width(6.dp))
        Text(
            text = value,
            color = valueColor,
            fontSize = 13.5.sp,
            fontWeight = FontWeight.Bold,
            fontFamily = FontFamily.Monospace,
        )
    }
}

@Composable
fun Mt5SplitPriceText(
    price: Double?,
    decimals: Int,
    color: Color,
) {
    val c = LocalBrandColors.current
    if (price == null) {
        Text(
            text = "—",
            color = c.textMuted,
            fontSize = 16.sp,
            fontWeight = FontWeight.Bold,
            fontFamily = FontFamily.Monospace,
        )
        return
    }
    val str = "%.${decimals}f".format(price)
    val styled = buildAnnotatedString {
        if (str.length < 4) {
            withStyle(SpanStyle(fontSize = 19.sp, fontWeight = FontWeight.Bold)) { append(str) }
        } else if (decimals >= 3) {
            val head = str.dropLast(3)
            val big = str.substring(str.length - 3, str.length - 1)
            val pip = str.takeLast(1)
            withStyle(SpanStyle(fontSize = 13.sp, fontWeight = FontWeight.SemiBold)) { append(head) }
            withStyle(SpanStyle(fontSize = 20.sp, fontWeight = FontWeight.ExtraBold)) { append(big) }
            withStyle(
                SpanStyle(
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Bold,
                    baselineShift = BaselineShift.Superscript,
                )
            ) { append(pip) }
        } else {
            val head = str.dropLast(2)
            val big = str.takeLast(2)
            withStyle(SpanStyle(fontSize = 13.sp, fontWeight = FontWeight.SemiBold)) { append(head) }
            withStyle(SpanStyle(fontSize = 20.sp, fontWeight = FontWeight.ExtraBold)) { append(big) }
        }
    }
    Text(
        text = styled,
        color = color,
        fontFamily = FontFamily.Monospace,
        maxLines = 1,
    )
}

@Composable
fun Mt5LogoBadge(sizeDp: Int = 34) {
    val c = LocalBrandColors.current
    Box(
        modifier = Modifier
            .size(sizeDp.dp)
            .clip(RoundedCornerShape(8.dp))
            .background(Color(0xFF0B0E11))
            .border(1.dp, c.border, RoundedCornerShape(8.dp)),
        contentAlignment = Alignment.Center,
    ) {
        Image(
            painter = painterResource(id = R.drawable.ic_launcher_foreground),
            contentDescription = "TradeAnalyzerAI",
            modifier = Modifier.size((sizeDp + 8).dp),
        )
    }
}

@Composable
fun Mt5TagPill(
    text: String,
    color: Color,
    modifier: Modifier = Modifier,
) {
    Surface(
        color = color.copy(alpha = 0.14f),
        shape = RoundedCornerShape(3.dp),
        modifier = modifier,
    ) {
        Text(
            text = text.uppercase(),
            color = color,
            fontSize = 10.sp,
            fontWeight = FontWeight.ExtraBold,
            letterSpacing = 0.5.sp,
            modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
        )
    }
}
