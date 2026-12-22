package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.ListDetail
import io.github.jarvis.companion.data.ListSummary
import io.github.jarvis.companion.data.ListsLogic
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.QueuedOp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.util.UUID

data class ListsUi(
    val lists: List<ListSummary> = emptyList(),
    val archived: List<ListSummary> = emptyList(),
    val canShare: Boolean = false,
    val partner: String = "",
    /** The open list, or null on the overview. */
    val detail: ListDetail? = null,
    val showArchived: Boolean = false,
    val loaded: Boolean = false,
    val error: String? = null,
)

/**
 * Lists page state (`/lists*`): overview with counts, one list with tick, add, reorder, swipe delete, archive, share.
 * Offline: the last lists are read from [cache]; ticks and adds wait in the shared outbox ([offline]) and go out by
 * client id when the server is back (`PUT /lists/{ref}/items/by-client/{id}`), so a replay never adds twice.
 */
class ListsController(private val scope: CoroutineScope, private val api: () -> Api?, private val cache: OfflineCache? = null) {
    private val _state = MutableStateFlow(ListsUi())
    val state: StateFlow<ListsUi> = _state

    /** The shared outbox; set by the view model (registers the list sender). */
    var offline: OfflineController? = null
        set(v) {
            field = v
            v?.register(QueuedOp.LIST) { a, op -> send(a, op) }
            v?.register(QueuedOp.LIST_EDIT) { a, op -> sendEdit(a, op) }
        }

    init {
        cache?.getJson(OVERVIEW)?.let { o ->
            val ov = ListsLogic.parseOverview(o)
            _state.update { it.copy(lists = ListsLogic.withPendingOverview(ov.lists, pendingOps()), canShare = ov.canShare, partner = ov.partner) }
        }
    }

    private fun pendingOps(): List<JSONObject> =
        (offline?.queued(QueuedOp.LIST).orEmpty() + offline?.queued(QueuedOp.LIST_EDIT).orEmpty())
            .mapNotNull { runCatching { JSONObject(it.text) }.getOrNull() }

    private fun cachedDetail(ref: String): ListDetail? =
        cache?.getJson(DETAIL + ref)?.let { ListsLogic.withPending(ListsLogic.parseDetail(it), pendingOps()) }

    private fun remember(d: ListDetail?) {
        if (d != null) cache?.put(DETAIL + d.summary.id, ListsLogic.detailJson(d))
    }

    private suspend fun send(a: Api, op: io.github.jarvis.companion.data.QueuedOp) {
        val o = JSONObject(op.text)
        val ref = o.optString("ref")
        val done = if (o.has("done")) o.optBoolean("done") else null
        val cid = o.optString("cid")
        if (cid.isNotEmpty()) a.listItemUpsert(ref, cid, o.optString("text").ifEmpty { null }, done)
        else if (done != null) a.listItemDone(ref, o.optInt("item_id"), done)
        if (_state.value.detail?.summary?.id == ref) refresh()
    }

    private suspend fun sendEdit(a: Api, op: QueuedOp) {
        val o = JSONObject(op.text)
        val ref = o.optString("ref")
        try {
            when (o.optString("op")) {
                "delete" -> a.listItemDelete(ref, o.optInt("item_id"))
                "text" -> a.listItemText(ref, o.optInt("item_id"), o.optString("text"))
                "order" -> a.listOrder(ref, o.optJSONArray("items")?.let { x -> (0 until x.length()).map { x.getInt(it) } }.orEmpty())
                "rename" -> a.listPatch(ref, JSONObject().put("name", o.optString("name")))
                "archive" -> a.listPatch(ref, JSONObject().put("archived", o.optBoolean("on")))
                "share" -> a.listShare(ref, o.optBoolean("on")) // owner only: a 403 stays as "refused" for Retry / Discard
            }
        } catch (e: ApiException) {
            if (e.code != 404) throw e // list or item already gone
        }
    }

    /** Item edit/delete: sent now, or (no signal) kept in the outbox, one entry per item and kind, latest wins. */
    private suspend fun editOrQueue(a: Api, ref: String, kind: String, itemId: Int = 0, text: String? = null, extra: JSONObject.() -> Unit = {}) {
        val body = JSONObject().put("op", kind).put("ref", ref).put("item_id", itemId).apply { text?.let { put("text", it) } }.apply(extra)
        val id = "le:$kind:$ref:$itemId"
        try {
            sendEdit(a, QueuedOp(id, QueuedOp.LIST_EDIT, body.toString(), 0))
        } catch (e: Exception) {
            val q = offline
            if (q == null || !OfflineLogic.isOffline(e)) throw e
            q.submit(QueuedOp.LIST_EDIT, id, body.toString())
        }
    }

    /** Queue an item change for later (no signal); the open list shows it at once. */
    private fun queue(ref: String, clientId: String? = null, itemId: Int? = null, text: String? = null, done: Boolean? = null) {
        val o = offline ?: return
        val id = ListsLogic.opId(ref, clientId, itemId)
        val prev = o.queued(QueuedOp.LIST).firstOrNull { it.id == id }?.let { runCatching { JSONObject(it.text) }.getOrNull() }
        val body = ListsLogic.opJson(ref, clientId, itemId, text ?: prev?.optString("text")?.ifEmpty { null }, done)
        o.submit(QueuedOp.LIST, id, body.toString())
    }

    private fun fail(e: Exception) = _state.update { it.copy(loaded = true, error = (e as? ApiException)?.message ?: e.message ?: "$e") }

    private fun run(block: suspend (Api) -> Unit) {
        val a = api() ?: return
        scope.launch {
            try {
                block(a)
            } catch (e: Exception) {
                fail(e)
                refresh()
            }
        }
    }

    fun refresh() {
        val a = api() ?: return
        scope.launch {
            try {
                val o = a.lists()
                val arch = if (_state.value.showArchived) a.lists(archived = true).lists else _state.value.archived
                val open = _state.value.detail?.summary?.id
                val detail = open?.let { runCatching { a.listGet(it) }.getOrNull() }?.let { ListsLogic.withPending(it, pendingOps()) }
                cache?.put(OVERVIEW, ListsLogic.overviewJson(o))
                remember(detail)
                _state.update { it.copy(lists = ListsLogic.withPendingOverview(o.lists, pendingOps()), archived = arch, canShare = o.canShare, partner = o.partner, detail = detail ?: it.detail, loaded = true, error = null) }
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e)) offlineView() else fail(e)
            }
        }
    }

    /** Without a connection: the cached overview and open list, with the outbox's changes on top. */
    private fun offlineView() {
        val ov = cache?.getJson(OVERVIEW)?.let(ListsLogic::parseOverview)
        _state.update { st ->
            val ref = st.detail?.summary?.id
            st.copy(
                lists = ov?.lists?.let { ListsLogic.withPendingOverview(it, pendingOps()) } ?: st.lists, canShare = ov?.canShare ?: st.canShare, partner = ov?.partner ?: st.partner,
                detail = ref?.let { cachedDetail(it) } ?: st.detail, loaded = true, error = null,
            )
        }
    }

    fun open(s: ListSummary) {
        _state.update { it.copy(detail = cachedDetail(s.id) ?: ListDetail(s, emptyList())) }
        val a = api() ?: return
        scope.launch {
            try {
                val d = ListsLogic.withPending(a.listGet(s.id), pendingOps())
                remember(d)
                _state.update { it.copy(detail = d, error = null) }
            } catch (e: Exception) {
                if (!OfflineLogic.isOffline(e)) fail(e)
            }
        }
    }

    fun close() {
        _state.update { it.copy(detail = null) }
        refresh()
    }

    fun toggleArchived() {
        _state.update { it.copy(showArchived = !it.showArchived) }
        refresh()
    }

    fun create(name: String) {
        if (name.isBlank()) return
        run { a ->
            val s = a.listCreate(name.trim())
            _state.update { it.copy(detail = ListDetail(s, emptyList())) }
            refresh()
        }
    }

    private fun update(f: (ListDetail) -> ListDetail) = _state.update { st -> st.detail?.let { st.copy(detail = f(it)) } ?: st }

    private fun withItems(d: ListDetail, items: List<io.github.jarvis.companion.data.ListItem>) =
        d.copy(items = items, summary = ListsLogic.withCounts(d.summary, items))

    fun add(text: String) {
        val d = _state.value.detail ?: return
        if (text.isBlank()) return
        val cid = UUID.randomUUID().toString()
        val ref = d.summary.id
        fun later() {
            queue(ref, clientId = cid, text = text.trim(), done = false)
            update { cur -> ListsLogic.withPending(cur, listOf(ListsLogic.opJson(ref, cid, text = text.trim(), done = false))) }
        }
        val a = api() ?: return later()
        scope.launch {
            try {
                val added = a.listItemAdd(ref, text.trim(), cid)
                update { cur -> withItems(cur, cur.items + added) }
                remember(_state.value.detail)
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e) && offline != null) later() else { fail(e); refresh() }
            }
        }
    }

    fun tick(id: Int, done: Boolean) {
        val d = _state.value.detail ?: return
        val ref = d.summary.id
        update { cur -> withItems(cur, ListsLogic.withDone(cur.items, id, done)) }
        val local = d.items.firstOrNull { it.id == id }?.clientId.orEmpty()
        if (local.isNotEmpty()) return queue(ref, clientId = local, done = done) // added offline: one upsert
        val a = api() ?: return queue(ref, itemId = id, done = done)
        scope.launch {
            try {
                a.listItemDone(ref, id, done)
                remember(_state.value.detail)
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e) && offline != null) queue(ref, itemId = id, done = done) else { fail(e); refresh() }
            }
        }
    }

    /** Swipe delete: off the list at once, sent after the undo time (see [OfflineController.submitHeld]). */
    fun remove(id: Int) {
        val d = _state.value.detail ?: return
        val q = offline ?: return
        val ref = d.summary.id
        val at = d.items.indexOfFirst { it.id == id }
        val item = d.items.getOrNull(at) ?: return
        val key = "le:delete:$ref:$id"
        // added on this phone and not sent yet: its queued add is all there is to delete
        val local = if (item.clientId.isNotEmpty()) q.queued(QueuedOp.LIST).firstOrNull { it.id == ListsLogic.opId(ref, item.clientId) } else null
        update { cur -> withItems(cur, ListsLogic.without(cur.items, id)) }
        if (local != null) q.drop(local.id)
        else q.submitHeld(QueuedOp.LIST_EDIT, key, JSONObject().put("op", "delete").put("ref", ref).put("item_id", id).put("name", item.text).toString())
        _undo.tryEmit(Undo {
            if (local != null) q.submit(local.kind, local.id, local.text) else if (!q.takeBack(key)) return@Undo refresh()
            update { cur -> if (cur.summary.id == ref) withItems(cur, ListsLogic.insertAt(cur.items, at, item)) else cur }
        })
    }

    private val _undo = MutableSharedFlow<Undo>(extraBufferCapacity = 4)

    /** Emits after each deleted item so the page can offer Undo. */
    val undo: SharedFlow<Undo> = _undo

    fun move(id: Int, delta: Int) {
        val d = _state.value.detail ?: return
        val moved = ListsLogic.move(d.items, id, delta)
        if (moved == d.items) return
        update { it.copy(items = moved) }
        val ids = moved.filter { it.id > 0 }.map { it.id } // items added offline have no server id yet
        run { a -> editOrQueue(a, d.summary.id, "order") { put("items", org.json.JSONArray(ids)) } }
    }

    fun rename(name: String) {
        val d = _state.value.detail ?: return
        if (name.isBlank() || name.trim() == d.summary.name) return
        val n = name.trim()
        update { it.copy(summary = it.summary.copy(name = n)) }
        run { a -> editOrQueue(a, d.summary.id, "rename") { put("name", n) } }
    }

    fun editItem(id: Int, text: String) {
        val d = _state.value.detail ?: return
        if (text.isBlank() || id < 0) return
        val t = text.trim()
        update { cur -> withItems(cur, cur.items.map { if (it.id == id) it.copy(text = t) else it }) }
        run { a -> editOrQueue(a, d.summary.id, "text", id, t) }
    }

    fun archive(on: Boolean) {
        val d = _state.value.detail ?: return
        run { a ->
            editOrQueue(a, d.summary.id, "archive") { put("on", on) }
            _state.update { it.copy(detail = null) }
            refresh()
        }
    }

    fun share(on: Boolean) {
        val d = _state.value.detail ?: return
        update { it.copy(summary = it.summary.copy(shared = on)) }
        run { a ->
            editOrQueue(a, d.summary.id, "share") { put("on", on) }
            refresh()
        }
    }

    fun deleteList() {
        val d = _state.value.detail ?: return
        run { a ->
            a.listDelete(d.summary.id)
            _state.update { it.copy(detail = null) }
            refresh()
        }
    }

    fun clear() = _state.update { ListsUi() }

    companion object {
        const val OVERVIEW = "lists"
        const val DETAIL = "lists:"
    }
}
