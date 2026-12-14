package io.github.jarvis.companion

import io.github.jarvis.companion.data.VpnHint
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VpnHintTest {
    @Test fun showsOnlyWhenPairedDisconnectedAndNoVpn() {
        assertTrue(VpnHint.show(paired = true, connected = false, vpnActive = false))
        assertFalse(VpnHint.show(paired = false, connected = false, vpnActive = false))
        assertFalse(VpnHint.show(paired = true, connected = true, vpnActive = false))
        assertFalse(VpnHint.show(paired = true, connected = false, vpnActive = true))
    }
}
