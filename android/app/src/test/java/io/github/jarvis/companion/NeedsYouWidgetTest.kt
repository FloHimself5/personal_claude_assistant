package io.github.jarvis.companion

import io.github.jarvis.companion.data.AnswerProblem
import io.github.jarvis.companion.data.Button
import io.github.jarvis.companion.data.InboxAction
import io.github.jarvis.companion.data.InboxAnswer
import io.github.jarvis.companion.data.InboxItem
import io.github.jarvis.companion.data.AnswerOption
import io.github.jarvis.companion.data.LiveJob
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.Notice
import io.github.jarvis.companion.widget.AnswerButton
import io.github.jarvis.companion.widget.AskChoice
import io.github.jarvis.companion.widget.NeedsLook
import io.github.jarvis.companion.widget.NeedsYouLogic
import io.github.jarvis.companion.widget.OpenQuestion
import io.github.jarvis.companion.widget.QuestionLogic
import io.github.jarvis.companion.widget.QuestionUi
import io.github.jarvis.companion.widget.TalkLogic
import io.github.jarvis.companion.widget.TalkMode
import io.github.jarvis.companion.widget.TalkStart
import java.io.File
import java.time.ZoneOffset
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** "Needs you" widget and the question in the talk sheet. */
class NeedsYouWidgetTest {
    private val yesNo = InboxAnswer("approve_deny", "Allow", "Deny", listOf(AnswerOption("task", "Allow for this task")))

    private fun item(id: String, kind: String = "approval", title: String = "Move the dentist?", answer: InboxAnswer? = yesNo, ask: Boolean? = true, actions: List<InboxAction> = emptyList()) =
        InboxItem(id, kind, title, "body", actions, "chat", answer = answer, ask = ask)

    private val q = listOf(OpenQuestion("a", "Move the dentist?"), OpenQuestion("b", "Buy it?"))

    private fun face(all: List<OpenQuestion>?, later: Map<String, Long> = emptyMap(), text: Boolean = false, now: Long = 0) =
        NeedsYouLogic.face(all, later, text, now, S, ZoneOffset.UTC)

    @Test fun countsOnlyWhatWaitsForAnAnswer() {
        val items = listOf(
            item("a"), item("b", kind = "question", answer = InboxAnswer("text")), item("c", kind = "calendar"),
            item("info", kind = "other", ask = false), item("digest", kind = "digest", answer = InboxAnswer("open")),
            item("settle", kind = "money", answer = InboxAnswer("open")), // a chore, not a question
            item("old", kind = "question", answer = null, ask = null), // older server
        )
        assertEquals(listOf("a", "b", "c", "old"), NeedsYouLogic.waiting(items).map { it.id })
        assertEquals(listOf("a", "b", "c", "old"), NeedsYouLogic.decode(NeedsYouLogic.encode(items))!!.map { it.id })
        assertNull(NeedsYouLogic.decode("broken"))
        assertNull(NeedsYouLogic.decode(null))
    }

    @Test fun theQuestionItselfOnlyWhenAllowed() {
        val closed = face(q)
        assertTrue(closed.waiting)
        assertEquals("Jarvis has 2 questions", closed.headline)
        assertNull(closed.title)
        assertFalse(listOfNotNull(closed.headline, closed.more).any { "dentist" in it })
        assertEquals("Jarvis has a question", face(q.take(1)).headline)
        val open = face(q, text = true)
        assertEquals("Move the dentist?", open.title)
        assertEquals(S.get(R.string.w_more, 1), open.more)
        assertNull(face(q.take(1), text = true).more)
    }

    @Test fun calmWhenNothingIsOpen() {
        assertFalse(face(emptyList()).waiting)
        assertEquals("Nothing needs your answer", face(emptyList(), text = true).headline)
        assertFalse(face(null).waiting)
    }

    @Test fun laterHidesForOneHourButNotNewQuestions() {
        val hour = NeedsYouLogic.LATER_MS
        val later = NeedsYouLogic.putOff(q, emptyMap(), now = 0)
        val hidden = face(q, later, now = 1)
        assertFalse(hidden.waiting)
        assertEquals("Hidden until 01:00", hidden.headline)
        assertTrue(face(q, later, now = hour).waiting)
        assertEquals(hour, NeedsYouLogic.nextReturn(q, later, 1))
        val more = q + OpenQuestion("c", "New?")
        assertEquals("New?", face(more, later, text = true, now = 1).title)
        // putting the new one off does not extend the others, and old entries are dropped
        val second = NeedsYouLogic.putOff(more, later, now = 1000)
        assertEquals(mapOf("a" to hour, "b" to hour, "c" to hour + 1000), second)
        assertEquals(setOf("c"), NeedsYouLogic.putOff(listOf(OpenQuestion("c", "")), later, now = hour).keys)
        assertNull(NeedsYouLogic.nextReturn(emptyList(), later, 1)) // answered meanwhile
    }

    @Test fun buttonsFindTheirPlace() {
        assertEquals(NeedsLook(below = true, later = true, titleLines = 3), NeedsYouLogic.look(360, 170, 1f, title = true))
        assertTrue(NeedsYouLogic.look(360, 95, 1f, title = false).below)
        val low = NeedsYouLogic.look(360, 95, 1f, title = true)
        assertTrue(!low.below && low.later)
        assertFalse("narrow and low: only View", NeedsYouLogic.look(200, 60, 1f, title = false).later)
        assertFalse(NeedsYouLogic.look(360, 95, 2f, title = false).below)
    }

    @Test fun eventsThatMatter() {
        fun msg(role: String = "assistant", text: String = "x", kind: String = "", inbox: String = "", buttons: List<Button> = emptyList()) =
            Message(id = "1", role = role, text = text, created = 0.0, actions = buttons, notice = Notice(kind = kind, inboxId = inbox))
        assertTrue(NeedsYouLogic.concerns(msg(kind = "needs_you")))
        assertTrue(NeedsYouLogic.concerns(msg(inbox = "job:1")))
        assertTrue(NeedsYouLogic.concerns(msg(buttons = listOf(Button("Allow", "allow", "")))))
        assertFalse(NeedsYouLogic.concerns(msg()))
        assertFalse(NeedsYouLogic.concerns(msg(role = "user", kind = "needs_you")))
        assertFalse("still streaming", NeedsYouLogic.concerns(msg(kind = "needs_you", text = "x▌")))
    }

    @Test fun jobsThatStartOrStopWaiting() {
        fun job(status: String) = LiveJob("j1", "mail", "", "", status, 0, 0, 0, "", "", "", emptyList())
        val known = listOf(OpenQuestion("job:j1", ""))
        assertTrue(NeedsYouLogic.concerns(job("waiting"), emptyList()))
        assertFalse(NeedsYouLogic.concerns(job("waiting"), known))
        assertTrue(NeedsYouLogic.concerns(job("running"), known))
        assertFalse(NeedsYouLogic.concerns(job("running"), emptyList()))
    }

    @Test fun answerButtonsAsInTheInbox() {
        val b = QuestionLogic.buttons(item("a"))
        assertEquals(listOf("approve", "deny", "option"), b.map { it.kind })
        assertEquals(listOf("Allow", "Deny", "Allow for this task"), b.map { it.label })
        assertEquals("task", b.last().id)
        val pick = QuestionLogic.buttons(item("a", answer = InboxAnswer("options", options = listOf(AnswerOption("1", "Merge"), AnswerOption("2", "Skip")))))
        assertEquals(listOf("1", "2"), pick.map { it.id })
        val text = item("a", answer = InboxAnswer("text"))
        assertTrue(QuestionLogic.wantsText(text) && QuestionLogic.buttons(text).isEmpty())
        val old = QuestionLogic.buttons(item("a", answer = null, actions = listOf(InboxAction("Yes", "y", "12"))))
        assertEquals(AnswerButton.CARD, old.single().kind)
        assertEquals("12", old.single().messageId)
    }

    @Test fun oneQuestionAfterTheOther() {
        val items = listOf(item("a"), item("b"), item("info", ask = false))
        // "a" was put off: the sheet starts with what the widget shows
        assertEquals(listOf("b", "a"), QuestionLogic.order(items, mapOf("a" to 50L), now = 10).map { it.id })
        val ui = QuestionLogic.loaded(QuestionUi(closed = false, loading = true), items.take(2))
        assertEquals("a", ui.item?.id)
        assertEquals("b", QuestionLogic.next(ui).item?.id)
        assertEquals("a", QuestionLogic.next(QuestionLogic.next(ui)).item?.id)
        val one = QuestionLogic.without(QuestionLogic.next(ui), items[1])
        assertEquals("a", one.item?.id)
        assertFalse(one.closed)
        assertTrue(QuestionLogic.without(one, items[0]).closed)
        // it was gone already: say so instead of just closing
        val gone = QuestionLogic.without(one, items[0], AnswerProblem.EXPIRED)
        assertFalse(gone.closed)
        assertEquals(AnswerProblem.EXPIRED, gone.problem)
        assertTrue(QuestionLogic.loaded(ui, emptyList()).closed)
    }

    @Test fun theSameApprovalDoesNotStayOpenInTheTalkWidget() {
        val choice = AskChoice("12", emptyList(), blocking = true)
        assertTrue(QuestionLogic.same(choice, item("msg:12")))
        assertTrue(QuestionLogic.same(choice, item("job:1", actions = listOf(InboxAction("Allow", "a", "12")))))
        assertFalse(QuestionLogic.same(choice, item("msg:13")))
        assertFalse(QuestionLogic.same(null, item("msg:12")))
    }

    @Test fun theSheetOpensWithoutMicrophoneOrCallCheck() {
        assertEquals(TalkStart.QUESTION, TalkLogic.start(TalkMode.QUESTION, paired = true, micGranted = false, inCall = true))
        assertEquals(TalkStart.UNPAIRED, TalkLogic.start(TalkMode.QUESTION, paired = false, micGranted = true, inCall = false))
    }

    /** The widget may open and hide, never answer; and it stays off the lock screen. */
    @Test fun neverAnswersFromTheHomeScreen() {
        fun file(p: String) = listOf("src/main/$p", "app/src/main/$p").map(::File).first { it.exists() }.readText()
        val src = file("java/io/github/jarvis/companion/widget/NeedsYouWidget.kt")
        listOf("inboxAnswer", "homeAction", ".action(").forEach { assertFalse(it, it in src) }
        assertTrue("not_keyguard" in file("res/xml-v36/widget_needs.xml"))
    }
}
