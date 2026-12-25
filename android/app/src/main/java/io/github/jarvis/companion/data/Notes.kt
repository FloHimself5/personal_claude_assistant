package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

/** Notes and journal (`/notes*`, `/journal*`, `features.notes`): models, parsing and the pure list logic. */
data class Note(
    val id: Int,
    val text: String,
    val tags: List<String>,
    val pinned: Boolean,
    val kind: String,
    val day: String,
) {
    val isJournal get() = kind == "journal"
}

/** One line of the ideas inbox (`/ideas`, `features.ideas`). */
data class IdeaItem(val id: String, val text: String, val ts: String)

/** A new or changed fact in "What Jarvis learned" (`/learned`, `features.learned`). */
data class LearnedItem(val id: String, val text: String, val date: String)

object NotesLogic {
    fun parseIdeas(a: JSONArray?): List<IdeaItem> =
        a?.let { (0 until it.length()).map { i -> it.getJSONObject(i).let { o -> IdeaItem(o.optString("id"), o.optString("text"), o.optString("ts")) } } }.orEmpty()

    fun parseLearned(a: JSONArray?): List<LearnedItem> =
        a?.let { (0 until it.length()).map { i -> it.getJSONObject(i).let { o -> LearnedItem(o.optString("id"), o.optString("text"), o.optString("date")) } } }.orEmpty()

    fun parse(o: JSONObject): Note = Note(
        id = o.optInt("id"),
        text = o.optString("text"),
        tags = o.optJSONArray("tags")?.let { a -> (0 until a.length()).map { a.optString(it) } }.orEmpty(),
        pinned = o.optBoolean("pinned"),
        kind = o.optString("kind", "note"),
        day = o.optString("day"),
    )

    fun parseList(a: JSONArray?): List<Note> = a?.let { (0 until it.length()).map { i -> parse(it.getJSONObject(i)) } }.orEmpty()

    /** All tags of [notes], most used first. */
    fun tags(notes: List<Note>): List<String> =
        notes.flatMap { it.tags }.groupingBy { it }.eachCount().entries
            .sortedWith(compareByDescending<Map.Entry<String, Int>> { it.value }.thenBy { it.key }).map { it.key }

    /** Pinned first, then newest (higher id), as the server orders them; used after a local change. */
    fun sorted(notes: List<Note>): List<Note> = notes.sortedWith(compareByDescending<Note> { it.pinned }.thenByDescending { it.id })

    fun toJson(n: Note): JSONObject = JSONObject().put("id", n.id).put("text", n.text).put("tags", JSONArray(n.tags))
        .put("pinned", n.pinned).put("kind", n.kind).put("day", n.day)

    /** Cache form of a notes list, read back with [parseList]. */
    fun listJson(notes: List<Note>): JSONObject = JSONObject().put("notes", JSONArray(notes.filter { it.id > 0 }.map(::toJson)))

    /** Notes still in the outbox (added offline), shown first with negative ids until the server has them. */
    fun pending(texts: List<Pair<String, Long>>): List<Note> =
        texts.mapIndexed { i, (text, ts) -> Note(-(i + 1), text, emptyList(), false, "note", java.time.Instant.ofEpochMilli(ts).toString().take(10)) }.reversed()

    /** [days] with the queued journal lines on top (JSON `{day, text}`); a day without an entry yet comes first. */
    fun withJournal(days: List<Note>, queued: List<JSONObject>): List<Note> = queued.fold(days) { acc, o ->
        val day = o.optString("day")
        val text = o.optString("text")
        if (acc.any { it.day == day }) acc.map { if (it.day == day) it.copy(text = text) else it }
        else listOf(Note(-day.replace("-", "").toInt(), text, emptyList(), false, "journal", day)) + acc
    }

    /** [notes] with the queued offline edits laid over them (JSON `{op: pin|edit|delete, id, pinned?, text?}`, oldest first). */
    fun applyEdits(notes: List<Note>, edits: List<org.json.JSONObject>): List<Note> {
        if (edits.isEmpty()) return notes
        var out = notes
        for (e in edits) {
            val id = e.optInt("id")
            out = when (e.optString("op")) {
                "pin" -> out.map { if (it.id == id) it.copy(pinned = e.optBoolean("pinned")) else it }
                "edit" -> out.map { if (it.id == id) it.copy(text = e.optString("text")) else it }
                "delete" -> out.filter { it.id != id }
                else -> out
            }
        }
        return sorted(out)
    }

    fun withPin(notes: List<Note>, id: Int, pinned: Boolean): List<Note> =
        sorted(notes.map { if (it.id == id) it.copy(pinned = pinned) else it })
}
