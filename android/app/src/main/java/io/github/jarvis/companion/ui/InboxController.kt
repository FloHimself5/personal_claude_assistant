package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.InboxAction
import io.github.jarvis.companion.data.InboxItem
import io.github.jarvis.companion.data.InboxLogic
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class InboxUi(val items: List<InboxItem> = emptyList(), val loaded: Boolean = false, val loading: Boolean = false)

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

    fun refresh() {
        val a = api() ?: return
        if (!enabled()) return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val items = a.inbox()
                _state.update { it.copy(items = items, loaded = true, loading = false) }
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
                onError(if (e is ApiException && e.code == 410) Exception("This button has expired") else e)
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
}
