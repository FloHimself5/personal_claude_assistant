package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.PaperDeadlineItem
import io.github.jarvis.companion.data.PaperDraft
import io.github.jarvis.companion.data.PaperFields
import io.github.jarvis.companion.data.PaperLetter
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.File

data class PaperworkUi(
    val drafts: List<PaperDraft> = emptyList(),
    val deadlines: List<PaperDeadlineItem> = emptyList(),
    val letters: List<PaperLetter> = emptyList(),
    val query: String = "",
    val loading: Boolean = false,
    /** Uploading a scan / waiting for the server to read it. */
    val reading: Boolean = false,
    /** The draft in the review sheet (editable fields, Save / Discard). */
    val review: PaperDraft? = null,
    val saving: Boolean = false,
    /** A confident scan filed itself: the confirmation line with Undo (unfile) instead of the review form. */
    val filed: PaperLetter? = null,
    val error: String? = null,
    val toast: String? = null,
)

/** Paperwork page (`/paperwork/...`, `features.paperwork`): scan → review → file, deadlines and the letter archive. */
class PaperworkController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val onChanged: () -> Unit = {},
) {
    private val _state = MutableStateFlow(PaperworkUi())
    val state: StateFlow<PaperworkUi> = _state

    fun refresh() {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val drafts = a.paperworkDrafts()
                val deadlines = a.paperworkDeadlines()
                val letters = a.paperworkLetters(_state.value.query)
                _state.update { it.copy(drafts = drafts, deadlines = deadlines, letters = letters, loading = false) }
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, error = e.message ?: "$e") }
            }
        }
    }

    fun search(q: String) {
        _state.update { it.copy(query = q) }
        val a = api() ?: return
        scope.launch {
            try {
                val letters = a.paperworkLetters(q)
                if (_state.value.query == q) _state.update { it.copy(letters = letters) }
            } catch (_: Exception) {
            }
        }
    }

    /** Set by the app: queues a scan for the WorkManager upload queue; true when it was queued. */
    var queueScan: ((List<File>) -> Boolean)? = null

    /** Upload a scan (PDF and/or page JPEGs; temp files, deleted when the server answered) and open its review. */
    fun scan(files: List<File>) {
        val a = api() ?: return files.forEach { it.delete() }
        if (files.isEmpty()) return
        _state.update { it.copy(reading = true, error = null) }
        scope.launch {
            try {
                val r = a.paperworkScan(files)
                val d = r.draft
                if (r.filed) {
                    _state.update { it.copy(reading = false, filed = r.letter, error = null) }
                    onChanged()
                    refresh()
                } else {
                    _state.update { it.copy(reading = false, review = d, filed = null, drafts = listOf(d) + it.drafts.filter { x -> x.id != d.id }) }
                    onChanged()
                }
            } catch (e: Exception) {
                // no connection: the scan goes to the durable upload queue (copied before the temp files are deleted)
                val queued = io.github.jarvis.companion.data.OfflineLogic.isOffline(e) && queueScan?.invoke(files) == true
                _state.update { it.copy(reading = false, error = if (queued) null else e.message ?: "$e") }
            } finally {
                files.forEach { it.delete() }
            }
        }
    }

    /** Undo of an auto-filed scan: back to the confirm queue, its review form opens. */
    fun unfile() {
        val letter = _state.value.filed ?: return
        val a = api() ?: return
        _state.update { it.copy(filed = null) }
        scope.launch {
            try {
                val d = a.paperworkUnfile(letter.id)
                _state.update { it.copy(review = d, drafts = listOf(d) + it.drafts.filter { x -> x.id != d.id }) }
                onChanged()
                refresh()
            } catch (e: Exception) {
                _state.update { it.copy(error = e.message ?: "$e") }
            }
        }
    }

    fun filedShown() = _state.update { it.copy(filed = null) }

    fun openReview(d: PaperDraft) = _state.update { it.copy(review = d, error = null) }

    fun closeReview() = _state.update { it.copy(review = null) }

    fun toastShown() = _state.update { it.copy(toast = null) }

    fun errorShown() = _state.update { it.copy(error = null) }

    fun save(fields: PaperFields, savedText: String) {
        val d = _state.value.review ?: return
        val a = api() ?: return
        _state.update { it.copy(saving = true) }
        scope.launch {
            try {
                val letter = a.paperworkSave(d.id, fields)
                _state.update { s -> s.copy(saving = false, review = null, drafts = s.drafts.filter { it.id != d.id }, toast = "$savedText ${letter.path}") }
                onChanged()
                refresh()
            } catch (e: Exception) {
                _state.update { it.copy(saving = false, error = e.message ?: "$e") }
            }
        }
    }

    fun discard() {
        val d = _state.value.review ?: return
        val a = api() ?: return
        _state.update { s -> s.copy(review = null, drafts = s.drafts.filter { it.id != d.id }) }
        scope.launch {
            try {
                a.paperworkDiscard(d.id)
                onChanged()
            } catch (e: Exception) {
                _state.update { it.copy(error = e.message ?: "$e") }
            }
        }
    }

    fun done(letter: PaperLetter) {
        val a = api() ?: return
        scope.launch {
            try {
                a.paperworkDone(letter.id)
                onChanged()
                refresh()
            } catch (e: Exception) {
                _state.update { it.copy(error = e.message ?: "$e") }
            }
        }
    }
}
