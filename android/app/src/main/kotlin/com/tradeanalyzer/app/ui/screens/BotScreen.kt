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
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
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
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors

private enum class BotSubTab(val label: String) {
    LEARNING("LEARNING"),
    SIMULATOR("SIMULATOR"),
    JOURNAL("JOURNAL"),
}

@Composable
fun BotScreen(
    state: AppUiState,
    onOpenDrawer: () -> Unit,
    onLoadLearning: () -> Unit,
    onLoadJournal: () -> Unit,
    onRunCycle: () -> Unit,
    onRunSimulation: (symbol: String, strategy: String, entryMode: String, tp2R: Double, useTrend: Boolean) -> Unit,
) {
    val c = LocalBrandColors.current
    var subTab by rememberSaveable { mutableStateOf(BotSubTab.LEARNING) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
    ) {
        Mt5TopBar(
            title = when (subTab) {
                BotSubTab.LEARNING -> "Bot · Learning & DNA"
                BotSubTab.SIMULATOR -> "Bot · Strategy Simulator"
                BotSubTab.JOURNAL -> "Bot · Live Journal"
            },
            onOpenDrawer = onOpenDrawer,
            actions = {
                if (subTab == BotSubTab.LEARNING || subTab == BotSubTab.JOURNAL) {
                    IconButton(
                        onClick = {
                            if (subTab == BotSubTab.LEARNING) onLoadLearning() else onLoadJournal()
                        },
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.Refresh,
                            contentDescription = "Refresh",
                            tint = c.textPrimary,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                }
            },
        )

        // MT5 Flat Underline 3-Tab Sub-Navigation (matches Web: Learning | Simulator | Journal)
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(c.surface),
        ) {
            BotSubTab.entries.forEach { tab ->
                val active = subTab == tab
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .clickable { subTab = tab },
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Text(
                        text = tab.label,
                        color = if (active) c.mt5Blue else c.textMuted,
                        fontSize = 11.5.sp,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 0.5.sp,
                        maxLines = 1,
                        modifier = Modifier.padding(vertical = 11.dp),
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

        Box(modifier = Modifier.weight(1f).fillMaxWidth()) {
            when (subTab) {
                BotSubTab.LEARNING -> LearningScreen(
                    state = state,
                    onLoadLearning = onLoadLearning,
                    onRunCycle = onRunCycle,
                )
                BotSubTab.SIMULATOR -> SimulatorScreen(
                    state = state,
                    onRunSimulation = onRunSimulation,
                )
                BotSubTab.JOURNAL -> JournalScreen(
                    entries = state.journal,
                    onRefresh = onLoadJournal,
                )
            }
        }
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
