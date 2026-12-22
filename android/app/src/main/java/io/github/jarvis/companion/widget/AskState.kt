package io.github.jarvis.companion.widget

import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Button
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.notify.NotifyRules

/** Why a round trip failed. The text is looked up when it is drawn, so it follows the app's language. */
enum class AskError(val text: Int) {
    NOT_PAIRED(R.string.talk_err_unpaired),
    NO_MIC(R.string.talk_err_mic),
    MIC_BUSY(R.string.talk_err_mic_busy),
    IN_CALL(R.string.talk_err_call),
    NOTHING_HEARD(R.string.talk_err_silence),
    TOO_SHORT(R.string.talk_err_short),
    VPN_OFF(R.string.talk_err_vpn),
    OFFLINE(R.string.talk_err_offline),
    SERVER(R.string.talk_err_server),
    NO_ANSWER(R.string.talk_err_no_answer),
    EXPIRED(R.string.talk_err_expired),
    OTHER(R.string.w_went_wrong),
}

/** Open buttons of a reply. [blocking]: an approval or question the work waits for (`kind: needs_you`). */
data class AskChoice(val messageId: String, val buttons: List<Button>, val blocking: Boolean)

/** Where the "Ask Jarvis" widget stands: idle → listening → sending → thinking → streaming → answer → idle (or error). */
enum class AskPhase { IDLE, LISTENING, SENDING, THINKING, STREAMING, ANSWER, ERROR }

/**
 * Immutable state of the widget's voice round trip (pure Kotlin, unit tested). Times are epoch milliseconds in
 * [since]; every transition returns a new state, illegal ones return `this`. [lastEvent] is the last sign of life
 * from the server (any `/events` frame), [busyNotice] a short-lived "Still working…" shown until
 * [noticeAt] + [NOTICE_MS].
 */
data class AskState(
    val phase: AskPhase = AskPhase.IDLE,
    val transcript: String = "",
    val answer: String = "",
    val error: AskError? = null,
    val since: Long = 0L,
    val lastEvent: Long = 0L,
    val busyNotice: Boolean = false,
    val noticeAt: Long = 0L,
    /** Open buttons Jarvis waits for, null when there are none. */
    val choice: AskChoice? = null,
) {
    val busy get() = phase == AskPhase.LISTENING || phase == AskPhase.SENDING || phase == AskPhase.THINKING || phase == AskPhase.STREAMING

    /** Mic tapped. Only from a resting state; a running round trip ignores it (the toggle is [stopRecording]). */
    fun startRecording(now: Long) = if (busy) this else AskState(AskPhase.LISTENING, since = now)

    /** A typed question: there is nothing to record or transcribe. */
    fun startText(text: String, now: Long) =
        if (busy || text.isBlank()) this else AskState(AskPhase.SENDING, transcript = text.trim(), since = now, lastEvent = now)

    /** A button of the last reply was tapped: the work goes on under the same question. */
    fun chosen(now: Long) =
        if (choice == null) this else copy(phase = AskPhase.THINKING, error = null, choice = null, since = now, lastEvent = now)

    /** The overlay was closed. An open approval stays reachable from the widget; anything still running is dropped. */
    fun closed(now: Long) = when {
        choice?.blocking == true -> copy(phase = AskPhase.ANSWER, since = now, busyNotice = false)
        busy -> AskState()
        else -> this
    }

    /** Mic tapped while Jarvis is already sending/thinking/answering: say so instead of silently ignoring it. */
    fun busyTap(now: Long) =
        if (busy && phase != AskPhase.LISTENING) copy(busyNotice = true, noticeAt = now) else this

    fun stopRecording(now: Long) = if (phase == AskPhase.LISTENING) copy(phase = AskPhase.SENDING, since = now, lastEvent = now) else this

    /** Upload done; [text] is the transcript when the server already has it. */
    fun uploaded(text: String, now: Long) =
        if (phase == AskPhase.SENDING) copy(phase = AskPhase.THINKING, transcript = text.trim().ifEmpty { transcript }, since = now, lastEvent = now) else this

    /** The transcript may arrive later (a `message.edited` of the memo). */
    fun transcribed(text: String) = if (busy || phase == AskPhase.ANSWER) copy(transcript = text.trim()) else this

    /** Any server activity (message, typing): resets the "Still thinking…" clock. */
    fun touched(now: Long) = if (busy) copy(lastEvent = now) else this

    /** The answer so far ([text] is the full text of the message, as the chat's edits deliver it): streams in. */
    fun answered(text: String, now: Long, choice: AskChoice? = null) = when (phase) {
        AskPhase.THINKING -> copy(phase = AskPhase.STREAMING, answer = text.trim(), since = now, lastEvent = now, choice = choice)
        AskPhase.STREAMING -> copy(answer = text.trim(), lastEvent = now, choice = choice)
        AskPhase.ANSWER -> copy(answer = text.trim(), choice = choice)
        else -> this
    }

    /** The stream went quiet: the answer is complete. */
    fun finished(now: Long) = if (phase == AskPhase.STREAMING || phase == AskPhase.THINKING) copy(phase = AskPhase.ANSWER, since = now) else this

    fun failed(error: AskError, now: Long) = AskState(AskPhase.ERROR, transcript = transcript, error = error, since = now)

    fun cancelled() = AskState()

    /** No sign of life for [STALL_MS] while waiting for / receiving the answer. */
    fun stalled(now: Long) = (phase == AskPhase.THINKING || phase == AskPhase.STREAMING) && now - maxOf(since, lastEvent) >= STALL_MS

    /** The one-line progress text for the widget and the notification. */
    fun progress(now: Long, s: Strings): String {
        if (busyNotice && now - noticeAt < NOTICE_MS) return s.get(R.string.talk_still_working)
        val sec = ((now - since).coerceAtLeast(0) / 1000).toInt()
        return when (phase) {
            AskPhase.IDLE -> s.get(R.string.widget_ask_hint)
            AskPhase.LISTENING -> s.get(R.string.talk_listening, "%d:%02d".format(sec / 60, sec % 60))
            AskPhase.SENDING -> s.get(R.string.talk_sending)
            AskPhase.THINKING -> when {
                stalled(now) -> s.get(R.string.talk_still_thinking, sec)
                transcript.isBlank() -> s.get(R.string.talk_transcribing)
                else -> s.get(R.string.talk_thinking, sec)
            }
            AskPhase.STREAMING -> s.get(
                when {
                    choice?.blocking == true -> R.string.talk_needs_you
                    stalled(now) -> R.string.talk_still_answering
                    else -> R.string.talk_answering
                },
            )
            AskPhase.ANSWER -> answer
            AskPhase.ERROR -> s.get((error ?: AskError.OTHER).text)
        }
    }

    /** Back to the resting bar once an answer/error is old, or a half-finished round trip was orphaned (process died). */
    fun tidied(now: Long): AskState = if (phase != AskPhase.IDLE && now > deadline()) AskState() else this

    /** Milliseconds until [tidied] resets this state (null when resting). */
    fun expiresIn(now: Long): Long? = if (phase == AskPhase.IDLE) null else (deadline() + 1 - now).coerceAtLeast(0)

    /** A waiting round trip counts from its last sign of life (a long agent turn must not be wiped mid-flight). */
    private fun deadline(): Long = when (phase) {
        AskPhase.IDLE -> Long.MAX_VALUE
        AskPhase.ANSWER -> since + ANSWER_TTL_MS
        AskPhase.ERROR -> since + ERROR_TTL_MS
        AskPhase.LISTENING -> since + MAX_RECORD_MS + GRACE_MS
        AskPhase.SENDING -> since + REPLY_TIMEOUT_MS + GRACE_MS
        AskPhase.THINKING, AskPhase.STREAMING -> maxOf(since, lastEvent) + WORKING_MS + GRACE_MS
    }

    companion object {
        const val ANSWER_TTL_MS = 10 * 60_000L
        const val ERROR_TTL_MS = 2 * 60_000L
        const val MAX_RECORD_MS = 60_000L
        const val REPLY_TIMEOUT_MS = 90_000L
        const val STALL_MS = 30_000L
        const val NOTICE_MS = 3_000L
        /** The agent is visibly working (`typing` on): how long it may stay silent before the widget gives up. */
        const val WORKING_MS = 5 * 60_000L
        /** Answer there but no end-of-turn signal seen: this much silence completes it. */
        const val SETTLE_MS = 8_000L
        /** After the answer is complete: how long to wait for its spoken version (auto-play). */
        const val AUDIO_WAIT_MS = 20_000L
        const val GRACE_MS = 30_000L
    }
}

/** Decides when a hands-free recording ends: ~2 s of silence after speech, [AskState.MAX_RECORD_MS] max, or nobody spoke at all. */
class SilenceDetector(
    private val startedAt: Long,
    private val silenceMs: Long = 2_000L,
    private val noSpeechMs: Long = 7_000L,
    private val threshold: Float = 0.04f,
) {
    enum class Verdict { CONTINUE, SEND, GIVE_UP }

    private var lastVoice = startedAt
    /** Whether any speech was picked up so far. */
    var heard = false
        private set

    fun feed(level: Float, now: Long): Verdict {
        if (level >= threshold) {
            heard = true
            lastVoice = now
        }
        return when {
            now - startedAt >= AskState.MAX_RECORD_MS -> if (heard) Verdict.SEND else Verdict.GIVE_UP
            heard && now - lastVoice >= silenceMs -> Verdict.SEND
            !heard && now - startedAt >= noSpeechMs -> Verdict.GIVE_UP
            else -> Verdict.CONTINUE
        }
    }
}

/**
 * Where the widget's `/events` stream resumes after a drop: the newest event id seen (or the baseline taken before the
 * memo was sent, so only what follows is replayed, never the whole log). Thread-safe: written by the SSE thread.
 */
class ResumePoint(start: Long?) {
    @Volatile
    var last: Long? = start
        private set

    @Synchronized
    fun seen(id: Long) {
        if (last?.let { id > it } != false) last = id
    }
}

/** One `/events` frame, reduced to what the widget's round trip needs. */
sealed interface AskEvent {
    data class Msg(val type: String, val message: Message) : AskEvent
    data class Typing(val active: Boolean) : AskEvent
    data class Deleted(val id: String) : AskEvent
    /** Any other frame: the server is alive. */
    data object Alive : AskEvent
    /** The stream was re-established: `typing` frames may have been missed (they are not replayed). */
    data object Reconnected : AskEvent
}

/** What an `/events` message means for the pending voice request. */
sealed interface AskReply {
    data class Transcript(val text: String) : AskReply
    /** [choice]: the reply's open buttons, null when it has none (or they were answered). */
    data class Answer(val id: String, val text: String, val audioUrl: String?, val choice: AskChoice? = null) : AskReply
}

/**
 * Picks the answer to one uploaded memo out of the event stream. The server first echoes the transcript as an
 * assistant message (`🎙️ "…"`): that is the [AskReply.Transcript], never the answer. The answer is every other
 * assistant message after the memo (streamed as edits carrying the whole text so far; long replies span several
 * messages), joined in order. Events arriving before [bind] (upload still in flight) are buffered and replayed.
 */
class AskReplyTracker {
    private var userId: Long? = null
    private val parts = sortedMapOf<Long, String>()
    private val choices = sortedMapOf<Long, AskChoice>()

    /** Ids of the messages that made up the answer (the overlay showed them, so they need no notification). */
    val ids: Set<String> get() = parts.keys.map { it.toString() }.toSet()

    private val early = mutableListOf<Pair<String, Message>>()

    fun bind(id: String): List<AskReply> {
        userId = id.toLongOrNull()
        val buffered = early.toList()
        early.clear()
        return buffered.mapNotNull { (type, m) -> onEvent(type, m) }
    }

    fun onEvent(type: String, m: Message): AskReply? {
        if (type != "message.created" && type != "message.edited") return null
        val uid = userId
        if (uid == null) {
            early += type to m
            return null
        }
        if (m.isUser) return if (m.order == uid && m.text.isNotBlank()) AskReply.Transcript(m.text) else null
        // an answered approval closes its buttons
        if (!m.actionsOpen) choices.remove(m.order)
        if (m.order <= uid || m.notice.kind in UNRELATED) return null
        AskText.echo(m.text)?.let { return AskReply.Transcript(it) }
        val text = NotifyRules.withoutMark(m.text).ifBlank { m.notice.title }.ifBlank { m.card?.title.orEmpty() }
        val buttons = NotifyRules.actionButtons(m, MAX_BUTTONS)
        if (buttons.isNotEmpty()) choices[m.order] = AskChoice(m.id, buttons, m.notice.kind == NEEDS_YOU)
        if (text.isBlank() && m.audioUrl == null) return null
        // streaming = edits carrying the whole text so far; an older, shorter frame must not shrink the answer
        val shown = parts[m.order].orEmpty()
        if (text.isNotBlank() && text.length < shown.length && shown.startsWith(text)) return null
        if (text.isNotBlank()) parts[m.order] = text
        return AskReply.Answer(m.id, answer(), m.audioUrl, choice())
    }

    /** A partial message was withdrawn (the server re-sends the reply): the answer without it, null if untouched. */
    fun onDeleted(id: String): AskReply? {
        val key = id.toLongOrNull() ?: return null
        choices.remove(key)
        parts.remove(key) ?: return null
        return AskReply.Answer(id, answer(), null, choice())
    }

    private fun choice(): AskChoice? = choices.values.lastOrNull { it.blocking } ?: choices.values.lastOrNull()

    private fun answer() = parts.values.joinToString("\n\n")

    private companion object {
        const val MAX_BUTTONS = 5
        const val NEEDS_YOU = "needs_you"

        /** Messages that can arrive in the middle of a turn but never answer it. */
        val UNRELATED = setOf("progress", "nudge", "conversation")
    }
}

/**
 * When the wait for the answer is over (pure, times in any monotonic ms). The turn ends with `typing` off after the
 * answer arrived; while `typing` is on the agent may work silently for [AskState.WORKING_MS] (tools, sub-agents).
 * Without that signal [AskState.SETTLE_MS] of silence completes the answer; a spoken version ends the wait at once,
 * otherwise auto-play waits [AskState.AUDIO_WAIT_MS] for it.
 */
class AskWait(private val wantAudio: Boolean, now: Long) {
    var answered = false
        private set
    private var audio = false
    private var typing = false
    private var ended = false
    private var held = false
    private var last = now

    fun frame(now: Long) {
        last = now
    }

    fun typing(active: Boolean, now: Long) {
        last = now
        typing = active
        ended = !active && answered
    }

    fun answer(hasAudio: Boolean, now: Long) {
        last = now
        answered = true
        if (hasAudio) audio = true
    }

    /** An approval or question is open: the turn is not over until it is answered (or [AskState.WORKING_MS] passed). */
    fun hold(on: Boolean, now: Long) {
        if (on == held) return
        held = on
        last = now
        if (!on) { // what follows the tapped button is still to come
            ended = false
            audio = false
        }
    }

    fun reconnected() {
        typing = false
    }

    /** The answer text is final: show it as the answer (the spoken version may still follow). */
    fun complete(now: Long) = answered && !typing && !held && (ended || audio || now - last >= AskState.SETTLE_MS)

    fun done(now: Long) = now >= deadline()

    /** Milliseconds until the next decision ([complete] or [done]) without a new frame. */
    fun nextWake(now: Long): Long {
        val settle = if (answered && !typing && !held && !ended && !audio) last + AskState.SETTLE_MS else Long.MAX_VALUE
        return (minOf(deadline(), settle.takeIf { it > now } ?: Long.MAX_VALUE) - now).coerceAtLeast(0)
    }

    private fun deadline(): Long = last + when {
        typing || held -> AskState.WORKING_MS
        !answered -> AskState.REPLY_TIMEOUT_MS
        audio -> 0L
        wantAudio -> AskState.AUDIO_WAIT_MS
        ended -> 0L
        else -> AskState.SETTLE_MS
    }
}
