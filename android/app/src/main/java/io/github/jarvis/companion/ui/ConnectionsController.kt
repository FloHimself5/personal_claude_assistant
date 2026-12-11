package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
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
    fun text(ctx: android.content.Context) = HueLogic.text(state, secondsLeft, error) { id, args -> ctx.getString(id, *args) }
}

data class ConnUi(
    val statuses: Map<String, ConnStatus> = emptyMap(),
    val loaded: Boolean = false,
    val message: String? = null,
    val busy: Boolean = false,
    val hue: HueUi? = null,
    /** Sheet to open on arrival (onboarding ends at the calendar picker). */
    val openSheet: String? = null,
    /** The home place was set in this session (onboarding moves on). */
    val homeSet: Boolean = false,
)

/** State of the Verbindungen screen: `GET /connections` plus the small actions that go with each card. */
class ConnectionsController(
    private val scope: CoroutineScope,
    private val text: (Int, Array<out Any>) -> String = { _, _ -> "" },
    private val api: () -> Api?,
) {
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

    /** Fetches the Lidl sign-in page; [open] gets `auth_url` and `state`. */
    suspend fun lidlStart(open: (String, String) -> Unit) {
        val a = api() ?: return
        runCatching { a.lidlAuth() }
            .onSuccess { (url, state) -> open(url, state) }
            .onFailure { e -> say(e.message) }
    }

    /** The WebView caught the redirect: send it to the server and show the outcome. */
    fun lidlFinish(state: String, url: String) {
        val a = api() ?: return
        scope.launch {
            _state.update { it.copy(busy = true) }
            runCatching { a.lidlCallback(state, url) }
                .onSuccess { r ->
                    val acct = r.optString("account")
                    say(if (r.optBoolean("connected")) text(R.string.cs_lidl_done, arrayOf(acct)) else text(R.string.cs_lidl_failed, emptyArray()))
                }
                .onFailure { e -> say(e.message ?: text(R.string.cs_lidl_failed, emptyArray())) }
            _state.update { it.copy(busy = false) }
            refresh()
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
                .onSuccess { say(text(R.string.cs_disconnected, emptyArray())); then() }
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
                    say(
                        text(R.string.cs_home_set, emptyArray()) +
                            (stop?.takeIf { it.isNotEmpty() }?.let { text(R.string.cs_home_set_stop, arrayOf(it)) } ?: ""),
                    )
                    _state.update { it.copy(homeSet = true) }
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

    fun saveMail(body: JSONObject, done: (Boolean, String) -> Unit) {
        val a = api() ?: return
        _state.update { it.copy(busy = true) }
        scope.launch {
            val res = runCatching { a.saveMail(body) }
            val msg = res.fold({ text(R.string.cs_mail_ok, emptyArray()) }, { e -> text(R.string.cs_mail_fail, arrayOf(e.message ?: "")) })
            _state.update { it.copy(busy = false) }
            done(res.isSuccess, msg)
            refresh()
        }
    }

    fun clear() {
        _state.value = ConnUi()
    }
}
