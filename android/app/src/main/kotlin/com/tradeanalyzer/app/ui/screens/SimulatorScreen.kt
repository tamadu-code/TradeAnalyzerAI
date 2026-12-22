package com.tradeanalyzer.app.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Science
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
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
import kotlin.math.max

@Composable
fun SimulatorScreen(
    state: AppUiState,
    onRunSimulation: (symbol: String, entryMode: String, tp2R: Double, useTrend: Boolean) -> Unit,
) {
    val c = LocalBrandColors.current
    val sim = state.simulation

    var symbol by remember { mutableStateOf("cryBTCUSD") }
    var entryMode by remember { mutableStateOf("LIMIT_RETEST") }
    var tp2R by remember { mutableDoubleStateOf(2.0) }
    var useTrend by remember { mutableStateOf(true) }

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
                        text = "Strategy Simulator",
                        color = c.textPrimary,
                        fontSize = 22.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        text = "Watch a 6-month practice test run live before risking a cent",
                        color = c.textMuted,
                        fontSize = 13.sp,
                    )
                }
                Icon(
                    imageVector = Icons.Rounded.Science,
                    contentDescription = null,
                    tint = c.emerald,
                    modifier = Modifier.size(28.dp),
                )
            }
        }

        // Configuration Card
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
                    Text(
                        text = "1. Pick a Market to Test",
                        color = c.textPrimary,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        PlainEnglish.MARKETS.forEach { (code, shortLabel) ->
                            val selected = symbol == code
                            Surface(
                                color = if (selected) c.emerald else c.surfaceElevated,
                                shape = RoundedCornerShape(999.dp),
                                border = BorderStroke(1.dp, if (selected) c.emerald else c.border),
                                modifier = Modifier.clickable { symbol = code },
                            ) {
                                Text(
                                    text = shortLabel,
                                    color = if (selected) {
                                        if (c.isDark) Color(0xFF04130C) else Color.White
                                    } else c.textPrimary,
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 7.dp),
                                )
                            }
                        }
                    }

                    Text(
                        text = "2. Entry Timing",
                        color = c.textPrimary,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        SimChoicePill(
                            label = "Wait for Better Price",
                            selected = entryMode == "LIMIT_RETEST",
                            onClick = { entryMode = "LIMIT_RETEST" },
                            modifier = Modifier.weight(1f),
                        )
                        SimChoicePill(
                            label = "Enter Right Away",
                            selected = entryMode == "MARKET",
                            onClick = { entryMode = "MARKET" },
                            modifier = Modifier.weight(1f),
                        )
                    }

                    Text(
                        text = "3. Main Profit Goal",
                        color = c.textPrimary,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        SimChoicePill(
                            label = "2.0x Risk (Higher Wins)",
                            selected = tp2R == 2.0,
                            onClick = { tp2R = 2.0 },
                            modifier = Modifier.weight(1f),
                        )
                        SimChoicePill(
                            label = "3.0x Risk (Bigger Payout)",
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
                                text = "Skips trades that go against the bigger market wave",
                                color = c.textMuted,
                                fontSize = 11.sp,
                            )
                        }
                        Switch(
                            checked = useTrend,
                            onCheckedChange = { useTrend = it },
                            colors = SwitchDefaults.colors(checkedThumbColor = Color.White, checkedTrackColor = c.emerald),
                        )
                    }

                    Button(
                        onClick = { onRunSimulation(symbol, entryMode, tp2R, useTrend) },
                        enabled = !sim.running,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = c.emerald,
                            contentColor = if (c.isDark) Color(0xFF04130C) else Color.White,
                        ),
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(50.dp),
                    ) {
                        if (sim.running) {
                            CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                            Spacer(Modifier.width(8.dp))
                            Text("Simulation Running (${sim.pct.toInt()}%)...", fontWeight = FontWeight.Bold)
                        } else {
                            Icon(Icons.Rounded.PlayArrow, contentDescription = null, modifier = Modifier.size(20.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("Start 6-Month Live Simulation", fontWeight = FontWeight.Bold, fontSize = 14.sp)
                        }
                    }
                }
            }
        }

        // Live Progress & Balance Curve
        if (sim.running || sim.finished || !sim.error.isNullOrBlank()) {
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
                        if (!sim.error.isNullOrBlank()) {
                            Text(
                                text = "Error: ${sim.error}",
                                color = c.coral,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                        } else {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                            ) {
                                Text(
                                    text = if (sim.finished) "Simulation Complete" else "Replaying Market History...",
                                    color = c.textPrimary,
                                    fontSize = 14.sp,
                                    fontWeight = FontWeight.Bold,
                                )
                                Text(
                                    text = "${sim.pct.toInt()}%",
                                    color = c.cyan,
                                    fontSize = 13.sp,
                                    fontWeight = FontWeight.Bold,
                                    fontFamily = FontFamily.Monospace,
                                )
                            }
                            LinearProgressIndicator(
                                progress = { (sim.pct / 100f).coerceIn(0f, 1f) },
                                color = if (sim.finished) c.emerald else c.cyan,
                                trackColor = c.border,
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(7.dp)
                                    .clip(RoundedCornerShape(999.dp)),
                            )
                            Text(
                                text = sim.message,
                                color = c.textMuted,
                                fontSize = 12.sp,
                                lineHeight = 17.sp,
                            )

                            // Live 2x2 Metrics
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                SimMetricTile(
                                    label = "Test Balance",
                                    value = "$${"%,.2f".format(sim.equity)}",
                                    color = c.textPrimary,
                                    modifier = Modifier.weight(1f),
                                )
                                SimMetricTile(
                                    label = "Profit / Loss",
                                    value = "${if (sim.netPnl >= 0) "+" else "-"}$${"%.2f".format(kotlin.math.abs(sim.netPnl))}",
                                    color = if (sim.netPnl >= 0) c.emerald else c.coral,
                                    modifier = Modifier.weight(1f),
                                )
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                SimMetricTile(
                                    label = "Trades Taken",
                                    value = "${sim.trades} (${sim.wins}W / ${sim.losses}L)",
                                    color = c.cyan,
                                    modifier = Modifier.weight(1f),
                                )
                                SimMetricTile(
                                    label = "Win Rate",
                                    value = "${"%.1f".format(sim.winRatePct)}%",
                                    color = if (sim.winRatePct >= 50) c.emerald else c.amber,
                                    modifier = Modifier.weight(1f),
                                )
                            }

                            // Live Equity Curve Canvas
                            if (sim.equityCurve.size >= 2) {
                                EquityCurveCanvas(
                                    points = sim.equityCurve,
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .height(120.dp),
                                )
                            }

                            // Recent Trade Feed
                            if (sim.recentTrades.isNotEmpty()) {
                                Text(
                                    text = "Live Trade Feed",
                                    color = c.textPrimary,
                                    fontSize = 13.sp,
                                    fontWeight = FontWeight.Bold,
                                )
                                sim.recentTrades.forEachIndexed { idx, tr ->
                                    val win = tr.pnl >= 0
                                    Row(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .padding(vertical = 5.dp),
                                        horizontalArrangement = Arrangement.SpaceBetween,
                                        verticalAlignment = Alignment.CenterVertically,
                                    ) {
                                        Column(modifier = Modifier.weight(1f)) {
                                            Text(
                                                text = "#${tr.tradeId} · ${PlainEnglish.directionLabel(tr.direction)} · ${tr.date}",
                                                color = c.textPrimary,
                                                fontSize = 12.sp,
                                                fontWeight = FontWeight.SemiBold,
                                            )
                                            Text(
                                                text = PlainEnglish.exitReason(tr.exitReason),
                                                color = c.textMuted,
                                                fontSize = 11.sp,
                                            )
                                        }
                                        Text(
                                            text = "${if (win) "+" else "-"}$${"%.2f".format(kotlin.math.abs(tr.pnl))}",
                                            color = if (win) c.emerald else c.coral,
                                            fontSize = 13.sp,
                                            fontWeight = FontWeight.Bold,
                                            fontFamily = FontFamily.Monospace,
                                        )
                                    }
                                    if (idx < sim.recentTrades.lastIndex) {
                                        HorizontalDivider(color = c.border.copy(alpha = 0.5f))
                                    }
                                }
                            }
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
            .clip(RoundedCornerShape(12.dp))
            .background(if (selected) c.cyan.copy(alpha = 0.16f) else c.surfaceElevated)
            .border(1.dp, if (selected) c.cyan else c.border, RoundedCornerShape(12.dp))
            .clickable { onClick() }
            .padding(horizontal = 10.dp, vertical = 10.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text = label,
            color = if (selected) c.cyan else c.textPrimary,
            fontSize = 12.sp,
            fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
            maxLines = 1,
        )
    }
}

@Composable
private fun SimMetricTile(
    label: String,
    value: String,
    color: Color,
    modifier: Modifier = Modifier,
) {
    val c = LocalBrandColors.current
    Surface(
        color = c.surfaceElevated,
        shape = RoundedCornerShape(12.dp),
        border = BorderStroke(1.dp, c.border),
        modifier = modifier,
    ) {
        Column(modifier = Modifier.padding(10.dp)) {
            Text(text = label, color = c.textMuted, fontSize = 11.sp)
            Spacer(Modifier.height(2.dp))
            Text(
                text = value,
                color = color,
                fontSize = 15.sp,
                fontWeight = FontWeight.ExtraBold,
                fontFamily = FontFamily.Monospace,
            )
        }
    }
}

@Composable
private fun EquityCurveCanvas(
    points: List<Double>,
    modifier: Modifier = Modifier,
) {
    val c = LocalBrandColors.current
    val isUp = (points.lastOrNull() ?: 1000.0) >= (points.firstOrNull() ?: 1000.0)
    val lineColor = if (isUp) c.emerald else c.coral
    val bg = if (c.isDark) Color(0xFF0A0F18) else Color(0xFFF8FAFC)

    Box(
        modifier = modifier
            .clip(RoundedCornerShape(12.dp))
            .background(bg)
            .border(1.dp, c.border, RoundedCornerShape(12.dp))
            .padding(10.dp),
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
                style = Stroke(width = 3.5f, cap = StrokeCap.Round),
            )
            // Baseline at start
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

@Preview(name = "Simulator Dark", showBackground = true, widthDp = 390, heightDp = 780)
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
            onRunSimulation = { _, _, _, _ -> },
        )
    }
}
