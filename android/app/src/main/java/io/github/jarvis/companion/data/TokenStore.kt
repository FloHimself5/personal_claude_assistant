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

    /** Whose unsent changes are still on this unpaired phone (null = there are none, or it is not known). */
    var keptFor: OutboxOwner?
        get() = kept.getString(KEY_URL, null)?.let { OutboxOwner(it, kept.getString(KEY_USER, null).orEmpty()) }
        set(v) = kept.edit().apply { if (v == null) clear() else putString(KEY_URL, v.url).putString(KEY_USER, v.user) }.apply()

    private val kept = context.getSharedPreferences("kept", Context.MODE_PRIVATE)

    private companion object {
        const val ALIAS = "companion_token_key"
        const val KEY_URL = "url"
        const val KEY_TOKEN = "token"
        const val KEY_DEVICE = "device"
        const val KEY_USER = "user"
    }
}

/** The server and person that unsent changes belong to. Another person's server never gets them. */
data class OutboxOwner(val url: String, val user: String) {
    /** Sure enough to send them to [other]; an unknown person is never "the same". */
    fun matches(other: OutboxOwner): Boolean = user.isNotBlank() && this == other
}
