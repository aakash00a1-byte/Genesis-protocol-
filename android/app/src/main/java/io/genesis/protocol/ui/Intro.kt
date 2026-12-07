package io.genesis.protocol.ui

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay

/**
 * The app opens on its own mark: a ring drawing itself, the G, three satellites.
 *
 * It is an in-app overlay rather than a bitmap splash so it costs no asset, and
 * it ends on its own after ~1.6s - it never blocks a slow network or a retry.
 */
@Composable
fun WithGenesisIntro(content: @Composable () -> Unit) {
    var finished by remember { mutableStateOf(false) }
    Box(modifier = Modifier.fillMaxSize()) {
        content()
        if (!finished) {
            GenesisIntro(onDone = { finished = true })
        }
    }
}

@Composable
fun GenesisIntro(onDone: () -> Unit) {
    val context = LocalContext.current
    var visible by remember { mutableStateOf(true) }
    val alpha by animateFloatAsState(
        targetValue = if (visible) 1f else 0f,
        animationSpec = tween(durationMillis = 480),
        label = "intro-alpha",
    )
    val transition = rememberInfiniteTransition(label = "intro-spin")
    val spin by transition.animateFloat(
        initialValue = 0f,
        targetValue = 360f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 4200, easing = LinearEasing),
            repeatMode = RepeatMode.Restart,
        ),
        label = "intro-angle",
    )

    LaunchedEffect(Unit) {
        GenesisSoundEngine.playAwakening(context)
        delay(1500)
        visible = false
        delay(520)
        onDone()
    }

    if (alpha <= 0.01f) return

    Box(
        modifier = Modifier
            .fillMaxSize()
            .graphicsLayer { this.alpha = alpha }
            .background(GenesisPalette.Background),
        contentAlignment = Alignment.Center,
    ) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            GenesisMark(spin = spin, sizeDp = 132)
            Spacer(modifier = Modifier.height(20.dp))
            Text(
                text = "GENESIS",
                color = GenesisPalette.OnBackground,
                fontSize = 15.sp,
                fontWeight = FontWeight.SemiBold,
                letterSpacing = 9.sp,
            )
            Spacer(modifier = Modifier.height(6.dp))
            Text(
                text = "OBSERVATORY",
                color = GenesisPalette.OnSurfaceMuted,
                fontSize = 9.sp,
                letterSpacing = 4.sp,
            )
        }
    }
}

/** The mark itself: orbit, G, satellites. Reused by the intro and by headers. */
@Composable
fun GenesisMark(spin: Float, sizeDp: Int = 96) {
    Canvas(modifier = Modifier.size(sizeDp.dp)) {
        val centre = Offset(size.width / 2f, size.height / 2f)
        val outer = size.minDimension * 0.46f
        val inner = size.minDimension * 0.30f

        drawCircle(
            brush = Brush.radialGradient(
                colors = listOf(
                    GenesisPalette.Primary.copy(alpha = 0.30f),
                    GenesisPalette.Primary.copy(alpha = 0f),
                ),
                center = centre,
                radius = outer * 1.5f,
            ),
            radius = outer * 1.5f,
            center = centre,
        )

        rotate(degrees = spin, pivot = centre) {
            drawArc(
                brush = Brush.sweepGradient(
                    colors = listOf(
                        GenesisPalette.Primary,
                        GenesisPalette.Primary.copy(alpha = 0.05f),
                        Color_22D3EE,
                        GenesisPalette.Primary,
                    ),
                    center = centre,
                ),
                startAngle = 0f,
                sweepAngle = 320f,
                useCenter = false,
                topLeft = Offset(centre.x - outer, centre.y - outer),
                size = androidx.compose.ui.geometry.Size(outer * 2f, outer * 2f),
                style = Stroke(width = size.minDimension * 0.018f, cap = StrokeCap.Round),
            )
            drawCircle(
                color = GenesisPalette.Accent,
                radius = size.minDimension * 0.035f,
                center = Offset(centre.x, centre.y - outer),
            )
            drawCircle(
                color = Color_22D3EE,
                radius = size.minDimension * 0.026f,
                center = Offset(centre.x + outer * 0.87f, centre.y + outer * 0.5f),
            )
        }

        drawArc(
            color = GenesisPalette.OnBackground,
            startAngle = 315f,
            sweepAngle = 270f,
            useCenter = false,
            topLeft = Offset(centre.x - inner, centre.y - inner),
            size = androidx.compose.ui.geometry.Size(inner * 2f, inner * 2f),
            style = Stroke(width = size.minDimension * 0.055f, cap = StrokeCap.Round),
        )
        drawLine(
            color = GenesisPalette.OnBackground,
            start = Offset(centre.x + inner * 0.35f, centre.y),
            end = Offset(centre.x + inner * 1.05f, centre.y),
            strokeWidth = size.minDimension * 0.055f,
            cap = StrokeCap.Round,
        )
    }
}

private val Color_22D3EE = androidx.compose.ui.graphics.Color(0xFF22D3EE)
