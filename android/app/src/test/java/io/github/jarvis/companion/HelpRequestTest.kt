package io.github.jarvis.companion

import io.github.jarvis.companion.data.HelpRequest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HelpRequestTest {
    @Test fun textIsRequiredAndCapped() {
        assertNull(HelpRequest.cleanText("   "))
        assertNull(HelpRequest.cleanText("x".repeat(HelpRequest.MAX_TEXT + 1)))
        assertEquals("a b", HelpRequest.cleanText("  a \n b "))
        assertEquals(HelpRequest.MAX_TEXT, HelpRequest.cleanText("x".repeat(HelpRequest.MAX_TEXT))!!.length)
    }

    @Test fun topicsAndBody() {
        assertEquals(listOf("App", "Kitchen", "Money", "Learning", "Lidl", "Calendar", "Other"), HelpRequest.TOPICS)
        assertTrue(HelpRequest.canSend("broken", "Kitchen"))
        assertFalse(HelpRequest.canSend("broken", "Nope"))
        assertFalse(HelpRequest.canSend("", "Kitchen"))
        val b = HelpRequest.body("Lidl", " no  sync ")
        assertEquals("Lidl", b.getString("topic"))
        assertEquals("no sync", b.getString("text"))
    }
}
