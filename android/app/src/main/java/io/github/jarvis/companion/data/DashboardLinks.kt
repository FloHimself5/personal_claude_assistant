package io.github.jarvis.companion.data

import java.net.URI
import java.net.URLEncoder

/** URL rules for the dashboard WebView (pure functions, unit-tested). */
object DashboardLinks {

    private fun origin(url: String): Triple<String, String, Int>? = runCatching {
        val u = URI(url)
        val scheme = u.scheme?.lowercase() ?: return null
        val host = u.host?.lowercase() ?: return null
        val port = if (u.port != -1) u.port else when (scheme) {
            "https" -> 443
            "http" -> 80
            else -> return null
        }
        Triple(scheme, host, port)
    }.getOrNull()

    /** True when `url` has the same scheme, host and port as the server (only those load in the WebView). */
    fun sameOrigin(base: String, url: String): Boolean {
        val b = origin(base) ?: return false
        return origin(url) == b
    }

    /** Path + query of a same-origin URL, for `next=`; `/` for anything else or for the login pages. */
    fun nextPath(base: String, url: String?): String {
        if (url == null || !sameOrigin(base, url)) return "/"
        val u = runCatching { URI(url) }.getOrNull() ?: return "/"
        val path = u.rawPath?.ifEmpty { "/" } ?: "/"
        if (path == "/app-login" || path == "/login") return "/"
        return path + (u.rawQuery?.let { "?$it" } ?: "")
    }

    /** Absolute login URL from the server's `/app-login?t=…` path, landing on `next`. */
    fun loginUrl(base: String, loginPath: String, next: String): String {
        val sep = if ('?' in loginPath) "&" else "?"
        val withNext = if (next == "/") loginPath else loginPath + sep + "next=" + URLEncoder.encode(next, "UTF-8")
        return base.trimEnd('/') + withNext
    }

    /** Tabs above the dashboard WebView (one view for Overview / Files / Jobs / Errors): label → path. */
    val QUICK = listOf(
        "Overview" to "/",
        "Files" to "/files",
        "Jobs" to "/#h-jobs",
        "Errors" to "/#h-errors",
    )

    /** The server's start page. */
    fun home(base: String): String = base.trimEnd('/') + "/"
}
