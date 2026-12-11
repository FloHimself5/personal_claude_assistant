package io.github.jarvis.companion

import io.github.jarvis.companion.data.ChatActions
import io.github.jarvis.companion.data.ChatActions.Chips
import io.github.jarvis.companion.data.Message
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ChatActionsTest {
    private fun user(text: String, failed: Boolean = false) = Message("1", "user", text, 1.0, "c", failed = failed)
    private fun bot(text: String) = Message("2", "assistant", text, 2.0, null)

    @Test
    fun lastUserTextSkipsFailedAndAssistant() {
        assertEquals("a", ChatActions.lastUserText(listOf(user("a"), bot("x"))))
        assertNull(ChatActions.lastUserText(listOf(user("a", failed = true), bot("x"))))
        assertNull(ChatActions.lastUserText(emptyList()))
    }

    @Test
    fun regenerateOnlyAfterAnAnswerAndIdle() {
        assertTrue(ChatActions.canRegenerate(listOf(user("a"), bot("x")), typing = false))
        assertFalse(ChatActions.canRegenerate(listOf(user("a"), bot("x")), typing = true))
        assertFalse(ChatActions.canRegenerate(listOf(user("a")), typing = false))
        assertFalse(ChatActions.canRegenerate(emptyList(), typing = false))
    }

    @Test
    fun chipsFollowTheLastReply() {
        assertEquals(Chips.YES_NO, ChatActions.chipsFor(listOf(user("a"), bot("Shall I?")), false))
        assertEquals(Chips.FOLLOW_UP, ChatActions.chipsFor(listOf(user("a"), bot("Done.")), false))
        assertEquals(Chips.NONE, ChatActions.chipsFor(listOf(bot("Done.")), true))
        assertEquals(Chips.NONE, ChatActions.chipsFor(listOf(bot("Done."), user("b")), false))
        assertEquals(Chips.NONE, ChatActions.chipsFor(emptyList(), false))
    }
}
