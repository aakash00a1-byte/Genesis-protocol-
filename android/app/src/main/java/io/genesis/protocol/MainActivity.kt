package io.genesis.protocol

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import io.genesis.protocol.ui.AuthScreen
import io.genesis.protocol.ui.ChatMessage
import io.genesis.protocol.ui.ChatScreen
import io.genesis.protocol.ui.GenesisTheme
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val store = SessionStore(this)
        setContent { GenesisTheme { GenesisApp(store) } }
    }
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

    fun signOut() {
        store.clear()
        token = null
        username = ""
        messages.clear()
        error = null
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
                            token = result.value.token
                            username = result.value.username
                        }
                        is ApiResult.Failure -> error = result.message
                    }
                }
            },
        )
    } else {
        ChatScreen(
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
                        is ApiResult.Ok -> messages.add(ChatMessage(result.value, fromUser = false))
                        is ApiResult.Failure -> {
                            if (result.unauthorized) signOut() else error = result.message
                        }
                    }
                }
            },
            onSignOut = ::signOut,
        )
    }
}
