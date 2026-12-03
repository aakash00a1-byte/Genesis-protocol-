package io.genesis.protocol.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.genesis.protocol.R

/**
 * Tokens from the approved Stitch design system
 * (stitch_genesis_ai_control_center/genesis_design_system.md).
 * Cinematic scientific dark UI: obsidian void, violet surfaces, purple and
 * golden-yellow illumination. Dark only - there is no light scheme on purpose.
 */
object GenesisPalette {
    val Background = Color(0xFF08070B)
    val OnBackground = Color(0xFFF5F3FF)
    val Surface = Color(0xFF12101A)
    val OnSurface = Color(0xFFF5F3FF)
    val OnSurfaceMuted = Color(0xFFA79FB8)
    val SurfaceContainer = Color(0xFF1A1724)
    val OnSurfaceContainer = Color(0xFFF5F3FF)
    val SurfaceContainerHigh = Color(0xFF242033)
    val OnSurfaceContainerHigh = Color(0xFFF5F3FF)

    val Primary = Color(0xFFA855F7)
    val OnPrimary = Color(0xFF08070B)
    val PrimaryDeep = Color(0xFF7C3AED)
    val OnPrimaryDeep = Color(0xFFF5F3FF)
    val PrimaryContainer = Color(0xFF2C0051)
    val OnPrimaryContainer = Color(0xFFF5F3FF)

    val Accent = Color(0xFFFFE165)
    val OnAccent = Color(0xFF08070B)
    val AccentContainer = Color(0xFF3A3000)
    val OnAccentContainer = Color(0xFFFFE165)

    val Outline = Color(0xFF4D4354)
    val OutlineVariant = Color(0xFF2C263B)

    val Success = Color(0xFF34D399)
    val OnSuccess = Color(0xFF08070B)
    val SuccessContainer = Color(0xFF0D2B22)
    val OnSuccessContainer = Color(0xFF6EE7B7)

    val Warning = Color(0xFFFFE165)
    val OnWarning = Color(0xFF08070B)
    val WarningContainer = Color(0xFF3A3000)
    val OnWarningContainer = Color(0xFFFFE165)

    val Error = Color(0xFFFF5449)
    val OnError = Color(0xFF08070B)
    val ErrorContainer = Color(0xFF410002)
    val OnErrorContainer = Color(0xFFFFB4AB)
}

private val AlbertSans = FontFamily(
    Font(R.font.albert_sans, FontWeight.Normal),
    Font(R.font.albert_sans, FontWeight.SemiBold),
    Font(R.font.albert_sans, FontWeight.Bold),
)

private val Commissioner = FontFamily(
    Font(R.font.commissioner, FontWeight.Normal),
    Font(R.font.commissioner, FontWeight.Medium),
    Font(R.font.commissioner, FontWeight.SemiBold),
)

private val SourceCodePro = FontFamily(
    Font(R.font.source_code_pro, FontWeight.Normal),
    Font(R.font.source_code_pro, FontWeight.Medium),
)

/** The three-font scientific pairing from the design system. */
object GenesisType {
    val DisplayLg = TextStyle(fontFamily = AlbertSans, fontSize = 36.sp, fontWeight = FontWeight.Bold, lineHeight = 42.sp, letterSpacing = (-0.75).sp)
    val DisplayMobile = TextStyle(fontFamily = AlbertSans, fontSize = 28.sp, fontWeight = FontWeight.Bold, lineHeight = 34.sp, letterSpacing = (-0.5).sp)
    val HeadlineLg = TextStyle(fontFamily = AlbertSans, fontSize = 24.sp, fontWeight = FontWeight.SemiBold, lineHeight = 30.sp, letterSpacing = (-0.35).sp)
    val HeadlineMd = TextStyle(fontFamily = AlbertSans, fontSize = 20.sp, fontWeight = FontWeight.SemiBold, lineHeight = 26.sp, letterSpacing = (-0.2).sp)
    val TitleMd = TextStyle(fontFamily = AlbertSans, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, lineHeight = 22.sp)
    val BodyLg = TextStyle(fontFamily = Commissioner, fontSize = 16.sp, fontWeight = FontWeight.Normal, lineHeight = 24.sp)
    val BodyMd = TextStyle(fontFamily = Commissioner, fontSize = 14.sp, fontWeight = FontWeight.Normal, lineHeight = 20.sp)
    val LabelLg = TextStyle(fontFamily = Commissioner, fontSize = 14.sp, fontWeight = FontWeight.SemiBold, lineHeight = 18.sp, letterSpacing = 0.1.sp)
    val LabelSm = TextStyle(fontFamily = Commissioner, fontSize = 12.sp, fontWeight = FontWeight.Medium, lineHeight = 16.sp, letterSpacing = 0.2.sp)
    val MonoMd = TextStyle(fontFamily = SourceCodePro, fontSize = 13.sp, fontWeight = FontWeight.Medium, lineHeight = 18.sp)
    val MonoSm = TextStyle(fontFamily = SourceCodePro, fontSize = 12.sp, fontWeight = FontWeight.Medium, lineHeight = 16.sp, letterSpacing = 0.2.sp)
}

private val GenesisColors = darkColorScheme(
    primary = GenesisPalette.Primary,
    onPrimary = GenesisPalette.OnPrimary,
    primaryContainer = GenesisPalette.PrimaryContainer,
    onPrimaryContainer = GenesisPalette.OnPrimaryDeep,
    secondary = GenesisPalette.Accent,
    onSecondary = GenesisPalette.OnAccent,
    secondaryContainer = GenesisPalette.AccentContainer,
    onSecondaryContainer = GenesisPalette.Accent,
    background = GenesisPalette.Background,
    onBackground = GenesisPalette.OnBackground,
    surface = GenesisPalette.Surface,
    onSurface = GenesisPalette.OnSurface,
    surfaceVariant = GenesisPalette.SurfaceContainer,
    onSurfaceVariant = GenesisPalette.OnSurfaceMuted,
    outline = GenesisPalette.Outline,
    outlineVariant = GenesisPalette.OutlineVariant,
    error = GenesisPalette.Error,
    onError = GenesisPalette.OnError,
    errorContainer = GenesisPalette.ErrorContainer,
    onErrorContainer = GenesisPalette.OnErrorContainer,
)

private val GenesisShapes = Shapes(
    extraSmall = RoundedCornerShape(6.dp),
    small = RoundedCornerShape(8.dp),
    medium = RoundedCornerShape(12.dp),
    large = RoundedCornerShape(16.dp),
    extraLarge = RoundedCornerShape(20.dp),
)

@Composable
fun GenesisTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = GenesisColors,
        shapes = GenesisShapes,
        typography = Typography(
            headlineMedium = GenesisType.HeadlineMd,
            headlineSmall = GenesisType.HeadlineLg,
            titleMedium = GenesisType.TitleMd,
            bodyLarge = GenesisType.BodyLg,
            bodyMedium = GenesisType.BodyMd,
            labelLarge = GenesisType.LabelLg,
            labelSmall = GenesisType.LabelSm,
        ),
        content = {
            Box(modifier = Modifier.fillMaxSize().background(GenesisPalette.Background)) {
                CinematicBackdrop()
                content()
            }
        },
    )
}
