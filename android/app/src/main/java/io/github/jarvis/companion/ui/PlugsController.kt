package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.Plug
import io.github.jarvis.companion.data.PlugModel
import io.github.jarvis.companion.data.PlugsApi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** [plugs] is null while the section is hidden (feature off / not loaded); [confirm] names a critical plug awaiting "switch off anyway?". */
data class PlugsUi(
    val plugs: List<Plug>? = null,
    val confirm: String? = null,
    val error: String? = null,
    /** The last look at the plugs failed: [plugs] is an old state. */
    val stale: Boolean = false,
    /** Plugs whose device was just switched on and may not draw power yet ([PlugsController.start]). */
    val starting: Set<String> = emptySet(),
)

/** Plugs section of the Home tab: optimistic switching with rollback. 404 on the list hides the section. */
class PlugsController(
    private val scope: CoroutineScope,
    private val api: () -> PlugsApi?,
    private val onError: (Exception) -> Unit = {},
    private val restartMs: Long = 3_000,
    private val startMs: Long = 25_000,
) {
    private val _state = MutableStateFlow(PlugsUi())
    val state: StateFlow<PlugsUi> = _state

    // a look at the plugs that overlapped a switch may show the state before it
    private var switches = 0
    private var sending = 0
    private val restarting = mutableSetOf<String>()
    private val timers = mutableMapOf<String, Job>()

    fun refresh() {
        val a = api() ?: return
        scope.launch {
            val before = switches
            try {
                val list = a.plugs()
                val current = sending == 0 && before == switches
                _state.update { it.copy(plugs = if (current || it.plugs == null) list else it.plugs, error = null, stale = false) }
            } catch (e: ApiException) {
                if (e.code == 404) _state.update { PlugsUi() } else _state.update { it.copy(error = e.message, stale = true) }
            } catch (e: Exception) {
                _state.update { it.copy(error = e.message ?: "$e", stale = true) }
            }
        }
    }

    fun clear() {
        timers.values.forEach { it.cancel() }
        timers.clear()
        _state.update { PlugsUi() }
    }

    private suspend fun <T> sent(block: suspend () -> T): T {
        switches++
        sending++
        try { return block() } finally { sending-- }
    }

    /** Asks before the critical plug [name] goes off. */
    fun ask(name: String) = _state.update { it.copy(confirm = name) }

    /**
     * Switches on a device that draws power only some seconds later (a TV); until then it counts as starting. [restart]: its
     * plug is on while the device is in standby, so the plug is cut for a moment. Never for a critical plug.
     */
    fun start(name: String, restart: Boolean) {
        val a = api() ?: return
        val old = _state.value.plugs?.firstOrNull { it.name == name } ?: return
        if (name in restarting || (restart && old.critical)) return
        restarting += name
        timers.remove(name)?.cancel()
        _state.update { it.copy(starting = it.starting + name, error = null) }
        scope.launch {
            try {
                // leaving the app in between must not leave the plug off
                val p = withContext(NonCancellable) {
                    sent {
                        if (restart) {
                            a.setPlug(name, false)
                            delay(restartMs)
                        }
                        try { a.setPlug(name, true) } catch (e: Exception) { if (!restart) throw e; delay(restartMs); a.setPlug(name, true) }
                    }
                }
                _state.update { s -> s.copy(plugs = s.plugs?.let { PlugModel.replace(it, p) }) }
                timers[name] = scope.launch { delay(startMs); _state.update { it.copy(starting = it.starting - name) } }
            } catch (e: Exception) {
                _state.update { it.copy(starting = it.starting - name) }
                fail(e)
                refresh()
            } finally {
                restarting -= name
            }
        }
    }

    fun set(name: String, on: Boolean, confirm: Boolean = false) {
        val a = api() ?: return
        val before = _state.value.plugs ?: return
        if (name in restarting) return
        timers.remove(name)?.cancel()
        _state.update { it.copy(plugs = PlugModel.set(before, name, on), confirm = null, error = null, starting = it.starting - name) }
        scope.launch {
            try {
                val p = sent { a.setPlug(name, on, confirm) }
                _state.update { s -> s.copy(plugs = s.plugs?.let { PlugModel.replace(it, p) }) }
            } catch (e: ApiException) {
                rollback(name, before)
                if (e.code == 409) _state.update { it.copy(confirm = name) } else fail(e)
            } catch (e: Exception) {
                rollback(name, before)
                fail(e)
            }
        }
    }

    fun confirmOff() {
        val name = _state.value.confirm ?: return
        _state.update { it.copy(confirm = null) }
        set(name, false, confirm = true)
    }

    fun dismissConfirm() = _state.update { it.copy(confirm = null) }

    /** Non-critical plugs off ("Lights off" / "Leaving home"); no-op when the section is hidden. */
    suspend fun allOff() {
        val a = api() ?: return
        val before = _state.value.plugs ?: return
        if (!PlugModel.anyOn(before)) return
        _state.update { it.copy(plugs = PlugModel.allOff(before), starting = emptySet()) }
        try {
            val now = sent { a.plugsAllOff() }
            _state.update { it.copy(plugs = now, error = null) }
        } catch (e: Exception) {
            _state.update { it.copy(plugs = before) }
            fail(e)
        }
    }

    private fun rollback(name: String, before: List<Plug>) {
        val old = before.firstOrNull { it.name == name } ?: return
        _state.update { s -> s.copy(plugs = s.plugs?.let { PlugModel.replace(it, old) }) }
    }

    private fun fail(e: Exception) {
        _state.update { it.copy(error = e.message ?: "$e") }
        onError(e)
    }
}
