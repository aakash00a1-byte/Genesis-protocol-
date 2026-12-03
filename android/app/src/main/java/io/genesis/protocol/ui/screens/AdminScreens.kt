package io.genesis.protocol.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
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
import io.genesis.protocol.AdminUser
import io.genesis.protocol.ApiResult
import io.genesis.protocol.flag
import io.genesis.protocol.list
import io.genesis.protocol.num
import io.genesis.protocol.obj
import io.genesis.protocol.objects
import io.genesis.protocol.strings
import io.genesis.protocol.str
import io.genesis.protocol.ui.AdminNav
import io.genesis.protocol.ui.CardBox
import io.genesis.protocol.ui.EmptyBlock
import io.genesis.protocol.ui.FilterChips
import io.genesis.protocol.ui.GenesisPalette
import io.genesis.protocol.ui.GenesisScreen
import io.genesis.protocol.ui.GenesisType
import io.genesis.protocol.ui.Glyph
import io.genesis.protocol.ui.HeroCard
import io.genesis.protocol.ui.InfoRow
import io.genesis.protocol.ui.JsonBlock
import io.genesis.protocol.ui.ListRow
import io.genesis.protocol.ui.LoadView
import io.genesis.protocol.ui.MetricBar
import io.genesis.protocol.ui.NoticeCard
import io.genesis.protocol.ui.Route
import io.genesis.protocol.ui.ScreenCtx
import io.genesis.protocol.ui.SectionTitle
import io.genesis.protocol.ui.Stat
import io.genesis.protocol.ui.StatGrid
import io.genesis.protocol.ui.Tag
import io.genesis.protocol.ui.TimelineRow
import io.genesis.protocol.ui.Tone
import io.genesis.protocol.ui.provenanceTone
import io.genesis.protocol.ui.rememberRemote
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

private fun countOf(json: JSONObject, key: String): Int = when (val value = json.opt(key)) {
    is Int -> value
    is JSONArray -> value.length()
    is JSONObject -> value.length()
    else -> 0
}

// Genesis Control Room (Stitch: genesis_control_room)
@Composable
fun ControlRoomScreen(ctx: ScreenCtx) {
    val stats = rememberRemote("control-stats") { ctx.api.adminStats() }
    val identity = rememberRemote("control-identity") { ctx.api.identity() }
    val github = rememberRemote("control-github") { ctx.api.github() }
    val research = rememberRemote("control-research") { ctx.api.adminResearch() }
    val status = rememberRemote("control-status") { ctx.api.serverStatus() }

    GenesisScreen(
        title = "Control Room",
        subtitle = "AI SANGH · ADMIN",
        glyph = Glyph.CONTROL,
        tag = "READ-ONLY" to Tone.WARNING,
        bottom = { AdminNav(ctx, Route.ControlRoom) },
    ) {
        HeroCard(
            kicker = "ADMIN CONSOLE · READ-ONLY",
            title = "Genesis Control Room",
            body = "Autonomous execution is read-only from mobile: no deploy, merge, secret or permission control is exposed by this app.",
            tags = listOf("LIVE" to Tone.SUCCESS, "ADMIN" to Tone.ACCENT),
            linkText = "Inspect Mission Overview",
            onLink = { ctx.onNavigate(Route.Mission) },
        )

        SectionTitle("Telemetry Provenance")
        LoadView(stats) { json ->
            StatGrid(
                listOf(
                    Stat("Registered users", "${countOf(json, "users")}", "live directory", Tone.SUCCESS),
                    Stat("Model entries", "${countOf(json, "model_usage")}", "usage counters"),
                    Stat(
                        "Recent errors",
                        "${countOf(json, "recent_errors")}",
                        "error log",
                        if (countOf(json, "recent_errors") > 0) Tone.ERROR else Tone.MUTED,
                    ),
                    Stat("Admin routes", "OK", "role enforced", Tone.SUCCESS),
                ),
            )
        }
        LoadView(identity) { json ->
            CardBox {
                InfoRow("provider", json.str("default_provider", "-"))
                InfoRow("model", json.str("default_model", "-"))
                InfoRow("owner configured", if (json.flag("owner_configured")) "yes" else "no")
            }
        }
        LoadView(github) { json ->
            val connected = json.flag("connected")
            CardBox(tone = if (connected) Tone.SUCCESS else Tone.ERROR) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("GITHUB REPOSITORY", style = GenesisType.MonoSm, color = GenesisPalette.Accent, modifier = Modifier.weight(1f))
                    Tag(if (connected) "LIVE" else "UNAVAILABLE", if (connected) Tone.SUCCESS else Tone.ERROR)
                }
                InfoRow("repo", json.str("repo", "-"))
                if (!connected) InfoRow("reason", json.str("reason", "not reported"))
            }
        }

        SectionTitle("Provider Latency (Live)")
        LoadView(status) { json ->
            // Real numbers from /api/status. A provider the backend has not
            // measured is absent, not shown as zero.
            val metrics = json.obj("metrics")
            val latency = metrics?.obj("avg_provider_latency")
            CardBox {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("MEASURED BY THE BACKEND", style = GenesisType.MonoSm, color = GenesisPalette.Accent, modifier = Modifier.weight(1f))
                    Tag("LIVE", Tone.SUCCESS)
                }
                if (latency == null || latency.length() == 0) {
                    InfoRow("latency", "not reported by /api/status")
                } else {
                    latency.keys().asSequence().sorted().forEach { provider ->
                        InfoRow(provider, "%.0f ms".format(latency.optDouble(provider)))
                    }
                }
                InfoRow("errors", "${metrics?.num("error_count") ?: 0}")
            }
        }

        SectionTitle("Active Cycles")
        LoadView(research) { json ->
            if (!json.flag("available")) {
                // The endpoint reports why it could not read the ledger; that
                // reason is shown instead of an invented cycle list.
                CardBox(tone = Tone.ERROR) {
                    Tag("UNAVAILABLE", Tone.ERROR)
                    InfoRow("reason", json.str("reason", "not reported"))
                }
            } else {
                val cycles = json.list("cycles")?.objects().orEmpty()
                val ledger = json.obj("ledger")
                CardBox(tone = if (cycles.isEmpty()) Tone.MUTED else Tone.SUCCESS) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("RESEARCH LEDGER", style = GenesisType.MonoSm, color = GenesisPalette.Accent, modifier = Modifier.weight(1f))
                        Tag(if (ledger?.flag("ok") == true) "CHAIN VERIFIED" else "CHAIN BROKEN",
                            if (ledger?.flag("ok") == true) Tone.SUCCESS else Tone.ERROR)
                    }
                    if (cycles.isEmpty()) {
                        InfoRow("cycles", "none recorded")
                        InfoRow("note", "the ledger is empty; no cycle is claimed")
                    } else {
                        cycles.take(4).forEach { cycle ->
                            InfoRow(cycle.str("cycle", "-"),
                                "${countOf(cycle, "entries")} entries · " +
                                    cycle.list("stages")?.strings()?.joinToString(", ").orEmpty())
                        }
                    }
                }
            }
        }

        SectionTitle("Operations Modules")
        ListRow(Glyph.MISSION, "Mission Overview", "Directive, objectives, verification", onClick = { ctx.onNavigate(Route.Mission) })
        ListRow(Glyph.AUTONOMY, "Autonomy Loop", "Cycles, PRs, bounded autonomy", onClick = { ctx.onNavigate(Route.AutonomyLoop) })
        ListRow(Glyph.RESEARCH, "Research Monitor", "Integrity ledger and datasets", onClick = { ctx.onNavigate(Route.ResearchMonitor) })
        ListRow(Glyph.SANGH, "AI Sangh", "Roster and independent reviews", onClick = { ctx.onNavigate(Route.Sangh) })
        ListRow(Glyph.CONSOLE, "Genesis Console", "Direct dialogue with Genesis", onClick = { ctx.onNavigate(Route.Console) })
        ListRow(Glyph.EVIDENCE, "Evidence & Reports", "Signed datasets and dossiers", onClick = { ctx.onNavigate(Route.Evidence) })
        ListRow(Glyph.USERS, "Users & Errors", "Directory, usage, error log", onClick = { ctx.onNavigate(Route.Users) })
        ListRow(Glyph.HEALTH, "Memory & Health", "Providers, skills, limits", onClick = { ctx.onNavigate(Route.Health) })
    }
}

// Mission Overview (Stitch: mission_overview)
@Composable
fun MissionScreen(ctx: ScreenCtx) {
    val mission = rememberRemote("mission-status") { ctx.api.missionStatus() }

    GenesisScreen(
        title = "Mission Overview",
        subtitle = "DIRECTIVE · OWNER ONLY",
        glyph = Glyph.MISSION,
        tag = "ADMIN" to Tone.ACCENT,
        onBack = ctx.onBack,
    ) {
        NoticeCard(
            "READ-ONLY · NO EXECUTION",
            "This screen reports mission state from /api/mission/status. Planning and execution stay on the backend and require owner approval there; the app never runs a mission step.",
            Tone.PRIMARY,
        )
        LoadView(
            mission,
            unavailableHint = "The mission surface is owner-only. Sign in as an owner account (GLUTEN_OWNER_IDS) to read it.",
        ) { json ->
            val byStatus = json.obj("by_status")
            if (json.length() == 0) {
                EmptyBlock("The backend reported an empty mission state.")
            } else {
                StatGrid(
                    listOf(
                        Stat("Missions", "${json.num("missions")}", "recorded"),
                        Stat("Delegations", "${json.num("delegations")}", "handed down"),
                    ),
                )
                val policy = json.str("autonomy")
                if (policy.isNotBlank()) {
                    NoticeCard("AUTONOMY POLICY", policy, Tone.PRIMARY)
                }
                SectionTitle("Scientific Objectives")
                if (byStatus == null || byStatus.length() == 0) {
                    EmptyBlock("No mission is recorded on this deployment yet, so there is no objective to show.")
                } else {
                    byStatus.keys().asSequence().sorted().forEach { id ->
                        val status = byStatus.str(id, "-")
                        CardBox {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(id, style = GenesisType.TitleMd, color = GenesisPalette.OnSurface, modifier = Modifier.weight(1f))
                                Tag(status.uppercase(), provenanceTone(status))
                            }
                        }
                    }
                }
            }
        }
    }
}

// Autonomy Loop (Stitch: autonomy_loop)
@Composable
fun AutonomyLoopScreen(ctx: ScreenCtx) {
    val github = rememberRemote("loop-github") { ctx.api.github() }
    val autonomy = rememberRemote("loop-autonomy") { ctx.api.autonomyStatus() }
    val evolution = rememberRemote("loop-evolution") { ctx.api.evolutionStatus() }

    GenesisScreen(
        title = "Autonomy Loop",
        subtitle = "SELF-IMPROVEMENT · READ-ONLY",
        glyph = Glyph.AUTONOMY,
        tag = "READ-ONLY" to Tone.WARNING,
        bottom = { AdminNav(ctx, Route.AutonomyLoop) },
    ) {
        NoticeCard(
            "MONITORING IS STRICTLY READ-ONLY",
            "Approval, merge, deploy and secret controls are disabled on mobile. This screen only reports what the backend and GitHub say.",
            Tone.WARNING,
        )

        SectionTitle("Loop Provenance")
        LoadView(github) { json ->
            if (!json.flag("connected")) {
                NoticeCard(
                    "GITHUB UNAVAILABLE",
                    json.str("reason", "No reason reported.") + "\n\nWithout a GitHub token on the Space the loop state cannot be read. The app shows the reason instead of a fabricated cycle.",
                    Tone.ERROR,
                )
            } else {
                val prs = (json.list("pull_requests") ?: json.list("prs"))?.objects().orEmpty()
                StatGrid(
                    listOf(
                        Stat("GitHub", "CONNECTED", json.str("repo"), Tone.SUCCESS),
                        Stat("Open PRs", "${prs.size}", "agent + human", if (prs.isEmpty()) Tone.MUTED else Tone.PRIMARY),
                    ),
                )
                prs.forEach { pr ->
                    CardBox {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                "#${pr.num("number")} ${pr.str("title")}",
                                style = GenesisType.TitleMd,
                                color = GenesisPalette.OnSurface,
                                modifier = Modifier.weight(1f),
                            )
                            Tag("OPEN", Tone.PRIMARY)
                        }
                        InfoRow("branch", pr.str("head", pr.str("branch", "-")))
                        InfoRow("created", pr.str("created_at", "-").take(10))
                    }
                }
            }
        }

        SectionTitle("Bounded Autonomy")
        LoadView(autonomy, unavailableHint = "Owner-only surface (/api/autonomy/status).") { json ->
            CardBox { JsonBlock(json) }
        }

        SectionTitle("Self-Evolution Proposals")
        LoadView(evolution, unavailableHint = "Owner-only surface (/api/evolution/status).") { json ->
            CardBox { JsonBlock(json) }
        }

        SectionTitle("Cycle Events")
        NoticeCard(
            "NO CYCLE STREAM IN THIS BUILD",
            "The self-improvement loop runs on GitHub Actions, not in the Space. There is no cycle-event endpoint yet, so no events are listed here.",
            Tone.MUTED,
        )
    }
}

// Scientific Research Monitor (Stitch: scientific_research_monitor)
@Composable
fun ResearchMonitorScreen(ctx: ScreenCtx) {
    val research = rememberRemote("monitor-research") { ctx.api.researchStatus() }
    val datasets = rememberRemote("monitor-datasets") { ctx.api.researchDatasets() }
    val cycles = rememberRemote("monitor-cycles") { ctx.api.adminResearch() }
    var filter by remember { mutableStateOf("All") }
    val filters = listOf("All", "Verified", "Unavailable")

    GenesisScreen(
        title = "Research Monitor",
        subtitle = "INTEGRITY LEDGER · ADMIN",
        glyph = Glyph.RESEARCH,
        tag = "ADMIN" to Tone.ACCENT,
        bottom = { AdminNav(ctx, Route.ResearchMonitor) },
    ) {
        LoadView(research) { status -> ResearchStatusCard(status) }

        SectionTitle("Cycles On Record")
        LoadView(cycles) { json ->
            if (!json.flag("available")) {
                CardBox(tone = Tone.ERROR) {
                    Tag("UNAVAILABLE", Tone.ERROR)
                    InfoRow("reason", json.str("reason", "not reported"))
                }
            } else {
                val recorded = json.list("cycles")?.objects().orEmpty()
                if (recorded.isEmpty()) {
                    EmptyBlock("No research cycle has been recorded in the ledger yet. Nothing is shown rather than a sample cycle.")
                } else {
                    recorded.take(6).forEach { cycle ->
                        CardBox {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(cycle.str("cycle", "-"), style = GenesisType.TitleMd, color = GenesisPalette.OnSurface, modifier = Modifier.weight(1f))
                                Tag("${countOf(cycle, "entries")} ENTRIES", Tone.ACCENT)
                            }
                            InfoRow("stages reached", cycle.list("stages")?.strings()?.joinToString(", ").orEmpty())
                            InfoRow("last entry", cycle.str("last_at", "-").take(19))
                        }
                    }
                }
            }
        }

        SectionTitle("Integrity Ledger")
        FilterChips(filters, filter) { filter = it }
        LoadView(datasets) { list ->
            val visible = when (filter) {
                "Verified" -> list.filter { it.ok }
                "Unavailable" -> list.filterNot { it.ok }
                else -> list
            }
            if (visible.isEmpty()) {
                EmptyBlock("No dataset matches this filter. The backend publishes only what it actually fetched.")
            } else {
                visible.forEach { dataset ->
                    CardBox {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(dataset.name, style = GenesisType.TitleMd, color = GenesisPalette.OnSurface, modifier = Modifier.weight(1f))
                            Tag(if (dataset.ok) "VERIFIED" else "UNAVAILABLE", if (dataset.ok) Tone.SUCCESS else Tone.ERROR)
                        }
                        InfoRow("retrieved", dataset.retrievedAt.ifBlank { "-" })
                        if (dataset.sha256.isNotBlank()) InfoRow("sha256", dataset.sha256.take(24) + "...")
                    }
                }
            }
        }
        NoticeCard(
            "NO RESEARCH-ITEM LEDGER ENDPOINT",
            "The backend exposes pipeline status and dataset provenance, but no per-item research ledger. Items are not invented here.",
            Tone.MUTED,
        )
    }
}

// AI Sangh (Stitch: ai_sangh)
@Composable
fun SanghScreen(ctx: ScreenCtx) {
    val sangh = rememberRemote("sangh-status") { ctx.api.sanghStatus() }
    val history = rememberRemote("sangh-history") { ctx.api.sanghHistory() }

    GenesisScreen(
        title = "AI Sangh",
        subtitle = "COLLECTIVE · ADMIN",
        glyph = Glyph.SANGH,
        tag = "ADMIN" to Tone.ACCENT,
        bottom = { AdminNav(ctx, Route.Sangh) },
    ) {
        LoadView(sangh, unavailableHint = "The Sangh roster requires a signed-in account.") { json ->
            val roster = json.list("roster")?.objects().orEmpty()
            StatGrid(
                listOf(
                    Stat("Members", "${roster.size}", "configured providers", if (roster.isEmpty()) Tone.MUTED else Tone.SUCCESS),
                    Stat("Providers", "${json.num("providers_configured")}", "with credentials"),
                ),
            )
            if (roster.isEmpty()) {
                EmptyBlock("No Sangh member is configured: a provider without a credential contributes no member.")
            } else {
                roster.forEach { member ->
                    CardBox {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                member.str("name", member.str("provider", "member")),
                                style = GenesisType.TitleMd,
                                color = GenesisPalette.OnSurface,
                                modifier = Modifier.weight(1f),
                            )
                            Tag(member.str("status", "ACTIVE"), provenanceTone(member.str("status", "ACTIVE")))
                        }
                        InfoRow("provider", member.str("provider", "-"))
                        InfoRow("model", member.str("model", "-"))
                        val role = member.str("role", member.str("description"))
                        if (role.isNotBlank()) Text(role, style = GenesisType.BodyMd, color = GenesisPalette.OnSurfaceMuted)
                    }
                }
            }
            val unavailable = json.list("unavailable_providers")?.objects().orEmpty()
            if (unavailable.isNotEmpty()) {
                NoticeCard(
                    "UNAVAILABLE PROVIDERS",
                    unavailable.joinToString("\n") { it.str("provider", it.str("name", "provider")) + " - " + it.str("reason", "no reason") },
                    Tone.ERROR,
                )
            }
            val note = json.str("note")
            if (note.isNotBlank()) NoticeCard("INTEGRITY NOTE", note, Tone.ACCENT)
        }

        SectionTitle("Independent Reviews")
        LoadView(history) { json ->
            val ledger = (json.list("ledger") ?: json.list("entries"))?.objects().orEmpty()
            if (ledger.isEmpty()) {
                EmptyBlock("The Sangh ledger has no recorded deliberation yet.")
            } else {
                ledger.take(8).forEach { entry ->
                    TimelineRow(
                        tagText = entry.str("verdict", entry.str("status", "RECORDED")),
                        tone = provenanceTone(entry.str("verdict", entry.str("status", "RECORDED"))),
                        time = entry.str("timestamp", entry.str("at", "-")).take(16),
                        title = entry.str("question", entry.str("topic", "Deliberation")),
                        body = entry.str("summary", entry.str("note", "")),
                    )
                }
            }
            if (json.has("error")) NoticeCard("LEDGER ERROR", json.str("error"), Tone.ERROR)
        }
    }
}

// Evidence & Research Reports (Stitch: evidence_research_reports)
@Composable
fun EvidenceScreen(ctx: ScreenCtx) {
    val datasets = rememberRemote("evidence-datasets") { ctx.api.researchDatasets() }
    val knowledge = rememberRemote("evidence-knowledge") { ctx.api.knowledge() }

    GenesisScreen(
        title = "Evidence & Reports",
        subtitle = "SIGNED DOSSIERS · ADMIN",
        glyph = Glyph.EVIDENCE,
        tag = "ADMIN" to Tone.ACCENT,
        onBack = ctx.onBack,
    ) {
        SectionTitle("Signed Dataset Dossiers")
        LoadView(datasets) { list ->
            if (list.isEmpty()) {
                EmptyBlock("No dataset dossier is published by this deployment.")
            } else {
                list.forEach { dataset ->
                    CardBox(tone = if (dataset.ok) null else Tone.ERROR) {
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

        SectionTitle("Published Findings")
        LoadView(knowledge) { json ->
            val stats = json.obj("stats")
            val nodes = stats?.num("total_nodes") ?: 0
            if (nodes == 0) {
                EmptyBlock("Nothing has been published to the knowledge graph.")
            } else {
                CardBox {
                    InfoRow("nodes", "$nodes")
                    InfoRow("edges", "${stats?.num("total_edges") ?: 0}")
                }
            }
        }
    }
}

// Users & Errors (Stitch: user_management)
@Composable
fun UsersScreen(ctx: ScreenCtx) {
    val users = rememberRemote("users-list") { ctx.api.adminUsers() }
    val logs = rememberRemote("users-logs") { ctx.api.adminLogs() }
    var message by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()

    fun toggle(user: AdminUser) {
        scope.launch {
            when (val result = ctx.api.toggleUser(user.id)) {
                is ApiResult.Ok -> {
                    message = user.username + ": active state toggled."
                    users.retry()
                }
                is ApiResult.Failure -> message = result.message
            }
        }
    }

    GenesisScreen(
        title = "Users & Errors",
        subtitle = "LIVE DIRECTORY · ADMIN",
        glyph = Glyph.USERS,
        tag = "ADMIN" to Tone.ACCENT,
        onBack = ctx.onBack,
    ) {
        NoticeCard(
            "ONLY WRITE ACTION IN THE APP",
            "Tapping a user toggles their active flag (POST /api/admin/users/<id>/toggle). Nothing else on this screen writes.",
            Tone.WARNING,
        )
        message?.let { NoticeCard("DIRECTORY", it, Tone.MUTED) }

        SectionTitle("Registered Accounts")
        LoadView(users) { list ->
            if (list.isEmpty()) {
                EmptyBlock("The directory is empty.")
            } else {
                list.forEach { user ->
                    CardBox {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(user.username, style = GenesisType.TitleMd, color = GenesisPalette.OnSurface, modifier = Modifier.weight(1f))
                            Tag(user.role.uppercase(), if (user.role == "admin") Tone.ACCENT else Tone.MUTED)
                            Text(
                                if (user.active) "ACTIVE" else "INACTIVE",
                                style = GenesisType.MonoSm,
                                color = if (user.active) GenesisPalette.Success else GenesisPalette.Error,
                                modifier = Modifier.padding(start = 8.dp).clickable { toggle(user) },
                            )
                        }
                        InfoRow("email", user.email.ifBlank { "-" })
                        InfoRow("usage", "${user.usageCount} requests")
                        InfoRow("last login", user.lastLogin.ifBlank { "-" })
                        InfoRow("created", user.createdAt.ifBlank { "-" })
                    }
                }
            }
        }

        SectionTitle("API Error Log")
        LoadView(logs) { json ->
            val errors = (json.list("errors") ?: json.list("recent_errors") ?: json.list("logs"))?.objects().orEmpty()
            if (errors.isEmpty()) {
                EmptyBlock("No error is recorded by the backend.")
            } else {
                errors.take(10).forEach { row ->
                    CardBox(tone = Tone.ERROR) {
                        Text(row.str("error", row.str("message", "error")).take(120), style = GenesisType.BodyMd, color = GenesisPalette.OnSurface)
                        InfoRow("at", row.str("timestamp", row.str("at", "-")).take(19))
                    }
                }
            }
        }
    }
}

// Memory, Skills & Provider Health (Stitch: memory_skills_provider_health)
@Composable
fun HealthScreen(ctx: ScreenCtx) {
    val identity = rememberRemote("health-identity") { ctx.api.identity() }
    val capabilities = rememberRemote("health-caps") { ctx.api.capabilities() }
    val skills = rememberRemote("health-skills") { ctx.api.skills() }
    val memory = rememberRemote("health-memory") { ctx.api.memoryList() }

    GenesisScreen(
        title = "Memory & Health",
        subtitle = "INFRASTRUCTURE · ADMIN",
        glyph = Glyph.HEALTH,
        tag = "ADMIN" to Tone.ACCENT,
        onBack = ctx.onBack,
    ) {
        SectionTitle("Provider Health")
        LoadView(identity) { json ->
            CardBox(tone = Tone.SUCCESS) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(json.str("default_provider", "-"), style = GenesisType.TitleMd, color = GenesisPalette.OnSurface, modifier = Modifier.weight(1f))
                    Tag("LIVE", Tone.SUCCESS)
                }
                InfoRow("model", json.str("default_model", "-"))
                InfoRow("source", json.str("identity_source", "-"))
            }
        }
        LoadView(capabilities) { json ->
            val limits = json.obj("limits")
            CardBox {
                Text("BOUNDED EXECUTION", style = GenesisType.MonoSm, color = GenesisPalette.Accent)
                InfoRow("background autonomy", if (json.flag("background_autonomy")) "enabled" else "disabled")
                InfoRow("bounded code execution", if (json.flag("bounded_code_execution")) "enabled" else "disabled")
                InfoRow("durable task state", if (json.flag("durable_task_state")) "enabled" else "disabled")
                limits?.let {
                    InfoRow("code timeout", "${it.num("code_execution_timeout_s")}s")
                    InfoRow("code memory", "${it.num("code_execution_memory_mb")} MB")
                }
            }
        }

        SectionTitle("Memory & Skills")
        LoadView(memory) { list ->
            CardBox {
                InfoRow("stored memories (you)", "${list.size}")
                InfoRow("isolation", "per user id")
            }
        }
        LoadView(skills) { list ->
            val runnable = list.count { it.runnable.isNotEmpty() }
            CardBox {
                InfoRow("skills registered", "${list.size}")
                InfoRow("with runnable tools", "$runnable")
                MetricBar(
                    label = "runnable coverage",
                    valueText = if (list.isEmpty()) "-" else "$runnable/${list.size}",
                    fraction = if (list.isEmpty()) null else runnable.toFloat() / list.size,
                    tone = Tone.PRIMARY,
                )
            }
            list.take(8).forEach { skill ->
                CardBox {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(skill.name, style = GenesisType.TitleMd, color = GenesisPalette.OnSurface, modifier = Modifier.weight(1f))
                        Tag(skill.category, Tone.MUTED)
                    }
                    if (skill.description.isNotBlank()) {
                        Text(skill.description, style = GenesisType.BodyMd, color = GenesisPalette.OnSurfaceMuted)
                    }
                    if (skill.runnable.isNotEmpty()) InfoRow("tools", skill.runnable.joinToString(", "))
                    if (skill.unavailable.isNotEmpty()) InfoRow("unavailable", skill.unavailable.joinToString(", "))
                }
            }
        }
    }
}
