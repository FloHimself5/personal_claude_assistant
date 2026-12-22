package io.github.jarvis.companion.notify

import android.content.Context
import android.util.Log
import io.github.jarvis.companion.data.parseJob
import io.github.jarvis.companion.data.parseMessage
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.widget.WidgetWork
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import okhttp3.Response
import okhttp3.sse.EventSource
import okhttp3.sse.EventSourceListener
import org.json.JSONObject

/**
 * Background `/events` connection (SSE) for notifications. Held open by a foreground service — the location
 * service when it runs, else [EventService]. Resumes with Last-Event-ID (persisted) and reconnects with
 * backoff (2 s doubling to 5 min). Without a stored resume point it starts at the newest event, so old
 * history never turns into notifications.
 */
object EventStream {
    private const val TAG = "JarvisEvents"
    private const val MIN_BACKOFF = 2_000L
    private const val MAX_BACKOFF = 5 * 60_000L
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val holders = mutableSetOf<String>()
    private var source: EventSource? = null
    private var retry: Job? = null
    private var backoff = MIN_BACKOFF
    private lateinit var app: Context

    @Synchronized
    fun acquire(ctx: Context, holder: String) {
        app = ctx.applicationContext
        io.github.jarvis.companion.briefing.WakeDetector.start(app)
        val wasIdle = holders.isEmpty()
        holders += holder
        if (wasIdle) connect()
    }

    @Synchronized
    fun release(holder: String) {
        holders -= holder
        if (holders.isEmpty()) disconnect()
    }

    @Synchronized
    fun releaseAll() {
        holders.clear()
        disconnect()
    }

    /** The server address changed: drop the stream (and its server-specific event id) and reconnect to the new one. */
    @Synchronized
    fun restart() {
        if (::app.isInitialized) NotifySettings.get(app).lastEventId = null
        disconnect()
        connect()
    }

    @Synchronized
    private fun disconnect() {
        retry?.cancel()
        source?.cancel()
        source = null
        if (::app.isInitialized) NotifySettings.get(app).connected(false)
    }

    @Synchronized
    private fun connect() {
        if (holders.isEmpty() || source != null) return
        retry?.cancel()
        val api = Uploader.api(app) ?: return
        val settings = NotifySettings.get(app)
        val last = settings.lastEventId
        if (last == null) {
            retry = scope.launch {
                try {
                    settings.lastEventId = api.messages(limit = 1).second
                    synchronized(this@EventStream) { connect() }
                } catch (e: Exception) {
                    failed(e.message)
                }
            }
            return
        }
        source = api.events(last, listener)
    }

    @Synchronized
    private fun failed(message: String?, permanent: Boolean = false) {
        source = null
        if (::app.isInitialized) NotifySettings.get(app).connected(false, message)
        if (holders.isEmpty() || permanent) return
        retry?.cancel()
        val wait = backoff
        backoff = (backoff * 2).coerceAtMost(MAX_BACKOFF)
        retry = scope.launch {
            delay(wait)
            connect()
        }
    }

    private val listener = object : EventSourceListener() {
        override fun onOpen(eventSource: EventSource, response: Response) {
            backoff = MIN_BACKOFF
            NotifySettings.get(app).connected(true)
            io.github.jarvis.companion.connections.CommandRunner.catchUp(app)
        }

        override fun onEvent(eventSource: EventSource, id: String?, type: String?, data: String) {
            val settings = NotifySettings.get(app)
            id?.toLongOrNull()?.let { settings.lastEventId = it }
            settings.event()
            when (type) {
                "command" -> io.github.jarvis.companion.connections.CommandRunner.onEvent(app, data)
                "app_update" -> AppEvents.appUpdate.tryEmit(Unit)
                "message.created", "message.edited" -> {
                    val json = runCatching { JSONObject(data) }.getOrNull() ?: return
                    val m = parseMessage(json)
                    Notifier.onMessage(app, type, m)
                    if (type == "message.created") io.github.jarvis.companion.device.DeviceActionRunner.onMessage(app, m)
                    io.github.jarvis.companion.widget.NeedsYou.onMessage(app, m)
                    // a reply may have changed todos/calendar: refresh placed widgets (debounced)
                    if (type == "message.created" && !m.isUser) {
                        scope.launch { if (WidgetWork.anyPlaced(app)) WidgetWork.refreshSoon(app) }
                    }
                }
                "job.updated", "job.finished" -> {
                    val json = runCatching { JSONObject(data) }.getOrNull() ?: return
                    val job = parseJob(json, android.os.SystemClock.elapsedRealtime())
                    Notifier.onJob(app, job)
                    io.github.jarvis.companion.widget.NeedsYou.onJob(app, job)
                }
                "reset" -> { // the resume point is gone: restart at the newest event
                    settings.lastEventId = null
                    eventSource.cancel()
                    synchronized(this@EventStream) { if (source === eventSource) source = null }
                    synchronized(this@EventStream) { connect() }
                }
            }
        }

        override fun onClosed(eventSource: EventSource) {
            if (source === eventSource) failed("closed")
        }

        override fun onFailure(eventSource: EventSource, t: Throwable?, response: Response?) {
            if (source !== eventSource) return
            val code = response?.code
            Log.i(TAG, "event stream dropped: ${code ?: t?.message}")
            failed(if (code == 401 || code == 403) "device not authorized" else t?.message ?: "HTTP $code", code == 401 || code == 403)
        }
    }
}
