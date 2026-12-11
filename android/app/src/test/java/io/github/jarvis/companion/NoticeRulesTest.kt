package io.github.jarvis.companion

import io.github.jarvis.companion.data.Button
import io.github.jarvis.companion.data.Card
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.Notice
import io.github.jarvis.companion.data.NoticeJob
import io.github.jarvis.companion.data.parseMessage
import io.github.jarvis.companion.notify.NotifyRules
import io.github.jarvis.companion.notify.NotifyRules.BtnKind
import io.github.jarvis.companion.notify.NotifyRules.Layout
import io.github.jarvis.companion.notify.NotifyRules.Route
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class NoticeRulesTest {
    private fun m(
        kind: String = "", tier: String = "", open: String = "", title: String = "", body: String = "",
        buttons: List<Button> = emptyList(), text: String = "fallback", importance: String = "normal",
        job: NoticeJob? = null,
    ) = Message(
        "5", "assistant", text, 1000.0, actions = buttons, actionsOpen = buttons.isNotEmpty(), importance = importance,
        notice = Notice(kind, tier, open, title, body, job),
    )

    @Test
    fun tierMapsToChannel() {
        assertEquals(NotifyRules.NOW, NotifyRules.channelFor(m("needs_you", "act_now")))
        assertEquals(NotifyRules.FOR_YOU, NotifyRules.channelFor(m("report", "for_you")))
        assertEquals(NotifyRules.WHENEVER, NotifyRules.channelFor(m("nudge", "whenever")))
        // no notice: old importance mapping
        assertEquals(NotifyRules.NOW, NotifyRules.channelFor(m(importance = "alert")))
        assertEquals(NotifyRules.FOR_YOU, NotifyRules.channelFor(m()))
    }

    @Test
    fun openMapsToRoute() {
        assertEquals(Route.Today, NotifyRules.routeOf("today"))
        assertEquals(Route.Learn, NotifyRules.routeOf("learn"))
        assertEquals(Route.Money, NotifyRules.routeOf("money"))
        assertEquals(Route.Task("ab12"), NotifyRules.routeOf("task:ab12"))
        assertEquals(Route.Chat, NotifyRules.routeOf(""))
        assertEquals(Route.Chat, NotifyRules.routeOf("route"))
        assertEquals(Route.Chat, NotifyRules.routeOf("task:"))
        assertEquals("learn", NotifyRules.goToName(Route.Learn))
        assertNull(NotifyRules.goToName(Route.Task("x")))
    }

    @Test
    fun lockScreenVisibility() {
        assertTrue(NotifyRules.isPublic(m("time_critical", "act_now")))
        assertTrue(NotifyRules.isPublic(m("safety", "act_now")))
        assertFalse(NotifyRules.isPublic(m("needs_you", "act_now")))
        assertFalse(NotifyRules.isPublic(m("report", "for_you")))
        assertFalse(NotifyRules.isPublic(m()))
    }

    @Test
    fun approvalHasThreeButtonsDenyLast() {
        val b = listOf(Button("Erlauben", "a", ""), Button("Für diese Aufgabe erlauben", "b", ""), Button("Ablehnen", "c", ""))
        val msg = m("needs_you", "act_now", "task:j1", "Mail möchte senden", buttons = b)
        assertEquals(Layout.APPROVAL, NotifyRules.layoutOf(msg))
        val btns = NotifyRules.buttonsFor(msg)
        assertEquals(listOf("a", "b", "c"), btns.map { it.actionId })
        assertEquals(BtnKind.DENY, btns.last().kind)
        assertEquals(BtnKind.ACTION, btns.first().kind)
        assertTrue(btns.none { it.kind == BtnKind.REPLY })
    }

    @Test
    fun reminderBriefingQuizButtons() {
        val r = NotifyRules.buttonsFor(m("time_critical", "act_now", title = "Zahnarzt"))
        assertEquals(listOf(BtnKind.DONE, BtnKind.SNOOZE, BtnKind.TOMORROW), r.map { it.kind })
        val brief = m("report", "for_you", "today", body = "a\n\nb\nc\nd")
        assertEquals(listOf("Tag planen", "Anhören", "Öffnen"), NotifyRules.buttonsFor(brief).map { it.label })
        assertEquals("a\nb\nc", NotifyRules.briefingLines(brief))
        val quiz = m("nudge", "whenever", "learn", buttons = listOf(Button("chat", "x", "")))
        assertEquals(listOf(BtnKind.REPLY), NotifyRules.buttonsFor(quiz).map { it.kind })
        assertEquals("x", NotifyRules.matchAnswer(quiz, " CHAT ")?.actionId)
        assertNull(NotifyRules.matchAnswer(quiz, "dog"))
        assertEquals("x", NotifyRules.matchOption(NotifyRules.answerOptions(quiz), " X "))
    }

    @Test
    fun agentConversationsAndTitles() {
        val q = m("needs_you", "act_now", "task:j1", "Mail fragt", "Welches Konto?")
        assertEquals(Layout.QUESTION, NotifyRules.layoutOf(q))
        assertTrue(NotifyRules.isAgentConversation(q))
        assertEquals("Mail", NotifyRules.agentName(q.notice.title))
        assertEquals("Mail", NotifyRules.agentName("Mail: 12 sortiert"))
        assertFalse(NotifyRules.isAgentConversation(m("report", "whenever", "today")))
        assertEquals("Mail fragt", NotifyRules.titleOf(q))
        assertEquals("fallback", NotifyRules.titleOf(m()))
    }

    @Test
    fun progressIsNotAMessageNotification() {
        val j = NoticeJob("j1", "Mail", "sucht", 130, false)
        val p = m("progress", "whenever", job = j)
        assertTrue(NotifyRules.isProgress(p))
        assertFalse(NotifyRules.shouldPost("message.created", p, false, 1001.0))
        assertEquals("Mail · sucht · 2:10", NotifyRules.progressText(j))
        assertEquals("3 Berichte", NotifyRules.summaryTitle(NotifyRules.WHENEVER, 3))
    }

    @Test
    fun parsesFlatAndNestedNotice() {
        val flat = JSONObject("""{"id":"1","role":"assistant","text":"t","created":1,"kind":"report","tier":"for_you","open":"task:z","title":"T","body":"B","job":null}""")
        assertEquals("task:z", parseMessage(flat).notice.open)
        val nested = JSONObject("""{"id":"1","role":"assistant","text":"t","notice":{"kind":"progress","tier":"whenever","job":{"id":"j","agent":"A","state":"s","elapsed":4,"done":true}}}""")
        val n = parseMessage(nested).notice
        assertEquals("j", n.job?.id)
        assertTrue(n.job?.done == true)
        assertFalse(parseMessage(JSONObject("""{"id":"1","role":"assistant","text":"t"}""")).notice.present)
    }
}
