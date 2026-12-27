package com.tradeanalyzer.app.ui.screens

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.Logout
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.data.PlainEnglish
import com.tradeanalyzer.app.data.UserProfile
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import com.tradeanalyzer.app.ui.theme.ThemeMode
import com.tradeanalyzer.app.ui.theme.TradeAnalyzerTheme

private enum class SafetySubTab(val label: String) {
    RISK("SAFETY SHIELD"),
    CONNECTIONS("BROKER & ALERTS"),
    ACCOUNT("APP & FRIENDS"),
}

@Composable
fun SafetyScreen(
    state: AppUiState,
    onSetTheme: (ThemeMode) -> Unit,
    onSaveSettings: (riskPct: Double, riskMode: String, riskUsd: Double, targetRr: Double, telegramChatId: String) -> Unit,
    onSetProtectionStyle: (defaultStyle: String?, overrides: Map<String, String>?) -> Unit = { _, _ -> },
    onSwitchTradingAccountMode: (mode: String, confirmReal: Boolean) -> Unit,
    onSetRegistrationMode: (openSignup: Boolean, derivSignupUrl: String?) -> Unit = { _, _ -> },
    onSetMemberPlan: (memberId: String, plan: String, days: Int?) -> Unit = { _, _, _ -> },
    onUpdateProOffer: (priceLabel: String, paymentInfo: String, paymentUrl: String, communityUrl: String) -> Unit = { _, _, _, _ -> },
    onStartDerivOAuth: (mode: String, onLaunchUrl: (String) -> Unit) -> Unit,
    onStartTelegramLink: (onLaunchUrl: (String) -> Unit) -> Unit = {},
    onSendTelegramTest: () -> Unit = {},
    onDisconnectTelegram: () -> Unit = {},
    onTogglePauseOrStop: () -> Unit = {},
    onResetRiskLocks: () -> Unit = {},
    onConnectBroker: (pat: String, appId: String, mode: String) -> Unit,
    onGenerateInvite: ((String) -> Unit) -> Unit,
    onToggleMember: (String) -> Unit,
    onLogout: () -> Unit,
    onBack: (() -> Unit)? = null,
) {
    val c = LocalBrandColors.current
    val context = LocalContext.current
    val user = state.user
    val isOwner = user?.isOwner == true
    val isPaused = if (isOwner) state.emergencyStop else (user?.active == false)

    var subTab by rememberSaveable { mutableStateOf(SafetySubTab.RISK) }
    var riskMode by remember(user?.riskMode) { mutableStateOf(if (user?.riskMode == "fixed_usd") "fixed_usd" else "pct") }
    var riskPct by remember(user?.riskPct) { mutableDoubleStateOf(user?.riskPct ?: 1.0) }
    var riskUsdText by remember(user?.riskUsd) {
        mutableStateOf(
            if ((user?.riskUsd ?: 0.0) > 0.0) "%.2f".format(user!!.riskUsd).trimEnd('0').trimEnd('.') else "2"
        )
    }
    var targetRrText by remember(user?.targetRr) {
        val rr = (user?.targetRr ?: 2.0).coerceIn(1.5, 4.0)
        mutableStateOf("%.2f".format(rr).trimEnd('0').trimEnd('.'))
    }
    var telegramId by remember(user?.telegramChatId) { mutableStateOf(user?.telegramChatId ?: "") }
    var brokerMode by remember(user?.accountMode) { mutableStateOf(if (user?.accountMode == "real") "real" else "demo") }
    var showDerivRelink by remember { mutableStateOf(false) }
    var showProtOverrides by remember { mutableStateOf(false) }
    var showManualToken by remember { mutableStateOf(false) }
    var showManualTgId by remember { mutableStateOf(false) }
    var showConfirmRealDialog by remember { mutableStateOf(false) }
    var pat by remember { mutableStateOf("") }
    var appId by remember { mutableStateOf("") }
    var lastInviteLink by remember { mutableStateOf<String?>(null) }
    var derivPartnerUrl by remember(state.derivSignupUrl) { mutableStateOf(state.derivSignupUrl) }
    var proPriceInput by remember(state.proOffer.priceLabel) { mutableStateOf(state.proOffer.priceLabel) }
    var proInfoInput by remember(state.proOffer.paymentInfo) { mutableStateOf(state.proOffer.paymentInfo) }
    var proUrlInput by remember(state.proOffer.paymentUrl) { mutableStateOf(state.proOffer.paymentUrl) }
    var proCommUrlInput by remember(state.proOffer.communityUrl) { mutableStateOf(state.proOffer.communityUrl) }

    val liveBal = if (state.account.connected && state.account.balance > 0.0) {
        state.account.balance
    } else {
        (user?.derivBalance ?: 100.0).coerceAtLeast(100.0)
    }
    val parsedUsd = riskUsdText.toDoubleOrNull() ?: 2.0
    val parsedRr = (targetRrText.toDoubleOrNull() ?: 2.0).coerceIn(1.5, 4.0)
    val shield = PlainEnglish.computeLocalRiskShield(
        balance = liveBal,
        riskPct = riskPct,
        riskMode = riskMode,
        riskUsd = parsedUsd,
        isOwner = isOwner,
        targetRr = parsedRr,
    )
    val rrLabel = "1:${"%.2f".format(shield.targetRr).trimEnd('0').trimEnd('.')}"

    if (showConfirmRealDialog) {
        AlertDialog(
            onDismissRequest = { showConfirmRealDialog = false },
            containerColor = c.surface,
            title = { Text("Enable Real Money Trading?", color = c.textPrimary, fontWeight = FontWeight.Bold) },
            text = {
                Text(
                    "Your bot will trade on your Real Deriv account with Auto-Calculated Safety Shields, Trailing Stop, and Momentum Guard active. Make sure you tested on Practice Demo first!",
                    color = c.textMuted,
                    fontSize = 13.sp,
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        showConfirmRealDialog = false
                        onSwitchTradingAccountMode("real", true)
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = c.mt5Red, contentColor = Color.White),
                ) { Text("Yes, Switch to Real") }
            },
            dismissButton = {
                TextButton(onClick = { showConfirmRealDialog = false }) {
                    Text("Stay on Practice", color = c.mt5Blue)
                }
            },
        )
    }

    val fieldColors = OutlinedTextFieldDefaults.colors(
        focusedBorderColor = c.mt5Blue,
        unfocusedBorderColor = c.border,
        focusedTextColor = c.textPrimary,
        unfocusedTextColor = c.textPrimary,
        focusedLabelColor = c.mt5Blue,
        unfocusedLabelColor = c.textMuted,
        cursorColor = c.mt5Blue,
    )

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
    ) {
        // 1. MT5 Top Header
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .height(52.dp)
                .background(c.surface)
                .padding(horizontal = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (onBack != null) {
                IconButton(onClick = onBack) {
                    Icon(
                        imageVector = Icons.AutoMirrored.Rounded.ArrowBack,
                        contentDescription = "Back",
                        tint = c.textPrimary,
                        modifier = Modifier.size(22.dp),
                    )
                }
            } else {
                Spacer(Modifier.width(12.dp))
            }
            Column {
                Text(
                    text = "Account & Shield",
                    color = c.textPrimary,
                    fontSize = 17.sp,
                    fontWeight = FontWeight.Bold,
                )
                Text(
                    text = "${user?.name ?: "Member"} · ${user?.email ?: ""}",
                    color = c.textMuted,
                    fontSize = 11.sp,
                )
            }
        }
        HorizontalDivider(color = c.border, thickness = 1.dp)

        // 2. Clean 3-Tab MT5 Flat Underline Sub-Navigation
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(c.surface),
        ) {
            SafetySubTab.entries.forEach { tab ->
                val selected = subTab == tab
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .clickable { subTab = tab },
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Text(
                        text = if (tab == SafetySubTab.ACCOUNT && !isOwner) "PLAN & ACCOUNT" else tab.label,
                        color = if (selected) c.mt5Blue else c.textMuted,
                        fontSize = 11.sp,
                        fontWeight = if (selected) FontWeight.ExtraBold else FontWeight.SemiBold,
                        maxLines = 1,
                        modifier = Modifier.padding(vertical = 11.dp),
                    )
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(2.5.dp)
                            .background(if (selected) c.mt5Blue else Color.Transparent),
                    )
                }
            }
        }
        HorizontalDivider(color = c.border, thickness = 1.dp)

        // 3. Sub-Tab Content
        LazyColumn(modifier = Modifier.fillMaxSize()) {
            when (subTab) {
                SafetySubTab.RISK -> {
                    // Sleek Hero Account & Shield Card
                    item {
                        Surface(
                            color = c.mt5Blue.copy(alpha = 0.08f),
                            shape = RoundedCornerShape(10.dp),
                            border = BorderStroke(1.dp, c.mt5Blue.copy(alpha = 0.30f)),
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 14.dp, vertical = 10.dp),
                        ) {
                            Column(
                                modifier = Modifier.padding(14.dp),
                                verticalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.SpaceBetween,
                                    verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Column {
                                        Text(
                                            text = "ACCOUNT & SHIELD · TAMORUK TECHNOLOGIES LTD",
                                            color = c.textMuted,
                                            fontSize = 9.5.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                        Text(
                                            text = "$${"%,.2f".format(liveBal)}",
                                            color = c.textPrimary,
                                            fontSize = 21.sp,
                                            fontWeight = FontWeight.ExtraBold,
                                        )
                                    }
                                    Mt5TagPill(
                                        text = if (isPaused) "PAUSED" else "SHIELD ON",
                                        color = if (isPaused) c.mt5Red else c.mt5Green,
                                    )
                                }
                                Text(
                                    text = shield.highRiskWarning ?: "Auto-scaled protection active · Max ${shield.maxOpenTrades} open trades.",
                                    color = c.textMuted,
                                    fontSize = 11.5.sp,
                                )
                            }
                        }
                    }

                    // Auto-Calculated Safety Shield (2x2 Visual Stat Grid)
                    item {
                        Mt5SectionBar(
                            title = "Auto-Calculated Safety Shield",
                            trailing = { Mt5TagPill(text = "LOCKED ON", color = c.mt5Green) },
                        )
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 14.dp, vertical = 10.dp),
                            verticalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Surface(
                                    color = c.surface,
                                    shape = RoundedCornerShape(8.dp),
                                    border = BorderStroke(1.dp, c.border),
                                    modifier = Modifier.weight(1f),
                                ) {
                                    Column(modifier = Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                        Text("RISK / TRADE", color = c.textMuted, fontSize = 10.sp, fontWeight = FontWeight.Bold)
                                        Text(
                                            "$${"%.2f".format(shield.riskPerTradeUsd)} (${"%.1f".format(shield.effectiveRiskPct)}%)",
                                            color = c.mt5Blue,
                                            fontSize = 13.5.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                    }
                                }
                                Surface(
                                    color = c.surface,
                                    shape = RoundedCornerShape(8.dp),
                                    border = BorderStroke(1.dp, c.border),
                                    modifier = Modifier.weight(1f),
                                ) {
                                    Column(modifier = Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                        Text("PROFIT GOAL ($rrLabel)", color = c.textMuted, fontSize = 10.sp, fontWeight = FontWeight.Bold)
                                        Text(
                                            "+$${"%.2f".format(shield.defaultTargetUsd)}",
                                            color = c.mt5Green,
                                            fontSize = 13.5.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                    }
                                }
                            }
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Surface(
                                    color = c.surface,
                                    shape = RoundedCornerShape(8.dp),
                                    border = BorderStroke(1.dp, c.border),
                                    modifier = Modifier.weight(1f),
                                ) {
                                    Column(modifier = Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                        Text("AUTO DAILY CAP", color = c.textMuted, fontSize = 10.sp, fontWeight = FontWeight.Bold)
                                        Text(
                                            "-$${"%.2f".format(shield.dailyLossLockUsd)} (-${"%.1f".format(shield.dailyLossLockPct)}%)",
                                            color = c.mt5Red,
                                            fontSize = 13.5.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                    }
                                }
                                Surface(
                                    color = c.surface,
                                    shape = RoundedCornerShape(8.dp),
                                    border = BorderStroke(1.dp, c.border),
                                    modifier = Modifier.weight(1f),
                                ) {
                                    Column(modifier = Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                        Text("KILL-SWITCH", color = c.textMuted, fontSize = 10.sp, fontWeight = FontWeight.Bold)
                                        Text(
                                            "-$${"%.2f".format(shield.maxDrawdownKillUsd)} (-${"%.1f".format(shield.maxDrawdownKillPct)}%)",
                                            color = c.mt5Red,
                                            fontSize = 13.5.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                    }
                                }
                            }
                            Mt5KvRow("Max Open Trades", "${shield.maxOpenTrades} simultaneous", c.textPrimary)
                        }
                        HorizontalDivider(color = c.border, thickness = 1.dp)
                    }

                    // Personal Risk & Profit Goal Controls
                    item {
                        Mt5SectionBar(
                            title = "Personal Risk & Profit Goal",
                            trailing = if (user != null && !user.hasProAccess) {
                                { Mt5TagPill(text = "PRO", color = c.amber) }
                            } else {
                                null
                            },
                        )
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 16.dp, vertical = 12.dp),
                            verticalArrangement = Arrangement.spacedBy(12.dp),
                        ) {
                            if (user != null && !user.hasProAccess) {
                                Surface(
                                    color = c.amber.copy(alpha = 0.10f),
                                    shape = RoundedCornerShape(6.dp),
                                    border = BorderStroke(1.dp, c.amber.copy(alpha = 0.45f)),
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Column(
                                        modifier = Modifier.padding(14.dp),
                                        verticalArrangement = Arrangement.spacedBy(8.dp),
                                    ) {
                                        Text(
                                            text = "Unlock Custom Risk & Profit Goals",
                                            color = c.textPrimary,
                                            fontSize = 13.5.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                        Text(
                                            text = "Free Practice accounts use safe Balanced defaults (0.5% risk · 1:2 target). Upgrade to Pro (${state.proOffer.priceLabel}) to customize your risk per trade, fixed-dollar sizing, and profit targets.",
                                            color = c.textMuted,
                                            fontSize = 12.sp,
                                        )
                                        if (state.proOffer.paymentUrl.isNotBlank()) {
                                            Button(
                                                onClick = {
                                                    runCatching {
                                                        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(state.proOffer.paymentUrl)))
                                                    }
                                                },
                                                colors = ButtonDefaults.buttonColors(containerColor = c.mt5Blue, contentColor = Color.White),
                                                shape = RoundedCornerShape(5.dp),
                                                modifier = Modifier.fillMaxWidth(),
                                            ) {
                                                Text("Upgrade to Pro (${state.proOffer.priceLabel})", fontWeight = FontWeight.Bold, fontSize = 12.5.sp)
                                            }
                                        }
                                    }
                                }
                            } else {
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                Button(
                                    onClick = { riskMode = "pct" },
                                    colors = ButtonDefaults.buttonColors(
                                        containerColor = if (riskMode == "pct") c.mt5Blue else c.surfaceElevated,
                                        contentColor = if (riskMode == "pct") Color.White else c.textPrimary,
                                    ),
                                    shape = RoundedCornerShape(4.dp),
                                    modifier = Modifier.weight(1f),
                                ) { Text("% of Balance", fontSize = 12.sp, fontWeight = FontWeight.Bold) }
                                Button(
                                    onClick = { riskMode = "fixed_usd" },
                                    colors = ButtonDefaults.buttonColors(
                                        containerColor = if (riskMode == "fixed_usd") c.mt5Blue else c.surfaceElevated,
                                        contentColor = if (riskMode == "fixed_usd") Color.White else c.textPrimary,
                                    ),
                                    shape = RoundedCornerShape(4.dp),
                                    modifier = Modifier.weight(1f),
                                ) { Text("Fixed $ / Trade", fontSize = 12.sp, fontWeight = FontWeight.Bold) }
                            }

                            if (riskMode == "pct") {
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                                ) {
                                    RiskOptionCard(
                                        title = "Balanced",
                                        pctText = "0.50%",
                                        subtitle = "Gentle",
                                        selected = riskPct == 0.5,
                                        onClick = { riskPct = 0.5 },
                                        modifier = Modifier.weight(1f),
                                    )
                                    RiskOptionCard(
                                        title = "Standard",
                                        pctText = "1.00%",
                                        subtitle = "$1 / $100",
                                        selected = riskPct == 1.0,
                                        onClick = { riskPct = 1.0 },
                                        modifier = Modifier.weight(1f),
                                    )
                                    if (isOwner) {
                                        RiskOptionCard(
                                            title = "Active",
                                            pctText = "2.00%",
                                            subtitle = "$2 / $100",
                                            selected = riskPct == 2.0,
                                            onClick = { riskPct = 2.0 },
                                            modifier = Modifier.weight(1f),
                                        )
                                    } else {
                                        RiskOptionCard(
                                            title = "Safe",
                                            pctText = "0.25%",
                                            subtitle = "Ultra Safe",
                                            selected = riskPct == 0.25,
                                            onClick = { riskPct = 0.25 },
                                            modifier = Modifier.weight(1f),
                                        )
                                    }
                                }
                            } else {
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                                ) {
                                    listOf("1", "2", "3", "5").forEach { preset ->
                                        val active = riskUsdText.trim() == preset
                                        Button(
                                            onClick = { riskUsdText = preset },
                                            colors = ButtonDefaults.buttonColors(
                                                containerColor = if (active) c.mt5Green else c.surfaceElevated,
                                                contentColor = if (active) Color.White else c.textPrimary,
                                            ),
                                            shape = RoundedCornerShape(4.dp),
                                            contentPadding = PaddingValues(horizontal = 6.dp, vertical = 8.dp),
                                            modifier = Modifier.weight(1f),
                                        ) { Text("$$preset", fontSize = 12.5.sp, fontWeight = FontWeight.Bold) }
                                    }
                                }
                                OutlinedTextField(
                                    value = riskUsdText,
                                    onValueChange = { riskUsdText = it.filter { ch -> ch.isDigit() || ch == '.' } },
                                    label = { Text("Fixed Risk Per Trade ($) — max 6% ($${"%.2f".format(shield.maxFixedUsd)})") },
                                    singleLine = true,
                                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                                    colors = fieldColors,
                                    shape = RoundedCornerShape(5.dp),
                                    modifier = Modifier.fillMaxWidth(),
                                )
                            }

                            if (!shield.highRiskWarning.isNullOrBlank()) {
                                Surface(
                                    color = c.amber.copy(alpha = 0.14f),
                                    shape = RoundedCornerShape(5.dp),
                                    border = BorderStroke(1.dp, c.amber.copy(alpha = 0.45f)),
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Text(
                                        text = shield.highRiskWarning,
                                        color = c.amber,
                                        fontSize = 11.5.sp,
                                        fontWeight = FontWeight.SemiBold,
                                        modifier = Modifier.padding(10.dp),
                                    )
                                }
                            }

                            Text(
                                text = "Profit Goal (Risk : Reward)",
                                color = c.textMuted,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                listOf("1.5" to "1:1.5", "2" to "1:2", "2.5" to "1:2.5", "3" to "1:3").forEach { (valStr, lbl) ->
                                    val active = (targetRrText.toDoubleOrNull() ?: 2.0) == valStr.toDouble()
                                    Button(
                                        onClick = { targetRrText = valStr },
                                        colors = ButtonDefaults.buttonColors(
                                            containerColor = if (active) c.mt5Blue else c.surfaceElevated,
                                            contentColor = if (active) Color.White else c.textPrimary,
                                        ),
                                        shape = RoundedCornerShape(4.dp),
                                        contentPadding = PaddingValues(horizontal = 4.dp, vertical = 8.dp),
                                        modifier = Modifier.weight(1f),
                                    ) { Text(lbl, fontSize = 12.sp, fontWeight = FontWeight.Bold) }
                                }
                            }
                            OutlinedTextField(
                                value = targetRrText,
                                onValueChange = { targetRrText = it.filter { ch -> ch.isDigit() || ch == '.' } },
                                label = { Text("Custom Reward Ratio (1.5 – 4.0) · Target +$${"%.2f".format(shield.defaultTargetUsd)}") },
                                singleLine = true,
                                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                                colors = fieldColors,
                                shape = RoundedCornerShape(5.dp),
                                modifier = Modifier.fillMaxWidth(),
                            )

                            Button(
                                onClick = {
                                    val usdVal = (riskUsdText.toDoubleOrNull() ?: 2.0).coerceAtLeast(1.0)
                                    val rrVal = (targetRrText.toDoubleOrNull() ?: 2.0).coerceIn(1.5, 4.0)
                                    onSaveSettings(riskPct, riskMode, usdVal, rrVal, telegramId)
                                },
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = c.mt5Blue,
                                    contentColor = Color.White,
                                ),
                                shape = RoundedCornerShape(5.dp),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(44.dp),
                            ) {
                                Text("Save Risk & Goal", fontWeight = FontWeight.Bold)
                            }
                            }
                        }
                        HorizontalDivider(color = c.border, thickness = 1.dp)
                    }

                    // Owner-only Profit Protection Style (Strict / Balanced / Patient + Per-Market Overrides)
                    if (isOwner) {
                        item {
                            val ps = state.protectionStyle
                            val defStyle = ps.defaultStyle.lowercase()
                            Mt5SectionBar(
                                title = "Profit Protection Style",
                                trailing = { Mt5TagPill(text = defStyle.uppercase(), color = c.mt5Blue) },
                            )
                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 16.dp, vertical = 12.dp),
                                verticalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                Text(
                                    text = "Controls how fast Break-Even, Trailing Stop, Momentum Guard, and Time Harvester lock profits. Default is Balanced.",
                                    color = c.textMuted,
                                    fontSize = 12.sp,
                                    lineHeight = 16.sp,
                                )
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                                ) {
                                    listOf(
                                        Triple("strict", "Strict", "Lock Fast"),
                                        Triple("balanced", "Balanced", "Default"),
                                        Triple("patient", "Patient", "Let Run"),
                                    ).forEach { (key, title, sub) ->
                                        val sel = defStyle == key
                                        Surface(
                                            color = if (sel) c.mt5Blue else c.surface,
                                            shape = RoundedCornerShape(6.dp),
                                            modifier = Modifier
                                                .weight(1f)
                                                .border(
                                                    1.dp,
                                                    if (sel) c.mt5Blue else c.border,
                                                    RoundedCornerShape(6.dp),
                                                )
                                                .clickable { onSetProtectionStyle(key, null) },
                                        ) {
                                            Column(
                                                horizontalAlignment = Alignment.CenterHorizontally,
                                                modifier = Modifier.padding(vertical = 10.dp, horizontal = 4.dp),
                                            ) {
                                                Text(
                                                    text = title,
                                                    color = if (sel) Color.White else c.textPrimary,
                                                    fontSize = 13.sp,
                                                    fontWeight = FontWeight.Bold,
                                                )
                                                Text(
                                                    text = sub,
                                                    color = if (sel) Color.White.copy(alpha = 0.85f) else c.textMuted,
                                                    fontSize = 10.5.sp,
                                                )
                                            }
                                        }
                                    }
                                }

                                // Expandable Per-Instrument Overrides
                                Surface(
                                    color = c.surface,
                                    shape = RoundedCornerShape(6.dp),
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .border(1.dp, c.border, RoundedCornerShape(6.dp))
                                        .clickable { showProtOverrides = !showProtOverrides },
                                ) {
                                    Row(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .padding(horizontal = 12.dp, vertical = 10.dp),
                                        horizontalArrangement = Arrangement.SpaceBetween,
                                        verticalAlignment = Alignment.CenterVertically,
                                    ) {
                                        Text(
                                            text = "Per-Instrument Overrides (${ps.overrides.size} custom)",
                                            color = c.textPrimary,
                                            fontSize = 12.5.sp,
                                            fontWeight = FontWeight.SemiBold,
                                        )
                                        Text(
                                            text = if (showProtOverrides) "Hide" else "Customize",
                                            color = c.mt5Blue,
                                            fontSize = 12.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                    }
                                }

                                if (showProtOverrides) {
                                    val mkts = ps.markets.ifEmpty {
                                        PlainEnglish.MARKETS.map { (sym, _) ->
                                            com.tradeanalyzer.app.data.ProtectionStyleMarket(
                                                symbol = sym,
                                                name = PlainEnglish.marketName(sym),
                                                effectiveStyle = defStyle,
                                                overrideStyle = ps.overrides[sym],
                                            )
                                        }
                                    }
                                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                        mkts.forEach { m ->
                                            val curSel = m.overrideStyle?.lowercase() ?: "default"
                                            Column(
                                                modifier = Modifier
                                                    .fillMaxWidth()
                                                    .background(c.surface, RoundedCornerShape(6.dp))
                                                    .border(1.dp, c.border, RoundedCornerShape(6.dp))
                                                    .padding(10.dp),
                                                verticalArrangement = Arrangement.spacedBy(6.dp),
                                            ) {
                                                Text(
                                                    text = m.name,
                                                    color = c.textPrimary,
                                                    fontSize = 12.5.sp,
                                                    fontWeight = FontWeight.Bold,
                                                )
                                                if (!m.suggestedStyle.isNullOrBlank()) {
                                                    Text(
                                                        text = "DNA Suggested: ${m.suggestedStyle.uppercase()} — ${m.suggestionReason}",
                                                        color = c.mt5Green,
                                                        fontSize = 11.sp,
                                                    )
                                                }
                                                Row(
                                                    modifier = Modifier.fillMaxWidth(),
                                                    horizontalArrangement = Arrangement.spacedBy(5.dp),
                                                ) {
                                                    listOf(
                                                        "default" to "Auto",
                                                        "strict" to "Strict",
                                                        "balanced" to "Bal.",
                                                        "patient" to "Patient",
                                                    ).forEach { (opt, lbl) ->
                                                        val active = curSel == opt
                                                        Surface(
                                                            color = if (active) c.mt5Blue else c.bg,
                                                            shape = RoundedCornerShape(4.dp),
                                                            modifier = Modifier
                                                                .weight(1f)
                                                                .border(
                                                                    1.dp,
                                                                    if (active) c.mt5Blue else c.border,
                                                                    RoundedCornerShape(4.dp),
                                                                )
                                                                .clickable {
                                                                    onSetProtectionStyle(null, mapOf(m.symbol to opt))
                                                                },
                                                        ) {
                                                            Text(
                                                                text = lbl,
                                                                color = if (active) Color.White else c.textPrimary,
                                                                fontSize = 11.sp,
                                                                fontWeight = FontWeight.SemiBold,
                                                                modifier = Modifier.padding(vertical = 6.dp, horizontal = 4.dp),
                                                            )
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                            HorizontalDivider(color = c.border, thickness = 1.dp)
                        }
                    }

                    // Emergency Control
                    item {
                        Mt5SectionBar(title = "Emergency Control")
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 16.dp, vertical = 14.dp),
                            verticalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            Surface(
                                color = c.surface,
                                shape = RoundedCornerShape(5.dp),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .border(1.dp, c.mt5Blue.copy(alpha = 0.65f), RoundedCornerShape(5.dp))
                                    .clickable { onResetRiskLocks() },
                            ) {
                                Text(
                                    text = "Unlock Daily Cap / Reset Kill-Switch",
                                    color = c.mt5Blue,
                                    fontSize = 13.sp,
                                    fontWeight = FontWeight.Bold,
                                    textAlign = androidx.compose.ui.text.style.TextAlign.Center,
                                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 12.dp),
                                )
                            }
                            Button(
                                onClick = onTogglePauseOrStop,
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = if (isPaused) c.mt5Green else c.mt5Red,
                                    contentColor = Color.White,
                                ),
                                shape = RoundedCornerShape(5.dp),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(46.dp),
                            ) {
                                Text(
                                    text = when {
                                        isOwner && isPaused -> "RESUME ALL TRADING"
                                        isOwner -> "EMERGENCY STOP ALL TRADING"
                                        isPaused -> "RESUME MY BOT"
                                        else -> "PAUSE MY BOT"
                                    },
                                    fontWeight = FontWeight.ExtraBold,
                                    fontSize = 13.sp,
                                )
                            }
                        }
                    }
                }

                SafetySubTab.CONNECTIONS -> {
                    // Unified Deriv Account & Trading Mode (single clean Demo / Real switcher!)
                    item {
                        val lockedPro = user != null && !user.hasProAccess
                        val isRealLive = if (isOwner) state.tradingAccountMode == "real" else brokerMode == "real"
                        val activeMode = if (isOwner) state.tradingAccountMode else brokerMode
                        Mt5SectionBar(
                            title = "Deriv Account & Trading Mode",
                            trailing = {
                                Mt5TagPill(
                                    text = when {
                                        lockedPro -> "PRO"
                                        isOwner && isRealLive -> "REAL LIVE"
                                        user?.brokerConnected == true -> "LINKED · ${activeMode.uppercase()}"
                                        else -> "CONNECT"
                                    },
                                    color = when {
                                        lockedPro -> c.amber
                                        isOwner && isRealLive -> c.mt5Red
                                        user?.brokerConnected == true -> c.mt5Green
                                        else -> c.amber
                                    },
                                )
                            },
                        )
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 16.dp, vertical = 12.dp),
                            verticalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            val derivLinked = (user?.brokerConnected == true) || isOwner
                            // Clear Active Account Status Card
                            Surface(
                                color = if (isRealLive) c.mt5Green.copy(alpha = 0.09f) else c.mt5Blue.copy(alpha = 0.08f),
                                shape = RoundedCornerShape(10.dp),
                                border = BorderStroke(
                                    1.dp,
                                    if (isRealLive) c.mt5Green.copy(alpha = 0.4f) else c.mt5Blue.copy(alpha = 0.3f),
                                ),
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Column(
                                    modifier = Modifier.padding(12.dp),
                                    verticalArrangement = Arrangement.spacedBy(5.dp),
                                ) {
                                    Row(
                                        verticalAlignment = Alignment.CenterVertically,
                                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                                    ) {
                                        Box(
                                            modifier = Modifier
                                                .size(9.dp)
                                                .background(if (isRealLive) c.mt5Green else c.mt5Blue, CircleShape),
                                        )
                                        Text(
                                            text = if (isRealLive) {
                                                "Active Account: Real Money (LIVE)"
                                            } else {
                                                "Active Account: Practice (Demo)"
                                            },
                                            color = c.textPrimary,
                                            fontSize = 13.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                    }
                                    Text(
                                        text = when {
                                            isRealLive && isOwner ->
                                                "Real Money auto-trading is ACTIVE on A-List winners (55%+ WR) with Profit-Lock ON. Demo Lab runs in the background."
                                            isRealLive ->
                                                "Real Money auto-trading is ACTIVE on ${user?.derivAccountId ?: "Deriv"} with Profit-Lock & Safety Shields ON."
                                            derivLinked ->
                                                "Trading safely on Practice (Demo). Real Money auto-trading is OFF."
                                            else ->
                                                "Sign in with your Deriv email & password — zero API tokens or App IDs required."
                                        },
                                        color = c.textMuted,
                                        fontSize = 12.sp,
                                        lineHeight = 17.sp,
                                    )
                                }
                            }

                            // Single Toggle Button: Switch to Real Money OR Switch Back to Practice (Demo)
                            Button(
                                onClick = {
                                    if (isRealLive) {
                                        brokerMode = "demo"
                                        if (isOwner) onSwitchTradingAccountMode("demo", false)
                                    } else {
                                        brokerMode = "real"
                                        if (isOwner) showConfirmRealDialog = true
                                    }
                                },
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = if (isRealLive) c.mt5Blue else c.mt5Red,
                                    contentColor = Color.White,
                                ),
                                shape = RoundedCornerShape(8.dp),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(44.dp),
                            ) {
                                Text(
                                    text = if (isRealLive) "Switch Back to Practice (Demo)" else "Switch to Real Money →",
                                    fontSize = 13.sp,
                                    fontWeight = FontWeight.Bold,
                                )
                            }

                            if (derivLinked) {
                                Surface(
                                    color = c.mt5Green.copy(alpha = 0.08f),
                                    shape = RoundedCornerShape(8.dp),
                                    border = BorderStroke(1.dp, c.mt5Green.copy(alpha = 0.35f)),
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Row(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .padding(horizontal = 12.dp, vertical = 10.dp),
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
                                                    .size(8.dp)
                                                    .background(c.mt5Green, CircleShape),
                                            )
                                            Text(
                                                text = if (!user?.derivAccountId.isNullOrBlank()) {
                                                    "Deriv Connected (${user?.derivAccountId})"
                                                } else {
                                                    "Deriv Account Connected"
                                                },
                                                color = c.textPrimary,
                                                fontSize = 12.5.sp,
                                                fontWeight = FontWeight.SemiBold,
                                            )
                                        }
                                        Text(
                                            text = if (showDerivRelink) "Hide" else "Change / Re-link",
                                            color = c.mt5Blue,
                                            fontSize = 11.5.sp,
                                            fontWeight = FontWeight.Bold,
                                            modifier = Modifier.clickable { showDerivRelink = !showDerivRelink },
                                        )
                                    }
                                }
                            }

                            if (!derivLinked || showDerivRelink) {
                                Button(
                                    onClick = {
                                        onStartDerivOAuth(activeMode) { launchUrl ->
                                            val browserIntent = Intent(Intent.ACTION_VIEW, Uri.parse(launchUrl))
                                            context.startActivity(browserIntent)
                                        }
                                    },
                                    colors = ButtonDefaults.buttonColors(
                                        containerColor = c.mt5Blue,
                                        contentColor = Color.White,
                                    ),
                                    shape = RoundedCornerShape(8.dp),
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .height(44.dp),
                                ) {
                                    Text("Connect With Deriv (1-Click)", fontWeight = FontWeight.Bold, fontSize = 13.5.sp)
                                }
                                Text(
                                    text = if (showManualToken) "Hide manual API token form ▲" else "Advanced: Connect manually with API Token ▼",
                                    color = c.mt5Blue,
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    modifier = Modifier
                                        .clickable { showManualToken = !showManualToken }
                                        .padding(vertical = 4.dp),
                                )
                                if (showManualToken) {
                                    OutlinedTextField(
                                        value = pat,
                                        onValueChange = { pat = it },
                                        label = { Text("Deriv API Token (Read + Trade only)") },
                                        singleLine = true,
                                        visualTransformation = PasswordVisualTransformation(),
                                        colors = fieldColors,
                                        shape = RoundedCornerShape(5.dp),
                                        modifier = Modifier.fillMaxWidth(),
                                    )
                                    OutlinedTextField(
                                        value = appId,
                                        onValueChange = { appId = it },
                                        label = { Text("Deriv App ID (optional, default 1089)") },
                                        singleLine = true,
                                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                                        colors = fieldColors,
                                        shape = RoundedCornerShape(5.dp),
                                        modifier = Modifier.fillMaxWidth(),
                                    )
                                    Button(
                                        onClick = {
                                            onConnectBroker(pat, appId, brokerMode)
                                            pat = ""
                                        },
                                        enabled = pat.isNotBlank(),
                                        colors = ButtonDefaults.buttonColors(
                                            containerColor = c.mt5Blue,
                                            contentColor = Color.White,
                                        ),
                                        shape = RoundedCornerShape(5.dp),
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .height(44.dp),
                                    ) {
                                        Text("Verify & Connect Token", fontWeight = FontWeight.Bold)
                                    }
                                }
                            }
                        }
                        HorizontalDivider(color = c.border, thickness = 1.dp)
                    }

                    // Telegram Alerts (@TamorukBot)
                    item {
                        val tgLinked = !user?.telegramChatId.isNullOrBlank()
                        Mt5SectionBar(
                            title = "Telegram Trade Alerts",
                            trailing = {
                                val lockedPro = user != null && !user.hasProAccess
                                Mt5TagPill(
                                    text = if (lockedPro) "PRO" else if (tgLinked) "CONNECTED" else "NOT LINKED",
                                    color = if (lockedPro) c.amber else if (tgLinked) c.mt5Green else c.amber,
                                )
                            },
                        )
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 16.dp, vertical = 12.dp),
                            verticalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            if (tgLinked) {
                                Surface(
                                    color = c.mt5Green.copy(alpha = 0.08f),
                                    shape = RoundedCornerShape(8.dp),
                                    border = BorderStroke(1.dp, c.mt5Green.copy(alpha = 0.35f)),
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Column(
                                        modifier = Modifier.padding(12.dp),
                                        verticalArrangement = Arrangement.spacedBy(4.dp),
                                    ) {
                                        Row(
                                            verticalAlignment = Alignment.CenterVertically,
                                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                                        ) {
                                            Box(
                                                modifier = Modifier
                                                    .size(8.dp)
                                                    .background(c.mt5Green, CircleShape),
                                            )
                                            Text(
                                                text = "Telegram Alerts Active (@TamorukBot)",
                                                color = c.textPrimary,
                                                fontSize = 13.sp,
                                                fontWeight = FontWeight.Bold,
                                            )
                                        }
                                        Text(
                                            text = "Instant trade alerts, profit-lock updates & learning summaries are delivering straight to your Telegram.",
                                            color = c.textMuted,
                                            fontSize = 12.sp,
                                            lineHeight = 17.sp,
                                        )
                                    }
                                }
                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Button(
                                        onClick = onSendTelegramTest,
                                        colors = ButtonDefaults.buttonColors(
                                            containerColor = c.mt5Green,
                                            contentColor = Color.White,
                                        ),
                                        shape = RoundedCornerShape(8.dp),
                                        modifier = Modifier.weight(1f),
                                    ) { Text("Send Test Alert", fontSize = 12.5.sp, fontWeight = FontWeight.Bold) }
                                    OutlinedButton(
                                        onClick = onDisconnectTelegram,
                                        border = BorderStroke(1.dp, c.mt5Red.copy(alpha = 0.65f)),
                                        shape = RoundedCornerShape(8.dp),
                                    ) { Text("Disconnect", color = c.mt5Red, fontSize = 12.5.sp, fontWeight = FontWeight.Bold) }
                                }
                            } else {
                                Text(
                                    text = "Tap below to open @TamorukBot in Telegram and tap Start — no Chat ID typing needed.",
                                    color = c.textMuted,
                                    fontSize = 12.sp,
                                    lineHeight = 17.sp,
                                )
                                Button(
                                    onClick = {
                                        onStartTelegramLink { launchUrl ->
                                            val browserIntent = Intent(Intent.ACTION_VIEW, Uri.parse(launchUrl))
                                            context.startActivity(browserIntent)
                                        }
                                    },
                                    colors = ButtonDefaults.buttonColors(
                                        containerColor = c.mt5Blue,
                                        contentColor = Color.White,
                                    ),
                                    shape = RoundedCornerShape(8.dp),
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .height(44.dp),
                                ) {
                                    Text(
                                        text = "Connect Telegram (1-Tap)",
                                        fontWeight = FontWeight.Bold,
                                        fontSize = 13.5.sp,
                                    )
                                }
                                Text(
                                    text = if (showManualTgId) "Hide manual Chat ID ▲" else "Advanced: Enter Telegram Chat ID manually ▼",
                                    color = c.mt5Blue,
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    modifier = Modifier
                                        .clickable { showManualTgId = !showManualTgId }
                                        .padding(vertical = 4.dp),
                                )
                                if (showManualTgId) {
                                    OutlinedTextField(
                                        value = telegramId,
                                        onValueChange = { telegramId = it },
                                        label = { Text("Telegram Chat ID (optional)") },
                                        singleLine = true,
                                        colors = fieldColors,
                                        shape = RoundedCornerShape(5.dp),
                                        modifier = Modifier.fillMaxWidth(),
                                    )
                                    Button(
                                        onClick = {
                                            val usdVal = (riskUsdText.toDoubleOrNull() ?: 2.0).coerceAtLeast(1.0)
                                            val rrVal = (targetRrText.toDoubleOrNull() ?: 2.0).coerceIn(1.5, 4.0)
                                            onSaveSettings(riskPct, riskMode, usdVal, rrVal, telegramId)
                                        },
                                        colors = ButtonDefaults.buttonColors(
                                            containerColor = c.mt5Blue,
                                            contentColor = Color.White,
                                        ),
                                        shape = RoundedCornerShape(5.dp),
                                        modifier = Modifier.fillMaxWidth(),
                                    ) { Text("Save Manual Chat ID", fontWeight = FontWeight.Bold) }
                                }
                            }
                        }
                        HorizontalDivider(color = c.border, thickness = 1.dp)
                    }
                }

                SafetySubTab.ACCOUNT -> {
                    // Owner-Only Registration Mode (Invite-Only vs Open Public Signup) + Deriv Partner URL
                    if (isOwner) {
                        item {
                            Mt5SectionBar(
                                title = "Registration Mode",
                                trailing = {
                                    Mt5TagPill(
                                        text = if (state.openSignup) "OPEN SIGNUP" else "INVITE ONLY",
                                        color = if (state.openSignup) c.mt5Green else c.mt5Blue,
                                    )
                                },
                            )
                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 16.dp, vertical = 12.dp),
                                verticalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                Text(
                                    text = if (state.openSignup) {
                                        "Public signup is ON: anyone can create an account in 10 seconds with a built-in $10,000 Practice Wallet."
                                    } else {
                                        "Invite-Only is ON: new users need an invite link from you below to sign up."
                                    },
                                    color = c.textMuted,
                                    fontSize = 12.sp,
                                    lineHeight = 17.sp,
                                )
                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Button(
                                        onClick = { onSetRegistrationMode(false, derivPartnerUrl.trim().ifBlank { null }) },
                                        colors = ButtonDefaults.buttonColors(
                                            containerColor = if (!state.openSignup) c.mt5Blue else c.surfaceElevated,
                                            contentColor = if (!state.openSignup) Color.White else c.textPrimary,
                                        ),
                                        shape = RoundedCornerShape(4.dp),
                                        modifier = Modifier.weight(1f),
                                    ) { Text("Invite-Only", fontSize = 12.sp, fontWeight = FontWeight.Bold) }
                                    Button(
                                        onClick = { onSetRegistrationMode(true, derivPartnerUrl.trim().ifBlank { null }) },
                                        colors = ButtonDefaults.buttonColors(
                                            containerColor = if (state.openSignup) c.mt5Green else c.surfaceElevated,
                                            contentColor = if (state.openSignup) Color.White else c.textPrimary,
                                        ),
                                        shape = RoundedCornerShape(4.dp),
                                        modifier = Modifier.weight(1f),
                                    ) { Text("Open Signup", fontSize = 12.sp, fontWeight = FontWeight.Bold) }
                                }
                                OutlinedTextField(
                                    value = derivPartnerUrl,
                                    onValueChange = { derivPartnerUrl = it },
                                    label = { Text("Deriv Partner / Affiliate Signup Link (Optional)") },
                                    singleLine = true,
                                    shape = RoundedCornerShape(5.dp),
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                OutlinedButton(
                                    onClick = { onSetRegistrationMode(state.openSignup, derivPartnerUrl.trim()) },
                                    border = BorderStroke(1.dp, c.mt5Blue.copy(alpha = 0.6f)),
                                    shape = RoundedCornerShape(5.dp),
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Text(
                                        text = "Save Partner Link",
                                        color = c.mt5Blue,
                                        fontWeight = FontWeight.Bold,
                                        fontSize = 12.5.sp,
                                    )
                                }
                            }
                            HorizontalDivider(color = c.border, thickness = 1.dp)
                        }

                        // Owner-Only Pro Plan Price & Payment Settings
                        item {
                            Mt5SectionBar(
                                title = "Pro Plan & Payment Info",
                                trailing = { Mt5TagPill(text = state.proOffer.priceLabel, color = c.mt5Green) },
                            )
                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 16.dp, vertical = 12.dp),
                                verticalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                Text(
                                    text = "Edit your Pro price and payment details (bank transfer, WhatsApp/Telegram, or Paystack link) — updates live for all Free users.",
                                    color = c.textMuted,
                                    fontSize = 12.sp,
                                    lineHeight = 17.sp,
                                )
                                OutlinedTextField(
                                    value = proPriceInput,
                                    onValueChange = { proPriceInput = it },
                                    label = { Text("Pro Price (e.g. $15 / month)") },
                                    singleLine = true,
                                    shape = RoundedCornerShape(5.dp),
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                OutlinedTextField(
                                    value = proInfoInput,
                                    onValueChange = { proInfoInput = it },
                                    label = { Text("Payment Instructions (Bank / WhatsApp / Telegram)") },
                                    minLines = 2,
                                    maxLines = 4,
                                    shape = RoundedCornerShape(5.dp),
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                OutlinedTextField(
                                    value = proUrlInput,
                                    onValueChange = { proUrlInput = it },
                                    label = { Text("Payment / Contact URL (Optional — Paystack / WhatsApp)") },
                                    singleLine = true,
                                    shape = RoundedCornerShape(5.dp),
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                OutlinedTextField(
                                    value = proCommUrlInput,
                                    onValueChange = { proCommUrlInput = it },
                                    label = { Text("Community Group Link (Optional — Telegram / WhatsApp)") },
                                    singleLine = true,
                                    shape = RoundedCornerShape(5.dp),
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                Button(
                                    onClick = { onUpdateProOffer(proPriceInput.trim(), proInfoInput.trim(), proUrlInput.trim(), proCommUrlInput.trim()) },
                                    colors = ButtonDefaults.buttonColors(containerColor = c.mt5Blue, contentColor = Color.White),
                                    shape = RoundedCornerShape(5.dp),
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Text("Save Pro Offer", fontWeight = FontWeight.Bold, fontSize = 12.5.sp)
                                }
                            }
                            HorizontalDivider(color = c.border, thickness = 1.dp)
                        }
                    }

                    // Owner-Only Friends & Invites
                    if (isOwner) {
                        item {
                            Mt5SectionBar(
                                title = "Friends & Invites (${state.members.size})",
                                trailing = {
                                    Surface(
                                        color = c.mt5Blue,
                                        shape = RoundedCornerShape(4.dp),
                                        onClick = {
                                            onGenerateInvite { link ->
                                                lastInviteLink = link
                                                val share = Intent(Intent.ACTION_SEND).apply {
                                                    type = "text/plain"
                                                    putExtra(
                                                        Intent.EXTRA_TEXT,
                                                        "You're invited to try TradeAnalyzerAI! Start safely with virtual practice money here: $link",
                                                    )
                                                }
                                                context.startActivity(Intent.createChooser(share, "Share Invite Link"))
                                            }
                                        },
                                    ) {
                                        Row(
                                            modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
                                            verticalAlignment = Alignment.CenterVertically,
                                            horizontalArrangement = Arrangement.spacedBy(4.dp),
                                        ) {
                                            Icon(
                                                imageVector = Icons.Rounded.Share,
                                                contentDescription = null,
                                                tint = Color.White,
                                                modifier = Modifier.size(13.dp),
                                            )
                                            Text(
                                                text = "+ Invite",
                                                color = Color.White,
                                                fontSize = 11.sp,
                                                fontWeight = FontWeight.Bold,
                                            )
                                        }
                                    }
                                },
                            )

                            if (!lastInviteLink.isNullOrBlank()) {
                                Surface(
                                    color = c.mt5Blue.copy(alpha = 0.12f),
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Text(
                                        text = "Invite Link: $lastInviteLink",
                                        color = c.mt5Blue,
                                        fontSize = 12.sp,
                                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 10.dp),
                                    )
                                }
                                HorizontalDivider(color = c.border, thickness = 0.8.dp)
                            }

                            if (state.members.isEmpty()) {
                                Text(
                                    text = "No friends connected yet. Tap '+ Invite' to share a one-time invite link.",
                                    color = c.textMuted,
                                    fontSize = 12.sp,
                                    modifier = Modifier.padding(horizontal = 16.dp, vertical = 14.dp),
                                )
                            } else {
                                state.members.forEach { m ->
                                    Column(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .padding(horizontal = 16.dp, vertical = 10.dp),
                                        verticalArrangement = Arrangement.spacedBy(8.dp),
                                    ) {
                                        Row(
                                            modifier = Modifier.fillMaxWidth(),
                                            horizontalArrangement = Arrangement.SpaceBetween,
                                            verticalAlignment = Alignment.CenterVertically,
                                        ) {
                                            Column(modifier = Modifier.weight(1f)) {
                                                Row(
                                                    verticalAlignment = Alignment.CenterVertically,
                                                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                                                ) {
                                                    Text(
                                                        text = m.name,
                                                        color = c.textPrimary,
                                                        fontSize = 13.5.sp,
                                                        fontWeight = FontWeight.Bold,
                                                    )
                                                    Mt5TagPill(
                                                        text = m.proLabel,
                                                        color = if (m.hasProAccess) c.mt5Green else c.amber,
                                                    )
                                                }
                                                Text(
                                                    text = "${m.email} · ${if (m.brokerConnected) "Deriv Linked" else "Practice"}",
                                                    color = c.textMuted,
                                                    fontSize = 11.5.sp,
                                                )
                                            }
                                            if (!m.isOwner) {
                                                OutlinedButton(
                                                    onClick = { onToggleMember(m.id) },
                                                    border = BorderStroke(1.dp, if (m.active) c.mt5Red else c.mt5Blue),
                                                    shape = RoundedCornerShape(4.dp),
                                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                                ) {
                                                    Text(
                                                        text = if (m.active) "Pause" else "Resume",
                                                        color = if (m.active) c.mt5Red else c.mt5Blue,
                                                        fontSize = 11.5.sp,
                                                        fontWeight = FontWeight.Bold,
                                                    )
                                                }
                                            }
                                        }
                                        if (!m.isOwner) {
                                            Row(
                                                modifier = Modifier.fillMaxWidth(),
                                                horizontalArrangement = Arrangement.spacedBy(6.dp),
                                            ) {
                                                OutlinedButton(
                                                    onClick = { onSetMemberPlan(m.id, "free", null) },
                                                    border = BorderStroke(1.dp, if (!m.hasProAccess) c.amber else c.border),
                                                    shape = RoundedCornerShape(4.dp),
                                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                                                    modifier = Modifier.weight(1f),
                                                ) {
                                                    Text("Free", color = if (!m.hasProAccess) c.amber else c.textMuted, fontSize = 11.sp, fontWeight = FontWeight.Bold)
                                                }
                                                Button(
                                                    onClick = { onSetMemberPlan(m.id, "pro", 30) },
                                                    colors = ButtonDefaults.buttonColors(containerColor = c.mt5Blue, contentColor = Color.White),
                                                    shape = RoundedCornerShape(4.dp),
                                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                                                    modifier = Modifier.weight(1f),
                                                ) {
                                                    Text("+30d Pro", fontSize = 11.sp, fontWeight = FontWeight.Bold)
                                                }
                                                Button(
                                                    onClick = { onSetMemberPlan(m.id, "pro", null) },
                                                    colors = ButtonDefaults.buttonColors(containerColor = c.mt5Green, contentColor = Color.White),
                                                    shape = RoundedCornerShape(4.dp),
                                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                                                    modifier = Modifier.weight(1f),
                                                ) {
                                                    Text("Lifetime", fontSize = 11.sp, fontWeight = FontWeight.Bold)
                                                }
                                            }
                                        }
                                    }
                                    HorizontalDivider(color = c.border, thickness = 0.8.dp)
                                }
                            }
                            HorizontalDivider(color = c.border, thickness = 1.dp)
                        }
                    }

                    // Non-owner My Plan & Account card
                    if (!isOwner && user != null) {
                        item {
                            Mt5SectionBar(
                                title = "My Plan & Account",
                                trailing = {
                                    Mt5TagPill(
                                        text = user.proLabel,
                                        color = if (user.hasProAccess) c.mt5Green else c.amber,
                                    )
                                },
                            )
                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 16.dp, vertical = 14.dp),
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Text(
                                    text = "${user.name} · ${user.email}",
                                    color = c.textPrimary,
                                    fontSize = 14.sp,
                                    fontWeight = FontWeight.Bold,
                                )
                                Text(
                                    text = if (user.hasProAccess) {
                                        "Pro active — 24/7 Deriv Auto-Trading, Telegram Live Alerts & Custom Risk unlocked."
                                    } else {
                                        "Free \$10,000 Practice Wallet active. Upgrade to Pro (${state.proOffer.priceLabel}) to unlock Deriv Auto-Trading, Telegram Alerts & Custom Risk."
                                    },
                                    color = c.textMuted,
                                    fontSize = 12.sp,
                                )
                                if (!user.hasProAccess && state.proOffer.paymentUrl.isNotBlank()) {
                                    Button(
                                        onClick = {
                                            runCatching {
                                                context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(state.proOffer.paymentUrl)))
                                            }
                                        },
                                        colors = ButtonDefaults.buttonColors(containerColor = c.mt5Blue, contentColor = Color.White),
                                        shape = RoundedCornerShape(5.dp),
                                        modifier = Modifier.fillMaxWidth(),
                                    ) {
                                        Text("Upgrade to Pro (${state.proOffer.priceLabel})", fontWeight = FontWeight.Bold)
                                    }
                                }
                                if (state.proOffer.communityUrl.isNotBlank()) {
                                    OutlinedButton(
                                        onClick = {
                                            runCatching {
                                                context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(state.proOffer.communityUrl)))
                                            }
                                        },
                                        border = BorderStroke(1.dp, c.mt5Blue.copy(alpha = 0.65f)),
                                        shape = RoundedCornerShape(5.dp),
                                        modifier = Modifier.fillMaxWidth(),
                                    ) {
                                        Text("Join Community Group", color = c.mt5Blue, fontWeight = FontWeight.Bold)
                                    }
                                }
                                Text(
                                    text = "Built & owned by Tamoruk Technologies Ltd",
                                    color = c.textMuted,
                                    fontSize = 11.sp,
                                )
                            }
                            HorizontalDivider(color = c.border, thickness = 1.dp)
                        }
                    }

                    // Theme follows phone system Dark/Light mode automatically (no manual switcher).

                    // Sign Out
                    item {
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 16.dp, vertical = 16.dp),
                        ) {
                            OutlinedButton(
                                onClick = onLogout,
                                border = BorderStroke(1.dp, c.mt5Red.copy(alpha = 0.65f)),
                                shape = RoundedCornerShape(5.dp),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(44.dp),
                            ) {
                                Icon(
                                    imageVector = Icons.AutoMirrored.Rounded.Logout,
                                    contentDescription = null,
                                    tint = c.mt5Red,
                                    modifier = Modifier.size(18.dp),
                                )
                                Spacer(Modifier.width(8.dp))
                                Text(
                                    text = "Sign Out",
                                    color = c.mt5Red,
                                    fontWeight = FontWeight.Bold,
                                    fontSize = 13.5.sp,
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

@Preview(name = "MT5 Safety Dark", showBackground = true, widthDp = 390, heightDp = 820)
@Composable
private fun SafetyPreviewDark() {
    TradeAnalyzerTheme(ThemeMode.DARK) {
        SafetyScreen(
            state = AppUiState(
                user = UserProfile("1", "owner@demo.app", "Alex Owner", "owner", true, 0.5, "Demo Autonomous", "demo", "VRTC1234", "USD", 1248.5, true, null),
                members = listOf(
                    UserProfile("2", "maya@demo.app", "Maya Friend", "friend", true, 0.25, "Demo Autonomous", "demo", "VRTC9999", "USD", 500.0, true, null),
                ),
            ),
            onSetTheme = {},
            onSaveSettings = { _, _, _, _, _ -> },
            onSwitchTradingAccountMode = { _, _ -> },
            onStartDerivOAuth = { _, _ -> },
            onConnectBroker = { _, _, _ -> },
            onGenerateInvite = {},
            onToggleMember = {},
            onLogout = {},
            onBack = {},
        )
    }
}
