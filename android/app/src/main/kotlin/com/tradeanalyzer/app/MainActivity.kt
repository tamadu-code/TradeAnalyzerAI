package com.tradeanalyzer.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material.icons.rounded.Science
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.tradeanalyzer.app.ui.AppViewModel
import com.tradeanalyzer.app.ui.screens.AuthScreen
import com.tradeanalyzer.app.ui.screens.HomeScreen
import com.tradeanalyzer.app.ui.screens.LearningScreen
import com.tradeanalyzer.app.ui.screens.SafetyScreen
import com.tradeanalyzer.app.ui.screens.SimulatorScreen
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import com.tradeanalyzer.app.ui.theme.TradeAnalyzerTheme

private enum class AppTab(val label: String, val icon: ImageVector) {
    HOME("Home", Icons.Rounded.Home),
    LEARNING("Learning", Icons.Rounded.Psychology),
    SIMULATOR("Simulator", Icons.Rounded.Science),
    SAFETY("Safety", Icons.Rounded.Shield),
}

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            val vm: AppViewModel = viewModel()
            TradeAnalyzerAppRoot(vm)
        }
    }
}

@Composable
private fun TradeAnalyzerAppRoot(vm: AppViewModel) {
    val state by vm.ui.collectAsStateWithLifecycle()
    var currentTab by rememberSaveable { mutableStateOf(AppTab.HOME) }
    val snackbarHostState = remember { SnackbarHostState() }

    LaunchedEffect(state.bannerMessage) {
        val msg = state.bannerMessage
        if (!msg.isNullOrBlank()) {
            snackbarHostState.showSnackbar(msg)
            vm.clearBanner()
        }
    }

    TradeAnalyzerTheme(themeMode = state.themeMode) {
        val c = LocalBrandColors.current
        if (!state.authenticated) {
            AuthScreen(
                state = state,
                onSetTheme = vm::setThemeMode,
                onSetupOwner = vm::setupOwner,
                onLogin = vm::login,
                onRegisterFriend = vm::registerFriend,
                onRetryConnect = vm::bootstrap,
            )
        } else {
            Scaffold(
                containerColor = c.bg,
                snackbarHost = { SnackbarHost(snackbarHostState) },
                bottomBar = {
                    NavigationBar(
                        containerColor = c.surface,
                        tonalElevation = 0.dp,
                    ) {
                        AppTab.entries.forEach { tab ->
                            val selected = currentTab == tab
                            NavigationBarItem(
                                selected = selected,
                                onClick = { currentTab = tab },
                                icon = {
                                    Icon(
                                        imageVector = tab.icon,
                                        contentDescription = tab.label,
                                    )
                                },
                                label = {
                                    Text(
                                        text = tab.label,
                                        fontSize = 11.sp,
                                        fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                                    )
                                },
                                colors = NavigationBarItemDefaults.colors(
                                    selectedIconColor = if (c.isDark) Color(0xFF04130C) else Color.White,
                                    selectedTextColor = c.emerald,
                                    indicatorColor = c.emerald,
                                    unselectedIconColor = c.textMuted,
                                    unselectedTextColor = c.textMuted,
                                ),
                            )
                        }
                    }
                },
            ) { innerPadding ->
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .background(c.bg)
                        .statusBarsPadding()
                        .padding(bottom = innerPadding.calculateBottomPadding()),
                ) {
                    when (currentTab) {
                        AppTab.HOME -> HomeScreen(
                            state = state,
                            onCycleTheme = vm::cycleThemeMode,
                            onRefresh = { vm.refreshDashboard(forceRefresh = true) },
                            onSelectSymbol = vm::selectSymbol,
                            onToggleOwnerMode = vm::toggleOwnerMode,
                            onTogglePauseOrStop = vm::togglePauseOrStop,
                            onCloseTrade = vm::closeTrade,
                            onOpenSafety = { currentTab = AppTab.SAFETY },
                        )
                        AppTab.LEARNING -> LearningScreen(
                            state = state,
                            onLoadLearning = vm::loadLearning,
                            onRunCycle = vm::runLearningCycle,
                        )
                        AppTab.SIMULATOR -> SimulatorScreen(
                            state = state,
                            onRunSimulation = vm::runLiveSimulation,
                        )
                        AppTab.SAFETY -> SafetyScreen(
                            state = state,
                            onSetTheme = vm::setThemeMode,
                            onSaveSettings = vm::saveMySettings,
                            onConnectBroker = vm::connectBroker,
                            onGenerateInvite = vm::generateInvite,
                            onToggleMember = vm::toggleMember,
                            onLogout = vm::logout,
                        )
                    }
                }
            }
        }
    }
}
