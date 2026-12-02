package io.genesis.protocol.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val Accent = Color(0xFF4ADE80)
private val DarkBackground = Color(0xFF0B0F14)
private val DarkSurface = Color(0xFF141A21)

private val DarkScheme = darkColorScheme(
    primary = Accent,
    onPrimary = Color(0xFF04160B),
    background = DarkBackground,
    onBackground = Color(0xFFE6EDF3),
    surface = DarkSurface,
    onSurface = Color(0xFFE6EDF3),
    surfaceVariant = Color(0xFF1D242D),
    onSurfaceVariant = Color(0xFF9FB0C0),
)

private val LightScheme = lightColorScheme(
    primary = Color(0xFF12864A),
    background = Color(0xFFF7F9FB),
    surface = Color.White,
)

@Composable
fun GenesisTheme(useDark: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = if (useDark) DarkScheme else LightScheme, content = content)
}
