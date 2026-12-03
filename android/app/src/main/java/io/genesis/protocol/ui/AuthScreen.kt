package io.genesis.protocol.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp

/** Sign in, or create an account, against the deployed backend. */
@Composable
fun AuthScreen(
    serverUrl: String,
    busy: Boolean,
    error: String?,
    onServerUrlChange: (String) -> Unit,
    onSubmit: (username: String, email: String, password: String, registering: Boolean) -> Unit,
) {
    var registering by remember { mutableStateOf(false) }
    var username by remember { mutableStateOf("") }
    var email by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(GenesisPalette.Background)
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 24.dp, vertical = 40.dp),
        verticalArrangement = Arrangement.Center,
    ) {
        GenesisWordmark(size = 36)
        Spacer(Modifier.height(6.dp))
        Text(
            "Genesis Protocol OS",
            style = MaterialTheme.typography.bodySmall,
            color = GenesisPalette.TextMuted,
        )

        Spacer(Modifier.height(36.dp))
        SectionLabel(if (registering) "Create an account" else "Sign in")
        Spacer(Modifier.height(14.dp))

        GenesisTextField(
            value = username,
            onValueChange = { username = it },
            label = "Username",
        )
        Spacer(Modifier.height(12.dp))

        if (registering) {
            GenesisTextField(
                value = email,
                onValueChange = { email = it },
                label = "Email",
                keyboardType = KeyboardType.Email,
            )
            Spacer(Modifier.height(12.dp))
        }

        GenesisTextField(
            value = password,
            onValueChange = { password = it },
            label = "Password",
            keyboardType = KeyboardType.Password,
            imeAction = ImeAction.Done,
            secret = true,
        )

        if (error != null) {
            Spacer(Modifier.height(12.dp))
            Text(
                error,
                color = GenesisPalette.Danger,
                style = MaterialTheme.typography.bodySmall,
            )
        }

        Spacer(Modifier.height(24.dp))
        PrimaryButton(
            text = if (registering) "Create account" else "Sign in",
            loading = busy,
            enabled = username.isNotBlank() && password.isNotBlank() &&
                (!registering || email.isNotBlank()),
            onClick = { onSubmit(username.trim(), email.trim(), password, registering) },
        )

        Spacer(Modifier.height(8.dp))
        AccentTextButton(
            text = if (registering) "I already have an account" else "Create an account",
            onClick = { registering = !registering },
            modifier = Modifier.align(Alignment.CenterHorizontally),
        )

        Spacer(Modifier.height(28.dp))
        SectionLabel("Server")
        Spacer(Modifier.height(10.dp))
        GenesisTextField(
            value = serverUrl,
            onValueChange = onServerUrlChange,
            label = "https://",
            keyboardType = KeyboardType.Uri,
        )
    }
}
