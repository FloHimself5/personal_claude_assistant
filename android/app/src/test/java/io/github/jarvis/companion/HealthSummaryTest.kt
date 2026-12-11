package io.github.jarvis.companion

import io.github.jarvis.companion.data.HealthSummaryLogic
import io.github.jarvis.companion.data.HealthSummaryParse
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HealthSummaryTest {
    private val full = """{"enabled":true,"date":"2026-12-12",
        "sleep":{"as_of":"2026-12-12","last_min":430,"avg7_min":415},
        "steps":{"as_of":"2026-12-11","today":null,"latest":8432,"avg7":7600,"avg30":7100},
        "resting_hr":{"as_of":"2026-12-12","latest":54,"avg7":55.2,"trend7":[56,55,54]},
        "weight":{"as_of":"2026-12-10","latest_kg":72.3,"change7_kg":null,"change30_kg":-1.1}}"""

    @Test
    fun parsesAllBlocksAndNulls() {
        val s = HealthSummaryParse.summary(full)
        assertEquals(430, s.sleep!!.lastMin)
        assertNull(s.steps!!.today)
        assertEquals(8432, s.steps!!.latest)
        assertEquals(listOf(56, 55, 54), s.restingHr!!.trend7)
        assertNull(s.weight!!.change7Kg)
        assertEquals(-1.1, s.weight!!.change30Kg!!, 0.001)
        assertTrue(s.hasData)
    }

    @Test
    fun emptySummaryHasNoData() {
        val s = HealthSummaryParse.summary("""{"enabled":false,"sleep":null,"steps":null,"resting_hr":null,"weight":null}""")
        assertFalse(s.hasData)
        assertFalse(s.enabled)
        assertNull(HealthSummaryLogic.dayValue(s))
    }

    @Test
    fun dayCardPrefersSleepThenSteps() {
        val s = HealthSummaryParse.summary(full)
        assertEquals("7h 10m" to "8,432", HealthSummaryLogic.dayValue(s))
        val noSleep = HealthSummaryParse.summary("""{"steps":{"as_of":"x","latest":900,"avg7":1,"avg30":1}}""")
        assertEquals("900" to null, HealthSummaryLogic.dayValue(noSleep))
    }

    @Test
    fun formats() {
        assertEquals("8h", HealthSummaryLogic.duration(480))
        assertEquals("+0.4", HealthSummaryLogic.signed(0.4))
        assertEquals("−1.1", HealthSummaryLogic.signed(-1.1))
    }
}
