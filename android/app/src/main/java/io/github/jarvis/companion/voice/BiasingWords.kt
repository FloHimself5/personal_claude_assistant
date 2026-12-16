package io.github.jarvis.companion.voice

import android.content.Context
import android.content.Intent
import android.os.Build

/**
 * Words the speech recogniser should prefer (the assistant's name, ...). Android 13+ takes them as
 * `EXTRA_BIASING_STRINGS`; older versions ignore them. The setting `voice_bias_words` is a comma/newline list.
 */
object BiasingWords {
    const val DEFAULT = "Jarvis"
    const val MAX_WORDS = 100
    const val MAX_LENGTH = 40

    /** Value of RecognizerIntent.EXTRA_BIASING_STRINGS (API 33), literal so plain unit tests can use it. */
    const val EXTRA = "android.speech.extra.BIASING_STRINGS"
    private const val PREFS = "voice"
    private const val KEY = "voice_bias_words"

    fun parse(setting: String): ArrayList<String> {
        val seen = HashSet<String>()
        val out = ArrayList<String>()
        for (raw in setting.split(',', '\n', '\r')) {
            val w = raw.filter { !it.isISOControl() }.trim().take(MAX_LENGTH).trim()
            if (w.isEmpty() || !seen.add(w.lowercase())) continue
            out.add(w)
            if (out.size >= MAX_WORDS) break
        }
        return out
    }

    /** Hands [words] to [put] (key, list) when the platform supports biasing; returns whether it did. */
    fun apply(words: List<String>, sdk: Int = Build.VERSION.SDK_INT, put: (String, ArrayList<String>) -> Unit): Boolean {
        if (sdk < 33 || words.isEmpty()) return false
        put(EXTRA, ArrayList(words))
        return true
    }

    fun apply(intent: Intent, words: List<String>, sdk: Int = Build.VERSION.SDK_INT): Boolean =
        apply(words, sdk) { k, v -> intent.putStringArrayListExtra(k, v) }

    fun setting(ctx: Context): String =
        ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY, DEFAULT) ?: DEFAULT

    fun save(ctx: Context, value: String) {
        ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY, value).apply()
    }
}
