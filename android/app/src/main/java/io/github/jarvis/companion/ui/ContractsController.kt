package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.ContractItem
import io.github.jarvis.companion.data.ContractsData
import io.github.jarvis.companion.data.ContractsLogic
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject

data class ContractsUi(
    val data: ContractsData = ContractsData(emptyList(), emptyList(), emptyList()),
    val loaded: Boolean = false,
    val loading: Boolean = false,
    /** Why the last request failed; blank = no connection to a server. */
    val error: String? = null,
    /** The add/edit form is being saved. */
    val saving: Boolean = false,
    /** The contract in the detail sheet (by id, so it follows refreshes). */
    val detailId: Int? = null,
    /** No connection: the page shows the copy of [asOf] (0 = nothing was ever loaded on this phone). */
    val offline: Boolean = false,
    val asOf: Long = 0,
) {
    val detail: ContractItem? get() = data.items.firstOrNull { it.id == detailId }
}

/** "Verträge & Abos" in the Money tab (`/contracts...`, `features.contracts`): list, totals, suggestions, add/edit. */
class ContractsController(private val scope: CoroutineScope, private val cache: OfflineCache? = null, private val api: () -> Api?) {
    private val _state = MutableStateFlow(ContractsUi())
    val state: StateFlow<ContractsUi> = _state

    private fun fail(e: Exception) = _state.update { it.copy(loading = false, saving = false, error = (e as? ApiException)?.message ?: e.message ?: "$e") }

    fun refresh() {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val o = a.json("GET", "/contracts")
                cache?.put(KEY, o)
                show(o, offline = false, asOf = System.currentTimeMillis())
            } catch (e: Exception) {
                if (!OfflineLogic.isOffline(e)) return@launch fail(e)
                val old = cache?.getJson(KEY)
                if (old != null) show(old, offline = true, asOf = cache.savedAt(KEY) ?: 0)
                else _state.update { it.copy(loading = false, offline = true) }
            }
        }
    }

    private fun show(o: JSONObject, offline: Boolean, asOf: Long) = _state.update {
        it.copy(data = ContractsLogic.parse(o), loaded = true, loading = false, error = if (offline) it.error else null, offline = offline, asOf = asOf)
    }

    private fun change(block: suspend (Api) -> Unit) {
        val a = api() ?: return
        scope.launch {
            try {
                block(a)
                refresh()
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun show(id: Int?) = _state.update { it.copy(detailId = id) }

    fun errorShown() = _state.update { it.copy(error = null) }

    /** Add (id null) or edit one contract. [onSaved] runs only when the server took it (the form closes then); else [ContractsUi.error] is set. */
    fun save(id: Int?, body: JSONObject, onSaved: () -> Unit) {
        if (_state.value.saving) return
        val a = api() ?: return _state.update { it.copy(error = "") }
        _state.update { it.copy(saving = true, error = null) }
        scope.launch {
            try {
                if (id == null) a.contractAdd(body) else a.contractPatch(id, body)
            } catch (e: Exception) {
                return@launch fail(e)
            }
            _state.update { it.copy(saving = false) }
            onSaved()
            refresh()
        }
    }

    fun delete(id: Int) {
        _state.update { it.copy(detailId = null) }
        change { it.contractDelete(id) }
    }

    /** "I gave notice" for the current term end, or undo it. */
    fun setCancelled(id: Int, cancelled: Boolean) = change { it.contractPatch(id, JSONObject().put("cancelled", cancelled)) }

    /** The keep / cancel / unused selector: "cancel" and "unused" make Jarvis offer a cancellation letter. */
    fun setIntent(id: Int, intent: String) = change { it.contractPatch(id, JSONObject().put("intent", intent)) }

    fun accept(key: String) = change { it.contractSuggestion("accept", key) }

    fun dismiss(key: String) = change { it.contractSuggestion("dismiss", key) }

    fun clear() {
        _state.value = ContractsUi()
    }

    private companion object {
        const val KEY = "contracts"
    }

    /** Test seam: the next notice deadline of the loaded list. */
    fun nextNotice(): ContractItem? = ContractsLogic.nextNotice(_state.value.data.items)
}
