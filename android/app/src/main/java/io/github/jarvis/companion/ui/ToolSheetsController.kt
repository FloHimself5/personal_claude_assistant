package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.MessagesLogic
import io.github.jarvis.companion.data.MessagesView
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.TodoFilter
import io.github.jarvis.companion.data.TodoRow
import io.github.jarvis.companion.data.TodosLogic
import io.github.jarvis.companion.widget.CommuteData
import io.github.jarvis.companion.widget.parseCommute
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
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
    // Online: sent at once. Without signal: the last read comes from the cache (with its as-of time) and adds, ticks and
    // edits wait in the shared outbox as `todo` ops (`td:<op>:<id>`), shown on top of the list, and go out when the server is back.

    /** The shared outbox; set by the view model (registers the todo sender). */
    var offline: OfflineController? = null
        set(v) {
            field = v
            v?.register(QueuedOp.TODO) { a, op -> send(a, op) }
        }

    private fun pendingOps(): List<JSONObject> =
        offline?.queued(QueuedOp.TODO).orEmpty().mapNotNull { runCatching { JSONObject(it.text) }.getOrNull() }

    private fun shown(server: List<TodoRow>) = TodosLogic.withPending(server, pendingOps())

    private fun setItems(server: List<TodoRow>, stale: Boolean, asOf: Long = 0) = _todos.update {
        val items = shown(server)
        it.copy(items = items, filter = TodosLogic.validFilter(items, it.filter), loaded = true, loading = false, error = null, stale = stale, asOf = asOf)
    }

    private fun remember(o: JSONObject) = cache?.put(TODOS_KEY, TodosLogic.toJson(TodosLogic.parse(o)))

    /** The cached list (with the queue on top), shown before the first answer and when there is no signal. */
    fun loadCached() {
        val o = cache?.getJson(TODOS_KEY) ?: return
        if (!_todos.value.loaded) setItems(TodosLogic.parse(o), stale = true, asOf = cache.savedAt(TODOS_KEY) ?: 0)
    }

    fun refreshTodos() {
        val a = api() ?: return
        loadCached()
        _todos.update { it.copy(loading = true) }
        scope.launch {
            try {
                val o = a.json("GET", "/todos")
                remember(o)
                setItems(TodosLogic.parse(o), stale = false)
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e) && cache?.getJson(TODOS_KEY) != null) {
                    val c = cache.getJson(TODOS_KEY)!!
                    setItems(TodosLogic.parse(c), stale = true, asOf = cache.savedAt(TODOS_KEY) ?: 0)
                } else {
                    _todos.update { it.copy(loading = false, error = msg(e)) }
                }
            }
        }
    }

    fun setFilter(f: TodoFilter) = _todos.update { it.copy(filter = f) }

    /** Adds one natural-language line (`/todos/quick`); on a project list the todo goes to that project. */
    fun addTodo(text: String, project: String? = TodosLogic.projectOf(_todos.value.filter)) {
        if (!TodosLogic.canAdd(text)) return
        val a = api() ?: return
        val op = TodosLogic.addOp(TodosLogic.tempId(System.nanoTime()), text, quick = true, project = project)
        scope.launch {
            try {
                sendAdd(a, op)?.let { o -> remember(o); setItems(TodosLogic.parse(o), stale = false) }
            } catch (e: Exception) {
                if (offline != null && OfflineLogic.isOffline(e)) queue(TodosLogic.opId(TodosLogic.QUICK, op.optInt("tid")), op)
                else { _todos.update { it.copy(error = msg(e)) }; refreshTodos() }
            }
        }
    }

    /** Ticks a todo off: it leaves the list at once; a repeating one comes back as its next occurrence. */
    fun tick(id: Int) {
        val api = api() ?: return
        _todos.update { it.copy(items = TodosLogic.without(it.items, id)) }
        if (TodosLogic.isLocal(id)) return dropLocal(id)
        scope.launch { changeOrQueue(api, TodosLogic.opId(TodosLogic.DONE, id), JSONObject().put("op", TodosLogic.DONE).put("id", id)) }
    }

    fun deleteTodo(id: Int) {
        val api = api() ?: return
        _todos.update { it.copy(items = TodosLogic.without(it.items, id)) }
        if (TodosLogic.isLocal(id)) return dropLocal(id)
        scope.launch { changeOrQueue(api, TodosLogic.opId(TodosLogic.DEL, id), JSONObject().put("op", TodosLogic.DEL).put("id", id)) }
    }

    /** Edits priority, repeat, project, due, remind time or text ([fields] as in `PATCH /todos/{id}`; null clears). */
    fun editTodo(id: Int, fields: JSONObject) {
        val api = api() ?: return
        _todos.update { st -> st.copy(items = st.items.map { if (it.id == id) TodosLogic.applyFields(it, fields) else it }) }
        if (TodosLogic.isLocal(id)) {
            // not sent yet: the change goes into its queued add
            val q = offline?.queued(QueuedOp.TODO)?.firstOrNull { runCatching { JSONObject(it.text).optInt("tid") == id }.getOrDefault(false) } ?: return
            queue(q.id, TodosLogic.mergeFields(JSONObject(q.text), TodosLogic.editBody(fields)))
            return
        }
        val body = JSONObject().put("op", TodosLogic.EDIT).put("id", id)
        scope.launch {
            val prev = offline?.queued(QueuedOp.TODO)?.firstOrNull { it.id == TodosLogic.opId(TodosLogic.EDIT, id) }?.let { runCatching { JSONObject(it.text) }.getOrNull() }
            changeOrQueue(api, TodosLogic.opId(TodosLogic.EDIT, id), TodosLogic.mergeFields(prev, TodosLogic.editBody(fields)).also { m -> body.keys().forEach { m.put(it, body.get(it)) } })
        }
    }

    private fun queue(id: String, op: JSONObject) {
        offline?.submit(QueuedOp.TODO, id, op.toString())
        _todos.update { it.copy(items = shown(cache?.getJson(TODOS_KEY)?.let(TodosLogic::parse) ?: it.items.filter { t -> !TodosLogic.isLocal(t.id) })) }
    }

    /** A todo made offline and ticked or deleted before it went out: its queued add is simply dropped. */
    private fun dropLocal(id: Int) {
        offline?.queued(QueuedOp.TODO)?.filter { runCatching { JSONObject(it.text).optInt("tid") == id }.getOrDefault(false) }?.forEach { offline?.drop(it.id) }
    }

    private suspend fun changeOrQueue(a: Api, id: String, op: JSONObject) {
        try {
            val o = apply(a, op)
            if (o != null) { remember(o); setItems(TodosLogic.parse(o), stale = false) }
        } catch (e: Exception) {
            if (offline != null && OfflineLogic.isOffline(e)) queue(id, op)
            else { _todos.update { it.copy(error = msg(e)) }; refreshTodos() } // back to what the server has
        }
    }

    private suspend fun sendAdd(a: Api, op: JSONObject): JSONObject? {
        val text = op.optString("text")
        val project = if (op.has("project")) op.optString("project") else null
        val cid = op.optString("client_id").ifEmpty { null }
        fun JSONObject.withId() = apply { cid?.let { put("client_id", it) } }
        return if (op.optString("op") == TodosLogic.QUICK) {
            if (project == null || TodosLogic.hashable(project)) {
                a.json("POST", "/todos/quick", JSONObject().put("text", TodosLogic.quickText(text, project)).withId())
            } else a.json("POST", "/todos", TodosLogic.addBody(text, null, project).withId())
        } else {
            a.json("POST", "/todos", TodosLogic.addBody(text, op.optString("due").ifEmpty { null }, project, op.optString("priority", "none"), op.optString("repeat", "none"), op.optString("remind_at").ifEmpty { null }).withId())
        }
    }

    /** Sends one op now; the answer is the server's new list (null for an op that needs no refresh). */
    private suspend fun apply(a: Api, op: JSONObject): JSONObject? {
        val id = op.optInt("id")
        return try {
            when (op.optString("op")) {
                TodosLogic.ADD, TodosLogic.QUICK -> sendAdd(a, op)
                TodosLogic.DONE -> a.json("PATCH", "/todos/$id", JSONObject().put("done", true))
                TodosLogic.EDIT -> a.json("PATCH", "/todos/$id", TodosLogic.editBody(op))
                TodosLogic.DEL -> a.json("DELETE", "/todos/$id")
                else -> null
            }
        } catch (e: ApiException) {
            if (e.code != 404 || op.optString("op") !in listOf(TodosLogic.DONE, TodosLogic.EDIT, TodosLogic.DEL)) throw e // todo already gone
            null
        }
    }

    private suspend fun send(a: Api, op: QueuedOp) {
        val o = JSONObject(op.text)
        val r = apply(a, o)
        if (r != null) { remember(r); _todos.update { it.copy(items = TodosLogic.parse(r).let(::shown), error = null, stale = false) } }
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
