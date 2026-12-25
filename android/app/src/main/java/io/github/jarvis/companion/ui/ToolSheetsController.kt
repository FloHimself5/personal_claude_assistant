package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.MessagesLogic
import io.github.jarvis.companion.data.MessagesView
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OpSender
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.TodoFilter
import io.github.jarvis.companion.data.TodoRow
import io.github.jarvis.companion.data.TodosLogic
import io.github.jarvis.companion.widget.CommuteData
import io.github.jarvis.companion.widget.parseCommute
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject

/** [items] = all open todos (server list plus queued changes); [filter] picks the project list; [asOf] > 0 and [stale] mark a cached read. */
data class TodosUi(
    val items: List<TodoRow> = emptyList(),
    val loaded: Boolean = false,
    val loading: Boolean = false,
    val error: String? = null,
    val filter: TodoFilter = TodoFilter.All,
    val asOf: Long = 0,
    val stale: Boolean = false,
    /** Automation items waiting for accept/drop (`GET /todos?inbox=true`); empty when none or the server has no inbox. */
    val inbox: List<TodoRow> = emptyList(),
)

data class CommuteUi(val data: CommuteData? = null, val loading: Boolean = false, val error: String? = null)

data class MessagesUi(
    val view: MessagesView? = null,
    val loading: Boolean = false,
    val sending: Boolean = false,
    /** Person the last message went to (shows "Sent to ..."). */
    val sentTo: String? = null,
    val error: String? = null,
)

/** The small native sheets behind the Apps tools: Todos (`/todos`), Commute (`/commute`), Messages (`/messages/latest`, `/messages/send`). */
class ToolSheetsController(private val scope: CoroutineScope, private val api: () -> Api?, private val cache: OfflineCache? = null) {
    private val _todos = MutableStateFlow(TodosUi())
    val todos: StateFlow<TodosUi> = _todos
    private val _commute = MutableStateFlow(CommuteUi())
    val commute: StateFlow<CommuteUi> = _commute
    private val _messages = MutableStateFlow(MessagesUi())
    val messages: StateFlow<MessagesUi> = _messages

    private fun msg(e: Exception) = e.message ?: "$e"

    // ---- Todos ----
    // Every change goes into the shared outbox first, as a `todo` op (`td:<op>:<id>`) shown on top of the list, and is sent
    // from there: at once, or when the server is back. So an older waiting change can never overwrite a newer one. Without
    // signal the last read comes from the cache (with its as-of time).

    /** The shared outbox; set by the view model (registers the todo sender). */
    var offline: OfflineController? = null
        set(v) {
            field = v
            v?.register(QueuedOp.TODO) { a, op -> send(a, op) }
        }

    /** The waiting changes without the refused ones and [sent] (just answered, about to leave the queue). */
    private fun pendingOps(sent: QueuedOp? = null): List<JSONObject> =
        offline?.queued(QueuedOp.TODO).orEmpty().filter { !it.failed && !(it.id == sent?.id && it.text == sent.text) }
            .mapNotNull { runCatching { JSONObject(it.text) }.getOrNull() }

    private fun setItems(server: List<TodoRow>, stale: Boolean, asOf: Long = 0, error: String? = null, sent: QueuedOp? = null) = _todos.update {
        val items = TodosLogic.withPending(server, pendingOps(sent))
        it.copy(items = items, filter = TodosLogic.validFilter(items, it.filter), loaded = true, loading = false, error = error, stale = stale, asOf = asOf)
    }

    private fun remember(o: JSONObject) = cache?.put(TODOS_KEY, TodosLogic.toJson(TodosLogic.parse(o)))

    /** The cached list (with the queue on top), shown before the first answer and when there is no signal. */
    fun loadCached() {
        val o = cache?.getJson(TODOS_KEY) ?: return
        if (!_todos.value.loaded) setItems(TodosLogic.parse(o), stale = true, asOf = cache.savedAt(TODOS_KEY) ?: 0)
    }

    /** [error]: why a change was refused; it stays readable over the list that comes back. */
    fun refreshTodos(error: String? = null) {
        val a = api() ?: return
        loadCached()
        _todos.update { it.copy(loading = true) }
        scope.launch {
            try {
                val o = a.json("GET", "/todos")
                remember(o)
                setItems(TodosLogic.parse(o), stale = false, error = error)
                refreshInbox(a)
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e) && cache?.getJson(TODOS_KEY) != null) {
                    val c = cache.getJson(TODOS_KEY)!!
                    setItems(TodosLogic.parse(c), stale = true, asOf = cache.savedAt(TODOS_KEY) ?: 0, error = error)
                } else {
                    _todos.update { it.copy(loading = false, error = msg(e)) }
                }
            }
        }
    }

    /** The "To confirm" strip: any error (older server, offline) just hides it. */
    private suspend fun refreshInbox(a: Api) {
        val rows = try { TodosLogic.parse(a.json("GET", "/todos?inbox=true")) } catch (e: Exception) { emptyList() }
        _todos.update { it.copy(inbox = TodosLogic.inboxWithPending(rows, pendingOps())) }
    }

    /** Hides a todo until [showFrom] ("yyyy-MM-dd"). */
    fun snooze(id: Int, showFrom: String) = idOp(TodosLogic.snoozeOp(id, showFrom)) { TodosLogic.without(it, id) }

    /** Moves the due date to [whenDue] ("yyyy-MM-dd" or "someday") and clears a snooze. */
    fun reschedule(id: Int, whenDue: String) = idOp(TodosLogic.rescheduleOp(id, whenDue)) { l ->
        l.map { if (it.id == id) it.copy(due = whenDue.takeIf { w -> w != "someday" }, slipped = false, overdue = false) else it }
    }

    fun archive(id: Int) = idOp(TodosLogic.idOp(TodosLogic.ARCHIVE, id)) { TodosLogic.without(it, id) }

    /** Takes an automation item from "To confirm" into the list. */
    fun acceptInbox(id: Int) = inboxOp(TodosLogic.idOp(TodosLogic.ACCEPT, id))

    /** Throws an automation item away. */
    fun dropInbox(id: Int) = inboxOp(TodosLogic.idOp(TodosLogic.DROP, id))

    private fun inboxOp(op: JSONObject) {
        val id = op.optInt("id")
        _todos.update { it.copy(inbox = it.inbox.filter { t -> t.id != id }) }
        change(op)
    }

    private fun idOp(op: JSONObject, local: (List<TodoRow>) -> List<TodoRow>) {
        if (TodosLogic.isLocal(op.optInt("id"))) return // not on the server yet
        _todos.update { it.copy(items = local(it.items)) }
        change(op)
    }

    fun setFilter(f: TodoFilter) = _todos.update { it.copy(filter = f) }

    /** Adds one natural-language line (`/todos/quick`); on a project list the todo goes to that project. */
    fun addTodo(text: String, project: String? = TodosLogic.projectOf(_todos.value.filter)) {
        if (!TodosLogic.canAdd(text)) return
        val op = TodosLogic.addOp(TodosLogic.tempId(System.nanoTime()), text, quick = true, project = project)
        queue(TodosLogic.opId(TodosLogic.QUICK, op.optInt("tid")), op)
    }

    /** Ticks a todo off: it leaves the list at once; a repeating one comes back as its next occurrence. */
    fun tick(id: Int) {
        _todos.update { it.copy(items = TodosLogic.without(it.items, id)) }
        if (!TodosLogic.isLocal(id)) return change(TodosLogic.idOp(TodosLogic.DONE, id))
        val q = offline ?: return
        for (o in localOps(id)) if (o.tried) q.submit(QueuedOp.TODO, o.id, cancelOp(o)) else q.drop(o.id)
    }

    /** Takes back the add [o], which the server may have although its answer was lost. */
    private fun cancelOp(o: QueuedOp): String =
        JSONObject(o.text).let { JSONObject().put("op", TodosLogic.CANCEL).put("client_id", it.optString("client_id")).put("text", it.optString("text")) }.toString()

    fun deleteTodo(id: Int) {
        val q = offline ?: return
        val at = _todos.value.items.indexOfFirst { it.id == id }
        val row = _todos.value.items.getOrNull(at)
        val key = TodosLogic.opId(TodosLogic.DEL, id)
        val local = if (TodosLogic.isLocal(id)) localOps(id) else emptyList()
        _todos.update { it.copy(items = TodosLogic.without(it.items, id)) }
        if (TodosLogic.isLocal(id)) for (o in local) if (o.tried) q.submitHeld(QueuedOp.TODO, o.id, cancelOp(o)) else q.drop(o.id)
        else q.submitHeld(QueuedOp.TODO, key, JSONObject().put("op", TodosLogic.DEL).put("id", id).put("text", row?.text.orEmpty()).toString())
        _undo.tryEmit(Undo {
            val back = if (local.isEmpty()) q.takeBack(key) else local.all { o -> (!o.tried || q.has(o.id)).also { if (it) q.submit(o.kind, o.id, o.text) } }
            if (back && row != null) _todos.update { it.copy(items = TodosLogic.insertAt(it.items, at, row)) } else refreshTodos()
        })
    }

    private val _undo = MutableSharedFlow<Undo>(extraBufferCapacity = 4)

    /** Emits after each deleted todo so the sheet can offer Undo. */
    val undo: SharedFlow<Undo> = _undo

    private fun localOps(id: Int): List<QueuedOp> =
        offline?.queued(QueuedOp.TODO)?.filter { runCatching { JSONObject(it.text).optInt("tid") == id }.getOrDefault(false) }.orEmpty()

    /** Edits priority, repeat, project, due, remind time or text ([fields] as in `PATCH /todos/{id}`; null clears). */
    fun editTodo(id: Int, fields: JSONObject) {
        _todos.update { st -> st.copy(items = st.items.map { if (it.id == id) TodosLogic.applyFields(it, fields) else it }) }
        if (TodosLogic.isLocal(id)) {
            // not sent yet: the change goes into its queued add
            val q = localOps(id).firstOrNull() ?: return
            queue(q.id, TodosLogic.mergeFields(JSONObject(q.text), TodosLogic.editBody(fields)))
            return
        }
        val prev = offline?.queued(QueuedOp.TODO)?.firstOrNull { it.id == TodosLogic.opId(TodosLogic.EDIT, id) }?.let { runCatching { JSONObject(it.text) }.getOrNull() }
        change(TodosLogic.mergeFields(prev, TodosLogic.editBody(fields)).put("op", TodosLogic.EDIT).put("id", id))
    }

    /** Queues a change of a todo the server knows, behind everything queued before it. */
    private fun change(op: JSONObject) = queue(TodosLogic.opId(op.optString("op"), op.optInt("id")), op, last = true)

    private fun queue(id: String, op: JSONObject, last: Boolean = false) {
        offline?.submit(QueuedOp.TODO, id, op.toString(), last)
        _todos.update { it.copy(items = TodosLogic.withPending(cache?.getJson(TODOS_KEY)?.let(TodosLogic::parse) ?: it.items.filter { t -> !TodosLogic.isLocal(t.id) }, pendingOps())) }
    }

    private suspend fun send(a: Api, op: QueuedOp) {
        val r = try {
            OpSender.send(a, op)
        } catch (e: Exception) {
            if (OfflineLogic.verdict(e) == OfflineLogic.Verdict.REFUSED && e !is kotlinx.coroutines.CancellationException) refreshTodos(error = msg(e)) // back to what the server has
            throw e
        }
        if (r != null && r.has("items")) { remember(r); setItems(TodosLogic.parse(r), stale = false, sent = op) }
        else if (r != null) refreshTodos() // accept/drop answer without a list
    }

    // ---- Commute ----

    fun refreshCommute(force: Boolean = false) {
        val a = api() ?: return
        _commute.update { it.copy(loading = true) }
        scope.launch {
            try {
                val o = a.json("GET", "/commute" + if (force) "?refresh=1" else "")
                _commute.update { CommuteUi(data = parseCommute(o)) }
            } catch (e: Exception) {
                _commute.update { it.copy(loading = false, error = msg(e)) }
            }
        }
    }

    // ---- Messages ----

    fun refreshMessages() {
        val a = api() ?: return
        _messages.update { it.copy(loading = true) }
        scope.launch {
            try {
                val o = a.json("GET", "/messages/latest")
                _messages.update { it.copy(view = MessagesLogic.parse(o), loading = false, error = null) }
            } catch (e: Exception) {
                _messages.update { it.copy(loading = false, error = msg(e)) }
            }
        }
    }

    /** Sends [text] to [to] (null = the only other member); [onSent] runs on success. */
    fun sendMessage(text: String, to: String?, onSent: () -> Unit) {
        val a = api() ?: return
        if (!MessagesLogic.canSend(text)) return
        _messages.update { it.copy(sending = true, error = null) }
        scope.launch {
            try {
                val o = a.json("POST", "/messages/send", MessagesLogic.sendBody(text, to))
                _messages.update { it.copy(sending = false, sentTo = o.optString("to").ifEmpty { to }) }
                onSent()
                refreshMessages()
            } catch (e: Exception) {
                _messages.update { it.copy(sending = false, error = msg(e)) }
            }
        }
    }
}

private const val TODOS_KEY = "todos"
