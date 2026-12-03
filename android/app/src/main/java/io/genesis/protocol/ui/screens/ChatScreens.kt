package io.genesis.protocol.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Send
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import io.genesis.protocol.ApiResult
import io.genesis.protocol.ui.AdminNav
import io.genesis.protocol.ui.CardBox
import io.genesis.protocol.ui.GenesisPalette
import io.genesis.protocol.ui.GenesisScreen
import io.genesis.protocol.ui.GenesisType
import io.genesis.protocol.ui.Glyph
import io.genesis.protocol.ui.IconTile
import io.genesis.protocol.ui.PublicNav
import io.genesis.protocol.ui.Route
import io.genesis.protocol.ui.ScreenCtx
import io.genesis.protocol.ui.Tag
import io.genesis.protocol.ui.Tone
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone

data class ChatBubble(
    val text: String,
    val fromUser: Boolean,
    val meta: String = "",
    val failed: Boolean = false,
    val mode: String = "",
    val tools: List<String> = emptyList(),
)

/**
 * The backend is asked for plain prose, but a model sometimes still emits
 * markdown. The bubble shows raw text, so strip the markers instead of letting
 * the user read literal asterisks.
 */
private fun plainText(raw: String): String = raw
    .replace("**", "")
    .replace("__", "")
    .replace("`", "")
    .lineSequence()
    .map { it.trimStart().removePrefix("#").trimStart() }
    .joinToString("\n")
    .trim()

/** Tools that return a live, externally sourced fact. */
private val LIVE_TOOLS = setOf(
    "web_search", "get_weather", "get_exchange_rate", "get_crypto_price",
)

private fun nowUtc(): String =
    SimpleDateFormat("HH:mm 'UTC'", Locale.US).apply { timeZone = TimeZone.getTimeZone("UTC") }.format(Date())

/**
 * Public Ask Genesis (Stitch: genesis_chat) and the admin Genesis Console
 * (Stitch: genesis_console). Both post to the same real endpoint, /api/chat.
 * The console is a dialogue, not a control surface: it cannot merge, deploy or
 * change a secret.
 */
@Composable
fun ChatScreen(ctx: ScreenCtx, admin: Boolean) {
    val bubbles = remember { mutableStateListOf<ChatBubble>() }
    var input by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    val listState = rememberLazyListState()
    val scope = rememberCoroutineScope()

    fun send() {
        val text = input.trim()
        if (text.isEmpty() || busy) return
        bubbles += ChatBubble(text, fromUser = true, meta = "YOU · ${nowUtc()}")
        input = ""
        busy = true
        scope.launch {
            when (val result = ctx.api.chat(text)) {
                is ApiResult.Ok -> bubbles += ChatBubble(
                    text = plainText(result.value.text),
                    fromUser = false,
                    meta = listOf(result.value.provider, result.value.model)
                        .filter { it.isNotBlank() }
                        .joinToString(" · ")
                        .ifBlank { "GENESIS" },
                    mode = result.value.mode,
                    tools = result.value.toolsUsed,
                )
                is ApiResult.Failure -> bubbles += ChatBubble(result.message, fromUser = false, meta = "REQUEST FAILED", failed = true)
            }
            busy = false
        }
    }

    LaunchedEffect(bubbles.size) {
        if (bubbles.isNotEmpty()) listState.animateScrollToItem(bubbles.lastIndex)
    }

    GenesisScreen(
        title = if (admin) "Genesis Console" else "Ask Genesis",
        subtitle = if (admin) "DIRECT DIALOGUE · ADMIN" else "PRIVATE SESSION · TEXT",
        glyph = if (admin) Glyph.CONSOLE else Glyph.ASK,
        tag = if (admin) "ADMIN" to Tone.ACCENT else "PRIVATE" to Tone.SUCCESS,
        bottom = { if (admin) AdminNav(ctx, Route.Console) else PublicNav(ctx, Route.Chat) },
        scrollable = false,
    ) {
        if (bubbles.isEmpty()) {
            CardBox {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    IconTile(if (admin) Glyph.CONSOLE else Glyph.ASK, if (admin) Tone.ACCENT else Tone.PRIMARY, 36.dp)
                    Column {
                        Text(
                            if (admin) "Ask the running Genesis directly." else "Ask about time, matter, or cosmos.",
                            style = GenesisType.TitleMd,
                            color = GenesisPalette.OnSurface,
                        )
                        Text(
                            "Replies come from the live backend provider chain. Nothing here is simulated.",
                            style = GenesisType.BodyMd,
                            color = GenesisPalette.OnSurfaceMuted,
                        )
                    }
                }
            }
            if (admin) {
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    listOf("WHY?", "HOW?", "STUCK?", "MISSING?", "NEXT?").forEach { q ->
                        Text(
                            q,
                            style = GenesisType.MonoSm,
                            color = GenesisPalette.Primary,
                            modifier = Modifier
                                .border(1.dp, GenesisPalette.PrimaryDeep, RoundedCornerShape(999.dp))
                                .padding(horizontal = 10.dp, vertical = 4.dp)
                                .clickable { input = q + " " },
                        )
                    }
                }
            }
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Tag("ISOLATED PERSONAL MEMORY ACTIVE", Tone.SUCCESS)
            Text(
                if (admin) "Admin console" else "Your account only",
                style = GenesisType.MonoSm,
                color = GenesisPalette.Outline,
            )
        }

        LazyColumn(
            modifier = Modifier.weight(1f).fillMaxWidth(),
            state = listState,
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            items(bubbles) { bubble -> BubbleRow(bubble) }
            if (busy) {
                item {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        CircularProgressIndicator(Modifier.size(14.dp), color = GenesisPalette.Primary, strokeWidth = 2.dp)
                        Text("Genesis is reasoning...", style = GenesisType.MonoSm, color = GenesisPalette.OnSurfaceMuted)
                    }
                }
            }
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            TextField(
                value = input,
                onValueChange = { input = it },
                placeholder = { Text("Message Genesis...", style = GenesisType.BodyMd, color = GenesisPalette.Outline) },
                textStyle = GenesisType.BodyMd.copy(color = GenesisPalette.OnSurface),
                maxLines = 4,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                keyboardActions = KeyboardActions(onSend = { send() }),
                shape = RoundedCornerShape(16.dp),
                colors = TextFieldDefaults.colors(
                    focusedContainerColor = GenesisPalette.Surface,
                    unfocusedContainerColor = GenesisPalette.Surface,
                    focusedIndicatorColor = GenesisPalette.Primary,
                    unfocusedIndicatorColor = GenesisPalette.OutlineVariant,
                    cursorColor = GenesisPalette.Accent,
                ),
                modifier = Modifier.weight(1f),
            )
            Box(
                modifier = Modifier
                    .size(48.dp)
                    .background(if (busy) GenesisPalette.SurfaceContainerHigh else GenesisPalette.Primary, CircleShape)
                    .clickable(enabled = !busy) { send() },
                contentAlignment = Alignment.Center,
            ) {
                Icon(Icons.Filled.Send, contentDescription = "Send", tint = GenesisPalette.OnPrimary, modifier = Modifier.size(20.dp))
            }
        }
    }
}

@Composable
private fun BubbleRow(bubble: ChatBubble) {
    Column(
        modifier = Modifier.fillMaxWidth(),
        horizontalAlignment = if (bubble.fromUser) Alignment.End else Alignment.Start,
    ) {
        if (bubble.meta.isNotBlank()) {
            Text(
                bubble.meta.uppercase(),
                style = GenesisType.MonoSm,
                color = if (bubble.failed) GenesisPalette.Error else GenesisPalette.Outline,
                modifier = Modifier.padding(bottom = 4.dp),
            )
        }
        Column(
            modifier = Modifier
                .background(
                    when {
                        bubble.failed -> GenesisPalette.ErrorContainer
                        bubble.fromUser -> GenesisPalette.PrimaryContainer
                        else -> GenesisPalette.Surface
                    },
                    RoundedCornerShape(16.dp),
                )
                .border(
                    1.dp,
                    when {
                        bubble.failed -> GenesisPalette.Error
                        bubble.fromUser -> GenesisPalette.PrimaryDeep
                        else -> GenesisPalette.OutlineVariant
                    },
                    RoundedCornerShape(16.dp),
                )
                .padding(horizontal = 12.dp, vertical = 10.dp),
        ) {
            Text(
                bubble.text,
                style = GenesisType.BodyMd,
                color = if (bubble.failed) GenesisPalette.OnErrorContainer else GenesisPalette.OnSurface,
            )
        }
        if (!bubble.fromUser && !bubble.failed) {
            val live = bubble.tools.firstOrNull { it in LIVE_TOOLS }
            val label: String
            val tone: Tone
            when {
                live != null -> { label = "LIVE · ${live.uppercase()}"; tone = Tone.SUCCESS }
                bubble.tools.isNotEmpty() -> { label = "TOOL · ${bubble.tools.joinToString(", ").uppercase()}"; tone = Tone.PRIMARY }
                bubble.mode == "autonomous" -> { label = "AGENT"; tone = Tone.ACCENT }
                else -> { label = "MODEL"; tone = Tone.MUTED }
            }
            Row(Modifier.padding(top = 4.dp)) { Tag(label, tone) }
        }
    }
}
