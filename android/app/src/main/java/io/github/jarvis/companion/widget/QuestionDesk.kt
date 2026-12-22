package io.github.jarvis.companion.widget

import android.app.Application
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.AnswerProblem
import io.github.jarvis.companion.data.InboxItem
import io.github.jarvis.companion.data.InboxLogic
import io.github.jarvis.companion.location.Uploader
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.util.UUID

/** One answer button. [kind] is what `POST /inbox/<id>/answer` takes, or [CARD] for a chat card's own button (older servers). */
data class AnswerButton(val label: String, val fallback: Int, val kind: String, val id: String? = null, val messageId: String = "", val strong: Boolean = false) {
    companion object {
        const val CARD = "card"
    }
}

/** The open questions in the sheet. [closed]: the sheet is the normal talk sheet (again). */
data class QuestionUi(
    val closed: Boolean = true,
    val loading: Boolean = false,
    val items: List<InboxItem> = emptyList(),
    val at: Int = 0,
    val busy: Boolean = false,
    val problem: AnswerProblem? = null,
) {
    val item: InboxItem? get() = items.getOrNull(at)
}

/** Rules for questions in the talk sheet (pure, unit tested). */
object QuestionLogic {
    fun buttons(item: InboxItem): List<AnswerButton> {
        val a = item.answer
        val card = item.actions.mapIndexed { i, b -> AnswerButton(b.label, R.string.inbox_open, AnswerButton.CARD, b.actionId, b.messageId, strong = i == 0) }
        return when (a?.kind) {
            null, "open" -> card
            "approve_deny" -> listOf(
                AnswerButton(a.approveLabel, R.string.inbox_approve, "approve", strong = true),
                AnswerButton(a.denyLabel, R.string.inbox_deny, "deny"),
            ) + a.options.map { AnswerButton(it.label, R.string.inbox_open, "option", it.id) }
            "options" -> a.options.map { AnswerButton(it.label, R.string.inbox_open, "option", it.id) }
            else -> emptyList() // "text": the sheet shows a field
        }
    }

    fun wantsText(item: InboxItem) = item.answer?.kind == "text"

    /** The question the widget showed comes first; the ones put off follow. */
    fun order(items: List<InboxItem>, later: Map<String, Long>, now: Long): List<InboxItem> =
        NeedsYouLogic.waiting(items).sortedBy { (later[it.id] ?: 0) > now } // stable: the server's order otherwise

    /** The list was loaded. Nothing open any more: back to the talk sheet. */
    fun loaded(ui: QuestionUi, items: List<InboxItem>): QuestionUi =
        ui.copy(closed = items.isEmpty(), loading = false, items = items, at = 0, problem = null)

    /** [item] was answered (or turned out to be gone): the next one, or the talk sheet. */
    fun without(ui: QuestionUi, item: InboxItem, problem: AnswerProblem? = null): QuestionUi {
        val left = InboxLogic.without(ui.items, item)
        return ui.copy(closed = ui.closed || (left.isEmpty() && problem == null), items = left, at = if (left.isEmpty()) 0 else ui.at % left.size, busy = false, problem = problem)
    }

    fun next(ui: QuestionUi): QuestionUi = if (ui.items.size < 2 || ui.busy) ui else ui.copy(at = (ui.at + 1) % ui.items.size, problem = null)

    fun problemRes(p: AnswerProblem): Int = when (p) {
        AnswerProblem.OFFLINE -> R.string.inbox_answer_offline
        AnswerProblem.ALREADY -> R.string.inbox_answer_already
        AnswerProblem.EXPIRED -> R.string.inbox_answer_expired
        AnswerProblem.GONE -> R.string.inbox_answer_gone
        AnswerProblem.FAILED -> R.string.inbox_answer_failed
    }

    /** Whether the talk sheet's own open approval is this very question, so that it must not stay behind as open. */
    fun same(choice: AskChoice?, item: InboxItem): Boolean =
        choice != null && (item.id == "msg:${choice.messageId}" || item.actions.any { it.messageId == choice.messageId })
}

/** Loads the open questions and answers them, exactly as the app's inbox does (`GET /inbox`, `POST /inbox/<id>/answer`). */
class QuestionDesk(private val app: Application, private val scope: CoroutineScope) {
    private val _ui = MutableStateFlow(QuestionUi())
    val ui: StateFlow<QuestionUi> = _ui
    private val clientIds = HashMap<String, String>()

    /** [onEmpty] runs when nothing is open any more (answered elsewhere meanwhile). */
    fun open(onEmpty: () -> Unit = {}) {
        val api = Uploader.api(app) ?: return
        _ui.value = QuestionUi(closed = false, loading = true)
        scope.launch {
            try {
                val all = api.inbox()
                val items = QuestionLogic.order(all, NeedsYou.laterMap(app), System.currentTimeMillis())
                _ui.update { if (it.closed) it else QuestionLogic.loaded(it, items) }
                NeedsYou.show(app, all)
                if (items.isEmpty()) onEmpty()
            } catch (e: Exception) {
                _ui.update { it.copy(loading = false, problem = InboxLogic.problem(e)) }
            }
        }
    }

    fun close() = _ui.update { QuestionUi() }

    fun next() = _ui.update(QuestionLogic::next)

    /** [onDone] gets the button or text that went through. */
    fun answer(item: InboxItem, b: AnswerButton?, text: String? = null, onDone: () -> Unit) {
        val api = Uploader.api(app) ?: return
        if (_ui.value.busy) return
        _ui.update { it.copy(busy = true, problem = null) }
        // the same answer again after a lost connection keeps its id, so the server never acts twice
        val cid = clientIds.getOrPut("${item.id}|${b?.kind}|${b?.id}|$text") { UUID.randomUUID().toString() }
        NeedsYou.scope.launch { // not the sheet's scope: closing it must not cut an answer off
            try {
                when {
                    b == null -> api.inboxAnswer(item.id, InboxLogic.answerBody("text", cid, text = text))
                    b.kind == AnswerButton.CARD -> api.action(b.messageId, b.id.orEmpty())
                    else -> api.inboxAnswer(item.id, InboxLogic.answerBody(b.kind, cid, optionId = b.id))
                }
                gone(item)
                _ui.update { QuestionLogic.without(it, item) }
                onDone()
            } catch (e: Exception) {
                val p = InboxLogic.problem(e)
                if (InboxLogic.keepsItem(p)) _ui.update { it.copy(busy = false, problem = p) } else {
                    gone(item)
                    _ui.update { QuestionLogic.without(it, item, p) }
                }
            }
        }
    }

    /** The question is off the table: the widget and the talk widget's "needs your answer" follow without waiting for an event. */
    private suspend fun gone(item: InboxItem) {
        val store = WidgetStore.get(app)
        val left = NeedsYou.known(app).orEmpty().filterNot { it.id == item.id }
        val json = org.json.JSONArray(left.map { JSONObject().put("id", it.id).put("title", it.title) })
        store.saveFeed(NeedsYou.FEED, JSONObject().put("items", json).toString())
        NeedsYou.redraw(app)
        if (QuestionLogic.same(AskStore.load(app).choice, item)) AskStore.update(app) { AskState() }
    }
}
