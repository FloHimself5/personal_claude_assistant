package io.github.jarvis.companion

import io.github.jarvis.companion.notify.ConnectionNotificationLogic
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ConnectionNotificationLogicTest {
    @Test fun quietIsSecretNoBadgeNoText() {
        val s = ConnectionNotificationLogic.spec(true)
        assertEquals(ConnectionNotificationLogic.QUIET_CHANNEL, s.channelId)
        assertFalse(s.showBadge); assertTrue(s.secret); assertFalse(s.showText)
    }

    @Test fun loudKeepsTheLegacyChannel() {
        val s = ConnectionNotificationLogic.spec(false)
        assertEquals("connection", s.channelId)
        assertTrue(s.showText); assertFalse(s.secret)
    }
}
