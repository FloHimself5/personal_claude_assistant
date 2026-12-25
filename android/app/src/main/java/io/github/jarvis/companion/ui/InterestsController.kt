package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.ForYouItem
import io.github.jarvis.companion.data.Interest
import io.github.jarvis.companion.data.InterestKind
import io.github.jarvis.companion.data.InterestWhy
import io.github.jarvis.companion.data.InterestsLogic
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.QueuedOp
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
    /** Set while the list is the saved copy (server unreachable): when it was fetched (epoch ms). */
    val asOf: Long = 0,
    val stale: Boolean = false,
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
class InterestsController(private val scope: CoroutineScope, private val api: () -> Api?, private val cache: OfflineCache? = null) {
    private val _state = MutableStateFlow(InterestsUi())
    val state: StateFlow<InterestsUi> = _state

    /** The shared outbox; set by the view model (registers the interest sender). Edits made offline wait there. */
    var offline: OfflineController? = null
        set(v) {
            field = v
            v?.register(QueuedOp.INTEREST) { a, op -> sendOp(a, op) }
        }

    private suspend fun sendOp(a: Api, op: QueuedOp) {
        val j = org.json.JSONObject(op.text)
        val id = j.optInt("id")
        try {
            when (j.getString("op")) {
                "dismiss" -> a.interestForYouDismiss(id, j.getString("title"), op.id)
                "patch" -> a.interestPatch(id, j.getJSONObject("body").put("client_id", op.id))
                "mute" -> a.interestMute(id, j.getInt("days"), op.id)
                "forget" -> a.interestForget(id, op.id)
                "add" -> a.interestAdd(j.getJSONObject("body").put("client_id", op.id))
            }
        } catch (e: ApiException) {
            if (e.code != 404) throw e // 404: already forgotten elsewhere, nothing left to do
        }
    }

    /**
     * One edit: shown at once ([local]), sent now, or (no signal) queued in the outbox with a `client_id` so a retry
     * is applied once; edits go out in order, so the last write wins.
     */
    private fun write(op: org.json.JSONObject, local: (InterestsUi) -> InterestsUi) {
        val o = offline
        val a = api()
        if (a == null && o == null) return
        _state.update(local)
        scope.launch {
            val id = OfflineLogic.newId()
            if (a != null && o?.queued(QueuedOp.INTEREST).orEmpty().isEmpty()) { // never past an older one that still waits
                try {
                    sendOp(a, QueuedOp(id, QueuedOp.INTEREST, op.toString(), 0))
                    refresh()
                    return@launch
                } catch (e: Exception) {
                    if (o == null || !OfflineLogic.isOffline(e)) { fail(e); refresh(); return@launch }
                }
            }
            o?.enqueue(QueuedOp.INTEREST, op.toString(), id)
        }
    }

    private fun patched(id: Int, f: (Interest) -> Interest): (InterestsUi) -> InterestsUi =
        { u -> u.copy(detailId = null, interests = u.interests.map { if (it.id == id) f(it) else it }) }

    private fun op(kind: String, id: Int) = org.json.JSONObject().put("op", kind).put("id", id)

    private fun fail(e: Exception) = _state.update { it.copy(loading = false, error = (e as? ApiException)?.message ?: e.message ?: "$e") }

    fun refresh() {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val d = read(KEY, { InterestsLogic.parse(org.json.JSONObject(it)) }) { a.rawInterests() }
                // For you is a bonus: a failure there must not hide the list
                val fy = runCatching { read(KEY_FOR_YOU, { InterestsLogic.forYou(org.json.JSONObject(it)) }) { a.rawInterestsForYou() }.value }.getOrDefault(_state.value.forYou)
                // shared interests are optional too (no partner / us feature off)
                val sh = runCatching { read(KEY_SHARED, { InterestsLogic.shared(org.json.JSONObject(it)) }) { a.rawInterestsShared() }.value }.getOrDefault(SharedData())
                _state.update { it.copy(interests = d.value.interests, kinds = d.value.kinds, forYou = fy, shared = sh, asOf = d.asOf, stale = d.stale, loaded = true, loading = false, error = null) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    /** Fresh when the server answers (stored for offline), else the last saved copy; without a cache a plain fetch. */
    private suspend fun <T> read(key: String, parse: (String) -> T, fetch: suspend () -> String): io.github.jarvis.companion.data.Cached<T> =
        cache?.cached(key, TTL_MS, force = true, parse = parse, fetch = fetch)
            ?: fetch().let { io.github.jarvis.companion.data.Cached(parse(it), System.currentTimeMillis(), false) }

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

    /** Add (id null) or edit; with no signal the add or edit waits in the outbox (client_id: applied once). */
    fun save(id: Int?, body: org.json.JSONObject) = saveThen(id, body) { }

    /** Like [save], but reports back: null = saved (or queued), else the error text (the form stays open on an error). */
    fun saveThen(id: Int?, body: org.json.JSONObject, done: (String?) -> Unit) {
        val a = api() ?: return done("Not connected")
        scope.launch {
            val qid = OfflineLogic.newId()
            val op = (if (id == null) org.json.JSONObject().put("op", "add") else op("patch", id))
                .put("body", body).put("title", body.optString("name"))
            try {
                sendOp(a, QueuedOp(qid, QueuedOp.INTEREST, op.toString(), 0))
                refresh()
                done(null)
            } catch (e: Exception) {
                val o = offline
                if (o != null && OfflineLogic.isOffline(e)) {
                    o.enqueue(QueuedOp.INTEREST, op.toString(), qid)
                    done(null)
                } else done((e as? ApiException)?.message ?: e.message ?: "$e")
            }
        }
    }

    fun mute(id: Int, days: Int) {
        val name = _state.value.interests.firstOrNull { it.id == id }?.name.orEmpty()
        write(op("mute", id).put("days", days).put("title", name), patched(id) { it.copy(status = "muted") })
    }

    fun unmute(id: Int) {
        val name = _state.value.interests.firstOrNull { it.id == id }?.name.orEmpty()
        write(op("patch", id).put("body", org.json.JSONObject().put("status", "active")).put("title", name), patched(id) { it.copy(status = "active") })
    }

    fun forget(id: Int) {
        val name = _state.value.interests.firstOrNull { it.id == id }?.name.orEmpty()
        write(op("forget", id).put("title", name)) { u -> u.copy(detailId = null, interests = u.interests.filter { it.id != id }) }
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

    /** "Not interested": gone from the list now; the server keeps it out of For you (queued while offline). */
    fun dismissForYou(item: ForYouItem) =
        write(op("dismiss", item.interestId).put("title", item.fullTitle ?: item.title)) { it.copy(dismissed = it.dismissed + key(item)) }

    /** "More like this": one star more for the interest behind the line (up to the maximum). */
    fun moreLikeThis(item: ForYouItem) {
        val i = _state.value.interests.firstOrNull { it.id == item.interestId } ?: return
        if (i.strength >= InterestsLogic.MAX_STRENGTH) return
        write(op("patch", i.id).put("body", org.json.JSONObject().put("strength", i.strength + 1)).put("title", i.name), patched(i.id) { it.copy(strength = it.strength + 1) })
    }

    fun reveal(key: String) = _state.update { it.copy(revealed = it.revealed + key) }

    fun clear() {
        _state.value = InterestsUi()
    }

    companion object {
        const val KEY = "interests"
        const val KEY_FOR_YOU = "interests/for-you"
        const val KEY_SHARED = "interests/shared"
        const val TTL_MS = 5 * 60_000L

        fun key(item: ForYouItem) = "${item.interestId}:${item.title}"
    }

    /** Test seam. */
    internal fun grouped() = InterestsLogic.grouped(_state.value.interests, _state.value.kinds)
}
