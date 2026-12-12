package io.github.jarvis.companion

import io.github.jarvis.companion.connections.LidlLogic
import io.github.jarvis.companion.connections.LidlLogic.Action
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LidlLogicTest {
    @Test fun appSchemeRedirectIsACallback() {
        assertTrue(LidlLogic.isCallback("com.lidlplus.app://callback?code=abc&state=s1"))
        assertTrue(LidlLogic.isCallback("COM.LIDLPLUS.APP://callback"))
        assertEquals(Action.CALLBACK, LidlLogic.action("com.lidlplus.app://callback?code=abc"))
    }

    @Test fun otherCustomSchemesNeedACodeOrError() {
        assertTrue(LidlLogic.isCallback("myapp://cb?code=1"))
        assertTrue(LidlLogic.isCallback("myapp://cb#error=access_denied"))
        assertFalse(LidlLogic.isCallback("myapp://cb"))
        assertEquals(Action.BLOCK, LidlLogic.action("intent://x#Intent;end"))
        assertEquals(Action.BLOCK, LidlLogic.action("tel:123"))
    }

    @Test fun webPagesStayInTheView() {
        assertEquals(Action.LOAD, LidlLogic.action("https://accounts.example.com/login?code=1"))
        assertFalse(LidlLogic.isCallback("https://accounts.example.com/cb?code=1"))
        assertEquals(Action.LOAD, LidlLogic.action("http://example.com"))
        assertEquals(Action.BLOCK, LidlLogic.action("not a url"))
    }

    @Test fun onlyHttpsAuthUrlsOpen() {
        assertTrue(LidlLogic.canOpen("https://auth.example.com/authorize?x=1"))
        assertFalse(LidlLogic.canOpen("http://auth.example.com"))
        assertFalse(LidlLogic.canOpen("javascript:alert(1)"))
        assertFalse(LidlLogic.canOpen(""))
    }

    @Test fun syncResultLine() {
        assertEquals(listOf("new_many" to 2, "confirm" to 1), LidlLogic.resultParts(2, 1, 0))
        assertEquals(listOf("new_one" to 1, "review" to 3), LidlLogic.resultParts(1, 0, 3))
        assertEquals(listOf("none" to 0), LidlLogic.resultParts(0, 0, 0))
    }

    @Test fun syncFailureKeys() {
        assertEquals("wait", LidlLogic.failureKey(429))
        assertEquals("running", LidlLogic.failureKey(409))
        assertEquals(null, LidlLogic.failureKey(502))
        assertEquals(null, LidlLogic.failureKey(null))
    }
}
