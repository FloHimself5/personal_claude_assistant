package io.github.jarvis.companion.ui

import io.github.jarvis.companion.connections.ConnLogic
import io.github.jarvis.companion.connections.ConnStatus
import io.github.jarvis.companion.connections.HueLogic
import io.github.jarvis.companion.data.Api
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject

data class HueUi(val state: String = "idle", val secondsLeft: Int = 0, val error: String? = null) {
    val text get() = HueLogic.text(state, secondsLeft, error)
}

data class ConnUi(
    val statuses: Map<String, ConnStatus> = emptyMap(),
    val loaded: Boolean = false,
    val message: String? = null,
    val busy: Boolean = false,
    val hue: HueUi? = null,
    /** Sheet to open on arrival (onboarding ends at the calendar picker). */
    val openSheet: String? = null,
)

/** State of the Verbindungen screen: `GET /connections` plus the small actions that go with each card. */
class ConnectionsController(private val scope: CoroutineScope, private val api: () -> Api?) {
    private val _state = MutableStateFlow(ConnUi())
    val state: StateFlow<ConnUi> = _state

    fun refresh() {
        val a = api() ?: return
        scope.launch {
            runCatching { ConnLogic.parse(a.connections()) }
                .onSuccess { s -> _state.update { it.copy(statuses = s, loaded = true) } }
                .onFailure { e -> _state.update { it.copy(message = e.message, loaded = true) } }
        }
    }

    fun openSheet(key: String?) = _state.update { it.copy(openSheet = key) }

    fun say(text: String?) = _state.update { it.copy(message = text) }

    /** Saves a service's settings and refreshes the statuses. */
    fun save(name: String, settings: JSONObject) {
        val a = api() ?: return
        scope.launch {
            runCatching { a.saveConnection(name, settings) }.onFailure { e -> say(e.message) }
            refresh()
        }
    }

    /** DELETE removes what the server stored; [then] runs afterwards (open the Android settings). */
    fun disconnect(name: String, then: () -> Unit) {
        val a = api() ?: return
        scope.launch {
            runCatching { a.deleteConnection(name) }
                .onSuccess { say("Getrennt, gespeicherte Daten gelöscht"); then() }
                .onFailure { e -> say(e.message) }
            refresh()
        }
    }

    fun setHome(lat: Double, lon: Double, label: String) {
        val a = api() ?: return
        _state.update { it.copy(busy = true) }
        scope.launch {
            runCatching { a.setHomeLocation(lat, lon, label) }
                .onSuccess { o ->
                    val stop = o.optJSONObject("transit_stop")?.optString("name")
                    say("Zuhause gesetzt" + (stop?.takeIf { it.isNotEmpty() }?.let { " (Haltestelle: $it)" } ?: ""))
                }
                .onFailure { e -> say(e.message) }
            _state.update { it.copy(busy = false) }
            refresh()
        }
    }

    fun pairHue() {
        val a = api() ?: return
        scope.launch {
            _state.update { it.copy(hue = HueUi("searching")) }
            runCatching { a.huePair() }.onFailure { e -> return@launch _state.update { it.copy(hue = HueUi("failed", 0, e.message)) } }
            repeat(40) {
                delay(1_000)
                val o = runCatching { a.huePairStatus() }.getOrNull() ?: return@repeat
                val ui = HueUi(o.optString("state", "idle"), o.optInt("seconds_left"), o.optString("error").takeIf { it.isNotEmpty() })
                _state.update { it.copy(hue = ui) }
                if (HueLogic.finished(ui.state)) {
                    refresh()
                    return@launch
                }
            }
        }
    }

    fun saveMail(body: JSONObject, done: (String) -> Unit) {
        val a = api() ?: return
        _state.update { it.copy(busy = true) }
        scope.launch {
            val msg = runCatching { a.saveMail(body) }
                .map { "Anmeldung getestet und gespeichert" }
                .getOrElse { e -> "Test fehlgeschlagen: ${e.message}" }
            _state.update { it.copy(busy = false) }
            done(msg)
            refresh()
        }
    }

    fun clear() {
        _state.value = ConnUi()
    }
}
