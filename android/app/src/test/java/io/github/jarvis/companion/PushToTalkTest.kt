package io.github.jarvis.companion

import io.github.jarvis.companion.voice.PttAction
import io.github.jarvis.companion.voice.PttPhase
import io.github.jarvis.companion.voice.PushToTalk
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PushToTalkTest {
    private val t = 120f

    @Test fun holdAndReleaseSends() {
        val p = PushToTalk()
        assertEquals(PttAction.Start, p.down(1_000, permitted = true))
        assertEquals(PttPhase.RECORDING, p.phase)
        assertEquals(PttAction.Send, p.up(3_000))
        assertEquals(PttPhase.IDLE, p.phase)
    }

    @Test fun tapAndShortPressAreDiscardedWithHint() {
        val p = PushToTalk()
        p.down(1_000, permitted = true)
        assertEquals(PttAction.Discard(PushToTalk.HINT), p.up(1_100))
        p.down(2_000, permitted = true)
        assertEquals(PttAction.Discard(PushToTalk.HINT), p.up(2_599))
        p.down(3_000, permitted = true)
        assertEquals(PttAction.Send, p.up(3_600))
    }

    @Test fun slideAwayArmsCancelAndBackDisarms() {
        val p = PushToTalk()
        p.down(0, permitted = true)
        assertFalse(p.move(50f, t))
        assertTrue(p.move(121f, t))
        assertEquals(PttPhase.CANCEL_ARMED, p.phase)
        assertFalse(p.move(200f, t))
        assertTrue(p.move(80f, t))
        assertEquals(PttPhase.RECORDING, p.phase)
        assertTrue(p.move(130f, t))
        assertEquals(PttAction.Discard(null), p.up(5_000))
        assertEquals(PttPhase.IDLE, p.phase)
    }

    @Test fun withoutPermissionRequestsAndDoesNotRecord() {
        val p = PushToTalk()
        assertEquals(PttAction.RequestPermission, p.down(0, permitted = false))
        assertEquals(PttPhase.IDLE, p.phase)
        assertFalse(p.move(500f, t))
        assertEquals(PttAction.None, p.up(5_000))
    }

    @Test fun backgroundAbortDiscardsSilentlyAndLateUpIsIgnored() {
        val p = PushToTalk()
        p.down(0, permitted = true)
        assertEquals(PttAction.Discard(null), p.abort())
        assertEquals(PttAction.None, p.up(5_000))
        assertEquals(PttAction.None, p.abort())
    }

    @Test fun rapidOrSecondPressDoesNotRestart() {
        val p = PushToTalk()
        p.down(0, permitted = true)
        assertEquals(PttAction.None, p.down(10, permitted = true))
        assertEquals(0L, p.startedAt)
        p.up(20)
        assertEquals(PttAction.Start, p.down(30, permitted = true))
    }

    @Test fun busyRecorderBlocksAndStartFailureResets() {
        val p = PushToTalk()
        assertEquals(PttAction.None, p.down(0, permitted = true, busy = true))
        p.down(0, permitted = true)
        p.startFailed()
        assertEquals(PttPhase.IDLE, p.phase)
        assertEquals(PttAction.None, p.up(5_000))
    }

    @Test fun clockFormats() {
        assertEquals("0:00", PushToTalk.clock(400))
        assertEquals("0:03", PushToTalk.clock(3_200))
        assertEquals("1:15", PushToTalk.clock(75_000))
    }
}
