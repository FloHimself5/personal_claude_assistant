package io.github.jarvis.companion.data

/**
 * "Jarvis server not reachable": the phone has a VPN/network but the server's `/healthz` does not answer.
 * Distinct from [VpnHint] (no VPN). Cached pages and the outbox keep working; this is only a slim hint.
 */
object ServerReach {
    const val THRESHOLD_MS = 20_000L

    /** [failingSince]: when the health pings started failing (null = last ping ok / none yet). */
    fun show(paired: Boolean, connected: Boolean, vpnActive: Boolean, failingSince: Long?, now: Long, thresholdMs: Long = THRESHOLD_MS): Boolean =
        paired && !connected && vpnActive && failingSince != null && now - failingSince >= thresholdMs

    /** Next failing-since after one ping: cleared on success, kept (or started) on failure. */
    fun track(failingSince: Long?, ok: Boolean, now: Long): Long? = if (ok) null else failingSince ?: now
}
