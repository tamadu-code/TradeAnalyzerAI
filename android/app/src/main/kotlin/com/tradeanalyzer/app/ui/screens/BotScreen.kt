package com.tradeanalyzer.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors

private enum class BotSubTab(val label: String) {
    LEARNING("LEARNING & DNA"),
    SIMULATOR("SIMULATOR"),
}

@Composable
fun BotScreen(
    state: AppUiState,
    onOpenDrawer: () -> Unit,
    onLoadLearning: () -> Unit,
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
            title = "Bot · Self-Learning & DNA",
            onOpenDrawer = onOpenDrawer,
            actions = {
                if (subTab == BotSubTab.LEARNING) {
                    IconButton(onClick = onLoadLearning) {
                        Icon(
                            imageVector = Icons.Rounded.Refresh,
                            contentDescription = "Refresh Learning & DNA",
                            tint = c.textPrimary,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                }
            },
        )

        // MT5 Flat Underline Sub-Tabs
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
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 0.6.sp,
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
            }
        }
    }
}
