package io.github.jarvis.companion

import io.github.jarvis.companion.data.InboxLogic
import io.github.jarvis.companion.data.PaperDeadline
import io.github.jarvis.companion.data.PaperFields
import io.github.jarvis.companion.data.PaperworkLogic
import io.github.jarvis.companion.share.Destination
import io.github.jarvis.companion.share.SharedItem
import io.github.jarvis.companion.share.ShareParser
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.Sections
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PaperworkTest {
    private val draftJson = """{"draft": {"id": "p1", "created": "2026-12-11T10:00:00", "origin": "app", "fields": {
        "sender": "Example Energy", "type": "invoice", "date": "2026-12-01",
        "deadlines": [{"date": "2026-12-18", "what": "pay invoice"}], "amount": 49.9, "currency": "EUR",
        "references": ["INV-1"], "summary": "Bill.", "action": "payment"}}}"""

    @Test fun scanResultKnowsAnAutoFiledLetter() {
        val filed = PaperworkLogic.scanResult(
            JSONObject("""{"draft": {"id": "p1", "fields": {"sender": "Example Energy", "type": "invoice", "date": "2026-12-01"}},
                "auto": "done", "letter": {"id": 7, "path": "paperwork/invoice/x.pdf", "fields": {"sender": "Example Energy", "type": "invoice"}}}"""),
        )
        assertTrue(filed.filed)
        assertEquals(7, filed.letter!!.id)
        val plain = PaperworkLogic.scanResult(JSONObject(draftJson))
        assertFalse(plain.filed)
        assertNull(plain.letter)
    }

    @Test fun parsesDraftAndRoundTripsFields() {
        val d = PaperworkLogic.draft(JSONObject(draftJson))
        assertEquals("p1", d.id)
        assertEquals("Example Energy", d.fields.sender)
        assertEquals(listOf(PaperDeadline("2026-12-18", "pay invoice")), d.fields.deadlines)
        assertEquals(49.9, d.fields.amount!!, 0.001)
        val back = PaperworkLogic.fields(PaperworkLogic.fieldsJson(d.fields))
        assertEquals(d.fields, back)
        // unknown type/action fall back; null amount stays null
        val odd = PaperworkLogic.fields(JSONObject("""{"type": "x", "action": "y", "amount": null}"""))
        assertEquals("other", odd.type); assertEquals("", odd.action); assertNull(odd.amount)
    }

    @Test fun parsesLettersAndDeadlines() {
        val l = PaperworkLogic.letters(JSONObject("""{"letters": [{"id": 3, "path": "paperwork/tax/2026/a.pdf", "action_done": true, "fields": {"type": "tax"}}]}"""))
        assertEquals(3, l[0].id); assertTrue(l[0].actionDone); assertEquals("tax", l[0].fields.type)
        val dl = PaperworkLogic.deadlines(JSONObject("""{"deadlines": [{"date": "2026-12-18", "what": "pay", "days_left": 7, "letter": {"id": 3, "fields": {}}}]}"""))
        assertEquals(7, dl[0].daysLeft); assertEquals(3, dl[0].letter.id)
    }

    @Test fun formTextConversions() {
        assertEquals(
            listOf(PaperDeadline("2026-12-18", "pay invoice"), PaperDeadline("2027-01-05", "due")),
            read("2026-12-18 pay invoice\n5.1.2027"),
        )
        assertEquals("2026-12-18 pay", PaperworkLogic.deadlinesText(listOf(PaperDeadline("2026-12-18", "pay"))))
        assertEquals(1234.56, PaperworkLogic.parseAmount("1.234,56 €")!!, 0.001)
        assertEquals(49.9, PaperworkLogic.parseAmount("49,90")!!, 0.001)
        assertNull(PaperworkLogic.parseAmount(" "))
        assertEquals("49.90", PaperworkLogic.amountText(49.9))
        assertEquals(listOf("A-1", "B 2"), PaperworkLogic.parseRefs("A-1, B 2,"))
        assertTrue(PaperworkLogic.validDate("")); assertTrue(PaperworkLogic.validDate("2026-03-02")); assertFalse(PaperworkLogic.validDate("2.3.26"))
        assertEquals(
            "paperwork/insurance/2026/2026-03-02 Example Insurance AG insurance.pdf",
            PaperworkLogic.fileName(PaperFields(sender = "Example / Insurance: AG", type = "insurance", date = "2026-03-02"), "2026-12-11"),
        )
        assertEquals("paperwork/other/2026/2026-12-11 Unknown other.pdf", PaperworkLogic.fileName(PaperFields(), "2026-12-11"))
    }

    @Test fun shareAndNavigation() {
        assertTrue(ShareParser.isScan(SharedItem("content://a", "application/pdf")))
        assertTrue(ShareParser.isScan(SharedItem("content://a", "image/jpeg")))
        assertFalse(ShareParser.isScan(SharedItem("content://a", "text/plain")))
        assertTrue(ShareParser.message(Destination.PAPERWORK, "", "").startsWith(ShareParser.PAPERWORK_PROMPT))
        assertEquals("paperwork", InboxLogic.target("paperwork"))
        assertTrue(Sections.available(MorePage.PAPERWORK, mapOf("paperwork" to true), false))
        assertFalse(Sections.available(MorePage.PAPERWORK, mapOf("paperwork" to false), false))
        assertFalse(Sections.available(MorePage.PAPERWORK, null, false))
    }

    private fun lines(text: String, letter: String = "", today: String = "2026-12-22") =
        PaperworkLogic.readDeadlines(text, letter, java.time.LocalDate.parse(today))
    private fun read(text: String, letter: String = "") = lines(text, letter).map { it.deadline!! }

    @Test
    fun deadlinesWithoutAFullDateAreRead() {
        val day = "2027-01-15"
        listOf(
            "15.1. pay", "15.01. pay", "15.01 pay", "15.1.27 pay", "15.01.2027 pay", "15. 1. 2027 pay", "15 Jan pay", "15. Januar pay",
            "15 January 2027 pay", "15th Jan pay", "Jan 15 pay", "January 15, 2027: pay", "bis 15.1. pay", "- by 15 Jan: pay", "15/01/2027 pay", "2027-1-15 pay",
        ).forEach { assertEquals(it, listOf(PaperDeadline(day, "pay")), read(it)) }
        assertEquals(listOf(PaperDeadline("2027-03-03", "due"), PaperDeadline("2027-05-01", "due"), PaperDeadline("2027-10-31", "due")), read("3. März\n1. Mai\n31 Oct"))
    }

    @Test
    fun aMissingYearIsTheNextSuchDayAfterTheLetter() {
        assertEquals("2026-12-22", read("22.12.")[0].date) // today counts
        assertEquals("2027-12-21", read("21.12.")[0].date)
        assertEquals("2026-01-15", read("15.1. pay", letter = "2025-12-30")[0].date) // an old letter filed late
        assertEquals("2025-12-31", read("31.12.", letter = "2025-12-30")[0].date)
        assertEquals("2028-02-29", read("29.2.")[0].date)
    }

    @Test
    fun unreadableLinesAreKeptAndMarked() {
        val got = lines("15.1. pay\n\nas soon as possible\n31.2. impossible\n49.90 EUR\n1.5 hours\n15 marketing\n15:30 call")
        assertEquals(listOf("as soon as possible", "31.2. impossible", "49.90 EUR", "1.5 hours", "15 marketing", "15:30 call"), got.filter { it.deadline == null }.map { it.text })
        assertEquals("Bill · as soon as possible", PaperworkLogic.summaryWithNotes("Bill ", lines("as soon as possible\n15.1. pay")))
        assertEquals("Bill", PaperworkLogic.summaryWithNotes("Bill", lines("15.1. pay")))
        val long = PaperworkLogic.summaryWithNotes("x".repeat(400), lines("call them"))
        assertTrue(long.length <= PaperworkLogic.SUMMARY_MAX && long.endsWith(" · call them"))
    }
}
