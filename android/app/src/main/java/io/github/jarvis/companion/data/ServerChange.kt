package io.github.jarvis.companion.data

import java.io.IOException
import java.net.URI

/** What the "Change server" check found out about a new address. */
sealed interface ServerChangeResult {
    /** Both checks passed: save [url] and keep the token. */
    data class Ok(val url: String) : ServerChangeResult
    data object Invalid : ServerChangeResult
    data object Same : ServerChangeResult
    /** The server answered 401/403: it does not know this phone, so it has to be paired again. */
    data object NeedsRepair : ServerChangeResult
    /** Network or server failure; the old address stays. */
    data class Failed(val message: String) : ServerChangeResult
}

/** The two requests made against a candidate address; they throw [ApiException] or [IOException] on failure. */
interface ServerProbe {
    suspend fun healthz(url: String)
    suspend fun authenticated(url: String)
}

/** Pure logic of the Settings action "Change server": address normalisation and the pre-save check. */
object ServerChange {
    /** Accepts host, host:port or a full http(s) URL; returns the base URL without trailing slash, or null. */
    fun normalise(input: String): String? {
        val raw = input.trim().trimEnd('/')
        if (raw.isEmpty() || raw.endsWith(":") || raw.any { it.isWhitespace() }) return null
        val withScheme = when {
            raw.startsWith("http://", true) || raw.startsWith("https://", true) -> raw
            "://" in raw -> return null
            else -> (if (defaultsToHttps(raw)) "https://" else "http://") + raw
        }
        val uri = runCatching { URI(withScheme) }.getOrNull() ?: return null
        val host = uri.host?.takeIf { it.isNotEmpty() } ?: return null
        if (uri.rawUserInfo != null) return null
        val path = uri.rawPath.orEmpty().trimEnd('/')
        val scheme = uri.scheme.lowercase()
        val port = if (uri.port >= 0) ":${uri.port}" else ""
        return "$scheme://${host.lowercase()}$port$path"
    }

    /** A bare public-looking name (dots, no port, not a LAN name or IP) is https; everything else is plain http. */
    private fun defaultsToHttps(hostPart: String): Boolean {
        val h = hostPart.substringBefore('/').lowercase()
        if (h.startsWith("[") || ':' in h) return false // IPv6 or explicit port
        if (h.endsWith(".local") || h.endsWith(".lan")) return false
        if (h.all { it.isDigit() || it == '.' }) return false // IPv4
        return '.' in h
    }

    /** Host (and port) for display; never the token. */
    fun hostLabel(url: String?): String {
        if (url.isNullOrBlank()) return "–"
        val uri = runCatching { URI(url) }.getOrNull() ?: return url
        val host = uri.host ?: return url
        return if (uri.port >= 0) "$host:${uri.port}" else host
    }

    /** Normalises [input], then checks it with [probe]; [current] is the address in use now. */
    suspend fun check(input: String, current: String?, probe: ServerProbe): ServerChangeResult {
        val url = normalise(input) ?: return ServerChangeResult.Invalid
        if (url == current?.trim()?.trimEnd('/')) return ServerChangeResult.Same
        return try {
            probe.healthz(url)
            probe.authenticated(url)
            ServerChangeResult.Ok(url)
        } catch (e: ApiException) {
            if (e.code == 401 || e.code == 403) ServerChangeResult.NeedsRepair
            else ServerChangeResult.Failed(e.message ?: "HTTP ${e.code}")
        } catch (e: IOException) {
            ServerChangeResult.Failed(e.message ?: e.toString())
        }
    }
}
