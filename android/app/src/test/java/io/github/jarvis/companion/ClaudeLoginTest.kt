package io.github.jarvis.companion

import io.github.jarvis.companion.data.ClaudeLoginLogic
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** R09: the Server page's Claude login card model (`GET /admin/claude`). */
class ClaudeLoginTest {
    @Test
    fun parsesStatusAndWaitingLogin() {
        val c = ClaudeLoginLogic.parse(
            JSONObject(
                """{"line":"Claude: not logged in · checked 14:05","needs_login":true,"token_stored":false,
                "status":{"logged_in":false,"method":"","checked_at":"2026-12-11T14:05:09+01:00"},
                "flow":{"state":"waiting_code","url":"https://claude.ai/oauth/authorize?x=1","expires_in":590}}""",
            ),
        )
        assertEquals(false, c.loggedIn)
        assertTrue(c.needsLogin)
        assertEquals("14:05", c.checkedHhMm)
        assertTrue(c.waitingForCode)
        assertEquals("https://claude.ai/oauth/authorize?x=1", c.url)
    }

    @Test
    fun loggedInWithoutFlowAndNoCheckYet() {
        val c = ClaudeLoginLogic.parse(JSONObject("""{"status":{"logged_in":true,"method":"subscription","checked_at":"2026-12-11T09:30:00"},"flow":{"state":"done"}}"""))
        assertEquals(true, c.loggedIn)
        assertEquals("subscription", c.method)
        assertEquals("09:30", c.checkedHhMm)
        assertFalse(c.waitingForCode)
        val none = ClaudeLoginLogic.parse(JSONObject("""{"status":null,"flow":{"state":"idle"}}"""))
        assertNull(none.loggedIn)
        assertEquals("", none.checkedHhMm)
        assertEquals("idle", none.flowState)
    }

    @Test
    fun onlyHttpsSignInLinksAreKept() {
        val c = ClaudeLoginLogic.parse(JSONObject("""{"flow":{"state":"waiting_code","url":"javascript:alert(1)"}}"""))
        assertEquals("", c.url)
        assertFalse(c.waitingForCode)
    }

    @Test
    fun apiKeysAreRefusedOnThePhone() {
        assertTrue(ClaudeLoginLogic.isApiKey("  sk-ant-api03-abc"))
        assertTrue(ClaudeLoginLogic.isApiKey("sk-ant-admin01-abc"))
        assertFalse(ClaudeLoginLogic.isApiKey("sk-ant-oat01-abc"))
        assertEquals("tok", ClaudeLoginLogic.clean("  tok \n"))
    }
}
