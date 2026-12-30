package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.Cached
import io.github.jarvis.companion.data.LearnCard
import io.github.jarvis.companion.data.LearnLogic
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.LearnProgress
import io.github.jarvis.companion.data.LearnSession
import io.github.jarvis.companion.data.LearnSettings
import io.github.jarvis.companion.data.LearnToday
import io.github.jarvis.companion.data.LearnParse
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.ReviewResult
import io.github.jarvis.companion.data.SessionPhase
import io.github.jarvis.companion.data.VocabCard
import io.github.jarvis.companion.data.VocabLogic
import io.github.jarvis.companion.data.VocabPage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class LearnUi(
    val today: LearnToday? = null,
    val progress: LearnProgress? = null,
    val settings: LearnSettings? = null,
    val session: LearnSession? = null,
    val loading: Boolean = false,
    /** The server answered 404: learning is off there. */
    val off: Boolean = false,
    val error: String? = null,
    /** Set while today / progress is the saved copy (server unreachable): when it was fetched (epoch ms). */
    val asOf: Long = 0,
    val stale: Boolean = false,
    /** A widget asked to start right away; consumed once today's data is there. */
    val autoStart: Boolean = false,
    /** Vocabulary list (Vokabeln tab): loaded words, filters and the multi-select. */
    val vocab: VocabPage? = null,
    val words: List<VocabCard> = emptyList(),
    val query: String = "",
    val status: String? = null,
    val source: String? = null,
    val selected: Set<Int> = emptySet(),
    val vocabLoading: Boolean = false,
)

/** Learn screen state: today, session flow, progress, settings (`/learn/...`). */
class LearnController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val now: () -> Long = System::currentTimeMillis,
    private val cache: OfflineCache? = null,
) {
    private val _state = MutableStateFlow(LearnUi())
    val state: StateFlow<LearnUi> = _state
    private var shownAt = 0L

    /** The shared outbox; set by the view model (registers the review sender). Ratings given offline wait there. */
    var offline: OfflineController? = null
        set(v) {
            field = v
            v?.register(QueuedOp.REVIEW) { a, op ->
                val j = org.json.JSONObject(op.text)
                a.learnReview(j.getInt("card_id"), j.getInt("rating"), j.optInt("seconds", 20), op.id)
            }
        }

    /** Sends one rating; with no signal it is queued (id = `client_id`, so a retry counts once) and the session goes on. */
    private suspend fun review(a: Api?, card: LearnCard?, id: Int, rating: Int, seconds: Int): ReviewResult? {
        val o = offline
        val cid = OfflineLogic.newId()
        try {
            return a?.learnReview(id, rating, seconds, cid) ?: run { queue(o, cid, id, rating, seconds, card); null }
        } catch (e: Exception) {
            if (o != null && OfflineLogic.isOffline(e)) { queue(o, cid, id, rating, seconds, card); return null }
            throw e
        }
    }

    private fun queue(o: OfflineController?, cid: String, id: Int, rating: Int, seconds: Int, card: LearnCard?) {
        o?.enqueue(
            QueuedOp.REVIEW,
            org.json.JSONObject().put("card_id", id).put("rating", rating).put("seconds", seconds).put("title", card?.front.orEmpty()).toString(),
            cid,
        )
    }

    private fun fail(e: Exception) = _state.update {
        if (e is ApiException && e.code == 404) it.copy(loading = false, off = true, error = null) else it.copy(loading = false, error = e.message ?: "$e")
    }

    fun refresh() {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val r = cache?.cached(KEY_TODAY, TTL_MS, force = true, parse = { LearnParse.today(org.json.JSONObject(it)) }) { a.rawLearnToday() }
                    ?: Cached(a.learnToday(), now(), false)
                val t = r.value
                _state.update { it.copy(today = t, settings = t.settings ?: it.settings, loading = false, off = false, error = null, asOf = r.asOf, stale = r.stale) }
                if (_state.value.autoStart && !running) startShortSession()
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun loadProgress() {
        val a = api() ?: return
        scope.launch {
            try {
                val r = cache?.cached(KEY_PROGRESS, TTL_MS, force = true, parse = { LearnParse.progress(org.json.JSONObject(it)) }) { a.rawLearnProgress() }
                    ?: Cached(a.learnProgress(), now(), false)
                _state.update { it.copy(progress = r.value, off = false) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    /** A session with cards left; the summary of a finished one does not count. */
    private val running get() = _state.value.session.let { it != null && it.phase != SessionPhase.DONE }

    /** A widget tapped "▶ 5 min": start the short session as soon as the data is loaded. */
    fun requestStart() {
        if (running) return // it goes on
        _state.update { it.copy(autoStart = true) }
        refresh() // with the page already open nothing else would load, and the session would start at some later moment
    }

    /** The short session offered when the streak is at risk (about 5 minutes). */
    fun startShortSession() = startSession(LearnLogic.FIVE_MIN_CARDS)

    fun startSession(maxCards: Int = Int.MAX_VALUE) {
        val t = _state.value.today ?: return
        _state.update { it.copy(autoStart = false) }
        if (!LearnLogic.canStart(t)) return
        shownAt = now()
        _state.update { it.copy(session = LearnSession.start(t, maxCards)) }
    }

    fun flip() = _state.update { it.copy(session = it.session?.flip()) }

    fun rate(rating: Int) {
        val s = _state.value.session ?: return
        val card = s.current ?: return
        if (!s.flipped) return
        val seconds = LearnLogic.seconds(shownAt, now())
        val a = api()
        scope.launch {
            val result: ReviewResult? = try {
                review(a, card, card.id, rating, seconds)
            } catch (e: Exception) {
                fail(e)
                null
            }
            shownAt = now()
            _state.update { it.copy(session = it.session?.rate(rating, result)) }
            if (_state.value.session?.phase == SessionPhase.DONE) refresh()
        }
    }

    /** "Got it" on the new item; a deck card (with an id) is scheduled as a first Good review. */
    fun finishNew() {
        val s = _state.value.session ?: return
        val id = s.newItem?.id
        val a = api()
        scope.launch {
            val result = if (id != null) runCatching { review(a, null, id, 3, LearnLogic.seconds(shownAt, now())) }.getOrNull() else null
            _state.update { it.copy(session = it.session?.finishNew(result)) }
            refresh()
        }
    }

    fun endSession() {
        _state.update { it.copy(session = null) }
        refresh()
    }

    /** Sends only the changed fields; the server's answer becomes the new settings. */
    fun saveSettings(new: LearnSettings) {
        val a = api() ?: return
        val old = _state.value.settings ?: return
        val patch = LearnLogic.settingsPatch(old, new)
        if (patch.length() == 0) return
        _state.update { it.copy(settings = new) } // optimistic
        scope.launch {
            try {
                val saved = a.learnSettings(patch)
                _state.update { it.copy(settings = saved) }
            } catch (e: Exception) {
                _state.update { it.copy(settings = old) }
                fail(e)
            }
        }
    }

    private var vocabJob: Job? = null

    /** Loads the first page ([append] false) or the next one of the vocabulary list for the current filters. */
    fun loadVocab(append: Boolean = false, debounceMs: Long = 0) {
        val a = api() ?: return
        val st = _state.value
        if (append && (st.vocabLoading || st.words.size >= (st.vocab?.total ?: 0))) return
        vocabJob?.cancel()
        _state.update { it.copy(vocabLoading = true) }
        vocabJob = scope.launch {
            try {
                if (debounceMs > 0) delay(debounceMs)
                val cur = _state.value
                val page = a.learnVocab(cur.query, cur.status, cur.source, if (append) cur.words.size else 0)
                _state.update { it.copy(vocab = page, words = if (append) it.words + page.cards else page.cards, vocabLoading = false, off = false, error = null) }
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(vocabLoading = false) }
                fail(e)
            }
        }
    }

    fun setQuery(q: String) {
        _state.update { it.copy(query = q) }
        loadVocab(debounceMs = 250)
    }

    fun setStatus(s: String?) {
        _state.update { it.copy(status = s) }
        loadVocab()
    }

    fun setSource(s: String?) {
        _state.update { it.copy(source = if (it.source == s) null else s) }
        loadVocab()
    }

    fun toggleSelect(id: Int) = _state.update { it.copy(selected = VocabLogic.toggle(it.selected, id)) }

    fun clearSelection() = _state.update { it.copy(selected = emptySet()) }

    /** "Diese üben": the chosen words become due now (server), then a session starts with them first. */
    fun practiceSelected() = practice(_state.value.selected)

    fun practice(ids: Set<Int>) {
        val a = api() ?: return
        if (ids.isEmpty()) return
        scope.launch {
            try {
                a.learnPractice(ids)
                val t = a.learnToday()
                _state.update { it.copy(today = t, selected = emptySet(), error = null) }
                startSession()
                loadVocab()
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun dismissError() = _state.update { it.copy(error = null) }

    fun clear() = _state.update { LearnUi() }

    companion object {
        const val KEY_TODAY = "learn/today"
        const val KEY_PROGRESS = "learn/progress"
        const val TTL_MS = 5 * 60_000L
    }
}
