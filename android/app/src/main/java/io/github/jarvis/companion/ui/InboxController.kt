package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.InboxAction
import io.github.jarvis.companion.data.InboxChoice
import io.github.jarvis.companion.data.InboxItem
import io.github.jarvis.companion.data.InboxLogic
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
)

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
                _state.update { it.copy(items = all.items, snoozed = all.snoozed, loaded = true, loading = false) }
            } catch (e: Exception) {
                _state.update { it.copy(loading = false) }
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
            runCatching { a.inboxRead(item.id) }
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
