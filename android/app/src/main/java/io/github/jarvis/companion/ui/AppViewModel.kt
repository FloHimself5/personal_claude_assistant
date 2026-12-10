package io.github.jarvis.companion.ui

import android.app.Application
import android.content.Intent
import android.os.Build
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import android.webkit.CookieManager
import io.github.jarvis.companion.data.DashboardLinks
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.PairLink
import io.github.jarvis.companion.data.Status
import io.github.jarvis.companion.data.TokenStore
import io.github.jarvis.companion.data.parseMessage
import io.github.jarvis.companion.location.LocationController
import io.github.jarvis.companion.location.LocationSettings
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.health.HealthAccess
import io.github.jarvis.companion.health.HealthSync
import io.github.jarvis.companion.health.HealthWork
import io.github.jarvis.companion.notify.ConnectionController
import io.github.jarvis.companion.notify.EventService
import io.github.jarvis.companion.notify.EventStream
import io.github.jarvis.companion.notify.NotifySettings
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import okhttp3.Response
import okhttp3.sse.EventSource
import okhttp3.sse.EventSourceListener
import org.json.JSONObject
import java.util.UUID

data class UiState(
    val paired: Boolean = false,
    val serverUrl: String? = null,
    val messages: List<Message> = emptyList(),
    val hasMore: Boolean = true,
    val typing: Boolean = false,
    val connected: Boolean = false,
    val lastSync: Long? = null,
    val status: Status? = null,
    val statusError: String? = null,
    val error: String? = null,
    val busy: Boolean = false,
    /** A notification was tapped: show the chat at this message. */
    val openMessageId: String? = null,
)

class AppViewModel(app: Application) : AndroidViewModel(app) {
    private val store = TokenStore(app)
    private val _state = MutableStateFlow(UiState(paired = store.token != null, serverUrl = store.baseUrl))
    val state: StateFlow<UiState> = _state

    private var api: Api? = store.token?.let { Api(store.baseUrl!!, it) }
    @Volatile private var lastEventId: Long? = null
    @Volatile private var source: EventSource? = null
    private var reconnect: Job? = null
    private var backoffMs = 1_000L
    private var active = false

    // ---- pairing ----

    fun pair(link: PairLink) = pair(link.url, link.code)

    fun pair(url: String, code: String) {
        val base = url.trim().trimEnd('/')
        if (!base.startsWith("http")) return setError("Server URL must start with https://")
        _state.update { it.copy(busy = true, error = null) }
        viewModelScope.launch {
            try {
                val device = Build.MODEL ?: "Android"
                val token = Api(base, null).pair(code.trim(), device)
                store.save(base, token, device)
                api = Api(base, token)
                lastEventId = null
                _state.value = UiState(paired = true, serverUrl = base)
                if (active) start()
            } catch (e: Exception) {
                setError(if (e is ApiException && e.code == 401) "Code wrong, used or expired" else e.message ?: "$e")
            } finally {
                _state.update { it.copy(busy = false) }
            }
        }
    }

    fun unpair() {
        val ctx = getApplication<Application>()
        LocationController.stop(ctx)
        LocationSettings.get(ctx).reset()
        ctx.stopService(Intent(ctx, EventService::class.java))
        EventStream.releaseAll()
        NotifySettings.get(ctx).reset()
        HealthWork.cancelAll(ctx)
        HealthSync.reset(ctx)
        stopEvents()
        store.clear()
        CookieManager.getInstance().removeAllCookies(null)
        api = null
        lastEventId = null
        _state.value = UiState()
    }

    // ---- lifecycle (called from the activity's onStart/onStop) ----

    fun resume() {
        active = true
        if (api != null) {
            val ctx = getApplication<Application>()
            LocationController.apply(ctx) // also starts/stops the background event connection
            if (HealthAccess.client(ctx) != null) {
                HealthWork.schedule(ctx)
                HealthWork.syncNow(ctx)
            }
        }
        start()
    }

    // ---- notifications / health ----

    fun openMessage(id: String) = _state.update { it.copy(openMessageId = id) }

    fun messageOpened() = _state.update { it.copy(openMessageId = null) }

    fun setBackgroundConnection(on: Boolean) {
        val ctx = getApplication<Application>()
        NotifySettings.get(ctx).setEnabled(on)
        ConnectionController.apply(ctx)
    }

    /** Sync now (and start the periodic sync + backfill after permissions were granted). */
    fun healthSyncNow() {
        val ctx = getApplication<Application>()
        HealthWork.schedule(ctx)
        viewModelScope.launch {
            when (val r = HealthSync.sync(ctx)) {
                is HealthSync.Outcome.Failed -> setError("Health sync: ${r.message}")
                HealthSync.Outcome.Ok -> if (!HealthSync.backfillDone(ctx)) HealthWork.backfill(ctx)
            }
        }
    }

    fun pause() {
        active = false
        stopEvents()
    }

    private fun start() {
        if (api == null) return
        refreshStatus()
        if (lastEventId == null) loadLatest() else connectEvents()
    }

    private fun loadLatest() = viewModelScope.launch {
        val a = api ?: return@launch
        try {
            val (msgs, last) = a.messages()
            lastEventId = last
            _state.update { s ->
                val local = s.messages.filter { it.pending }
                s.copy(messages = (msgs + local).sortedBy { it.order }, hasMore = msgs.size >= 50, error = null)
            }
            synced()
            connectEvents()
        } catch (e: Exception) {
            handleError(e)
            scheduleReconnect()
        }
    }

    fun loadOlder() = viewModelScope.launch {
        val a = api ?: return@launch
        val oldest = _state.value.messages.firstOrNull { !it.pending }?.id ?: return@launch
        try {
            val (msgs, _) = a.messages(before = oldest)
            _state.update { s -> s.copy(messages = merge(s.messages, msgs), hasMore = msgs.size >= 50) }
        } catch (e: Exception) {
            handleError(e)
        }
    }

    fun refreshStatus() = viewModelScope.launch {
        val a = api ?: return@launch
        try {
            val st = a.status()
            _state.update { it.copy(status = st, statusError = null) }
            synced()
        } catch (e: Exception) {
            _state.update { it.copy(status = null, statusError = e.message ?: "$e") }
            if (e is ApiException && e.code == 401) handleError(e)
        }
    }

    // ---- chat ----

    fun send(text: String) {
        val body = text.trim()
        if (body.isEmpty()) return
        val a = api ?: return setError("Not paired")
        val clientId = UUID.randomUUID().toString()
        val local = Message("local:$clientId", "user", body, System.currentTimeMillis() / 1000.0, clientId, pending = true)
        _state.update { it.copy(messages = it.messages + local) }
        viewModelScope.launch {
            try {
                val stored = a.chat(body, clientId)
                upsert(stored)
            } catch (e: Exception) {
                _state.update { s -> s.copy(messages = s.messages.filterNot { it.id == local.id }) }
                handleError(e)
            }
        }
    }

    fun tapAction(message: Message, actionId: String) {
        if (actionId.startsWith("say:")) return send(actionId.removePrefix("say:"))
        val a = api ?: return
        viewModelScope.launch {
            try {
                a.action(message.id, actionId)
            } catch (e: Exception) {
                handleError(if (e is ApiException && e.code == 410) Exception("This button has expired") else e)
            }
        }
    }

    // ---- location ----

    /** Pauses/resumes locally (service) and on the server; the local switch applies even when offline. */
    fun setLocationPaused(paused: Boolean) {
        val ctx = getApplication<Application>()
        LocationSettings.get(ctx).setPaused(paused)
        LocationController.apply(ctx)
        val a = api ?: return
        viewModelScope.launch {
            try {
                if (paused) a.pauseLocation() else a.resumeLocation()
            } catch (e: Exception) {
                setError("Server not updated: " + (e.message ?: "$e"))
            }
        }
    }

    fun saveHome(lat: Double, lon: Double) {
        val a = api ?: return setError("Not paired")
        val ctx = getApplication<Application>()
        viewModelScope.launch {
            try {
                setError(a.saveZone("home", lat, lon))
                Uploader.refreshZones(ctx)
            } catch (e: Exception) {
                handleError(e)
            }
        }
    }

    fun refreshZones() = viewModelScope.launch { Uploader.refreshZones(getApplication()) }

    /** Absolute one-time dashboard login URL that lands on `next`; throws on API errors. */
    suspend fun dashboardLoginUrl(next: String): String {
        val a = api ?: throw ApiException(401, "Not paired")
        val base = _state.value.serverUrl ?: throw ApiException(401, "Not paired")
        return DashboardLinks.loginUrl(base, a.dashboardSession(), next)
    }

    fun fileUrl(path: String): String = api?.resolve(path) ?: path

    fun dismissError() = _state.update { it.copy(error = null) }

    // ---- events ----

    private fun connectEvents() {
        val a = api ?: return
        if (!active || source != null) return
        reconnect?.cancel()
        source = a.events(lastEventId, listener)
    }

    private fun stopEvents() {
        reconnect?.cancel()
        source?.cancel()
        source = null
        _state.update { it.copy(connected = false, typing = false) }
    }

    private fun scheduleReconnect() {
        if (!active || api == null) return
        reconnect?.cancel()
        reconnect = viewModelScope.launch {
            delay(backoffMs)
            backoffMs = (backoffMs * 2).coerceAtMost(30_000)
            if (lastEventId == null) loadLatest() else connectEvents()
        }
    }

    private val listener = object : EventSourceListener() {
        override fun onOpen(eventSource: EventSource, response: Response) {
            backoffMs = 1_000
            _state.update { it.copy(connected = true, error = null) }
            synced()
        }

        override fun onEvent(eventSource: EventSource, id: String?, type: String?, data: String) {
            id?.toLongOrNull()?.let { lastEventId = it }
            synced()
            val json = runCatching { JSONObject(data) }.getOrNull() ?: return
            when (type) {
                "message.created", "message.edited" -> upsert(parseMessage(json))
                "message.deleted" -> _state.update { s -> s.copy(messages = s.messages.filterNot { it.id == json.optString("id") }) }
                "typing" -> _state.update { it.copy(typing = json.optBoolean("active")) }
                "reset" -> viewModelScope.launch {
                    eventSource.cancel()
                    source = null
                    lastEventId = null
                    loadLatest()
                }
            }
        }

        override fun onClosed(eventSource: EventSource) = dropped(eventSource, null)

        override fun onFailure(eventSource: EventSource, t: Throwable?, response: Response?) {
            val code = response?.code
            if (code == 401 || code == 403) {
                handleError(ApiException(code, "Device not authorized; pair again"))
                if (source === eventSource) source = null
                _state.update { it.copy(connected = false) }
                return
            }
            dropped(eventSource, t)
        }

        private fun dropped(eventSource: EventSource, t: Throwable?) {
            if (source !== eventSource) return
            source = null
            _state.update { it.copy(connected = false, typing = false) }
            viewModelScope.launch { scheduleReconnect() }
        }
    }

    // ---- helpers ----

    private fun upsert(m: Message) = _state.update { s -> s.copy(messages = merge(s.messages, listOf(m))) }

    private fun merge(current: List<Message>, incoming: List<Message>): List<Message> {
        val byId = LinkedHashMap<String, Message>()
        current.forEach { byId[it.id] = it }
        for (m in incoming) {
            m.clientMsgId?.let { cid -> byId.remove("local:$cid") }
            byId[m.id] = m
        }
        return byId.values.sortedBy { it.order }
    }

    private fun synced() = _state.update { it.copy(lastSync = System.currentTimeMillis()) }

    private fun setError(msg: String) = _state.update { it.copy(error = msg) }

    private fun handleError(e: Exception) {
        val msg = when {
            e is ApiException && e.code == 401 -> "Device not authorized; pair again (Status tab → Unpair)"
            e is ApiException && e.code == 503 -> "Jarvis is starting or stopping, try again shortly"
            e is ApiException && e.code == 429 -> "Rate limited, try again in a minute"
            else -> e.message ?: e.toString()
        }
        setError(msg)
    }

    override fun onCleared() {
        stopEvents()
    }
}
