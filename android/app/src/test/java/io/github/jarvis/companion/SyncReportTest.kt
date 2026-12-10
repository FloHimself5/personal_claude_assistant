package io.github.jarvis.companion

import io.github.jarvis.companion.health.SyncReport
import io.github.jarvis.companion.health.SyncStatus
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SyncReportTest {
    @Test
    fun summaries() {
        assertEquals(
            "uploaded 7 days, 120 heart_rate_5min",
            SyncReport(SyncStatus.OK, uploaded = mapOf("days" to 7, "heart_rate_5min" to 120, "spo2" to 0)).summary(),
        )
        assertEquals("permissions missing: HEART_RATE, STEPS", SyncReport(SyncStatus.NO_PERMISSIONS, missing = listOf("HEART_RATE", "STEPS")).summary())
        assertEquals("Health Connect unavailable", SyncReport(SyncStatus.UNAVAILABLE).summary())
        assertEquals("no records in range", SyncReport(SyncStatus.NO_RECORDS).summary())
        val http = SyncReport(SyncStatus.HTTP_ERROR, read = mapOf("days" to 3), httpCode = 404).summary()
        assertEquals("upload failed: HTTP 404 · read 3 days", http)
        assertFalse(SyncReport(SyncStatus.HTTP_ERROR, httpCode = 500).ok)
        assertTrue(SyncReport(SyncStatus.NO_RECORDS).ok)
    }

    @Test
    fun helpers() {
        assertEquals("STEPS", SyncReport.shortName("android.permission.health.READ_STEPS"))
        assertEquals(mapOf("days" to 3, "spo2" to 1), SyncReport.add(mapOf("days" to 1), mapOf("days" to 2, "spo2" to 1)))
    }
}
