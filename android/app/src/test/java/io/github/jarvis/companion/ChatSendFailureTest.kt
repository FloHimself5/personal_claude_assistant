package io.github.jarvis.companion

import io.github.jarvis.companion.data.ChatRows
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.UsParse
import io.github.jarvis.companion.ui.EntryPoints
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ChatSendFailureTest {
    private fun msg(id: String, pending: Boolean = false) = Message(id, "user", "hello", 1.0, "c", pending = pending)

    @Test
    fun failedMessageStaysAndSurvivesReload() {
        val failed = ChatRows.markFailed(listOf(msg("local:c", pending = true)), "local:c")
        assertEquals("hello", failed[0].text)
        assertTrue(failed[0].failed)
        assertFalse(failed[0].pending)
        assertEquals(1, ChatRows.localKept(failed).size)
        assertEquals(0, ChatRows.localKept(listOf(msg("5"))).size)
    }

    @Test
    fun cardTargetsNeverFallBackToChat() {
        assertEquals("money", EntryPoints.cardRoute("money"))
        assertEquals("jarvis", EntryPoints.cardRoute("task:ab"))
        assertEquals("health", EntryPoints.cardRoute("health"))
        assertEquals("kitchen", EntryPoints.cardRoute("jarvis://open/kitchen"))
        assertNull(EntryPoints.cardRoute("something_new"))
        assertNull(EntryPoints.cardRoute(""))
    }

    @Test
    fun usDragProgressAndDate() {
        assertEquals(0.5f, UsParse.dragProgress(60f), 0.001f)
        assertEquals(-1f, UsParse.dragProgress(-500f), 0.001f)
        assertEquals("not a date", UsParse.dateLabel("not a date"))
        assertTrue(UsParse.dateLabel("2026-12-07T10:00:00", java.util.Locale.US).contains("2026"))
    }
}
