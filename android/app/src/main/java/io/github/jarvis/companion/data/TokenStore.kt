package io.github.jarvis.companion.data

import android.content.Context

/** Server URL and bearer token; the token is encrypted with an AES key held in the Android Keystore. */
class TokenStore(context: Context) {
    private val prefs = context.getSharedPreferences("pairing", Context.MODE_PRIVATE)
    private val box = KeystoreBox(ALIAS)

    val baseUrl: String? get() = prefs.getString(KEY_URL, null)
    val deviceName: String? get() = prefs.getString(KEY_DEVICE, null)
    val token: String?
        get() = prefs.getString(KEY_TOKEN, null)?.let { runCatching { box.open(it) }.getOrNull() }

    fun save(url: String, token: String, device: String) {
        prefs.edit()
            .putString(KEY_URL, url)
            .putString(KEY_TOKEN, box.seal(token))
            .putString(KEY_DEVICE, device)
            .apply()
    }

    fun clear() = prefs.edit().clear().apply()

    private companion object {
        const val ALIAS = "companion_token_key"
        const val KEY_URL = "url"
        const val KEY_TOKEN = "token"
        const val KEY_DEVICE = "device"
    }
}
