package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

/** One file of the unified library (`/library`, `features.files`): library file, letter, receipt record or vault name. */
data class LibItem(
    val id: String,
    val source: String,
    val title: String,
    val kind: String,
    val sender: String,
    val date: String,
    val year: Int?,
    val added: String,
    val tags: List<String>,
    val size: Long,
    val mime: String,
    val filename: String,
    val summary: String,
    val locked: Boolean,
    val hasFile: Boolean,
    val needsAttention: String?,
    val hasThumb: Boolean,
    val snippet: String? = null,
)

data class LibFacet(val name: String, val count: Int)

data class LibFacets(
    val kinds: List<LibFacet> = emptyList(),
    val senders: List<LibFacet> = emptyList(),
    val years: List<LibFacet> = emptyList(),
    val tags: List<LibFacet> = emptyList(),
    val total: Int = 0,
)

data class LibPage(val items: List<LibItem>, val total: Int)

data class LibKindBytes(val kind: String, val bytes: Long, val count: Int)

data class LibStorage(val totalBytes: Long, val kinds: List<LibKindBytes>, val trashBytes: Long, val trashCount: Int)

data class LibTrashItem(val id: String, val title: String, val kind: String, val size: Long, val deletedAt: String)

/** Result of PATCH / DELETE: the body that reverts it (a PATCH body or an id to restore). */
data class LibUndo(val patch: JSONObject? = null, val restoreId: String? = null)

/** Sort fields of `GET /library`. */
enum class LibSort(val key: String) { DATE("date"), ADDED("added"), TITLE("title"), SIZE("size") }

/** Parsing and pure list logic of the Files screen (unit tested). */
object FilesLogic {
    /** The ticked items to keep offline (or drop again): never a vault file, nothing unknown. */
    fun keepTargets(selected: Collection<String>, known: Map<String, LibItem>): List<LibItem> =
        selected.mapNotNull { known[it] }.filter { it.source != "vault" }

    /** True when every target is kept already (the bar then offers to remove the copies). */
    fun allKept(targets: List<LibItem>, kept: Set<String>) = targets.isNotEmpty() && targets.all { it.id in kept }

    /** First-level folders in display order; Vault is last and locked. */
    val KINDS = listOf("Letters", "Receipts", "Contracts", "Reports", "Photos", "Documents", "Learning", "Other")
    const val VAULT = "Vault"

    fun parseItem(o: JSONObject): LibItem = LibItem(
        id = o.optString("id"),
        source = o.optString("source"),
        title = o.optString("title").ifBlank { o.optString("filename") },
        kind = o.optString("kind", "Other"),
        sender = o.optString("sender"),
        date = o.optString("date"),
        year = if (o.has("year") && !o.isNull("year")) o.optInt("year") else null,
        added = o.optString("added"),
        tags = strings(o.optJSONArray("tags")),
        size = o.optLong("size"),
        mime = o.optString("mime"),
        filename = o.optString("filename"),
        summary = o.optString("summary"),
        locked = o.optBoolean("locked"),
        hasFile = o.optBoolean("has_file"),
        needsAttention = if (o.isNull("needs_attention")) null else o.optString("needs_attention").ifBlank { null },
        hasThumb = !o.isNull("thumbnail_url") && o.optString("thumbnail_url").isNotBlank(),
        snippet = o.optString("snippet").ifBlank { null },
    )

    private fun strings(a: JSONArray?): List<String> = (0 until (a?.length() ?: 0)).map { a!!.optString(it) }.filter { it.isNotBlank() }

    fun items(a: JSONArray?): List<LibItem> = (0 until (a?.length() ?: 0)).mapNotNull { a!!.optJSONObject(it)?.let(::parseItem) }

    fun parsePage(o: JSONObject): LibPage {
        val list = items(o.optJSONArray("items"))
        return LibPage(list, o.optInt("total", list.size))
    }

    private fun facets(a: JSONArray?): List<LibFacet> =
        (0 until (a?.length() ?: 0)).mapNotNull { a!!.optJSONObject(it) }.map { LibFacet(it.opt("name")?.toString().orEmpty(), it.optInt("count")) }.filter { it.name.isNotBlank() }

    fun parseFacets(o: JSONObject) = LibFacets(
        facets(o.optJSONArray("kinds")), facets(o.optJSONArray("senders")), facets(o.optJSONArray("years")),
        facets(o.optJSONArray("tags")), o.optInt("total"),
    )

    fun parseStorage(o: JSONObject): LibStorage {
        val k = o.optJSONArray("kinds")
        val kinds = (0 until (k?.length() ?: 0)).mapNotNull { k!!.optJSONObject(it) }.map { LibKindBytes(it.optString("kind"), it.optLong("bytes"), it.optInt("count")) }
        val t = o.optJSONObject("trash")
        return LibStorage(o.optLong("total_bytes"), kinds, t?.optLong("bytes") ?: 0L, t?.optInt("count") ?: 0)
    }

    fun parseTrash(o: JSONObject): List<LibTrashItem> {
        val a = o.optJSONArray("items")
        return (0 until (a?.length() ?: 0)).mapNotNull { a!!.optJSONObject(it) }.map {
            LibTrashItem(it.optString("id"), it.optString("title"), it.optString("kind"), it.optLong("size"), it.optString("deleted_at"))
        }
    }

    /** `undo` of a PATCH / DELETE answer: a PATCH body, or a restore id. */
    fun parseUndo(o: JSONObject): LibUndo {
        val u = o.optJSONObject("undo")
        return LibUndo(patch = u?.takeIf { !it.has("restore") }, restoreId = u?.optString("restore")?.ifBlank { null })
    }

    /** Query string of `GET /library` (values URL-encoded by [enc]). */
    fun listQuery(kind: String?, sender: String?, year: String?, tag: String?, sort: LibSort, descending: Boolean, offset: Int, limit: Int, enc: (String) -> String): String =
        buildList {
            kind?.let { add("kind=${enc(it)}") }
            sender?.let { add("sender=${enc(it)}") }
            year?.let { add("year=${enc(it)}") }
            tag?.let { add("tag=${enc(it)}") }
            add("sort=${sort.key}")
            add("order=${if (descending) "desc" else "asc"}")
            add("offset=$offset")
            add("limit=$limit")
        }.joinToString("&")

    /** Folders of the first level: every known kind with its count (0 = hidden unless [showEmpty]); Vault always last. */
    fun kindFolders(facets: LibFacets, showEmpty: Boolean = false): List<LibFacet> {
        val counts = facets.kinds.associate { it.name to it.count }
        val known = KINDS.map { LibFacet(it, counts[it] ?: 0) }.filter { showEmpty || it.count > 0 }
        val extra = facets.kinds.filter { it.name !in KINDS && it.name != VAULT }
        return known + extra + LibFacet(VAULT, counts[VAULT] ?: 0)
    }

    /** Items worth a badge on the Papers space: an open deadline. */
    fun deadlineCount(attention: List<LibItem>): Int = attention.count { it.needsAttention?.startsWith("Deadline", ignoreCase = true) == true }

    /** Sender folders, biggest first (items without sender are left out). */
    fun senders(facets: LibFacets): List<LibFacet> =
        facets.senders.filter { it.name.isNotBlank() }.sortedWith(compareByDescending<LibFacet> { it.count }.thenBy { it.name.lowercase() })

    /**
     * Filter chips inside a kind: the global facet values that occur in the listing; with a truncated listing
     * ([total] > loaded) everything stays, because the page may not show every value.
     */
    fun chips(values: List<LibFacet>, items: List<LibItem>, total: Int, of: (LibItem) -> List<String>): List<LibFacet> {
        if (total > items.size) return values
        val present = items.flatMap(of).toSet()
        return values.filter { it.name in present }
    }

    fun senderOf(i: LibItem) = listOf(i.sender)
    fun yearOf(i: LibItem) = listOfNotNull(i.year?.toString())
    fun tagsOf(i: LibItem) = i.tags

    /** Offline filtering of a cached listing. */
    fun filterLocal(items: List<LibItem>, sender: String?, year: String?, tag: String?): List<LibItem> =
        items.filter { (sender == null || it.sender == sender) && (year == null || it.year?.toString() == year) && (tag == null || tag in it.tags) }

    fun sortLocal(items: List<LibItem>, sort: LibSort, descending: Boolean): List<LibItem> {
        val cmp: Comparator<LibItem> = when (sort) {
            LibSort.DATE -> compareBy { it.date }
            LibSort.ADDED -> compareBy { it.added }
            LibSort.TITLE -> compareBy { it.title.lowercase() }
            LibSort.SIZE -> compareBy { it.size }
        }
        return items.sortedWith(if (descending) cmp.reversed() else cmp)
    }

    /** Default direction of a sort: newest / largest first, titles A-Z. */
    fun defaultDescending(sort: LibSort) = sort != LibSort.TITLE

    /** Local text match used by the Apps search (words must all occur in title, sender, tags, file name or summary). */
    fun matchLocal(items: List<LibItem>, query: String, max: Int = 5): List<LibItem> {
        val words = query.trim().lowercase().split(Regex("\\s+")).filter { it.isNotEmpty() }
        if (words.isEmpty()) return emptyList()
        return items.filter { i ->
            if (i.locked) return@filter false
            val hay = (i.title + " " + i.sender + " " + i.tags.joinToString(" ") + " " + i.filename + " " + i.summary).lowercase()
            words.all { it in hay }
        }.take(max)
    }

    /** `[match]` markers of a search snippet as plain text. */
    fun plainSnippet(s: String?): String? = s?.replace("[", "")?.replace("]", "")?.trim()?.ifBlank { null }

    /** Single glyph for the type icon fallback. */
    fun glyph(i: LibItem): String = when {
        i.locked -> "🔒"
        i.mime.startsWith("image/") -> "🖼"
        i.mime == "application/pdf" -> "📄"
        i.source == "receipt" -> "🧾"
        i.mime.startsWith("text/") -> "📝"
        i.mime.startsWith("audio/") -> "🎵"
        i.mime.startsWith("video/") -> "🎬"
        else -> "📁"
    }

    /** Which actions a sheet offers for an item. */
    data class Actions(val open: Boolean, val share: Boolean, val ask: Boolean, val rename: Boolean, val move: Boolean, val delete: Boolean)

    fun actions(i: LibItem): Actions {
        val vault = i.locked || i.source == "vault"
        val receipt = i.source == "receipt"
        val letterOnly = i.id.startsWith("letter:")
        return Actions(
            open = i.hasFile && !i.locked,
            share = i.hasFile && !i.locked,
            ask = i.hasFile && !vault && !receipt,
            rename = !receipt && !letterOnly,
            move = !receipt && !letterOnly && !vault && i.source != "letter",
            delete = !receipt && !letterOnly,
        )
    }

    /** Tags typed as "a, b" into a list. */
    fun parseTags(text: String): List<String> = text.split(',', ';').map { it.trim() }.filter { it.isNotEmpty() }.distinct()

    // ---- cache (the last listing is kept for offline use) ----

    fun itemJson(i: LibItem): JSONObject = JSONObject()
        .put("id", i.id).put("source", i.source).put("title", i.title).put("kind", i.kind).put("sender", i.sender).put("date", i.date)
        .put("year", i.year ?: JSONObject.NULL).put("added", i.added).put("tags", JSONArray(i.tags)).put("size", i.size).put("mime", i.mime)
        .put("filename", i.filename).put("summary", i.summary).put("locked", i.locked).put("has_file", i.hasFile)
        .put("needs_attention", i.needsAttention ?: JSONObject.NULL).put("thumbnail_url", if (i.hasThumb) "thumb" else JSONObject.NULL)

    fun itemsJson(list: List<LibItem>): JSONArray = JSONArray().also { a -> list.forEach { a.put(itemJson(it)) } }

    private fun facetsJson(f: List<LibFacet>) = JSONArray().also { a -> f.forEach { a.put(JSONObject().put("name", it.name).put("count", it.count)) } }

    fun facetsJson(f: LibFacets): JSONObject = JSONObject()
        .put("kinds", facetsJson(f.kinds)).put("senders", facetsJson(f.senders)).put("years", facetsJson(f.years)).put("tags", facetsJson(f.tags)).put("total", f.total)

    fun pageJson(p: LibPage): JSONObject = JSONObject().put("items", itemsJson(p.items)).put("total", p.total)
}
