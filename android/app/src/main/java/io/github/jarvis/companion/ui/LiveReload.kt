package io.github.jarvis.companion.ui

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONObject

/**
 * Live refresh of shared data: `data.changed` on the event stream says which areas changed; they are reloaded
 * once, a moment later, and then not again for [gapMs]: many changes in a row are few reloads. While this phone is
 * still sending an own change ([writing]) the reload waits, so an entry just ticked off does not come back.
 */
class LiveReload(
    private val scope: CoroutineScope,
    private val reload: suspend (Set<String>) -> Unit,
    private val waitMs: Long = 300,
    private val gapMs: Long = GAP_MS,
) {
    private val areas = mutableSetOf<String>()
    private var job: Job? = null
    private var writes = 0
    private var started = 0

    /** Before a request; [unchangedSince] then tells whether an own change crossed its answer. */
    @Synchronized
    fun stamp(): Int = started

    @Synchronized
    fun unchangedSince(stamp: Int): Boolean = writes == 0 && started == stamp

    /** Look at [area] once more (its answer was dropped). */
    fun again(area: String) = request(setOf(area))

    fun onChanged(data: JSONObject) = request(areas(data) intersect ALL)

    /** The stream is (back) up: changes made meanwhile were not sent, so look at everything once. */
    fun onConnected() = request(ALL)

    suspend fun <T> writing(block: suspend () -> T): T {
        synchronized(this) { writes++; started++ }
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
                delay(gapMs)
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
        const val GAP_MS = 3_000L

        /** The areas of the Kitchen page. */
        val ALL = setOf("shopping", "stock", "mealplan")

        fun areas(data: JSONObject): Set<String> {
            val a = data.optJSONArray("areas") ?: return emptySet()
            return (0 until a.length()).mapTo(mutableSetOf()) { a.optString(it) }
        }
    }
}
