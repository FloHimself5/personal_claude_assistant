package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.ForYouItem
import io.github.jarvis.companion.data.Interest
import io.github.jarvis.companion.data.InterestKind
import io.github.jarvis.companion.data.InterestWhy
import io.github.jarvis.companion.data.InterestsLogic
import io.github.jarvis.companion.data.SharedData
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class InterestsUi(
    val interests: List<Interest> = emptyList(),
    val kinds: List<InterestKind> = emptyList(),
    val forYou: List<ForYouItem> = emptyList(),
    val shared: SharedData = SharedData(),
    val loaded: Boolean = false,
    val loading: Boolean = false,
    val error: String? = null,
    /** Interest in the action sheet (by id, so it follows refreshes). */
    val detailId: Int? = null,
    val why: InterestWhy? = null,
    /** Spoiler items the user tapped to reveal (`interestId:title`); forgotten with the screen. */
    val revealed: Set<String> = emptySet(),
    /** For you lines the user dismissed (`interestId:title`); only for this visit. */
    val dismissed: Set<String> = emptySet(),
) {
    val detail: Interest? get() = interests.firstOrNull { it.id == detailId }
}

/** "Interests" page (`/interests*`, `features.interests`): list, For you, add / edit / mute / forget, why, spoiler reveal. */
class InterestsController(private val scope: CoroutineScope, private val api: () -> Api?) {
    private val _state = MutableStateFlow(InterestsUi())
    val state: StateFlow<InterestsUi> = _state

    private fun fail(e: Exception) = _state.update { it.copy(loading = false, error = (e as? ApiException)?.message ?: e.message ?: "$e") }

    fun refresh() {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val d = a.interests()
                // For you is a bonus: a failure there must not hide the list
                val fy = runCatching { a.interestsForYou() }.getOrDefault(_state.value.forYou)
                // shared interests are optional too (no partner / us feature off)
                val sh = runCatching { a.interestsShared() }.getOrDefault(SharedData())
                _state.update { it.copy(interests = d.interests, kinds = d.kinds, forYou = fy, shared = sh, loaded = true, loading = false, error = null) }
            } catch (e: Exception) {
                fail(e)
            }
        }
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

    fun show(id: Int?) = _state.update { it.copy(detailId = id, why = null) }

    fun errorShown() = _state.update { it.copy(error = null) }

    /** Add (id null) or edit. */
    fun save(id: Int?, body: org.json.JSONObject) = change { a -> if (id == null) a.interestAdd(body) else a.interestPatch(id, body) }

    /** Like [save], but reports back: null = saved, else the error text (the form stays open on an error). */
    fun saveThen(id: Int?, body: org.json.JSONObject, done: (String?) -> Unit) {
        val a = api() ?: return done("Not connected")
        scope.launch {
            try {
                if (id == null) a.interestAdd(body) else a.interestPatch(id, body)
                refresh()
                done(null)
            } catch (e: Exception) {
                done((e as? ApiException)?.message ?: e.message ?: "$e")
            }
        }
    }

    fun mute(id: Int, days: Int) {
        _state.update { it.copy(detailId = null) }
        change { it.interestMute(id, days) }
    }

    fun unmute(id: Int) {
        _state.update { it.copy(detailId = null) }
        change { it.interestPatch(id, org.json.JSONObject().put("status", "active")) }
    }

    fun forget(id: Int) {
        _state.update { it.copy(detailId = null) }
        change { it.interestForget(id) }
    }

    /** Offer an interest as shared; it is shared once the partner says yes too. */
    fun share(id: Int) {
        _state.update { it.copy(detailId = null) }
        change { it.interestShare(id) }
    }

    fun unshare(key: String) = change { it.interestUnshare(key) }

    /** Clean up a declined proposal. */
    fun dismissShared(key: String) = change { it.interestSharedDismiss(key) }

    fun loadWhy(id: Int) {
        val a = api() ?: return
        scope.launch {
            try {
                val w = a.interestWhy(id)
                _state.update { it.copy(why = w) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun dismissForYou(item: ForYouItem) = _state.update { it.copy(dismissed = it.dismissed + key(item)) }

    /** "More like this": one star more for the interest behind the line (up to the maximum). */
    fun moreLikeThis(item: ForYouItem) {
        val i = _state.value.interests.firstOrNull { it.id == item.interestId } ?: return
        if (i.strength >= InterestsLogic.MAX_STRENGTH) return
        change { it.interestPatch(i.id, org.json.JSONObject().put("strength", i.strength + 1)) }
    }

    fun reveal(key: String) = _state.update { it.copy(revealed = it.revealed + key) }

    fun clear() {
        _state.value = InterestsUi()
    }

    companion object {
        fun key(item: ForYouItem) = "${item.interestId}:${item.title}"
    }

    /** Test seam. */
    internal fun grouped() = InterestsLogic.grouped(_state.value.interests, _state.value.kinds)
}
