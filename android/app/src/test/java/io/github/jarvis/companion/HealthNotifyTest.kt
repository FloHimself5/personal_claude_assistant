package io.github.jarvis.companion

import io.github.jarvis.companion.data.Button
import io.github.jarvis.companion.data.Card
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.health.HealthMath
import io.github.jarvis.companion.health.SleepSpan
import io.github.jarvis.companion.health.StageSpan
import io.github.jarvis.companion.notify.NotifyRules
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.ZoneOffset

class HealthNotifyTest {
    @Test
    fun sleepTotalsFromStages() {
        val night = SleepSpan(
            0, 8 * 3600,
            listOf(
                StageSpan(0, 1800, "awake"),
                StageSpan(1800, 3 * 3600, "light"),
                StageSpan(3 * 3600, 5 * 3600, "deep"),
                StageSpan(5 * 3600, 7 * 3600, "rem"),
                StageSpan(7 * 3600, 8 * 3600, "sleeping"),
            ),
        )
        val nap = SleepSpan(14 * 3600, 14 * 3600 + 1200, emptyList())
        val t = HealthMath.sleepTotals(listOf(night, nap))!!
        assertEquals(150 + 120 + 120 + 60 + 20, t.totalMin)
        assertEquals(120, t.deepMin)
        assertEquals(120, t.remMin)
        assertEquals(150, t.lightMin)
        assertEquals(30, t.awakeMin)
        assertEquals(0L, t.start)
        assertEquals(8L * 3600, t.end)
        assertNull(HealthMath.sleepTotals(emptyList()))
    }

    @Test
    fun nightBelongsToTheDayItEnded() {
        val end = LocalDate.of(2026, 12, 10).atTime(6, 30).toEpochSecond(ZoneOffset.UTC)
        assertEquals(LocalDate.of(2026, 12, 10), HealthMath.dayOf(end, ZoneOffset.UTC))
        assertEquals("deep", HealthMath.stageName(5))
        assertEquals("unknown", HealthMath.stageName(42))
    }

    @Test
    fun batchesRespectCaps() {
        val b = HealthMath.batches(listOf(7, 0, 7000, 10), listOf(31, 50, 3000, 3000))
        assertEquals(3, b.size)
        assertEquals(0 until 7, b[0][0])
        assertTrue(b[1][0].isEmpty() && b[1][1].isEmpty())
        assertEquals(3000 until 6000, b[1][2])
        assertEquals(6000 until 7000, b[2][2])
        assertEquals(1, HealthMath.batches(listOf(0, 0), listOf(5, 5)).size)
    }

    private fun msg(text: String, created: Double = 1000.0, role: String = "assistant", open: Boolean = true) = Message(
        "9", role, text, created,
        card = Card("T", "", "default", emptyList(), listOf(Button("Open", "", "https://x"), Button("Approve", "approve", "")), ""),
        actions = listOf(Button("Later", "Later", ""), Button("Skip", "Skip", "")),
        actionsOpen = open,
        importance = "alert",
    )

    @Test
    fun notificationRules() {
        assertEquals(NotifyRules.NOW, NotifyRules.channelFor(msg("x")))
        assertEquals(NotifyRules.JOBS, NotifyRules.channelFor(msg("x").copy(importance = "job")))
        assertEquals(NotifyRules.FOR_YOU, NotifyRules.channelFor(msg("x").copy(importance = "normal")))
        assertTrue(NotifyRules.shouldPost("message.created", msg("hi"), false, 1001.0))
        assertFalse(NotifyRules.shouldPost("message.created", msg("partial ▌"), false, 1001.0))
        assertFalse(NotifyRules.shouldPost("message.created", msg("hi", role = "user"), false, 1001.0))
        // a stream finishing notifies; an old message's edit (buttons closed) does not, unless already shown
        assertTrue(NotifyRules.shouldPost("message.edited", msg("done"), false, 1100.0))
        assertFalse(NotifyRules.shouldPost("message.edited", msg("done"), false, 5000.0))
        assertTrue(NotifyRules.shouldPost("message.edited", msg("done"), true, 5000.0))
        assertEquals(listOf("approve", "Later"), NotifyRules.actionButtons(msg("x")).map { it.actionId })
        assertTrue(NotifyRules.actionButtons(msg("x", open = false)).isEmpty())
        assertEquals("see doc now", NotifyRules.bodyText(msg("see **[doc](https://a)** now ▌")))
    }
}
