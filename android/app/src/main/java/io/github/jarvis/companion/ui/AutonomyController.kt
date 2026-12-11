package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.AutonomyLogic
import io.github.jarvis.companion.data.DidFeed
import io.github.jarvis.companion.data.LevelsData
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class AutonomyUi(
    val feed: DidFeed? = null,
    val levels: LevelsData? = null,
    val loading: Boolean = false,
    /** A request failed; shown calmly (no data yet) or as a toast (data still there). */
    val error: String? = null,
    /** Ids and kinds with a request in flight. */
    val busy: Set<String> = emptySet(),
)

/** "Jarvis did" (`/autonomy/...`, `features.autonomy`): feed with undo / approve / deny, the on-off switch and the Levels page. */
class AutonomyController(private val scope: CoroutineScope, private val api: () -> Api?) {
    private val _state = MutableStateFlow(AutonomyUi())
    val state: StateFlow<AutonomyUi> = _state

    private fun fail(e: Exception, key: String? = null) =
        _state.update { it.copy(loading = false, busy = if (key == null) it.busy else it.busy - key, error = (e as? ApiException)?.message ?: e.message ?: "$e") }

    fun refresh() {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val f = a.autonomyFeed()
                _state.update { it.copy(feed = f, loading = false, error = null) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun refreshLevels() {
        val a = api() ?: return
        scope.launch {
            try {
                val l = a.autonomyLevels()
                _state.update { it.copy(levels = l) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    /** `undo`, `approve` or `deny`. */
    fun act(action: String, id: String) {
        val a = api() ?: return
        _state.update { it.copy(busy = it.busy + id) }
        scope.launch {
            try {
                a.autonomyAct(action, id)
                _state.update { it.copy(busy = it.busy - id) }
            } catch (e: Exception) {
                fail(e, id)
            }
            refresh() // also after a 409: the row shows its real state
        }
    }

    /** The kill switch: paused = true stops autonomous actions (asks still come). */
    fun setPaused(paused: Boolean) {
        val a = api() ?: return
        _state.update { it.copy(busy = it.busy + SWITCH) }
        scope.launch {
            try {
                val l = a.autonomySet(AutonomyLogic.killBody(paused))
                _state.update { it.copy(levels = l, busy = it.busy - SWITCH) }
            } catch (e: Exception) {
                fail(e, SWITCH)
            }
            refresh()
        }
    }

    fun setLevel(kind: String, level: String) {
        val a = api() ?: return
        _state.update { it.copy(busy = it.busy + kind) }
        scope.launch {
            try {
                val l = a.autonomySet(AutonomyLogic.levelBody(kind, level))
                _state.update { it.copy(levels = l, busy = it.busy - kind) }
            } catch (e: Exception) {
                fail(e, kind)
            }
        }
    }

    fun errorShown() = _state.update { it.copy(error = null) }

    fun clear() {
        _state.value = AutonomyUi()
    }

    companion object {
        const val SWITCH = "\u0000switch"
    }
}
