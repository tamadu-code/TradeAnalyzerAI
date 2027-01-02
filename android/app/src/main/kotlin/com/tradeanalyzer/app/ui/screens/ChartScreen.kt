package com.tradeanalyzer.app.ui.screens

import android.annotation.SuppressLint
import android.graphics.Color as AndroidColor
import android.view.View
import android.view.ViewGroup
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalInspectionMode
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import com.tradeanalyzer.app.data.PlainEnglish
import com.tradeanalyzer.app.data.ScannerInfo
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import com.tradeanalyzer.app.ui.theme.ThemeMode
import com.tradeanalyzer.app.ui.theme.TradeAnalyzerTheme

private val CHART_TFS = listOf(
    "M1" to "1 Min",
    "M5" to "5 Min",
    "M15" to "15 Min",
    "H1" to "1 Hour",
    "H4" to "4 Hour",
    "D1" to "Daily",
)
private const val CHART_EMBED_BASE = "https://trade-analyzer-ai-production.up.railway.app/chart-embed"

@SuppressLint("SetJavaScriptEnabled")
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
    val user = state.user
    val isRealAListView = if (user?.isOwner == true) {
        state.ownerViewMode.ifBlank { state.tradingAccountMode }.equals("real", ignoreCase = true)
    } else {
        user?.isPro == true && user.accountMode.equals("real", ignoreCase = true)
    }
    val openTradeSymbols = state.openTrades.map { it.symbol }.toSet()
    val scalpSt = state.scalpStatus
    val isScalpWorkspace = state.workspaceMode.equals("scalp", ignoreCase = true)
    val defaultScalpSyms = setOf(
        "1HZ100V", "1HZ75V", "1HZ50V", "1HZ25V",
        "R_100", "R_75", "R_50", "R_25", "R_10",
        "frxXAUUSD", "frxEURUSD", "frxGBPUSD", "frxUSDJPY",
    )
    val activeScalpSyms = when {
        isScalpWorkspace -> defaultScalpSyms + (scalpSt?.strengthBoard?.map { it.symbol }?.toSet() ?: emptySet())
        isRealAListView -> if (scalpSt?.scalpRealEnabled == true) scalpSt.scalpRealSymbols.toSet() else emptySet()
        else -> if (scalpSt?.enabled == true) scalpSt.strengthBoard.map { it.symbol }.toSet() else emptySet()
    }
    val visibleSymbols = MT5_SYMBOLS.filter { item ->
        if (item.symbol == state.selectedSymbol || item.symbol in openTradeSymbols || item.symbol in activeScalpSyms) {
            true
        } else {
            val sc = state.scanners[item.symbol]
            if (sc != null) {
                !sc.paused && (!isRealAListView || sc.realMoneyApproved)
            } else {
                item.symbol != "frxEURJPY" && item.symbol != "frxGBPJPY"
            }
        }
    }
    val spec = mt5SymbolSpec(state.selectedSymbol)
    val scanner = state.scanners[state.selectedSymbol]
    val themeStr = if (c.isDark) "dark" else "light"
    var reloadNonce by remember { mutableIntStateOf(0) }
    val isPreview = LocalInspectionMode.current

    fun friendlyStrat(code: String?): String = when (code) {
        "ai_engine" -> "TradeAnalyzerAI Engine"
        "mt5_trendline" -> "MT5 Trendlines"
        "mt5_mean_reversion" -> "MT5 BB+RSI"
        "mt5_squeeze_macd" -> "MT5 Squeeze+MACD"
        "mt5_supertrend" -> "SuperTrend"
        "h4_breakout_retest" -> "H4 Breakout"
        "forex_trend_pullback" -> "Trend Pullback"
        "forex_asian_breakout" -> "Asian Breakout"
        else -> "L.S.F. Smart Money"
    }
    val strategyLabel = if (!scanner?.secondaryStrategy.isNullOrBlank()) {
        "${friendlyStrat(scanner?.strategy)} + ${friendlyStrat(scanner?.secondaryStrategy)}"
    } else {
        friendlyStrat(scanner?.strategy)
    }
    val botTf = scanner?.setupTimeframe ?: if (state.selectedSymbol == "cryETHUSD") "H1" else "M15"
    val botTfLabel = scanner?.setupTimeframeLabel ?: botTf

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
                Mt5TagPill(text = "BOT $botTfLabel", color = c.mt5Blue)
                Spacer(Modifier.width(4.dp))
                Mt5TagPill(text = "LIVE WS", color = c.mt5Green)
            },
        )

        // 2. Instrument & Timeframe Dropdown Boxes (Classic MT5)
        var symMenuOpen by remember { mutableStateOf(false) }
        var tfMenuOpen by remember { mutableStateOf(false) }

        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(c.surface)
                .padding(horizontal = 10.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            // Instrument Dropdown Box
            Box(modifier = Modifier.weight(1f)) {
                Surface(
                    color = c.bg,
                    shape = RoundedCornerShape(5.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .border(1.dp, c.border, RoundedCornerShape(5.dp))
                        .clickable { symMenuOpen = true },
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 10.dp, vertical = 7.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(
                            text = "${spec.code} · ${spec.description}",
                            color = c.textPrimary,
                            fontSize = 12.5.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                        )
                        Icon(
                            imageVector = Icons.Rounded.KeyboardArrowDown,
                            contentDescription = "Choose instrument",
                            tint = c.textMuted,
                            modifier = Modifier.size(18.dp),
                        )
                    }
                }
                DropdownMenu(
                    expanded = symMenuOpen,
                    onDismissRequest = { symMenuOpen = false },
                    modifier = Modifier.background(c.surface),
                ) {
                    visibleSymbols.forEach { item ->
                        val active = item.symbol == state.selectedSymbol
                        DropdownMenuItem(
                            text = {
                                Text(
                                    text = "${item.code} · ${item.description}",
                                    color = if (active) c.mt5Blue else c.textPrimary,
                                    fontSize = 13.sp,
                                    fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                                )
                            },
                            onClick = {
                                symMenuOpen = false
                                onSelectSymbol(item.symbol)
                            },
                        )
                    }
                }
            }

            // Timeframe Dropdown Box
            Box(modifier = Modifier.width(106.dp)) {
                Surface(
                    color = c.bg,
                    shape = RoundedCornerShape(5.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .border(1.dp, c.border, RoundedCornerShape(5.dp))
                        .clickable { tfMenuOpen = true },
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 10.dp, vertical = 7.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(
                            text = state.selectedTimeframe,
                            color = c.mt5Blue,
                            fontSize = 12.5.sp,
                            fontWeight = FontWeight.Bold,
                            fontFamily = FontFamily.Monospace,
                        )
                        Icon(
                            imageVector = Icons.Rounded.KeyboardArrowDown,
                            contentDescription = "Choose timeframe",
                            tint = c.textMuted,
                            modifier = Modifier.size(18.dp),
                        )
                    }
                }
                DropdownMenu(
                    expanded = tfMenuOpen,
                    onDismissRequest = { tfMenuOpen = false },
                    modifier = Modifier.background(c.surface),
                ) {
                    CHART_TFS.forEach { (tfCode, tfLabel) ->
                        val active = tfCode == state.selectedTimeframe
                        val isBotTf = tfCode == botTf
                        DropdownMenuItem(
                            text = {
                                Text(
                                    text = if (isBotTf) "$tfCode · $tfLabel (Bot)" else "$tfCode · $tfLabel",
                                    color = if (active) c.mt5Blue else if (isBotTf) c.mt5Green else c.textPrimary,
                                    fontSize = 13.sp,
                                    fontWeight = if (active || isBotTf) FontWeight.Bold else FontWeight.Medium,
                                    fontFamily = FontFamily.Monospace,
                                )
                            },
                            onClick = {
                                tfMenuOpen = false
                                onSelectTimeframe(tfCode)
                            },
                        )
                    }
                }
            }
        }
        HorizontalDivider(color = c.border, thickness = 1.dp)

        // 3. Interactive Live TradingView Lightweight Charts WebView
        //    (Pinch-to-zoom, swipe-pan, crosshair, real-time ticking candles, EMA/BB/SuperTrend/TL/RSI/MACD)
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
                .background(c.bg),
        ) {
            if (isPreview) {
                Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    Text(
                        text = "Interactive Live Chart (${spec.code} · ${state.selectedTimeframe})",
                        color = c.textMuted,
                        fontSize = 13.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                }
            } else if (state.isOffline) {
                Column(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(28.dp),
                    verticalArrangement = Arrangement.Center,
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Text(
                        text = "No Internet Connection",
                        color = c.textPrimary,
                        fontSize = 17.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Spacer(Modifier.height(8.dp))
                    Text(
                        text = "Your bot is still running safely in the cloud. The live chart will resume automatically when your internet returns.",
                        color = c.textMuted,
                        fontSize = 13.sp,
                        lineHeight = 19.sp,
                    )
                    Spacer(Modifier.height(14.dp))
                    Surface(
                        color = c.mt5Blue,
                        shape = RoundedCornerShape(6.dp),
                        modifier = Modifier.clickable {
                            reloadNonce += 1
                            onRefresh()
                        },
                    ) {
                        Text(
                            text = "Retry Connection",
                            color = Color.White,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.Bold,
                            modifier = Modifier.padding(horizontal = 18.dp, vertical = 10.dp),
                        )
                    }
                }
            } else {
                val bgArgb = c.bg.toArgb()
                val sym = state.selectedSymbol
                val tf = state.selectedTimeframe
                val viewModeParam = if (state.user?.isOwner == true) {
                    (state.ownerViewMode.ifBlank { state.tradingAccountMode }).lowercase()
                } else {
                    ""
                }
                val viewModeQs = if (viewModeParam == "real" || viewModeParam == "demo") "&view_mode=$viewModeParam" else ""
                val paramKey = "$sym|$tf|$themeStr|$viewModeParam"
                AndroidView(
                    modifier = Modifier.fillMaxSize(),
                    factory = { ctx ->
                        WebView(ctx).apply {
                            layoutParams = ViewGroup.LayoutParams(
                                ViewGroup.LayoutParams.MATCH_PARENT,
                                ViewGroup.LayoutParams.MATCH_PARENT,
                            )
                            setBackgroundColor(bgArgb)
                            setLayerType(View.LAYER_TYPE_HARDWARE, null)
                            webChromeClient = WebChromeClient()
                            webViewClient = object : WebViewClient() {
                                override fun onPageFinished(view: WebView?, url: String?) {
                                    super.onPageFinished(view, url)
                                    view?.evaluateJavascript(
                                        "window.setChartParams && window.setChartParams('$sym','$tf','$themeStr');",
                                        null,
                                    )
                                }

                                override fun onReceivedError(
                                    view: WebView?,
                                    request: WebResourceRequest?,
                                    error: WebResourceError?,
                                ) {
                                    super.onReceivedError(view, request, error)
                                    if (request?.isForMainFrame == true) {
                                        view?.postDelayed({
                                            view.loadUrl("$CHART_EMBED_BASE?symbol=$sym&tf=$tf&theme=$themeStr$viewModeQs")
                                        }, 2500)
                                    }
                                }
                            }
                            settings.apply {
                                javaScriptEnabled = true
                                domStorageEnabled = true
                                cacheMode = WebSettings.LOAD_NO_CACHE
                                mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
                                builtInZoomControls = false
                                displayZoomControls = false
                                useWideViewPort = true
                                loadWithOverviewMode = true
                            }
                            tag = Pair(0, paramKey)
                            loadUrl("$CHART_EMBED_BASE?symbol=$sym&tf=$tf&theme=$themeStr$viewModeQs")
                        }
                    },
                    update = { wv ->
                        wv.setBackgroundColor(if (c.isDark) AndroidColor.parseColor("#0B0E11") else AndroidColor.WHITE)
                        val prev = wv.tag as? Pair<*, *>
                        val lastNonce = (prev?.first as? Int) ?: 0
                        val lastKey = (prev?.second as? String) ?: ""
                        if (lastNonce != reloadNonce && reloadNonce > 0) {
                            wv.tag = Pair(reloadNonce, paramKey)
                            wv.loadUrl("$CHART_EMBED_BASE?symbol=$sym&tf=$tf&theme=$themeStr$viewModeQs")
                            return@AndroidView
                        }
                        if (lastKey != paramKey) {
                            wv.tag = Pair(reloadNonce, paramKey)
                            wv.evaluateJavascript(
                                "window.setChartParams && window.setChartParams('$sym','$tf','$themeStr');",
                                null,
                            )
                        }
                    },
                )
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
                    text = "$strategyLabel · Bot watches $botTfLabel · ${PlainEnglish.trendLabel(scanner?.bias ?: "NEUTRAL")}",
                    color = c.textPrimary,
                    fontSize = 12.5.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Text(
                    text = if (state.openTrades.isNotEmpty()) {
                        "${state.openTrades.size} open position(s) · Trailing Stop ON"
                    } else {
                        "Pinch to zoom · Drag to scroll · Toggle indicators above"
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

@Preview(name = "MT5 Chart Dark", showBackground = true, widthDp = 390, heightDp = 780)
@Composable
private fun ChartDarkPreview() {
    TradeAnalyzerTheme(ThemeMode.DARK) {
        ChartScreen(
            state = AppUiState(
                selectedSymbol = "cryBTCUSD",
                scanners = mapOf("cryBTCUSD" to ScannerInfo("cryBTCUSD", "mt5_supertrend", true, true, "LONG", 4, 45690.0)),
            ),
            onOpenDrawer = {},
            onSelectSymbol = {},
            onSelectTimeframe = {},
            onRefresh = {},
            onOpenTradeTab = {},
        )
    }
}
