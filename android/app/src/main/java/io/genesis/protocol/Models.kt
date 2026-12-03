package io.genesis.protocol

import org.json.JSONArray
import org.json.JSONObject

// Tolerant parsers: the backend is the source of truth, and a missing field must
// degrade to an empty value, never to an invented one.

fun JSONObject.str(key: String, fallback: String = ""): String =
    optString(key, fallback).ifBlank { fallback }

fun JSONObject.num(key: String): Int = optInt(key, 0)

fun JSONObject.flag(key: String): Boolean = optBoolean(key, false)

fun JSONObject.obj(key: String): JSONObject? = optJSONObject(key)

fun JSONObject.list(key: String): JSONArray? = optJSONArray(key)

fun JSONArray.objects(): List<JSONObject> = (0 until length()).mapNotNull { optJSONObject(it) }

fun JSONArray.strings(): List<String> = (0 until length()).mapNotNull { optString(it).ifBlank { null } }

data class ChatReply(
    val text: String,
    val provider: String = "",
    val model: String = "",
    val mode: String = "",
    val toolsUsed: List<String> = emptyList(),
) {
    companion object {
        fun from(json: JSONObject): ChatReply = ChatReply(
            text = json.str("response").ifBlank { "The agent returned an empty reply." },
            provider = json.str("provider", json.str("provider_used")),
            model = json.str("model"),
            mode = json.str("mode"),
            toolsUsed = json.list("tools_used")?.strings().orEmpty(),
        )
    }
}

data class MemoryItem(
    val id: String,
    val content: String,
    val createdAt: String,
    val verification: String,
    val source: String,
) {
    companion object {
        fun from(json: JSONObject) = MemoryItem(
            id = json.str("id", json.str("memory_id")),
            content = json.str("content"),
            createdAt = json.str("created_at").take(19),
            verification = json.str("verification", "unverified"),
            source = json.str("source", "user"),
        )
    }
}

data class AdminUser(
    val id: Int,
    val username: String,
    val email: String,
    val role: String,
    val createdAt: String,
    val lastLogin: String,
    val usageCount: Int,
    val active: Boolean,
) {
    companion object {
        fun from(json: JSONObject) = AdminUser(
            id = json.num("id"),
            username = json.str("username"),
            email = json.str("email"),
            role = json.str("role", "user"),
            createdAt = json.str("created_at").take(10),
            lastLogin = json.str("last_login").take(16),
            usageCount = json.num("usage_count"),
            active = json.optInt("is_active", 1) == 1 || json.flag("is_active"),
        )
    }
}

data class SkillInfo(
    val name: String,
    val category: String,
    val description: String,
    val runnable: List<String>,
    val unavailable: List<String>,
) {
    companion object {
        fun from(json: JSONObject) = SkillInfo(
            name = json.str("name"),
            category = json.str("category", "general"),
            description = json.str("description"),
            runnable = json.list("runnable_tools")?.strings().orEmpty(),
            unavailable = json.list("unavailable_tools")?.strings().orEmpty(),
        )
    }
}

data class DatasetInfo(
    val name: String,
    val ok: Boolean,
    val retrievedAt: String,
    val sha256: String,
) {
    companion object {
        fun from(name: String, json: JSONObject) = DatasetInfo(
            name = name,
            ok = json.flag("ok"),
            retrievedAt = json.str("retrieved_at").take(19),
            sha256 = json.str("sha256"),
        )
    }
}

data class GithubStatus(
    val connected: Boolean,
    val reason: String,
    val repo: String,
    val tokenPresent: Boolean,
    val openPrs: List<PrInfo>,
) {
    data class PrInfo(val number: Int, val title: String, val branch: String, val createdAt: String)

    companion object {
        fun from(json: JSONObject) = GithubStatus(
            connected = json.flag("connected"),
            reason = json.str("reason"),
            repo = json.str("repo"),
            tokenPresent = json.flag("token_present"),
            openPrs = (json.list("pull_requests") ?: json.list("prs"))?.objects()?.map {
                PrInfo(
                    number = it.num("number"),
                    title = it.str("title"),
                    branch = it.str("head", it.str("branch")),
                    createdAt = it.str("created_at").take(10),
                )
            }.orEmpty(),
        )
    }
}

data class ResearchStatus(
    val benchmarkProblems: Int,
    val leanAvailable: Boolean,
    val stages: List<String>,
    val capabilities: List<Pair<String, Boolean>>,
    val nonClaims: List<String>,
) {
    companion object {
        fun from(json: JSONObject): ResearchStatus {
            val caps = mutableListOf<Pair<String, Boolean>>()
            json.obj("capabilities")?.let { c ->
                c.keys().forEach { caps += it to c.flag(it) }
            }
            return ResearchStatus(
                benchmarkProblems = json.num("benchmark_problems"),
                leanAvailable = json.flag("lean_available"),
                stages = json.list("stages")?.strings().orEmpty(),
                capabilities = caps,
                nonClaims = json.list("non_claims")?.strings().orEmpty(),
            )
        }
    }
}
