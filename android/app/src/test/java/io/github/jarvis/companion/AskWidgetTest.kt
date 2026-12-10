package io.github.jarvis.companion

import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.widget.AskPhase
import io.github.jarvis.companion.widget.AskReply
import io.github.jarvis.companion.widget.AskReplyTracker
import io.github.jarvis.companion.widget.AskState
import io.github.jarvis.companion.widget.AskText
import io.github.jarvis.companion.widget.SilenceDetector
import io.github.jarvis.companion.widget.SilenceDetector.Verdict
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class AskWidgetTest {
    @Test fun happyPath() {
        var s = AskState()
        s = s.startRecording(1)
        assertEquals(AskPhase.LISTENING, s.phase)
        s = s.stopRecording(2)
        assertEquals(AskPhase.SENDING, s.phase)
        s = s.uploaded("", 3)
        assertEquals(AskPhase.THINKING, s.phase)
        s = s.transcribed(" what time is it ")
        assertEquals("what time is it", s.transcript)
        s = s.answered(" It is noon. ", 4)
        assertEquals(AskPhase.ANSWER, s.phase)
        assertEquals("It is noon.", s.answer)
        assertEquals(AskPhase.IDLE, s.tidied(4 + AskState.ANSWER_TTL_MS + 1).phase)
    }

    @Test fun answerStaysTenMinutes() {
        val s = AskState().startRecording(0).stopRecording(0).uploaded("", 0).answered("x", 1_000)
        assertEquals(AskPhase.ANSWER, s.tidied(1_000 + AskState.ANSWER_TTL_MS).phase)
        assertEquals(AskState.ANSWER_TTL_MS + 1, s.expiresIn(1_000))
    }

    @Test fun editedAnswerKeepsClock() {
        val s = AskState().startRecording(0).stopRecording(0).uploaded("", 0).answered("a", 10).answered("b", 99)
        assertEquals("b", s.answer)
        assertEquals(10L, s.since)
    }

    @Test fun illegalTransitionsAreIgnored() {
        val s = AskState()
        assertEquals(s, s.stopRecording(1))
        assertEquals(s, s.uploaded("x", 1))
        assertEquals(s, s.answered("x", 1))
        val busy = AskState().startRecording(1)
        assertEquals(busy, busy.startRecording(5)) // second tap while listening does not restart
    }

    @Test fun errorAndRetry() {
        val e = AskState().startRecording(1).failed("Offline", 2)
        assertEquals(AskPhase.ERROR, e.phase)
        assertEquals("Offline", e.error)
        assertEquals(AskPhase.IDLE, e.tidied(2 + AskState.ERROR_TTL_MS + 1).phase)
        assertEquals(AskPhase.LISTENING, e.startRecording(10).phase) // mic works again straight away
        assertEquals(AskState(), e.cancelled())
    }

    @Test fun orphanedRoundTripHeals() {
        val s = AskState().startRecording(0)
        assertEquals(AskPhase.LISTENING, s.tidied(10_000).phase)
        assertEquals(AskPhase.IDLE, s.tidied(AskState.MAX_RECORD_MS + AskState.GRACE_MS + 1).phase)
        assertNull(AskState().expiresIn(0))
    }

    @Test fun silenceEndsRecordingAfterSpeech() {
        val d = SilenceDetector(0)
        assertEquals(Verdict.CONTINUE, d.feed(0f, 1_000))
        assertEquals(Verdict.CONTINUE, d.feed(0.3f, 2_000))
        assertEquals(Verdict.CONTINUE, d.feed(0.0f, 3_900))
        assertEquals(Verdict.SEND, d.feed(0.0f, 4_000))
    }

    @Test fun noSpeechGivesUpAndMaxLengthSends() {
        assertEquals(Verdict.GIVE_UP, SilenceDetector(0).feed(0f, 7_000))
        val d = SilenceDetector(0)
        d.feed(0.5f, 100)
        assertEquals(Verdict.CONTINUE, d.feed(0.5f, AskState.MAX_RECORD_MS - 1))
        assertEquals(Verdict.SEND, d.feed(0.5f, AskState.MAX_RECORD_MS))
    }

    private fun msg(id: String, role: String, text: String, audio: String? = null) =
        Message(id = id, role = role, text = text, created = 0.0, audioUrl = audio)

    @Test fun trackerPicksTranscriptAndAnswer() {
        val t = AskReplyTracker()
        assertNull(t.onEvent("message.created", msg("9", "assistant", "old news"))) // buffered, before bind
        assertEquals(emptyList<AskReply>(), t.bind("10").filter { it is AskReply.Transcript })
        assertEquals(AskReply.Transcript("hello"), t.onEvent("message.edited", msg("10", "user", "hello")))
        assertNull(t.onEvent("message.created", msg("7", "assistant", "older")))
        val a = t.onEvent("message.created", msg("11", "assistant", "Hi!")) as AskReply.Answer
        assertEquals("Hi!", a.text)
        assertNull(t.onEvent("message.created", msg("12", "assistant", "someone else"))) // only the first reply
        val spoken = t.onEvent("message.edited", msg("11", "assistant", "Hi!", "/f/1")) as AskReply.Answer
        assertEquals("/f/1", spoken.audioUrl)
        assertNull(t.onEvent("job.updated", msg("13", "assistant", "x")))
    }

    @Test fun trackerReplaysEarlyReply() {
        val t = AskReplyTracker()
        t.onEvent("message.created", msg("21", "assistant", "fast answer"))
        val replay = t.bind("20")
        assertNotNull(replay.firstOrNull { it is AskReply.Answer })
    }

    @Test fun paragraphsSplitForScrolling() {
        assertEquals(listOf("a", "b", "c"), AskText.paragraphs("a\n\nb\n c "))
    }
}
