package io.github.jarvis.companion.ui

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.LruCache
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.FilesLogic
import io.github.jarvis.companion.data.LibFacets
import io.github.jarvis.companion.data.LibItem
import io.github.jarvis.companion.data.LibSort
import io.github.jarvis.companion.data.LibStorage
import io.github.jarvis.companion.data.LibTrashItem
import io.github.jarvis.companion.data.LibUndo
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

/** Where the Files page is: the first level, a kind (or one sender), the Senders folders, or Storage and Trash. */
enum class FilesView { HOME, KIND, SENDERS, STORAGE }

/** What the undo snackbar says. */
enum class UndoKind { RENAMED, TAGGED, MOVED, DELETED }

/** A change that can be taken back; [id] changes with every note so the snackbar shows again. */
data class UndoNote(val id: Long, val kind: UndoKind, val undo: LibUndo, val itemId: String)

data class FilesUi(
    val view: FilesView = FilesView.HOME,
    val facets: LibFacets = LibFacets(),
    val attention: List<LibItem> = emptyList(),
    val recents: List<LibItem> = emptyList(),
    val kind: String? = null,
    val sender: String? = null,
    val year: String? = null,
    val tag: String? = null,
    val sort: LibSort = LibSort.DATE,
    val descending: Boolean = true,
    val items: List<LibItem> = emptyList(),
    val total: Int = 0,
    val query: String = "",
    /** Server full-text hits; null = not searching. */
    val results: List<LibItem>? = null,
    val loading: Boolean = false,
    val loaded: Boolean = false,
    /** The data on screen comes from the phone's cache. */
    val offline: Boolean = false,
    val error: String? = null,
    val detail: LibItem? = null,
    val storage: LibStorage? = null,
    val trash: List<LibTrashItem> = emptyList(),
    val undo: UndoNote? = null,
    val busy: Boolean = false,
    /** Ids ticked for a bulk action (long-press starts it); empty = not selecting. */
    val selected: Set<String> = emptySet(),
    /** Library ids kept as offline copies on this phone (never vault files). */
    val kept: Set<String> = emptySet(),
) {
    val filtering get() = sender != null || year != null || tag != null
}

/** Files page (`/library`, `features.files`): first level, kinds with filters, senders, search, file actions, storage and trash. */
class FilesController(private val scope: CoroutineScope, private val api: () -> Api?, private val cache: OfflineCache? = null) {
    private val _state = MutableStateFlow(FilesUi())
    val state: StateFlow<FilesUi> = _state

    /** Everything seen so far (for the Apps search); kept small. */
    private val index = LinkedHashMap<String, LibItem>()
    private var searchJob: Job? = null
    private var undoSeq = 0L

    init {
        cache?.getJson(HOME)?.let { restoreHome(it) }
    }

    private fun remember(list: List<LibItem>) {
        list.forEach { index.remove(it.id); index[it.id] = it }
        while (index.size > INDEX_MAX) index.remove(index.keys.first())
    }

    private fun restoreHome(o: JSONObject) {
        val f = FilesLogic.parseFacets(o.optJSONObject("facets") ?: JSONObject())
        val a = FilesLogic.items(o.optJSONArray("attention"))
        val r = FilesLogic.items(o.optJSONArray("recents"))
        remember(r + a)
        _state.update { it.copy(facets = f, attention = a, recents = r, loaded = true, offline = true) }
    }

    private fun fail(e: Exception) = _state.update { it.copy(loading = false, busy = false, error = (e as? ApiException)?.message ?: e.message ?: "$e") }

    fun errorShown() = _state.update { it.copy(error = null) }

    /** The page's first level: counts, "needs attention", recents. Falls back to the cached copy without a connection. */
    fun refresh() {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val facets = a.libraryFacets()
                val attention = runCatching { a.libraryAttention() }.getOrDefault(_state.value.attention)
                val recents = runCatching { a.libraryRecents() }.getOrDefault(_state.value.recents)
                remember(recents + attention)
                cache?.put(HOME, JSONObject().put("facets", FilesLogic.facetsJson(facets)).put("attention", FilesLogic.itemsJson(attention)).put("recents", FilesLogic.itemsJson(recents)))
                _state.update { it.copy(facets = facets, attention = attention, recents = recents, loaded = true, loading = false, offline = false, error = null) }
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e)) _state.update { it.copy(loading = false, offline = true, loaded = it.loaded) } else fail(e)
            }
        }
    }

    /** Only the "needs attention" list (the Apps tab's Papers badge). */
    fun refreshAttention() {
        val a = api() ?: return
        scope.launch {
            runCatching { a.libraryAttention() }.onSuccess { list ->
                remember(list)
                _state.update { it.copy(attention = list) }
            }
        }
    }

    // ---- navigation ----

    fun home() = _state.update { it.copy(view = FilesView.HOME, kind = null, sender = null, year = null, tag = null, items = emptyList(), total = 0, results = null, query = "", selected = emptySet()) }

    fun openKind(kind: String?, sender: String? = null) {
        _state.update { it.copy(view = FilesView.KIND, kind = kind, sender = sender, year = null, tag = null, sort = LibSort.DATE, descending = true, items = emptyList(), total = 0) }
        loadList()
    }

    fun openSenders() = _state.update { it.copy(view = FilesView.SENDERS) }

    fun openStorage() {
        _state.update { it.copy(view = FilesView.STORAGE) }
        loadStorage()
    }

    /** One step back; false when already at the first level. */
    fun back(): Boolean {
        val s = _state.value
        return when {
            s.results != null || s.query.isNotEmpty() -> { setQuery(""); true }
            s.view == FilesView.KIND && s.kind == null && s.sender != null && s.facets.senders.isNotEmpty() -> { _state.update { it.copy(view = FilesView.SENDERS, sender = null) }; true }
            s.view != FilesView.HOME -> { home(); true }
            else -> false
        }
    }

    // ---- listing ----

    fun setFilter(sender: String? = _state.value.sender, year: String? = _state.value.year, tag: String? = _state.value.tag) {
        _state.update { it.copy(sender = sender, year = year, tag = tag) }
        loadList()
    }

    fun setSort(sort: LibSort) {
        _state.update { it.copy(sort = sort, descending = FilesLogic.defaultDescending(sort)) }
        loadList()
    }

    fun flipOrder() {
        _state.update { it.copy(descending = !it.descending) }
        loadList()
    }

    private fun listKey(kind: String?) = LIST + (kind ?: "_all")

    private fun query(s: FilesUi, offset: Int) =
        FilesLogic.listQuery(s.kind, s.sender, s.year, s.tag, s.sort, s.descending, offset, PAGE) { java.net.URLEncoder.encode(it, "UTF-8") }

    fun loadList() {
        val a = api() ?: return
        val s = _state.value
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                if (_state.value.facets.kinds.isEmpty()) runCatching { a.libraryFacets() }.onSuccess { f -> _state.update { it.copy(facets = f) } }
                val page = a.libraryList(query(s, 0))
                remember(page.items)
                // the plain first page of a kind is what we keep for offline use
                if (!s.filtering && s.sort == LibSort.DATE && s.descending) cache?.put(listKey(s.kind), FilesLogic.pageJson(page))
                _state.update { if (it.sameList(s)) it.copy(items = page.items, total = page.total, loading = false, offline = false, error = null) else it }
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e)) offlineList(s) else fail(e)
            }
        }
    }

    private fun FilesUi.sameList(o: FilesUi) = kind == o.kind && sender == o.sender && year == o.year && tag == o.tag && sort == o.sort && descending == o.descending

    private fun offlineList(s: FilesUi) {
        val cached = cache?.getJson(listKey(s.kind))?.let(FilesLogic::parsePage)
        if (cached == null) {
            _state.update { it.copy(loading = false, offline = true, items = emptyList(), total = 0) }
            return
        }
        remember(cached.items)
        val list = FilesLogic.sortLocal(FilesLogic.filterLocal(cached.items, s.sender, s.year, s.tag), s.sort, s.descending)
        _state.update { it.copy(items = list, total = list.size, loading = false, offline = true, error = null) }
    }

    fun loadMore() {
        val a = api() ?: return
        val s = _state.value
        if (s.loading || s.offline || s.items.size >= s.total) return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val page = a.libraryList(query(s, s.items.size))
                remember(page.items)
                _state.update { if (it.sameList(s)) it.copy(items = it.items + page.items, total = page.total, loading = false) else it }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    // ---- search ----

    /** Full text over the whole library (server side, debounced by the screen). */
    fun setQuery(q: String) {
        _state.update { it.copy(query = q, results = if (q.isBlank()) null else it.results) }
        searchJob?.cancel()
        if (q.isBlank()) return
        val a = api() ?: return
        searchJob = scope.launch {
            kotlinx.coroutines.delay(300)
            try {
                val page = a.librarySearch(q.trim())
                remember(page.items)
                _state.update { if (it.query == q) it.copy(results = page.items) else it }
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e)) _state.update { if (it.query == q) it.copy(results = FilesLogic.matchLocal(index.values.toList(), q, 30), offline = true) else it } else fail(e)
            }
        }
    }

    // ---- one file ----

    fun show(item: LibItem?) = _state.update { it.copy(detail = item) }

    /** Marks an opened file as seen and refreshes the attention list. */
    fun seen(item: LibItem) {
        val a = api() ?: return
        if (item.needsAttention == null || item.source == "vault") return
        scope.launch {
            runCatching { a.librarySeen(item.id) }
            refreshAttention()
        }
    }

    /** Starts a chat turn with this file attached; [done] runs after the server took it (the screen jumps to the chat). */
    fun ask(item: LibItem, done: () -> Unit) {
        val a = api() ?: return
        _state.update { it.copy(busy = true, detail = null) }
        scope.launch {
            try {
                a.libraryAsk(item.id)
                _state.update { it.copy(busy = false) }
                done()
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    /** The file on disk (downloaded on first use), for sharing. */
    suspend fun fetch(ctx: android.content.Context, item: LibItem): java.io.File? {
        val a = api() ?: return null
        return try {
            io.github.jarvis.companion.files.FileCache.getLibrary(ctx, a, item.id, io.github.jarvis.companion.files.FileKinds.safe(item.filename.ifBlank { item.title }))
        } catch (e: Exception) {
            fail(e)
            null
        }
    }

    private fun replace(updated: LibItem) = _state.update { s ->
        fun List<LibItem>.sub() = map { if (it.id == updated.id) updated else it }
        s.copy(items = s.items.sub(), recents = s.recents.sub(), attention = s.attention.sub(), results = s.results?.sub(), detail = if (s.detail?.id == updated.id) updated else s.detail)
    }

    private fun drop(id: String) = _state.update { s ->
        fun List<LibItem>.sub() = filter { it.id != id }
        s.copy(items = s.items.sub(), total = (s.total - 1).coerceAtLeast(0), recents = s.recents.sub(), attention = s.attention.sub(), results = s.results?.sub(), detail = null)
    }

    private fun note(kind: UndoKind, undo: LibUndo, itemId: String) = _state.update { it.copy(undo = UndoNote(++undoSeq, kind, undo, itemId)) }

    fun undoShown() = _state.update { it.copy(undo = null) }

    private fun change(item: LibItem, body: JSONObject, kind: UndoKind) {
        val a = api() ?: return
        scope.launch {
            try {
                val r = a.libraryPatch(item.id, body)
                r.optJSONObject("item")?.let { replace(FilesLogic.parseItem(it)) }
                note(kind, FilesLogic.parseUndo(r), item.id)
                if (kind == UndoKind.MOVED) { refresh(); if (_state.value.view == FilesView.KIND) loadList() }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun toggleSelect(item: LibItem) = _state.update { s ->
        if (item.source == "vault") s else s.copy(selected = if (item.id in s.selected) s.selected - item.id else s.selected + item.id)
    }

    /** Everything seen so far, by id. */
    fun known(): Map<String, LibItem> = index

    fun loadKept(ctx: android.content.Context) {
        scope.launch { _state.update { it.copy(kept = withContext(Dispatchers.IO) { io.github.jarvis.companion.files.KeptFiles.of(ctx).ids() }) } }
    }

    /** Keeps the ticked files on the phone (or removes the copies when all are kept already). The vault is skipped. */
    fun keepSelected(ctx: android.content.Context) {
        val targets = FilesLogic.keepTargets(_state.value.selected, index)
        if (targets.isEmpty()) return
        val drop = FilesLogic.allKept(targets, _state.value.kept)
        val a = api()
        if (a == null && !drop) return
        _state.update { it.copy(busy = true, selected = emptySet()) }
        scope.launch {
            val store = io.github.jarvis.companion.files.KeptFiles.of(ctx)
            try {
                withContext(Dispatchers.IO) {
                    targets.forEach { t ->
                        if (drop) store.remove(t.id)
                        else if (t.id !in store.ids()) store.keep(t.id, io.github.jarvis.companion.files.FileKinds.safe(t.filename.ifBlank { t.title })) { f -> a!!.libraryDownload(t.id, f) }
                    }
                }
                _state.update { it.copy(busy = false, kept = store.ids()) }
            } catch (e: Exception) {
                fail(e)
                _state.update { it.copy(kept = store.ids()) }
            }
        }
    }

    fun clearSelection() = _state.update { it.copy(selected = emptySet()) }

    /** Moves every ticked file to [kind] (one request each; failures stop the run and show the error). */
    fun moveSelected(kind: String) = bulk { a, id -> a.libraryPatch(id, JSONObject().put("kind", kind)) }

    fun deleteSelected() = bulk { a, id -> a.libraryDelete(id) }

    private fun bulk(op: suspend (Api, String) -> Unit) {
        val a = api() ?: return
        val ids = _state.value.selected.toList()
        if (ids.isEmpty()) return
        _state.update { it.copy(busy = true, selected = emptySet()) }
        scope.launch {
            try {
                ids.forEach { op(a, it) }
                _state.update { it.copy(busy = false) }
                refresh()
                if (_state.value.view == FilesView.KIND) loadList()
            } catch (e: Exception) {
                fail(e)
                refresh()
            }
        }
    }

    fun rename(item: LibItem, title: String) = change(item, JSONObject().put("title", title.trim()), UndoKind.RENAMED)

    fun retag(item: LibItem, tags: List<String>) = change(item, JSONObject().put("tags", JSONArray(tags)), UndoKind.TAGGED)

    fun move(item: LibItem, kind: String) = change(item, JSONObject().put("kind", kind), UndoKind.MOVED)

    fun delete(item: LibItem) {
        val a = api() ?: return
        scope.launch {
            try {
                val r = a.libraryDelete(item.id)
                drop(item.id)
                val undo = FilesLogic.parseUndo(r)
                if (!r.optBoolean("permanent") && undo.restoreId != null) note(UndoKind.DELETED, undo, item.id)
                refresh()
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    /** Takes the last change back: a PATCH with the saved body, or a restore from the trash. */
    fun undo(n: UndoNote) {
        val a = api() ?: return
        _state.update { it.copy(undo = null) }
        scope.launch {
            try {
                val id = n.undo.restoreId
                if (id != null) a.libraryRestore(id) else n.undo.patch?.let { body -> a.libraryPatch(n.itemId, body) }
                refresh()
                if (_state.value.view == FilesView.KIND) loadList()
                if (_state.value.view == FilesView.STORAGE) loadStorage()
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    // ---- storage and trash ----

    fun loadStorage() {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val st = a.libraryStorage()
                val tr = a.libraryTrash()
                _state.update { it.copy(storage = st, trash = tr, loading = false, error = null) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun restore(id: String) {
        val a = api() ?: return
        scope.launch {
            try {
                a.libraryRestore(id)
                loadStorage()
                refresh()
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun emptyTrash() {
        val a = api() ?: return
        scope.launch {
            try {
                a.libraryEmptyTrash()
                loadStorage()
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    // ---- thumbnails ----

    private val thumbs = object : LruCache<String, Bitmap>(THUMBS) {}
    private val noThumb = HashSet<String>()

    /** A decoded thumbnail, or null when there is none (the screen shows the type icon). */
    suspend fun thumbnail(item: LibItem): Bitmap? {
        if (!item.hasThumb || item.id in noThumb) return null
        thumbs.get(item.id)?.let { return it }
        val a = api() ?: return null
        return try {
            val bytes = a.libraryThumbnail(item.id)
            val bmp = bytes?.let { withContext(Dispatchers.Default) { BitmapFactory.decodeByteArray(it, 0, it.size) } }
            if (bmp == null) noThumb.add(item.id) else thumbs.put(item.id, bmp)
            bmp
        } catch (_: Exception) {
            null
        }
    }

    // ---- Apps search ----

    /** Hits of [query] among the files seen so far; each leads to the Files page. */
    fun searchLocal(query: String): List<SettingsEntry> =
        FilesLogic.matchLocal(index.values.toList().asReversed(), query).map { SettingsEntry(FILE + it.id, it.title, it.sender) }

    /** Shows the sheet of a file found by [searchLocal]. */
    fun showFound(entryId: String) = show(index[entryId.removePrefix(FILE)])

    /** Registered in [AppsSearch.providers]: file names in the Apps search. */
    class Search(private val files: FilesController) : SearchProvider {
        override fun search(query: String) = files.searchLocal(query)
    }

    fun clear() {
        searchJob?.cancel()
        index.clear()
        thumbs.evictAll()
        noThumb.clear()
        _state.value = FilesUi()
    }

    companion object {
        const val FILE = "file:"
        private const val HOME = "files.home"
        private const val LIST = "files.list."
        private const val PAGE = 100
        private const val INDEX_MAX = 400
        private const val THUMBS = 80
    }
}
