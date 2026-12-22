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
    val sectionBg: Color,
    val border: Color,
    val textPrimary: Color,
    val textMuted: Color,
    val mt5Blue: Color,
    val mt5Red: Color,
    val mt5Green: Color,
    val emerald: Color,
    val cyan: Color,
    val coral: Color,
    val amber: Color,
    val isDark: Boolean,
)

val DarkBrandColors = BrandColors(
    bg = Color(0xFF0B0E11),
    surface = Color(0xFF131722),
    surfaceElevated = Color(0xFF1B202C),
    sectionBg = Color(0xFF151A26),
    border = Color(0xFF232A38),
    textPrimary = Color(0xFFEAECEF),
    textMuted = Color(0xFF848E9C),
    mt5Blue = Color(0xFF2979FF),
    mt5Red = Color(0xFFF23645),
    mt5Green = Color(0xFF26A69A),
    emerald = Color(0xFF26A69A),
    cyan = Color(0xFF2979FF),
    coral = Color(0xFFF23645),
    amber = Color(0xFFF59E0B),
    isDark = true,
)

val LightBrandColors = BrandColors(
    bg = Color(0xFFFFFFFF),
    surface = Color(0xFFF7F8FA),
    surfaceElevated = Color(0xFFEEF1F6),
    sectionBg = Color(0xFFF3F5F8),
    border = Color(0xFFE1E5EC),
    textPrimary = Color(0xFF111827),
    textMuted = Color(0xFF6B7280),
    mt5Blue = Color(0xFF1A73E8),
    mt5Red = Color(0xFFE53935),
    mt5Green = Color(0xFF089981),
    emerald = Color(0xFF089981),
    cyan = Color(0xFF1A73E8),
    coral = Color(0xFFE53935),
    amber = Color(0xFFD97706),
    isDark = false,
)

val LocalBrandColors = staticCompositionLocalOf { DarkBrandColors }

private val DarkMaterialScheme = darkColorScheme(
    primary = Color(0xFF2979FF),
    onPrimary = Color.White,
    secondary = Color(0xFF26A69A),
    onSecondary = Color.White,
    error = Color(0xFFF23645),
    onError = Color.White,
    background = Color(0xFF0B0E11),
    onBackground = Color(0xFFEAECEF),
    surface = Color(0xFF131722),
    onSurface = Color(0xFFEAECEF),
    surfaceVariant = Color(0xFF1B202C),
    onSurfaceVariant = Color(0xFF848E9C),
    outline = Color(0xFF232A38),
)

private val LightMaterialScheme = lightColorScheme(
    primary = Color(0xFF1A73E8),
    onPrimary = Color.White,
    secondary = Color(0xFF089981),
    onSecondary = Color.White,
    error = Color(0xFFE53935),
    onError = Color.White,
    background = Color(0xFFFFFFFF),
    onBackground = Color(0xFF111827),
    surface = Color(0xFFF7F8FA),
    onSurface = Color(0xFF111827),
    surfaceVariant = Color(0xFFEEF1F6),
    onSurfaceVariant = Color(0xFF6B7280),
    outline = Color(0xFFE1E5EC),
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
