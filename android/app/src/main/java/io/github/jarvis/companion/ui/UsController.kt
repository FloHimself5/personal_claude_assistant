package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.BucketState
import io.github.jarvis.companion.data.DateProposal
import io.github.jarvis.companion.data.PresenceInfo
import io.github.jarvis.companion.data.PrivacyPage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class UsUi(
    val bucket: BucketState? = null,
    val proposals: List<DateProposal> = emptyList(),
    val presence: PresenceInfo? = null,
    val message: String? = null,
    val error: String? = null,
)

/** Us page: bucket list swipe deck and date-night proposals (bucket and date endpoints under /us). */
class UsController(private val scope: CoroutineScope, private val api: () -> Api?) {
    private val _state = MutableStateFlow(UsUi())
    val state: StateFlow<UsUi> = _state

    private fun run(block: suspend (Api) -> Unit) {
        val a = api() ?: return
        scope.launch {
            try {
                block(a)
            } catch (e: Exception) {
                _state.update { it.copy(error = (e as? ApiException)?.message ?: e.message ?: "$e") }
            }
        }
    }

    fun refresh() = run { a ->
        val b = a.usBucket()
        val p = runCatching { a.usProposals() }.getOrDefault(emptyList())
        val pres = runCatching { a.usPresence() }.getOrNull()
        _state.update { it.copy(bucket = b, proposals = p, presence = pres ?: it.presence, error = null) }
    }

    /** The partner's or my own state changed (`data.changed`): only the presence card, without error text. */
    fun onPresenceChanged() {
        val a = api() ?: return
        if (_state.value.presence == null) return
        scope.launch { runCatching { a.usPresence() }.onSuccess { p -> _state.update { it.copy(presence = p) } } }
    }

    /** "Who sees what"; throws when it cannot be loaded. */
    suspend fun privacyPage(lang: String): PrivacyPage = (api() ?: throw ApiException(401, "Not paired")).privacyPage(lang)

    /** My own switch for sharing my presence. */
    fun sharePresence(on: Boolean) = run { a ->
        val pres = a.usPresenceShare(on)
        _state.update { it.copy(presence = pres, error = null) }
    }

    /** Pause sharing my presence ([hours] null = until resumed) or resume it. */
    fun pausePresence(hours: Double?) = run { a ->
        val pres = a.usPresencePause(hours)
        _state.update { it.copy(presence = pres) }
    }

    fun resumePresence() = run { a ->
        val pres = a.usPresenceResume()
        _state.update { it.copy(presence = pres) }
    }

    fun add(title: String, kind: String) = run { a ->
        a.usBucketAdd(title, kind)
        refresh()
    }

    fun swipe(id: Int, vote: String) = run { a ->
        val match = a.usSwipe(id, vote)
        _state.update { it.copy(message = if (match) "match" else null) }
        refresh()
    }

    fun done(id: Int, note: String) = run { a ->
        a.usDone(id, note)
        refresh()
    }

    fun ask(n: Int, surprise: Boolean) = run { a ->
        val text = a.usAsk(n, surprise)
        _state.update { it.copy(message = text) }
    }

    fun clearMessage() = _state.update { it.copy(message = null) }

    fun clear() = _state.update { UsUi() }
}
