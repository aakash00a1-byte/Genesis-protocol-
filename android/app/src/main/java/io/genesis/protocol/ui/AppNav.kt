package io.genesis.protocol.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.genesis.protocol.GenesisApi

/** Every screen the app can show. Two shells: public and admin. */
sealed interface Route {
    data object Welcome : Route
    data object AdminGate : Route

    // public shell
    data object Home : Route
    data object Discovery : Route
    data object ResearchExplorer : Route
    data object UnknownArchive : Route
    data object Library : Route
    data object Chat : Route
    data object Collaboration : Route
    data object Contributions : Route
    data object Memory : Route
    data object Profile : Route

    // admin shell
    data object ControlRoom : Route
    data object Mission : Route
    data object AutonomyLoop : Route
    data object ResearchMonitor : Route
    data object Sangh : Route
    data object Console : Route
    data object Evidence : Route
    data object Users : Route
    data object Health : Route
}

data class ScreenCtx(
    val api: GenesisApi,
    val username: String,
    val role: String,
    val isAdmin: Boolean,
    val onNavigate: (Route) -> Unit,
    val onBack: () -> Unit,
    val onSignOut: () -> Unit,
)

data class NavItem(val label: String, val glyph: Glyph, val route: Route)

val publicTabs = listOf(
    NavItem("Home", Glyph.HOME, Route.Home),
    NavItem("Discover", Glyph.DISCOVER, Route.Discovery),
    NavItem("Ask", Glyph.ASK, Route.Chat),
    NavItem("Collaborate", Glyph.COLLABORATE, Route.Collaboration),
    NavItem("Library", Glyph.LIBRARY, Route.Library),
)

val adminTabs = listOf(
    NavItem("Control", Glyph.CONTROL, Route.ControlRoom),
    NavItem("Autonomy", Glyph.AUTONOMY, Route.AutonomyLoop),
    NavItem("Research", Glyph.RESEARCH, Route.ResearchMonitor),
    NavItem("Sangh", Glyph.SANGH, Route.Sangh),
    NavItem("Console", Glyph.CONSOLE, Route.Console),
)

@Composable
fun GenesisBottomBar(items: List<NavItem>, current: Route, onSelect: (Route) -> Unit) {
    Column {
        Box(Modifier.fillMaxWidth().height(1.dp).background(GenesisPalette.OutlineVariant))
        Row(
            modifier = Modifier.fillMaxWidth().background(GenesisPalette.Surface.copy(alpha = 0.94f)).padding(vertical = 8.dp),
            horizontalArrangement = Arrangement.SpaceEvenly,
        ) {
            items.forEach { item ->
                val active = item.route == current
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .clickable { onSelect(item.route) }
                        .padding(vertical = 2.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(2.dp),
                ) {
                    Icon(
                        glyphVector(item.glyph),
                        contentDescription = item.label,
                        tint = if (active) GenesisPalette.Primary else GenesisPalette.OnSurfaceMuted,
                        modifier = Modifier.size(20.dp),
                    )
                    Text(
                        item.label,
                        style = GenesisType.MonoSm.copy(fontSize = 10.sp),
                        color = if (active) GenesisPalette.Primary else GenesisPalette.OnSurfaceMuted,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
        }
    }
}

@Composable
fun PublicNav(ctx: ScreenCtx, current: Route) = GenesisBottomBar(publicTabs, current, ctx.onNavigate)

@Composable
fun AdminNav(ctx: ScreenCtx, current: Route) = GenesisBottomBar(adminTabs, current, ctx.onNavigate)
