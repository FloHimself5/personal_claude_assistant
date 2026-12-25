package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.ListDetail
import io.github.jarvis.companion.data.ListSummary
import io.github.jarvis.companion.data.ListsLogic
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OpSender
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
            v?.register(QueuedOp.LIST_EDIT) { a, op -> send(a, op) }
        }

    init {
        cache?.getJson(OVERVIEW)?.let { o ->
            val ov = ListsLogic.parseOverview(o)
            _state.update { it.copy(lists = ListsLogic.withPendingOverview(ov.lists, pendingOps()), canShare = ov.canShare, partner = ov.partner) }
        }
    }

    private fun pendingOps(): List<JSONObject> =
        (offline?.queued(QueuedOp.LIST).orEmpty() + offline?.queued(QueuedOp.LIST_EDIT).orEmpty()).filter { !it.failed }
            .mapNotNull { runCatching { JSONObject(it.text) }.getOrNull() }

    private fun cachedDetail(ref: String): ListDetail? =
        cache?.getJson(DETAIL + ref)?.let { ListsLogic.withPending(ListsLogic.parseDetail(it), pendingOps()) }

    private fun remember(d: ListDetail?) {
        if (d != null) cache?.put(DETAIL + d.summary.id, ListsLogic.detailJson(d))
    }

    private suspend fun send(a: Api, op: QueuedOp) {
        try {
            OpSender.send(a, op)
        } catch (e: Exception) {
            if (OfflineLogic.verdict(e) == OfflineLogic.Verdict.REFUSED && e !is kotlinx.coroutines.CancellationException) refresh(error = e.message ?: "$e")
            throw e
        }
        if (op.kind == QueuedOp.LIST_EDIT || _state.value.detail?.summary?.id == JSONObject(op.text).optString("ref")) refresh()
    }

    // Every change goes into the outbox first and is sent from there, so an older waiting one never overwrites a newer one.

    /** Item edit or a change of the list itself: one entry per item and kind, the latest wins. */
    private fun edit(ref: String, kind: String, itemId: Int = 0, extra: JSONObject.() -> Unit = {}) {
        val body = JSONObject().put("op", kind).put("ref", ref).put("item_id", itemId).apply(extra)
        offline?.submit(QueuedOp.LIST_EDIT, "le:$kind:$ref:$itemId", body.toString())
    }

    /** Queue an add or a tick; the open list shows it at once. */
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

    /** [error]: why a change was refused; it stays readable over the list that comes back. */
    fun refresh(error: String? = null) {
        val a = api() ?: return
        scope.launch {
            try {
                val o = a.lists()
                val arch = if (_state.value.showArchived) a.lists(archived = true).lists else _state.value.archived
                val open = _state.value.detail?.summary?.id
                val detail = open?.let { runCatching { a.listGet(it) }.getOrNull() }?.let { ListsLogic.withPending(it, pendingOps()) }
                cache?.put(OVERVIEW, ListsLogic.overviewJson(o))
                remember(detail)
                _state.update { it.copy(lists = ListsLogic.withPendingOverview(o.lists, pendingOps()), archived = arch, canShare = o.canShare, partner = o.partner, detail = detail ?: it.detail, loaded = true, error = error) }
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
        queue(ref, clientId = cid, text = text.trim(), done = false)
        update { cur -> ListsLogic.withPending(cur, listOf(ListsLogic.opJson(ref, cid, text = text.trim(), done = false))) }
    }

    fun tick(id: Int, done: Boolean) {
        val d = _state.value.detail ?: return
        update { cur -> withItems(cur, ListsLogic.withDone(cur.items, id, done)) }
        val cid = d.items.firstOrNull { it.id == id }?.clientId.orEmpty()
        if (cid.isNotEmpty()) queue(d.summary.id, clientId = cid, done = done) // added on this phone: one upsert
        else queue(d.summary.id, itemId = id, done = done)
    }

    /** Swipe delete: off the list at once, sent after the undo time (see [OfflineController.submitHeld]). */
    fun remove(id: Int) {
        val d = _state.value.detail ?: return
        val q = offline ?: return
        val ref = d.summary.id
        val at = d.items.indexOfFirst { it.id == id }
        val item = d.items.getOrNull(at) ?: return
        val mine = item.clientId.isNotEmpty() // added on this phone, the server's id is not known here yet
        val key = if (mine) ListsLogic.opId(ref, item.clientId) else "le:delete:$ref:$id"
        val local = if (mine) q.queued(QueuedOp.LIST).firstOrNull { it.id == key } else null
        update { cur -> withItems(cur, ListsLogic.without(cur.items, id)) }
        if (local != null && !local.tried) q.drop(local.id) // never sent: its queued add is all there is to delete
        else if (mine) q.submitHeld(QueuedOp.LIST_EDIT, key, JSONObject().put("op", "cancel").put("ref", ref).put("cid", item.clientId).put("name", item.text).toString())
        else q.submitHeld(QueuedOp.LIST_EDIT, key, JSONObject().put("op", "delete").put("ref", ref).put("item_id", id).put("name", item.text).toString())
        _undo.tryEmit(Undo {
            if (local != null && (!local.tried || q.has(key))) q.submit(local.kind, local.id, local.text) else if (!q.takeBack(key)) return@Undo refresh()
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
        edit(d.summary.id, "order") { put("items", org.json.JSONArray(ids)) }
    }

    fun rename(name: String) {
        val d = _state.value.detail ?: return
        if (name.isBlank() || name.trim() == d.summary.name) return
        val n = name.trim()
        update { it.copy(summary = it.summary.copy(name = n)) }
        edit(d.summary.id, "rename") { put("name", n) }
    }

    fun editItem(id: Int, text: String) {
        val d = _state.value.detail ?: return
        if (text.isBlank() || id < 0) return
        val t = text.trim()
        update { cur -> withItems(cur, cur.items.map { if (it.id == id) it.copy(text = t) else it }) }
        edit(d.summary.id, "text", id) { put("text", t) }
    }

    fun archive(on: Boolean) {
        val d = _state.value.detail ?: return
        edit(d.summary.id, "archive") { put("on", on) }
        _state.update { it.copy(detail = null) }
        refresh()
    }

    fun share(on: Boolean) {
        val d = _state.value.detail ?: return
        update { it.copy(summary = it.summary.copy(shared = on)) }
        edit(d.summary.id, "share") { put("on", on) }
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
