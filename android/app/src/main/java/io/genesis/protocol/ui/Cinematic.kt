package io.genesis.protocol.ui

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.unit.dp
import kotlin.math.abs
import kotlin.math.sin

/**
 * The cinematic backdrop, drawn rather than shipped as an image.
 *
 * Three blurred fields drift behind everything and a particle lattice drifts
 * over them. Drawing it costs one Canvas per frame and no asset size, which is
 * the whole reason the APK stays small: depth comes from math, not megabytes.
 *
 * Deterministic on purpose - the same index always seeds the same particle, so
 * a recomposition does not reshuffle the field.
 */
@Composable
fun CinematicBackdrop(modifier: Modifier = Modifier) {
    val transition = rememberInfiniteTransition(label = "cinematic")
    val drift by transition.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 60_000, easing = LinearEasing),
            repeatMode = RepeatMode.Restart,
        ),
        label = "drift",
    )

    Canvas(modifier = modifier.fillMaxSize()) {
        drawAurora(drift)
        drawLattice(drift)
    }
}

private fun DrawScope.drawAurora(drift: Float) {
    val w = size.width
    val h = size.height
    val orbit = drift * 6.28318f

    fun field(cx: Float, cy: Float, radius: Float, color: Color, alpha: Float) {
        drawCircle(
            brush = Brush.radialGradient(
                colors = listOf(color.copy(alpha = alpha), Color.Transparent),
                center = Offset(cx, cy),
                radius = radius,
            ),
            radius = radius,
            center = Offset(cx, cy),
        )
    }

    field(
        cx = w * (0.28f + 0.05f * sin(orbit)),
        cy = h * (0.18f + 0.04f * sin(orbit * 0.7f)),
        radius = w * 0.95f,
        color = GenesisPalette.Primary,
        alpha = 0.16f,
    )
    field(
        cx = w * (0.78f + 0.04f * sin(orbit * 0.6f + 2f)),
        cy = h * (0.78f + 0.05f * sin(orbit * 0.9f)),
        radius = w * 0.85f,
        color = Color(0xFF22D3EE),
        alpha = 0.10f,
    )
    field(
        cx = w * (0.55f + 0.06f * sin(orbit * 0.4f + 4f)),
        cy = h * 0.45f,
        radius = w * 0.45f,
        color = GenesisPalette.Accent,
        alpha = 0.05f,
    )
}

private fun DrawScope.drawLattice(drift: Float) {
    val count = 46
    val w = size.width
    val h = size.height
    val points = ArrayList<Offset>(count)

    for (index in 0 until count) {
        val seedX = abs(sin(index * 12.9898f) * 43758.5453f) % 1f
        val seedY = abs(sin(index * 78.233f) * 12345.6789f) % 1f
        val speed = 0.35f + (index % 5) * 0.12f
        val x = seedX * w
        val y = ((seedY + drift * speed) % 1f) * h
        points.add(Offset(x, y))
        drawCircle(
            color = Color(0xFFF5F3FF).copy(alpha = 0.32f),
            radius = 1.6f + (index % 3) * 0.5f,
            center = Offset(x, y),
        )
    }

    val maxDistance = w * 0.18f
    val maxDistanceSq = maxDistance * maxDistance
    var links = 0
    for (a in 0 until points.size) {
        for (b in a + 1 until points.size) {
            if (links >= 60) break
            val dx = points[a].x - points[b].x
            val dy = points[a].y - points[b].y
            val distanceSq = dx * dx + dy * dy
            if (distanceSq < maxDistanceSq) {
                val alpha = 0.10f * (1f - distanceSq / maxDistanceSq)
                drawLine(
                    color = GenesisPalette.Primary.copy(alpha = alpha),
                    start = points[a],
                    end = points[b],
                    strokeWidth = 0.7f,
                )
                links += 1
            }
        }
    }
}

/** A glass surface: the same language the web layer uses, drawn in Compose. */
fun Modifier.cinematicSurface(corner: Int = 18): Modifier = this
    .clip(RoundedCornerShape(corner.dp))
    .background(
        Brush.verticalGradient(
            listOf(
                GenesisPalette.SurfaceContainer.copy(alpha = 0.92f),
                GenesisPalette.Surface.copy(alpha = 0.82f),
            ),
        ),
    )
    .border(
        width = 1.dp,
        brush = Brush.linearGradient(
            listOf(
                GenesisPalette.Primary.copy(alpha = 0.34f),
                GenesisPalette.Primary.copy(alpha = 0.06f),
                Color(0xFF22D3EE).copy(alpha = 0.18f),
            ),
        ),
        shape = RoundedCornerShape(corner.dp),
    )

/** A screen body that floats above the backdrop instead of covering it. */
@Composable
fun CinematicScaffold(
    modifier: Modifier = Modifier,
    content: @Composable () -> Unit,
) {
    Box(modifier = modifier.fillMaxSize()) {
        CinematicBackdrop()
        Box(modifier = Modifier.fillMaxSize()) { content() }
    }
}
