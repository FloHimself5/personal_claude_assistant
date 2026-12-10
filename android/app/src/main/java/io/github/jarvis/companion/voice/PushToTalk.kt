package io.github.jarvis.companion.voice

/** Where a push-to-talk gesture on the orb stands. */
enum class PttPhase { IDLE, RECORDING, CANCEL_ARMED }

/** What the caller has to do after feeding an event into [PushToTalk]. */
sealed interface PttAction {
    data object None : PttAction
    /** Ask for RECORD_AUDIO; this press does not record. */
    data object RequestPermission : PttAction
    data object Start : PttAction
    data object Send : PttAction
    /** Throw the recording away; show [hint] when not null. */
    data class Discard(val hint: String?) : PttAction
}

/**
 * WhatsApp-style push-to-talk, pure Kotlin (no Android): press → record, release → send, slide away beyond the
 * threshold → release cancels, too short → discarded with a hint. Times are milliseconds from any monotonic clock.
 */
class PushToTalk(private val minMs: Long = MIN_MS) {
    var phase = PttPhase.IDLE
        private set
    var startedAt = 0L
        private set

    val active get() = phase != PttPhase.IDLE

    /** Finger down. [busy] = another recording (e.g. the composer's memo) is already running. */
    fun down(now: Long, permitted: Boolean, busy: Boolean = false): PttAction {
        if (active || busy) return PttAction.None // second finger, rapid re-press while still recording
        if (!permitted) return PttAction.RequestPermission
        phase = PttPhase.RECORDING
        startedAt = now
        return PttAction.Start
    }

    /** The recorder failed to start. */
    fun startFailed() {
        phase = PttPhase.IDLE
    }

    /** Finger moved [distance] away from where it went down; returns true when the phase flipped. */
    fun move(distance: Float, threshold: Float): Boolean {
        val next = when (phase) {
            PttPhase.IDLE -> return false
            PttPhase.RECORDING -> if (distance > threshold) PttPhase.CANCEL_ARMED else return false
            PttPhase.CANCEL_ARMED -> if (distance <= threshold) PttPhase.RECORDING else return false
        }
        phase = next
        return true
    }

    /** Finger up. */
    fun up(now: Long): PttAction {
        val was = phase
        phase = PttPhase.IDLE
        return when (was) {
            PttPhase.IDLE -> PttAction.None
            PttPhase.CANCEL_ARMED -> PttAction.Discard(null)
            PttPhase.RECORDING -> if (now - startedAt < minMs) PttAction.Discard(HINT) else PttAction.Send
        }
    }

    /** Gesture cancelled, orb left the screen or the app went to the background: discard silently. */
    fun abort(): PttAction {
        if (!active) return PttAction.None
        phase = PttPhase.IDLE
        return PttAction.Discard(null)
    }

    companion object {
        const val MIN_MS = 600L
        const val HINT = "Hold to talk"

        /** "0:03", "1:15". */
        fun clock(ms: Long): String {
            val s = (ms.coerceAtLeast(0) / 1000)
            return "%d:%02d".format(s / 60, s % 60)
        }
    }
}
