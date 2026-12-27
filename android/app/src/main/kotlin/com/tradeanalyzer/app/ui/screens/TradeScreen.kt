package com.tradeanalyzer.app.ui.screens

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.ui.platform.LocalContext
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
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.PauseCircle
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.data.AccountSummary
import com.tradeanalyzer.app.data.OpenTrade
import com.tradeanalyzer.app.data.PendingSignalItem
import com.tradeanalyzer.app.data.PlainEnglish
import com.tradeanalyzer.app.data.UserProfile
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import com.tradeanalyzer.app.ui.theme.ThemeMode
import com.tradeanalyzer.app.ui.theme.TradeAnalyzerTheme
import kotlin.math.abs

@Composable
fun TradeScreen(
    state: AppUiState,
    onOpenDrawer: () -> Unit,
    onRefresh: () -> Unit,
    onToggleOwnerMode: () -> Unit,
    onTogglePauseOrStop: () -> Unit,
    onCloseTrade: (Long) -> Unit,
    onSignalAction: (String, String) -> Unit = { _, _ -> },
    onOpenSafety: () -> Unit,
    onResetPracticeWallet: () -> Unit = {},
    onOpenChart: (String) -> Unit = {},
    onSelectOwnerViewMode: (String) -> Unit = {},
) {
    val c = LocalBrandColors.current
    val context = LocalContext.current
    val user = state.user
    val isOwner = user?.isOwner == true
    val isPaused = if (isOwner) state.emergencyStop else (user?.active == false)
    val acc = state.account
    val shield = acc.riskShield ?: PlainEnglish.computeLocalRiskShield(
        balance = if (acc.connected && acc.balance > 0.0) acc.balance else (user?.derivBalance ?: 100.0).coerceAtLeast(100.0),
        riskPct = user?.riskPct ?: 0.5,
        riskMode = user?.riskMode ?: "pct",
        riskUsd = user?.riskUsd ?: 0.0,
        isOwner = isOwner,
        targetRr = user?.targetRr ?: 2.0,
    )
    val openPnl = state.openTrades.sumOf { it.profit }
    // Deriv Multiplier accounts deduct open stakes (`buyPrice`) from cash Balance upfront,
    // so true total account Equity = Cash Balance + Locked Open Stakes + Floating P/L.
    val isPracticeWallet = acc.accountId == "PRACTICE-10K"
    val lockedStake = if (isPracticeWallet) 0.0 else state.openTrades.sumOf { it.buyPrice }
    val liveEquity = acc.balance + lockedStake + openPnl
    val pnlColor = if (openPnl >= 0) c.mt5Blue else c.mt5Red

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
    ) {
        // 1. Signature MT5 Trade Top Bar with Floating P/L
        Mt5TopBar(
            title = "Trade",
            onOpenDrawer = onOpenDrawer,
            titleTrail = {
                Text(
                    text = "${if (openPnl >= 0) "+" else "-"}${"%.2f".format(abs(openPnl))} ${acc.currency}",
                    color = pnlColor,
                    fontSize = 15.sp,
                    fontWeight = FontWeight.ExtraBold,
                    fontFamily = FontFamily.Monospace,
                )
            },
            actions = {
                IconButton(onClick = onRefresh) {
                    Icon(
                        imageVector = Icons.Rounded.Refresh,
                        contentDescription = "Refresh Trade",
                        tint = c.textPrimary,
                        modifier = Modifier.size(20.dp),
                    )
                }
            },
        )

        LazyColumn(modifier = Modifier.fillMaxSize()) {
            if (isOwner) {
                item {
                    val activeView = state.ownerViewMode.ifBlank { state.tradingAccountMode }
                    val isRealView = activeView.equals("real", ignoreCase = true)
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .background(c.surface)
                            .padding(horizontal = 14.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            modifier = Modifier.weight(1f),
                        ) {
                            Box(
                                modifier = Modifier
                                    .size(9.dp)
                                    .background(if (isRealView) c.mt5Green else c.mt5Blue, CircleShape),
                            )
                            Column {
                                Text(
                                    text = if (isRealView) "Viewing: Real Money" else "Viewing: Demo Lab",
                                    color = c.textPrimary,
                                    fontSize = 12.5.sp,
                                    fontWeight = FontWeight.Bold,
                                )
                                Text(
                                    text = if (isRealView) "Live · A-List winners (55%+ WR)" else "Practice · All 18 markets",
                                    color = c.textMuted,
                                    fontSize = 10.5.sp,
                                )
                            }
                        }
                        Surface(
                            color = if (isRealView) c.bg else c.mt5Red.copy(alpha = 0.14f),
                            shape = RoundedCornerShape(6.dp),
                            border = BorderStroke(1.dp, if (isRealView) c.border else c.mt5Red.copy(alpha = 0.55f)),
                            modifier = Modifier.clickable { onSelectOwnerViewMode(if (isRealView) "demo" else "real") },
                        ) {
                            Text(
                                text = if (isRealView) "View Demo Lab ⇄" else "View Real Money ⇄",
                                color = if (isRealView) c.textPrimary else c.mt5Red,
                                fontSize = 11.5.sp,
                                fontWeight = FontWeight.Bold,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                            )
                        }
                    }
                    HorizontalDivider(color = c.border, thickness = 1.dp)
                }
            }
            if (acc.isPracticeWallet) {
                item {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .background(c.mt5Blue.copy(alpha = 0.10f))
                            .padding(horizontal = 14.dp, vertical = 12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = "Built-in $10,000 Practice Wallet",
                                color = c.textPrimary,
                                fontSize = 13.5.sp,
                                fontWeight = FontWeight.Bold,
                            )
                            Mt5TagPill(text = "PRACTICE", color = c.mt5Blue)
                        }
                        Text(
                            text = "Watching real live bot trades with virtual money — no Deriv account required yet.",
                            color = c.textMuted,
                            fontSize = 12.sp,
                            lineHeight = 17.sp,
                        )
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Button(
                                onClick = {
                                    runCatching {
                                        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(acc.derivSignupUrl)))
                                    }
                                },
                                colors = ButtonDefaults.buttonColors(containerColor = c.mt5Blue, contentColor = Color.White),
                                shape = RoundedCornerShape(5.dp),
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp),
                                modifier = Modifier.weight(1f),
                            ) {
                                Text("Create Free Deriv", fontSize = 11.5.sp, fontWeight = FontWeight.Bold, maxLines = 1)
                            }
                            Surface(
                                color = c.surface,
                                shape = RoundedCornerShape(5.dp),
                                modifier = Modifier
                                    .weight(1f)
                                    .border(1.dp, c.mt5Blue.copy(alpha = 0.5f), RoundedCornerShape(5.dp))
                                    .clickable { onOpenSafety() },
                            ) {
                                Text(
                                    text = "Connect Deriv",
                                    color = c.mt5Blue,
                                    fontSize = 11.5.sp,
                                    fontWeight = FontWeight.Bold,
                                    textAlign = TextAlign.Center,
                                    modifier = Modifier.padding(horizontal = 10.dp, vertical = 9.dp),
                                )
                            }
                            Surface(
                                color = c.surface,
                                shape = RoundedCornerShape(5.dp),
                                modifier = Modifier
                                    .border(1.dp, c.border, RoundedCornerShape(5.dp))
                                    .clickable { onResetPracticeWallet() },
                            ) {
                                Text(
                                    text = "Reset",
                                    color = c.textMuted,
                                    fontSize = 11.5.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    modifier = Modifier.padding(horizontal = 10.dp, vertical = 9.dp),
                                )
                            }
                        }
                    }
                    HorizontalDivider(color = c.mt5Blue.copy(alpha = 0.30f), thickness = 1.dp)
                }
            }
            if (user != null && !user.hasProAccess) {
                item {
                    val offer = state.proOffer
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .background(c.amber.copy(alpha = 0.10f))
                            .padding(horizontal = 14.dp, vertical = 12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = "Upgrade to Pro (${offer.priceLabel})",
                                color = c.textPrimary,
                                fontSize = 13.5.sp,
                                fontWeight = FontWeight.Bold,
                            )
                            Mt5TagPill(text = "FREE PLAN", color = c.amber)
                        }
                        Text(
                            text = "Unlock 24/7 Deriv Auto-Trading (Demo & Real), Telegram Live Alerts & Custom Risk Goals.",
                            color = c.textMuted,
                            fontSize = 12.sp,
                            lineHeight = 17.sp,
                        )
                        val practiceWins = state.closedTrades.filter { it.profit > 0.0 }
                        if (practiceWins.isNotEmpty()) {
                            val totalWon = practiceWins.sumOf { it.profit }
                            Surface(
                                color = c.mt5Green.copy(alpha = 0.14f),
                                shape = RoundedCornerShape(5.dp),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .border(1.dp, c.mt5Green.copy(alpha = 0.4f), RoundedCornerShape(5.dp)),
                            ) {
                                Text(
                                    text = "Nice win! Your Practice bot already booked +$${"%.2f".format(totalWon)} across ${practiceWins.size} winning trade${if (practiceWins.size == 1) "" else "s"} — upgrade to Pro to run this on your own Deriv account!",
                                    color = c.mt5Green,
                                    fontSize = 11.5.sp,
                                    fontWeight = FontWeight.Bold,
                                    lineHeight = 16.sp,
                                    modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
                                )
                            }
                        }
                        if (offer.paymentInfo.isNotBlank()) {
                            Text(
                                text = offer.paymentInfo,
                                color = c.textPrimary,
                                fontSize = 12.sp,
                                lineHeight = 17.sp,
                            )
                        }
                        if (offer.paymentUrl.isNotBlank() || offer.communityUrl.isNotBlank()) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                if (offer.paymentUrl.isNotBlank()) {
                                    Button(
                                        onClick = {
                                            runCatching {
                                                context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(offer.paymentUrl)))
                                            }
                                        },
                                        colors = ButtonDefaults.buttonColors(containerColor = c.mt5Green, contentColor = Color.White),
                                        shape = RoundedCornerShape(5.dp),
                                        modifier = Modifier.weight(1f),
                                    ) {
                                        Text("Upgrade / Pay Now", fontSize = 12.sp, fontWeight = FontWeight.Bold, maxLines = 1)
                                    }
                                }
                                if (offer.communityUrl.isNotBlank()) {
                                    Surface(
                                        color = c.surface,
                                        shape = RoundedCornerShape(5.dp),
                                        modifier = Modifier
                                            .weight(1f)
                                            .border(1.dp, c.mt5Blue.copy(alpha = 0.5f), RoundedCornerShape(5.dp))
                                            .clickable {
                                                runCatching {
                                                    context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(offer.communityUrl)))
                                                }
                                            },
                                    ) {
                                        Text(
                                            text = "Join Community",
                                            color = c.mt5Blue,
                                            fontSize = 12.sp,
                                            fontWeight = FontWeight.Bold,
                                            textAlign = TextAlign.Center,
                                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 10.dp),
                                        )
                                    }
                                }
                            }
                        }
                    }
                    HorizontalDivider(color = c.border, thickness = 1.dp)
                }
            }
            // 2. Signature MT5 Dotted Account Summary Block
            item {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(c.bg)
                        .padding(vertical = 8.dp),
                ) {
                    Mt5KvRow(
                        label = "Total Equity",
                        value = if (acc.connected) "$${"%,.2f".format(liveEquity)}" else "—",
                        valueColor = if (acc.connected) pnlColor else c.textMuted,
                    )
                    Mt5KvRow(
                        label = "Available Cash",
                        value = if (acc.connected) "$${"%,.2f".format(acc.balance)}" else "Not Connected",
                    )
                    if (acc.connected && lockedStake > 0.0) {
                        Mt5KvRow(
                            label = "In Open Trades",
                            value = "$${"%,.2f".format(lockedStake)} (max risk)",
                            valueColor = c.textMuted,
                        )
                    }
                    Mt5KvRow(
                        label = "Account",
                        value = if (acc.connected) {
                            "${acc.accountType.uppercase()} · ${acc.accountId}"
                        } else {
                            "Tap Safety to connect"
                        },
                        valueColor = if (acc.connected) c.mt5Green else c.mt5Blue,
                    )
                    Mt5KvRow(
                        label = "Risk / Trade",
                        value = "$${"%.2f".format(shield.riskPerTradeUsd)} (${"%.1f".format(shield.effectiveRiskPct)}%)",
                    )
                }
                HorizontalDivider(color = c.border, thickness = 1.dp)
            }

            // 3. Flat Safety Shield Progress Strip
            item {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(c.surface)
                        .clickable { onOpenSafety() }
                        .padding(horizontal = 16.dp, vertical = 10.dp),
                    horizontalArrangement = Arrangement.spacedBy(16.dp),
                ) {
                    Mt5ShieldBar(
                        label = "Daily Cap",
                        value = "$${"%.2f".format(shield.dailyLossLockUsd)} (${"%.0f".format(shield.dailyLossLockPct)}%)",
                        progress = 0.04f,
                        color = c.mt5Blue,
                        modifier = Modifier.weight(1f),
                    )
                    Mt5ShieldBar(
                        label = "Kill-Switch",
                        value = "$${"%.2f".format(shield.maxDrawdownKillUsd)} (${"%.0f".format(shield.maxDrawdownKillPct)}%)",
                        progress = 0.10f,
                        color = c.mt5Green,
                        modifier = Modifier.weight(1f),
                    )
                }
                HorizontalDivider(color = c.border, thickness = 1.dp)
            }

            // 4. Flat 2-Button MT5 Bot Control Bar
            item {
                val myExecMode = if (isOwner) state.executionMode else (user?.executionMode ?: "Demo Autonomous")
                val autoOn = myExecMode == "Demo Autonomous"
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(c.bg)
                        .padding(horizontal = 14.dp, vertical = 10.dp),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Button(
                        onClick = onToggleOwnerMode,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = if (autoOn) c.mt5Blue else c.amber,
                            contentColor = Color.White,
                        ),
                        shape = RoundedCornerShape(5.dp),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 11.dp),
                        modifier = Modifier.weight(1f),
                    ) {
                        Box(
                            modifier = Modifier
                                .size(7.dp)
                                .clip(CircleShape)
                                .background(Color.White),
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = if (autoOn) "Auto-Trade: ON" else "Ask Me First",
                            fontWeight = FontWeight.Bold,
                            fontSize = 12.5.sp,
                            maxLines = 1,
                        )
                    }

                    Button(
                        onClick = onTogglePauseOrStop,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = if (isPaused) c.mt5Green else c.mt5Red,
                            contentColor = Color.White,
                        ),
                        shape = RoundedCornerShape(5.dp),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 11.dp),
                        modifier = Modifier.weight(1f),
                    ) {
                        Icon(
                            imageVector = if (isPaused) Icons.Rounded.PlayArrow else Icons.Rounded.PauseCircle,
                            contentDescription = null,
                            modifier = Modifier.size(17.dp),
                        )
                        Spacer(Modifier.width(5.dp))
                        Text(
                            text = when {
                                isOwner && isPaused -> "RESUME ALL"
                                isOwner -> "STOP ALL"
                                isPaused -> "RESUME BOT"
                                else -> "PAUSE BOT"
                            },
                            fontWeight = FontWeight.Bold,
                            fontSize = 12.5.sp,
                            maxLines = 1,
                        )
                    }
                }
                HorizontalDivider(color = c.border, thickness = 1.dp)
            }

            // 4b. Pending 'Ask Me First' Trade Approvals (with countdown + live price-drift guard)
            if (state.pendingSignals.isNotEmpty()) {
                item {
                    Mt5SectionBar(
                        title = "Pending Approvals (${state.pendingSignals.size})",
                        trailing = { Mt5TagPill(text = "ASK ME FIRST", color = c.amber) },
                    )
                }
                items(state.pendingSignals, key = { it.id }) { sig ->
                    PendingApprovalCard(
                        sig = sig,
                        onApprove = { onSignalAction(sig.id, "APPROVE") },
                        onSkip = { onSignalAction(sig.id, "SKIP") },
                    )
                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                }
            }

            // 5. Positions Section Header
            item {
                Mt5SectionBar(
                    title = "Positions (${state.openTrades.size})",
                    trailing = {
                        Mt5TagPill(
                            text = if (isPaused) "PAUSED" else "SCANNING",
                            color = if (isPaused) c.mt5Red else c.mt5Blue,
                        )
                    },
                )
            }

            // 6. Edge-to-Edge MT5 Open Position Rows
            if (state.openTrades.isEmpty()) {
                item {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 16.dp, vertical = 26.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                    ) {
                        Text(
                            text = "No open positions",
                            color = c.textPrimary,
                            fontSize = 14.sp,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Text(
                            text = if (isPaused) {
                                "Bot is paused — no new trades will be placed until resumed."
                            } else {
                                "Scanning ${state.scanners.size.coerceAtLeast(7)} markets for 75%+ confidence setups."
                            },
                            color = c.textMuted,
                            fontSize = 12.sp,
                            textAlign = TextAlign.Center,
                        )
                    }
                    HorizontalDivider(color = c.border, thickness = 1.dp)
                }
            } else {
                items(state.openTrades, key = { it.contractId }) { trade ->
                    Mt5OpenPositionRow(
                        trade = trade,
                        isOwner = isOwner,
                        isPro = user?.hasProAccess == true,
                        onOpenChart = {
                            if (trade.symbol != "PRO_SIGNAL" && trade.contractType != "MASKED") {
                                onOpenChart(trade.symbol)
                            }
                        },
                        onClose = { onCloseTrade(trade.contractId) },
                    )
                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                }
            }

            // 7. Live Scanner Telemetry Section
            item {
                val scanner = state.scanners[state.selectedSymbol]
                Mt5SectionBar(title = "Bot Status · ${mt5SymbolSpec(state.selectedSymbol).code}")
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 10.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text(
                        text = "H1 Trend: ${PlainEnglish.trendLabel(scanner?.bias ?: "NEUTRAL")} · ${scanner?.activeZones ?: 0} price zones",
                        color = c.textPrimary,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                    )
                    val rrTxt = "1:${"%.2f".format(shield.targetRr).trimEnd('0').trimEnd('.')}"
                    Text(
                        text = "Auto-Shield: Risk $${"%.2f".format(shield.riskPerTradeUsd)} -> Target +$${"%.2f".format(shield.defaultTargetUsd)} ($rrTxt) · Momentum Guard arms at +$${"%.2f".format(shield.momentumWatchUsd)} · Max ${shield.maxOpenTrades} open · Daily Cap -$${"%.2f".format(shield.dailyLossLockUsd)}.",
                        color = c.textMuted,
                        fontSize = 12.sp,
                        lineHeight = 17.sp,
                    )
                }
            }
        }
    }
}

@Composable
private fun Mt5ShieldBar(
    label: String,
    value: String,
    progress: Float,
    color: Color,
    modifier: Modifier = Modifier,
) {
    val c = LocalBrandColors.current
    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(text = label, color = c.textMuted, fontSize = 11.sp)
            Text(
                text = value,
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
                .height(4.dp)
                .clip(RoundedCornerShape(2.dp)),
        )
    }
}

@Composable
private fun PendingApprovalCard(
    sig: PendingSignalItem,
    onApprove: () -> Unit,
    onSkip: () -> Unit,
) {
    val c = LocalBrandColors.current
    val isBuy = sig.direction.uppercase() == "LONG"
    val mins = sig.secondsRemaining / 60
    val secs = sig.secondsRemaining % 60
    val timerStr = "%02d:%02d".format(mins, secs)
    val entryStr = formatMt5Price(sig.symbol, sig.entry)
    val liveStr = sig.currentPrice?.let { formatMt5Price(sig.symbol, it) } ?: "—"

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(c.surface)
            .padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = PlainEnglish.marketName(sig.symbol),
                    color = c.textPrimary,
                    fontSize = 14.5.sp,
                    fontWeight = FontWeight.Bold,
                )
                Mt5TagPill(
                    text = if (isBuy) "BUY" else "SELL",
                    color = if (isBuy) c.mt5Blue else c.mt5Red,
                )
            }
            Mt5TagPill(text = "Expires $timerStr", color = c.amber)
        }
        Text(
            text = "Planned: $entryStr · Live: $liveStr · Target ${sig.tp2R}R · ${sig.score}% confidence",
            color = c.textMuted,
            fontSize = 11.5.sp,
            fontFamily = FontFamily.Monospace,
        )
        if (!sig.entryStillValid && !sig.invalidReason.isNullOrBlank()) {
            Text(
                text = sig.invalidReason,
                color = c.amber,
                fontSize = 12.sp,
                fontWeight = FontWeight.SemiBold,
            )
        }
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Button(
                onClick = onApprove,
                enabled = sig.entryStillValid,
                colors = ButtonDefaults.buttonColors(
                    containerColor = c.mt5Green,
                    contentColor = Color.White,
                ),
                shape = RoundedCornerShape(5.dp),
                modifier = Modifier.weight(1f),
            ) {
                Text(
                    text = if (sig.entryStillValid) "Approve & Place Trade" else "Entry Missed",
                    fontSize = 12.5.sp,
                    fontWeight = FontWeight.Bold,
                )
            }
            Button(
                onClick = onSkip,
                colors = ButtonDefaults.buttonColors(
                    containerColor = c.border,
                    contentColor = c.textPrimary,
                ),
                shape = RoundedCornerShape(5.dp),
            ) {
                Text("Skip", fontSize = 12.5.sp, fontWeight = FontWeight.Bold)
            }
        }
    }
}

@Composable
private fun Mt5OpenPositionRow(
    trade: OpenTrade,
    isOwner: Boolean = true,
    isPro: Boolean = true,
    onOpenChart: () -> Unit = {},
    onClose: () -> Unit,
) {
    val c = LocalBrandColors.current
    val isMasked = trade.symbol == "PRO_SIGNAL" || trade.contractType.equals("MASKED", ignoreCase = true)
    val isBuy = trade.contractType.uppercase().contains("UP")
    val dirColor = if (isBuy) c.mt5Blue else c.mt5Red
    val pnlColor = if (trade.profit >= 0) c.mt5Blue else c.mt5Red
    val spec = mt5SymbolSpec(trade.symbol)
    val entryStr = trade.entrySpot?.let { formatMt5Price(trade.symbol, it) } ?: "—"
    val curStr = trade.currentSpot?.let { formatMt5Price(trade.symbol, it) } ?: "—"

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(c.bg)
            .clickable(enabled = !isMasked) { onOpenChart() }
            .padding(horizontal = 16.dp, vertical = 11.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Column(
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(3.dp),
        ) {
            if (isMasked) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Text(
                        text = "Pro Signal Active",
                        color = c.textPrimary,
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Mt5TagPill(text = "LIVE PRACTICE", color = c.amber)
                }
                Text(
                    text = "Market & entry reveal after 15m · Upgrade to Pro for instant Deriv auto-trades",
                    color = c.textMuted,
                    fontSize = 11.sp,
                )
            } else {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Text(
                        text = "${spec.code},",
                        color = c.textPrimary,
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        text = "${if (isBuy) "buy" else "sell"} $${"%.2f".format(trade.buyPrice)}",
                        color = dirColor,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold,
                        fontFamily = FontFamily.Monospace,
                    )
                    Text(
                        text = "Chart →",
                        color = c.mt5Blue,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.SemiBold,
                    )
                }
                Text(
                    text = "$entryStr → $curStr  (${"%.1f".format(trade.profitPct)}%)",
                    color = c.textMuted,
                    fontSize = 12.sp,
                    fontFamily = FontFamily.Monospace,
                )
                if (trade.purchaseTime > 0L) {
                    val openedWat = PlainEnglish.formatWatDateTime(trade.purchaseTime)
                    val runningDur = PlainEnglish.formatDuration(trade.purchaseTime)
                    Text(
                        text = "Opened $openedWat · Running $runningDur",
                        color = c.textMuted,
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                }
                if (isOwner) {
                    if (trade.trailingActive && trade.trailingFloorUsd != null) {
                        val guardTag = if (trade.momentumGuardActive) " · Momentum Guard ON" else ""
                        Text(
                            text = "Trailing Floor: +$${"%.2f".format(trade.trailingFloorUsd)} (Peak +$${"%.2f".format(trade.trailingPeakUsd ?: 0.0)})$guardTag",
                            color = c.mt5Green,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Bold,
                            fontFamily = FontFamily.Monospace,
                        )
                    } else {
                        Text(
                            text = "Break-Even locks +$${"%.2f".format(trade.buyPrice * 1.40)} · Momentum Guard +$${"%.2f".format(trade.buyPrice * trade.momentumGuardR)}",
                            color = c.textMuted,
                            fontSize = 11.sp,
                            fontFamily = FontFamily.Monospace,
                        )
                    }
                } else if (isPro) {
                    if (trade.trailingActive && trade.trailingFloorUsd != null) {
                        Text(
                            text = "Profit Locked: +$${"%.2f".format(trade.trailingFloorUsd)} · Trailing Stop ON",
                            color = c.mt5Green,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Bold,
                            fontFamily = FontFamily.Monospace,
                        )
                    } else {
                        Text(
                            text = "Auto Profit-Protection Active",
                            color = c.textMuted,
                            fontSize = 11.sp,
                            fontFamily = FontFamily.Monospace,
                        )
                    }
                }
            }
        }

        Column(
            horizontalAlignment = Alignment.End,
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text(
                text = "${if (trade.profit >= 0) "+" else "-"}${"%.2f".format(abs(trade.profit))}",
                color = pnlColor,
                fontSize = 16.sp,
                fontWeight = FontWeight.ExtraBold,
                fontFamily = FontFamily.Monospace,
            )
            Surface(
                color = c.mt5Red.copy(alpha = 0.12f),
                shape = RoundedCornerShape(3.dp),
                modifier = Modifier
                    .border(1.dp, c.mt5Red.copy(alpha = 0.45f), RoundedCornerShape(3.dp))
                    .clickable { onClose() },
            ) {
                Text(
                    text = "Close",
                    color = c.mt5Red,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
                )
            }
        }
    }
}

@Preview(name = "MT5 Trade Dark", showBackground = true, widthDp = 390, heightDp = 780)
@Composable
private fun TradeDarkPreview() {
    TradeAnalyzerTheme(ThemeMode.DARK) {
        TradeScreen(
            state = AppUiState(
                user = UserProfile("1", "owner@ai.com", "Alex Owner", "owner", true, 0.5, "Demo Autonomous", "demo", "VRTC93666948", "USD", 1248.50, true, null),
                account = AccountSummary(true, "VRTC93666948", "demo", "USD", 1248.50),
                openTrades = listOf(
                    OpenTrade(9001, "cryBTCUSD", "MULTUP", 20.0, 45210.0, 45586.92, 18.40, 92.0),
                    OpenTrade(9002, "frxEURUSD", "MULTDOWN", 15.0, 1.08490, 1.08530, -3.15, -21.0),
                ),
            ),
            onOpenDrawer = {},
            onRefresh = {},
            onToggleOwnerMode = {},
            onTogglePauseOrStop = {},
            onCloseTrade = {},
            onOpenSafety = {},
        )
    }
}
