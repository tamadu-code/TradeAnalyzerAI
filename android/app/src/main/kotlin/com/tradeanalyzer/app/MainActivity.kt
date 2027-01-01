package com.tradeanalyzer.app

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Logout
import androidx.compose.material.icons.automirrored.rounded.TrendingUp
import androidx.compose.material.icons.rounded.CandlestickChart
import androidx.compose.material.icons.rounded.History
import androidx.compose.material.icons.rounded.PauseCircle
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material.icons.rounded.SmartToy
import androidx.compose.material.icons.rounded.SwapVert
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import android.content.res.Configuration
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.tradeanalyzer.app.ui.AppViewModel
import com.tradeanalyzer.app.ui.screens.AuthScreen
import com.tradeanalyzer.app.ui.screens.BotScreen
import com.tradeanalyzer.app.ui.screens.ChartScreen
import com.tradeanalyzer.app.ui.screens.HistoryScreen
import com.tradeanalyzer.app.ui.screens.LocalWorkspaceSwitcher
import com.tradeanalyzer.app.ui.screens.Mt5LogoBadge
import com.tradeanalyzer.app.ui.screens.Mt5TagPill
import com.tradeanalyzer.app.ui.screens.QuotesScreen
import com.tradeanalyzer.app.ui.screens.SafetyScreen
import com.tradeanalyzer.app.ui.screens.ThemeModePillGroup
import com.tradeanalyzer.app.ui.screens.TradeScreen
import com.tradeanalyzer.app.ui.screens.WorkspaceSwitcherState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import com.tradeanalyzer.app.ui.theme.ThemeMode
import com.tradeanalyzer.app.ui.theme.TradeAnalyzerTheme
import kotlinx.coroutines.launch

private enum class Mt5Tab(val label: String, val icon: ImageVector) {
    QUOTES("Quotes", Icons.Rounded.SwapVert),
    CHART("Chart", Icons.Rounded.CandlestickChart),
    TRADE("Trade", Icons.AutoMirrored.Rounded.TrendingUp),
    HISTORY("History", Icons.Rounded.History),
    BOT("AI Bot", Icons.Rounded.SmartToy),
}

class MainActivity : ComponentActivity() {
    private val vm: AppViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        handleOAuthIntent(intent)
        setContent {
            TradeAnalyzerAppRoot(vm)
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleOAuthIntent(intent)
    }

    private fun handleOAuthIntent(intent: Intent?) {
        val data = intent?.data ?: return
        if (data.scheme == "tradeanalyzer" && data.host == "oauth-done") {
            vm.onOAuthDeepLinkReturned(
                status = data.getQueryParameter("status"),
                account = data.getQueryParameter("account"),
            )
        }
    }
}

@Composable
private fun TradeAnalyzerAppRoot(vm: AppViewModel) {
    val state by vm.ui.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val navPrefs = remember(context) { context.getSharedPreferences("tta_prefs", android.content.Context.MODE_PRIVATE) }
    var currentTab by rememberSaveable {
        val savedName = navPrefs.getString("last_tab", null)
        val restored = Mt5Tab.entries.firstOrNull { it.name == savedName } ?: Mt5Tab.QUOTES
        mutableStateOf(restored)
    }
    LaunchedEffect(currentTab) {
        navPrefs.edit().putString("last_tab", currentTab.name).apply()
    }
    val tabHistory = remember { mutableStateListOf<Mt5Tab>() }
    var showSafetyScreen by rememberSaveable { mutableStateOf(false) }
    var lastBackPressMs by remember { mutableLongStateOf(0L) }
    val snackbarHostState = remember { SnackbarHostState() }
    val drawerState = rememberDrawerState(initialValue = DrawerValue.Closed)
    val scope = rememberCoroutineScope()

    fun navigateToTab(target: Mt5Tab) {
        showSafetyScreen = false
        if (target != currentTab) {
            if (tabHistory.lastOrNull() != currentTab) {
                tabHistory.add(currentTab)
                if (tabHistory.size > 15) tabHistory.removeAt(0)
            }
            currentTab = target
        }
    }

    // Native Android Back Button:
    // 1. Close drawer if open
    // 2. Return from sub-screens with back navigation (e.g. Manage Accounts & Safety)
    // 3. Step back through previous tabs
    // 4. On root screen, require double-press within 2 seconds to exit the app
    BackHandler(enabled = true) {
        if (state.authenticated) {
            when {
                drawerState.isOpen -> scope.launch { drawerState.close() }
                showSafetyScreen -> showSafetyScreen = false
                tabHistory.isNotEmpty() -> {
                    currentTab = tabHistory.removeAt(tabHistory.lastIndex)
                }
                currentTab != Mt5Tab.QUOTES -> {
                    currentTab = Mt5Tab.QUOTES
                }
                else -> {
                    val now = System.currentTimeMillis()
                    if (now - lastBackPressMs <= 2000L) {
                        (context as? Activity)?.finish()
                    } else {
                        lastBackPressMs = now
                        Toast.makeText(context, "Press back again to exit", Toast.LENGTH_SHORT).show()
                    }
                }
            }
        } else {
            val now = System.currentTimeMillis()
            if (now - lastBackPressMs <= 2000L) {
                (context as? Activity)?.finish()
            } else {
                lastBackPressMs = now
                Toast.makeText(context, "Press back again to exit", Toast.LENGTH_SHORT).show()
            }
        }
    }

    LaunchedEffect(state.bannerMessage) {
        val msg = state.bannerMessage
        if (!msg.isNullOrBlank()) {
            snackbarHostState.showSnackbar(msg)
            vm.clearBanner()
        }
    }

    TradeAnalyzerTheme(themeMode = ThemeMode.AUTO) {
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
            val user = state.user
            val isOwner = user?.isOwner == true
            val visibleTabs = if (isOwner) Mt5Tab.entries else Mt5Tab.entries.filter { it != Mt5Tab.BOT }
            if (!isOwner && currentTab == Mt5Tab.BOT) {
                currentTab = Mt5Tab.QUOTES
            }
            val isPaused = if (isOwner) state.emergencyStop else (user?.active == false)
            val isReal = state.account.accountType.equals("live", ignoreCase = true) ||
                state.account.accountType.equals("real", ignoreCase = true)

            CompositionLocalProvider(
                LocalWorkspaceSwitcher provides WorkspaceSwitcherState(
                    mode = state.workspaceMode,
                    visible = isOwner,
                    onSelect = vm::setWorkspaceMode,
                )
            ) {
            ModalNavigationDrawer(
                drawerState = drawerState,
                gesturesEnabled = (currentTab != Mt5Tab.CHART) || drawerState.isOpen,
                drawerContent = {
                    ModalDrawerSheet(
                        drawerContainerColor = c.surface,
                        drawerContentColor = c.textPrimary,
                        modifier = Modifier.width(292.dp),
                    ) {
                        Column(
                            modifier = Modifier
                                .fillMaxHeight()
                                .statusBarsPadding()
                                .navigationBarsPadding()
                                .verticalScroll(rememberScrollState()),
                        ) {
                            // Signature MT5 Drawer Account Header
                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .background(c.sectionBg)
                                    .padding(16.dp),
                                verticalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                Row(
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                                ) {
                                    Mt5LogoBadge(sizeDp = 38)
                                    Column {
                                        Text(
                                            text = user?.name ?: "Trader",
                                            color = c.textPrimary,
                                            fontSize = 15.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                        Text(
                                            text = state.account.accountId.ifBlank { user?.email ?: "" },
                                            color = c.textMuted,
                                            fontSize = 11.5.sp,
                                            fontFamily = FontFamily.Monospace,
                                        )
                                    }
                                }
                                HorizontalDivider(color = c.border, thickness = 0.8.dp)
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.SpaceBetween,
                                    verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Mt5TagPill(
                                        text = when {
                                            isReal -> "REAL"
                                            state.account.isPracticeWallet -> "PRACTICE"
                                            else -> "DEMO"
                                        },
                                        color = when {
                                            isReal -> c.mt5Blue
                                            state.account.isPracticeWallet -> c.amber
                                            else -> c.mt5Green
                                        },
                                    )
                                    Text(
                                        text = if (state.account.connected) {
                                            "$${"%,.2f".format(state.account.balance)} ${state.account.currency}"
                                        } else {
                                            "Not Connected"
                                        },
                                        color = c.textPrimary,
                                        fontSize = 14.sp,
                                        fontWeight = FontWeight.Bold,
                                        fontFamily = FontFamily.Monospace,
                                    )
                                }
                            }
                            HorizontalDivider(color = c.border, thickness = 1.dp)

                            // Terminal Navigation Items (AI Bot tab is Owner-only)
                            visibleTabs.forEach { tab ->
                                val selected = !showSafetyScreen && currentTab == tab
                                Mt5DrawerRow(
                                    icon = tab.icon,
                                    label = tab.label,
                                    selected = selected,
                                    onClick = {
                                        navigateToTab(tab)
                                        scope.launch { drawerState.close() }
                                    },
                                )
                            }

                            HorizontalDivider(color = c.border, thickness = 1.dp, modifier = Modifier.padding(vertical = 6.dp))

                            // Manage Accounts, Safety Shield & Friends
                            Mt5DrawerRow(
                                icon = Icons.Rounded.Shield,
                                label = "Account & Shield",
                                selected = showSafetyScreen,
                                onClick = {
                                    showSafetyScreen = true
                                    scope.launch { drawerState.close() }
                                },
                            )

                            Mt5DrawerRow(
                                icon = if (isPaused) Icons.Rounded.PlayArrow else Icons.Rounded.PauseCircle,
                                label = when {
                                    isOwner && isPaused -> "Resume All Trading"
                                    isOwner -> "Emergency Stop All"
                                    isPaused -> "Resume My Bot"
                                    else -> "Pause My Bot"
                                },
                                selected = false,
                                tintOverride = if (isPaused) c.mt5Green else c.mt5Red,
                                onClick = {
                                    vm.togglePauseOrStop()
                                    scope.launch { drawerState.close() }
                                },
                            )

                            Spacer(Modifier.weight(1f))
                            HorizontalDivider(color = c.border, thickness = 1.dp)
                            Mt5DrawerRow(
                                icon = Icons.AutoMirrored.Rounded.Logout,
                                label = "Sign Out",
                                selected = false,
                                tintOverride = c.mt5Red,
                                onClick = {
                                    scope.launch { drawerState.close() }
                                    vm.logout()
                                },
                            )
                        }
                    }
                },
            ) {
                val isLandscapeChart = !showSafetyScreen &&
                    currentTab == Mt5Tab.CHART &&
                    LocalConfiguration.current.orientation == Configuration.ORIENTATION_LANDSCAPE
                Scaffold(
                    containerColor = c.bg,
                    snackbarHost = { SnackbarHost(snackbarHostState) },
                    bottomBar = {
                        if (!showSafetyScreen && !isLandscapeChart) {
                            Column(modifier = Modifier.fillMaxWidth()) {
                                HorizontalDivider(color = c.border, thickness = 1.dp)
                                NavigationBar(
                                    containerColor = c.surface,
                                    tonalElevation = 0.dp,
                                ) {
                                    visibleTabs.forEach { tab ->
                                        val selected = currentTab == tab
                                        NavigationBarItem(
                                            selected = selected,
                                            onClick = { navigateToTab(tab) },
                                            icon = {
                                                Icon(
                                                    imageVector = tab.icon,
                                                    contentDescription = tab.label,
                                                    modifier = Modifier.size(22.dp),
                                                )
                                            },
                                            label = {
                                                Text(
                                                    text = tab.label,
                                                    fontSize = 10.5.sp,
                                                    fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                                                    maxLines = 1,
                                                )
                                            },
                                            colors = NavigationBarItemDefaults.colors(
                                                selectedIconColor = c.mt5Blue,
                                                selectedTextColor = c.mt5Blue,
                                                indicatorColor = Color.Transparent,
                                                unselectedIconColor = c.textMuted,
                                                unselectedTextColor = c.textMuted,
                                            ),
                                        )
                                    }
                                }
                            }
                        }
                    },
                ) { innerPadding ->
                    Column(
                        modifier = Modifier
                            .fillMaxSize()
                            .background(c.bg)
                            .statusBarsPadding()
                            .padding(bottom = innerPadding.calculateBottomPadding()),
                    ) {
                        if (state.isOffline) {
                            val syncedText = if (state.lastSyncedAtMs > 0L) {
                                val mins = ((System.currentTimeMillis() - state.lastSyncedAtMs) / 60_000L).coerceAtLeast(0L)
                                if (mins == 0L) " · Synced just now" else " · Synced ${mins}m ago"
                            } else ""
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .background(c.amber.copy(alpha = 0.16f))
                                    .clickable { vm.refreshDashboard(forceRefresh = true) }
                                    .padding(horizontal = 14.dp, vertical = 8.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.SpaceBetween,
                            ) {
                                Text(
                                    text = "No Internet — Bot is still running safely in the cloud$syncedText",
                                    color = c.amber,
                                    fontSize = 11.5.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    modifier = Modifier.weight(1f),
                                )
                                Text(
                                    text = "Retry",
                                    color = c.mt5Blue,
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.Bold,
                                    modifier = Modifier.padding(start = 8.dp),
                                )
                            }
                            HorizontalDivider(color = c.amber.copy(alpha = 0.35f), thickness = 1.dp)
                        }
                        Box(modifier = Modifier.weight(1f).fillMaxWidth()) {
                            val openDrawerAction: () -> Unit = { scope.launch { drawerState.open() } }
                            if (showSafetyScreen) {
                                SafetyScreen(
                                    state = state,
                                    onSetTheme = vm::setThemeMode,
                                    onSaveSettings = vm::saveMySettings,
                                    onSetProtectionStyle = vm::setProtectionStyle,
                                    onSwitchTradingAccountMode = vm::switchTradingAccountMode,
                                    onSetRegistrationMode = vm::setRegistrationMode,
                                    onSetMemberPlan = vm::setMemberPlan,
                                    onUpdateProOffer = vm::updateProOffer,
                                    onStartDerivOAuth = vm::startDerivOAuth,
                                    onStartTelegramLink = vm::startTelegramLink,
                                    onSendTelegramTest = vm::sendTelegramTest,
                                    onDisconnectTelegram = vm::disconnectTelegram,
                                    onTogglePauseOrStop = vm::togglePauseOrStop,
                                    onResetRiskLocks = vm::resetRiskLocks,
                                    onConnectBroker = vm::connectBroker,
                                    onGenerateInvite = vm::generateInvite,
                                    onToggleMember = vm::toggleMember,
                                    onLogout = vm::logout,
                                    onBack = { showSafetyScreen = false },
                                )
                            } else {
                                when (currentTab) {
                                    Mt5Tab.QUOTES -> QuotesScreen(
                                        state = state,
                                        onOpenDrawer = openDrawerAction,
                                        onRefresh = { vm.refreshDashboard(forceRefresh = true) },
                                        onSelectSymbolForChart = { sym ->
                                            vm.selectSymbol(sym)
                                            navigateToTab(Mt5Tab.CHART)
                                        },
                                    )
                                    Mt5Tab.CHART -> ChartScreen(
                                        state = state,
                                        onOpenDrawer = openDrawerAction,
                                        onSelectSymbol = vm::selectSymbol,
                                        onSelectTimeframe = vm::selectTimeframe,
                                        onRefresh = { vm.refreshDashboard(forceRefresh = true) },
                                        onOpenTradeTab = { navigateToTab(Mt5Tab.TRADE) },
                                    )
                                    Mt5Tab.TRADE -> TradeScreen(
                                        state = state,
                                        onOpenDrawer = openDrawerAction,
                                        onRefresh = { vm.refreshDashboard(forceRefresh = true) },
                                        onToggleOwnerMode = vm::toggleOwnerMode,
                                        onTogglePauseOrStop = vm::togglePauseOrStop,
                                        onCloseTrade = vm::closeTrade,
                                        onSignalAction = vm::actOnPendingSignal,
                                        onOpenSafety = { showSafetyScreen = true },
                                        onResetPracticeWallet = vm::resetPracticeWallet,
                                        onOpenChart = { sym ->
                                            vm.selectSymbol(sym)
                                            navigateToTab(Mt5Tab.CHART)
                                        },
                                        onSelectOwnerViewMode = vm::setOwnerViewMode,
                                    )
                                    Mt5Tab.HISTORY -> HistoryScreen(
                                        state = state,
                                        onOpenDrawer = openDrawerAction,
                                        onRefresh = { vm.refreshDashboard(forceRefresh = true) },
                                    )
                                    Mt5Tab.BOT -> BotScreen(
                                        state = state,
                                        onOpenDrawer = openDrawerAction,
                                        onLoadLearning = vm::loadLearning,
                                        onLoadScalp = vm::loadScalpStatus,
                                        onToggleScalp = vm::toggleScalpMode,
                                        onUnpauseScalpSymbol = vm::unpauseScalpSymbol,
                                        onLoadJournal = vm::loadJournal,
                                        onRunCycle = vm::runLearningCycle,
                                        onRunSimulation = vm::runLiveSimulation,
                                    )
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
private fun Mt5DrawerRow(
    icon: ImageVector,
    label: String,
    selected: Boolean,
    onClick: () -> Unit,
    tintOverride: Color? = null,
) {
    val c = LocalBrandColors.current
    val fg = tintOverride ?: if (selected) c.mt5Blue else c.textPrimary
    val bg = if (selected) c.mt5Blue.copy(alpha = 0.12f) else Color.Transparent

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(bg)
            .clickable(onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 13.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Icon(
            imageVector = icon,
            contentDescription = null,
            tint = tintOverride ?: if (selected) c.mt5Blue else c.textMuted,
            modifier = Modifier.size(20.dp),
        )
        Text(
            text = label,
            color = fg,
            fontSize = 14.sp,
            fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
        )
    }
}
