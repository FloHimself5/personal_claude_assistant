package io.github.jarvis.companion.widget

import io.github.jarvis.companion.data.Message

/** Where the "Ask Jarvis" widget stands: idle → listening → sending → thinking → streaming → answer → idle (or error). */
enum class AskPhase { IDLE, LISTENING, SENDING, THINKING, STREAMING, ANSWER, ERROR }

/**
 * Immutable state of the widget's voice round trip (pure Kotlin, unit tested). Times are epoch milliseconds in
 * [since]; every transition returns a new state, illegal ones return `this`. [lastEvent] is the last sign of life
 * from the server (any `/events` frame), [notice] a short-lived hint such as "Still working…" shown until
 * [noticeAt] + [NOTICE_MS].
 */
data class AskState(
    val phase: AskPhase = AskPhase.IDLE,
    val transcript: String = "",
    val answer: String = "",
    val error: String = "",
    val since: Long = 0L,
    val lastEvent: Long = 0L,
    val notice: String = "",
    val noticeAt: Long = 0L,
) {
    val busy get() = phase == AskPhase.LISTENING || phase == AskPhase.SENDING || phase == AskPhase.THINKING || phase == AskPhase.STREAMING

    /** Mic tapped. Only from a resting state; a running round trip ignores it (the toggle is [stopRecording]). */
    fun startRecording(now: Long) = if (busy) this else AskState(AskPhase.LISTENING, since = now)

    /** Mic tapped while Jarvis is already sending/thinking/answering: say so instead of silently ignoring it. */
    fun busyTap(now: Long) =
        if (busy && phase != AskPhase.LISTENING) copy(notice = "Still working… ✕ to cancel", noticeAt = now) else this

    fun stopRecording(now: Long) = if (phase == AskPhase.LISTENING) copy(phase = AskPhase.SENDING, since = now, lastEvent = now) else this

    /** Upload done; [text] is the transcript when the server already has it. */
    fun uploaded(text: String, now: Long) =
        if (phase == AskPhase.SENDING) copy(phase = AskPhase.THINKING, transcript = text.trim().ifEmpty { transcript }, since = now, lastEvent = now) else this

    /** The transcript may arrive later (a `message.edited` of the memo). */
    fun transcribed(text: String) = if (busy || phase == AskPhase.ANSWER) copy(transcript = text.trim()) else this

    /** Any server activity (message, typing): resets the "Still thinking…" clock. */
    fun touched(now: Long) = if (busy) copy(lastEvent = now) else this

    /** The answer so far ([text] is the full text of the message, as the chat's edits deliver it): streams in. */
    fun answered(text: String, now: Long) = when (phase) {
        AskPhase.THINKING -> copy(phase = AskPhase.STREAMING, answer = text.trim(), since = now, lastEvent = now)
        AskPhase.STREAMING -> copy(answer = text.trim(), lastEvent = now)
        AskPhase.ANSWER -> copy(answer = text.trim())
        else -> this
    }

    /** The stream went quiet: the answer is complete. */
    fun finished(now: Long) = if (phase == AskPhase.STREAMING || phase == AskPhase.THINKING) copy(phase = AskPhase.ANSWER, since = now) else this

    fun failed(message: String, now: Long) = AskState(AskPhase.ERROR, transcript = transcript, error = message, since = now)

    fun cancelled() = AskState()

    /** No sign of life for [STALL_MS] while waiting for / receiving the answer. */
    fun stalled(now: Long) = (phase == AskPhase.THINKING || phase == AskPhase.STREAMING) && now - maxOf(since, lastEvent) >= STALL_MS

    /** The one-line progress text for the widget and the notification. */
    fun progress(now: Long): String {
        if (notice.isNotEmpty() && now - noticeAt < NOTICE_MS) return notice
        val sec = ((now - since).coerceAtLeast(0) / 1000)
        return when (phase) {
            AskPhase.IDLE -> "Ask Jarvis anything…"
            AskPhase.LISTENING -> "Listening… %d:%02d".format(sec / 60, sec % 60)
            AskPhase.SENDING -> "Sending…"
            AskPhase.THINKING ->
                if (stalled(now)) "Still thinking… $sec s"
                else if (transcript.isBlank()) "Transcribing…" else "Thinking… $sec s"
            AskPhase.STREAMING -> if (stalled(now)) "Still answering…" else "Answering…"
            AskPhase.ANSWER -> answer
            AskPhase.ERROR -> error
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

/** Lets at most one widget redraw through per [minMs] (Glance updates are expensive); `force` always passes. */
class UpdateThrottle(private val minMs: Long = 500L) {
    private var last = Long.MIN_VALUE / 2

    @Synchronized
    fun tryAcquire(now: Long, force: Boolean = false): Boolean {
        if (!force && now - last < minMs) return false
        last = now
        return true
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
    private var heard = false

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
    data class Answer(val id: String, val text: String, val audioUrl: String?) : AskReply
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
        if (m.order <= uid) return null
        AskText.echo(m.text)?.let { return AskReply.Transcript(it) }
        val text = m.text.ifBlank { m.card?.title.orEmpty() }
        if (text.isBlank() && m.audioUrl == null) return null
        // streaming = edits carrying the whole text so far; an older, shorter frame must not shrink the answer
        val shown = parts[m.order].orEmpty()
        if (text.isNotBlank() && text.length < shown.length && shown.startsWith(text)) return null
        if (text.isNotBlank()) parts[m.order] = text
        return AskReply.Answer(m.id, answer(), m.audioUrl)
    }

    /** A partial message was withdrawn (the server re-sends the reply): the answer without it, null if untouched. */
    fun onDeleted(id: String): AskReply? {
        val key = id.toLongOrNull() ?: return null
        parts.remove(key) ?: return null
        return AskReply.Answer(id, answer(), null)
    }

    private fun answer() = parts.values.joinToString("\n\n")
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

    fun reconnected() {
        typing = false
    }

    /** The answer text is final: show it as the answer (the spoken version may still follow). */
    fun complete(now: Long) = answered && !typing && (ended || audio || now - last >= AskState.SETTLE_MS)

    fun done(now: Long) = now >= deadline()

    /** Milliseconds until the next decision ([complete] or [done]) without a new frame. */
    fun nextWake(now: Long): Long {
        val settle = if (answered && !typing && !ended && !audio) last + AskState.SETTLE_MS else Long.MAX_VALUE
        return (minOf(deadline(), settle.takeIf { it > now } ?: Long.MAX_VALUE) - now).coerceAtLeast(0)
    }

    private fun deadline(): Long = last + when {
        typing -> AskState.WORKING_MS
        !answered -> AskState.REPLY_TIMEOUT_MS
        audio -> 0L
        wantAudio -> AskState.AUDIO_WAIT_MS
        ended -> 0L
        else -> AskState.SETTLE_MS
    }
}
