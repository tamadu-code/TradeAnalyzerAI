package com.tradeanalyzer.app.ui.screens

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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.data.PlainEnglish
import com.tradeanalyzer.app.data.SimTradeEvent
import com.tradeanalyzer.app.data.SimulationProgress
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import com.tradeanalyzer.app.ui.theme.ThemeMode
import com.tradeanalyzer.app.ui.theme.TradeAnalyzerTheme
import kotlin.math.abs
import kotlin.math.max

private val SIM_STRATEGIES = listOf(
    "auto" to "Auto (Best)",
    "mt5_trendline" to "Trendlines",
    "forex_trend_pullback" to "Trend Pullback",
    "mt5_mean_reversion" to "BB + RSI",
    "mt5_squeeze_macd" to "Squeeze+MACD",
    "mt5_supertrend" to "SuperTrend",
    "mt5_donchian_breakout" to "Donchian Breakout",
    "h4_breakout_retest" to "H4 Breakout & Retest",
    "forex_asian_breakout" to "Asian Breakout",
    "lsf" to "L.S.F.",
)

@Composable
fun SimulatorScreen(
    state: AppUiState,
    onRunSimulation: (symbol: String, strategy: String, entryMode: String, tp2R: Double, useTrend: Boolean) -> Unit,
) {
    val c = LocalBrandColors.current
    val sim = state.simulation

    var symbol by remember { mutableStateOf("cryBTCUSD") }
    var strategy by remember { mutableStateOf("auto") }
    var entryMode by remember { mutableStateOf("LIMIT_RETEST") }
    var tp2R by remember { mutableDoubleStateOf(2.0) }
    var useTrend by remember { mutableStateOf(true) }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
    ) {
        // 1. MT5 Strategy Tester Configuration
        item {
            Mt5SectionBar(title = "Strategy Tester (6-Month Replay)")
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 12.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(
                    text = "Symbol",
                    color = c.textMuted,
                    fontSize = 11.5.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    PlainEnglish.MARKETS.forEach { (code, shortLabel) ->
                        val selected = symbol == code
                        Surface(
                            color = if (selected) c.mt5Blue else c.surface,
                            shape = RoundedCornerShape(4.dp),
                            modifier = Modifier
                                .border(1.dp, if (selected) c.mt5Blue else c.border, RoundedCornerShape(4.dp))
                                .clickable { symbol = code },
                        ) {
                            Text(
                                text = shortLabel,
                                color = if (selected) Color.White else c.textPrimary,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.Bold,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                            )
                        }
                    }
                }

                Text(
                    text = "Inbuilt MT5 Strategy",
                    color = c.textMuted,
                    fontSize = 11.5.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    SIM_STRATEGIES.forEach { (code, label) ->
                        val selected = strategy == code
                        Surface(
                            color = if (selected) c.mt5Blue else c.surface,
                            shape = RoundedCornerShape(4.dp),
                            modifier = Modifier
                                .border(1.dp, if (selected) c.mt5Blue else c.border, RoundedCornerShape(4.dp))
                                .clickable { strategy = code },
                        ) {
                            Text(
                                text = label,
                                color = if (selected) Color.White else c.textPrimary,
                                fontSize = 11.5.sp,
                                fontWeight = FontWeight.Bold,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                            )
                        }
                    }
                }

                Text(
                    text = "Entry Execution",
                    color = c.textMuted,
                    fontSize = 11.5.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    SimChoicePill(
                        label = "Pullback Limit",
                        selected = entryMode == "LIMIT_RETEST",
                        onClick = { entryMode = "LIMIT_RETEST" },
                        modifier = Modifier.weight(1f),
                    )
                    SimChoicePill(
                        label = "Instant Market",
                        selected = entryMode == "MARKET",
                        onClick = { entryMode = "MARKET" },
                        modifier = Modifier.weight(1f),
                    )
                }

                Text(
                    text = "Profit Target (R Multiple)",
                    color = c.textMuted,
                    fontSize = 11.5.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    SimChoicePill(
                        label = "2.0x Risk",
                        selected = tp2R == 2.0,
                        onClick = { tp2R = 2.0 },
                        modifier = Modifier.weight(1f),
                    )
                    SimChoicePill(
                        label = "3.0x Risk",
                        selected = tp2R == 3.0,
                        onClick = { tp2R = 3.0 },
                        modifier = Modifier.weight(1f),
                    )
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = "Only Trade With Main Trend",
                            color = c.textPrimary,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Text(
                            text = "Filters out counter-trend entries",
                            color = c.textMuted,
                            fontSize = 11.sp,
                        )
                    }
                    Switch(
                        checked = useTrend,
                        onCheckedChange = { useTrend = it },
                        colors = SwitchDefaults.colors(
                            checkedThumbColor = Color.White,
                            checkedTrackColor = c.mt5Blue,
                        ),
                    )
                }

                Button(
                    onClick = { onRunSimulation(symbol, strategy, entryMode, tp2R, useTrend) },
                    enabled = !sim.running,
                    colors = ButtonDefaults.buttonColors(
                        containerColor = c.mt5Blue,
                        contentColor = Color.White,
                    ),
                    shape = RoundedCornerShape(5.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(44.dp),
                ) {
                    if (sim.running) {
                        CircularProgressIndicator(color = Color.White, modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(8.dp))
                        Text("Simulating (${sim.pct.toInt()}%)...", fontWeight = FontWeight.Bold, fontSize = 13.sp)
                    } else {
                        Icon(Icons.Rounded.PlayArrow, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(5.dp))
                        Text("Start 6-Month Simulation", fontWeight = FontWeight.Bold, fontSize = 13.5.sp)
                    }
                }
            }
            HorizontalDivider(color = c.border, thickness = 1.dp)
        }

        // 2. Live Progress, Dotted Metrics, Equity Curve & Deal Feed
        if (sim.running || sim.finished || !sim.error.isNullOrBlank()) {
            item {
                Mt5SectionBar(
                    title = if (sim.finished) "Results" else "Live Replay",
                    trailing = {
                        Text(
                            text = "${sim.pct.toInt()}%",
                            color = c.mt5Blue,
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold,
                            fontFamily = FontFamily.Monospace,
                        )
                    },
                )

                if (!sim.error.isNullOrBlank()) {
                    Text(
                        text = "Error: ${sim.error}",
                        color = c.mt5Red,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.padding(16.dp),
                    )
                } else {
                    LinearProgressIndicator(
                        progress = { (sim.pct / 100f).coerceIn(0f, 1f) },
                        color = if (sim.finished && sim.netPnl < 0) c.mt5Red else c.mt5Blue,
                        trackColor = c.border,
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(4.dp),
                    )

                    Text(
                        text = sim.message,
                        color = c.textMuted,
                        fontSize = 12.sp,
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp),
                    )

                    Mt5KvRow("Test Balance", "$${"%,.2f".format(sim.equity)}")
                    Mt5KvRow(
                        label = "Profit / Loss",
                        value = "${if (sim.netPnl >= 0) "+" else "-"}$${"%.2f".format(abs(sim.netPnl))}",
                        valueColor = if (sim.netPnl >= 0) c.mt5Blue else c.mt5Red,
                    )
                    Mt5KvRow("Deals", "${sim.trades} (${sim.wins}W / ${sim.losses}L)")
                    Mt5KvRow(
                        label = "Win Rate",
                        value = "${"%.1f".format(sim.winRatePct)}%",
                        valueColor = if (sim.winRatePct >= 50) c.mt5Blue else c.amber,
                    )

                    if (sim.equityCurve.size >= 2) {
                        Spacer(Modifier.height(8.dp))
                        EquityCurveCanvas(
                            points = sim.equityCurve,
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 16.dp)
                                .height(130.dp),
                        )
                        Spacer(Modifier.height(10.dp))
                    }

                    if (sim.recentTrades.isNotEmpty()) {
                        Mt5SectionBar(title = "Simulated Deals Feed")
                        sim.recentTrades.forEach { tr ->
                            val win = tr.pnl >= 0
                            val isBuy = tr.direction.equals("LONG", ignoreCase = true)
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 16.dp, vertical = 9.dp),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Column(modifier = Modifier.weight(1f)) {
                                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                        Text(
                                            text = "#${tr.tradeId}",
                                            color = c.textPrimary,
                                            fontSize = 13.sp,
                                            fontWeight = FontWeight.Bold,
                                            fontFamily = FontFamily.Monospace,
                                        )
                                        Text(
                                            text = if (isBuy) "buy" else "sell",
                                            color = if (isBuy) c.mt5Blue else c.mt5Red,
                                            fontSize = 12.5.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                        Text(
                                            text = tr.date,
                                            color = c.textMuted,
                                            fontSize = 11.5.sp,
                                            fontFamily = FontFamily.Monospace,
                                        )
                                    }
                                    Text(
                                        text = PlainEnglish.exitReason(tr.exitReason),
                                        color = c.textMuted,
                                        fontSize = 11.sp,
                                    )
                                }
                                Text(
                                    text = "${if (win) "+" else "-"}$${"%.2f".format(abs(tr.pnl))}",
                                    color = if (win) c.mt5Blue else c.mt5Red,
                                    fontSize = 14.sp,
                                    fontWeight = FontWeight.Bold,
                                    fontFamily = FontFamily.Monospace,
                                )
                            }
                            HorizontalDivider(color = c.border, thickness = 0.8.dp)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun SimChoicePill(
    label: String,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = LocalBrandColors.current
    Box(
        modifier = modifier
            .clip(RoundedCornerShape(4.dp))
            .background(if (selected) c.mt5Blue.copy(alpha = 0.14f) else c.surface)
            .border(1.dp, if (selected) c.mt5Blue else c.border, RoundedCornerShape(4.dp))
            .clickable { onClick() }
            .padding(horizontal = 10.dp, vertical = 9.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text = label,
            color = if (selected) c.mt5Blue else c.textPrimary,
            fontSize = 12.sp,
            fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
            maxLines = 1,
        )
    }
}

@Composable
private fun EquityCurveCanvas(
    points: List<Double>,
    modifier: Modifier = Modifier,
) {
    val c = LocalBrandColors.current
    val isUp = (points.lastOrNull() ?: 1000.0) >= (points.firstOrNull() ?: 1000.0)
    val lineColor = if (isUp) c.mt5Blue else c.mt5Red

    Box(
        modifier = modifier
            .background(c.surface, RoundedCornerShape(4.dp))
            .border(1.dp, c.border, RoundedCornerShape(4.dp))
            .padding(8.dp),
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            val minV = points.minOrNull() ?: 0.0
            val maxV = points.maxOrNull() ?: 1.0
            val span = max(maxV - minV, 1.0)
            val path = Path()
            val step = size.width / max(points.size - 1, 1)

            points.forEachIndexed { idx, v ->
                val x = idx * step
                val norm = ((v - minV) / span).toFloat()
                val y = size.height - (norm * size.height * 0.86f + size.height * 0.07f)
                if (idx == 0) path.moveTo(x, y) else path.lineTo(x, y)
            }
            drawPath(
                path = path,
                color = lineColor,
                style = Stroke(width = 3f, cap = StrokeCap.Round),
            )
            val startNorm = ((points.first() - minV) / span).toFloat()
            val baseY = size.height - (startNorm * size.height * 0.86f + size.height * 0.07f)
            drawLine(
                color = c.border,
                start = Offset(0f, baseY),
                end = Offset(size.width, baseY),
                strokeWidth = 1.2f,
            )
        }
    }
}

@Preview(name = "MT5 Simulator Dark", showBackground = true, widthDp = 390, heightDp = 780)
@Composable
private fun SimulatorPreviewDark() {
    TradeAnalyzerTheme(ThemeMode.DARK) {
        SimulatorScreen(
            state = AppUiState(
                simulation = SimulationProgress(
                    finished = true,
                    pct = 100f,
                    message = "Finished! Made +$214.50 across 24 trades (75.0% wins · Score 1.88)",
                    equity = 1214.50,
                    netPnl = 214.50,
                    trades = 24,
                    wins = 18,
                    losses = 6,
                    winRatePct = 75.0,
                    equityCurve = listOf(1000.0, 1020.0, 1012.0, 1055.0, 1110.0, 1168.0, 1214.5),
                    recentTrades = listOf(
                        SimTradeEvent(24, "2026-11-18", "LONG", "TP2", 18.40),
                        SimTradeEvent(23, "2026-11-14", "SHORT", "STOP_LOSS", -8.20),
                    ),
                ),
            ),
            onRunSimulation = { _, _, _, _, _ -> },
        )
    }
}
