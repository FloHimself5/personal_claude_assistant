package io.github.jarvis.companion

import io.github.jarvis.companion.data.FollowUps
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.QueuedOp
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ChatFollowUpsTest {
    private fun bot(text: String, id: String = "5") = Message(id, "assistant", text, 2.0, null)

    @Test fun questionGetsYesNo() {
        assertEquals(listOf("yes", "no"), FollowUps.select(bot("Soll ich das tun?"), false).map { it.id })
        assertEquals(listOf("yes", "no"), FollowUps.select(bot("Shall I? 🙂"), false).map { it.id })
    }

    @Test fun plainAndLongAnswers() {
        assertEquals(listOf("more", "thanks"), FollowUps.select(bot("Done."), false).map { it.id })
        assertEquals(listOf("shorter", "thanks"), FollowUps.select(bot("x".repeat(700)), false).map { it.id })
    }

    @Test fun noChipsWhileWorkingOrAfterYourOwnMessage() {
        assertTrue(FollowUps.select(bot("Done."), true).isEmpty())
        assertTrue(FollowUps.select(Message("6", "user", "hi", 3.0, "c"), false).isEmpty())
        assertTrue(FollowUps.select(bot("Done.", id = "local:x"), false).isEmpty())
        assertTrue(FollowUps.select(null, false).isEmpty())
    }

    @Test fun deletedChatMessagesAreStateOpsNeverAskedAboutWhenOld() {
        val ops = listOf(QueuedOp("cd:9", QueuedOp.CHAT_DELETE, "9", 0))
        assertTrue(OfflineLogic.old(ops, 10 * OfflineLogic.OLD_MS).isEmpty())
        assertEquals(1, OfflineLogic.sendable(ops, 10 * OfflineLogic.OLD_MS, false).size)
    }
}
