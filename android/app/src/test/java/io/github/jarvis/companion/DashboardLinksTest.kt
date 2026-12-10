package io.github.jarvis.companion

import io.github.jarvis.companion.data.DashboardLinks
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class DashboardLinksTest {
    private val base = "https://host.example.ts.net"

    @Test
    fun sameOriginOnlyForServer() {
        assertTrue(DashboardLinks.sameOrigin(base, "https://host.example.ts.net/files?q=x"))
        assertTrue(DashboardLinks.sameOrigin(base, "https://HOST.example.ts.net:443/"))
        assertFalse(DashboardLinks.sameOrigin(base, "http://host.example.ts.net/"))
        assertFalse(DashboardLinks.sameOrigin(base, "https://host.example.ts.net:8443/"))
        assertFalse(DashboardLinks.sameOrigin(base, "https://evil.example/"))
        assertFalse(DashboardLinks.sameOrigin(base, "https://host.example.ts.net.evil.example/"))
        assertFalse(DashboardLinks.sameOrigin(base, "file:///sdcard/x"))
        assertFalse(DashboardLinks.sameOrigin(base, "javascript:alert(1)"))
    }

    @Test
    fun nextPathKeepsPageButNotLogin() {
        assertEquals("/files?q=a%20b", DashboardLinks.nextPath(base, "$base/files?q=a%20b"))
        assertEquals("/", DashboardLinks.nextPath(base, "$base/app-login?t=x"))
        assertEquals("/", DashboardLinks.nextPath(base, "https://evil.example/files"))
        assertEquals("/", DashboardLinks.nextPath(base, null))
    }

    @Test
    fun loginUrlAddsEncodedNext() {
        assertEquals("$base/app-login?t=abc", DashboardLinks.loginUrl("$base/", "/app-login?t=abc", "/"))
        assertEquals(
            "$base/app-login?t=abc&next=%2Ffiles%3Fq%3Dx",
            DashboardLinks.loginUrl(base, "/app-login?t=abc", "/files?q=x"),
        )
    }
}
