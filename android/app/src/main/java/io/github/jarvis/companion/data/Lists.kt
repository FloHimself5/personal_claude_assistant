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
    /** Set on an item added offline (negative id until the server has it); the server's `client_id`. */
    val clientId: String = "",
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

    fun summaryJson(s: ListSummary): JSONObject = JSONObject().put("id", s.id).put("name", s.name).put("emoji", s.emoji)
        .put("archived", s.archived).put("shared", s.shared).put("mine", s.mine).put("owner_name", s.ownerName)
        .put("count", s.count).put("done", s.done)

    fun itemJson(i: ListItem): JSONObject = JSONObject().put("id", i.id).put("text", i.text).put("done", i.done)
        .put("added_by_name", i.addedByName).put("done_by_name", i.doneByName)

    /** Cache form of the overview (`GET /lists` shape), read back with [parseOverview]. */
    fun overviewJson(o: ListsOverview): JSONObject = JSONObject().put("lists", JSONArray(o.lists.map(::summaryJson)))
        .put("can_share", o.canShare).put("partner", o.partner)

    fun parseOverview(o: JSONObject) = ListsOverview(parseSummaries(o.optJSONArray("lists")), o.optBoolean("can_share"), o.optString("partner"))

    /** Cache form of one list (`GET /lists/{ref}` "list" shape); local (offline) items are left out. */
    fun detailJson(d: ListDetail): JSONObject = summaryJson(d.summary).put("items", JSONArray(d.items.filter { it.id > 0 }.map(::itemJson)))

    /** Outbox op of an item change: an offline add/tick by client id, or a tick of a server item by id. */
    fun opJson(ref: String, clientId: String? = null, itemId: Int? = null, text: String? = null, done: Boolean? = null): JSONObject =
        JSONObject().put("ref", ref).apply {
            clientId?.let { put("cid", it) }
            itemId?.let { put("item_id", it) }
            text?.let { put("text", it) }
            done?.let { put("done", it) }
        }

    fun opId(ref: String, clientId: String? = null, itemId: Int? = null) = if (clientId != null) "list:$clientId" else "list:$ref:$itemId"

    /** A stable negative id for an item added offline. */
    fun localId(clientId: String): Int = -((clientId.hashCode() and 0x3fffffff) + 1)

    /** [d] with the outbox's not-yet-sent changes of this list on top (offline adds appended, ticks applied). */
    fun withPending(d: ListDetail, ops: List<JSONObject>): ListDetail {
        var items = d.items
        var summary = d.summary
        for (o in ops.filter { it.optString("ref") == d.summary.id }) {
            when (o.optString("op")) { // an edit made offline (queued as `list_edit`)
                "order" -> { items = ordered(items, o.optJSONArray("items")); continue }
                "rename", "archive", "share" -> { summary = withStructure(summary, o); continue }
                "delete" -> { items = without(items, o.optInt("item_id")); continue }
                "cancel" -> { items = items.filterNot { it.text == o.optString("name") }; continue }
                "text" -> { items = items.map { if (it.id == o.optInt("item_id")) it.copy(text = o.optString("text")) else it }; continue }
            }
            val done = if (o.has("done")) o.optBoolean("done") else null
            val cid = o.optString("cid")
            if (cid.isNotEmpty()) {
                val id = localId(cid)
                items = if (items.any { it.id == id }) items.map { if (it.id == id && done != null) it.copy(done = done) else it }
                else items + ListItem(id, o.optString("text"), done ?: false, "", "", cid)
            } else if (done != null && o.has("item_id")) items = withDone(items, o.optInt("item_id"), done)
        }
        return d.copy(items = items, summary = withCounts(summary, items))
    }

    /** [s] with a queued rename / archive / share change applied. */
    fun withStructure(s: ListSummary, o: JSONObject): ListSummary = when (o.optString("op")) {
        "rename" -> s.copy(name = o.optString("name"))
        "archive" -> s.copy(archived = o.optBoolean("on"))
        "share" -> s.copy(shared = o.optBoolean("on"))
        else -> s
    }

    /** The overview's active lists with queued list-level edits on top (archived ones leave the list). */
    fun withPendingOverview(lists: List<ListSummary>, ops: List<JSONObject>): List<ListSummary> =
        lists.map { l -> ops.filter { it.optString("ref") == l.id }.fold(l) { acc, o -> withStructure(acc, o) } }.filter { !it.archived }

    /** [items] in the order of [ids]; items not listed follow (like the server). */
    fun ordered(items: List<ListItem>, ids: JSONArray?): List<ListItem> {
        val order = ids?.let { a -> (0 until a.length()).map { a.optInt(it) } }.orEmpty()
        return items.sortedBy { order.indexOf(it.id).let { i -> if (i < 0) Int.MAX_VALUE else i } }
    }


    fun withDone(items: List<ListItem>, id: Int, done: Boolean): List<ListItem> =
        items.map { if (it.id == id) it.copy(done = done) else it }

    /** [items] with [item] back at [index] (clamped); no duplicate when it is already there. */
    fun insertAt(items: List<ListItem>, index: Int, item: ListItem): List<ListItem> {
        if (items.any { it.id == item.id }) return items
        return items.toMutableList().also { it.add(index.coerceIn(0, it.size), item) }
    }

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
