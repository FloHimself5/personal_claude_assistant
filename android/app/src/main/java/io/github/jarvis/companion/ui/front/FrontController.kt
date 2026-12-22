package io.github.jarvis.companion.ui.front

import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import java.time.Instant
import java.time.ZoneId
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** How the last look at a source ended: it answered, the server was out of reach, or it has nothing to offer (off, not set up). */
enum class SourceState { OK, OFFLINE, MISSING }

data class FrontUi(
    val facts: FrontFacts = FrontFacts(),
    /** When each source's figure was fetched (epoch ms). */
    val savedAt: Map<FrontSource, Long> = emptyMap(),
    val states: Map<FrontSource, SourceState> = emptyMap(),
)

/**
 * The figures of the front page. The last saved ones are there at once; [refresh] then asks for what is out of date,
 * one small request after the other, so opening the app never causes a burst. [fetch] returns the raw JSON of a path,
 * or null while the phone is not paired.
 */
class FrontController(
    private val scope: CoroutineScope,
    private val cache: OfflineCache?,
    private val zone: ZoneId = ZoneId.systemDefault(),
    private val now: () -> Long = System::currentTimeMillis,
    private val fetch: suspend (String) -> String?,
) {
    private val _state = MutableStateFlow(FrontUi())
    val state: StateFlow<FrontUi> = _state

    private val queue = LinkedHashSet<FrontSource>()
    private val checked = HashMap<FrontSource, Long>()
    private var worker: Job? = null

    init {
        loadSaved()
    }

    private fun loadSaved() {
        var facts = FrontFacts()
        val at = HashMap<FrontSource, Long>()
        for (s in FrontSource.entries) {
            val stored = cache?.get(s.cacheKey) ?: continue
            facts = FrontParse.apply(facts, s, stored)
            cache.savedAt(s.cacheKey)?.let { at[s] = it }
        }
        _state.value = FrontUi(facts, at)
    }

    /** Asks for [sources] in this order, skipping what was checked within its time to live unless [force]. */
    fun refresh(sources: List<FrontSource>, force: Boolean = false) {
        val t = now()
        synchronized(queue) {
            for (s in sources) if (force || t - maxOf(checked[s] ?: 0L, _state.value.savedAt[s] ?: 0L) >= s.ttlMs) queue += s
            if (queue.isEmpty() || worker?.isActive == true) return
            worker = scope.launch { drain() }
        }
    }

    private suspend fun drain() {
        while (true) {
            val s = synchronized(queue) {
                val next = queue.firstOrNull()
                if (next == null) worker = null else queue -= next
                next
            } ?: return
            if (!load(s)) { // out of reach: the others would only wait for the same timeout
                val rest = synchronized(queue) { queue.toList().also { queue.clear() } }
                _state.update { u -> u.copy(states = u.states + rest.associateWith { SourceState.OFFLINE }) }
            }
        }
    }

    /** False when the server could not be reached. */
    private suspend fun load(s: FrontSource): Boolean {
        try {
            val raw = fetch(s.path) ?: return true
            val t = now()
            val stored = FrontParse.reduce(s, raw, Instant.ofEpochMilli(t).atZone(zone).toLocalDate().toString())
            cache?.put(s.cacheKey, stored, t)
            checked[s] = t
            _state.update { it.copy(facts = FrontParse.apply(it.facts, s, stored), savedAt = it.savedAt + (s to t), states = it.states + (s to SourceState.OK)) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // out of reach: the next look tries again; refused (off, not set up): not before its time to live is over
            val gone = !OfflineLogic.isOffline(e)
            if (gone) checked[s] = now()
            _state.update { it.copy(states = it.states + (s to if (gone) SourceState.MISSING else SourceState.OFFLINE)) }
            // 502: Jarvis answered, but the device behind it (the light bridge) did not
            return gone || (e is ApiException && e.code == 502)
        }
        return true
    }

    fun clear() {
        synchronized(queue) { queue.clear(); checked.clear() }
        _state.value = FrontUi()
    }
}
