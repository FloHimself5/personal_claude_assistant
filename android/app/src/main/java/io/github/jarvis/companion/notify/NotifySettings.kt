package io.github.jarvis.companion.notify

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update

data class ConnectionSnapshot(
    val enabled: Boolean = true,
    val connected: Boolean = false,
    val lastEventMs: Long? = null,
    val lastError: String? = null,
)

/** Background-connection switch, resume point and live state (process-wide). */
class NotifySettings private constructor(context: Context) {
    private val prefs = context.getSharedPreferences("notify", Context.MODE_PRIVATE)
    private val _state = MutableStateFlow(ConnectionSnapshot(enabled = prefs.getBoolean("enabled", true)))
    val state: StateFlow<ConnectionSnapshot> = _state

    val enabled get() = _state.value.enabled

    fun setEnabled(on: Boolean) {
        prefs.edit().putBoolean("enabled", on).apply()
        _state.update { it.copy(enabled = on) }
    }

    /** Quietest foreground notification for the background connection (default on). */
    var quietNotification: Boolean
        get() = prefs.getBoolean("quiet_notification", true)
        set(v) = prefs.edit().putBoolean("quiet_notification", v).apply()

    var lastEventId: Long?
        get() = prefs.getLong("last_event_id", -1).takeIf { it >= 0 }
        set(v) = prefs.edit().putLong("last_event_id", v ?: -1).apply()

    fun connected(on: Boolean, error: String? = null) =
        _state.update { it.copy(connected = on, lastError = if (on) null else error ?: it.lastError) }

    fun event() = _state.update { it.copy(lastEventMs = System.currentTimeMillis()) }

    fun reset() {
        prefs.edit().clear().apply()
        _state.value = ConnectionSnapshot()
    }

    companion object {
        @Volatile private var instance: NotifySettings? = null

        fun get(context: Context): NotifySettings =
            instance ?: synchronized(this) {
                instance ?: NotifySettings(context.applicationContext).also { instance = it }
            }
    }
}

/** Set by the chat screen while it is on screen: no notifications then. */
object AppVisibility {
    @Volatile var chatVisible = false
    /** Any app screen is in the foreground (no ongoing job notifications then). */
    @Volatile var appVisible = false
    /** The Talk overlay is on screen (the app itself is not). */
    @Volatile var overlayVisible = false

    private val seen = LinkedHashSet<String>()

    /** Answers the overlay showed to the end: a later edit (the spoken version) must not notify about them. */
    @Synchronized
    fun markSeen(ids: Collection<String>) {
        seen += ids
        while (seen.size > 50) seen.remove(seen.first())
    }

    @Synchronized
    fun wasSeen(id: String) = id in seen
}
