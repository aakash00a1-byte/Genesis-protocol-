package io.genesis.protocol.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.genesis.protocol.ApiResult
import io.genesis.protocol.GenesisApi
import io.genesis.protocol.MemoryItem
import io.genesis.protocol.ResearchStatus
import io.genesis.protocol.list
import io.genesis.protocol.num
import io.genesis.protocol.obj
import io.genesis.protocol.objects
import io.genesis.protocol.str
import io.genesis.protocol.ui.CardBox
import io.genesis.protocol.ui.EmptyBlock
import io.genesis.protocol.ui.GenesisField
import io.genesis.protocol.ui.GenesisPalette
import io.genesis.protocol.ui.GenesisScreen
import io.genesis.protocol.ui.GenesisType
import io.genesis.protocol.ui.GhostButton
import io.genesis.protocol.ui.Glyph
import io.genesis.protocol.ui.HeaderAction
import io.genesis.protocol.ui.HeroCard
import io.genesis.protocol.ui.IconTile
import io.genesis.protocol.ui.InfoRow
import io.genesis.protocol.ui.ListRow
import io.genesis.protocol.ui.LoadView
import io.genesis.protocol.ui.NoticeCard
import io.genesis.protocol.ui.PrimaryButton
import io.genesis.protocol.ui.PublicNav
import io.genesis.protocol.ui.Route
import io.genesis.protocol.ui.ScreenCtx
import io.genesis.protocol.ui.SectionTitle
import io.genesis.protocol.ui.Stat
import io.genesis.protocol.ui.StatGrid
import io.genesis.protocol.ui.Tag
import io.genesis.protocol.ui.Tone
import io.genesis.protocol.ui.glyphVector
import io.genesis.protocol.ui.rememberRemote
import kotlinx.coroutines.launch

// Public Home (Stitch: public_home)
@Composable
fun HomeScreen(ctx: ScreenCtx) {
    val identity = rememberRemote("home-identity") { ctx.api.identity() }
    val research = rememberRemote("home-research") { ctx.api.researchStatus() }
    val knowledge = rememberRemote("home-knowledge") { ctx.api.knowledge() }

    GenesisScreen(
        title = "GENESIS",
        subtitle = "PUBLIC SCIENCE",
        glyph = Glyph.HOME,
        tag = "PUBLIC" to Tone.PRIMARY,
        bottom = { PublicNav(ctx, Route.Home) },
        actions = {
            HeaderAction(Glyph.MEMORY, "Personal memory") { ctx.onNavigate(Route.Memory) }
            HeaderAction(Glyph.PERSON, "Profile") { ctx.onNavigate(Route.Profile) }
        },
    ) {
        CardBox(onClick = { ctx.onNavigate(Route.Chat) }) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                IconTile(Glyph.ASK)
                Text(
                    "Ask Genesis about time, matter, or cosmos...",
                    style = GenesisType.BodyMd,
                    color = GenesisPalette.OnSurfaceMuted,
                    modifier = Modifier.weight(1f),
                )
                Icon(glyphVector(Glyph.CHEVRON), null, tint = GenesisPalette.Primary, modifier = Modifier.size(18.dp))
            }
        }

        LoadView(research) { status ->
            HeroCard(
                kicker = "RESEARCH PIPELINE · LIVE",
                title = "${status.stages.size} stages · ${status.benchmarkProblems} benchmark problems",
                body = "Read from /api/research/status. " + if (
                    status.capabilities.firstOrNull { it.first == "verifies_results" }?.second == true
                ) "Result verification is enabled." else "Result verification is not enabled on this deployment.",
                tags = listOf("LIVE" to Tone.SUCCESS, "NO DISCOVERY CLAIMED" to Tone.MUTED),
                linkText = "Open research explorer",
                onLink = { ctx.onNavigate(Route.ResearchExplorer) },
            )
        }

        SectionTitle("Runtime")
        LoadView(identity) { json ->
            StatGrid(
                listOf(
                    Stat("Provider", json.str("default_provider", "-"), "runtime configuration"),
                    Stat("Model", json.str("default_model", "-"), "live"),
                    Stat("Entity", json.str("entity", "-"), "identity"),
                    Stat("Source", json.str("identity_source", "-"), null),
                ),
            )
        }

        SectionTitle("Verified Discoveries", trailing = {
            Text(
                "LIBRARY",
                style = GenesisType.MonoSm,
                color = GenesisPalette.Primary,
                modifier = Modifier.clickable { ctx.onNavigate(Route.Library) },
            )
        })
        LoadView(knowledge) { json ->
            val stats = json.obj("stats")
            val nodes = stats?.num("total_nodes") ?: 0
            if (nodes == 0) {
                EmptyBlock("The knowledge graph is empty: this deployment has published no finding yet.")
            } else {
                StatGrid(
                    listOf(
                        Stat("Published", "$nodes", "knowledge nodes", Tone.SUCCESS),
                        Stat("Relations", "${stats?.num("total_edges") ?: 0}", "graph edges"),
                    ),
                )
            }
        }

        SectionTitle("Explore")
        ListRow(Glyph.DISCOVER, "Discovery Explorer", "Domains of inquiry and public datasets", onClick = { ctx.onNavigate(Route.Discovery) })
        ListRow(Glyph.LIBRARY, "Knowledge Library", "Peer-reviewed archive and search", onClick = { ctx.onNavigate(Route.Library) })
        ListRow(Glyph.MEMORY, "Personal Memory", "Private, isolated to your account", onClick = { ctx.onNavigate(Route.Memory) })
        ListRow(Glyph.PROFILE, "Profile & Privacy", "Usage, notifications, sign out", onClick = { ctx.onNavigate(Route.Profile) })
    }
}

// Discovery Explorer (Stitch: discovery_explorer)
@Composable
fun DiscoveryScreen(ctx: ScreenCtx) {
    val domains = rememberRemote("discovery-domains") { ctx.api.get("/api/investigation/domains") }
    val datasets = rememberRemote("discovery-datasets") { ctx.api.researchDatasets() }

    GenesisScreen(
        title = "Discovery Explorer",
        subtitle = "FRONTIER ATLAS · PUBLIC DATASETS",
        glyph = Glyph.DISCOVER,
        bottom = { PublicNav(ctx, Route.Discovery) },
    ) {
        SectionTitle("Domains of Inquiry")
        LoadView(
            domains,
            unavailableHint = "The domain catalogue is owner-only on this backend (/api/investigation/domains). The public app shows the refusal instead of inventing domains.",
        ) { json ->
            val list = json.list("domains")?.objects().orEmpty()
            if (list.isEmpty()) {
                EmptyBlock("The backend returned no domains.")
            } else {
                list.forEach { domain ->
                    CardBox {
                        Text(domain.str("name", domain.str("id", "domain")), style = GenesisType.TitleMd, color = GenesisPalette.OnSurface)
                        val description = domain.str("description")
                        if (description.isNotBlank()) {
                            Text(description, style = GenesisType.BodyMd, color = GenesisPalette.OnSurfaceMuted)
                        }
                    }
                }
            }
        }

        SectionTitle("Public Datasets")
        LoadView(datasets) { list ->
            if (list.isEmpty()) {
                EmptyBlock("No dataset is published by this deployment.")
            } else {
                list.forEach { dataset ->
                    CardBox {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(dataset.name, style = GenesisType.TitleMd, color = GenesisPalette.OnSurface, modifier = Modifier.weight(1f))
                            Tag(if (dataset.ok) "VERIFIED" else "UNAVAILABLE", if (dataset.ok) Tone.SUCCESS else Tone.ERROR)
                        }
                        Text(dataset.retrievedAt.ifBlank { "retrieval time not reported" }, style = GenesisType.MonoSm, color = GenesisPalette.OnSurfaceMuted)
                        if (dataset.sha256.isNotBlank()) {
                            Text("sha256 ${dataset.sha256.take(16)}...", style = GenesisType.MonoSm, color = GenesisPalette.Outline)
                        }
                    }
                }
            }
        }
    }
}

// Research Explorer (Stitch: research_explorer)
@Composable
fun ResearchExplorerScreen(ctx: ScreenCtx) {
    val research = rememberRemote("research-status") { ctx.api.researchStatus() }
    val datasets = rememberRemote("research-datasets") { ctx.api.researchDatasets() }

    GenesisScreen(
        title = "Research Explorer",
        subtitle = "MODELS & EVIDENCE",
        glyph = Glyph.RESEARCH,
        onBack = ctx.onBack,
    ) {
        LoadView(research) { status -> ResearchStatusCard(status) }

        SectionTitle("Datasets & Provenance")
        LoadView(datasets) { list ->
            if (list.isEmpty()) {
                EmptyBlock("No dataset is published by this deployment.")
            } else {
                list.forEach { dataset ->
                    CardBox {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(dataset.name, style = GenesisType.TitleMd, color = GenesisPalette.OnSurface, modifier = Modifier.weight(1f))
                            Tag(if (dataset.ok) "VERIFIED" else "UNAVAILABLE", if (dataset.ok) Tone.SUCCESS else Tone.ERROR)
                        }
                        InfoRow("retrieved", dataset.retrievedAt.ifBlank { "-" })
                        InfoRow("sha256", dataset.sha256.ifBlank { "-" })
                    }
                }
            }
        }
    }
}

@Composable
fun ResearchStatusCard(status: ResearchStatus) {
    CardBox(tone = Tone.PRIMARY) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("RESEARCH PIPELINE", style = GenesisType.MonoSm, color = GenesisPalette.Accent, modifier = Modifier.weight(1f))
            Tag("LIVE", Tone.SUCCESS)
        }
        InfoRow("benchmark problems", "${status.benchmarkProblems}")
        InfoRow("Lean available", if (status.leanAvailable) "yes" else "no")
        InfoRow("stages", "${status.stages.size}")
        status.capabilities.forEach { capability ->
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(
                    capability.first.replace('_', ' '),
                    style = GenesisType.LabelSm,
                    color = GenesisPalette.OnSurfaceMuted,
                    modifier = Modifier.weight(1f),
                )
                Tag(if (capability.second) "ENABLED" else "DISABLED", if (capability.second) Tone.SUCCESS else Tone.MUTED)
            }
        }
        if (status.stages.isNotEmpty()) {
            Text(status.stages.joinToString(" -> "), style = GenesisType.MonoSm, color = GenesisPalette.Outline)
        }
    }
    if (status.nonClaims.isNotEmpty()) {
        NoticeCard("EXPLICIT NON-CLAIMS", status.nonClaims.joinToString("\n"), Tone.ACCENT)
    }
}

// Unknown Archive (Stitch: unknown_archive)
@Composable
fun UnknownArchiveScreen(ctx: ScreenCtx) {
    GenesisScreen(
        title = "Unknown Archive",
        subtitle = "UNRESOLVED QUESTIONS",
        glyph = Glyph.INFO,
        onBack = ctx.onBack,
    ) {
        NoticeCard(
            "UNAVAILABLE · NO BACKEND SOURCE",
            "This deployment exposes no unresolved-question ledger to the app. The investigation surface (/api/investigation/*) is owner-only, and the app will not display invented anomalies.",
            Tone.ERROR,
        )
        SectionTitle("What is real instead")
        ListRow(Glyph.RESEARCH, "Research pipeline", "Stages, benchmarks and explicit non-claims", onClick = { ctx.onNavigate(Route.ResearchExplorer) })
        ListRow(Glyph.LIBRARY, "Knowledge library", "Published, verified findings", onClick = { ctx.onNavigate(Route.Library) })
    }
}

// Knowledge Library (Stitch: knowledge_library)
@Composable
fun LibraryScreen(ctx: ScreenCtx) {
    val knowledge = rememberRemote("library-knowledge") { ctx.api.knowledge() }
    var query by remember { mutableStateOf("") }
    var searching by remember { mutableStateOf(false) }
    var results by remember { mutableStateOf<List<String>>(emptyList()) }
    var searchError by remember { mutableStateOf<String?>(null) }
    var searched by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    fun search() {
        val q = query.trim()
        if (q.isEmpty() || searching) return
        searching = true
        searchError = null
        scope.launch {
            when (val result = ctx.api.get("/api/knowledge/search?q=" + GenesisApi.encode(q))) {
                is ApiResult.Ok -> {
                    val json = result.value
                    val nodes = json.list("results") ?: json.list("nodes")
                    results = nodes?.objects()?.map { node ->
                        listOf(node.str("title"), node.str("type"), node.str("content"))
                            .filter { it.isNotBlank() }
                            .joinToString(" · ")
                    }.orEmpty()
                    searched = true
                }
                is ApiResult.Failure -> searchError = result.message
            }
            searching = false
        }
    }

    GenesisScreen(
        title = "Knowledge Library",
        subtitle = "PEER-REVIEWED ARCHIVE",
        glyph = Glyph.LIBRARY,
        bottom = { PublicNav(ctx, Route.Library) },
    ) {
        LoadView(knowledge) { json ->
            val stats = json.obj("stats")
            val nodes = stats?.num("total_nodes") ?: 0
            if (nodes == 0) {
                EmptyBlock("No finding has been published to the knowledge graph yet.")
            } else {
                StatGrid(
                    listOf(
                        Stat("Published", "$nodes", "nodes", Tone.SUCCESS),
                        Stat("Relations", "${stats?.num("total_edges") ?: 0}", "edges"),
                    ),
                )
                stats?.obj("by_type")?.let { byType ->
                    CardBox {
                        Text("BY TYPE", style = GenesisType.MonoSm, color = GenesisPalette.Accent)
                        byType.keys().forEach { key -> InfoRow(key, "${byType.num(key)}") }
                    }
                }
            }
        }

        SectionTitle("Search the archive")
        GenesisField("Query", query, { query = it }, "vacuum energy", onDone = { search() })
        PrimaryButton("Search", { search() }, enabled = query.isNotBlank(), loading = searching)
        searchError?.let { NoticeCard("SEARCH FAILED", it, Tone.ERROR) }
        if (searched && results.isEmpty() && searchError == null) {
            EmptyBlock("The backend returned no match for that query.")
        }
        results.forEach { line -> CardBox { Text(line, style = GenesisType.BodyMd, color = GenesisPalette.OnSurface) } }
    }
}

// Collaboration Hub (Stitch: collaboration_hub) - no submission endpoint exists
@Composable
fun CollaborationScreen(ctx: ScreenCtx) {
    GenesisScreen(
        title = "Collaboration Hub",
        subtitle = "PEER SUBMISSIONS",
        glyph = Glyph.COLLABORATE,
        bottom = { PublicNav(ctx, Route.Collaboration) },
    ) {
        NoticeCard(
            "UNAVAILABLE · SUBMISSION API MISSING",
            "This backend has no public submission endpoint, so the app cannot accept a research question and will not fake a queue. Public ideas are never treated as evidence without independent review.",
            Tone.ERROR,
        )
        SectionTitle("Related, and real")
        ListRow(Glyph.RESEARCH, "Research Explorer", "Pipeline stages and datasets", onClick = { ctx.onNavigate(Route.ResearchExplorer) })
        ListRow(Glyph.LIBRARY, "Knowledge Library", "What has been verified", onClick = { ctx.onNavigate(Route.Library) })
        ListRow(Glyph.MEMORY, "My Contributions", "Submission status (unavailable)", onClick = { ctx.onNavigate(Route.Contributions) })
    }
}

// My Contributions (Stitch: my_contributions)
@Composable
fun ContributionsScreen(ctx: ScreenCtx) {
    GenesisScreen(
        title = "My Contributions",
        subtitle = "REVIEW STATUS",
        glyph = Glyph.LIBRARY,
        onBack = ctx.onBack,
    ) {
        NoticeCard(
            "UNAVAILABLE · NO SUBMISSIONS STORE",
            "The backend keeps no public submission records, so this screen has nothing real to show. No review status is invented.",
            Tone.ERROR,
        )
    }
}

// Personal Memory & History (Stitch: personal_memory_history)
@Composable
fun MemoryScreen(ctx: ScreenCtx) {
    val memories = rememberRemote("memory-list") { ctx.api.memoryList() }
    val history = rememberRemote("memory-history") { ctx.api.chatHistory() }
    var draft by remember { mutableStateOf("") }
    var saving by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()

    fun add() {
        val content = draft.trim()
        if (content.isEmpty() || saving) return
        saving = true
        message = null
        scope.launch {
            when (val result = ctx.api.memoryAdd(content)) {
                is ApiResult.Ok -> {
                    draft = ""
                    message = "Stored as unverified memory."
                    memories.retry()
                }
                is ApiResult.Failure -> message = result.message
            }
            saving = false
        }
    }

    fun remove(item: MemoryItem) {
        scope.launch {
            when (val result = ctx.api.memoryDelete(item.id)) {
                is ApiResult.Ok -> memories.retry()
                is ApiResult.Failure -> message = result.message
            }
        }
    }

    GenesisScreen(
        title = "Personal Memory",
        subtitle = "PRIVATE & ISOLATED",
        glyph = Glyph.MEMORY,
        tag = "PRIVATE" to Tone.SUCCESS,
        onBack = ctx.onBack,
    ) {
        NoticeCard(
            "ISOLATED TO YOUR ACCOUNT",
            "Every read is scoped to your user id. Credential-shaped content is refused by the backend.",
            Tone.SUCCESS,
        )

        SectionTitle("Saved Research Notes")
        LoadView(memories) { list ->
            if (list.isEmpty()) {
                EmptyBlock("No memory stored yet. Add one below; memory is opt-in.")
            } else {
                list.forEach { item ->
                    CardBox {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Tag(item.verification.ifBlank { "unverified" }, memoryTone(item.verification))
                            Text(
                                item.createdAt.ifBlank { "" },
                                style = GenesisType.MonoSm,
                                color = GenesisPalette.OnSurfaceMuted,
                                modifier = Modifier.weight(1f).padding(start = 8.dp),
                            )
                            Text(
                                "DELETE",
                                style = GenesisType.MonoSm,
                                color = GenesisPalette.Error,
                                modifier = Modifier.clickable { remove(item) },
                            )
                        }
                        Text(item.content, style = GenesisType.BodyMd, color = GenesisPalette.OnSurface)
                    }
                }
            }
        }

        GenesisField("New note", draft, { draft = it }, "Focus area, dataset, or constraint", onDone = { add() })
        PrimaryButton("Store memory", { add() }, enabled = draft.isNotBlank(), loading = saving)
        message?.let { NoticeCard("MEMORY", it, Tone.MUTED) }

        SectionTitle("Conversation History")
        LoadView(history) { json ->
            val conversations = (json.list("conversations") ?: json.list("history"))?.objects().orEmpty()
            if (conversations.isEmpty()) {
                EmptyBlock("The backend returned no stored conversations.")
            } else {
                conversations.take(12).forEach { row ->
                    CardBox {
                        Text(row.str("title", row.str("preview", "Conversation")), style = GenesisType.TitleMd, color = GenesisPalette.OnSurface)
                        InfoRow("at", row.str("created_at", row.str("timestamp", "-")).take(16))
                    }
                }
            }
        }
    }
}

private fun memoryTone(label: String): Tone = when (label.lowercase()) {
    "verified" -> Tone.SUCCESS
    "user_provided" -> Tone.PRIMARY
    "hypothesis" -> Tone.ACCENT
    else -> Tone.MUTED
}

// Notifications, Profile & Privacy (Stitch: notifications_profile_privacy)
@Composable
fun ProfileScreen(ctx: ScreenCtx) {
    val me = rememberRemote("profile-me") { ctx.api.me() }
    val memories = rememberRemote("profile-memory") { ctx.api.memoryList() }

    GenesisScreen(
        title = "Profile & Privacy",
        subtitle = "ACCOUNT · PRIVACY",
        glyph = Glyph.PROFILE,
        bottom = { PublicNav(ctx, Route.Profile) },
    ) {
        CardBox(tone = Tone.PRIMARY) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconTile(Glyph.PERSON, Tone.PRIMARY, 40.dp)
                Column(Modifier.weight(1f).padding(start = 8.dp)) {
                    Text(ctx.username.ifBlank { "researcher" }, style = GenesisType.TitleMd, color = GenesisPalette.OnSurface)
                    Text(ctx.role.uppercase(), style = GenesisType.MonoSm, color = GenesisPalette.Accent)
                }
                Tag(if (ctx.isAdmin) "ADMIN" else "PUBLIC", if (ctx.isAdmin) Tone.ACCENT else Tone.MUTED)
            }
        }

        SectionTitle("Account")
        LoadView(me) { json ->
            val user = json.obj("user") ?: json
            CardBox {
                InfoRow("username", user.str("username", ctx.username))
                InfoRow("email", user.str("email", "-"))
                InfoRow("role", user.str("role", ctx.role))
                InfoRow("created", user.str("created_at", "-").take(10))
                InfoRow("last login", user.str("last_login", "-").take(16))
            }
        }

        SectionTitle("Privacy & Isolation")
        NoticeCard(
            "PRIVATE MEMORY & CHATS",
            "Your conversations and memory are scoped to your user id on the backend. Other public users cannot read them through the API.",
            Tone.SUCCESS,
        )
        LoadView(memories) { list -> InfoRow("stored memories", "${list.size}") }

        SectionTitle("Usage")
        NoticeCard(
            "PER-USER TOKEN USAGE IS NOT EXPOSED",
            "The backend tracks a global request count (/api/status) and an admin-only per-user counter. The app will not show a token budget it cannot read.",
            Tone.MUTED,
        )

        GhostButton("Sign out", { ctx.onSignOut() }, Tone.ERROR)
    }
}
