package io.github.jarvis.companion.data

import java.net.URI
import java.net.URLDecoder

/** Server URL + one-time code from a `jarvis://pair?url=…&code=…` link. */
data class PairLink(val url: String, val code: String) {
    companion object {
        fun parse(link: String): PairLink? {
            val uri = runCatching { URI(link.trim()) }.getOrNull() ?: return null
            if (!uri.scheme.equals("jarvis", true) || !uri.host.equals("pair", true)) return null
            val params = (uri.rawQuery ?: return null).split("&").mapNotNull {
                val (k, v) = it.split("=", limit = 2).takeIf { p -> p.size == 2 } ?: return@mapNotNull null
                k to URLDecoder.decode(v, "UTF-8")
            }.toMap()
            val url = params["url"]?.takeIf { it.startsWith("http://") || it.startsWith("https://") } ?: return null
            val code = params["code"]?.takeIf { it.isNotBlank() } ?: return null
            return PairLink(url.trimEnd('/'), code)
        }
    }
}
