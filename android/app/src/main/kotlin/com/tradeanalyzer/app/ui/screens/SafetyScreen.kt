package com.tradeanalyzer.app.ui.screens

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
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
import com.tradeanalyzer.app.data.UserProfile
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import com.tradeanalyzer.app.ui.theme.ThemeMode
import com.tradeanalyzer.app.ui.theme.TradeAnalyzerTheme

@Composable
fun SafetyScreen(
    state: AppUiState,
    onSetTheme: (ThemeMode) -> Unit,
    onSaveSettings: (riskPct: Double, telegramChatId: String) -> Unit,
    onSwitchTradingAccountMode: (mode: String, confirmReal: Boolean) -> Unit,
    onStartDerivOAuth: (mode: String, onLaunchUrl: (String) -> Unit) -> Unit,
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

    var riskPct by remember(user?.riskPct) { mutableDoubleStateOf(user?.riskPct ?: 1.0) }
    var telegramId by remember(user?.telegramChatId) { mutableStateOf(user?.telegramChatId ?: "") }
    var brokerMode by remember(user?.accountMode) { mutableStateOf(if (user?.accountMode == "real") "real" else "demo") }
    var showManualToken by remember { mutableStateOf(false) }
    var showConfirmRealDialog by remember { mutableStateOf(false) }
    var pat by remember { mutableStateOf("") }
    var appId by remember { mutableStateOf("") }
    var lastInviteLink by remember { mutableStateOf<String?>(null) }

    if (showConfirmRealDialog) {
        AlertDialog(
            onDismissRequest = { showConfirmRealDialog = false },
            containerColor = c.surface,
            title = { Text("Enable Real Money Trading?", color = c.textPrimary, fontWeight = FontWeight.Bold) },
            text = {
                Text(
                    "Your bot will trade on your Real Deriv account with Layer 3 Safety Shields (max 2% risk/trade, -6% daily pause, -20% emergency stop, and automatic TP1 Profit-Lock). Make sure you verified Practice Demo first!",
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
        // MT5 Manage Accounts & Safety Top Bar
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
                    text = "Manage Accounts & Safety",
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

        LazyColumn(modifier = Modifier.fillMaxSize()) {
            // 1. Appearance / Theme
            item {
                Mt5SectionBar(title = "Appearance")
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 12.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = "Choose Auto to follow your phone's Light or Dark theme.",
                        color = c.textMuted,
                        fontSize = 12.sp,
                    )
                    ThemeModePillGroup(
                        current = state.themeMode,
                        onSelect = onSetTheme,
                    )
                }
                HorizontalDivider(color = c.border, thickness = 1.dp)
            }

            // 2. Permanent Safety Shield (Locked)
            item {
                Mt5SectionBar(
                    title = "Permanent Safety Shield",
                    trailing = { Mt5TagPill(text = "LOCKED ON", color = c.mt5Green) },
                )
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(vertical = 6.dp),
                ) {
                    Mt5KvRow("Max Risk / Trade", "Up to 2.0% ($2 on $100)", c.mt5Blue)
                    Mt5KvRow("Daily Loss Pause", "Auto-stops at 3x risk", c.mt5Red)
                    Mt5KvRow("Total Kill-Switch", "Full stop at 10x risk", c.mt5Red)
                    Mt5KvRow("TP1 Profit-Lock", "Breakeven + Split TP1/TP2", c.mt5Green)
                }
                HorizontalDivider(color = c.border, thickness = 1.dp)
            }

            // 2b. Owner Practice (Demo) vs Real Money Account Switch
            if (isOwner) {
                item {
                    val isRealLive = state.tradingAccountMode == "real"
                    Mt5SectionBar(
                        title = "Trading Mode (Practice vs Real)",
                        trailing = {
                            Mt5TagPill(
                                text = if (isRealLive) "REAL LIVE" else "PRACTICE",
                                color = if (isRealLive) c.mt5Red else c.mt5Green,
                            )
                        },
                    )
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 16.dp, vertical = 10.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text(
                            text = if (isRealLive) {
                                "Bot is actively trading your REAL Deriv account with automatic TP1 Profit-Lock."
                            } else {
                                "Bot is trading safely on Practice (Demo). Switch to Real when ready."
                            },
                            color = c.textMuted,
                            fontSize = 12.sp,
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(
                                onClick = { onSwitchTradingAccountMode("demo", false) },
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = if (!isRealLive) c.mt5Green else c.surfaceElevated,
                                    contentColor = if (!isRealLive) Color.White else c.textPrimary,
                                ),
                                shape = RoundedCornerShape(4.dp),
                                modifier = Modifier.weight(1f),
                            ) { Text("Practice (Demo)", fontSize = 12.sp, fontWeight = FontWeight.Bold) }
                            Button(
                                onClick = { showConfirmRealDialog = true },
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = if (isRealLive) c.mt5Red else c.surfaceElevated,
                                    contentColor = if (isRealLive) Color.White else c.textPrimary,
                                ),
                                shape = RoundedCornerShape(4.dp),
                                modifier = Modifier.weight(1f),
                            ) { Text("Real Money", fontSize = 12.sp, fontWeight = FontWeight.Bold) }
                        }
                    }
                    HorizontalDivider(color = c.border, thickness = 1.dp)
                }
            }

            // 3. Personal Risk & Telegram Alerts
            item {
                Mt5SectionBar(title = "Personal Risk & Alerts")
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 12.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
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
                        RiskOptionCard(
                            title = "Split TP1/2",
                            pctText = "2.00%",
                            subtitle = "$2 / $100",
                            selected = riskPct == 2.0,
                            onClick = { riskPct = 2.0 },
                            modifier = Modifier.weight(1f),
                        )
                    }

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
                        onClick = { onSaveSettings(riskPct, telegramId) },
                        colors = ButtonDefaults.buttonColors(
                            containerColor = c.mt5Blue,
                            contentColor = Color.White,
                        ),
                        shape = RoundedCornerShape(5.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(44.dp),
                    ) {
                        Text("Save Personal Settings", fontWeight = FontWeight.Bold)
                    }
                }
                HorizontalDivider(color = c.border, thickness = 1.dp)
            }

            // 4. Connect Deriv Account
            item {
                Mt5SectionBar(
                    title = "Deriv Broker Connection",
                    trailing = {
                        Mt5TagPill(
                            text = if (user?.brokerConnected == true) "LINKED" else "CONNECT",
                            color = if (user?.brokerConnected == true) c.mt5Green else c.amber,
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
                        text = if (user?.brokerConnected == true) {
                            "Connected to ${user.derivAccountId ?: "Deriv"} (${user.accountMode.uppercase()}). Tap below to switch accounts in 1 click."
                        } else {
                            "Sign in with your Deriv email & password — zero API tokens or App IDs required."
                        },
                        color = c.textMuted,
                        fontSize = 12.sp,
                        lineHeight = 17.sp,
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(
                            onClick = { brokerMode = "demo" },
                            colors = ButtonDefaults.buttonColors(
                                containerColor = if (brokerMode == "demo") c.mt5Blue else c.surfaceElevated,
                                contentColor = if (brokerMode == "demo") Color.White else c.textPrimary,
                            ),
                            shape = RoundedCornerShape(4.dp),
                            modifier = Modifier.weight(1f),
                        ) { Text("Demo", fontSize = 12.sp, fontWeight = FontWeight.Bold) }
                        Button(
                            onClick = { brokerMode = "real" },
                            colors = ButtonDefaults.buttonColors(
                                containerColor = if (brokerMode == "real") c.amber else c.surfaceElevated,
                                contentColor = if (brokerMode == "real") Color.White else c.textPrimary,
                            ),
                            shape = RoundedCornerShape(4.dp),
                            modifier = Modifier.weight(1f),
                        ) { Text("Real Account", fontSize = 12.sp, fontWeight = FontWeight.Bold) }
                    }
                    Button(
                        onClick = {
                            onStartDerivOAuth(brokerMode) { launchUrl ->
                                val browserIntent = Intent(Intent.ACTION_VIEW, Uri.parse(launchUrl))
                                context.startActivity(browserIntent)
                            }
                        },
                        colors = ButtonDefaults.buttonColors(
                            containerColor = c.mt5Green,
                            contentColor = Color.White,
                        ),
                        shape = RoundedCornerShape(5.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(46.dp),
                    ) {
                        Text("Connect With Deriv (1-Click)", fontWeight = FontWeight.Bold, fontSize = 14.sp)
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
                HorizontalDivider(color = c.border, thickness = 1.dp)
            }

            // 5. Owner-Only Friends & Invites Manager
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
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 16.dp, vertical = 10.dp),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Column(modifier = Modifier.weight(1f)) {
                                    Text(
                                        text = "${m.name} (${m.role.replaceFirstChar { it.uppercase() }})",
                                        color = c.textPrimary,
                                        fontSize = 13.5.sp,
                                        fontWeight = FontWeight.Bold,
                                    )
                                    Text(
                                        text = "Risk ${m.riskPct}% · ${if (m.brokerConnected) "Deriv Linked" else "No Broker"}",
                                        color = c.textMuted,
                                        fontSize = 11.5.sp,
                                    )
                                }
                                if (!m.isOwner) {
                                    OutlinedButton(
                                        onClick = { onToggleMember(m.id) },
                                        border = BorderStroke(1.dp, if (m.active) c.mt5Red else c.mt5Blue),
                                        shape = RoundedCornerShape(4.dp),
                                        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
                                    ) {
                                        Text(
                                            text = if (m.active) "Pause" else "Resume",
                                            color = if (m.active) c.mt5Red else c.mt5Blue,
                                            fontSize = 12.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                    }
                                }
                            }
                            HorizontalDivider(color = c.border, thickness = 0.8.dp)
                        }
                    }
                }
            }

            // 6. Sign Out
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
            onSaveSettings = { _, _ -> },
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
