package com.tradeanalyzer.app.ui.screens

import android.content.Intent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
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
import androidx.compose.material.icons.automirrored.rounded.Logout
import androidx.compose.material.icons.rounded.GroupAdd
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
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
    onConnectBroker: (pat: String, appId: String, mode: String) -> Unit,
    onGenerateInvite: ((String) -> Unit) -> Unit,
    onToggleMember: (String) -> Unit,
    onLogout: () -> Unit,
) {
    val c = LocalBrandColors.current
    val context = LocalContext.current
    val user = state.user
    val isOwner = user?.isOwner == true

    var riskPct by remember(user?.riskPct) { mutableDoubleStateOf(user?.riskPct ?: 0.5) }
    var telegramId by remember(user?.telegramChatId) { mutableStateOf(user?.telegramChatId ?: "") }
    var brokerMode by remember(user?.accountMode) { mutableStateOf(user?.accountMode ?: "demo") }
    var pat by remember { mutableStateOf("") }
    var appId by remember { mutableStateOf("") }
    var lastInviteLink by remember { mutableStateOf<String?>(null) }

    val fieldColors = OutlinedTextFieldDefaults.colors(
        focusedBorderColor = c.cyan,
        unfocusedBorderColor = c.border,
        focusedTextColor = c.textPrimary,
        unfocusedTextColor = c.textPrimary,
        focusedLabelColor = c.cyan,
        unfocusedLabelColor = c.textMuted,
        cursorColor = c.cyan,
    )

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg),
        contentPadding = PaddingValues(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        // Header
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column {
                    Text(
                        text = if (isOwner) "Safety, Broker & Friends" else "My Safety & Account",
                        color = c.textPrimary,
                        fontSize = 22.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        text = "${user?.name ?: "Member"} · ${user?.email ?: ""}",
                        color = c.textMuted,
                        fontSize = 13.sp,
                    )
                }
                Icon(
                    imageVector = Icons.Rounded.Shield,
                    contentDescription = null,
                    tint = c.emerald,
                    modifier = Modifier.size(28.dp),
                )
            }
        }

        // 1. Appearance / Theme Card (Auto / Light / Dark)
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = c.surface),
                border = BorderStroke(1.dp, c.border),
                shape = RoundedCornerShape(18.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(
                        text = "App Appearance",
                        color = c.textPrimary,
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        text = "Choose Auto to automatically match your phone's Light or Dark mode.",
                        color = c.textMuted,
                        fontSize = 12.sp,
                    )
                    ThemeModePillGroup(
                        current = state.themeMode,
                        onSelect = onSetTheme,
                    )
                }
            }
        }

        // 2. Permanent Safety Shield (Locked)
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = c.surface),
                border = BorderStroke(1.dp, c.emerald.copy(alpha = 0.4f)),
                shape = RoundedCornerShape(18.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(
                            imageVector = Icons.Rounded.Lock,
                            contentDescription = null,
                            tint = c.emerald,
                            modifier = Modifier.size(18.dp),
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = "Permanent Safety Shield (Locked)",
                            color = c.textPrimary,
                            fontSize = 15.sp,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                    Text(
                        text = "• Max Risk Per Trade: 1.0% hard cap\n• Daily Safety Limit: pauses automatically at 3.0% daily loss\n• Emergency Loss Shield: stops all trading at 10.0% total drawdown\n• Non-Custodial: we can NEVER withdraw or move your money",
                        color = c.textMuted,
                        fontSize = 12.sp,
                        lineHeight = 19.sp,
                    )
                }
            }
        }

        // 3. Personal Risk & Notifications
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = c.surface),
                border = BorderStroke(1.dp, c.border),
                shape = RoundedCornerShape(18.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Text(
                        text = "My Personal Risk Level",
                        color = c.textPrimary,
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        RiskOptionCard(
                            title = "Safe",
                            pctText = "0.25%",
                            subtitle = "Gentle",
                            selected = riskPct == 0.25,
                            onClick = { riskPct = 0.25 },
                            modifier = Modifier.weight(1f),
                        )
                        RiskOptionCard(
                            title = "Balanced",
                            pctText = "0.50%",
                            subtitle = "Recommended",
                            selected = riskPct == 0.5,
                            onClick = { riskPct = 0.5 },
                            modifier = Modifier.weight(1f),
                        )
                        RiskOptionCard(
                            title = "Standard",
                            pctText = "1.00%",
                            subtitle = "Max cap",
                            selected = riskPct == 1.0,
                            onClick = { riskPct = 1.0 },
                            modifier = Modifier.weight(1f),
                        )
                    }

                    OutlinedTextField(
                        value = telegramId,
                        onValueChange = { telegramId = it },
                        label = { Text("Telegram Chat ID (optional trade alerts)") },
                        singleLine = true,
                        colors = fieldColors,
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier.fillMaxWidth(),
                    )

                    Button(
                        onClick = { onSaveSettings(riskPct, telegramId) },
                        colors = ButtonDefaults.buttonColors(
                            containerColor = c.emerald,
                            contentColor = if (c.isDark) Color(0xFF04130C) else Color.White,
                        ),
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(46.dp),
                    ) {
                        Text("Save Personal Settings", fontWeight = FontWeight.Bold)
                    }
                }
            }
        }

        // 4. Connect / Update Deriv Broker
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = c.surface),
                border = BorderStroke(1.dp, c.border),
                shape = RoundedCornerShape(18.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.Link, contentDescription = null, tint = c.cyan, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = "Connect Your Deriv Account",
                            color = c.textPrimary,
                            fontSize = 15.sp,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                    Text(
                        text = if (user?.brokerConnected == true) {
                            "Connected to ${user.derivAccountId ?: "Deriv"} (${user.accountMode.uppercase()}). Paste a new token anytime to switch accounts."
                        } else {
                            "Create a Read + Trade only token at app.deriv.com → Settings → API Token. Your token is encrypted with AES-256."
                        },
                        color = c.textMuted,
                        fontSize = 12.sp,
                        lineHeight = 18.sp,
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(
                            onClick = { brokerMode = "demo" },
                            colors = ButtonDefaults.buttonColors(
                                containerColor = if (brokerMode == "demo") c.cyan else c.surfaceElevated,
                                contentColor = if (brokerMode == "demo") Color.White else c.textPrimary,
                            ),
                            shape = RoundedCornerShape(10.dp),
                            modifier = Modifier.weight(1f),
                        ) { Text("Demo (Practice)", fontSize = 12.sp, fontWeight = FontWeight.Bold) }
                        Button(
                            onClick = { brokerMode = "live" },
                            colors = ButtonDefaults.buttonColors(
                                containerColor = if (brokerMode == "live") c.amber else c.surfaceElevated,
                                contentColor = if (brokerMode == "live") Color.White else c.textPrimary,
                            ),
                            shape = RoundedCornerShape(10.dp),
                            modifier = Modifier.weight(1f),
                        ) { Text("Live (Real)", fontSize = 12.sp, fontWeight = FontWeight.Bold) }
                    }
                    OutlinedTextField(
                        value = pat,
                        onValueChange = { pat = it },
                        label = { Text("Deriv API Token (Read + Trade only)") },
                        singleLine = true,
                        visualTransformation = PasswordVisualTransformation(),
                        colors = fieldColors,
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = appId,
                        onValueChange = { appId = it },
                        label = { Text("Deriv App ID (optional, default 1089)") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                        colors = fieldColors,
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Button(
                        onClick = {
                            onConnectBroker(pat, appId, brokerMode)
                            pat = ""
                        },
                        enabled = pat.isNotBlank(),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = c.cyan,
                            contentColor = if (c.isDark) Color(0xFF041318) else Color.White,
                        ),
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(46.dp),
                    ) {
                        Text("Verify & Connect Deriv", fontWeight = FontWeight.Bold)
                    }
                }
            }
        }

        // 5. Owner-Only Friends & Invites Manager
        if (isOwner) {
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = c.surface),
                    border = BorderStroke(1.dp, c.border),
                    shape = RoundedCornerShape(18.dp),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(
                        modifier = Modifier.padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Icon(Icons.Rounded.GroupAdd, contentDescription = null, tint = c.emerald, modifier = Modifier.size(20.dp))
                                Spacer(Modifier.width(6.dp))
                                Text(
                                    text = "Invite Friends (${state.members.size})",
                                    color = c.textPrimary,
                                    fontSize = 15.sp,
                                    fontWeight = FontWeight.Bold,
                                )
                            }
                            Button(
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
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = c.emerald,
                                    contentColor = if (c.isDark) Color(0xFF04130C) else Color.White,
                                ),
                                shape = RoundedCornerShape(10.dp),
                                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
                            ) {
                                Icon(Icons.Rounded.Share, contentDescription = null, modifier = Modifier.size(16.dp))
                                Spacer(Modifier.width(5.dp))
                                Text("+ Share Invite", fontSize = 12.sp, fontWeight = FontWeight.Bold)
                            }
                        }

                        if (!lastInviteLink.isNullOrBlank()) {
                            Surface(
                                color = c.emerald.copy(alpha = 0.12f),
                                shape = RoundedCornerShape(10.dp),
                                border = BorderStroke(1.dp, c.emerald.copy(alpha = 0.35f)),
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Text(
                                    text = "Latest Invite Link:\n$lastInviteLink",
                                    color = c.emerald,
                                    fontSize = 12.sp,
                                    modifier = Modifier.padding(10.dp),
                                )
                            }
                        }

                        if (state.members.isEmpty()) {
                            Text(
                                text = "No friends have joined yet. Tap '+ Share Invite' to send a one-time invite link via WhatsApp, Telegram, or SMS.",
                                color = c.textMuted,
                                fontSize = 12.sp,
                            )
                        } else {
                            state.members.forEachIndexed { idx, m ->
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .padding(vertical = 6.dp),
                                    horizontalArrangement = Arrangement.SpaceBetween,
                                    verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Column(modifier = Modifier.weight(1f)) {
                                        Text(
                                            text = "${m.name} (${m.role.replaceFirstChar { it.uppercase() }})",
                                            color = c.textPrimary,
                                            fontSize = 13.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                        Text(
                                            text = "Risk ${m.riskPct}% · ${if (m.brokerConnected) "Deriv Connected" else "No Broker Yet"}",
                                            color = c.textMuted,
                                            fontSize = 11.sp,
                                        )
                                    }
                                    if (!m.isOwner) {
                                        OutlinedButton(
                                            onClick = { onToggleMember(m.id) },
                                            border = BorderStroke(1.dp, if (m.active) c.coral else c.emerald),
                                            shape = RoundedCornerShape(10.dp),
                                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
                                        ) {
                                            Text(
                                                text = if (m.active) "Pause" else "Resume",
                                                color = if (m.active) c.coral else c.emerald,
                                                fontSize = 12.sp,
                                                fontWeight = FontWeight.Bold,
                                            )
                                        }
                                    }
                                }
                                if (idx < state.members.lastIndex) {
                                    HorizontalDivider(color = c.border.copy(alpha = 0.6f))
                                }
                            }
                        }
                    }
                }
            }
        }

        // 6. Sign Out Button
        item {
            OutlinedButton(
                onClick = onLogout,
                border = BorderStroke(1.dp, c.coral.copy(alpha = 0.6f)),
                shape = RoundedCornerShape(14.dp),
                modifier = Modifier
                    .fillMaxWidth()
                    .height(48.dp),
            ) {
                Icon(
                    imageVector = Icons.AutoMirrored.Rounded.Logout,
                    contentDescription = null,
                    tint = c.coral,
                    modifier = Modifier.size(18.dp),
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    text = "Sign Out",
                    color = c.coral,
                    fontWeight = FontWeight.Bold,
                    fontSize = 14.sp,
                )
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}

@Preview(name = "Safety Dark", showBackground = true, widthDp = 390, heightDp = 820)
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
            onConnectBroker = { _, _, _ -> },
            onGenerateInvite = {},
            onToggleMember = {},
            onLogout = {},
        )
    }
}
