package io.github.jarvis.companion

import io.github.jarvis.companion.data.ServerReach
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ServerReachTest {
    private val t = ServerReach.THRESHOLD_MS

    @Test fun showsOnlyAfterThresholdWithVpnAndNoLiveLink() {
        assertTrue(ServerReach.show(true, false, true, failingSince = 0, now = t))
        assertFalse(ServerReach.show(true, false, true, failingSince = 0, now = t - 1))
        assertFalse(ServerReach.show(true, false, true, failingSince = null, now = t * 5))
    }

    @Test fun otherStatesNeverShow() {
        assertFalse(ServerReach.show(false, false, true, 0, t))
        assertFalse(ServerReach.show(true, true, true, 0, t))
        assertFalse(ServerReach.show(true, false, false, 0, t)) // no VPN: the Tailscale hint owns this case
    }

    @Test fun trackKeepsFirstFailureAndClearsOnSuccess() {
        assertEquals(5L, ServerReach.track(null, false, 5))
        assertEquals(5L, ServerReach.track(5, false, 99))
        assertNull(ServerReach.track(5, true, 99))
    }
}
