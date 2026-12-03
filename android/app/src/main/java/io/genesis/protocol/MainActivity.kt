package io.genesis.protocol

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import io.genesis.protocol.ui.AuthScreen
import io.genesis.protocol.ui.ChatMessage
import io.genesis.protocol.ui.ChatScreen
import io.genesis.protocol.ui.GenesisPalette
import io.genesis.protocol.ui.GenesisTheme
import io.genesis.protocol.ui.StatusScreen
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val store = SessionStore(this)
        setContent { GenesisTheme { GenesisApp(store) } }
    }
}

private enum class Tab(val label: String) {
    CHAT("Chat"),
    STATUS("Status"),
}

@Composable
private fun GenesisApp(store: SessionStore) {
    val scope = rememberCoroutineScope()
    var serverUrl by remember { mutableStateOf(store.baseUrl) }
    var token by remember { mutableStateOf(store.token) }
    var username by remember { mutableStateOf(store.username.orEmpty()) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val messages = remember { mutableStateListOf<ChatMessage>() }

    var tab by remember { mutableStateOf(Tab.CHAT) }
    var sections by remember { mutableStateOf<List<StatusSection>>(emptyList()) }
    var statusBusy by remember { mutableStateOf(false) }
    var statusError by remember { mutableStateOf<String?>(null) }

    fun signOut() {
        store.clear()
        token = null
        username = ""
        messages.clear()
        error = null
        sections = emptyList()
        statusError = null
        tab = Tab.CHAT
    }

    fun loadStatus() {
        statusBusy = true
        statusError = null
        scope.launch {
            when (val result = StatusRepository.load(GenesisApi(store.baseUrl, token), store.isAdmin)) {
                is ApiResult.Ok -> sections = result.value
                is ApiResult.Failure ->
                    if (result.unauthorized) signOut() else statusError = result.message
            }
            statusBusy = false
        }
    }

    LaunchedEffect(tab, token) {
        if (tab == Tab.STATUS && token != null && sections.isEmpty()) loadStatus()
    }

    if (token == null) {
        AuthScreen(
            serverUrl = serverUrl,
            busy = busy,
            error = error,
            onServerUrlChange = {
                serverUrl = it
                store.baseUrl = it
            },
            onSubmit = { name, email, password, registering ->
                busy = true
                error = null
                scope.launch {
                    val api = GenesisApi(store.baseUrl)
                    val result = if (registering) {
                        api.register(name, email, password)
                    } else {
                        api.login(name, password)
                    }
                    busy = false
                    when (result) {
                        is ApiResult.Ok -> {
                            store.token = result.value.token
                            store.username = result.value.username
                            store.role = result.value.role
                            token = result.value.token
                            username = result.value.username
                        }
                        is ApiResult.Failure -> error = result.message
                    }
                }
            },
        )
    } else {
        Column(modifier = Modifier.fillMaxSize()) {
            Box(modifier = Modifier.weight(1f)) {
                when (tab) {
                    Tab.CHAT -> ChatScreen(
                        username = username,
                        messages = messages,
                        busy = busy,
                        error = error,
                        onSend = { text ->
                            messages.add(ChatMessage(text, fromUser = true))
                            busy = true
                            error = null
                            scope.launch {
                                val result = GenesisApi(store.baseUrl, token).chat(text)
                                busy = false
                                when (result) {
                                    is ApiResult.Ok ->
                                        messages.add(ChatMessage(result.value, fromUser = false))
                                    is ApiResult.Failure ->
                                        if (result.unauthorized) signOut() else error = result.message
                                }
                            }
                        },
                        onSignOut = ::signOut,
                    )

                    Tab.STATUS -> StatusScreen(
                        sections = sections,
                        busy = statusBusy,
                        error = statusError,
                        onRefresh = ::loadStatus,
                        onSignOut = ::signOut,
                    )
                }
            }

            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(1.dp)
                    .background(GenesisPalette.Border),
            )
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(GenesisPalette.Background)
                    .padding(horizontal = 12.dp, vertical = 8.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Tab.values().forEach { item ->
                    val selected = tab == item
                    TextButton(
                        onClick = { tab = item },
                        shape = RoundedCornerShape(10.dp),
                        colors = ButtonDefaults.textButtonColors(
                            containerColor = if (selected) GenesisPalette.SurfaceHigh else Color.Transparent,
                            contentColor = if (selected) GenesisPalette.Purple else GenesisPalette.TextMuted,
                        ),
                        modifier = Modifier.weight(1f),
                    ) {
                        Text(
                            item.label,
                            fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                        )
                    }
                }
            }
        }
    }
}
