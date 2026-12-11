package io.github.jarvis.companion

import io.github.jarvis.companion.share.Destination
import io.github.jarvis.companion.share.ShareParser
import io.github.jarvis.companion.share.SharedItem
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.assertNull
import org.junit.Test

class ShareTest {
    private val send = ShareParser.ACTION_SEND
    private val multi = ShareParser.ACTION_SEND_MULTIPLE

    @Test
    fun textAndLinkShares() {
        val r = ShareParser.parse(send, "text/plain", "Great job", "Great job https://jobs.example/1", emptyList())!!
        assertEquals("Great job https://jobs.example/1", r.text) // subject repeated in the text → once
        assertEquals(emptyList<SharedItem>(), r.items)
        val both = ShareParser.parse(send, "text/plain", "Title", "https://a.example", emptyList())!!
        assertEquals("Title\nhttps://a.example", both.text)
    }

    @Test
    fun fileShares() {
        val one = ShareParser.parse(send, "application/pdf", null, null, listOf("content://p/1" to null))!!
        assertEquals(listOf(SharedItem("content://p/1", "application/pdf")), one.items)
        val many = ShareParser.parse(
            multi, "image/*", null, null,
            listOf("content://p/1" to "image/png", "content://p/2" to null, "content://p/1" to null, "https://evil/x" to null),
        )!!
        assertEquals(listOf(SharedItem("content://p/1", "image/png"), SharedItem("content://p/2", "image/*")), many.items)
        val capped = ShareParser.parse(multi, "image/*", null, null, (1..15).map { "content://p/$it" to null })!!
        assertEquals(ShareParser.MAX_FILES, capped.items.size)
    }

    @Test
    fun rejectsEmptyOrForeign() {
        assertNull(ShareParser.parse("android.intent.action.VIEW", "text/plain", null, "x", emptyList()))
        assertNull(ShareParser.parse(send, "text/plain", " ", "", emptyList()))
    }

    @Test
    fun destinationMessages() {
        assertEquals("what is this?\nhttps://a", ShareParser.message(Destination.ASK, " what is this? ", "https://a"))
        assertEquals("", ShareParser.message(Destination.ASK, "", ""))
        assertEquals("Save this to my library.", ShareParser.message(Destination.LIBRARY, "", ""))
        assertEquals("Save this to my library.\ntax 2026", ShareParser.message(Destination.LIBRARY, "tax 2026", ""))
        assertEquals("Job ad: https://jobs.example/1", ShareParser.message(Destination.JOB, "", "https://jobs.example/1"))
        assertEquals("Job ad:", ShareParser.message(Destination.JOB, "", ""))
    }

    @Test
    fun fileNames() {
        assertEquals("scan.pdf", ShareParser.fileName("scan.pdf", "application/pdf", 0))
        assertEquals("shared-1.pdf", ShareParser.fileName(null, "application/pdf", 0))
        assertEquals("shared-2.jpg", ShareParser.fileName("", "image/jpeg", 1))
        assertEquals("shared-1.m4a", ShareParser.fileName(null, "audio/mp4", 0))
        assertEquals("shared-1.docx", ShareParser.fileName(null, "application/vnd.openxmlformats-officedocument.wordprocessingml.docx", 0))
        assertEquals("shared-1.bin", ShareParser.fileName(null, null, 0))
    }

    @Test fun lidlReceiptUsesTheReceiptFlowWithItems() {
        val m = ShareParser.message(Destination.LIDL, "", "")
        assertEquals(ShareParser.LIDL_PROMPT, m)
        assertTrue(m.contains("Lidl receipt") && m.contains("items") && m.contains("kitchen"))
        assertEquals(ShareParser.LIDL_PROMPT + "\nnote", ShareParser.message(Destination.LIDL, "note", ""))
    }
}
