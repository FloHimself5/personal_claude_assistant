package io.github.jarvis.companion.widget

import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Button
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.ui.OrbState

/** How the overlay was opened: listen at once, start with the keyboard, show what is there (an open approval), or the inbox's open questions. */
enum class TalkMode { VOICE, TYPE, SHOW, QUESTION }

/** What opening the overlay (or tapping its orb) leads to. */
enum class TalkStart { LISTEN, ASK_PERMISSION, KEYBOARD, SHOW, QUESTION, UNPAIRED, IN_CALL }

/** What a tap on the overlay's orb does right now; [label] is what TalkBack says for it. */
enum class OrbTap(val label: Int) {
    LISTEN(R.string.w_talk),
    SEND(R.string.talk_orb_send),
    /** Jarvis is speaking: be quiet and listen to the next question. */
    INTERRUPT(R.string.talk_orb_interrupt),
    /** Thinking: the orb does nothing, Stop is its own button. */
    NONE(R.string.talk_orb_busy),
}

/** The way out of an error. */
enum class TalkFix(val label: Int) {
    OPEN_APP(R.string.talk_open_app),
    ALLOW_MIC(R.string.talk_allow_mic),
    OPEN_VPN(R.string.talk_open_vpn),
    RESEND(R.string.talk_retry),
    LISTEN(R.string.talk_retry),
}

/** Everything the overlay draws for one moment (pure, unit tested). */
data class TalkView(
    val orb: OrbState,
    val headline: String,
    val transcript: String,
    val answer: String,
    val error: String,
    val fixes: List<TalkFix>,
    val choices: List<Button>,
    val tap: OrbTap,
    /** Stop: thinking, answering or speaking. */
    val canStop: Boolean,
    /** Keep the screen on, or the phone locks (and closes the overlay) in the middle of a long answer. */
    val keepAwake: Boolean,
)

/** One finished question and answer of this overlay visit. */
data class TalkTurn(val question: String, val answer: String)

/** Rules of the "Talk to Jarvis" overlay. */
object TalkLogic {
    fun start(mode: TalkMode, paired: Boolean, micGranted: Boolean, inCall: Boolean): TalkStart = when {
        !paired -> TalkStart.UNPAIRED
        mode == TalkMode.SHOW -> TalkStart.SHOW
        mode == TalkMode.QUESTION -> TalkStart.QUESTION
        mode == TalkMode.TYPE -> TalkStart.KEYBOARD
        inCall -> TalkStart.IN_CALL
        !micGranted -> TalkStart.ASK_PERMISSION
        else -> TalkStart.LISTEN
    }

    fun orb(st: AskState, speaking: Boolean): OrbState = when {
        st.choice?.blocking == true -> OrbState.NEEDS_YOU
        st.phase == AskPhase.LISTENING -> OrbState.LISTENING
        speaking -> OrbState.SPEAKING
        st.busy -> OrbState.THINKING
        st.phase == AskPhase.ERROR && st.error in UNREACHABLE -> OrbState.OFFLINE
        else -> OrbState.IDLE
    }

    fun tap(st: AskState, speaking: Boolean): OrbTap = when {
        st.phase == AskPhase.LISTENING -> OrbTap.SEND
        st.busy -> OrbTap.NONE
        speaking -> OrbTap.INTERRUPT
        else -> OrbTap.LISTEN
    }

    /** [resendable]: the failed question is still there and can go out again without being repeated. */
    fun fixes(error: AskError?, resendable: Boolean): List<TalkFix> = when (error) {
        null -> emptyList()
        AskError.NOT_PAIRED -> listOf(TalkFix.OPEN_APP)
        AskError.NO_MIC -> listOf(TalkFix.ALLOW_MIC)
        AskError.VPN_OFF -> listOf(TalkFix.OPEN_VPN, again(resendable))
        AskError.OFFLINE, AskError.SERVER, AskError.OTHER -> listOf(again(resendable))
        AskError.MIC_BUSY, AskError.NOTHING_HEARD, AskError.TOO_SHORT -> listOf(TalkFix.LISTEN)
        AskError.NO_ANSWER, AskError.EXPIRED -> listOf(TalkFix.OPEN_APP)
        AskError.IN_CALL -> emptyList() // typing still works; the text field is right there
    }

    private fun again(resendable: Boolean) = if (resendable) TalkFix.RESEND else TalkFix.LISTEN

    fun view(st: AskState, speaking: Boolean, resendable: Boolean, now: Long, s: Strings): TalkView {
        val failed = st.phase == AskPhase.ERROR
        return TalkView(
            orb = orb(st, speaking),
            headline = when {
                st.choice?.blocking == true -> s.get(R.string.talk_needs_you)
                st.busy -> st.progress(now, s)
                speaking -> s.get(R.string.talk_speaking)
                failed -> s.get(R.string.talk_problem)
                st.phase == AskPhase.ANSWER -> s.get(R.string.talk_follow_up)
                else -> s.get(R.string.talk_ready)
            },
            transcript = st.transcript,
            answer = st.answer,
            error = if (failed) st.progress(now, s) else "",
            fixes = if (failed) fixes(st.error, resendable) else emptyList(),
            choices = st.choice?.buttons.orEmpty(),
            tap = tap(st, speaking),
            canStop = speaking || (st.busy && st.phase != AskPhase.LISTENING),
            keepAwake = st.busy || speaking,
        )
    }

    /** Finished turns shown above the current one: when a new question starts, the last exchange moves up. */
    fun history(turns: List<TalkTurn>, before: AskState, after: AskState): List<TalkTurn> {
        val movedOn = after.phase != AskPhase.ANSWER && after.phase != AskPhase.IDLE && after.answer.isBlank()
        if (!movedOn || before.phase != AskPhase.ANSWER || before.answer.isBlank()) return turns
        return (turns + TalkTurn(before.transcript, before.answer)).takeLast(MAX_TURNS)
    }

    /** Recording into the void helps nobody: stop when the server is known to be away and nothing was said yet. */
    fun abandonRecording(unreachable: Boolean, heard: Boolean): Boolean = unreachable && !heard

    /**
     * Whether a message needs no notification because the overlay shows it: plain replies and approvals while a
     * round trip is on screen, and answers that were read to the end there ([seen]).
     */
    fun coveredByOverlay(live: Boolean, seen: Boolean, kind: String): Boolean =
        (live && (kind.isEmpty() || kind == "needs_you")) || (seen && kind != "needs_you")

    private val UNREACHABLE = setOf(AskError.OFFLINE, AskError.VPN_OFF, AskError.NOT_PAIRED)
    const val MAX_TURNS = 10
}

/** Which text the home-screen Talk widget may show under its entry. */
data class TalkFace(
    val orb: OrbState,
    /** The entry line: the hint, a neutral status, or the error. Never message text. */
    val line: String,
    /** The last answer; only when the owner allowed message text on widgets. */
    val answer: String?,
    val mode: TalkMode,
) {
    companion object {
        fun of(st: AskState, showText: Boolean, s: Strings): TalkFace {
            val waiting = st.choice?.blocking == true
            return TalkFace(
                orb = TalkLogic.orb(st, speaking = false),
                line = when {
                    waiting -> s.get(R.string.talk_needs_you)
                    st.phase == AskPhase.LISTENING -> s.get(R.string.talk_listening_short)
                    st.busy -> s.get(R.string.talk_working)
                    st.phase == AskPhase.ERROR -> s.get((st.error ?: AskError.OTHER).text)
                    else -> s.get(R.string.widget_ask_hint)
                },
                answer = st.answer.takeIf { showText && !waiting && st.phase == AskPhase.ANSWER && it.isNotBlank() },
                // a running round trip or an open approval is shown, not started over
                mode = if (waiting || st.busy) TalkMode.SHOW else TalkMode.VOICE,
            )
        }

        /** The one line of a taller widget when there is no answer to show: the next appointment of today or tomorrow. */
        fun nextLine(n: NextUp?, s: Strings): String? = n?.let {
            listOf(WidgetFormat.nextWhen(it.copy(location = ""), s), it.title).filter(String::isNotEmpty).joinToString(" · ")
        }
    }
}
