package io.github.jarvis.companion

import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.ServerChange
import io.github.jarvis.companion.data.ServerChangeResult
import io.github.jarvis.companion.data.ServerProbe
import java.io.IOException
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ServerChangeTest {
    private class Probe(val health: Exception? = null, val auth: Exception? = null) : ServerProbe {
        val calls = mutableListOf<String>()
        override suspend fun healthz(url: String) { calls += "health:$url"; health?.let { throw it } }
        override suspend fun authenticated(url: String) { calls += "auth:$url"; auth?.let { throw it } }
    }

    private fun check(input: String, p: ServerProbe, cur: String? = "http://old.example:8080") =
        runBlocking { ServerChange.check(input, cur, p) }

    @Test fun normalisesHostPortAndUrl() {
        assertEquals("http://192.168.1.5:8080", ServerChange.normalise(" 192.168.1.5:8080/ "))
        assertEquals("http://deck:8080", ServerChange.normalise("deck:8080"))
        assertEquals("http://deck.local", ServerChange.normalise("deck.local"))
        assertEquals("https://jarvis.example.com", ServerChange.normalise("jarvis.example.com"))
        assertEquals("https://jarvis.example.com", ServerChange.normalise("HTTPS://Jarvis.Example.com/"))
        assertEquals("http://deck:8080/sub", ServerChange.normalise("http://deck:8080/sub/"))
    }

    @Test fun rejectsGarbage() {
        assertNull(ServerChange.normalise(""))
        assertNull(ServerChange.normalise("a b"))
        assertNull(ServerChange.normalise("ftp://host"))
        assertNull(ServerChange.normalise("http://"))
    }

    @Test fun hostLabelHidesSchemeAndPath() {
        assertEquals("deck:8080", ServerChange.hostLabel("http://deck:8080/x"))
        assertEquals("–", ServerChange.hostLabel(null))
    }

    @Test fun bothChecksPassGivesOk() {
        val p = Probe()
        assertEquals(ServerChangeResult.Ok("http://deck:8080"), check("deck:8080", p))
        assertEquals(listOf("health:http://deck:8080", "auth:http://deck:8080"), p.calls)
    }

    @Test fun unauthorizedMeansRepair() {
        assertEquals(ServerChangeResult.NeedsRepair, check("deck:8080", Probe(auth = ApiException(401, "no"))))
        assertEquals(ServerChangeResult.NeedsRepair, check("deck:8080", Probe(auth = ApiException(403, "no"))))
    }

    @Test fun networkFailureKeepsOldAddress() {
        assertEquals(ServerChangeResult.Failed("timeout"), check("deck:8080", Probe(health = IOException("timeout"))))
        assertEquals(ServerChangeResult.Failed("boom"), check("deck:8080", Probe(auth = ApiException(500, "boom"))))
    }

    @Test fun invalidAndSameNeverProbe() {
        val p = Probe()
        assertEquals(ServerChangeResult.Invalid, check("a b", p))
        assertEquals(ServerChangeResult.Same, check("old.example:8080/", p))
        assertEquals(emptyList<String>(), p.calls)
    }
}
