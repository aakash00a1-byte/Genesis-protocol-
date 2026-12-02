package io.genesis.protocol

import android.content.Context

/**
 * Token and server address live in the app's private preferences.
 *
 * The bearer token is HMAC-signed by the backend and expires after 30 days, so
 * a copied preference file cannot mint a new one. Do not move it to external
 * storage or a world-readable file.
 */
class SessionStore(context: Context) {

    private val prefs = context.getSharedPreferences("genesis_session", Context.MODE_PRIVATE)

    var baseUrl: String
        get() = prefs.getString(KEY_BASE_URL, DEFAULT_BASE_URL) ?: DEFAULT_BASE_URL
        set(value) {
            prefs.edit().putString(KEY_BASE_URL, value.trim().trimEnd('/')).apply()
        }

    var token: String?
        get() = prefs.getString(KEY_TOKEN, null)
        set(value) {
            prefs.edit().putString(KEY_TOKEN, value).apply()
        }

    var username: String?
        get() = prefs.getString(KEY_USERNAME, null)
        set(value) {
            prefs.edit().putString(KEY_USERNAME, value).apply()
        }

    fun clear() {
        prefs.edit().remove(KEY_TOKEN).remove(KEY_USERNAME).apply()
    }

    companion object {
        const val DEFAULT_BASE_URL = "https://genesisno-genesis-automaton.hf.space"
        private const val KEY_BASE_URL = "base_url"
        private const val KEY_TOKEN = "token"
        private const val KEY_USERNAME = "username"
    }
}
