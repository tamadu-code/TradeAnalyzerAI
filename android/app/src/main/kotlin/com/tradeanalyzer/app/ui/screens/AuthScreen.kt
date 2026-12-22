package com.tradeanalyzer.app.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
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
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.BrightnessAuto
import androidx.compose.material.icons.rounded.DarkMode
import androidx.compose.material.icons.rounded.LightMode
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tradeanalyzer.app.R
import com.tradeanalyzer.app.ui.AppUiState
import com.tradeanalyzer.app.ui.theme.LocalBrandColors
import com.tradeanalyzer.app.ui.theme.ThemeMode
import com.tradeanalyzer.app.ui.theme.TradeAnalyzerTheme

private enum class AuthTab { SIGN_IN, JOIN_INVITE }

@Composable
fun AuthScreen(
    state: AppUiState,
    onSetTheme: (ThemeMode) -> Unit,
    onSetupOwner: (name: String, email: String, password: String) -> Unit,
    onLogin: (email: String, password: String) -> Unit,
    onRegisterFriend: (
        inviteCode: String,
        name: String,
        email: String,
        password: String,
        riskPct: Double,
        accountMode: String,
        pat: String,
        appId: String,
    ) -> Unit,
    onRetryConnect: () -> Unit,
) {
    val c = LocalBrandColors.current
    var tab by remember { mutableStateOf(AuthTab.SIGN_IN) }

    // Shared / form state
    var name by remember { mutableStateOf("") }
    var email by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var inviteCode by remember { mutableStateOf("") }
    var riskPct by remember { mutableDoubleStateOf(0.5) }
    var accountMode by remember { mutableStateOf("demo") }
    var derivPat by remember { mutableStateOf("") }
    var derivAppId by remember { mutableStateOf("") }
    var acceptedRisk by remember { mutableStateOf(false) }

    val fieldColors = OutlinedTextFieldDefaults.colors(
        focusedBorderColor = c.cyan,
        unfocusedBorderColor = c.border,
        focusedTextColor = c.textPrimary,
        unfocusedTextColor = c.textPrimary,
        focusedLabelColor = c.cyan,
        unfocusedLabelColor = c.textMuted,
        cursorColor = c.cyan,
    )

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg)
            .statusBarsPadding()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 20.dp, vertical = 18.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        // Brand Header + 3-way Theme Selector
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(
                    modifier = Modifier
                        .size(40.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(Color(0xFF0B0E14))
                        .border(1.dp, c.emerald.copy(alpha = 0.35f), RoundedCornerShape(12.dp)),
                    contentAlignment = Alignment.Center,
                ) {
                    Image(
                        painter = painterResource(id = R.drawable.ic_launcher_foreground),
                        contentDescription = "TradeAnalyzerAI Logo",
                        modifier = Modifier.size(48.dp),
                    )
                }
                Spacer(Modifier.width(10.dp))
                Column {
                    Text(
                        text = "TradeAnalyzerAI",
                        color = c.textPrimary,
                        fontSize = 18.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        text = "Smart Auto-Trading Assistant",
                        color = c.textMuted,
                        fontSize = 12.sp,
                    )
                }
            }
            ThemeModePillGroup(
                current = state.themeMode,
                onSelect = onSetTheme,
            )
        }

        if (state.initializing) {
            Card(
                colors = CardDefaults.cardColors(containerColor = c.surface),
                border = BorderStroke(1.dp, c.border),
                shape = RoundedCornerShape(18.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(32.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    CircularProgressIndicator(color = c.emerald, strokeWidth = 3.dp)
                    Text(
                        text = "Connecting to TradeAnalyzerAI cloud...",
                        color = c.textMuted,
                        fontSize = 14.sp,
                    )
                }
            }
            return@Column
        }

        if (!state.authError.isNullOrBlank()) {
            Surface(
                color = c.coral.copy(alpha = 0.12f),
                shape = RoundedCornerShape(14.dp),
                border = BorderStroke(1.dp, c.coral.copy(alpha = 0.45f)),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(modifier = Modifier.padding(14.dp)) {
                    Text(
                        text = state.authError,
                        color = c.coral,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Medium,
                    )
                    if (state.authError.contains("reach", ignoreCase = true)) {
                        Spacer(Modifier.height(8.dp))
                        Text(
                            text = "Tap to retry connection",
                            color = c.cyan,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.SemiBold,
                            modifier = Modifier.clickable { onRetryConnect() },
                        )
                    }
                }
            }
        }

        if (!state.hasOwner) {
            // First-Time Owner Account Creation
            Card(
                colors = CardDefaults.cardColors(containerColor = c.surface),
                border = BorderStroke(1.dp, c.border),
                shape = RoundedCornerShape(20.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(20.dp),
                    verticalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    Text(
                        text = "Welcome! Create Your Owner Account",
                        color = c.textPrimary,
                        fontSize = 20.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        text = "You are the first person signing into this private server. Create your admin login so you can monitor your bot and invite friends safely.",
                        color = c.textMuted,
                        fontSize = 13.sp,
                        lineHeight = 19.sp,
                    )
                    OutlinedTextField(
                        value = name,
                        onValueChange = { name = it },
                        label = { Text("Your Name") },
                        singleLine = true,
                        colors = fieldColors,
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = email,
                        onValueChange = { email = it },
                        label = { Text("Email Address") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email),
                        colors = fieldColors,
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = password,
                        onValueChange = { password = it },
                        label = { Text("Password (8+ characters)") },
                        singleLine = true,
                        visualTransformation = PasswordVisualTransformation(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                        colors = fieldColors,
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Button(
                        onClick = { onSetupOwner(name, email, password) },
                        enabled = !state.authBusy && name.isNotBlank() && email.contains("@") && password.length >= 8,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = c.emerald,
                            contentColor = if (c.isDark) Color(0xFF04130C) else Color.White,
                        ),
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(52.dp),
                    ) {
                        if (state.authBusy) {
                            CircularProgressIndicator(modifier = Modifier.size(20.dp), strokeWidth = 2.dp)
                        } else {
                            Text("Create Owner Account", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                        }
                    }
                }
            }
        } else {
            // Segmented Tab Switcher: Sign In vs Join With Invite
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(14.dp))
                    .background(c.surface)
                    .border(1.dp, c.border, RoundedCornerShape(14.dp))
                    .padding(4.dp),
                horizontalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                AuthSegmentButton(
                    label = "Sign In",
                    selected = tab == AuthTab.SIGN_IN,
                    onClick = { tab = AuthTab.SIGN_IN },
                    modifier = Modifier.weight(1f),
                )
                AuthSegmentButton(
                    label = "Join With Invite",
                    selected = tab == AuthTab.JOIN_INVITE,
                    onClick = { tab = AuthTab.JOIN_INVITE },
                    modifier = Modifier.weight(1f),
                )
            }

            Card(
                colors = CardDefaults.cardColors(containerColor = c.surface),
                border = BorderStroke(1.dp, c.border),
                shape = RoundedCornerShape(20.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.padding(20.dp),
                    verticalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    if (tab == AuthTab.SIGN_IN) {
                        Text(
                            text = "Sign In to Your Account",
                            color = c.textPrimary,
                            fontSize = 19.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        Text(
                            text = "Check your balance, watch live markets, or pause your bot anytime with one tap.",
                            color = c.textMuted,
                            fontSize = 13.sp,
                            lineHeight = 19.sp,
                        )
                        OutlinedTextField(
                            value = email,
                            onValueChange = { email = it },
                            label = { Text("Email Address") },
                            singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email),
                            colors = fieldColors,
                            shape = RoundedCornerShape(12.dp),
                            modifier = Modifier.fillMaxWidth(),
                        )
                        OutlinedTextField(
                            value = password,
                            onValueChange = { password = it },
                            label = { Text("Password") },
                            singleLine = true,
                            visualTransformation = PasswordVisualTransformation(),
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                            colors = fieldColors,
                            shape = RoundedCornerShape(12.dp),
                            modifier = Modifier.fillMaxWidth(),
                        )
                        Button(
                            onClick = { onLogin(email, password) },
                            enabled = !state.authBusy && email.isNotBlank() && password.isNotBlank(),
                            colors = ButtonDefaults.buttonColors(
                                containerColor = c.emerald,
                                contentColor = if (c.isDark) Color(0xFF04130C) else Color.White,
                            ),
                            shape = RoundedCornerShape(14.dp),
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(52.dp),
                        ) {
                            if (state.authBusy) {
                                CircularProgressIndicator(modifier = Modifier.size(20.dp), strokeWidth = 2.dp)
                            } else {
                                Text("Sign In", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                            }
                        }
                    } else {
                        Text(
                            text = "Join With a Friend Invite",
                            color = c.textPrimary,
                            fontSize = 19.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        Text(
                            text = "Your money always stays in your own Deriv account. Start safely with free virtual practice money.",
                            color = c.textMuted,
                            fontSize = 13.sp,
                            lineHeight = 19.sp,
                        )
                        OutlinedTextField(
                            value = inviteCode,
                            onValueChange = { inviteCode = it },
                            label = { Text("Invite Code (e.g. TTA-XXXX)") },
                            singleLine = true,
                            colors = fieldColors,
                            shape = RoundedCornerShape(12.dp),
                            modifier = Modifier.fillMaxWidth(),
                        )
                        OutlinedTextField(
                            value = name,
                            onValueChange = { name = it },
                            label = { Text("Your Name") },
                            singleLine = true,
                            colors = fieldColors,
                            shape = RoundedCornerShape(12.dp),
                            modifier = Modifier.fillMaxWidth(),
                        )
                        OutlinedTextField(
                            value = email,
                            onValueChange = { email = it },
                            label = { Text("Email Address") },
                            singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email),
                            colors = fieldColors,
                            shape = RoundedCornerShape(12.dp),
                            modifier = Modifier.fillMaxWidth(),
                        )
                        OutlinedTextField(
                            value = password,
                            onValueChange = { password = it },
                            label = { Text("Create Password (8+ characters)") },
                            singleLine = true,
                            visualTransformation = PasswordVisualTransformation(),
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                            colors = fieldColors,
                            shape = RoundedCornerShape(12.dp),
                            modifier = Modifier.fillMaxWidth(),
                        )

                        // Visual Risk Selector Cards
                        Text(
                            text = "Choose Your Safety Level (Max Loss Per Trade)",
                            color = c.textPrimary,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            RiskOptionCard(
                                title = "Safe",
                                pctText = "0.25%",
                                subtitle = "Smallest swings",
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
                                subtitle = "Max allowed",
                                selected = riskPct == 1.0,
                                onClick = { riskPct = 1.0 },
                                modifier = Modifier.weight(1f),
                            )
                        }

                        // Optional Deriv Connection
                        Text(
                            text = "Connect Your Deriv Account (Optional Now)",
                            color = c.textPrimary,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Text(
                            text = "1. Open app.deriv.com → Settings → API Token\n2. Enable ONLY 'Read' + 'Trade' (never Withdrawals)\n3. Paste your token below (or add it later in Safety).",
                            color = c.textMuted,
                            fontSize = 12.sp,
                            lineHeight = 17.sp,
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            AuthSegmentButton(
                                label = "Demo (Virtual)",
                                selected = accountMode == "demo",
                                onClick = { accountMode = "demo" },
                                modifier = Modifier.weight(1f),
                            )
                            AuthSegmentButton(
                                label = "Live (Real)",
                                selected = accountMode == "live",
                                onClick = { accountMode = "live" },
                                modifier = Modifier.weight(1f),
                            )
                        }
                        OutlinedTextField(
                            value = derivPat,
                            onValueChange = { derivPat = it },
                            label = { Text("Deriv API Token (Read + Trade only)") },
                            singleLine = true,
                            visualTransformation = PasswordVisualTransformation(),
                            colors = fieldColors,
                            shape = RoundedCornerShape(12.dp),
                            modifier = Modifier.fillMaxWidth(),
                        )
                        OutlinedTextField(
                            value = derivAppId,
                            onValueChange = { derivAppId = it },
                            label = { Text("Deriv App ID (optional, defaults to 1089)") },
                            singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                            colors = fieldColors,
                            shape = RoundedCornerShape(12.dp),
                            modifier = Modifier.fillMaxWidth(),
                        )

                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable { acceptedRisk = !acceptedRisk },
                        ) {
                            Checkbox(
                                checked = acceptedRisk,
                                onCheckedChange = { acceptedRisk = it },
                                colors = CheckboxDefaults.colors(checkedColor = c.emerald),
                            )
                            Text(
                                text = "I understand trading carries risk and my bot is protected by the 3% daily limit & 10% emergency shield.",
                                color = c.textMuted,
                                fontSize = 12.sp,
                                lineHeight = 17.sp,
                            )
                        }

                        Button(
                            onClick = {
                                onRegisterFriend(
                                    inviteCode,
                                    name,
                                    email,
                                    password,
                                    riskPct,
                                    accountMode,
                                    derivPat,
                                    derivAppId,
                                )
                            },
                            enabled = !state.authBusy &&
                                inviteCode.isNotBlank() &&
                                name.isNotBlank() &&
                                email.contains("@") &&
                                password.length >= 8 &&
                                acceptedRisk,
                            colors = ButtonDefaults.buttonColors(
                                containerColor = c.emerald,
                                contentColor = if (c.isDark) Color(0xFF04130C) else Color.White,
                            ),
                            shape = RoundedCornerShape(14.dp),
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(52.dp),
                        ) {
                            if (state.authBusy) {
                                CircularProgressIndicator(modifier = Modifier.size(20.dp), strokeWidth = 2.dp)
                            } else {
                                Text("Join & Activate Account", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                            }
                        }
                    }
                }
            }
        }

        // Permanent Safety Promise Card
        Card(
            colors = CardDefaults.cardColors(containerColor = c.surface),
            border = BorderStroke(1.dp, c.emerald.copy(alpha = 0.35f)),
            shape = RoundedCornerShape(18.dp),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Row(
                modifier = Modifier.padding(16.dp),
                verticalAlignment = Alignment.Top,
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Box(
                    modifier = Modifier
                        .size(38.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .background(c.emerald.copy(alpha = 0.14f)),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(
                        imageVector = Icons.Rounded.Shield,
                        contentDescription = null,
                        tint = c.emerald,
                        modifier = Modifier.size(20.dp),
                    )
                }
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(
                            imageVector = Icons.Rounded.Lock,
                            contentDescription = null,
                            tint = c.emerald,
                            modifier = Modifier.size(14.dp),
                        )
                        Spacer(Modifier.width(4.dp))
                        Text(
                            text = "Permanent Safety Promise",
                            color = c.textPrimary,
                            fontSize = 14.sp,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                    Text(
                        text = "• Your funds stay in YOUR Deriv account — zero withdrawal access.\n• Every trade has an automatic Safety Stop (max 1% risk).\n• Daily Safety Shield stops at 3% loss; Emergency Shield locks at 10%.",
                        color = c.textMuted,
                        fontSize = 12.sp,
                        lineHeight = 18.sp,
                    )
                }
            }
        }
    }
}

@Composable
fun ThemeModePillGroup(
    current: ThemeMode,
    onSelect: (ThemeMode) -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = LocalBrandColors.current
    Row(
        modifier = modifier
            .clip(RoundedCornerShape(5.dp))
            .background(c.bg)
            .border(1.dp, c.border, RoundedCornerShape(5.dp))
            .padding(2.dp),
        horizontalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        listOf(
            Triple(ThemeMode.AUTO, Icons.Rounded.BrightnessAuto, "Auto"),
            Triple(ThemeMode.LIGHT, Icons.Rounded.LightMode, "Light"),
            Triple(ThemeMode.DARK, Icons.Rounded.DarkMode, "Dark"),
        ).forEach { (mode, icon, label) ->
            val selected = current == mode
            Row(
                modifier = Modifier
                    .weight(1f, fill = false)
                    .clip(RoundedCornerShape(4.dp))
                    .background(if (selected) c.mt5Blue else Color.Transparent)
                    .clickable { onSelect(mode) }
                    .padding(horizontal = 8.dp, vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Icon(
                    imageVector = icon,
                    contentDescription = label,
                    tint = if (selected) Color.White else c.textMuted,
                    modifier = Modifier.size(14.dp),
                )
                Text(
                    text = label,
                    color = if (selected) Color.White else c.textMuted,
                    fontSize = 11.sp,
                    fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                )
            }
        }
    }
}

@Composable
private fun AuthSegmentButton(
    label: String,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = LocalBrandColors.current
    Box(
        modifier = modifier
            .clip(RoundedCornerShape(4.dp))
            .background(if (selected) c.mt5Blue else Color.Transparent)
            .clickable { onClick() }
            .padding(vertical = 9.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text = label,
            color = if (selected) Color.White else c.textMuted,
            fontSize = 13.sp,
            fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
        )
    }
}

@Composable
fun RiskOptionCard(
    title: String,
    pctText: String,
    subtitle: String,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = LocalBrandColors.current
    Column(
        modifier = modifier
            .clip(RoundedCornerShape(5.dp))
            .background(if (selected) c.mt5Blue.copy(alpha = 0.14f) else c.surface)
            .border(
                width = if (selected) 1.5.dp else 1.dp,
                color = if (selected) c.mt5Blue else c.border,
                shape = RoundedCornerShape(5.dp),
            )
            .clickable { onClick() }
            .padding(10.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            text = title,
            color = if (selected) c.mt5Blue else c.textPrimary,
            fontSize = 12.sp,
            fontWeight = FontWeight.Bold,
        )
        Text(
            text = pctText,
            color = c.textPrimary,
            fontSize = 15.sp,
            fontWeight = FontWeight.ExtraBold,
        )
        Text(
            text = subtitle,
            color = c.textMuted,
            fontSize = 10.sp,
        )
    }
}

@Preview(name = "Auth Dark", showBackground = true, widthDp = 390, heightDp = 780)
@Composable
private fun AuthScreenDarkPreview() {
    TradeAnalyzerTheme(ThemeMode.DARK) {
        AuthScreen(
            state = AppUiState(initializing = false, hasOwner = true),
            onSetTheme = {},
            onSetupOwner = { _, _, _ -> },
            onLogin = { _, _ -> },
            onRegisterFriend = { _, _, _, _, _, _, _, _ -> },
            onRetryConnect = {},
        )
    }
}

@Preview(name = "Auth Light", showBackground = true, widthDp = 390, heightDp = 780)
@Composable
private fun AuthScreenLightPreview() {
    TradeAnalyzerTheme(ThemeMode.LIGHT) {
        AuthScreen(
            state = AppUiState(initializing = false, hasOwner = true),
            onSetTheme = {},
            onSetupOwner = { _, _, _ -> },
            onLogin = { _, _ -> },
            onRegisterFriend = { _, _, _, _, _, _, _, _ -> },
            onRetryConnect = {},
        )
    }
}
