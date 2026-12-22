package io.github.jarvis.companion

import io.github.jarvis.companion.data.Card
import io.github.jarvis.companion.data.InboxAnswer
import io.github.jarvis.companion.data.InboxItem
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.Notice
import io.github.jarvis.companion.data.NoticeJob
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.Sections
import io.github.jarvis.companion.ui.front.ExchangeState
import io.github.jarvis.companion.ui.front.OrbAct
import io.github.jarvis.companion.ui.front.OrbTouch
import io.github.jarvis.companion.ui.front.TalkLogic
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The orb at the side: tap, hold and slide; the question and its answer; open questions. */
class TalkLogicTest {
    // ---- one finger ----

    @Test fun aTapStartsAndTheNextTapSends() {
        val t = OrbTouch()
        assertEquals(OrbAct.START, t.down(0, recording = false, cardFirst = false))
        assertEquals(OrbAct.NONE, t.up(120, away = false, recordedMs = 120))
        assertEquals(OrbAct.NONE, t.down(3_000, recording = true, cardFirst = false))
        assertEquals(OrbAct.SEND, t.up(3_100, away = false, recordedMs = 3_100))
    }

    @Test fun holdingStillWorks() {
        val t = OrbTouch()
        t.down(0, recording = false, cardFirst = false)
        assertEquals(OrbAct.SEND, t.up(2_000, away = false, recordedMs = 2_000))
    }

    @Test fun slidingAwayCancels() {
        val t = OrbTouch()
        t.down(0, recording = false, cardFirst = false)
        assertEquals(OrbAct.CANCEL, t.up(2_000, away = true, recordedMs = 2_000))
    }

    @Test fun aBouncingDoubleTapDoesNotSend() {
        val t = OrbTouch()
        t.down(0, recording = false, cardFirst = false)
        t.up(80, away = false, recordedMs = 80)
        t.down(160, recording = true, cardFirst = false)
        assertEquals(OrbAct.NONE, t.up(240, away = false, recordedMs = 240))
    }

    @Test fun anUnseenQuestionComesFirstButHoldingTalks() {
        val t = OrbTouch()
        assertEquals(OrbAct.NONE, t.down(0, recording = false, cardFirst = true))
        assertEquals(OrbAct.CARD, t.up(100, away = false, recordedMs = 0))
        t.down(1_000, recording = false, cardFirst = true)
        assertEquals(OrbAct.NONE, t.held(1_100))
        assertEquals(OrbAct.START, t.held(1_000 + OrbTouch.HOLD_MS))
        assertEquals(OrbAct.NONE, t.held(1_500)) // starts once
        assertEquals(OrbAct.SEND, t.up(3_000, away = false, recordedMs = 1_600))
    }

    // ---- question and answer ----

    private fun user(id: String, text: String, at: Double = 100.0) = Message(id, "user", text, at)
    private fun jarvis(id: String, text: String, at: Double = 100.0) = Message(id, "assistant", text, at)
    private val old = listOf(user("1", "old question"), jarvis("2", "old answer"))
    private val asked = TalkLogic.mark(old, 100.0)

    private fun state(messages: List<Message>, sending: Boolean = false, connected: Boolean = true) = TalkLogic.exchange(messages, asked, sending, connected)

    @Test fun fromQuestionToAnswer() {
        assertEquals(ExchangeState.SENDING, state(old, sending = true).state)
        assertNull(state(old).answer) // the old answer is not taken for the new one
        val pending = Message("local:x", "user", "What is missing?", 100.0, pending = true)
        assertEquals(ExchangeState.SENDING, state(old + pending).state)
        val sent = old + user("3", "What is missing?")
        assertEquals(ExchangeState.THINKING, state(sent).state)
        val done = state(sent + jarvis("4", "Only coconut milk."))
        assertEquals(ExchangeState.ANSWERED, done.state)
        assertEquals("What is missing?", done.question)
        assertEquals("Only coconut milk.", done.answer?.text)
    }

    @Test fun aPageThatAskedInTheUsersNameIsFollowed() {
        val sent = old + user("3", "Plan my day", 200.0)
        val a = TalkLogic.justSent(sent, 202.0)!!
        assertEquals("Plan my day", TalkLogic.exchange(sent, a, sending = false, connected = true).question)
        val local = old + Message("local:x", "user", "Plan my day", 200.0, pending = true)
        assertEquals("Plan my day", TalkLogic.exchange(local, TalkLogic.justSent(local, 200.0)!!, sending = false, connected = true).question)
        assertNull(TalkLogic.justSent(old, 5_000.0))
    }

    @Test fun progressAndQuietReportsAreNotAnswers() {
        val job = Message("4", "assistant", "[scout · running] looking", 100.0, notice = Notice(kind = "progress", job = NoticeJob("j", "scout", "running", 3, false)))
        val quiet = Message("5", "assistant", "done", 100.0, card = Card("t", "", "", emptyList(), emptyList(), "", kind = "quiet"))
        assertEquals(ExchangeState.THINKING, state(old + user("3", "Look it up") + job + quiet).state)
    }

    @Test fun offlineAndFailedSaySo() {
        val queued = Message("local:x", "user", "Hi", 100.0, pending = true, queued = true)
        assertEquals(ExchangeState.OFFLINE, state(old + queued).state)
        assertEquals(ExchangeState.OFFLINE, state(old, sending = true, connected = false).state)
        assertEquals(ExchangeState.FAILED, state(old + queued.copy(pending = false, queued = false, failed = true)).state)
    }

    @Test fun anOlderUnsentMessageIsNotTheQuestion() {
        val stale = Message("local:old", "user", "never sent", 20.0, failed = true)
        assertEquals(ExchangeState.THINKING, state(old + user("3", "New one") + stale).state)
    }

    @Test fun answersAsOnePlainParagraph() {
        assertEquals("Buy milk. See the list for snake_case", TalkLogic.plain(jarvis("1", "**Buy** milk.\n\nSee [the list](https://example.org) for snake_case")))
        assertEquals("One two", TalkLogic.plain(jarvis("1", "- One\n- two")))
        assertEquals("Title. Sub", TalkLogic.plain(Message("1", "assistant", "", 1.0, card = Card("Title", "Sub", "", emptyList(), emptyList(), ""))))
    }

    // ---- open questions ----

    private fun inbox(id: String, kind: String, answer: InboxAnswer? = null, ask: Boolean? = true) =
        InboxItem(id, kind, "t", "b", emptyList(), "", answer = answer, ask = ask)

    @Test fun onlyWhatCanBeAnsweredTurnsTheOrbAmber() {
        val items = listOf(
            inbox("a", "approval", InboxAnswer("approve_deny")), inbox("b", "digest", ask = false), inbox("c", "paperwork", InboxAnswer("open")),
            inbox("d", "mail", InboxAnswer("options")), inbox("e", "question", ask = null),
        )
        assertEquals(listOf("a", "d", "e"), TalkLogic.questions(items).map { it.id })
    }

    @Test fun aQuestionIsShownOnceThenTapsTalkAgain() {
        val q = listOf(inbox("a", "approval"))
        assertTrue(TalkLogic.cardFirst(q, emptySet()))
        assertFalse(TalkLogic.cardFirst(q, setOf("a")))
        assertTrue(TalkLogic.cardFirst(q + inbox("b", "question"), setOf("a")))
        assertFalse(TalkLogic.cardFirst(emptyList(), emptySet()))
    }

    @Test fun theSmallOrbIsInEverySectionButTheConversation() {
        assertFalse(TalkLogic.sideOrb(Sections.FRONT, Sections.FRONT, Sections.JARVIS))
        assertFalse(TalkLogic.sideOrb(Sections.JARVIS, Sections.FRONT, Sections.JARVIS))
        assertTrue(TalkLogic.sideOrb(MorePage.KITCHEN, Sections.FRONT, Sections.JARVIS))
        assertTrue(TalkLogic.sideOrb(Sections.MORE, Sections.FRONT, Sections.JARVIS))
    }
}
