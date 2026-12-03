package io.genesis.protocol.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

/**
 * OpenHands-inspired dark palette: near-black surfaces, violet as the action
 * colour, warm yellow as the accent. There is no light scheme on purpose - the
 * owner asked for an all-black UI.
 */
object GenesisPalette {
    val Background = Color(0xFF08070B)
    val Surface = Color(0xFF12101A)
    val SurfaceHigh = Color(0xFF1A1724)
    val Border = Color(0xFF2A2438)

    val Purple = Color(0xFFA855F7)
    val PurpleDeep = Color(0xFF7C3AED)
    val PurpleSoft = Color(0xFFC4B5FD)

    val Yellow = Color(0xFFFFE165)
    val YellowDim = Color(0xFF99873C)

    val Text = Color(0xFFF5F3FF)
    val TextMuted = Color(0xFFA79FB8)
    val Danger = Color(0xFFFF6B6B)
    val OnPurple = Color(0xFF14061F)
}

private val Scheme = darkColorScheme(
    primary = GenesisPalette.Purple,
    onPrimary = GenesisPalette.OnPurple,
    primaryContainer = GenesisPalette.PurpleDeep,
    onPrimaryContainer = GenesisPalette.Text,
    secondary = GenesisPalette.Yellow,
    onSecondary = GenesisPalette.Background,
    background = GenesisPalette.Background,
    onBackground = GenesisPalette.Text,
    surface = GenesisPalette.Surface,
    onSurface = GenesisPalette.Text,
    surfaceVariant = GenesisPalette.SurfaceHigh,
    onSurfaceVariant = GenesisPalette.TextMuted,
    outline = GenesisPalette.Border,
    error = GenesisPalette.Danger,
    onError = GenesisPalette.Background,
)

private val GenesisTypography = Typography(
    headlineMedium = TextStyle(
        fontFamily = FontFamily.Default,
        fontWeight = FontWeight.Bold,
        fontSize = 30.sp,
        letterSpacing = 2.sp,
        color = GenesisPalette.Text,
    ),
    titleMedium = TextStyle(
        fontFamily = FontFamily.Default,
        fontWeight = FontWeight.SemiBold,
        fontSize = 16.sp,
        letterSpacing = 0.2.sp,
    ),
    bodyMedium = TextStyle(fontSize = 15.sp, lineHeight = 22.sp),
    bodySmall = TextStyle(fontSize = 13.sp, lineHeight = 18.sp),
    labelSmall = TextStyle(
        fontWeight = FontWeight.SemiBold,
        fontSize = 11.sp,
        letterSpacing = 1.4.sp,
    ),
)

/** Monospace style for server values - data should not look like prose. */
val MonoValue = TextStyle(
    fontFamily = FontFamily.Monospace,
    fontSize = 12.sp,
    color = GenesisPalette.Text,
)

@Composable
fun GenesisTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = Scheme, typography = GenesisTypography, content = content)
}
