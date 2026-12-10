package io.github.jarvis.companion

import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.widget.AskPhase
import io.github.jarvis.companion.widget.AskReply
import io.github.jarvis.companion.widget.AskReplyTracker
import io.github.jarvis.companion.widget.AskState
import io.github.jarvis.companion.widget.AskPaging
import io.github.jarvis.companion.widget.AskText
import io.github.jarvis.companion.widget.AskWait
import io.github.jarvis.companion.widget.ResumePoint
import io.github.jarvis.companion.widget.SilenceDetector
import io.github.jarvis.companion.widget.UpdateThrottle
import io.github.jarvis.companion.widget.SilenceDetector.Verdict
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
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
        assertEquals(AskPhase.STREAMING, s.phase)
        s = s.finished(5)
        assertEquals(AskPhase.ANSWER, s.phase)
        assertEquals("It is noon.", s.answer)
        assertEquals(AskPhase.IDLE, s.tidied(5 + AskState.ANSWER_TTL_MS + 1).phase)
    }

    @Test fun answerStaysTenMinutes() {
        val s = AskState().startRecording(0).stopRecording(0).uploaded("", 0).answered("x", 1_000).finished(1_000)
        assertEquals(AskPhase.ANSWER, s.tidied(1_000 + AskState.ANSWER_TTL_MS).phase)
        assertEquals(AskState.ANSWER_TTL_MS + 1, s.expiresIn(1_000))
    }

    @Test fun editedAnswerKeepsClock() {
        val s = AskState().startRecording(0).stopRecording(0).uploaded("", 0).answered("a", 10).finished(20).answered("b", 99)
        assertEquals("b", s.answer)
        assertEquals(20L, s.since)
    }

    @Test fun illegalTransitionsAreIgnored() {
        val s = AskState()
        assertEquals(s, s.stopRecording(1))
        assertEquals(s, s.uploaded("x", 1))
        assertEquals(s, s.answered("x", 1))
        assertEquals(s, s.finished(1))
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
        val spoken = t.onEvent("message.edited", msg("11", "assistant", "Hi!", "/f/1")) as AskReply.Answer
        assertEquals("/f/1", spoken.audioUrl)
        val more = t.onEvent("message.created", msg("12", "assistant", "Part two")) as AskReply.Answer // long replies span messages
        assertEquals("Hi!\n\nPart two", more.text)
        assertEquals("Hi!", (t.onDeleted("12") as AskReply.Answer).text)
        assertNull(t.onDeleted("99"))
        assertNull(t.onEvent("job.updated", msg("13", "assistant", "x")))
    }

    @Test fun trackerReplaysEarlyReply() {
        val t = AskReplyTracker()
        t.onEvent("message.created", msg("21", "assistant", "fast answer"))
        val replay = t.bind("20")
        assertNotNull(replay.firstOrNull { it is AskReply.Answer })
    }

    @Test fun resumePointOnlyMovesForward() {
        val r = ResumePoint(40)
        r.seen(45)
        r.seen(43) // stale frame
        assertEquals(45L, r.last)
        val fresh = ResumePoint(null) // no baseline: first frame sets it
        fresh.seen(7)
        assertEquals(7L, fresh.last)
    }

    @Test fun replyAfterReconnectStillAnswers() {
        // upload returns id 20; the stream drops, the resumed one delivers transcript + reply in one burst
        val t = AskReplyTracker()
        val burst = listOf(
            "message.created" to msg("20", "user", ""),
            "message.edited" to msg("20", "user", "what time is it"),
            "message.created" to msg("21", "assistant", "Noon."),
        )
        burst.forEach { (ty, m) -> assertNull(t.onEvent(ty, m)) } // not bound yet: buffered
        val out = t.bind("20")
        assertEquals(AskReply.Transcript("what time is it"), out.filterIsInstance<AskReply.Transcript>().last())
        assertEquals("Noon.", out.filterIsInstance<AskReply.Answer>().single().text)
    }

    @Test fun paragraphsSplitForScrolling() {
        assertEquals(listOf("a", "b", "c"), AskText.paragraphs("a\n\nb\n c "))
    }

    @Test fun progressTextWalksThroughTheSteps() {
        var s = AskState().startRecording(0)
        assertEquals("Listening… 0:03", s.progress(3_000))
        assertEquals("Listening… 1:05", s.progress(65_000))
        s = s.stopRecording(10_000)
        assertEquals("Sending…", s.progress(10_500))
        s = s.uploaded("", 11_000)
        assertEquals("Transcribing…", s.progress(11_500))
        s = s.transcribed("hi")
        assertEquals("Thinking… 5 s", s.progress(16_000))
        s = s.answered("Hel", 17_000)
        assertEquals("Answering…", s.progress(17_500))
    }

    @Test fun stallAfterThirtySecondsWithoutEvents() {
        val s = AskState().startRecording(0).stopRecording(0).uploaded("hi", 0)
        assertFalse(s.stalled(29_999))
        assertEquals("Still thinking… 30 s", s.progress(30_000))
        assertEquals("Thinking… 40 s", s.touched(35_000).progress(40_000)) // a typing event revives it
        assertTrue(s.touched(35_000).stalled(65_000))
    }

    @Test fun cancelFromEveryState() {
        val states = listOf(
            AskState().startRecording(0),
            AskState().startRecording(0).stopRecording(1),
            AskState().startRecording(0).stopRecording(1).uploaded("x", 2),
            AskState().startRecording(0).stopRecording(1).uploaded("x", 2).answered("a", 3),
            AskState().startRecording(0).stopRecording(1).uploaded("x", 2).answered("a", 3).finished(4),
            AskState().failed("e", 1),
        )
        states.forEach { assertEquals(AskState(), it.cancelled()) }
        assertTrue(states.take(4).all { it.busy })
    }

    @Test fun tapWhileBusyShowsNotice() {
        val s = AskState().startRecording(0).stopRecording(1).uploaded("x", 2)
        val t = s.busyTap(10_000)
        assertEquals(AskPhase.THINKING, t.phase)
        assertEquals("Still working… ✕ to cancel", t.progress(11_000))
        assertEquals("Thinking… 15 s", t.progress(16_000)) // notice fades
        val listening = AskState().startRecording(0)
        assertEquals(listening, listening.busyTap(5)) // while listening the tap sends instead
        assertEquals(AskState(), AskState().busyTap(5))
    }

    @Test fun streamingAccumulatesAndNeverShrinks() {
        val t = AskReplyTracker()
        t.bind("10")
        var s = AskState().startRecording(0).stopRecording(1).uploaded("x", 2)
        listOf("Hel", "Hello wor", "Hello world").forEach { part ->
            val a = t.onEvent("message.edited", msg("11", "assistant", part)) as AskReply.Answer
            s = s.answered(a.text, 5)
        }
        assertEquals("Hello world", s.answer)
        assertNull(t.onEvent("message.edited", msg("11", "assistant", "Hello"))) // stale shorter frame
        assertEquals(AskPhase.STREAMING, s.phase)
        assertEquals(AskPhase.ANSWER, s.finished(9).phase)
        // an audio-only edit still passes
        assertNotNull(t.onEvent("message.edited", msg("11", "assistant", "", "/f/2")))
    }

    @Test fun throttleCoalescesUpdates() {
        val t = UpdateThrottle(500)
        assertTrue(t.tryAcquire(1_000))
        assertFalse(t.tryAcquire(1_200))
        assertFalse(t.tryAcquire(1_499))
        assertTrue(t.tryAcquire(1_500))
        assertTrue(t.tryAcquire(1_501, force = true))
    }

    // The server echoes the transcript as an ASSISTANT message before the real reply: it must never be the answer.
    @Test fun transcriptEchoIsNotTheAnswer() {
        val t = AskReplyTracker()
        t.bind("30")
        assertNull(t.onEvent("message.created", msg("30", "user", "")))
        val echo = t.onEvent("message.created", msg("31", "assistant", "\uD83C\uDF99\uFE0F \"Find me two job offerings.\""))
        assertEquals(AskReply.Transcript("Find me two job offerings."), echo)
        val a = t.onEvent("message.created", msg("32", "assistant", "Here are two")) as AskReply.Answer
        assertEquals("Here are two", a.text)
        assertEquals("Here are two offers.", (t.onEvent("message.edited", msg("32", "assistant", "Here are two offers.")) as AskReply.Answer).text)
    }

    @Test fun echoParsing() {
        assertEquals("hi there", AskText.echo("\uD83C\uDF99\uFE0F \"hi there\""))
        assertEquals("a \"quoted\" word", AskText.echo("\uD83C\uDF99 \"a \"quoted\" word\""))
        assertNull(AskText.echo("He said \"hi\""))
        assertNull(AskText.echo("\uD83C\uDF99\uFE0F \"\""))
    }

    @Test fun waitSurvivesLongSilentAgentTurn() {
        val w = AskWait(wantAudio = false, now = 0)
        w.typing(true, 1_000) // transcribing
        w.typing(false, 3_000)
        assertFalse(w.done(3_000 + AskState.REPLY_TIMEOUT_MS - 1))
        w.typing(true, 4_000) // the agent turn: silent for minutes
        assertFalse(w.done(4_000 + AskState.WORKING_MS - 1))
        assertTrue(w.done(4_000 + AskState.WORKING_MS))
        assertFalse(w.answered)
    }

    @Test fun waitEndsWhenTheTurnEnds() {
        val w = AskWait(wantAudio = false, now = 0)
        w.typing(true, 1_000)
        w.answer(false, 5_000) // first streamed text, then a quiet tool call
        assertFalse(w.complete(60_000))
        assertFalse(w.done(60_000))
        w.answer(false, 61_000)
        w.typing(false, 61_500)
        assertTrue(w.complete(61_500))
        assertTrue(w.done(61_500))
    }

    @Test fun waitForSpokenVersion() {
        val w = AskWait(wantAudio = true, now = 0)
        w.typing(true, 1_000)
        w.answer(false, 2_000)
        w.typing(false, 2_100)
        assertTrue(w.complete(2_100)) // shown as the answer right away
        assertFalse(w.done(2_100 + AskState.AUDIO_WAIT_MS - 1))
        assertEquals(AskState.AUDIO_WAIT_MS, w.nextWake(2_100))
        w.answer(true, 9_000)
        assertTrue(w.done(9_000))
        val never = AskWait(wantAudio = true, now = 0)
        never.answer(false, 10)
        never.typing(false, 20)
        assertTrue(never.done(20 + AskState.AUDIO_WAIT_MS))
    }

    @Test fun waitSettlesWithoutTypingSignal() {
        val w = AskWait(wantAudio = false, now = 0)
        w.typing(true, 100)
        w.typing(false, 200) // non-streamed reply: typing ends before the message is posted
        w.answer(false, 300)
        assertFalse(w.complete(300))
        assertEquals(AskState.SETTLE_MS, w.nextWake(300))
        assertTrue(w.complete(300 + AskState.SETTLE_MS))
        assertTrue(w.done(300 + AskState.SETTLE_MS))
        val lost = AskWait(wantAudio = false, now = 0)
        lost.typing(true, 100)
        lost.answer(false, 200)
        lost.reconnected() // the typing-off frame may be gone with the dropped stream
        assertTrue(lost.done(200 + AskState.SETTLE_MS))
        assertFalse(AskWait(false, 0).done(AskState.REPLY_TIMEOUT_MS - 1))
        assertTrue(AskWait(false, 0).done(AskState.REPLY_TIMEOUT_MS))
    }

    @Test fun thinkingStateOutlivesALongTurn() {
        val s = AskState().startRecording(0).stopRecording(0).uploaded("hi", 0).touched(100_000)
        assertEquals(AskPhase.THINKING, s.tidied(100_000 + AskState.WORKING_MS).phase)
        assertEquals(AskPhase.IDLE, s.tidied(100_000 + AskState.WORKING_MS + AskState.GRACE_MS + 1).phase)
    }

    private val long = (1..40).joinToString(" ") { "Sentence number $it is here." }

    @Test fun pagingFitsMoreInTallerWidgets() {
        val p1 = AskPaging.charsPerPage(435f, 100f, 12)
        val p2 = AskPaging.charsPerPage(435f, 200f, 12)
        val p3 = AskPaging.charsPerPage(435f, 300f, 14)
        assertTrue(p1 in 100..300)
        assertTrue(p2 > p1 && p3 > p1)
        val pages1 = AskPaging.paginate(long, p1)
        assertTrue(pages1.size > AskPaging.paginate(long, p2).size)
        assertTrue(pages1.all { it.length <= p1 })
        assertEquals(long.replace(" ", ""), pages1.joinToString("").replace(" ", ""))
    }

    @Test fun pagingShortAnswerIsOnePage() {
        assertEquals(listOf("hi"), AskPaging.paginate("hi", 200))
        assertEquals(listOf(""), AskPaging.paginate("", 200))
    }

    @Test fun pageTurnStaysInBounds() {
        assertEquals(0, AskPaging.turn(0, -1, 3))
        assertEquals(1, AskPaging.turn(0, 1, 3))
        assertEquals(2, AskPaging.turn(2, 1, 3))
        assertEquals(0, AskPaging.clamp(5, 0))
    }
}
