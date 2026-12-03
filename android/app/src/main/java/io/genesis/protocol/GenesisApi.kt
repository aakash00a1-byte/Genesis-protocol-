package io.genesis.protocol

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.IOException
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

/** Either a value or a message the UI can show as-is. */
sealed interface ApiResult<out T> {
    data class Ok<T>(val value: T) : ApiResult<T>
    data class Failure(val message: String, val unauthorized: Boolean = false) : ApiResult<Nothing>
}

data class Session(val token: String, val username: String, val role: String)

/**
 * Talks to the deployed Flask API with the same contract the web UI uses.
 * Every call is read-only unless the screen explicitly offers an action
 * (chat, memory add/delete, user toggle). Nothing here merges, deploys or
 * changes a secret: those endpoints are not exposed to the mobile app.
 */
class GenesisApi(private val baseUrl: String, private val token: String? = null) {

    private val client = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(120, TimeUnit.SECONDS)
        .build()

    // ---- auth -------------------------------------------------------------

    suspend fun login(username: String, password: String): ApiResult<Session> {
        val body = JSONObject().put("username", username).put("password", password)
        return post("/api/auth/login", body) { it.toSession() }
    }

    suspend fun register(
        username: String,
        email: String,
        password: String,
        inviteCode: String? = null,
    ): ApiResult<Session> {
        val body = JSONObject()
            .put("username", username)
            .put("email", email)
            .put("password", password)
        if (!inviteCode.isNullOrBlank()) body.put("invite_code", inviteCode.trim())
        return post("/api/auth/register", body) { it.toSession() }
    }

    private fun JSONObject.toSession(): Session = Session(
        token = str("token"),
        username = obj("user")?.str("username").orEmpty(),
        role = obj("user")?.str("role").orEmpty(),
    )

    // ---- chat -------------------------------------------------------------

    suspend fun chat(message: String): ApiResult<ChatReply> {
        val body = JSONObject().put("message", message)
        return post("/api/chat", body) { ChatReply.from(it) }
    }

    // ---- read-only surfaces ----------------------------------------------

    suspend fun identity(): ApiResult<JSONObject> = get("/api/identity")
    suspend fun capabilities(): ApiResult<JSONObject> = get("/api/capabilities")
    suspend fun serverStatus(): ApiResult<JSONObject> = get("/api/status")
    suspend fun github(): ApiResult<JSONObject> = get("/api/github")
    suspend fun me(): ApiResult<JSONObject> = get("/api/auth/me")
    suspend fun chatHistory(): ApiResult<JSONObject> = get("/api/chat/history")
    suspend fun adminResearch(): ApiResult<JSONObject> = get("/api/admin/research")

    suspend fun memoryList(): ApiResult<List<MemoryItem>> =
        get("/api/memory") { json ->
            json.list("memories")?.objects()?.map(MemoryItem::from).orEmpty()
        }

    suspend fun memoryAdd(content: String): ApiResult<JSONObject> =
        post("/api/memory", JSONObject().put("content", content).put("approved", true)) { it }

    suspend fun memoryDelete(id: String): ApiResult<JSONObject> = delete("/api/memory/$id")

    suspend fun skills(): ApiResult<List<SkillInfo>> =
        get("/api/skills") { json ->
            (json.list("skills") ?: json.list("items"))?.objects()?.map(SkillInfo::from).orEmpty()
        }

    suspend fun researchStatus(): ApiResult<ResearchStatus> =
        get("/api/research/status") { ResearchStatus.from(it) }

    suspend fun researchDatasets(): ApiResult<List<DatasetInfo>> =
        get("/api/research/datasets") { json ->
            json.obj("datasets")?.let { d ->
                d.keys().asSequence().mapNotNull { key -> d.obj(key)?.let { DatasetInfo.from(key, it) } }.toList()
            }.orEmpty()
        }

    suspend fun knowledge(): ApiResult<JSONObject> = get("/api/knowledge")
    suspend fun sanghStatus(): ApiResult<JSONObject> = get("/api/sangh/status")
    suspend fun sanghHistory(): ApiResult<JSONObject> = get("/api/sangh/history")
    suspend fun missionStatus(): ApiResult<JSONObject> = get("/api/mission/status")
    suspend fun autonomyStatus(): ApiResult<JSONObject> = get("/api/autonomy/status")
    suspend fun evolutionStatus(): ApiResult<JSONObject> = get("/api/evolution/status")
    suspend fun guardianStatus(): ApiResult<JSONObject> = get("/api/guardian/status")
    suspend fun diagnostics(): ApiResult<JSONObject> = get("/api/diagnostics/subsystems")

    // ---- admin ------------------------------------------------------------

    suspend fun adminStats(): ApiResult<JSONObject> = get("/api/admin/stats")
    suspend fun adminLogs(): ApiResult<JSONObject> = get("/api/admin/logs")

    suspend fun adminUsers(): ApiResult<List<AdminUser>> =
        get("/api/admin/users") { json -> json.list("users")?.objects()?.map(AdminUser::from).orEmpty() }

    suspend fun toggleUser(id: Int): ApiResult<JSONObject> =
        post("/api/admin/users/$id/toggle", JSONObject()) { it }

    // ---- transport --------------------------------------------------------

    suspend fun get(path: String): ApiResult<JSONObject> = request("GET", path, null) { it }

    suspend fun <T> get(path: String, parse: (JSONObject) -> T): ApiResult<T> =
        request("GET", path, null, parse)

    suspend fun post(path: String, body: JSONObject): ApiResult<JSONObject> =
        request("POST", path, body) { it }

    suspend fun <T> post(path: String, body: JSONObject, parse: (JSONObject) -> T): ApiResult<T> =
        request("POST", path, body, parse)

    suspend fun delete(path: String): ApiResult<JSONObject> = request("DELETE", path, null) { it }

    private suspend fun <T> request(
        method: String,
        path: String,
        body: JSONObject?,
        parse: (JSONObject) -> T,
    ): ApiResult<T> = withContext(Dispatchers.IO) {
        val builder = Request.Builder().url(baseUrl + path)
        token?.let { builder.header("Authorization", "Bearer $it") }
        when (method) {
            "POST" -> builder.post((body ?: JSONObject()).toString().toRequestBody(JSON))
            "DELETE" -> builder.delete()
            else -> builder.get()
        }

        try {
            client.newCall(builder.build()).execute().use { response ->
                val text = response.body?.string().orEmpty()
                val json = runCatching { JSONObject(text) }.getOrNull()
                when {
                    response.isSuccessful && json != null ->
                        runCatching { ApiResult.Ok(parse(json)) }
                            .getOrElse { ApiResult.Failure("Unexpected response from the server.") }

                    response.code == 401 -> ApiResult.Failure(
                        json?.str("error").orEmpty().ifBlank { "Session expired, please sign in again." },
                        unauthorized = true,
                    )

                    response.code == 403 -> ApiResult.Failure(
                        json?.str("error").orEmpty().ifBlank { "Owner access required for this surface." },
                    )

                    else -> ApiResult.Failure(
                        json?.str("error").orEmpty().ifBlank { "Server returned HTTP ${response.code}." },
                    )
                }
            }
        } catch (e: IOException) {
            ApiResult.Failure("Cannot reach $baseUrl. Check the server address and your connection.")
        }
    }

    companion object {
        fun encode(value: String): String = URLEncoder.encode(value, "UTF-8")
        private val JSON = "application/json; charset=utf-8".toMediaType()
    }
}
