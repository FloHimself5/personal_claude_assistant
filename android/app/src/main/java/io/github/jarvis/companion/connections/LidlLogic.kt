package io.github.jarvis.companion.connections

/**
 * Lidl Plus login runs in an in-app WebView: the sign-in ends in a redirect to the Lidl app's custom scheme.
 * A Custom Tab would hand that to the Lidl app, so the WebView intercepts it, never navigates, and posts the full
 * URL to the server (`POST /connections/lidl/callback`). Pure rules, JVM-tested.
 */
object LidlLogic {
    /** The redirect scheme of the Lidl Plus app. */
    const val APP_SCHEME = "com.lidlplus.app"

    private val WEB = setOf("http", "https", "about", "data", "blob", "javascript", "file")

    fun scheme(url: String): String? {
        val i = url.indexOf(':')
        if (i <= 0) return null
        val s = url.substring(0, i).lowercase()
        return s.takeIf { x -> x.all { it.isLetterOrDigit() || it in "+-." } && x.first().isLetter() }
    }

    /** True for the redirect to the Lidl app (or any other custom scheme that carries a code or an error). */
    fun isCallback(url: String): Boolean {
        val s = scheme(url) ?: return false
        if (s == APP_SCHEME) return true
        if (s in WEB) return false
        val q = url.substringAfter('?', "").substringBefore('#') + "&" + url.substringAfter('#', "")
        return q.split('&').any { it.startsWith("code=") || it.startsWith("error=") }
    }

    /** What the WebView does with a URL: hand a callback to the server, keep web pages in the view, drop the rest. */
    enum class Action { CALLBACK, LOAD, BLOCK }

    fun action(url: String): Action = when {
        isCallback(url) -> Action.CALLBACK
        scheme(url) in setOf("http", "https") -> Action.LOAD
        else -> Action.BLOCK // other apps' schemes (intent:, tel:, ...) never open from the login page
    }

    /** Only https auth pages are loaded into the login view. */
    fun canOpen(authUrl: String) = scheme(authUrl) == "https"

    /** Result line parts of "Sync now": (kind, count) pairs, kind = key of a string; nothing new = "none". */
    fun resultParts(newReceipts: Int, proposed: Int, toReview: Int): List<Pair<String, Int>> {
        val out = mutableListOf<Pair<String, Int>>()
        if (newReceipts > 0) out += (if (newReceipts == 1) "new_one" else "new_many") to newReceipts
        if (proposed > 0) out += "confirm" to proposed
        if (toReview > 0) out += "review" to toReview
        return if (out.isEmpty()) listOf("none" to 0) else out
    }

    /** Failure key of "Sync now" for an HTTP code: 429 = cooldown ("wait"), 409 = already running ("running"). */
    fun failureKey(code: Int?): String? = when (code) {
        429 -> "wait"
        409 -> "running"
        else -> null
    }
}
