package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.HealthSummary
import io.github.jarvis.companion.data.HealthSummaryParse
import io.github.jarvis.companion.data.OfflineCache
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class HealthSummaryUi(
    val summary: HealthSummary? = null,
    /** When [summary] was fetched (epoch ms) and whether it is the saved copy because the server was unreachable. */
    val asOf: Long = 0,
    val stale: Boolean = false,
    val loading: Boolean = false,
    val error: String? = null,
)

/** `/health/summary` for the Health page's Today tab and the My day card; cached offline (health is allowed). */
class HealthSummaryController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val cache: OfflineCache,
) {
    private val _state = MutableStateFlow(HealthSummaryUi())
    val state: StateFlow<HealthSummaryUi> = _state

    fun refresh(force: Boolean = false) {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val r = cache.cached(KEY, TTL_MS, force = force, parse = HealthSummaryParse::summary) { a.rawHealthSummary() }
                _state.value = HealthSummaryUi(r.value, r.asOf, r.stale)
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, error = e.message ?: "$e") }
            }
        }
    }

    companion object {
        const val KEY = "health/summary"
        const val TTL_MS = 5 * 60_000L
    }
}
