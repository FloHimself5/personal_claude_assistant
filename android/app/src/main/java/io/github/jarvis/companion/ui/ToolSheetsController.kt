package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.MessagesLogic
import io.github.jarvis.companion.data.MessagesView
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

data class TodosUi(val items: List<TodoRow> = emptyList(), val loaded: Boolean = false, val loading: Boolean = false, val error: String? = null)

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
class ToolSheetsController(private val scope: CoroutineScope, private val api: () -> Api?) {
    private val _todos = MutableStateFlow(TodosUi())
    val todos: StateFlow<TodosUi> = _todos
    private val _commute = MutableStateFlow(CommuteUi())
    val commute: StateFlow<CommuteUi> = _commute
    private val _messages = MutableStateFlow(MessagesUi())
    val messages: StateFlow<MessagesUi> = _messages

    private fun msg(e: Exception) = e.message ?: "$e"

    // ---- Todos ----

    fun refreshTodos() {
        val a = api() ?: return
        _todos.update { it.copy(loading = true) }
        scope.launch {
            try {
                val o = a.json("GET", "/todos")
                _todos.update { it.copy(items = TodosLogic.parse(o), loaded = true, loading = false, error = null) }
            } catch (e: Exception) {
                _todos.update { it.copy(loading = false, error = msg(e)) }
            }
        }
    }

    fun addTodo(text: String, due: String?) {
        val a = api() ?: return
        if (!TodosLogic.canAdd(text)) return
        scope.launch { changeTodos { a.json("POST", "/todos", TodosLogic.addBody(text, due)) } }
    }

    /** Ticks a todo off: it leaves the list at once. */
    fun tick(id: Int) {
        val a = api() ?: return
        _todos.update { it.copy(items = TodosLogic.without(it.items, id)) }
        scope.launch { changeTodos { a.json("PATCH", "/todos/$id", JSONObject().put("done", true)) } }
    }

    fun deleteTodo(id: Int) {
        val a = api() ?: return
        _todos.update { it.copy(items = TodosLogic.without(it.items, id)) }
        scope.launch { changeTodos { a.json("DELETE", "/todos/$id") } }
    }

    private suspend fun changeTodos(call: suspend () -> JSONObject) {
        try {
            val o = call()
            _todos.update { it.copy(items = TodosLogic.parse(o), loaded = true, error = null) }
        } catch (e: Exception) {
            _todos.update { it.copy(error = msg(e)) }
            refreshTodos() // back to what the server has
        }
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
