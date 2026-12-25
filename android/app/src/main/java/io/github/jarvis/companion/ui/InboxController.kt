package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.AnswerProblem
import io.github.jarvis.companion.data.InboxAction
import io.github.jarvis.companion.data.InboxChoice
import io.github.jarvis.companion.data.InboxItem
import io.github.jarvis.companion.data.InboxLogic
import io.github.jarvis.companion.data.OfflineLogic
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class InboxUi(
    val items: List<InboxItem> = emptyList(),
    val snoozed: List<InboxItem> = emptyList(),
    val loaded: Boolean = false,
    val loading: Boolean = false,
    /** Open items as the server counts them (the tab badge). */
    val count: Int = 0,
    /** An item a link points at: the list scrolls to it and marks it. */
    val focusId: String? = null,
    /** The host shows "Jarvis did" instead of "Needs you". */
    val showDid: Boolean = false,
    /** Ids with an answer in flight. */
    val answering: Set<String> = emptySet(),
    /** What "Clear info" would dismiss; null when the server has no such action (it is hidden then). */
    val infoCount: Int? = null,
    /** No connection: the items are those of [asOf] (0 = none since the app started; they can carry mail, so none are kept on the phone). */
    val offline: Boolean = false,
    val asOf: Long = 0,
    /** The server answered, but not with an inbox. */
    val error: String? = null,
)

/** The state right after "Clear info" dismissed [ids]: they leave the list, the badge and the info count at once. */
fun afterClear(ui: InboxUi, ids: List<String>): InboxUi {
    val items = InboxLogic.withoutIds(ui.items, ids)
    val gone = ui.items.size - items.size
    return ui.copy(items = items, count = maxOf(0, ui.count - gone), infoCount = ui.infoCount?.let { maxOf(0, it - gone) })
}

/** A snooze or dismiss that can be undone from the snackbar ([snoozedFor] is the snooze time, null for a dismiss). */
data class InboxUndo(val item: InboxItem, val snoozedFor: String?)

/** Action inbox (`/inbox`, `features.inbox`): what waits for a decision; a button does exactly what the chat card's button does. */
class InboxController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val enabled: () -> Boolean,
    private val onError: (Exception) -> Unit,
) {
    private val _state = MutableStateFlow(InboxUi())
    val state: StateFlow<InboxUi> = _state
    private var pending = false
    private val clientIds = HashMap<String, String>()
    private val _problems = MutableSharedFlow<AnswerProblem>(extraBufferCapacity = 4)

    /** Emits when an answer did not go through (offline, already answered, expired ...) so the screen can say so. */
    val problems: SharedFlow<AnswerProblem> = _problems

    /** A link points at [id] (blank = just the inbox): show "Needs you" and mark the item. */
    fun focus(id: String) = _state.update { it.copy(focusId = id.ifBlank { null }, showDid = false) }

    fun focused() = _state.update { it.copy(focusId = null) }

    fun showDid(on: Boolean) = _state.update { it.copy(showDid = on) }

    /**
     * Answers [item] inline (`approve`, `deny`, `option` or `text`). The item leaves the list at once; a retry of the same answer
     * reuses its client id (the server dedupes), a failure that keeps the item says so and puts it back on the next refresh.
     */
    fun answer(item: InboxItem, kind: String, optionId: String? = null, text: String? = null) {
        val a = api() ?: return
        if (item.id in _state.value.answering) return
        val key = "${item.id}|$kind|$optionId|$text"
        val cid = clientIds.getOrPut(key) { java.util.UUID.randomUUID().toString() }
        _state.update { it.copy(answering = it.answering + item.id) }
        scope.launch {
            try {
                a.inboxAnswer(item.id, InboxLogic.answerBody(kind, cid, optionId, text))
                clientIds.remove(key)
                _state.update { it.copy(items = InboxLogic.without(it.items, item), count = maxOf(0, it.count - 1)) }
            } catch (e: Exception) {
                val p = InboxLogic.problem(e)
                _problems.tryEmit(p)
                if (!InboxLogic.keepsItem(p)) _state.update { it.copy(items = InboxLogic.without(it.items, item)) }
            }
            _state.update { it.copy(answering = it.answering - item.id) }
            refresh()
        }
    }
    private val _undo = MutableSharedFlow<InboxUndo>(extraBufferCapacity = 4)

    /** Emits after each snooze or dismiss so the screen can offer Undo. */
    val undo: SharedFlow<InboxUndo> = _undo

    fun refresh() {
        val a = api() ?: return
        if (!enabled()) return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val all = a.inboxAll()
                _state.update { it.copy(items = all.items, snoozed = all.snoozed, count = all.count, infoCount = all.infoCount, loaded = true, loading = false, offline = false, error = null, asOf = System.currentTimeMillis()) }
            } catch (e: Exception) {
                val offline = OfflineLogic.isOffline(e)
                _state.update { it.copy(loading = false, offline = offline, error = if (offline) null else e.message ?: "$e") }
            }
        }
    }

    /** A chat message changed: look again shortly (several events in a row cause one refresh). */
    fun refreshSoon() {
        if (pending || !enabled()) return
        pending = true
        scope.launch {
            delay(800)
            pending = false
            refresh()
        }
    }

    fun act(item: InboxItem, action: InboxAction) {
        val a = api() ?: return
        _state.update { it.copy(items = InboxLogic.without(it.items, item)) }
        scope.launch {
            try {
                a.action(action.messageId, action.actionId)
            } catch (e: Exception) {
                onError(e)
            }
            delay(600)
            refresh()
        }
    }

    /** Marks a digest read. */
    fun read(item: InboxItem) {
        val a = api() ?: return
        _state.update { it.copy(items = InboxLogic.without(it.items, item)) }
        scope.launch {
            try {
                a.inboxRead(item.id)
            } catch (e: Exception) {
                onError(e) // it comes back with the refresh
            }
            refresh()
        }
    }

    /** Applies a swipe or menu [choice] (a date pick is resolved by the screen into a Snooze first). */
    fun choose(item: InboxItem, choice: InboxChoice) {
        when (choice) {
            is InboxChoice.Snooze -> snooze(item, choice.whenValue)
            InboxChoice.Dismiss -> dismiss(item)
            InboxChoice.PickDate -> Unit
        }
    }

    fun snooze(item: InboxItem, whenValue: String) = hide(item, whenValue) { it.inboxSnooze(item.id, whenValue) }

    fun dismiss(item: InboxItem) = hide(item, null) { it.inboxDismiss(item.id) }

    private fun hide(item: InboxItem, snoozedFor: String?, call: suspend (Api) -> Unit) {
        val a = api() ?: return
        _state.update { it.copy(items = InboxLogic.without(it.items, item)) }
        _undo.tryEmit(InboxUndo(item, snoozedFor))
        scope.launch {
            try {
                call(a)
            } catch (e: Exception) {
                onError(e)
            }
            refresh()
        }
    }

    private val _cleared = MutableSharedFlow<List<String>>(extraBufferCapacity = 4)

    /** Emits the ids "Clear info" dismissed, so the screen can offer Undo. */
    val cleared: SharedFlow<List<String>> = _cleared

    /** Dismisses all information in one tap (never an ask); the snackbar's Undo calls [restoreAll]. */
    fun clearInfo() {
        val a = api() ?: return
        if (!InboxLogic.canClearInfo(_state.value.infoCount)) return
        scope.launch {
            try {
                val ids = a.inboxClearInfo()
                _state.update { afterClear(it, ids) }
                if (ids.isNotEmpty()) _cleared.tryEmit(ids)
            } catch (e: Exception) {
                onError(e)
            }
            refresh()
        }
    }

    /** Undo of "Clear info": the dismissed items come back. */
    fun restoreAll(ids: List<String>) {
        val a = api() ?: return
        if (ids.isEmpty()) return
        scope.launch {
            try {
                a.inboxRestoreAll(ids)
            } catch (e: Exception) {
                onError(e)
            }
            refresh()
        }
    }

    /** Brings a snoozed or dismissed item back (the Undo button, or a tap in the Snoozed section). */
    fun restore(item: InboxItem) {
        val a = api() ?: return
        _state.update { it.copy(snoozed = InboxLogic.withoutSnoozed(it.snoozed, item.id)) }
        scope.launch {
            try {
                a.inboxRestore(item.id)
            } catch (e: Exception) {
                onError(e)
            }
            refresh()
        }
    }
}
