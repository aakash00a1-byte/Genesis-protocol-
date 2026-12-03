package io.genesis.protocol

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import io.genesis.protocol.ui.screens.AdminGateScreen
import io.genesis.protocol.ui.GenesisTheme
import io.genesis.protocol.ui.Route
import io.genesis.protocol.ui.ScreenCtx
import io.genesis.protocol.ui.WithGenesisIntro
import io.genesis.protocol.ui.screens.WelcomeScreen
import io.genesis.protocol.ui.adminTabs
import io.genesis.protocol.ui.publicTabs
import io.genesis.protocol.ui.screens.AutonomyLoopScreen
import io.genesis.protocol.ui.screens.ChatScreen
import io.genesis.protocol.ui.screens.CollaborationScreen
import io.genesis.protocol.ui.screens.ContributionsScreen
import io.genesis.protocol.ui.screens.ControlRoomScreen
import io.genesis.protocol.ui.screens.DiscoveryScreen
import io.genesis.protocol.ui.screens.EvidenceScreen
import io.genesis.protocol.ui.screens.HealthScreen
import io.genesis.protocol.ui.screens.HomeScreen
import io.genesis.protocol.ui.screens.LibraryScreen
import io.genesis.protocol.ui.screens.MemoryScreen
import io.genesis.protocol.ui.screens.MissionScreen
import io.genesis.protocol.ui.screens.ProfileScreen
import io.genesis.protocol.ui.screens.ResearchExplorerScreen
import io.genesis.protocol.ui.screens.ResearchMonitorScreen
import io.genesis.protocol.ui.screens.SanghScreen
import io.genesis.protocol.ui.screens.UnknownArchiveScreen
import io.genesis.protocol.ui.screens.UsersScreen

class MainActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val store = SessionStore(this)
        setContent { GenesisTheme { WithGenesisIntro { GenesisApp(store) } } }
    }
}

@Composable
private fun GenesisApp(store: SessionStore) {
    var session by remember {
        mutableStateOf(
            store.token?.let { Session(it, store.username.orEmpty(), store.role.orEmpty()) },
        )
    }
    var onAdminGate by remember { mutableStateOf(false) }
    val backStack = remember { mutableStateListOf<Route>() }
    val context = LocalContext.current

    if (session == null) {
        if (onAdminGate) {
            AdminGateScreen(
                store = store,
                onSignedIn = { signedIn ->
                    session = signedIn
                    onAdminGate = false
                    backStack.clear()
                },
                onBack = { onAdminGate = false },
            )
        } else {
            WelcomeScreen(
                store = store,
                onSignedIn = { signedIn ->
                    session = signedIn
                    backStack.clear()
                },
                onAdminGate = { onAdminGate = true },
            )
        }
        return
    }

    val current = session!!
    val isAdmin = current.role == "admin"
    val api = remember(current.token, store.baseUrl) { GenesisApi(store.baseUrl, current.token) }
    val tabs = if (isAdmin) adminTabs else publicTabs
    val root = if (isAdmin) Route.ControlRoom else Route.Home

    if (backStack.isEmpty()) backStack.add(root)

    val ctx = ScreenCtx(
        api = api,
        username = current.username,
        role = current.role,
        isAdmin = isAdmin,
        onNavigate = { route ->
            if (tabs.any { it.route == route }) {
                backStack.clear()
                backStack.add(route)
            } else {
                backStack.add(route)
            }
        },
        onBack = { if (backStack.size > 1) backStack.removeAt(backStack.lastIndex) },
        onSignOut = {
            store.clear()
            session = null
            backStack.clear()
        },
    )

    BackHandler {
        if (backStack.size > 1) {
            backStack.removeAt(backStack.lastIndex)
        } else {
            (context as? ComponentActivity)?.finish()
        }
    }

    RouteHost(backStack.last(), ctx)
}

@Composable
private fun RouteHost(route: Route, ctx: ScreenCtx) {
    when (route) {
        Route.Home -> HomeScreen(ctx)
        Route.Discovery -> DiscoveryScreen(ctx)
        Route.ResearchExplorer -> ResearchExplorerScreen(ctx)
        Route.UnknownArchive -> UnknownArchiveScreen(ctx)
        Route.Library -> LibraryScreen(ctx)
        Route.Chat -> ChatScreen(ctx, admin = false)
        Route.Collaboration -> CollaborationScreen(ctx)
        Route.Contributions -> ContributionsScreen(ctx)
        Route.Memory -> MemoryScreen(ctx)
        Route.Profile -> ProfileScreen(ctx)

        Route.ControlRoom -> ControlRoomScreen(ctx)
        Route.Mission -> MissionScreen(ctx)
        Route.AutonomyLoop -> AutonomyLoopScreen(ctx)
        Route.ResearchMonitor -> ResearchMonitorScreen(ctx)
        Route.Sangh -> SanghScreen(ctx)
        Route.Console -> ChatScreen(ctx, admin = true)
        Route.Evidence -> EvidenceScreen(ctx)
        Route.Users -> UsersScreen(ctx)
        Route.Health -> HealthScreen(ctx)

        Route.Welcome, Route.AdminGate -> Unit
    }
}
