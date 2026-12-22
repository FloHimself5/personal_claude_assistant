package io.github.jarvis.companion.capture

import org.json.JSONObject

/** What `POST /api/v1/capture` answered: where the line went and how to take it back. */
data class CaptureResult(
    val routedTo: String,
    val label: String,
    val id: Int?,
    val undoToken: String,
    /** "rules" | "model" | "fallback": who decided. */
    val via: String,
    val note: String,
    val summary: String,
)

/** Pure rules of the quick-capture sheet (unit tested). */
object CaptureLogic {
    const val MAX_CHARS = 1000

    fun parse(o: JSONObject) = CaptureResult(
        routedTo = o.optString("routed_to"),
        label = o.optString("label").ifBlank { o.optString("routed_to") },
        id = if (o.isNull("id")) null else o.optInt("id"),
        undoToken = o.optString("undo_token"),
        via = o.optString("via", "rules"),
        note = o.optString("note"),
        summary = o.optString("summary"),
    )

    /** "→ shopping ✓" plus the server's honesty note when the rules were unsure. */
    fun confirmation(r: CaptureResult): String = "→ ${r.label} ✓" + if (r.note.isNotBlank()) " · ${r.note}" else ""

    /** The text of a share intent: subject and body, a lone link stays a link. */
    fun fromShare(subject: String?, text: String?): String {
        val s = subject?.trim().orEmpty()
        val t = text?.trim().orEmpty()
        val joined = when {
            s.isEmpty() -> t
            t.isEmpty() || t == s -> s
            t.startsWith(s) -> t
            else -> "$s: $t"
        }
        return joined.take(MAX_CHARS)
    }

    /** The unsaved draft after a share that could not be saved: added to what was typed before, never instead of it. */
    fun mergeDraft(before: String, text: String): String =
        listOf(before.trim(), text.trim()).filter { it.isNotEmpty() }.distinct().joinToString("\n").take(MAX_CHARS)

    /** Whether [text] can be sent. */
    fun sendable(text: String) = text.isNotBlank()
}
