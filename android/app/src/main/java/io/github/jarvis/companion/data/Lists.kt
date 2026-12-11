package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

/** Named checklists (`/lists*`, `features.lists`): models, parsing and the pure list logic. */
data class ListSummary(
    /** `l<n>` (private) or `s<n>` (shared with the partner). */
    val id: String,
    val name: String,
    val emoji: String,
    val archived: Boolean,
    val shared: Boolean,
    val mine: Boolean,
    val ownerName: String,
    val count: Int,
    val done: Int,
) {
    val open get() = count - done
    val title get() = if (emoji.isBlank()) name else "$emoji $name"
}

data class ListItem(
    val id: Int,
    val text: String,
    val done: Boolean,
    val addedByName: String,
    val doneByName: String,
)

data class ListDetail(val summary: ListSummary, val items: List<ListItem>)

data class ListsOverview(val lists: List<ListSummary>, val canShare: Boolean, val partner: String)

object ListsLogic {
    fun parseSummary(o: JSONObject) = ListSummary(
        id = o.optString("id"),
        name = o.optString("name"),
        emoji = o.optString("emoji"),
        archived = o.optBoolean("archived"),
        shared = o.optBoolean("shared"),
        mine = o.optBoolean("mine", true),
        ownerName = o.optString("owner_name"),
        count = o.optInt("count"),
        done = o.optInt("done"),
    )

    fun parseItem(o: JSONObject) = ListItem(
        id = o.optInt("id"),
        text = o.optString("text"),
        done = o.optBoolean("done"),
        addedByName = o.optString("added_by_name"),
        doneByName = o.optString("done_by_name"),
    )

    fun parseSummaries(a: JSONArray?): List<ListSummary> =
        a?.let { (0 until it.length()).map { i -> parseSummary(it.getJSONObject(i)) } }.orEmpty()

    fun parseItems(a: JSONArray?): List<ListItem> =
        a?.let { (0 until it.length()).map { i -> parseItem(it.getJSONObject(i)) } }.orEmpty()

    fun parseDetail(o: JSONObject) = ListDetail(parseSummary(o), parseItems(o.optJSONArray("items")))

    fun withDone(items: List<ListItem>, id: Int, done: Boolean): List<ListItem> =
        items.map { if (it.id == id) it.copy(done = done) else it }

    fun without(items: List<ListItem>, id: Int): List<ListItem> = items.filter { it.id != id }

    /** [items] with item [id] moved by [delta] places (clamped; unknown id or no move: unchanged). */
    fun move(items: List<ListItem>, id: Int, delta: Int): List<ListItem> {
        val from = items.indexOfFirst { it.id == id }
        if (from < 0) return items
        val to = (from + delta).coerceIn(0, items.lastIndex)
        if (to == from) return items
        return items.toMutableList().also { it.add(to, it.removeAt(from)) }
    }

    /** The counts after a local change, so the overview stays right without a reload. */
    fun withCounts(s: ListSummary, items: List<ListItem>) = s.copy(count = items.size, done = items.count { it.done })

    /** "who added it / who ticked it" line of a shared item (empty for private lists). */
    fun byline(shared: Boolean, item: ListItem): String = when {
        !shared -> ""
        item.done && item.doneByName.isNotBlank() -> "${item.addedByName} → ${item.doneByName}"
        else -> item.addedByName
    }
}
