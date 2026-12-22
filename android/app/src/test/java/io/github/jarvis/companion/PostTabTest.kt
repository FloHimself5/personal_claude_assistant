package io.github.jarvis.companion

import io.github.jarvis.companion.data.InboxLogic
import io.github.jarvis.companion.data.MailDraft
import io.github.jarvis.companion.data.MailItem
import io.github.jarvis.companion.data.MailLogic
import io.github.jarvis.companion.data.MailUnsubscribe
import io.github.jarvis.companion.ui.Sections
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant
import java.time.ZoneId

/** R36 Post tab: parsing, sections and counts, bulk selection, the send guard, unsubscribe, the bottom bar slot. */
class PostTabTest {
    private fun mail(id: Int, cat: String, date: String = "2026-12-10T08:00:00+00:00", unsub: MailUnsubscribe? = null) =
        MailItem(id, cat, "", "a$id@example.org", "Sender $id", "Subject $id", date, true, "", unsub)

    @Test
    fun replyNowPicksTheNewestUnreadReply() {
        val read = mail(1, "reply", "2026-12-11T08:00:00+00:00").copy(unread = false)
        val old = mail(2, "reply", "2026-12-09T08:00:00+00:00")
        assertEquals(2, MailLogic.replyNow(listOf(read, old, mail(3, "info")))?.id)
        assertEquals(1, MailLogic.replyNow(listOf(read))?.id)
        assertNull(MailLogic.replyNow(listOf(mail(3, "bulk"))))
    }

    @Test
    fun parsesOverview() {
        val o = JSONObject(
            """{"counts": {"reply": 1, "info": 0, "bulk": 2},
               "mails": [{"id": 3, "category": "bulk", "sender": "news@shop.example", "name": "", "subject": "Deals",
                          "date": "2026-12-11T07:41:00+00:00", "unread": true, "summary": "",
                          "unsubscribe": {"kind": "one_click", "url": "https://shop.example/u"}}],
               "settings": {"summaries": true, "unsubscribe": true, "mark_read_on_archive": false, "send_mode": "mail_app"}}""",
        )
        val ov = MailLogic.parseOverview(o)
        assertEquals(mapOf("reply" to 1, "info" to 0, "bulk" to 2), ov.counts)
        val m = ov.mails.single()
        assertEquals("news@shop.example", m.name) // falls back to the address
        assertEquals("one_click", m.unsubscribe?.kind)
        assertFalse(ov.settings.markReadOnArchive)
        assertEquals("mail_app", ov.settings.sendMode)
    }

    @Test
    fun sectionsAndCounts() {
        val mails = listOf(mail(1, "reply", "2026-12-09T08:00:00+00:00"), mail(2, "reply", "2026-12-10T08:00:00+00:00"), mail(3, "bulk"))
        assertEquals(listOf(2, 1), MailLogic.section(mails, MailLogic.REPLY).map { it.id })
        assertEquals(mapOf("reply" to 2, "info" to 0, "bulk" to 1), MailLogic.counts(mails))
        val moved = MailLogic.recategorized(mails, 3, MailLogic.REPLY)
        assertEquals(3, MailLogic.counts(moved)["reply"])
        assertEquals(mapOf("reply" to 1, "info" to 0, "bulk" to 1), MailLogic.counts(MailLogic.without(mails, setOf(1))))
        assertEquals("sum", MailLogic.withSummary(mails, 2, "sum").first { it.id == 2 }.summary)
    }

    @Test
    fun bulkArchiveSkipsUntickedMails() {
        val mails = listOf(mail(1, "bulk"), mail(2, "bulk"), mail(3, "info"))
        var kept = emptySet<Int>()
        assertEquals(listOf(1, 2), MailLogic.bulkToArchive(mails, kept))
        kept = MailLogic.toggle(kept, 2)
        assertEquals(listOf(1), MailLogic.bulkToArchive(mails, kept))
        kept = MailLogic.toggle(kept, 2)
        assertEquals(listOf(1, 2), MailLogic.bulkToArchive(mails, kept))
    }

    @Test
    fun sendNeedsTheReviewTick() {
        val d = MailDraft("info@hv.example", "Re: Termin", "Guten Tag, passt.")
        assertFalse(MailLogic.canSend(false, d))
        assertTrue(MailLogic.canSend(true, d))
        assertFalse(MailLogic.canSend(true, null))
        assertFalse(MailLogic.canSend(true, d.copy(body = " ")))
        assertFalse(MailLogic.canSend(true, d.copy(to = "")))
        assertFalse(MailLogic.canSend(true, d.copy(body = "Hallo [NAME_1]")))
    }

    @Test
    fun unsubscribeConfirmOnlyForOneClick() {
        assertTrue(MailLogic.needsConfirm(MailUnsubscribe("one_click", "https://x.example")))
        assertFalse(MailLogic.needsConfirm(MailUnsubscribe("mailto", "mailto:u@x.example")))
        assertFalse(MailLogic.needsConfirm(MailUnsubscribe("link", "https://x.example")))
        assertFalse(MailLogic.needsConfirm(null))
    }

    @Test
    fun timeLabels() {
        val zone = ZoneId.of("UTC")
        val now = Instant.parse("2026-12-11T09:00:00Z")
        assertEquals("08:41", MailLogic.timeLabel("2026-12-11T08:41:00+00:00", now, zone, "yesterday"))
        assertEquals("yesterday", MailLogic.timeLabel("2026-12-10T08:41:00+00:00", now, zone, "yesterday"))
        assertEquals("1.12.", MailLogic.timeLabel("2026-12-01T08:41:00+00:00", now, zone, "yesterday"))
        assertEquals("", MailLogic.timeLabel("nope", now, zone, "yesterday"))
    }

    @Test
    fun redactedLineShowsKindsOnly() {
        assertEquals("NAME 2, TEL 1", MailLogic.redactedLine(JSONObject("""{"TEL": 1, "NAME": 2}""")))
        assertEquals("", MailLogic.redactedLine(null))
    }

    @Test
    fun postTakesMoneysSlotWhenMailIsOn() {
        assertFalse(Sections.available(Sections.POST, null, false))
        assertFalse(Sections.available(Sections.POST, mapOf("inbox" to true), false))
        assertTrue(Sections.available(Sections.POST, mapOf("mail" to true), false))
        val on: (String) -> Boolean = { Sections.available(it, mapOf("mail" to true, "home" to true, "expenses" to true), false) }
        val off: (String) -> Boolean = { Sections.available(it, mapOf("home" to true, "expenses" to true), false) }
        assertEquals(listOf(Sections.JARVIS, Sections.TODAY, Sections.POST, Sections.HOME), Sections.defaultPinned(on))
        assertEquals(Sections.DEFAULT_PINNED, Sections.defaultPinned(off))
        assertTrue(Sections.defaultPinned(on).size + 1 <= Sections.MAX_PINNED) // + More
    }

    @Test
    fun inboxMailItemsOpenPost() {
        assertEquals("post", InboxLogic.target("post"))
        assertNull(InboxLogic.target("nowhere"))
    }

    @Test
    fun discardConfirmOnlyForChangedNonEmptyDraft() {
        val jarvis = MailDraft("a@x.example", "Re: Hi", "Hello")
        assertFalse(MailLogic.shouldConfirmDiscard(null, null))
        assertFalse(MailLogic.shouldConfirmDiscard(jarvis, jarvis))
        assertFalse(MailLogic.shouldConfirmDiscard(MailDraft("a@x.example", " ", ""), jarvis))
        assertTrue(MailLogic.shouldConfirmDiscard(jarvis.copy(body = "Hello there"), jarvis))
        assertTrue(MailLogic.shouldConfirmDiscard(jarvis.copy(subject = "Re: Hi!"), jarvis))
        assertTrue(MailLogic.shouldConfirmDiscard(jarvis, null))
    }

    @Test
    fun gapsLeftForTheUserBlockSending() {
        val d = MailDraft("info@hv.example", "Re: Termin", "Guten Tag, passt.")
        listOf("[?]", "[ ? ]", "[Datum?]", "[...]", "[…]", "[___]").forEach { gap ->
            assertFalse(gap, MailLogic.canSend(true, d.copy(body = "Ich komme am $gap.")))
            assertFalse(gap, MailLogic.canSend(true, d.copy(subject = "Re $gap")))
        }
        assertTrue(MailLogic.canSend(true, d.copy(body = "Passt das? [1] siehe unten [Anlage]")))
    }

    @Test
    fun aMailStaysUntilTheUserSaysItWasSent() {
        val o = org.json.JSONObject("""{"id":7,"category":"reply","sender":"info@hv.example"}""")
        val m = MailLogic.parseItem(o)
        val draft = MailDraft("info@hv.example", "Re", "typed text")
        val ui = io.github.jarvis.companion.ui.PostUi(mails = listOf(m), counts = MailLogic.counts(listOf(m)), open = m, draft = draft, reviewed = true)
        val out = ui.handedOver(m, "mailto:x")
        assertEquals(listOf(m), out.mails)
        assertEquals(m, out.askSent)
        val back = out.notSent()
        assertEquals(listOf(m), back.mails)
        assertEquals(draft, back.draft)
        assertEquals(null, back.askSent)
        val sent = out.sent(7)
        assertTrue(sent.mails.isEmpty() && sent.open == null && sent.draft == null && sent.askSent == null)
        assertEquals(0, sent.counts[MailLogic.REPLY])
    }
}
