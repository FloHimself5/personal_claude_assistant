package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.ListDetail
import io.github.jarvis.companion.data.ListSummary
import io.github.jarvis.companion.data.ListsLogic
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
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

/** Lists page state (`/lists*`): overview with counts, one list with tick, add, reorder, swipe delete, archive, share. */
class ListsController(private val scope: CoroutineScope, private val api: () -> Api?) {
    private val _state = MutableStateFlow(ListsUi())
    val state: StateFlow<ListsUi> = _state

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
                val detail = open?.let { runCatching { a.listGet(it) }.getOrNull() }
                _state.update { it.copy(lists = o.lists, archived = arch, canShare = o.canShare, partner = o.partner, detail = detail, loaded = true, error = null) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun open(s: ListSummary) {
        _state.update { it.copy(detail = ListDetail(s, emptyList())) }
        run { a -> _state.update { it.copy(detail = a.listGet(s.id), error = null) } }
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
        run { a ->
            val added = a.listItemAdd(d.summary.id, text.trim(), cid)
            update { cur -> withItems(cur, cur.items + added) }
        }
    }

    fun tick(id: Int, done: Boolean) {
        val d = _state.value.detail ?: return
        update { cur -> withItems(cur, ListsLogic.withDone(cur.items, id, done)) }
        run { a -> a.listItemDone(d.summary.id, id, done) }
    }

    fun remove(id: Int) {
        val d = _state.value.detail ?: return
        update { cur -> withItems(cur, ListsLogic.without(cur.items, id)) }
        run { a -> a.listItemDelete(d.summary.id, id) }
    }

    fun move(id: Int, delta: Int) {
        val d = _state.value.detail ?: return
        val moved = ListsLogic.move(d.items, id, delta)
        if (moved == d.items) return
        update { it.copy(items = moved) }
        run { a -> a.listOrder(d.summary.id, moved.map { it.id }) }
    }

    fun archive(on: Boolean) {
        val d = _state.value.detail ?: return
        run { a ->
            a.listPatch(d.summary.id, JSONObject().put("archived", on))
            _state.update { it.copy(detail = null) }
            refresh()
        }
    }

    fun share(on: Boolean) {
        val d = _state.value.detail ?: return
        run { a -> _state.update { it.copy(detail = a.listShare(d.summary.id, on), error = null) } }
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
}
