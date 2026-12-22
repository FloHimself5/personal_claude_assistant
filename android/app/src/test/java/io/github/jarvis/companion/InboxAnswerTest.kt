package io.github.jarvis.companion

import io.github.jarvis.companion.data.AnswerProblem
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.AutonomyLogic
import io.github.jarvis.companion.data.InboxAnswer
import io.github.jarvis.companion.data.InboxItem
import io.github.jarvis.companion.data.InboxLogic
import io.github.jarvis.companion.data.parseNotice
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The single "Needs you" list: answers, count, links and the answered feed rows (pure parts). */
class InboxAnswerTest {
    private val json = """{"count":5,"snoozed_count":0,"items":[
      {"id":"job:j1","kind":"approval","title":"t","source":"jobs","urgency":"high","created":1700000000,
       "answer":{"kind":"approve_deny","approve_label":"Allow","deny_label":"Deny","options":[{"id":"task","label":"Allow for this task"}]}},
      {"id":"msg:2","kind":"question","title":"q","answer":{"kind":"text"}},
      {"id":"x:1","kind":"other","title":"o","answer":{"kind":"open"}},
      {"id":"old:1","kind":"other","title":"no answer field"}]}"""

    @Test
    fun parsesUniformItemsAndCount() {
        val d = InboxLogic.parseAll(JSONObject(json))
        assertEquals(5, d.count)
        val a = d.items[0]
        assertEquals("jobs", a.source)
        assertEquals("high", a.urgency)
        assertEquals(1700000000L, a.created)
        assertEquals("approve_deny", a.answer?.kind)
        assertEquals("Allow", a.answer?.approveLabel)
        assertEquals("task", a.answer?.options?.single()?.id)
        assertEquals(listOf("job:j1", "msg:2", "x:1", "old:1"), d.items.map { it.id }) // server order kept
        assertEquals(listOf(true, true, false, false), d.items.map(InboxLogic::inline))
    }

    @Test
    fun countFallsBackToListSize() {
        assertEquals(1, InboxLogic.parseAll(JSONObject("""{"items":[{"id":"a"}]}""")).count)
    }

    @Test
    fun buildsAnswerBodies() {
        val approve = InboxLogic.answerBody("approve", "c1")
        assertEquals("approve", approve.getString("kind"))
        assertEquals("c1", approve.getString("client_id"))
        assertFalse(approve.has("text"))
        assertEquals("task", InboxLogic.answerBody("option", "c2", optionId = "task").getString("option_id"))
        assertEquals("yes please", InboxLogic.answerBody("text", "c3", text = "  yes please ").getString("text"))
        assertFalse(InboxLogic.canSendText("  "))
        assertTrue(InboxLogic.canSendText("ok"))
    }

    @Test
    fun mapsAnswerErrors() {
        assertEquals(AnswerProblem.ALREADY, InboxLogic.problem(ApiException(409, "x")))
        assertEquals(AnswerProblem.EXPIRED, InboxLogic.problem(ApiException(410, "x")))
        assertEquals(AnswerProblem.GONE, InboxLogic.problem(ApiException(404, "x")))
        assertEquals(AnswerProblem.OFFLINE, InboxLogic.problem(java.io.IOException("no route")))
        assertEquals(AnswerProblem.FAILED, InboxLogic.problem(ApiException(400, "x")))
        assertTrue(InboxLogic.keepsItem(AnswerProblem.OFFLINE))
        assertFalse(InboxLogic.keepsItem(AnswerProblem.ALREADY))
    }

    @Test
    fun badgeAndLinks() {
        assertNull(InboxLogic.badge(0))
        assertEquals("9+", InboxLogic.badge(12))
        assertEquals("inbox:job:j1", InboxLogic.jobLink("j1"))
        assertEquals("job:j1", InboxLogic.linkId(InboxLogic.jobLink("j1")))
        assertEquals("", InboxLogic.linkId("inbox"))
        assertNull(InboxLogic.linkId("money"))
        assertNull(InboxLogic.linkId(null))
        assertEquals("inbox", InboxLogic.link(""))
        assertEquals("inbox:msg:3", InboxLogic.link("msg:3"))
        val items = InboxLogic.parseAll(JSONObject(json)).items
        assertEquals(1, InboxLogic.indexOf(items, "msg:2"))
        assertEquals(-1, InboxLogic.indexOf(items, "gone"))
        assertEquals(-1, InboxLogic.indexOf(items, null))
    }

    @Test
    fun noticeCarriesInboxId() {
        val n = parseNotice(JSONObject("""{"notice":{"kind":"needs_you","tier":"act_now","inbox_id":"job:j1"}}"""))
        assertEquals("job:j1", n.inboxId)
        assertEquals("", parseNotice(JSONObject("""{"notice":{"kind":"report"}}""")).inboxId)
    }

    @Test
    fun answeredRowsAreMarked() {
        val f = AutonomyLogic.parseFeed(
            JSONObject(
                """{"items":[
          {"id":"i1","kind":"inbox","state":"answered","answered_by":"you","answer":"Allow","inbox_id":"msg:1","title":"t","created":5},
          {"id":"i2","kind":"mail.sort","state":"done","title":"u","created":4}]}""",
            ),
        )
        assertTrue(f.items[0].answeredByYou)
        assertEquals("Allow", f.items[0].answer)
        assertFalse(f.items[1].answeredByYou)
    }

    @Test
    fun whatIsApprovedIsShownInFullOtherTextsArePreviews() {
        val item = InboxItem("job:1", "question", "t", "b", emptyList(), "chat")
        assertEquals(6, InboxLogic.bodyLines(item))
        assertEquals(6, InboxLogic.bodyLines(item.copy(answer = InboxAnswer("text"))))
        assertEquals(Int.MAX_VALUE, InboxLogic.bodyLines(item.copy(answer = InboxAnswer("approve_deny"))))
    }
}
