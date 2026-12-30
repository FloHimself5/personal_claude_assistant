package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.GlideLogic
import io.github.jarvis.companion.data.GlideTarget
import io.github.jarvis.companion.data.HomeGlide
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
    /** The last look at the lights failed: [home] is an old state. */
    val stale: Boolean = false,
)

/** Smart-home tab state: loads `/home`, sends actions with an optimistic local update. */
class HomeController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val onError: (Exception) -> Unit,
) {
    private val _state = MutableStateFlow(HomeUi())
    val state: StateFlow<HomeUi> = _state

    // a look at the lights that overlapped a switch may show the state before it
    private var switches = 0
    private var sending = 0

    /** [quiet]: the regular look while the page is open, without the spinner. */
    fun refresh(force: Boolean = true, quiet: Boolean = false) {
        val a = api() ?: return
        if (!quiet) _state.update { it.copy(loading = true) }
        scope.launch {
            val before = switches
            try {
                val home = a.home(refresh = force)
                val current = sending == 0 && before == switches
                _state.update { it.copy(home = if (current || it.home == null) home else it.home, loading = if (quiet) it.loading else false, error = null, stale = false) }
            } catch (e: Exception) {
                _state.update { it.copy(loading = if (quiet) it.loading else false, error = e.message ?: "$e", stale = true) }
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

    /** Colour glide: start or change it with [choice], end it with null. */
    fun glide(targets: List<GlideTarget>, choice: HomeGlide?) = send(GlideLogic.body(targets, choice))

    fun scene(id: String) = send(JSONObject().put("action", "scene").put("id", id))

    private fun local(f: (HomeState) -> HomeState) = _state.update { s -> s.copy(home = s.home?.let(f)) }

    private fun send(body: JSONObject) {
        val a = api() ?: return
        switches++
        sending++
        scope.launch {
            try {
                val (_, home) = try { a.homeAction(body) } finally { sending-- }
                // of several switches at once ("Room off") only the last answer knows them all
                _state.update { it.copy(home = if (sending == 0) home else it.home, error = null, stale = false) }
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
