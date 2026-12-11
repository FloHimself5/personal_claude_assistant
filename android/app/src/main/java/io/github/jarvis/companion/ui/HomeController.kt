package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.HomeLogic
import io.github.jarvis.companion.data.HomeModel
import io.github.jarvis.companion.data.HomeState
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject

data class HomeUi(
    val home: HomeState? = null,
    val loading: Boolean = false,
    val error: String? = null,
)

/** Smart-home tab state: loads `/home`, sends actions with an optimistic local update. */
class HomeController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val onError: (Exception) -> Unit,
) {
    private val _state = MutableStateFlow(HomeUi())
    val state: StateFlow<HomeUi> = _state

    fun refresh(force: Boolean = true) {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val home = a.home(refresh = force)
                _state.update { it.copy(home = home, loading = false, error = null) }
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, error = e.message ?: "$e") }
            }
        }
    }

    fun clear() = _state.update { HomeUi() }

    fun setLight(id: String, on: Boolean? = null, brightness: Int? = null, color: String? = null) {
        local { HomeModel.setLight(it, id, on, brightness) }
        send(lightBody("light", id, on, brightness, color))
    }

    fun setGroup(groupedLight: String, on: Boolean? = null, brightness: Int? = null, color: String? = null) {
        local { HomeModel.setGroup(it, groupedLight, on, brightness) }
        send(lightBody("grouped_light", groupedLight, on, brightness, color))
    }

    /** Every light off ("Lights off", "Leaving home"). Returns the state before, for Undo; null when the bridge was unreachable. */
    suspend fun allOff(): HomeState? {
        val a = api() ?: return null
        return try {
            val before = a.home(refresh = true)
            var now = before
            if (before.anyOn) for (b in HomeLogic.offBodies(before)) now = a.homeAction(b).second
            _state.update { it.copy(home = now, error = null) }
            before
        } catch (e: Exception) {
            onError(e)
            null
        }
    }

    /** Undo of [allOff]: the lights that were on come back with their brightness. */
    suspend fun restore(before: HomeState) {
        val a = api() ?: return
        try {
            var now: HomeState? = null
            for (b in HomeLogic.restoreBodies(before)) now = a.homeAction(b).second
            now?.let { n -> _state.update { it.copy(home = n, error = null) } }
        } catch (e: Exception) {
            onError(e)
            refresh(force = true)
        }
    }

    fun scene(id: String) = send(JSONObject().put("action", "scene").put("id", id))

    private fun local(f: (HomeState) -> HomeState) = _state.update { s -> s.copy(home = s.home?.let(f)) }

    private fun send(body: JSONObject) {
        val a = api() ?: return
        scope.launch {
            try {
                val (_, home) = a.homeAction(body)
                _state.update { it.copy(home = home, error = null) }
            } catch (e: Exception) {
                onError(e)
                refresh(force = true) // undo the optimistic change
            }
        }
    }

    companion object {
        fun lightBody(type: String, id: String, on: Boolean?, brightness: Int?, color: String?): JSONObject =
            JSONObject().put("action", "light").put("type", type).put("id", id).apply {
                on?.let { put("on", it) }
                brightness?.let { put("brightness", it) }
                color?.let { put("color", it) }
            }
    }
}
