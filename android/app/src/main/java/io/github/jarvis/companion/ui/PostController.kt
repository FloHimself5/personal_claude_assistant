package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.MailDraft
import io.github.jarvis.companion.data.MailDraftStore
import io.github.jarvis.companion.data.MailItem
import io.github.jarvis.companion.data.MailLogic
import io.github.jarvis.companion.data.MailSettings
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OpSender
import io.github.jarvis.companion.data.QueuedOp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

data class PostUi(
    val mails: List<MailItem> = emptyList(),
    val counts: Map<String, Int> = emptyMap(),
    val settings: MailSettings = MailSettings(),
    val tab: String = MailLogic.REPLY,
    val loaded: Boolean = false,
    val syncing: Boolean = false,
    val error: String? = null,
    /** The open mail (detail), its text (fetched on open, not stored) and the summary state. */
    val open: MailItem? = null,
    val body: String = "",
    val summarizing: Boolean = false,
    val redacted: String = "",
    /** Draft editor: Jarvis drafts, the user edits; Send needs [reviewed]. */
    val draft: MailDraft? = null,
    /** The draft as Jarvis delivered it; back asks before dropping edits that differ from it. */
    val draftOriginal: MailDraft? = null,
    val drafting: Boolean = false,
    val reviewed: Boolean = false,
    /** The open draft was prepared ahead by Jarvis (stored on the server; "Discard draft" deletes it there). */
    val prepared: Boolean = false,
    /** Bulk mails the user unticked (kept when "archive all" runs). */
    val kept: Set<Int> = emptySet(),
    val markRead: Boolean = true,
    /** One-click unsubscribe waiting for the confirm dialog. */
    val confirmUnsub: MailItem? = null,
    /** A URL for the screen to open once (mailto: draft, unsubscribe link). */
    val openUrl: String? = null,
    val toast: String? = null,
    /** The reply handed to the mail app: "Sent?" is asked when the user is back; until yes the mail stays. */
    val askSent: MailItem? = null,
    /** Changed replies that are not sent yet, by mail id (kept sealed on the phone, see [MailDraftStore]). */
    val unsent: Map<Int, MailDraft> = emptyMap(),
    /** No connection: the list is the one read at [asOf] since the app started (0 = none; mail is never kept on the phone). */
    val offline: Boolean = false,
    val asOf: Long = 0,
) {
    /** The draft goes to the mail app: nothing leaves the list and the draft stays open. */
    fun handedOver(m: MailItem, url: String) = copy(openUrl = url, askSent = m, error = null)

    /** Not sent yet, or no mail app opened: back in the draft with everything typed. */
    fun notSent(error: String? = null) = copy(askSent = null, error = error)

    /** Confirmed as sent (and stored on the server): now the mail leaves the list. */
    fun sent(id: Int): PostUi {
        val left = MailLogic.without(mails, setOf(id))
        return copy(askSent = null, open = null, draft = null, draftOriginal = null, prepared = false, reviewed = false, mails = left, counts = MailLogic.counts(left))
    }
}

/** Post tab (`/mail*`): three sections with counts, detail with summary, draft editor, bulk archive, unsubscribe helper. */
class PostController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val drafts: MailDraftStore? = null,
    private val onChanged: () -> Unit = {},
) {
    private val _state = MutableStateFlow(PostUi(unsent = drafts?.all().orEmpty()))
    val state: StateFlow<PostUi> = _state

    private fun fail(e: Exception) = _state.update {
        it.copy(loaded = it.loaded || !OfflineLogic.isOffline(e), syncing = false, summarizing = false, drafting = false, error = (e as? ApiException)?.message ?: e.message ?: "$e")
    }

    private fun run(block: suspend (Api) -> Unit) {
        val a = api() ?: return
        scope.launch {
            try {
                block(a)
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun refresh() = run { a -> orOffline { load(a) } }

    /** A read without a connection is no error and no empty list: the page says how old it is, or that it was never loaded. */
    private suspend fun orOffline(read: suspend () -> Unit) {
        try {
            read()
        } catch (e: Exception) {
            if (!OfflineLogic.isOffline(e)) throw e
            _state.update { it.copy(offline = true, syncing = false, error = null) }
        }
    }

    /** Counts the reads: an older answer must not replace a newer one (archived mails would flash back). */
    private var reads = 0

    private suspend fun load(a: Api) {
        val n = ++reads
        val o = a.mail()
        if (n != reads) return
        val gone = leaving()
        val mails = MailLogic.without(o.mails, gone)
        _state.update {
            it.copy(
                mails = mails, counts = if (gone.isEmpty()) o.counts else MailLogic.counts(mails), settings = o.settings, loaded = true, error = null, offline = false, asOf = System.currentTimeMillis(),
                markRead = if (it.loaded) it.markRead else o.settings.markReadOnArchive,
            )
        }
    }

    fun sync() {
        _state.update { it.copy(syncing = true) }
        run { a ->
            orOffline {
                a.mailSync()
                _state.update { it.copy(syncing = false) }
                refresh()
                onChanged()
            }
        }
    }

    /** Today's "Reply now": the reply section with the first mail that needs an answer opened. */
    fun replyNow() {
        val m = MailLogic.replyNow(_state.value.mails)
        _state.update { it.copy(tab = MailLogic.REPLY) }
        if (m != null) open(m)
    }

    fun selectTab(tab: String) = _state.update { it.copy(tab = tab) }

    /** Keeps what the user changed in the open draft; called shortly after typing and when the app is left. */
    fun keepEdits() {
        saving?.cancel()
        val st = _state.value
        val id = st.open?.id ?: return
        val d = st.draft ?: return
        if (MailLogic.shouldConfirmDiscard(d, st.draftOriginal)) drafts?.put(id, d) else drafts?.remove(id)
        showUnsent()
    }

    private var saving: kotlinx.coroutines.Job? = null

    private fun keepSoon() {
        saving?.cancel()
        saving = scope.launch {
            kotlinx.coroutines.delay(KEEP_MS)
            keepEdits()
        }
    }

    private fun showUnsent() = _state.update { it.copy(unsent = drafts?.all().orEmpty()) }

    private fun forgetEdits(id: Int) {
        saving?.cancel()
        drafts?.remove(id)
        showUnsent()
    }

    /** Back into a kept reply; works without a connection too (the mail itself then stays unread by the phone). */
    fun resume(id: Int) {
        val d = _state.value.unsent[id] ?: return
        val m = _state.value.mails.firstOrNull { it.id == id } ?: _state.value.open?.takeIf { it.id == id }
            ?: MailItem(id, MailLogic.REPLY, "", d.to, d.to, d.subject, "", false, "", null)
        if (_state.value.open?.id != id) open(m)
        _state.update { it.copy(draft = d, draftOriginal = null, reviewed = false) }
    }

    /** Leaves the editor but keeps the reply for later. */
    fun putAside() {
        keepEdits()
        _state.update { it.copy(draft = null, reviewed = false) }
    }

    fun open(m: MailItem) {
        keepEdits()
        _state.update { it.copy(open = m, body = "", redacted = "", draft = null, prepared = false, reviewed = false, error = null) }
        run { a ->
            val (mail, body, prepared) = a.mailDetail(m.id)
            _state.update {
                when {
                    it.open?.id != m.id -> it // closed or another mail opened meanwhile
                    it.draft != null -> it.copy(open = mail, body = body, prepared = prepared != null) // already writing: hands off
                    else -> it.copy(open = mail, body = body, draft = prepared?.let { p -> it.unsent[m.id] ?: p }, draftOriginal = prepared, prepared = prepared != null, reviewed = false)
                }
            }
            if (_state.value.settings.summaries && mail.summary.isBlank()) summarize()
        }
    }

    /** Back to the list; a draft with own words waits there as unsent. */
    fun leave() {
        keepEdits()
        close()
    }

    fun close() = _state.update { it.copy(open = null, body = "", draft = null, prepared = false, reviewed = false, redacted = "") }

    /** Summary on demand: one redacted Claude call for this mail. */
    fun summarize() {
        val m = _state.value.open ?: return
        _state.update { it.copy(summarizing = true) }
        run { a ->
            val (summary, redacted) = a.mailSummary(m.id)
            _state.update {
                it.copy(
                    summarizing = false, redacted = redacted,
                    open = it.open?.copy(summary = summary), mails = MailLogic.withSummary(it.mails, m.id, summary),
                )
            }
        }
    }

    /** Asks Jarvis for a draft ([hint]: "", shorter, formal, rewrite); editing resets the review tick. */
    fun draft(hint: String = "") {
        val m = _state.value.open ?: return
        val current = _state.value.draft?.body.orEmpty()
        keepEdits()
        _state.update { it.copy(drafting = true, reviewed = false) }
        run { a ->
            val (d, redacted) = a.mailDraft(m.id, hint, current)
            if (_state.value.open?.id != m.id) return@run _state.update { it.copy(drafting = false) } // another mail is open now
            // a rewrite of the user's own text is still the user's: it stays kept, and leaving it asks first
            val own = m.id in _state.value.unsent
            _state.update { it.copy(drafting = false, draft = d, draftOriginal = if (own) null else d, redacted = redacted, reviewed = false) }
            if (own) keepEdits()
        }
    }

    fun editDraft(body: String) {
        _state.update { st -> st.draft?.let { st.copy(draft = it.copy(body = body), reviewed = false) } ?: st }
        keepSoon()
    }

    fun editSubject(subject: String) {
        _state.update { st -> st.draft?.let { st.copy(draft = it.copy(subject = subject), reviewed = false) } ?: st }
        keepSoon()
    }

    fun setReviewed(on: Boolean) = _state.update { it.copy(reviewed = on) }

    /** Back from the editor; a prepared draft stays on the server and comes back when the mail is opened again. */
    fun discardDraft() {
        _state.value.open?.let { forgetEdits(it.id) }
        _state.update { it.copy(draft = null, reviewed = false) }
    }

    /** "Discard draft": drops it for good (also on the server when Jarvis prepared it). */
    fun deleteDraft() {
        val st = _state.value
        val m = st.open ?: return
        forgetEdits(m.id)
        _state.update { it.copy(draft = null, prepared = false, reviewed = false) }
        if (st.prepared) run { a -> a.mailDraftDiscard(m.id) }
    }

    /** Never automatic: only with the review tick; the phone's mail app does the actual sending. */
    fun send() {
        val st = _state.value
        val m = st.open ?: return
        val d = st.draft ?: return
        if (!MailLogic.canSend(st.reviewed, d)) return
        keepEdits() // the mail app comes to the front: Android may close this one
        run { a ->
            val url = a.mailSend(m.id, d, reviewed = true)
            _state.update { it.handedOver(m, url) }
        }
    }

    /** The answer to "Sent?". Yes is stored on the server first; if that fails the mail stays and the error shows. */
    fun confirmSent(yes: Boolean) {
        val m = _state.value.askSent ?: return
        _state.update { it.notSent() }
        if (!yes) return
        run { a ->
            a.mailPatch(m.id, JSONObject().put("replied", true))
            forgetEdits(m.id)
            _state.update { it.sent(m.id) }
            onChanged()
        }
    }

    /** The phone has no app for the link in [PostUi.openUrl]. */
    fun openFailed(message: String) = _state.update { it.notSent(message) }

    fun toggleKeep(id: Int) = _state.update { it.copy(kept = MailLogic.toggle(it.kept, id)) }

    fun setMarkRead(on: Boolean) = _state.update { it.copy(markRead = on) }

    fun archiveBulk() {
        val st = _state.value
        val ids = MailLogic.bulkToArchive(st.mails, st.kept)
        if (ids.isEmpty()) return
        archive(ids)
    }

    /** The shared outbox; set by the view model (registers the archive sender). Only mail ids go in, never content. */
    var offline: OfflineController? = null
        set(v) {
            field = v
            v?.register(QueuedOp.MAIL_ARCHIVE) { a, op -> sendArchive(a, op) }
        }

    /** Mails archived on this phone that the server does not know about yet (a refused one is back on the list). */
    private fun leaving(): Set<Int> = offline?.queued(QueuedOp.MAIL_ARCHIVE).orEmpty().filter { !it.failed }
        .flatMap { op -> JSONObject(op.text).optJSONArray("ids")?.let { a -> (0 until a.length()).map(a::getInt) }.orEmpty() }.toSet()

    private suspend fun sendArchive(a: Api, op: QueuedOp) {
        try {
            OpSender.send(a, op)
        } catch (e: Exception) {
            if (e is ApiException && OfflineLogic.verdict(e) == OfflineLogic.Verdict.REFUSED) scope.launch { runCatching { load(a) }; fail(e) } // the mails come back, with the reason
            throw e
        }
        refresh()
        onChanged()
    }

    private val _undo = MutableSharedFlow<Undo>(extraBufferCapacity = 4)

    /** Emits after each archive (one mail or all advertising) so the page can offer Undo. */
    val undo: SharedFlow<Undo> = _undo

    /** The mails leave the list at once; the mail server hears of it after the undo time. */
    fun archive(ids: List<Int>) {
        val q = offline ?: return
        keepEdits()
        val key = "ma:" + OfflineLogic.newId()
        val gone = _state.value.mails.filter { it.id in ids }
        q.submitHeld(QueuedOp.MAIL_ARCHIVE, key, JSONObject().put("ids", JSONArray(ids)).put("mark_read", _state.value.markRead).toString())
        _state.update {
            val mails = MailLogic.without(it.mails, ids.toSet())
            it.copy(mails = mails, counts = MailLogic.counts(mails), kept = it.kept - ids.toSet(), open = if (it.open?.id in ids) null else it.open)
        }
        _undo.tryEmit(Undo(ids.size) {
            if (q.takeBack(key)) _state.update {
                val mails = (it.mails + gone).distinctBy { m -> m.id }
                it.copy(mails = mails, counts = MailLogic.counts(mails))
            } else refresh()
        })
    }

    fun done(m: MailItem) = run { a ->
        a.mailPatch(m.id, JSONObject().put("done", true))
        _state.update {
            val mails = MailLogic.without(it.mails, setOf(m.id))
            it.copy(mails = mails, counts = MailLogic.counts(mails), open = null)
        }
        onChanged()
    }

    fun move(m: MailItem, category: String) = run { a ->
        val updated = a.mailPatch(m.id, JSONObject().put("category", category))
        _state.update {
            val mails = MailLogic.recategorized(it.mails, m.id, updated.category)
            it.copy(mails = mails, counts = MailLogic.counts(mails), open = it.open?.let { o -> if (o.id == m.id) updated else o })
        }
        onChanged()
    }

    /** mailto / link: open on the phone; one-click: ask first ([confirmUnsubscribe]). */
    fun unsubscribe(m: MailItem) {
        val u = m.unsubscribe ?: return
        if (MailLogic.needsConfirm(u)) _state.update { it.copy(confirmUnsub = m) } else _state.update { it.copy(openUrl = u.url) }
    }

    fun confirmUnsubscribe(yes: Boolean) {
        val m = _state.value.confirmUnsub ?: return
        _state.update { it.copy(confirmUnsub = null) }
        if (!yes) return
        run { a ->
            val o = a.mailUnsubscribe(m.id, confirm = true)
            _state.update { it.copy(toast = if (o.optBoolean("done")) "unsubscribed" else (o.optString("error").ifBlank { "failed" })) }
        }
    }

    fun urlOpened() = _state.update { it.copy(openUrl = null) }

    fun toastShown() = _state.update { it.copy(toast = null) }

    /** [keepDrafts]: the unsent replies stay (unpaired, and it may be the same person who pairs again). */
    fun clear(keepDrafts: Boolean = false) {
        saving?.cancel()
        if (!keepDrafts) drafts?.clear()
        _state.update { PostUi(unsent = drafts?.all().orEmpty()) }
    }

    private companion object {
        /** Pause in typing after which the draft is written. */
        const val KEEP_MS = 500L
    }
}
