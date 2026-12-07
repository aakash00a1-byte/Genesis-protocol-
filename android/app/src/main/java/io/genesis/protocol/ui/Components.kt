package io.genesis.protocol.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.ArrowBack
import androidx.compose.material.icons.filled.Build
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Email
import androidx.compose.material.icons.filled.Face
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.List
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.Person
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Send
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Share
import androidx.compose.material.icons.filled.Star
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.genesis.protocol.ApiResult
import org.json.JSONArray
import org.json.JSONObject

enum class Tone { PRIMARY, ACCENT, SUCCESS, WARNING, ERROR, MUTED }

data class ToneStyle(val fg: Color, val bg: Color, val border: Color)

fun toneStyle(tone: Tone): ToneStyle = when (tone) {
    Tone.PRIMARY -> ToneStyle(GenesisPalette.Primary, GenesisPalette.PrimaryContainer, GenesisPalette.PrimaryDeep)
    Tone.ACCENT -> ToneStyle(GenesisPalette.Accent, GenesisPalette.AccentContainer, GenesisPalette.Accent)
    Tone.SUCCESS -> ToneStyle(GenesisPalette.OnSuccessContainer, GenesisPalette.SuccessContainer, GenesisPalette.Success)
    Tone.WARNING -> ToneStyle(GenesisPalette.Warning, GenesisPalette.WarningContainer, GenesisPalette.Warning)
    Tone.ERROR -> ToneStyle(GenesisPalette.OnErrorContainer, GenesisPalette.ErrorContainer, GenesisPalette.Error)
    Tone.MUTED -> ToneStyle(GenesisPalette.OnSurfaceMuted, GenesisPalette.SurfaceContainer, GenesisPalette.Outline)
}

fun provenanceTone(label: String): Tone = when (label.trim().uppercase()) {
    "LIVE", "VERIFIED", "INDEPENDENTLY VERIFIED", "ACTIVE", "ONLINE", "OK", "SUCCESS", "PASS", "CONNECTED" -> Tone.SUCCESS
    "HYPOTHESIS", "PENDING", "DEGRADED" -> Tone.ACCENT
    "SIMULATION", "SIMULATION RESULT", "RUNNING", "AUDITING", "IN PROGRESS" -> Tone.PRIMARY
    "UNAVAILABLE", "UNAVAIL", "FAILED", "OFFLINE", "ERROR", "BLOCKED", "STALLED", "UNRESOLVED" -> Tone.ERROR
    else -> Tone.MUTED
}

enum class Glyph {
    CONTROL, AUTONOMY, RESEARCH, SANGH, CONSOLE, HOME, DISCOVER, ASK, COLLABORATE, LIBRARY,
    MISSION, EVIDENCE, USERS, HEALTH, MEMORY, PROFILE, SHIELD, BACK, CHEVRON, STAR, WARNING, INFO,
    ADD, DELETE, REFRESH, SEND, LOCK, NOTIFICATIONS, PERSON, SETTINGS, FACE,
}

fun glyphVector(glyph: Glyph): ImageVector = when (glyph) {
    Glyph.CONTROL -> Icons.Filled.Home
    Glyph.AUTONOMY -> Icons.Filled.Refresh
    Glyph.RESEARCH -> Icons.Filled.Search
    Glyph.SANGH -> Icons.Filled.Face
    Glyph.CONSOLE -> Icons.Filled.Send
    Glyph.HOME -> Icons.Filled.Home
    Glyph.DISCOVER -> Icons.Filled.Search
    Glyph.ASK -> Icons.Filled.Email
    Glyph.COLLABORATE -> Icons.Filled.Share
    Glyph.LIBRARY -> Icons.Filled.List
    Glyph.MISSION -> Icons.Filled.Star
    Glyph.EVIDENCE -> Icons.Filled.CheckCircle
    Glyph.USERS -> Icons.Filled.Person
    Glyph.HEALTH -> Icons.Filled.Build
    Glyph.MEMORY -> Icons.Filled.Star
    Glyph.PROFILE -> Icons.Filled.Settings
    Glyph.SHIELD -> Icons.Filled.Lock
    Glyph.BACK -> Icons.Filled.ArrowBack
    Glyph.CHEVRON -> Icons.Filled.KeyboardArrowRight
    Glyph.STAR -> Icons.Filled.Star
    Glyph.WARNING -> Icons.Filled.Warning
    Glyph.INFO -> Icons.Filled.Info
    Glyph.ADD -> Icons.Filled.Add
    Glyph.DELETE -> Icons.Filled.Delete
    Glyph.REFRESH -> Icons.Filled.Refresh
    Glyph.SEND -> Icons.Filled.Send
    Glyph.LOCK -> Icons.Filled.Lock
    Glyph.NOTIFICATIONS -> Icons.Filled.Notifications
    Glyph.PERSON -> Icons.Filled.Person
    Glyph.SETTINGS -> Icons.Filled.Settings
    Glyph.FACE -> Icons.Filled.Face
}

@Composable
fun Tag(text: String, tone: Tone = Tone.MUTED, modifier: Modifier = Modifier) {
    val style = toneStyle(tone)
    Text(
        text = text.uppercase(),
        style = GenesisType.MonoSm,
        color = style.fg,
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
        modifier = modifier
            .background(style.bg, RoundedCornerShape(999.dp))
            .border(1.dp, style.border, RoundedCornerShape(999.dp))
            .padding(horizontal = 8.dp, vertical = 3.dp),
    )
}

@Composable
fun IconTile(glyph: Glyph, tone: Tone = Tone.PRIMARY, size: Dp = 32.dp) {
    val style = toneStyle(tone)
    Box(
        modifier = Modifier
            .size(size)
            .background(style.bg, RoundedCornerShape(8.dp))
            .border(1.dp, style.border, RoundedCornerShape(8.dp)),
        contentAlignment = Alignment.Center,
    ) {
        Icon(glyphVector(glyph), contentDescription = null, tint = style.fg, modifier = Modifier.size(size * 0.55f))
    }
}

@Composable
fun GenesisHeader(
    title: String,
    subtitle: String? = null,
    glyph: Glyph = Glyph.CONTROL,
    tag: Pair<String, Tone>? = null,
    onBack: (() -> Unit)? = null,
    actions: (@Composable () -> Unit)? = null,
) {
    Row(
        modifier = Modifier.fillMaxWidth().background(GenesisPalette.Background.copy(alpha = 0.58f)).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (onBack != null) {
            Box(Modifier.size(32.dp).clickable { onBack() }, contentAlignment = Alignment.Center) {
                Icon(glyphVector(Glyph.BACK), contentDescription = "Back", tint = GenesisPalette.OnSurfaceMuted, modifier = Modifier.size(20.dp))
            }
        } else {
            IconTile(glyph)
        }
        Column(Modifier.weight(1f)) {
            Text(title, style = GenesisType.TitleMd, color = GenesisPalette.OnSurface, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (!subtitle.isNullOrBlank()) {
                Text(subtitle, style = GenesisType.MonoSm, color = GenesisPalette.OnSurfaceMuted, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        actions?.invoke()
        if (tag != null) Tag(tag.first, tag.second)
    }
    Box(Modifier.fillMaxWidth().height(1.dp).background(GenesisPalette.OutlineVariant))
}

@Composable
fun GenesisScreen(
    title: String,
    subtitle: String? = null,
    glyph: Glyph = Glyph.CONTROL,
    tag: Pair<String, Tone>? = null,
    onBack: (() -> Unit)? = null,
    bottom: (@Composable () -> Unit)? = null,
    scrollable: Boolean = true,
    actions: (@Composable () -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    // Transparent root lets the ShaderHero from GenesisTheme remain visible.\n    Column(Modifier.fillMaxSize()) {
        GenesisHeader(title, subtitle, glyph, tag, onBack, actions)
        if (scrollable) {
            Column(
                modifier = Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 16.dp),
                verticalArrangement = Arrangement.spacedBy(24.dp),
            ) { content() }
        } else {
            Column(
                modifier = Modifier.weight(1f).padding(horizontal = 16.dp, vertical = 16.dp),
                verticalArrangement = Arrangement.spacedBy(24.dp),
            ) { content() }
        }
        bottom?.invoke()
    }
}

/** A compact top-right header action, as the Stitch screens show. */
@Composable
fun HeaderAction(glyph: Glyph, label: String, onClick: () -> Unit) {
    Box(
        modifier = Modifier
            .size(32.dp)
            .border(1.dp, GenesisPalette.OutlineVariant, RoundedCornerShape(8.dp))
            .clickable { onClick() },
        contentAlignment = Alignment.Center,
    ) {
        Icon(glyphVector(glyph), contentDescription = label, tint = GenesisPalette.OnSurfaceMuted, modifier = Modifier.size(16.dp))
    }
}

@Composable
fun SectionTitle(text: String, trailing: (@Composable () -> Unit)? = null) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(text, style = GenesisType.HeadlineMd, color = GenesisPalette.OnBackground, modifier = Modifier.weight(1f))
        trailing?.invoke()
    }
}

@Composable
fun CardBox(
    tone: Tone? = null,
    onClick: (() -> Unit)? = null,
    padding: Dp = 12.dp,
    content: @Composable ColumnScope.() -> Unit,
) {
    val borderColor = tone?.let { toneStyle(it).border } ?: GenesisPalette.OutlineVariant
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(GenesisPalette.Surface.copy(alpha = 0.82f), RoundedCornerShape(16.dp))
            .border(1.dp, borderColor, RoundedCornerShape(16.dp))
            .then(if (onClick != null) Modifier.clickable { onClick() } else Modifier)
            .padding(padding),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) { content() }
}

@Composable
fun HeroCard(
    kicker: String,
    title: String,
    body: String,
    tags: List<Pair<String, Tone>> = emptyList(),
    linkText: String? = null,
    onLink: (() -> Unit)? = null,
) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(GenesisPalette.Surface.copy(alpha = 0.76f))
            // A violet bloom, drawn rather than shipped: the mock's imagery has
            // no asset we may redistribute, and a gradient needs no licence.
            .drawBehind {
                val center = Offset(size.width * 0.86f, size.height * 0.10f)
                val radius = size.minDimension * 0.95f
                drawCircle(
                    brush = Brush.radialGradient(
                        colors = listOf(GenesisPalette.Primary.copy(alpha = 0.20f), Color.Transparent),
                        center = center,
                        radius = radius,
                    ),
                    radius = radius,
                    center = center,
                )
            }
            .border(1.dp, GenesisPalette.Primary, RoundedCornerShape(16.dp))
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) { tags.forEach { Tag(it.first, it.second) } }
        Text(kicker.uppercase(), style = GenesisType.MonoSm, color = GenesisPalette.Accent)
        Text(title, style = GenesisType.HeadlineMd, color = GenesisPalette.OnSurface)
        Text(body, style = GenesisType.BodyMd, color = GenesisPalette.OnSurfaceMuted)
        if (linkText != null && onLink != null) {
            TextButton(onClick = onLink, contentPadding = PaddingValues(0.dp)) {
                Text(linkText, style = GenesisType.LabelLg, color = GenesisPalette.Primary)
                Icon(glyphVector(Glyph.CHEVRON), null, tint = GenesisPalette.Primary, modifier = Modifier.size(16.dp))
            }
        }
    }
}

data class Stat(val label: String, val value: String, val caption: String? = null, val tone: Tone = Tone.MUTED)

@Composable
fun StatTile(stat: Stat) {
    val style = toneStyle(stat.tone)
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(GenesisPalette.Surface.copy(alpha = 0.82f), RoundedCornerShape(16.dp))
            .border(1.dp, if (stat.tone == Tone.MUTED) GenesisPalette.OutlineVariant else style.border, RoundedCornerShape(16.dp))
            .padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(stat.label.uppercase(), style = GenesisType.MonoSm, color = GenesisPalette.OnSurfaceMuted, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text(
            stat.value,
            style = GenesisType.HeadlineMd,
            color = if (stat.tone == Tone.MUTED) GenesisPalette.OnSurface else style.fg,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        if (!stat.caption.isNullOrBlank()) {
            Text(stat.caption, style = GenesisType.LabelSm, color = GenesisPalette.OnSurfaceMuted, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
fun StatGrid(stats: List<Stat>) {
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        stats.chunked(2).forEach { pair ->
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                pair.forEach { stat -> Box(Modifier.weight(1f)) { StatTile(stat) } }
                if (pair.size == 1) Spacer(Modifier.weight(1f))
            }
        }
    }
}

@Composable
fun ListRow(
    glyph: Glyph,
    title: String,
    subtitle: String? = null,
    trailing: String? = null,
    tone: Tone = Tone.PRIMARY,
    onClick: (() -> Unit)? = null,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(GenesisPalette.Surface.copy(alpha = 0.82f), RoundedCornerShape(16.dp))
            .border(1.dp, GenesisPalette.OutlineVariant, RoundedCornerShape(16.dp))
            .then(if (onClick != null) Modifier.clickable { onClick() } else Modifier)
            .padding(12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        IconTile(glyph, tone, 32.dp)
        Column(Modifier.weight(1f)) {
            Text(title, style = GenesisType.TitleMd, color = GenesisPalette.OnSurface, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (!subtitle.isNullOrBlank()) {
                Text(subtitle, style = GenesisType.BodyMd, color = GenesisPalette.OnSurfaceMuted, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        if (trailing != null) Text(trailing, style = GenesisType.MonoSm, color = GenesisPalette.Accent)
        if (onClick != null) Icon(glyphVector(Glyph.CHEVRON), null, tint = GenesisPalette.Outline, modifier = Modifier.size(18.dp))
    }
}

@Composable
fun FilterChips(options: List<String>, selected: String, onSelect: (String) -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        options.forEach { option ->
            val active = option == selected
            Text(
                option,
                style = GenesisType.LabelSm,
                color = if (active) GenesisPalette.OnPrimary else GenesisPalette.OnSurfaceMuted,
                modifier = Modifier
                    .background(if (active) GenesisPalette.Primary else GenesisPalette.Surface, RoundedCornerShape(999.dp))
                    .border(1.dp, if (active) GenesisPalette.Primary else GenesisPalette.OutlineVariant, RoundedCornerShape(999.dp))
                    .clickable { onSelect(option) }
                    .padding(horizontal = 12.dp, vertical = 6.dp),
            )
        }
    }
}

@Composable
fun MetricBar(label: String, valueText: String, fraction: Float?, tone: Tone = Tone.PRIMARY) {
    val style = toneStyle(tone)
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(label, style = GenesisType.LabelLg, color = GenesisPalette.OnSurface, modifier = Modifier.weight(1f))
            Text(valueText, style = GenesisType.MonoSm, color = style.fg)
        }
        Box(Modifier.fillMaxWidth().height(6.dp).background(GenesisPalette.SurfaceContainerHigh, RoundedCornerShape(999.dp))) {
            val value = (fraction ?: 0f).coerceIn(0f, 1f)
            if (value > 0f) {
                Box(Modifier.fillMaxWidth(value).height(6.dp).background(style.border, RoundedCornerShape(999.dp)))
            }
        }
    }
}

@Composable
fun TimelineRow(tagText: String, tone: Tone, time: String, title: String, body: String) {
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Box(Modifier.size(8.dp).background(toneStyle(tone).border, CircleShape))
            Box(Modifier.width(1.dp).height(52.dp).background(GenesisPalette.OutlineVariant))
        }
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                Tag(tagText, tone)
                Text(time, style = GenesisType.MonoSm, color = GenesisPalette.OnSurfaceMuted)
            }
            Text(title, style = GenesisType.TitleMd, color = GenesisPalette.OnSurface)
            if (body.isNotBlank()) Text(body, style = GenesisType.BodyMd, color = GenesisPalette.OnSurfaceMuted)
        }
    }
}

@Composable
fun InfoRow(key: String, value: String) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Top) {
        Text(key, style = GenesisType.LabelSm, color = GenesisPalette.OnSurfaceMuted, modifier = Modifier.weight(1f))
        Text(value, style = GenesisType.MonoSm, color = GenesisPalette.OnSurface, modifier = Modifier.weight(1.4f))
    }
}

@Composable
fun NoticeCard(
    title: String,
    body: String,
    tone: Tone = Tone.ERROR,
    actionText: String? = null,
    onAction: (() -> Unit)? = null,
) {
    val style = toneStyle(tone)
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(style.bg, RoundedCornerShape(16.dp))
            .border(1.dp, style.border, RoundedCornerShape(16.dp))
            .padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Text(title.uppercase(), style = GenesisType.MonoSm, color = style.fg)
        Text(body, style = GenesisType.BodyMd, color = GenesisPalette.OnSurface)
        if (actionText != null && onAction != null) {
            TextButton(onClick = onAction, contentPadding = PaddingValues(0.dp)) {
                Text(actionText, style = GenesisType.LabelLg, color = style.fg)
            }
        }
    }
}

@Composable
fun GenesisField(
    label: String,
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String = "",
    password: Boolean = false,
    keyboardType: KeyboardType = KeyboardType.Text,
    imeAction: ImeAction = ImeAction.Next,
    onDone: (() -> Unit)? = null,
) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(label.uppercase(), style = GenesisType.MonoSm, color = GenesisPalette.Accent)
        TextField(
            value = value,
            onValueChange = onValueChange,
            placeholder = { Text(placeholder, style = GenesisType.BodyMd, color = GenesisPalette.Outline) },
            singleLine = true,
            textStyle = GenesisType.BodyMd.copy(color = GenesisPalette.OnSurface),
            visualTransformation = if (password) PasswordVisualTransformation() else VisualTransformation.None,
            keyboardOptions = KeyboardOptions(keyboardType = if (password) KeyboardType.Password else keyboardType, imeAction = imeAction),
            keyboardActions = KeyboardActions(onDone = { onDone?.invoke() }),
            shape = RoundedCornerShape(12.dp),
            colors = TextFieldDefaults.colors(
                focusedContainerColor = GenesisPalette.Surface,
                unfocusedContainerColor = GenesisPalette.Surface,
                focusedIndicatorColor = GenesisPalette.Primary,
                unfocusedIndicatorColor = GenesisPalette.OutlineVariant,
                cursorColor = GenesisPalette.Accent,
            ),
            modifier = Modifier.fillMaxWidth(),
        )
    }
}

@Composable
fun PrimaryButton(text: String, onClick: () -> Unit, enabled: Boolean = true, loading: Boolean = false) {
    Button(
        onClick = onClick,
        enabled = enabled && !loading,
        shape = RoundedCornerShape(12.dp),
        colors = ButtonDefaults.buttonColors(
            containerColor = GenesisPalette.Primary,
            contentColor = GenesisPalette.OnPrimary,
            disabledContainerColor = GenesisPalette.SurfaceContainerHigh,
            disabledContentColor = GenesisPalette.OnSurfaceMuted,
        ),
        modifier = Modifier.fillMaxWidth().height(48.dp),
    ) {
        if (loading) {
            CircularProgressIndicator(Modifier.size(18.dp), color = GenesisPalette.OnPrimary, strokeWidth = 2.dp)
        } else {
            Text(text, style = GenesisType.LabelLg)
        }
    }
}

@Composable
fun GhostButton(text: String, onClick: () -> Unit, tone: Tone = Tone.MUTED) {
    val style = toneStyle(tone)
    OutlinedButton(
        onClick = onClick,
        shape = RoundedCornerShape(12.dp),
        colors = ButtonDefaults.outlinedButtonColors(contentColor = style.fg),
        modifier = Modifier.fillMaxWidth().height(44.dp),
    ) { Text(text, style = GenesisType.LabelLg) }
}

@Composable
fun LoadingBlock(text: String = "Reading backend...") {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        CircularProgressIndicator(Modifier.size(14.dp), color = GenesisPalette.Primary, strokeWidth = 2.dp)
        Text(text, style = GenesisType.MonoSm, color = GenesisPalette.OnSurfaceMuted)
    }
}

@Composable
fun EmptyBlock(text: String) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(GenesisPalette.Surface.copy(alpha = 0.82f), RoundedCornerShape(16.dp))
            .border(1.dp, GenesisPalette.OutlineVariant, RoundedCornerShape(16.dp))
            .padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text("NO RECORDS", style = GenesisType.MonoSm, color = GenesisPalette.Outline)
        Text(text, style = GenesisType.BodyMd, color = GenesisPalette.OnSurfaceMuted)
    }
}

sealed interface Load<out T> {
    data object Loading : Load<Nothing>
    data class Ready<T>(val value: T) : Load<T>
    data class Failed(val message: String, val unauthorized: Boolean = false) : Load<Nothing>
}

class Remote<T>(private val loader: suspend () -> ApiResult<T>) {
    var load: Load<T> by mutableStateOf(Load.Loading)
        private set
    var nonce: Int by mutableStateOf(0)
        private set

    fun retry() {
        nonce += 1
    }

    suspend fun run() {
        load = Load.Loading
        load = when (val result = loader()) {
            is ApiResult.Ok -> Load.Ready(result.value)
            is ApiResult.Failure -> Load.Failed(result.message, result.unauthorized)
        }
    }
}

@Composable
fun <T> rememberRemote(vararg keys: Any?, loader: suspend () -> ApiResult<T>): Remote<T> {
    val remote = remember(*keys) { Remote(loader) }
    LaunchedEffect(remote, remote.nonce) { remote.run() }
    return remote
}

@Composable
fun <T> LoadView(
    remote: Remote<T>,
    unavailableHint: String? = null,
    loadingText: String = "Reading backend...",
    content: @Composable (T) -> Unit,
) {
    when (val state = remote.load) {
        is Load.Loading -> LoadingBlock(loadingText)
        is Load.Ready -> content(state.value)
        is Load.Failed -> NoticeCard(
            title = if (state.unauthorized) "UNAVAILABLE · SIGN-IN REQUIRED" else "UNAVAILABLE",
            body = buildString {
                append(state.message)
                if (!unavailableHint.isNullOrBlank()) append("\n\n").append(unavailableHint)
            },
            tone = Tone.ERROR,
            actionText = "RETRY",
            onAction = remote::retry,
        )
    }
}

@Composable
fun JsonBlock(json: JSONObject, limit: Int = 24) {
    val rows = remember(json) { flatten(json) }.take(limit)
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        rows.forEach { row -> InfoRow(row.first, row.second) }
    }
}

fun flatten(json: JSONObject, prefix: String = "", depth: Int = 0): List<Pair<String, String>> {
    if (depth > 2) return emptyList()
    val out = mutableListOf<Pair<String, String>>()
    val keys = json.keys()
    while (keys.hasNext()) {
        val key = keys.next()
        val value = json.opt(key)
        val name = if (prefix.isEmpty()) key else prefix + "." + key
        when (value) {
            is JSONObject -> out += flatten(value, name, depth + 1)
            is JSONArray -> out += name to "${value.length()} items"
            null, JSONObject.NULL -> out += name to "-"
            is Boolean -> out += name to if (value) "true" else "false"
            else -> {
                val text = value.toString()
                out += name to if (text.length > 90) text.take(87) + "..." else text
            }
        }
    }
    return out
}
