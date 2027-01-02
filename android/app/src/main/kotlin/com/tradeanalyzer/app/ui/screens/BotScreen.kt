package com.tradeanalyzer.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.data.JournalEntry
import com.tradeanalyzer.app.data.PlainEnglish
import com.tradeanalyzer.app.data.ScalpLabStatus
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import kotlin.math.abs

private enum class BotSubTab(val label: String) {
    DAY_LAB("DAY LAB"),
    SCALP("⚡ SCALP LAB"),
}

@Composable
fun BotScreen(
    state: AppUiState,
    onOpenDrawer: () -> Unit,
    onLoadLearning: () -> Unit,
    onLoadScalp: () -> Unit,
    onToggleScalp: (enabled: Boolean, enableInvalidationCut: Boolean?, newsScalpingEnabled: Boolean?, scalpRealEnabled: Boolean?, scalpRealEarlyTrail: Boolean?, fxScalpingEnabled: Boolean?) -> Unit,
    onUnpauseScalpSymbol: (String) -> Unit,
    onLoadJournal: () -> Unit,
    onRunCycle: () -> Unit,
    onRunSimulation: (symbol: String, strategy: String, entryMode: String, tp2R: Double, useTrend: Boolean) -> Unit,
) {
    val c = LocalBrandColors.current
    val isScalpWs = state.workspaceMode.equals("scalp", ignoreCase = true)

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
    ) {
        Mt5TopBar(
            title = if (isScalpWs) "Scalp Lab" else "Day Lab",
            onOpenDrawer = onOpenDrawer,
            actions = {},
        )

        Box(modifier = Modifier.weight(1f).fillMaxWidth()) {
            if (isScalpWs) {
                ScalpLabScreen(
                    status = state.scalpStatus,
                    busy = state.scalpBusy,
                    isOwner = state.user?.isOwner == true,
                    onRefresh = onLoadScalp,
                    onToggle = onToggleScalp,
                    onUnpauseSymbol = onUnpauseScalpSymbol,
                )
            } else {
                LearningScreen(
                    state = state,
                    onLoadLearning = onLoadLearning,
                    onRunCycle = onRunCycle,
                )
            }
        }
    }
}

@Composable
private fun ScalpLabScreen(
    status: ScalpLabStatus?,
    busy: Boolean,
    isOwner: Boolean,
    onRefresh: () -> Unit,
    onToggle: (enabled: Boolean, enableInvalidationCut: Boolean?, newsScalpingEnabled: Boolean?, scalpRealEnabled: Boolean?, scalpRealEarlyTrail: Boolean?, fxScalpingEnabled: Boolean?) -> Unit,
    onUnpauseSymbol: (String) -> Unit,
) {
    val c = LocalBrandColors.current
    LaunchedEffect(Unit) { onRefresh() }

    if (!isOwner) {
        Box(modifier = Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
            Text(
                text = "Scalp Lab (Demo-Only) is currently available to the bot owner while testing.",
                color = c.textMuted,
                fontSize = 13.sp,
                textAlign = TextAlign.Center,
            )
        }
        return
    }

    val st = status ?: ScalpLabStatus()
    val on = st.enabled
    var scalpSubTab by rememberSaveable { mutableStateOf(0) } // 0=Overview, 1=Markets, 2=Learner, 3=FX News

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
    ) {
        item {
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
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = "Scalp Lab · 9 Synthetics + 4 Always-On FX",
                            color = c.textPrimary,
                            fontSize = 13.5.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        Text(
                            text = "M5 Pullback-Continuation · Always-On FX follows 20-trade Scalp A-List promotion.",
                            color = c.textMuted,
                            fontSize = 11.5.sp,
                        )
                    }
                    Mt5TagPill(
                        text = if (on) "ON (DEMO)" else "OFF",
                        color = if (on) c.mt5Green else c.textMuted,
                    )
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Button(
                        onClick = { onToggle(!on, null, null, null, null, null) },
                        enabled = !busy,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = if (on) c.mt5Green else c.mt5Red,
                            contentColor = Color.White,
                        ),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            text = if (on) "Scalping: ON" else "Scalping: OFF",
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Button(
                        onClick = { onToggle(on, null, null, null, null, !st.fxScalpingEnabled) },
                        enabled = !busy,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = if (st.fxScalpingEnabled) c.mt5Green else c.mt5Red,
                            contentColor = Color.White,
                        ),
                        modifier = Modifier.weight(1f),
                    ) {
                        Text(
                            text = if (st.fxScalpingEnabled) "FX Tech: ON" else "FX Tech: OFF",
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                    Button(
                        onClick = { onToggle(on, !st.enableInvalidationCut, null, null, null, null) },
                        enabled = !busy,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = if (st.enableInvalidationCut) c.mt5Green else c.mt5Red,
                            contentColor = Color.White,
                        ),
                        modifier = Modifier.weight(1f),
                    ) {
                        Text(
                            text = if (st.enableInvalidationCut) "M5 Cut: ON" else "M5 Cut: OFF",
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                }
            }
            HorizontalDivider(color = c.border, thickness = 1.dp)
        }

        item {
            val realOn = st.scalpRealEnabled
            val realEarly = st.scalpRealEarlyTrail
            val realPaused = st.scalpRealPauseRemainingSec > 0
            val stakeTxt = "${"%.2f".format(st.scalpRealStakeUsd)}"
            val symsTxt = st.scalpRealSymbols.joinToString(", ")
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(c.surface)
                    .padding(horizontal = 16.dp, vertical = 10.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = "Real-Money Scalp Pilot ($$stakeTxt)",
                            color = c.textPrimary,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        Text(
                            text = "$symsTxt · Max 2 open (1/sym) · No daily cap · Streak ${st.scalpRealLossStreak}/2",
                            color = c.textMuted,
                            fontSize = 11.sp,
                        )
                        Text(
                            text = if (realEarly) {
                                "Early Trail ACTIVE: locks +0.10R at +0.50R · +0.40R at +0.85R"
                            } else {
                                "Early Trail OFF: late-stage lock only (+0.90R at +1.35R)"
                            },
                            color = if (realEarly) c.mt5Green else c.textMuted,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.SemiBold,
                        )
                    }
                    Mt5TagPill(
                        text = when {
                            !realOn -> "OFF"
                            realPaused -> "PAUSED (2L)"
                            else -> "LIVE REAL"
                        },
                        color = when {
                            !realOn -> c.textMuted
                            realPaused -> c.mt5Red
                            else -> c.mt5Green
                        },
                    )
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Button(
                        onClick = { onToggle(if (!realOn) true else on, null, null, !realOn, null, null) },
                        enabled = !busy,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = if (realOn) c.mt5Green else c.mt5Red,
                            contentColor = Color.White,
                        ),
                        modifier = Modifier.weight(1f),
                    ) {
                        Text(
                            text = if (realOn) "Real Pilot: LIVE" else "Real Pilot: OFF ($$stakeTxt)",
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                    Button(
                        onClick = { onToggle(on, null, null, null, !realEarly, null) },
                        enabled = !busy,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = if (realEarly) c.mt5Green else c.mt5Red,
                            contentColor = Color.White,
                        ),
                    ) {
                        Text(
                            text = if (realEarly) "Early Trail: ON" else "Early Trail: OFF",
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                }
            }
            HorizontalDivider(color = c.border, thickness = 1.dp)
        }

        item {
            val subTabs = listOf(
                "Overview",
                "Markets (${st.strengthBoard.size.coerceAtLeast(9)})",
                "Learner",
                "FX News",
            )
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(c.surface),
            ) {
                subTabs.forEachIndexed { idx, label ->
                    val active = scalpSubTab == idx
                    Column(
                        modifier = Modifier
                            .weight(1f)
                            .clickable { scalpSubTab = idx },
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        Text(
                            text = label,
                            color = if (active) c.mt5Blue else c.textMuted,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            modifier = Modifier.padding(vertical = 10.dp),
                        )
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(2.dp)
                                .background(if (active) c.mt5Blue else Color.Transparent),
                        )
                    }
                }
            }
            HorizontalDivider(color = c.border, thickness = 1.dp)
        }

        if (scalpSubTab == 0) item {
            Mt5SectionBar(
                title = "Side-by-Side Demo Scorecards",
                trailing = { Mt5TagPill(text = "ISOLATED", color = c.mt5Blue) },
            )
            val s = st.scalpScorecard
            val d = st.dayScorecard
            Column(modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                val sSign = if (s.netPnlUsd >= 0.0) "+" else "-"
                val dSign = if (d.netPnlUsd >= 0.0) "+" else "-"
                Mt5KvLine(
                    label = "Scalp Lab (Demo)",
                    value = "$sSign$${"%.2f".format(abs(s.netPnlUsd))} · ${s.totalTrades}T · ${"%.1f".format(s.winRatePct)}% WR · PF ${"%.2f".format(s.profitFactor)}",
                    valueColor = if (s.netPnlUsd >= 0.0) c.mt5Green else c.mt5Red,
                )
                Mt5KvLine(
                    label = "Day Trading",
                    value = "$dSign$${"%.2f".format(abs(d.netPnlUsd))} · ${d.totalTrades}T · ${"%.1f".format(d.winRatePct)}% WR · PF ${"%.2f".format(d.profitFactor)}",
                    valueColor = if (d.netPnlUsd >= 0.0) c.mt5Green else c.mt5Red,
                )
                Mt5KvLine(
                    label = "Open Scalps / Cap",
                    value = if (st.maxTotalOpen > 0) {
                        "${st.openScalpCount} / ${st.maxTotalOpen} (Max ${st.maxOpenPerSymbol}/sym)"
                    } else {
                        "${st.openScalpCount} open (No total cap · Max ${st.maxOpenPerSymbol}/sym)"
                    },
                )
                val dailySign = if (st.dailyRealizedPnlUsd >= 0.0) "+" else "-"
                Mt5KvLine(
                    label = "Scalp Daily P&L",
                    value = "$dailySign$${"%.2f".format(abs(st.dailyRealizedPnlUsd))} ${if (st.dailyLocked) "(LOCKED)" else "(Active)"}",
                    valueColor = if (st.dailyRealizedPnlUsd >= 0.0) c.mt5Green else c.mt5Red,
                )
                Mt5KvLine(
                    label = "Loss Streak Guard",
                    value = if (st.globalPauseRemainingSec > 0) "PAUSED (${(st.globalPauseRemainingSec + 59) / 60}m left)" else "${st.globalLossStreak} / 3",
                )
            }
            HorizontalDivider(color = c.border, thickness = 1.dp)
        }

        // Isolated Scalp Leaderboard (shown on Overview for active-trade symbols, and full list on Markets)
        val lbRows = if (scalpSubTab == 0) {
            st.scalpLeaderboard.filter { it.total > 0 }
        } else {
            st.scalpLeaderboard
        }
        if ((scalpSubTab == 0 || scalpSubTab == 1) && lbRows.isNotEmpty()) {
            item {
                Mt5SectionBar(
                    title = if (scalpSubTab == 0) "Top Scalp Performers" else "Scalp Leaderboard (Isolated)",
                    trailing = { Mt5TagPill(text = "SCALP ONLY", color = c.mt5Green) },
                )
            }
            items(lbRows, key = { "lb_${it.symbol}" }) { row ->
                val netSign = if (row.netPnlUsd >= 0.0) "+" else "-"
                val tierCol = when (row.tier) {
                    "SCALP_A_LIST", "SCALP_STAR" -> c.mt5Green
                    "AUTO_PAUSED", "SCALP_COOLDOWN" -> c.mt5Red
                    else -> c.textMuted
                }
                val tierLbl = when (row.tier) {
                    "SCALP_A_LIST" -> "SCALP A-LIST"
                    "SCALP_STAR" -> "SCALP STAR"
                    "AUTO_PAUSED" -> "PAUSED"
                    "SCALP_COOLDOWN" -> "COOLDOWN"
                    else -> if (row.total > 0) "PROVING" else "WAIT"
                }
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 9.dp),
                    verticalArrangement = Arrangement.spacedBy(2.dp),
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
                                text = row.name,
                                color = c.textPrimary,
                                fontSize = 12.5.sp,
                                fontWeight = FontWeight.Bold,
                            )
                            Mt5TagPill(text = tierLbl, color = tierCol)
                        }
                        Text(
                            text = "$netSign$${"%.2f".format(abs(row.netPnlUsd))} · ${row.wins}W/${row.losses}L",
                            color = if (row.netPnlUsd >= 0.0) c.mt5Green else c.mt5Red,
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold,
                            fontFamily = FontFamily.Monospace,
                        )
                    }
                    Text(text = row.tierReason, color = c.textMuted, fontSize = 11.sp)
                }
                HorizontalDivider(color = c.border, thickness = 0.8.dp)
            }
        }

        if (scalpSubTab == 1) {
            item {
                Mt5SectionBar(
                    title = "Instrument Strength Board (${st.strengthBoard.size.coerceAtLeast(9)} Markets)",
                    trailing = { Mt5TagPill(text = "4H + 1H + IND", color = c.mt5Green) },
                )
            }

            if (st.strengthBoard.isEmpty()) {
                item {
                    Text(
                        text = "Warming up instrument strength metrics...",
                        color = c.textMuted,
                        fontSize = 12.sp,
                        modifier = Modifier.padding(16.dp),
                    )
                }
            } else {
                items(st.strengthBoard, key = { "str_${it.symbol}" }) { row ->
                    val fullyReady = row.scalpReady && row.htfGateOk
                    val statusLbl = when {
                        fullyReady -> "SCALP READY"
                        row.scalpReady -> "WAIT 4H/IND"
                        else -> row.regime
                    }
                    val statusCol = if (fullyReady) c.mt5Green else c.textMuted
                    val h4Up = row.h4Bias.uppercase()
                    val h4Lbl = when (h4Up) {
                        "LONG" -> "4H UP"
                        "SHORT" -> "4H DOWN"
                        else -> "4H FLAT"
                    }
                    val h4Col = when (h4Up) {
                        "LONG" -> c.mt5Green
                        "SHORT" -> c.mt5Red
                        else -> c.textMuted
                    }
                    val indSuffix = if (row.indicatorVerdict.isNotBlank()) " · Ind: ${row.indicatorVerdict}" else ""
                    val gateSuffix = if (row.scalpReady && !row.htfGateOk && !row.htfGateReason.isNullOrBlank()) {
                        " · Blocked: ${row.htfGateReason}"
                    } else {
                        ""
                    }
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 16.dp, vertical = 10.dp),
                        verticalArrangement = Arrangement.spacedBy(3.dp),
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Row(
                                horizontalArrangement = Arrangement.spacedBy(5.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text(
                                    text = row.name,
                                    color = c.textPrimary,
                                    fontSize = 13.sp,
                                    fontWeight = FontWeight.Bold,
                                )
                                Mt5TagPill(text = statusLbl, color = statusCol)
                                Mt5TagPill(text = h4Lbl, color = h4Col)
                            }
                            Text(
                                text = "${row.score}/100 · ${row.direction}",
                                color = if (fullyReady) c.mt5Green else c.textPrimary,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.Bold,
                                fontFamily = FontFamily.Monospace,
                            )
                        }
                        Text(
                            text = "${row.reason}$indSuffix$gateSuffix",
                            color = c.textMuted,
                            fontSize = 11.5.sp,
                        )
                    }
                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                }
            }
        }

        // Isolated Scalp Self-Learner (shown on Overview for mature 10+ rules, and full list in Learner tab)
        val sortedLearned = st.scalpLearnedRules.sortedWith(
            compareByDescending<com.tradeanalyzer.app.data.ScalpLearnedRule> { it.ready }
                .thenByDescending { it.sampleSize }
        )
        val readyLearned = sortedLearned.filter { it.ready }
        if (scalpSubTab == 0) {
            item {
                Mt5SectionBar(
                    title = "Learned Scalp Rules (${readyLearned.size} Active)",
                    trailing = { Mt5TagPill(text = "AUTO-LEARNED", color = c.mt5Blue) },
                )
            }
            if (readyLearned.isEmpty()) {
                item {
                    Text(
                        text = "Collecting Demo scalps — rules activate per market once it reaches ${st.scalpLearningMinTrades}+ closed trades.",
                        color = c.textMuted,
                        fontSize = 11.5.sp,
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 10.dp),
                    )
                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                }
            } else {
                items(readyLearned, key = { "ov_lrn_${it.symbol}" }) { rule ->
                    val netSign = if (rule.netPnlUsd >= 0.0) "+" else "-"
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 16.dp, vertical = 9.dp),
                        verticalArrangement = Arrangement.spacedBy(3.dp),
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
                                    text = PlainEnglish.marketName(rule.symbol),
                                    color = c.textPrimary,
                                    fontSize = 12.5.sp,
                                    fontWeight = FontWeight.Bold,
                                )
                                Mt5TagPill(
                                    text = if (rule.autoPaused) "AUTO-PAUSED" else "LEARNED (${rule.sampleSize})",
                                    color = if (rule.autoPaused) c.mt5Red else c.mt5Green,
                                )
                            }
                            Text(
                                text = "ADX ≥ ${rule.minAdxStrong.toInt()} · +${"%.2f".format(rule.ratchetArmR)}R→+${"%.2f".format(rule.ratchetLockR)}R",
                                color = c.textPrimary,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold,
                                fontFamily = FontFamily.Monospace,
                            )
                        }
                        Text(
                            text = "WR ${"%.1f".format(rule.winRatePct)}% · PF ${"%.2f".format(rule.profitFactor)} · $netSign$${"%.2f".format(abs(rule.netPnlUsd))} · Score ≥ ${rule.minScalpScore}",
                            color = if (rule.netPnlUsd >= 0.0) c.mt5Green else c.mt5Red,
                            fontSize = 11.sp,
                            fontFamily = FontFamily.Monospace,
                        )
                        if (rule.reasons.isNotEmpty()) {
                            Text(
                                text = rule.reasons.joinToString(" · "),
                                color = c.textMuted,
                                fontSize = 11.sp,
                            )
                        }
                    }
                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                }
            }
        }

        // Isolated Scalp Self-Learner (10+ Trade Sample)
        if (scalpSubTab == 2) {
            item {
                Mt5SectionBar(
                    title = "Isolated Scalp Self-Learner (${st.scalpLearningMinTrades}+ Trades)",
                    trailing = { Mt5TagPill(text = "AUTO-TUNING", color = c.mt5Blue) },
                )
            }

            if (sortedLearned.isEmpty()) {
                item {
                    Text(
                        text = "Collecting Demo scalp sample — auto-pause, ADX/Score gate tuning & MFE ratchet tuning activate per market at ${st.scalpLearningMinTrades}+ closed scalps.",
                        color = c.textMuted,
                        fontSize = 11.5.sp,
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 10.dp),
                    )
                    HorizontalDivider(color = c.border, thickness = 1.dp)
                }
            } else {
                items(sortedLearned, key = { "lrn_${it.symbol}" }) { rule ->
                    val netSign = if (rule.netPnlUsd >= 0.0) "+" else "-"
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 16.dp, vertical = 9.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp),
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
                                    text = PlainEnglish.marketName(rule.symbol),
                                    color = c.textPrimary,
                                    fontSize = 12.5.sp,
                                    fontWeight = FontWeight.Bold,
                                )
                                val pillTxt = when {
                                    rule.autoPaused -> "AUTO-PAUSED"
                                    rule.ready -> "LEARNED (${rule.sampleSize})"
                                    else -> "${rule.sampleSize}/${rule.minRequired}"
                                }
                                val pillCol = when {
                                    rule.autoPaused -> c.mt5Red
                                    rule.ready -> c.mt5Green
                                    else -> c.textMuted
                                }
                                Mt5TagPill(text = pillTxt, color = pillCol)
                            }
                            Text(
                                text = "ADX ≥ ${rule.minAdxStrong.toInt()} · +${"%.2f".format(rule.ratchetArmR)}R→+${"%.2f".format(rule.ratchetLockR)}R",
                                color = c.textPrimary,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold,
                                fontFamily = FontFamily.Monospace,
                            )
                        }
                        if (rule.sampleSize > 0) {
                            Text(
                                text = "WR ${"%.1f".format(rule.winRatePct)}% · PF ${"%.2f".format(rule.profitFactor)} · $netSign$${"%.2f".format(abs(rule.netPnlUsd))} · Score ≥ ${rule.minScalpScore}",
                                color = if (rule.netPnlUsd >= 0.0) c.mt5Green else c.mt5Red,
                                fontSize = 11.sp,
                                fontFamily = FontFamily.Monospace,
                            )
                        }
                        if (rule.reasons.isNotEmpty()) {
                            Text(
                                text = rule.reasons.joinToString(" · "),
                                color = c.textMuted,
                                fontSize = 11.sp,
                            )
                        }
                        if (rule.autoPaused) {
                            OutlinedButton(
                                onClick = { onUnpauseSymbol(rule.symbol) },
                                enabled = !busy,
                            ) {
                                Text(text = "Unpause ${PlainEnglish.marketName(rule.symbol)}", fontSize = 11.5.sp)
                            }
                        }
                    }
                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                }
            }
        }

        // Fundamental FX Post-News Scalp (NFP / CPI / FOMC)
        if (scalpSubTab == 3) {
            item {
                val newsOn = st.newsScalpingEnabled
                Mt5SectionBar(
                    title = "Fundamental FX Post-News Scalp",
                    trailing = {
                        Mt5TagPill(
                            text = if (newsOn) "ON (DEMO)" else "OFF",
                            color = if (newsOn) c.mt5Green else c.textMuted,
                        )
                    },
                )
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(c.surface)
                        .padding(horizontal = 16.dp, vertical = 10.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = "Trades Gold, EUR/USD, GBP/USD & USD/JPY strictly at +10m..+90m after NFP/CPI/FOMC surprises.",
                        color = c.textMuted,
                        fontSize = 11.5.sp,
                    )
                    Button(
                        onClick = { onToggle(on, null, !newsOn, null, null, null) },
                        enabled = !busy,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = if (newsOn) c.mt5Green else c.mt5Red,
                            contentColor = Color.White,
                        ),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            text = if (newsOn) "FX News Scalp: ON" else "FX News Scalp: OFF",
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                }
                HorizontalDivider(color = c.border, thickness = 1.dp)
            }

            if (st.upcomingNews.isEmpty()) {
                item {
                    Text(
                        text = "No economic events in the current window.",
                        color = c.textMuted,
                        fontSize = 12.sp,
                    modifier = Modifier.padding(16.dp),
                )
            }
        } else {
            items(st.upcomingNews) { ev ->
                val impUp = ev.impact.uppercase()
                val impColor = when (impUp) {
                    "HIGH" -> c.mt5Red
                    "MEDIUM" -> c.amber
                    else -> c.textMuted
                }
                val el = ev.elapsedMin.toInt()
                val timingTxt = when {
                    ev.postNewsWindow -> "POST-NEWS (+${el}m)"
                    el > 0 -> "+${el}m ago"
                    abs(el) >= 120 && ev.epoch > 0L -> PlainEnglish.formatWatDateTime(ev.epoch)
                    else -> "In ${abs(el)}m"
                }
                val metaTxt = buildString {
                    if (ev.forecast.isNotBlank()) append("Fcst ${ev.forecast}")
                    if (ev.actual.isNotBlank()) {
                        if (isNotEmpty()) append(" · ")
                        append("Act ${ev.actual}")
                    }
                    if (ev.previous.isNotBlank()) {
                        if (isNotEmpty()) append(" · ")
                        append("Prev ${ev.previous}")
                    }
                    if (isEmpty()) append("Scheduled economic release")
                }
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 9.dp),
                    verticalArrangement = Arrangement.spacedBy(3.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Row(
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.weight(1f),
                        ) {
                            Text(
                                text = "${ev.currency} · ${ev.title}",
                                color = c.textPrimary,
                                fontSize = 12.5.sp,
                                fontWeight = FontWeight.Bold,
                            )
                            Mt5TagPill(text = impUp, color = impColor)
                        }
                        Text(
                            text = timingTxt,
                            color = if (ev.postNewsWindow) c.mt5Green else c.textMuted,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Bold,
                            fontFamily = FontFamily.Monospace,
                        )
                    }
                    Text(text = metaTxt, color = c.textMuted, fontSize = 11.sp)
                }
                HorizontalDivider(color = c.border, thickness = 0.8.dp)
            }
        }
        }
    }
}

@Composable
private fun Mt5KvLine(
    label: String,
    value: String,
    valueColor: Color? = null,
) {
    val c = LocalBrandColors.current
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(text = label, color = c.textMuted, fontSize = 12.sp)
        Text(
            text = value,
            color = valueColor ?: c.textPrimary,
            fontSize = 12.sp,
            fontWeight = FontWeight.SemiBold,
            fontFamily = FontFamily.Monospace,
        )
    }
}

@Composable
private fun JournalScreen(
    entries: List<JournalEntry>,
    onRefresh: () -> Unit,
) {
    val c = LocalBrandColors.current

    LaunchedEffect(Unit) {
        onRefresh()
    }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
    ) {
        item {
            Mt5SectionBar(
                title = "Live Bot Journal (${entries.size})",
                trailing = {
                    Mt5TagPill(text = "LIVE TRACE", color = c.mt5Green)
                },
            )
        }

        if (entries.isEmpty()) {
            item {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 32.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text(
                        text = "Waiting for the bot's next market check...",
                        color = c.textPrimary,
                        fontSize = 13.5.sp,
                        fontWeight = FontWeight.SemiBold,
                    )
                    Text(
                        text = "Live 5-minute scans, indicator filter checks, trend shifts, and trade triggers appear here automatically.",
                        color = c.textMuted,
                        fontSize = 12.sp,
                        textAlign = TextAlign.Center,
                    )
                }
            }
        } else {
            items(entries) { ev ->
                val stageUpper = ev.stage.uppercase()
                val stageColor = when {
                    stageUpper.contains("TRADE") -> c.mt5Green
                    stageUpper.contains("FILTER") || stageUpper.contains("SKIP") || stageUpper.contains("EXPIRED") -> c.amber
                    stageUpper.contains("OPPORTUNITY") || stageUpper.contains("LIMIT") -> c.mt5Blue
                    stageUpper.contains("TREND") -> Color(0xFFA855F7)
                    else -> c.textMuted
                }
                val symName = if (ev.symbol.isNotBlank()) PlainEnglish.marketName(ev.symbol) else "System"

                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 10.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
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
                                text = symName,
                                color = c.textPrimary,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.Bold,
                            )
                            Mt5TagPill(text = ev.stage, color = stageColor)
                        }
                        Text(
                            text = ev.time,
                            color = c.textMuted,
                            fontSize = 10.5.sp,
                            fontFamily = FontFamily.Monospace,
                        )
                    }
                    Text(
                        text = ev.message,
                        color = c.textPrimary,
                        fontSize = 12.5.sp,
                        lineHeight = 18.sp,
                    )
                }
                HorizontalDivider(color = c.border, thickness = 0.8.dp)
            }
        }
    }
}
