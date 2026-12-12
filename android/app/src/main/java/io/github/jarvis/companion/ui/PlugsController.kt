package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.Plug
import io.github.jarvis.companion.data.PlugModel
import io.github.jarvis.companion.data.PlugsApi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** [plugs] is null while the section is hidden (feature off / not loaded); [confirm] names a critical plug awaiting "switch off anyway?". */
data class PlugsUi(
    val plugs: List<Plug>? = null,
    val confirm: String? = null,
    val error: String? = null,
)

/** Plugs section of the Home tab: optimistic switching with rollback. 404 on the list hides the section. */
class PlugsController(
    private val scope: CoroutineScope,
    private val api: () -> PlugsApi?,
    private val onError: (Exception) -> Unit = {},
) {
    private val _state = MutableStateFlow(PlugsUi())
    val state: StateFlow<PlugsUi> = _state

    fun refresh() {
        val a = api() ?: return
        scope.launch {
            try {
                val list = a.plugs()
                _state.update { it.copy(plugs = list, error = null) }
            } catch (e: ApiException) {
                if (e.code == 404) _state.update { PlugsUi() } else _state.update { it.copy(error = e.message) }
            } catch (e: Exception) {
                _state.update { it.copy(error = e.message ?: "$e") }
            }
        }
    }

    fun clear() = _state.update { PlugsUi() }

    fun set(name: String, on: Boolean, confirm: Boolean = false) {
        val a = api() ?: return
        val before = _state.value.plugs ?: return
        _state.update { it.copy(plugs = PlugModel.set(before, name, on), confirm = null, error = null) }
        scope.launch {
            try {
                val p = a.setPlug(name, on, confirm)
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
        _state.update { it.copy(plugs = PlugModel.allOff(before)) }
        try {
            val now = a.plugsAllOff()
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
