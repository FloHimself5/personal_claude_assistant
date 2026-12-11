package io.github.jarvis.companion

import io.github.jarvis.companion.data.Jobs
import io.github.jarvis.companion.data.LiveJob
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JobsTest {
    private fun job(id: String = "a1", status: String = "running", activity: String = "reading search.md", elapsed: Long = 10) =
        LiveJob(id, "jobhunt", "search", "find leads", status, elapsed, 2, 3, activity, "", "", emptyList(), receivedAt = 1_000)

    @Test
    fun timerTicksLocallyWhileActive() {
        assertEquals(15, job().elapsedAt(6_000))
        assertEquals(10, job(status = "done").elapsedAt(60_000))
        assertEquals("2:10", Jobs.clock(130))
        assertEquals("1:00:05", Jobs.clock(3605))
    }

    @Test
    fun stripMergesEvents() {
        val a = job("a")
        var strip = Jobs.apply(emptyList(), a)
        strip = Jobs.apply(strip, job("b"))
        strip = Jobs.apply(strip, job("a", status = "done"))
        assertEquals(listOf("a", "b"), strip.map { it.id })
        assertTrue(strip[0].done)
        assertEquals(strip, Jobs.apply(strip, job("c", status = "failed"))) // unknown finished job: ignored
        assertEquals(listOf("x"), Jobs.fromList(listOf(job("x"), job("y", status = "done"))).map { it.id })
    }

    @Test
    fun stateAndOngoingLine() {
        assertEquals("searching", Jobs.state(job(activity = "web search: python jobs"), S))
        assertEquals("reading", Jobs.state(job(), S))
        assertEquals("needs you", Jobs.state(job(status = "waiting"), S))
        assertEquals("jobhunt · searching · 2:10", Jobs.ongoingText(job(activity = "web search: x", elapsed = 130), 1_000, S))
        assertFalse(Jobs.wantsOngoing(job(elapsed = 20), 1_000))
        assertTrue(Jobs.wantsOngoing(job(elapsed = 20), 12_000))
        assertFalse(Jobs.wantsOngoing(job(status = "done", elapsed = 100), 1_000))
        assertEquals("[jobhunt · a1]", Jobs.prefix(job()))
        assertEquals("jobhunt · search", job().label)
    }

    @Test
    fun restartRecoveryStates() {
        val interrupted = job(status = "interrupted").copy(recovery = "interrupted")
        assertEquals("interrupted", Jobs.state(interrupted, S))
        assertTrue(interrupted.interrupted && !interrupted.active)
        assertEquals(listOf("a1"), Jobs.apply(emptyList(), interrupted).map { it.id }) // shown briefly
        val resumed = job(activity = "").copy(recovery = "resumed")
        assertTrue(resumed.resumed)
        assertEquals("resumed", Jobs.state(resumed, S))
        assertEquals("reading", Jobs.state(job().copy(recovery = "rerun"), S)) // live activity wins
        assertFalse(job(status = "done").copy(recovery = "resumed").resumed)
    }
}
