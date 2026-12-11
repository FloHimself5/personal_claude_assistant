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

object NotesLogic {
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

    fun withPin(notes: List<Note>, id: Int, pinned: Boolean): List<Note> =
        sorted(notes.map { if (it.id == id) it.copy(pinned = pinned) else it })
}
