package io.github.jarvis.companion

import io.github.jarvis.companion.assist.AssistLogic
import io.github.jarvis.companion.capture.CaptureLogic
import io.github.jarvis.companion.widget.AskError
import io.github.jarvis.companion.widget.AskPhase
import io.github.jarvis.companion.widget.AskState
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureAssistTest {
    @Test fun resultParsesAndConfirms() {
        val r = CaptureLogic.parse(JSONObject("""{"routed_to":"shopping","label":"shopping","id":4,"undo_token":"abc","via":"rules","summary":"Milch"}"""))
        assertEquals("shopping", r.routedTo)
        assertEquals(4, r.id)
        assertEquals("abc", r.undoToken)
        assertEquals("→ shopping ✓", CaptureLogic.confirmation(r))
    }

    @Test fun unsureRoutingSaysSo() {
        val r = CaptureLogic.parse(JSONObject("""{"routed_to":"note","label":"notes","id":null,"undo_token":"t","via":"fallback","note":"Not sure where this belongs: saved as a note."}"""))
        assertNull(r.id)
        assertEquals("→ notes ✓ · Not sure where this belongs: saved as a note.", CaptureLogic.confirmation(r))
    }

    @Test fun sharedTextJoinsSubjectAndBody() {
        assertEquals("Title: https://x.org", CaptureLogic.fromShare("Title", "https://x.org"))
        assertEquals("https://x.org", CaptureLogic.fromShare(null, " https://x.org "))
        assertEquals("same", CaptureLogic.fromShare("same", "same"))
        assertEquals(CaptureLogic.MAX_CHARS, CaptureLogic.fromShare(null, "a".repeat(5000)).length)
        assertFalse(CaptureLogic.sendable("  "))
    }

    @Test fun overlayFollowsTheAskState() {
        val t0 = 1_000L
        val listening = AskState().startRecording(t0)
        val m = AssistLogic.overlay(listening, t0 + 3_000, micGranted = true, S)
        assertTrue(m.canSend && m.listening)
        assertEquals("Listening… 0:03", m.headline)

        val streaming = AskState(AskPhase.STREAMING, transcript = "q", answer = "Hel", since = t0)
        val s = AssistLogic.overlay(streaming, t0, micGranted = true, S)
        assertEquals("Hel", s.body)
        assertFalse(s.canSend)

        val done = AskState(AskPhase.ANSWER, answer = "Hello", since = t0)
        assertTrue(AssistLogic.overlay(done, t0, true, S).canAskAgain)
        val failed = AskState(AskPhase.ERROR, error = AskError.NOTHING_HEARD, since = t0)
        assertEquals("I did not hear anything.", AssistLogic.overlay(failed, t0, true, S).body)
    }

    @Test fun withoutMicrophoneTheOverlayAsksToOpenTheApp() {
        val m = AssistLogic.overlay(AskState(), 0, micGranted = false, S)
        assertTrue(m.needsMic)
        assertFalse(m.canSend)
    }

    @Test fun assistantSettingsFallBackToDefaultApps() {
        assertEquals("android.settings.VOICE_INPUT_SETTINGS", AssistLogic.DEFAULT_ASSISTANT_SETTINGS.first())
        assertTrue(AssistLogic.DEFAULT_ASSISTANT_SETTINGS.size >= 2)
        assertTrue("Device assistance app" in AssistLogic.LIMITS)
    }
}
