package io.github.jarvis.companion

import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.widget.QuickAskMode
import io.github.jarvis.companion.widget.ReplyTracker
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class QuickAskTest {
    private fun msg(id: String, role: String, text: String) = Message(id, role, text, 0.0)

    @Test
    fun modeFromAction() {
        assertEquals(QuickAskMode.VOICE, QuickAskMode.fromAction(QuickAskMode.ACTION_VOICE))
        assertEquals(QuickAskMode.TEXT, QuickAskMode.fromAction(QuickAskMode.ACTION_TEXT))
        assertEquals(QuickAskMode.TEXT, QuickAskMode.fromAction(null))
    }

    @Test
    fun ignoresOldAndUserMessages() {
        val t = ReplyTracker(baseline = 10)
        assertFalse(t.accept(msg("9", "assistant", "old")))
        assertFalse(t.accept(msg("11", "user", "my question")))
        assertEquals("", t.text)
    }

    @Test
    fun editsReplaceAndNewMessagesAppend() {
        val t = ReplyTracker(baseline = 10)
        assertTrue(t.accept(msg("12", "assistant", "Hel")))
        assertTrue(t.accept(msg("12", "assistant", "Hello")))
        assertFalse(t.accept(msg("12", "assistant", "Hello")))
        assertTrue(t.accept(msg("13", "assistant", "More")))
        assertEquals("Hello\n\nMore", t.text)
    }

    @Test
    fun blankMessageIsIgnored() {
        val t = ReplyTracker(0)
        assertFalse(t.accept(msg("1", "assistant", "  ")))
    }
}
