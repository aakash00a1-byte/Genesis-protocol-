package io.genesis.protocol.ui

import android.graphics.RuntimeShader
import android.os.Build
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ShaderBrush
import androidx.compose.ui.graphics.drawscope.drawRect

/**
 * The hero field, on the GPU where the device can do it.
 *
 * AGSL needs Android 13 (API 33). Below that - and if the shader ever fails to
 * compile - this falls straight back to [CinematicBackdrop], which draws the
 * same idea on the CPU. A shader is a bonus, never a requirement.
 */
@Composable
fun ShaderHero(modifier: Modifier = Modifier) {
    if (Build.VERSION.SDK_INT >= 33) {
        ShaderHeroField(modifier)
    } else {
        CinematicBackdrop(modifier)
    }
}

@Composable
private fun ShaderHeroField(modifier: Modifier = Modifier) {
    val shader = remember { compileHeroShader() }
    if (shader == null) {
        CinematicBackdrop(modifier)
        return
    }

    val transition = rememberInfiniteTransition(label = "hero-field")
    val time by transition.animateFloat(
        initialValue = 0f,
        targetValue = 240f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 240_000, easing = LinearEasing),
            repeatMode = RepeatMode.Restart,
        ),
        label = "hero-time",
    )

    Canvas(modifier = modifier) {
        shader.setFloatUniform("uSize", size.width, size.height)
        shader.setFloatUniform("uTime", time)
        drawRect(brush = ShaderBrush(shader))
    }
}

private fun compileHeroShader(): RuntimeShader? {
    if (Build.VERSION.SDK_INT < 33) return null
    return runCatching { RuntimeShader(HERO_AGSL) }.getOrNull()
}

/**
 * One field, three ideas: a travelling interference ring, a violet core glow,
 * and a cyan horizon. Kept small on purpose - a shader that fails to compile
 * would be a crash, so the simpler it is the safer it is.
 */
private const val HERO_AGSL = """
uniform float2 uSize;
uniform float uTime;

half4 main(float2 fragCoord) {
    float w = max(uSize.x, 1.0);
    float h = max(uSize.y, 1.0);
    float2 uv = float2(fragCoord.x / w, fragCoord.y / h);
    float2 p = uv - float2(0.5, 0.48);
    float r = length(p);

    float wave = 0.5 + 0.5 * sin(r * 21.0 - uTime * 0.85);
    float3 violet = float3(0.659, 0.333, 0.969);
    float3 cyan = float3(0.133, 0.827, 0.933);

    float3 col = mix(violet, cyan, smoothstep(0.15, 0.95, wave * (1.0 - r)));
    col = col * 0.40 + float3(0.031, 0.027, 0.043);
    col = col + violet * exp(-3.4 * r) * 0.55;
    col = col + cyan * exp(-11.0 * abs(p.x)) * 0.07;

    float vignette = smoothstep(1.15, 0.25, r);
    return half4(half3(col * vignette), 1.0);
}
"""
