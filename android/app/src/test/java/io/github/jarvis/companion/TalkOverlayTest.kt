package io.github.jarvis.companion

import io.github.jarvis.companion.data.Button
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.Notice
import io.github.jarvis.companion.ui.OrbState
import io.github.jarvis.companion.widget.AskChoice
import io.github.jarvis.companion.widget.AskError
import io.github.jarvis.companion.widget.AskPhase
import io.github.jarvis.companion.widget.AskReply
import io.github.jarvis.companion.widget.AskReplyTracker
import io.github.jarvis.companion.widget.AskState
import io.github.jarvis.companion.widget.AskWait
import io.github.jarvis.companion.widget.NextUp
import io.github.jarvis.companion.widget.OrbTap
import io.github.jarvis.companion.widget.TalkFace
import io.github.jarvis.companion.widget.TalkFix
import io.github.jarvis.companion.widget.TalkLogic
import io.github.jarvis.companion.widget.TalkMode
import io.github.jarvis.companion.widget.TalkStart
import io.github.jarvis.companion.widget.TalkTurn
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** "Talk to Jarvis" over the home screen: what opens, what is drawn, approvals in the middle, and what stays private. */
class TalkOverlayTest {
    private val allow = Button("Allow", "allow", "")
    private val deny = Button("Deny", "deny", "")
    private val approval = AskChoice("12", listOf(allow, deny), blocking = true)
    private val answered = AskState(AskPhase.ANSWER, transcript = "When is the dentist?", answer = "At eleven.", since = 0)

    private fun view(st: AskState, speaking: Boolean = false, resendable: Boolean = false) = TalkLogic.view(st, speaking, resendable, 0, S)

    private fun msg(id: String, text: String, buttons: List<Button> = emptyList(), kind: String = "", open: Boolean = buttons.isNotEmpty()) =
        Message(id = id, role = "assistant", text = text, created = 0.0, actions = buttons, actionsOpen = open, notice = Notice(kind = kind))

    @Test fun openingDependsOnPairingCallAndPermission() {
        fun start(mode: TalkMode, paired: Boolean = true, mic: Boolean = true, call: Boolean = false) = TalkLogic.start(mode, paired, mic, call)
        assertEquals(TalkStart.LISTEN, start(TalkMode.VOICE))
        assertEquals(TalkStart.ASK_PERMISSION, start(TalkMode.VOICE, mic = false))
        assertEquals(TalkStart.IN_CALL, start(TalkMode.VOICE, mic = false, call = true)) // no permission dialog during a call
        assertEquals(TalkStart.KEYBOARD, start(TalkMode.TYPE, mic = false, call = true)) // typing needs neither
        assertEquals(TalkStart.UNPAIRED, start(TalkMode.TYPE, paired = false))
        assertEquals(TalkStart.UNPAIRED, start(TalkMode.VOICE, paired = false, mic = false))
        assertEquals(TalkStart.SHOW, start(TalkMode.SHOW))
    }

    @Test fun orbFollowsTheRoundTrip() {
        val listening = AskState().startRecording(0)
        assertEquals(OrbState.LISTENING, view(listening).orb)
        assertEquals(OrbTap.SEND, view(listening).tap)
        assertFalse(view(listening).canStop)
        val thinking = listening.stopRecording(0).uploaded("hi", 0)
        assertEquals(OrbState.THINKING, view(thinking).orb)
        assertEquals(OrbTap.NONE, view(thinking).tap)
        assertTrue(view(thinking).canStop && view(thinking).keepAwake)
        assertEquals(OrbState.IDLE, view(answered).orb)
        assertEquals(OrbTap.LISTEN, view(answered).tap)
        assertFalse(view(answered).keepAwake)
    }

    @Test fun tapWhileSpeakingInterrupts() {
        val v = view(answered, speaking = true)
        assertEquals(OrbState.SPEAKING, v.orb)
        assertEquals(OrbTap.INTERRUPT, v.tap)
        assertTrue(v.canStop && v.keepAwake)
        assertEquals("At eleven.", v.answer)
    }

    @Test fun everyErrorHasATextAndAWayOut() {
        for (e in AskError.entries) {
            val v = view(AskState().failed(e, 0))
            assertTrue("$e", v.error.isNotBlank())
            if (e != AskError.IN_CALL) assertTrue("$e", v.fixes.isNotEmpty())
        }
        assertEquals(listOf(TalkFix.OPEN_VPN, TalkFix.RESEND), view(AskState().failed(AskError.VPN_OFF, 0), resendable = true).fixes)
        assertEquals(listOf(TalkFix.LISTEN), view(AskState().failed(AskError.OFFLINE, 0)).fixes) // nothing recorded to send again
        assertEquals(OrbState.OFFLINE, view(AskState().failed(AskError.OFFLINE, 0)).orb)
    }

    @Test fun failedQuestionKeepsItsText() {
        val failed = AskState().startText("Buy milk", 0).failed(AskError.OFFLINE, 1)
        assertEquals("Buy milk", view(failed, resendable = true).transcript)
    }

    @Test fun typedQuestionSkipsRecording() {
        val s = AskState().startText("  Buy milk ", 5)
        assertEquals(AskPhase.SENDING, s.phase)
        assertEquals("Buy milk", s.transcript)
        assertEquals("Buy milk", s.uploaded("", 6).transcript)
        assertEquals(AskState(), AskState().startText("  ", 5))
        assertEquals(s, s.startText("second", 6)) // one at a time
    }

    @Test fun followUpMovesTheLastExchangeUp() {
        val asked = AskState().startRecording(9)
        val turns = TalkLogic.history(emptyList(), answered, asked)
        assertEquals(listOf(TalkTurn("When is the dentist?", "At eleven.")), turns)
        assertEquals(turns, TalkLogic.history(turns, asked, asked.stopRecording(10))) // only once
        assertEquals(turns, TalkLogic.history(emptyList(), answered, AskState().startText("And after?", 9)))
        assertEquals(emptyList<TalkTurn>(), TalkLogic.history(emptyList(), answered, answered.copy(answer = "At eleven. Bring the card.")))
        val open = answered.copy(choice = approval)
        assertEquals(emptyList<TalkTurn>(), TalkLogic.history(emptyList(), open, open.chosen(9))) // the same turn goes on
        var many = emptyList<TalkTurn>()
        repeat(30) { many = TalkLogic.history(many, answered, asked) }
        assertEquals(TalkLogic.MAX_TURNS, many.size)
    }

    @Test fun approvalInTheMiddleHoldsTheTurnOpen() {
        val t = AskReplyTracker()
        t.bind("10")
        val ask = t.onEvent("message.created", msg("12", "Send the mail to Sam?", listOf(allow, deny), kind = "needs_you")) as AskReply.Answer
        assertEquals(approval, ask.choice)

        val w = AskWait(wantAudio = false, now = 0)
        w.typing(true, 0)
        w.answer(false, 100)
        w.hold(true, 100)
        w.typing(false, 200)
        assertFalse(w.complete(200 + AskState.SETTLE_MS)) // the turn's end does not close an open question
        assertFalse(w.done(AskState.REPLY_TIMEOUT_MS))
        assertTrue(w.done(200 + AskState.WORKING_MS))

        val st = AskState().startText("Mail Sam", 0).uploaded("", 1).answered(ask.text, 2, ask.choice)
        val v = view(st)
        assertEquals(OrbState.NEEDS_YOU, v.orb)
        assertEquals(listOf(allow, deny), v.choices)
        assertEquals("Jarvis needs your answer", v.headline)

        // tapped: the buttons go, the same turn continues
        w.hold(false, 300)
        assertFalse(w.complete(300))
        assertTrue(w.complete(300 + AskState.SETTLE_MS))
        val on = st.chosen(3)
        assertEquals(AskPhase.THINKING, on.phase)
        assertNull(on.choice)
        val closed = t.onEvent("message.edited", msg("12", "Send the mail to Sam?", listOf(allow, deny), kind = "needs_you", open = false)) as AskReply.Answer
        assertNull(closed.choice)
        val sent = t.onEvent("message.created", msg("13", "Sent.")) as AskReply.Answer
        assertEquals("Send the mail to Sam?\n\nSent.", sent.text)
        assertEquals(setOf("12", "13"), t.ids)
    }

    @Test fun approvalAnsweredAfterItsTurnStartsAtThatMessage() {
        val t = AskReplyTracker()
        t.bind("12")
        assertNull(t.onEvent("message.edited", msg("12", "Send it?", listOf(allow), kind = "needs_you", open = false)))
        assertEquals("Sent.", (t.onEvent("message.created", msg("13", "Sent.")) as AskReply.Answer).text)
    }

    @Test fun ordinaryButtonsDoNotBlock() {
        val t = AskReplyTracker()
        t.bind("10")
        val a = t.onEvent("message.created", msg("11", "Done.", listOf(Button("Later", "Later", "")))) as AskReply.Answer
        assertFalse(a.choice!!.blocking)
        val v = view(AskState(AskPhase.ANSWER, answer = a.text, choice = a.choice))
        assertEquals(OrbState.IDLE, v.orb)
        assertEquals(1, v.choices.size) // still offered
    }

    @Test fun unrelatedMessagesAreNotTheAnswer() {
        val t = AskReplyTracker()
        t.bind("10")
        assertNull(t.onEvent("message.created", msg("11", "42 %", kind = "progress")))
        assertNull(t.onEvent("message.created", msg("12", "Quiz time", kind = "nudge")))
        assertNull(t.onEvent("message.created", msg("13", "Hi from Alex", kind = "conversation")))
        assertEquals("Here is your report", (t.onEvent("message.created", msg("14", "Here is your report", kind = "report")) as AskReply.Answer).text)
    }

    @Test fun streamingCursorIsNotShown() {
        val t = AskReplyTracker()
        t.bind("10")
        assertEquals("At ele", (t.onEvent("message.edited", msg("11", "At ele ▌")) as AskReply.Answer).text)
    }

    @Test fun closingDropsWhatRunsButKeepsAnOpenApproval() {
        assertEquals(AskState(), AskState().startRecording(0).closed(1))
        assertEquals(AskState(), AskState().startText("x", 0).uploaded("", 0).answered("half an ans", 0).closed(1))
        assertEquals(answered, answered.closed(1))
        val open = AskState().startText("x", 0).uploaded("", 0).answered("Send it?", 0, approval).closed(50)
        assertEquals(AskPhase.ANSWER, open.phase)
        assertEquals(TalkMode.SHOW, TalkFace.of(open, showText = false, S).mode) // the widget brings it back instead of recording
    }

    @Test fun widgetShowsNoMessageTextByDefault() {
        val asked = AskState().startText("secret question", 0)
        val states = listOf(
            answered,
            answered.copy(choice = approval, answer = "Send the mail to Sam?"),
            asked,
            asked.uploaded("", 0).answered("secret answer", 0),
            asked.failed(AskError.OFFLINE, 0),
        )
        for (st in states) {
            val f = TalkFace.of(st, showText = false, S)
            assertNull(f.answer)
            assertFalse(f.line.contains("secret") || f.line.contains("Sam") || f.line.contains("eleven"))
        }
        assertEquals("At eleven.", TalkFace.of(answered, showText = true, S).answer)
        assertNull(TalkFace.of(states[1], showText = true, S).answer) // an approval is only shown in the overlay
    }

    @Test fun nextLineIsShort() {
        val n = NextUp("Dentist", "today", "11:00", false, "Main St 1", null, null, null, false)
        assertEquals("today 11:00 · Dentist", TalkFace.nextLine(n, S))
        assertNull(TalkFace.nextLine(null, S))
    }

    @Test fun recordingStopsEarlyOnlyBeforeAnythingWasSaid() {
        assertTrue(TalkLogic.abandonRecording(unreachable = true, heard = false))
        assertFalse(TalkLogic.abandonRecording(unreachable = true, heard = true)) // the memo is kept for "Try again"
        assertFalse(TalkLogic.abandonRecording(unreachable = false, heard = false))
    }

    @Test fun overlayRepliesDoNotNotifyTwice() {
        assertTrue(TalkLogic.coveredByOverlay(live = true, seen = false, kind = ""))
        assertTrue(TalkLogic.coveredByOverlay(live = true, seen = false, kind = "needs_you"))
        assertFalse(TalkLogic.coveredByOverlay(live = true, seen = false, kind = "time_critical")) // reminders still ring
        assertFalse(TalkLogic.coveredByOverlay(live = false, seen = false, kind = ""))
        assertTrue(TalkLogic.coveredByOverlay(live = false, seen = true, kind = "")) // the spoken version arrives later
        assertFalse(TalkLogic.coveredByOverlay(live = false, seen = true, kind = "needs_you"))
    }

    /** The lock-screen variants (Android 16+) must stay copies of the normal ones, plus the opt-out. */
    @Test fun lockScreenVariantsOnlyAddTheOptOut() {
        val res = listOf("src/main/res", "app/src/main/res").map(::File).first { it.exists() }
        val variants = File(res, "xml-v36").listFiles().orEmpty()
        assertTrue(variants.any { it.name == "widget_ask.xml" } && variants.any { it.name == "widget_messages.xml" })
        for (f in variants) {
            assertEquals(f.name, File(res, "xml/${f.name}").readText(), f.readText().replace("home_screen|not_keyguard", "home_screen"))
        }
    }
}
