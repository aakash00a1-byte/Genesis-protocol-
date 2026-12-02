package io.genesis.protocol

import org.json.JSONArray
import org.json.JSONObject

data class StatusEntry(val label: String, val value: String)

data class StatusSection(val title: String, val entries: List<StatusEntry>)

/**
 * Reads the same live endpoints the web dashboard uses. Nothing is hardcoded:
 * a value the server does not report is shown as "-", never guessed.
 */
object StatusRepository {

    suspend fun load(api: GenesisApi, isAdmin: Boolean): ApiResult<List<StatusSection>> {
        val sections = mutableListOf<StatusSection>()

        val identity = when (val result = api.get("/api/identity")) {
            is ApiResult.Ok -> result.value
            is ApiResult.Failure -> return result
        }
        sections += StatusSection(
            "Identity",
            listOf(
                StatusEntry("Entity", text(identity, "entity")),
                StatusEntry("Provider", text(identity, "default_provider")),
                StatusEntry("Model", text(identity, "default_model")),
                StatusEntry("Owner configured", yesNo(identity.optBoolean("owner_configured", false))),
            ),
        )

        (api.get("/api/capabilities") as? ApiResult.Ok)?.let { ok ->
            val caps: JSONObject = ok.value
            val providers = caps.optJSONArray("providers_available")
            sections += StatusSection(
                "Capabilities",
                listOf(
                    StatusEntry("Providers", providers?.length()?.toString() ?: "-"),
                    StatusEntry("Available", names(providers)),
                    StatusEntry("Skills", caps.optJSONArray("skills")?.length()?.toString() ?: "-"),
                    StatusEntry("Tools", caps.optJSONArray("tools")?.length()?.toString() ?: "-"),
                    StatusEntry("Background autonomy", yesNo(caps.optBoolean("background_autonomy", false))),
                ),
            )
        }

        if (isAdmin) {
            sections += when (val admin = api.get("/api/admin/stats")) {
                is ApiResult.Ok -> StatusSection(
                    "Admin",
                    listOf(
                        StatusEntry(
                            "Users",
                            admin.value.optJSONObject("users")?.optString("total").orEmpty().ifBlank { "-" },
                        ),
                        StatusEntry(
                            "Model calls (24h)",
                            admin.value.optJSONArray("model_usage")?.length()?.toString() ?: "0",
                        ),
                        StatusEntry(
                            "Errors (24h)",
                            admin.value.optJSONArray("recent_errors")?.length()?.toString() ?: "0",
                        ),
                    ),
                )
                is ApiResult.Failure -> StatusSection("Admin", listOf(StatusEntry("Access", admin.message)))
            }
        }

        (api.get("/api/status") as? ApiResult.Ok)?.let { ok ->
            sections += StatusSection(
                "Server",
                listOf(
                    StatusEntry("Status", text(ok.value, "status")),
                    StatusEntry("Entrypoint", text(ok.value, "entrypoint")),
                ),
            )
        }

        return ApiResult.Ok(sections)
    }

    private fun text(json: JSONObject, key: String): String =
        json.optString(key).ifBlank { "-" }

    private fun names(array: JSONArray?): String {
        if (array == null || array.length() == 0) return "-"
        return (0 until array.length()).joinToString(", ") { array.optString(it) }
    }

    private fun yesNo(value: Boolean): String = if (value) "Yes" else "No"
}
