package io.github.jarvis.companion.data

import io.github.jarvis.companion.R
import java.time.OffsetDateTime

/** One chip of the Jarvis tab's "Now" strip (labels come from string resources at render time). */
sealed interface NowChip {
    /** Sub-agent jobs waiting for an approval or answer; [first] is the one a tap opens. */
    data class NeedsYou(val first: LiveJob, val count: Int) : NowChip

    /** A departure within [NowStrip.LEAVE_WINDOW_MIN] minutes, [departAt] in epoch ms. */
    data class LeaveBy(val departAt: Long) : NowChip

    /** An unread message from the other Jarvis instance. */
    data class Message(val person: String) : NowChip

    /** Morning: run the briefing. */
    data object Briefing : NowChip

    /** Todos due today that are still open. */
    data class Todos(val open: Int) : NowChip
}

/** What the Now strip ranks; every field is data the app already loads (jobs, live leave, Today feed, latest message). */
data class NowInput(
    val jobs: List<LiveJob> = emptyList(),
    /** Live leave-by departure (epoch ms), if one is being tracked. */
    val liveLeaveAt: Long? = null,
    val today: List<TodayItem> = emptyList(),
    /** Sender of an unread message from the other instance, null when none. */
    val unreadFrom: String? = null,
    val briefing: Boolean = true,
    val nowMs: Long,
    /** Local hour 0..23. */
    val hour: Int,
)

/**
 * The "Now" strip: at most [MAX] chips, ranked needs-you job → leave-by → unread message → morning briefing →
 * open todos. Empty when nothing is relevant (the row is hidden then). Running jobs stay in the agents strip.
 */
object NowStrip {
    const val MAX = 3
    const val LEAVE_WINDOW_MIN = 90
    val MORNING = 5..10

    fun select(i: NowInput): List<NowChip> = buildList {
        val waiting = i.jobs.filter { it.needsYou }
        if (waiting.isNotEmpty()) add(NowChip.NeedsYou(waiting.first(), waiting.size))
        leaveAt(i)?.let { add(NowChip.LeaveBy(it)) }
        i.unreadFrom?.takeIf { it.isNotBlank() }?.let { add(NowChip.Message(it)) }
        if (i.briefing && i.hour in MORNING) add(NowChip.Briefing)
        val todos = i.today.count { it.kind == "todo" && !it.done }
        if (todos > 0) add(NowChip.Todos(todos))
    }.take(MAX)

    /** The next departure inside the window: the live leave-by first, else a timed "leave" row of the Today feed. */
    fun leaveAt(i: NowInput): Long? {
        val window = LEAVE_WINDOW_MIN * 60_000L
        fun near(at: Long) = at > i.nowMs && at - i.nowMs <= window
        i.liveLeaveAt?.takeIf(::near)?.let { return it }
        return i.today.asSequence()
            .filter { it.kind == "leave" && !it.done }
            .mapNotNull { it.time?.let(::epochMs) }
            .filter(::near)
            .minOrNull()
    }

    private fun epochMs(iso: String): Long? = runCatching { OffsetDateTime.parse(iso).toInstant().toEpochMilli() }.getOrNull()

    /** Greeting for the local [hour]: morning 5–11, afternoon 12–17, evening otherwise. */
    fun greetingRes(hour: Int): Int = when (hour) {
        in 5..11 -> R.string.jt_greet_morning
        in 12..17 -> R.string.jt_greet_afternoon
        else -> R.string.jt_greet_evening
    }

    /** "Good morning, Alex", or just "Good morning" when no name is known. */
    fun greeting(hour: Int, name: String, s: Strings): String {
        val g = s.get(greetingRes(hour))
        return if (name.isBlank()) g else s.get(R.string.jt_greet_with_name, g, name.trim())
    }

    /** Orb diameter in dp: full at the newest message, small while reading older ones. */
    fun orbSize(readingOlder: Boolean): Int = if (readingOlder) ORB_SMALL else ORB_FULL

    /**
     * Orb hysteresis, so its size can't oscillate (resizing the orb resizes the chat list, which flips "at newest"):
     * it collapses only after a real upward user drag of at least [thresholdPx] while older messages exist...
     */
    fun collapseOrb(readingOlder: Boolean, upwardDragPx: Float, thresholdPx: Float, canScrollBackward: Boolean): Boolean =
        readingOlder || (canScrollBackward && upwardDragPx >= thresholdPx)

    /** ...and expands again only at the newest message once no drag or fling is in progress. */
    fun expandOrb(readingOlder: Boolean, atNewest: Boolean, scrolling: Boolean): Boolean = readingOlder && atNewest && !scrolling

    const val ORB_FULL = 150
    const val ORB_SMALL = 56
}
