package io.github.jarvis.companion

import io.github.jarvis.companion.data.LiveJob
import io.github.jarvis.companion.data.NowChip
import io.github.jarvis.companion.data.NowInput
import io.github.jarvis.companion.data.NowStrip
import io.github.jarvis.companion.data.TodayItem
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant
import java.time.ZoneOffset

class NowStripTest {
    private val now = Instant.parse("2026-12-11T18:00:00Z").toEpochMilli()

    private fun job(id: String, status: String) =
        LiveJob(id, "research", "", "t", status, 10, 1, 1, "", "", "", emptyList())

    private fun iso(minFromNow: Long) = Instant.ofEpochMilli(now + minFromNow * 60_000).atOffset(ZoneOffset.UTC).toString()

    private fun row(kind: String, time: String? = null, done: Boolean = false) = TodayItem(time, kind, "x", "", done, null)

    @Test
    fun quietWhenNothingIsRelevant() {
        val chips = NowStrip.select(NowInput(jobs = listOf(job("a", "running"), job("b", "done")), nowMs = now, hour = 15))
        assertTrue(chips.isEmpty())
    }

    @Test
    fun rankedAndCappedAtThree() {
        val chips = NowStrip.select(
            NowInput(
                jobs = listOf(job("a", "running"), job("b", "waiting"), job("c", "waiting")),
                liveLeaveAt = now + 30 * 60_000,
                today = listOf(row("todo"), row("todo", done = true)),
                unreadFrom = "Sam",
                nowMs = now,
                hour = 8,
            ),
        )
        assertEquals(3, chips.size)
        val needs = chips[0] as NowChip.NeedsYou
        assertEquals("b", needs.first.id)
        assertEquals(2, needs.count)
        assertEquals(NowChip.LeaveBy(now + 30 * 60_000), chips[1])
        assertEquals(NowChip.Message("Sam"), chips[2])
    }

    @Test
    fun morningBriefingAndOpenTodos() {
        val morning = NowStrip.select(NowInput(today = listOf(row("todo"), row("todo"), row("event")), nowMs = now, hour = 7))
        assertEquals(listOf(NowChip.Briefing, NowChip.Todos(2)), morning)
        assertEquals(listOf<NowChip>(NowChip.Todos(2)), NowStrip.select(NowInput(today = listOf(row("todo"), row("todo")), nowMs = now, hour = 14)))
        assertTrue(NowStrip.select(NowInput(briefing = false, nowMs = now, hour = 7)).isEmpty())
    }

    @Test
    fun leaveByOnlyInsideTheWindow() {
        assertNull(NowStrip.leaveAt(NowInput(liveLeaveAt = now + 120 * 60_000, nowMs = now, hour = 18)))
        assertNull(NowStrip.leaveAt(NowInput(liveLeaveAt = now - 60_000, nowMs = now, hour = 18)))
        // no live leave-by: the Today feed's timed "leave" row, the earliest one inside 90 minutes
        val feed = listOf(row("leave", iso(200)), row("leave", iso(45)), row("leave", iso(20), done = true), row("event", iso(10)))
        assertEquals(now + 45 * 60_000, NowStrip.leaveAt(NowInput(today = feed, nowMs = now, hour = 18)))
    }

    @Test
    fun greetingFollowsTheHourAndName() {
        assertEquals("Good morning, Alex", NowStrip.greeting(7, "Alex", S))
        assertEquals("Good afternoon", NowStrip.greeting(13, "", S))
        assertEquals("Good evening", NowStrip.greeting(22, " ", S))
        assertEquals("Good evening", NowStrip.greeting(2, "", S))
    }

    @Test
    fun orbShrinksWhileReadingOlder() {
        assertEquals(NowStrip.ORB_FULL, NowStrip.orbSize(false))
        assertTrue(NowStrip.orbSize(true) < NowStrip.ORB_FULL)
    }

    @Test
    fun orbHasHysteresis() {
        // a small jitter doesn't collapse it; a real upward drag does (only when older messages exist)
        assertFalse(NowStrip.collapseOrb(false, 10f, 100f, canScrollBackward = true))
        assertTrue(NowStrip.collapseOrb(false, 120f, 100f, canScrollBackward = true))
        assertFalse(NowStrip.collapseOrb(false, 120f, 100f, canScrollBackward = false))
        assertTrue(NowStrip.collapseOrb(true, 0f, 100f, canScrollBackward = false))
        // reaching the newest mid-drag (the list grew because the orb shrank) doesn't expand it; settling there does
        assertFalse(NowStrip.expandOrb(true, atNewest = true, scrolling = true))
        assertFalse(NowStrip.expandOrb(true, atNewest = false, scrolling = false))
        assertTrue(NowStrip.expandOrb(true, atNewest = true, scrolling = false))
        assertFalse(NowStrip.expandOrb(false, atNewest = true, scrolling = false))
    }
}
