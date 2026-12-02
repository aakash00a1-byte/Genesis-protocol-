package io.genesis.protocol

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

/** Either a value or a message the UI can show as-is. */
sealed interface ApiResult<out T> {
    data class Ok<T>(val value: T) : ApiResult<T>
    data class Failure(val message: String, val unauthorized: Boolean = false) : ApiResult<Nothing>
}

data class Session(val token: String, val username: String, val role: String)

/**
 * Talks to the deployed Flask API with the same contract the web UI uses:
 * POST /api/auth/login, POST /api/auth/register, POST /api/chat.
 */
class GenesisApi(private val baseUrl: String, private val token: String? = null) {

    private val client = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(120, TimeUnit.SECONDS)
        .build()

    suspend fun login(username: String, password: String): ApiResult<Session> {
        val body = JSONObject().put("username", username).put("password", password)
        return post("/api/auth/login", body) { json ->
            Session(
                token = json.getString("token"),
                username = json.optJSONObject("user")?.optString("username").orEmpty(),
                role = json.optJSONObject("user")?.optString("role").orEmpty(),
            )
        }
    }

    suspend fun register(username: String, email: String, password: String): ApiResult<Session> {
        val body = JSONObject()
            .put("username", username)
            .put("email", email)
            .put("password", password)
        return post("/api/auth/register", body) { json ->
            Session(
                token = json.getString("token"),
                username = json.optJSONObject("user")?.optString("username").orEmpty(),
                role = json.optJSONObject("user")?.optString("role").orEmpty(),
            )
        }
    }

    suspend fun chat(message: String): ApiResult<String> {
        val body = JSONObject().put("message", message)
        return post("/api/chat", body) { json ->
            json.optString("response").ifBlank { "The agent returned an empty reply." }
        }
    }

    suspend fun get(path: String): ApiResult<JSONObject> = execute(
        request = { builder -> builder.url(baseUrl + path).get() },
        parse = { it },
    )

    private suspend fun <T> post(
        path: String,
        body: JSONObject,
        parse: (JSONObject) -> T,
    ): ApiResult<T> = execute(
        request = { builder ->
            builder.url(baseUrl + path).post(body.toString().toRequestBody(JSON))
        },
        parse = parse,
    )

    private suspend fun <T> execute(
        request: (Request.Builder) -> Unit,
        parse: (JSONObject) -> T,
    ): ApiResult<T> = withContext(Dispatchers.IO) {
        val builder = Request.Builder()
        request(builder)
        token?.let { builder.header("Authorization", "Bearer $it") }

        try {
            client.newCall(builder.build()).execute().use { response ->
                val text = response.body?.string().orEmpty()
                val json = runCatching { JSONObject(text) }.getOrNull()
                when {
                    response.isSuccessful && json != null ->
                        runCatching { ApiResult.Ok(parse(json)) }
                            .getOrElse { ApiResult.Failure("Unexpected response from the server.") }

                    response.code == 401 -> ApiResult.Failure(
                        json?.optString("error").orEmpty()
                            .ifBlank { "Session expired, please sign in again." },
                        unauthorized = true,
                    )

                    else -> ApiResult.Failure(
                        json?.optString("error").orEmpty()
                            .ifBlank { "Server returned HTTP " + response.code + "." },
                    )
                }
            }
        } catch (e: IOException) {
            ApiResult.Failure("Cannot reach " + baseUrl + ". Check the server address and your connection.")
        }
    }

    private companion object {
        val JSON = "application/json; charset=utf-8".toMediaType()
    }
}
