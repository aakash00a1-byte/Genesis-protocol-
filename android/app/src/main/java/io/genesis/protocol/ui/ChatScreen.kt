package io.genesis.protocol.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

data class ChatMessage(val text: String, val fromUser: Boolean)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ChatScreen(
    username: String,
    messages: List<ChatMessage>,
    busy: Boolean,
    error: String?,
    onSend: (String) -> Unit,
    onSignOut: () -> Unit,
) {
    var draft by remember { mutableStateOf("") }
    val listState = rememberLazyListState()

    LaunchedEffect(messages.size) {
        if (messages.isNotEmpty()) listState.animateScrollToItem(messages.lastIndex)
    }

    Scaffold(
        containerColor = GenesisPalette.Background,
        topBar = {
            TopAppBar(
                title = {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        GenesisWordmark(size = 18)
                        Text(
                            "  " + username,
                            style = MaterialTheme.typography.bodySmall,
                            color = GenesisPalette.TextMuted,
                        )
                    }
                },
                actions = { AccentTextButton("Sign out", onSignOut) },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = GenesisPalette.Background,
                    titleContentColor = GenesisPalette.Text,
                ),
            )
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .background(GenesisPalette.Background)
                .imePadding(),
        ) {
            if (messages.isEmpty()) {
                Column(
                    modifier = Modifier.weight(1f).fillMaxWidth().padding(32.dp),
                    verticalArrangement = Arrangement.Center,
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    SectionLabel("Ready")
                    Text(
                        "Ask GLUTEN anything.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = GenesisPalette.TextMuted,
                        modifier = Modifier.padding(top = 10.dp),
                    )
                }
            } else {
                LazyColumn(
                    state = listState,
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth()
                        .padding(horizontal = 14.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    items(messages) { message -> MessageBubble(message) }
                    if (busy) {
                        item {
                            Text(
                                "thinking...",
                                style = MaterialTheme.typography.bodySmall,
                                color = GenesisPalette.Yellow,
                                modifier = Modifier.padding(8.dp),
                            )
                        }
                    }
                }
            }

            if (error != null) {
                Text(
                    error,
                    color = GenesisPalette.Danger,
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.padding(horizontal = 18.dp, vertical = 4.dp),
                )
            }

            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(12.dp),
                verticalAlignment = Alignment.Bottom,
            ) {
                OutlinedTextField(
                    value = draft,
                    onValueChange = { draft = it },
                    placeholder = {
                        Text("Message GLUTEN", color = GenesisPalette.TextMuted)
                    },
                    maxLines = 4,
                    shape = RoundedCornerShape(14.dp),
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = GenesisPalette.Purple,
                        unfocusedBorderColor = GenesisPalette.Border,
                        cursorColor = GenesisPalette.Yellow,
                        focusedTextColor = GenesisPalette.Text,
                        unfocusedTextColor = GenesisPalette.Text,
                        focusedContainerColor = GenesisPalette.Surface,
                        unfocusedContainerColor = GenesisPalette.Surface,
                    ),
                    modifier = Modifier.weight(1f),
                )
                Button(
                    onClick = {
                        val text = draft.trim()
                        if (text.isNotEmpty()) {
                            draft = ""
                            onSend(text)
                        }
                    },
                    enabled = !busy && draft.isNotBlank(),
                    shape = CircleShape,
                    colors = ButtonDefaults.buttonColors(
                        containerColor = GenesisPalette.Purple,
                        contentColor = GenesisPalette.OnPurple,
                        disabledContainerColor = GenesisPalette.SurfaceHigh,
                        disabledContentColor = GenesisPalette.TextMuted,
                    ),
                    modifier = Modifier.padding(start = 8.dp).size(52.dp),
                ) {
                    Text("^", fontWeight = FontWeight.Bold)
                }
            }
        }
    }
}

@Composable
private fun MessageBubble(message: ChatMessage) {
    val fromUser = message.fromUser
    Box(
        modifier = Modifier.fillMaxWidth(),
        contentAlignment = if (fromUser) Alignment.CenterEnd else Alignment.CenterStart,
    ) {
        Surface(
            color = if (fromUser) GenesisPalette.Purple else GenesisPalette.SurfaceHigh,
            border = if (fromUser) null else BorderStroke(1.dp, GenesisPalette.Border),
            shape = RoundedCornerShape(
                topStart = 16.dp,
                topEnd = 16.dp,
                bottomStart = if (fromUser) 16.dp else 4.dp,
                bottomEnd = if (fromUser) 4.dp else 16.dp,
            ),
            modifier = Modifier.widthIn(max = 300.dp),
        ) {
            Text(
                message.text,
                color = if (fromUser) GenesisPalette.OnPurple else GenesisPalette.Text,
                style = MaterialTheme.typography.bodyMedium,
                modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
            )
        }
    }
}
