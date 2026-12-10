package io.github.jarvis.companion.files

import java.net.URI
import java.security.MessageDigest

/** How the in-app viewer shows a file; [OTHER] goes to a system app. */
enum class FileKind { IMAGE, PDF, TEXT, MARKDOWN, OTHER }

/** Pure rules for the viewer and its cache (unit-tested). */
object FileKinds {
    private val IMAGE = setOf("jpg", "jpeg", "png", "gif", "webp", "bmp", "heic", "heif")
    private val TEXT = setOf("txt", "log", "csv", "json", "yaml", "yml", "xml", "ics", "py", "kt", "js", "sh", "toml", "ini")
    private val MARKDOWN = setOf("md", "markdown")

    fun kind(name: String, mime: String? = null): FileKind {
        val ext = name.substringAfterLast('.', "").lowercase()
        val m = mime?.lowercase()?.substringBefore(';')?.trim().orEmpty()
        return when {
            ext in MARKDOWN || m == "text/markdown" -> FileKind.MARKDOWN
            ext == "pdf" || m == "application/pdf" -> FileKind.PDF
            ext in IMAGE || (m.startsWith("image/") && m != "image/svg+xml") -> FileKind.IMAGE
            ext in TEXT || m.startsWith("text/") || m == "application/json" -> FileKind.TEXT
            else -> FileKind.OTHER
        }
    }

    /**
     * Cache key for a download: the URL path (signed chat links get a new `exp`/`sig` every time, so the query
     * is ignored except for dashboard links that carry their id there) plus the file name.
     */
    fun cacheName(url: String, name: String): String {
        val u = runCatching { URI(url) }.getOrNull()
        val query = u?.rawQuery?.split('&')?.filterNot { it.startsWith("exp=") || it.startsWith("sig=") }?.joinToString("&")
        val key = (u?.rawPath ?: url) + (query?.takeIf { it.isNotEmpty() }?.let { "?$it" } ?: "")
        val hash = MessageDigest.getInstance("SHA-1").digest(key.toByteArray()).joinToString("") { "%02x".format(it) }
        return hash.take(16) + "_" + safe(name)
    }

    fun safe(name: String): String =
        name.substringAfterLast('/').replace(Regex("[^\\w.\\-]+"), "_").trim('.', '_').ifEmpty { "file" }.takeLast(80)

    /** Which cached files to delete (oldest first) so that the rest fits in `cap` bytes. Input: (name, size, lastUsed). */
    fun evict(files: List<Triple<String, Long, Long>>, cap: Long): List<String> {
        var total = files.sumOf { it.second }
        val out = mutableListOf<String>()
        for (f in files.sortedBy { it.third }) {
            if (total <= cap) break
            out += f.first
            total -= f.second
        }
        return out
    }
}
