package io.github.jarvis.companion.data

/** When to tell the user that Jarvis needs Tailscale: paired, live link down, and no VPN active on the phone. */
object VpnHint {
    fun show(paired: Boolean, connected: Boolean, vpnActive: Boolean): Boolean = paired && !connected && !vpnActive
}
