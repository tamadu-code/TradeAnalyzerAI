package com.tradeanalyzer.app.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color

enum class ThemeMode(val label: String) {
    AUTO("Auto"),
    LIGHT("Light"),
    DARK("Dark"),
}

data class BrandColors(
    val bg: Color,
    val surface: Color,
    val surfaceElevated: Color,
    val border: Color,
    val textPrimary: Color,
    val textMuted: Color,
    val emerald: Color,
    val cyan: Color,
    val coral: Color,
    val amber: Color,
    val isDark: Boolean,
)

val DarkBrandColors = BrandColors(
    bg = Color(0xFF0B0E14),
    surface = Color(0xFF131822),
    surfaceElevated = Color(0xFF1A2230),
    border = Color(0xFF1F2937),
    textPrimary = Color(0xFFF1F5F9),
    textMuted = Color(0xFF94A3B8),
    emerald = Color(0xFF10B981),
    cyan = Color(0xFF06B6D4),
    coral = Color(0xFFEF4444),
    amber = Color(0xFFF59E0B),
    isDark = true,
)

val LightBrandColors = BrandColors(
    bg = Color(0xFFF8FAFC),
    surface = Color(0xFFFFFFFF),
    surfaceElevated = Color(0xFFF1F5F9),
    border = Color(0xFFE2E8F0),
    textPrimary = Color(0xFF0F172A),
    textMuted = Color(0xFF64748B),
    emerald = Color(0xFF059669),
    cyan = Color(0xFF0891B2),
    coral = Color(0xFFDC2626),
    amber = Color(0xFFD97706),
    isDark = false,
)

val LocalBrandColors = staticCompositionLocalOf { DarkBrandColors }

private val DarkMaterialScheme = darkColorScheme(
    primary = Color(0xFF06B6D4),
    onPrimary = Color(0xFF041318),
    secondary = Color(0xFF10B981),
    onSecondary = Color(0xFF05130D),
    error = Color(0xFFEF4444),
    onError = Color.White,
    background = Color(0xFF0B0E14),
    onBackground = Color(0xFFF1F5F9),
    surface = Color(0xFF131822),
    onSurface = Color(0xFFF1F5F9),
    surfaceVariant = Color(0xFF1A2230),
    onSurfaceVariant = Color(0xFF94A3B8),
    outline = Color(0xFF1F2937),
)

private val LightMaterialScheme = lightColorScheme(
    primary = Color(0xFF0891B2),
    onPrimary = Color.White,
    secondary = Color(0xFF059669),
    onSecondary = Color.White,
    error = Color(0xFFDC2626),
    onError = Color.White,
    background = Color(0xFFF8FAFC),
    onBackground = Color(0xFF0F172A),
    surface = Color(0xFFFFFFFF),
    onSurface = Color(0xFF0F172A),
    surfaceVariant = Color(0xFFF1F5F9),
    onSurfaceVariant = Color(0xFF64748B),
    outline = Color(0xFFE2E8F0),
)

@Composable
fun TradeAnalyzerTheme(
    themeMode: ThemeMode = ThemeMode.AUTO,
    content: @Composable () -> Unit,
) {
    val useDark = when (themeMode) {
        ThemeMode.AUTO -> isSystemInDarkTheme()
        ThemeMode.DARK -> true
        ThemeMode.LIGHT -> false
    }
    val brand = if (useDark) DarkBrandColors else LightBrandColors
    val scheme = if (useDark) DarkMaterialScheme else LightMaterialScheme

    CompositionLocalProvider(LocalBrandColors provides brand) {
        MaterialTheme(
            colorScheme = scheme,
            content = content,
        )
    }
}
