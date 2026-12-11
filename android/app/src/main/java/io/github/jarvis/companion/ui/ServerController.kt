package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.ServerOverview
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class ServerUi(
    val overview: ServerOverview? = null,
    val loading: Boolean = false,
    val error: String? = null,
    /** Last restart answer from the server (a status line). */
    val message: String? = null,
    val restarting: Set<String> = emptySet(),
) {
    val issues: Int get() = overview?.issues ?: 0
}

/** Admin's Server tab: instances with status, issues and a Restart button (`/admin/instances`). */
class ServerController(private val scope: CoroutineScope, private val api: () -> Api?) {
    private val _state = MutableStateFlow(ServerUi())
    val state: StateFlow<ServerUi> = _state

    fun refresh() {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            runCatching { a.adminInstances() }
                .onSuccess { o -> _state.update { it.copy(overview = o, loading = false, error = null) } }
                .onFailure { e ->
                    // 403/404: not an admin instance (or an older server): no data, no error text
                    val quiet = e is ApiException && (e.code == 403 || e.code == 404)
                    _state.update { it.copy(loading = false, overview = if (quiet) null else it.overview, error = if (quiet) null else e.message ?: "$e") }
                }
        }
    }

    fun restart(name: String) {
        val a = api() ?: return
        _state.update { it.copy(restarting = it.restarting + name, message = null) }
        scope.launch {
            runCatching { a.restartInstance(name) }
                .onSuccess { msg -> _state.update { it.copy(restarting = it.restarting - name, message = msg) } }
                .onFailure { e -> _state.update { it.copy(restarting = it.restarting - name, error = e.message ?: "$e") } }
            refresh()
        }
    }

    fun clear() = _state.update { ServerUi() }
}
