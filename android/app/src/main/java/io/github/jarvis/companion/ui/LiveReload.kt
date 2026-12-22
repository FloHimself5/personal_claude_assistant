package io.github.jarvis.companion.ui

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONObject

/**
 * Live refresh of shared data: `data.changed` on the event stream says which areas changed; they are reloaded
 * once, a moment later (several changes in a row are one reload). While this phone is still sending an own change
 * ([writing]) the reload waits, so an entry just ticked off does not come back for a moment.
 */
class LiveReload(
    private val scope: CoroutineScope,
    private val reload: suspend (Set<String>) -> Unit,
    private val waitMs: Long = 300,
) {
    private val areas = mutableSetOf<String>()
    private var job: Job? = null
    private var writes = 0

    val idle: Boolean @Synchronized get() = writes == 0

    fun onChanged(data: JSONObject) = request(areas(data) intersect ALL)

    /** The stream is (back) up: changes made meanwhile were not sent, so look at everything once. */
    fun onConnected() = request(ALL)

    suspend fun <T> writing(block: suspend () -> T): T {
        synchronized(this) { writes++ }
        try {
            return block()
        } finally {
            synchronized(this) { writes-- }
        }
    }

    @Synchronized
    private fun request(changed: Set<String>) {
        areas += changed
        if (areas.isEmpty() || job?.isActive == true) return
        job = scope.launch {
            while (true) {
                delay(waitMs)
                val now = take() ?: continue
                if (now.isEmpty()) break
                reload(now)
            }
        }
    }

    /** The areas to reload now; null while an own change is on its way; empty when there is nothing left. */
    @Synchronized
    private fun take(): Set<String>? {
        if (writes > 0) return null
        val now = areas.toSet()
        areas.clear()
        if (now.isEmpty()) job = null
        return now
    }

    companion object {
        /** The areas of the Kitchen page. */
        val ALL = setOf("shopping", "stock", "mealplan")

        fun areas(data: JSONObject): Set<String> {
            val a = data.optJSONArray("areas") ?: return emptySet()
            return (0 until a.length()).mapTo(mutableSetOf()) { a.optString(it) }
        }
    }
}
