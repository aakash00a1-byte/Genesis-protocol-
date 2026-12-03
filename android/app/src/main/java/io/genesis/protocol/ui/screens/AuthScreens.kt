package io.genesis.protocol.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import io.genesis.protocol.ApiResult
import io.genesis.protocol.GenesisApi
import io.genesis.protocol.Session
import io.genesis.protocol.SessionStore
import io.genesis.protocol.ui.FilterChips
import io.genesis.protocol.ui.GenesisField
import io.genesis.protocol.ui.GenesisPalette
import io.genesis.protocol.ui.GenesisType
import io.genesis.protocol.ui.GhostButton
import io.genesis.protocol.ui.IconTile
import io.genesis.protocol.ui.NoticeCard
import io.genesis.protocol.ui.PrimaryButton
import io.genesis.protocol.ui.Tag
import io.genesis.protocol.ui.Tone
import io.genesis.protocol.ui.Glyph
import kotlinx.coroutines.launch

private val AUTH_MODES = listOf("Sign In", "Create Account", "Invite")

/**
 * Public welcome + auth (Stitch: public_welcome_auth).
 * Admin credentials are provisioned on the server; this screen has no signup
 * path to an admin account.
 */
@Composable
fun WelcomeScreen(
    store: SessionStore,
    onSignedIn: (Session) -> Unit,
    onAdminGate: () -> Unit,
) {
    var mode by remember { mutableStateOf(AUTH_MODES[0]) }
    var username by remember { mutableStateOf("") }
    var email by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var invite by remember { mutableStateOf("") }
    var baseUrl by remember { mutableStateOf(store.baseUrl) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var showServer by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    fun submit() {
        if (busy) return
        error = null
        busy = true
        store.baseUrl = baseUrl
        val api = GenesisApi(baseUrl.trim().trimEnd('/'))
        scope.launch {
            val result = if (mode == "Sign In") {
                api.login(username.trim(), password)
            } else {
                api.register(username.trim(), email.trim(), password, invite)
            }
            busy = false
            when (result) {
                is ApiResult.Ok -> {
                    store.token = result.value.token
                    store.username = result.value.username.ifBlank { username.trim() }
                    store.role = result.value.role
                    onSignedIn(result.value)
                }
                is ApiResult.Failure -> error = result.message
            }
        }
    }

    Column(
        Modifier
            .fillMaxSize()
            .background(GenesisPalette.Background)
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text("GENESIS SCIENCE", style = GenesisType.MonoSm, color = GenesisPalette.Accent, modifier = Modifier.weight(1f))
            Text(
                "ADMIN GATEWAY",
                style = GenesisType.MonoSm,
                color = GenesisPalette.Primary,
                modifier = Modifier.clickable { onAdminGate() },
            )
        }

        Spacer(Modifier.height(8.dp))
        Text("Explore the Unknown", style = GenesisType.DisplayMobile, color = GenesisPalette.OnBackground)
        Text(
            "Investigate time, space, matter, and molecules alongside an autonomous scientific collective.",
            style = GenesisType.BodyMd,
            color = GenesisPalette.OnSurfaceMuted,
        )

        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Tag("PUBLIC SCIENCE PLATFORM", Tone.PRIMARY)
            Tag("PRIVATE MEMORY", Tone.SUCCESS)
        }

        FilterChips(AUTH_MODES, mode) { mode = it }

        GenesisField("Username", username, { username = it }, "your_username")
        if (mode != "Sign In") {
            GenesisField("Email", email, { email = it }, "you@lab.org", keyboardType = androidx.compose.ui.text.input.KeyboardType.Email)
        }
        GenesisField(
            "Password",
            password,
            { password = it },
            "••••••••",
            password = true,
            imeAction = ImeAction.Done,
            onDone = { submit() },
        )
        if (mode == "Invite") {
            GenesisField("Invitation code", invite, { invite = it }, "GEN-XXXX")
            Text(
                "The invitation code is optional: this backend also accepts open signup, so no code is enforced server-side.",
                style = GenesisType.LabelSm,
                color = GenesisPalette.OnSurfaceMuted,
            )
        }

        error?.let { NoticeCard("SIGN-IN FAILED", it, Tone.ERROR) }

        PrimaryButton(
            text = when (mode) {
                "Sign In" -> "Sign In"
                "Create Account" -> "Create Account"
                else -> "Create Account with Invite"
            },
            onClick = { submit() },
            enabled = username.isNotBlank() && password.isNotBlank() && (mode == "Sign In" || email.isNotBlank()),
            loading = busy,
        )
        Text(
            if (mode == "Sign In") "New here? Tap Create Account above."
            else "Already registered? Tap Sign In above.",
            style = GenesisType.LabelSm,
            color = GenesisPalette.Primary,
            modifier = Modifier.clickable {
                mode = if (mode == "Sign In") "Create Account" else "Sign In"
                error = null
            },
        )

        GhostButton(if (showServer) "Hide server address" else "Server: ${baseUrl.trimEnd('/')}", { showServer = !showServer })
        if (showServer) {
            GenesisField("Backend URL", baseUrl, { baseUrl = it }, SessionStore.DEFAULT_BASE_URL)
        }

        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Tag("PRIVATE MEMORY ISOLATION", Tone.MUTED)
            Tag("PUBLIC TIER", Tone.MUTED)
        }
        Text(
            "Public accounts never see admin telemetry. Administrator credentials are provisioned on the server only.",
            style = GenesisType.LabelSm,
            color = GenesisPalette.OnSurfaceMuted,
        )
    }
}

/**
 * Admin gate (Stitch: admin_login). Same backend endpoint, but a non-admin
 * account is refused here and the server still enforces the role on every call.
 */
@Composable
fun AdminGateScreen(
    store: SessionStore,
    onSignedIn: (Session) -> Unit,
    onBack: () -> Unit,
) {
    var username by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var baseUrl by remember { mutableStateOf(store.baseUrl) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()

    fun submit() {
        if (busy) return
        error = null
        busy = true
        store.baseUrl = baseUrl
        val api = GenesisApi(baseUrl.trim().trimEnd('/'))
        scope.launch {
            val result = api.login(username.trim(), password)
            busy = false
            when (result) {
                is ApiResult.Ok -> {
                    if (result.value.role != "admin") {
                        error = "This account is not an administrator. Admin accounts are provisioned on the server."
                    } else {
                        store.token = result.value.token
                        store.username = result.value.username.ifBlank { username.trim() }
                        store.role = result.value.role
                        onSignedIn(result.value)
                    }
                }
                is ApiResult.Failure -> error = result.message
            }
        }
    }

    Column(
        Modifier
            .fillMaxSize()
            .background(GenesisPalette.Background)
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text("← PUBLIC PORTAL", style = GenesisType.MonoSm, color = GenesisPalette.Primary, modifier = Modifier.clickable { onBack() })
        }
        Spacer(Modifier.height(8.dp))
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            IconTile(Glyph.SHIELD, Tone.ACCENT, 36.dp)
            Column {
                Text("ADMIN GATEWAY", style = GenesisType.MonoSm, color = GenesisPalette.Accent)
                Text("Control Room Access", style = GenesisType.HeadlineMd, color = GenesisPalette.OnBackground)
            }
        }
        Text(
            "Authenticate with your server-provisioned administrator credentials.",
            style = GenesisType.BodyMd,
            color = GenesisPalette.OnSurfaceMuted,
        )
        NoticeCard(
            "ADMIN ACCOUNTS ARE SERVER-PROVISIONED",
            "Admin signup is disabled. The role is checked on the backend for every admin route.",
            Tone.ACCENT,
        )
        GenesisField("Administrator ID", username, { username = it }, "admin")
        GenesisField("Passphrase", password, { password = it }, "••••••••", password = true, imeAction = ImeAction.Done, onDone = { submit() })
        error?.let { NoticeCard("ACCESS DENIED", it, Tone.ERROR) }
        PrimaryButton("Enter Control Room", { submit() }, enabled = username.isNotBlank() && password.isNotBlank(), loading = busy)
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Tag("READ-ONLY MOBILE CONSOLE", Tone.MUTED)
            Tag("NO PUBLIC ACCESS", Tone.MUTED)
        }
    }
}
