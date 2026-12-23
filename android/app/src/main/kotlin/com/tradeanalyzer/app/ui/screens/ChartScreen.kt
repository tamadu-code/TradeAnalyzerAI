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
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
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

private val CHART_TFS = listOf("M1", "M5", "M15", "H1", "H4", "D1")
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
    val spec = mt5SymbolSpec(state.selectedSymbol)
    val scanner = state.scanners[state.selectedSymbol]
    val themeStr = if (c.isDark) "dark" else "light"
    var reloadNonce by remember { mutableIntStateOf(0) }
    val isPreview = LocalInspectionMode.current

    val strategyLabel = when (scanner?.strategy) {
        "mt5_trendline" -> "MT5 Trendlines"
        "mt5_mean_reversion" -> "MT5 BB+RSI"
        "mt5_squeeze_macd" -> "MT5 Squeeze+MACD"
        "mt5_supertrend" -> "SuperTrend"
        "h4_breakout_retest" -> "H4 Breakout & Retest"
        "forex_trend_pullback" -> "MT5 Trend Pullback"
        "forex_asian_breakout" -> "Asian Breakout"
        else -> "L.S.F. Smart Money"
    }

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
                Mt5TagPill(text = "LIVE WS", color = c.mt5Green)
                IconButton(
                    onClick = {
                        reloadNonce += 1
                        onRefresh()
                    },
                ) {
                    Icon(
                        imageVector = Icons.Rounded.Refresh,
                        contentDescription = "Refresh Chart",
                        tint = c.textPrimary,
                        modifier = Modifier.size(20.dp),
                    )
                }
            },
        )

        // 2. Symbol & Timeframe Compact Toolbar (Classic MT5)
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(c.surface)
                .padding(horizontal = 10.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Row(
                modifier = Modifier
                    .weight(1f)
                    .horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(5.dp),
            ) {
                MT5_SYMBOLS.forEach { item ->
                    val active = item.symbol == state.selectedSymbol
                    Surface(
                        color = if (active) c.mt5Blue else c.bg,
                        shape = RoundedCornerShape(4.dp),
                        modifier = Modifier
                            .border(
                                1.dp,
                                if (active) c.mt5Blue else c.border,
                                RoundedCornerShape(4.dp),
                            )
                            .clickable { onSelectSymbol(item.symbol) },
                    ) {
                        Text(
                            text = item.code,
                            color = if (active) Color.White else c.textPrimary,
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.Bold,
                            modifier = Modifier.padding(horizontal = 9.dp, vertical = 5.dp),
                        )
                    }
                }
            }

            Spacer(Modifier.width(8.dp))

            Row(
                modifier = Modifier
                    .background(c.bg, RoundedCornerShape(4.dp))
                    .border(1.dp, c.border, RoundedCornerShape(4.dp))
                    .padding(2.dp)
                    .horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(2.dp),
            ) {
                CHART_TFS.forEach { tf ->
                    val active = tf == state.selectedTimeframe
                    Box(
                        modifier = Modifier
                            .background(
                                if (active) c.mt5Blue else Color.Transparent,
                                RoundedCornerShape(3.dp),
                            )
                            .clickable { onSelectTimeframe(tf) }
                            .padding(horizontal = 6.dp, vertical = 4.dp),
                    ) {
                        Text(
                            text = tf,
                            color = if (active) Color.White else c.textMuted,
                            fontSize = 10.5.sp,
                            fontWeight = FontWeight.Bold,
                            fontFamily = FontFamily.Monospace,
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
            } else {
                val bgArgb = c.bg.toArgb()
                val sym = state.selectedSymbol
                val tf = state.selectedTimeframe
                val paramKey = "$sym|$tf|$themeStr"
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
                                            view.loadUrl("$CHART_EMBED_BASE?symbol=$sym&tf=$tf&theme=$themeStr")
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
                            loadUrl("$CHART_EMBED_BASE?symbol=$sym&tf=$tf&theme=$themeStr")
                        }
                    },
                    update = { wv ->
                        wv.setBackgroundColor(if (c.isDark) AndroidColor.parseColor("#0B0E11") else AndroidColor.WHITE)
                        val prev = wv.tag as? Pair<*, *>
                        val lastNonce = (prev?.first as? Int) ?: 0
                        val lastKey = (prev?.second as? String) ?: ""
                        if (lastNonce != reloadNonce && reloadNonce > 0) {
                            wv.tag = Pair(reloadNonce, paramKey)
                            wv.loadUrl("$CHART_EMBED_BASE?symbol=$sym&tf=$tf&theme=$themeStr")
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
                    text = "$strategyLabel · Trend: ${PlainEnglish.trendLabel(scanner?.bias ?: "NEUTRAL")}",
                    color = c.textPrimary,
                    fontSize = 12.5.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Text(
                    text = if (state.openTrades.isNotEmpty()) {
                        "${state.openTrades.size} open position(s) · TP1 Profit-Lock ON"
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
