package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.IdeaItem
import io.github.jarvis.companion.data.LearnedItem
import io.github.jarvis.companion.data.Note
import io.github.jarvis.companion.data.NotesLogic
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.QueuedOp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class NotesUi(
    val notes: List<Note> = emptyList(),
    /** Search results (notes and journal) while [query] is not blank. */
    val results: List<Note> = emptyList(),
    val journal: List<Note> = emptyList(),
    val ideas: List<IdeaItem> = emptyList(),
    val learned: List<LearnedItem> = emptyList(),
    val query: String = "",
    val tag: String = "",
    val loaded: Boolean = false,
    val error: String? = null,
)

/** Notes page state: list, search, pin, add, and the journal by date (`/notes*`, `/journal*`). */
class NotesController(private val scope: CoroutineScope, private val api: () -> Api?, private val cache: OfflineCache? = null) {
    private val _state = MutableStateFlow(NotesUi())
    val state: StateFlow<NotesUi> = _state

    init {
        showCached()
    }

    /** Notes added offline, still in the outbox. */
    private fun queuedNotes(): List<Note> =
        NotesLogic.pending(offline?.queued(QueuedOp.NOTE)?.map { it.text to it.ts }.orEmpty())

    private fun edited(notes: List<Note>): List<Note> =
        NotesLogic.applyEdits(notes, offline?.queued(QueuedOp.NOTE_EDIT)?.mapNotNull { runCatching { org.json.JSONObject(it.text) }.getOrNull() }.orEmpty())

    private fun queuedJson(kind: String) = offline?.queued(kind).orEmpty().mapNotNull { runCatching { it to org.json.JSONObject(it.text) }.getOrNull() }

    private fun withJournal(days: List<Note>) = NotesLogic.withJournal(days, queuedJson(QueuedOp.JOURNAL).map { it.second })

    private fun queuedIdeas() = queuedJson(QueuedOp.IDEA).map { (op, o) -> IdeaItem(op.id, o.optString("text"), "") }.reversed()

    /** The last notes and journal from the cache (no signal), with the queued notes on top. */
    private fun showCached() {
        val c = cache ?: return
        val notes = c.getJson(NOTES)?.let { NotesLogic.parseList(it.optJSONArray("notes")) } ?: return
        val journal = c.getJson(JOURNAL)?.let { NotesLogic.parseList(it.optJSONArray("notes")) }.orEmpty()
        val tag = _state.value.tag
        _state.update {
            it.copy(
                notes = queuedNotes() + edited(if (tag.isBlank()) notes else notes.filter { n -> tag in n.tags }),
                journal = withJournal(journal), loaded = true, error = null,
            )
        }
    }

    /** Set by the view model: a note added while the server is unreachable waits there. */
    var offline: OfflineController? = null
        set(v) {
            field = v
            v?.register(QueuedOp.NOTE_EDIT) { a, op -> sendEdit(a, op) }
            v?.register(QueuedOp.JOURNAL) { a, op -> org.json.JSONObject(op.text).let { a.journalPut(it.getString("day"), it.getString("text"), it.optString("base")) } }
            v?.register(QueuedOp.IDEA) { a, op -> a.ideaAdd(org.json.JSONObject(op.text).getString("text"), op.id); refreshIdeas() }
        }

    private suspend fun sendEdit(a: Api, op: QueuedOp) {
        val j = org.json.JSONObject(op.text)
        val id = j.getInt("id")
        try {
            when (j.getString("op")) {
                "pin" -> a.notePin(id, j.getBoolean("pinned"))
                "edit" -> a.noteEdit(id, j.getString("text"))
                "delete" -> a.noteDelete(id)
            }
        } catch (e: ApiException) {
            if (e.code != 404) throw e // 404: deleted elsewhere meanwhile
        }
    }

    /** Send an edit now; with no signal it waits in the outbox (one entry per note and kind, the latest wins). */
    private suspend fun sendOrQueue(a: Api, op: org.json.JSONObject) {
        val kind = op.getString("op")
        val id = "ne:$kind:${op.getInt("id")}"
        try {
            sendEdit(a, QueuedOp(id, QueuedOp.NOTE_EDIT, op.toString(), 0))
        } catch (e: Exception) {
            val q = offline
            if (q == null || !OfflineLogic.isOffline(e)) throw e
            q.submit(QueuedOp.NOTE_EDIT, id, op.toString())
        }
    }

    private fun editOp(kind: String, n: Note) = org.json.JSONObject().put("op", kind).put("id", n.id).put("title", n.text.take(40))

    private fun fail(e: Exception) = _state.update { it.copy(loaded = true, error = (e as? ApiException)?.message ?: e.message ?: "$e") }

    fun refresh() {
        val a = api() ?: return
        scope.launch {
            try {
                val tag = _state.value.tag
                val notes = a.notes(tag)
                val journal = a.journal()
                if (tag.isBlank()) cache?.put(NOTES, NotesLogic.listJson(notes))
                cache?.put(JOURNAL, NotesLogic.listJson(journal))
                _state.update { it.copy(notes = queuedNotes() + edited(notes), journal = withJournal(journal), loaded = true, error = null) }
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e) && cache?.get(NOTES) != null) showCached() else fail(e)
            }
        }
    }

    fun search(q: String) {
        _state.update { it.copy(query = q, results = if (q.isBlank()) emptyList() else it.results) }
        val a = api() ?: return
        if (q.isBlank()) return
        scope.launch {
            try {
                val r = a.notesSearch(q)
                if (_state.value.query == q) _state.update { it.copy(results = r, error = null) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun setTag(tag: String) {
        _state.update { it.copy(tag = if (it.tag == tag) "" else tag) }
        refresh()
    }

    fun add(text: String) {
        val a = api() ?: return
        if (text.isBlank()) return
        val id = OfflineLogic.newId()
        scope.launch {
            try {
                a.noteAdd(text.trim(), id)
                refresh()
            } catch (e: Exception) {
                val q = offline
                if (q != null && OfflineLogic.isOffline(e)) {
                    q.enqueue(QueuedOp.NOTE, text.trim(), id)
                    showCached()
                } else fail(e)
            }
        }
    }

    fun pin(n: Note) {
        val a = api() ?: return
        if (n.id < 0) return
        _state.update { it.copy(notes = NotesLogic.withPin(it.notes, n.id, !n.pinned)) }
        scope.launch {
            try {
                sendOrQueue(a, editOp("pin", n).put("pinned", !n.pinned))
            } catch (e: Exception) {
                fail(e)
                refresh()
            }
        }
    }

    fun edit(n: Note, text: String) {
        val a = api() ?: return
        if (text.isBlank() || n.id < 0) return
        val t = text.trim()
        _state.update { s -> s.copy(notes = s.notes.map { x -> if (x.id == n.id) x.copy(text = t) else x }, results = s.results.map { x -> if (x.id == n.id) x.copy(text = t) else x }) }
        scope.launch {
            try {
                sendOrQueue(a, editOp("edit", n).put("text", t))
                refresh()
            } catch (e: Exception) {
                fail(e)
                refresh()
            }
        }
    }

    fun delete(n: Note) {
        val a = api() ?: return
        if (n.id < 0) return
        _state.update { it.copy(notes = it.notes.filter { x -> x.id != n.id }, results = it.results.filter { x -> x.id != n.id }) }
        scope.launch {
            try {
                sendOrQueue(a, editOp("delete", n))
            } catch (e: Exception) {
                fail(e)
                refresh()
            }
        }
    }

    fun saveJournal(day: String, text: String) {
        val a = api() ?: return
        if (text.isBlank()) return
        scope.launch {
            val id = "jr:$day"
            // a line still waiting is replaced, but what it replaced on the server stays the same
            val base = queuedJson(QueuedOp.JOURNAL).firstOrNull { it.first.id == id }?.second?.optString("base")
                ?: _state.value.journal.firstOrNull { it.day == day }?.text.orEmpty()
            try {
                a.journalPut(day, text.trim(), base)
                offline?.drop(id) // an older line of today that was still waiting
                refresh()
            } catch (e: Exception) {
                val q = offline
                if (q != null && OfflineLogic.isOffline(e)) {
                    q.submit(QueuedOp.JOURNAL, id, org.json.JSONObject().put("day", day).put("text", text.trim()).put("base", base).toString())
                    _state.update { it.copy(journal = withJournal(it.journal), error = null) }
                } else fail(e)
            }
        }
    }

    /** Ideas inbox and "What Jarvis learned" (only called when the server reports the features). */
    fun refreshIdeas() {
        val a = api() ?: return
        scope.launch {
            try {
                val ideas = a.ideas()
                _state.update { it.copy(ideas = queuedIdeas() + ideas, error = null) }
            } catch (e: Exception) {
                _state.update { it.copy(ideas = (queuedIdeas() + it.ideas).distinctBy { i -> i.id }) }
                fail(e)
            }
        }
    }

    fun addIdea(text: String) {
        val a = api() ?: return
        if (text.isBlank()) return
        scope.launch {
            val id = OfflineLogic.newId()
            try {
                a.ideaAdd(text.trim(), id)
                refreshIdeas()
            } catch (e: Exception) {
                val q = offline
                if (q != null && OfflineLogic.isOffline(e)) {
                    q.submit(QueuedOp.IDEA, id, org.json.JSONObject().put("text", text.trim()).toString())
                    _state.update { it.copy(ideas = (queuedIdeas() + it.ideas).distinctBy { i -> i.id }) }
                } else fail(e)
            }
        }
    }

    fun deleteIdea(i: IdeaItem) {
        val a = api() ?: return
        _state.update { it.copy(ideas = it.ideas.filter { x -> x.id != i.id }) }
        if (queuedJson(QueuedOp.IDEA).any { it.first.id == i.id }) { offline?.drop(i.id); return } // never reached the server
        scope.launch {
            try {
                a.ideaDelete(i.id)
            } catch (e: Exception) {
                fail(e)
                refreshIdeas()
            }
        }
    }

    fun refreshLearned() {
        val a = api() ?: return
        scope.launch {
            try {
                _state.update { it.copy(learned = a.learned(), error = null) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun editLearned(i: LearnedItem, text: String) {
        val a = api() ?: return
        if (text.isBlank()) return
        scope.launch {
            try {
                a.learnedEdit(i.id, text.trim())
                refreshLearned()
            } catch (e: Exception) {
                fail(e)
                refreshLearned()
            }
        }
    }

    fun forgetLearned(i: LearnedItem) {
        val a = api() ?: return
        _state.update { it.copy(learned = it.learned.filter { x -> x.id != i.id }) }
        scope.launch {
            try {
                a.learnedForget(i.id)
            } catch (e: Exception) {
                fail(e)
                refreshLearned()
            }
        }
    }

    fun clear() = _state.update { NotesUi() }

    companion object {
        const val NOTES = "notes"
        const val JOURNAL = "journal"
    }
}
