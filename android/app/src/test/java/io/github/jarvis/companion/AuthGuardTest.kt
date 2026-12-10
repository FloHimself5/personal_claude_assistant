package io.github.jarvis.companion

import io.github.jarvis.companion.data.AuthDecision
import io.github.jarvis.companion.data.AuthGuard
import io.github.jarvis.companion.data.DashboardLinks
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AuthGuardTest {
    private val base = "https://host.example.ts.net"

    @Test
    fun detectsAuthLossOnlyFromServer() {
        assertTrue(AuthGuard.isAuthLoss(base, "$base/panel/health", 401, null))
        assertTrue(AuthGuard.isAuthLoss(base, "$base/health-data", 200, mapOf("X-Auth-Required" to "dashboard")))
        assertTrue(AuthGuard.isAuthLoss(base, "$base/", 401, mapOf("x-auth-required" to "dashboard")))
        assertFalse(AuthGuard.isAuthLoss(base, "$base/panel/health", 500, mapOf("Content-Type" to "text/html")))
        assertFalse(AuthGuard.isAuthLoss(base, "$base/panel/health", 403, null))
        assertFalse(AuthGuard.isAuthLoss(base, "https://evil.example/", 401, null))
    }

    @Test
    fun detectsSignInPageMarker() {
        assertTrue(AuthGuard.isSignInMarker("\"required\""))
        assertFalse(AuthGuard.isSignInMarker("\"\""))
        assertFalse(AuthGuard.isSignInMarker("null"))
        assertFalse(AuthGuard.isSignInMarker(null))
    }

    @Test
    fun debouncesBurstsAndGivesUpAfterThreeInFiveMinutes() {
        val g = AuthGuard()
        assertEquals(AuthDecision.SIGN_IN, g.onAuthLoss(0))
        assertEquals(AuthDecision.IGNORE, g.onAuthLoss(500)) // other panels' 401 in the same burst
        assertEquals(AuthDecision.SIGN_IN, g.onAuthLoss(60_000))
        assertEquals(AuthDecision.SIGN_IN, g.onAuthLoss(120_000))
        assertEquals(AuthDecision.GIVE_UP, g.onAuthLoss(180_000))
        assertEquals(AuthDecision.SIGN_IN, g.onAuthLoss(301_000)) // the first attempt left the window
        g.reset()
        assertEquals(AuthDecision.SIGN_IN, g.onAuthLoss(302_000))
    }

    @Test
    fun quickLinksAreServerPaths() {
        assertEquals(listOf("Overview", "Health", "Files", "Jobs", "Errors"), DashboardLinks.QUICK.map { it.first })
        assertTrue(DashboardLinks.QUICK.all { it.second.startsWith("/") })
    }
}
