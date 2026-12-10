package io.github.jarvis.companion

import io.github.jarvis.companion.data.QuickAction
import io.github.jarvis.companion.data.QuickActions
import io.github.jarvis.companion.data.TodayItem
import io.github.jarvis.companion.data.hhmm
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TodayTest {
    private fun item(time: String?, kind: String) = TodayItem(time, kind, "t", "", false, null)

    @Test
    fun clockUsesServerWallTime() {
        assertEquals("10:12", hhmm("2026-12-10T10:12:00+01:00"))
        assertEquals("07:05", hhmm("2026-12-10T07:05:30-05:00"))
        assertNull(hhmm("not a time"))
    }

    @Test
    fun untimedRowsGetATag() {
        assertEquals("ALL DAY", item(null, "event").clock)
        assertEquals("DUE", item(null, "todo").clock)
        assertEquals("NOW", item(null, "job").clock)
        assertEquals("08:00", item("2026-12-10T08:00:00+01:00", "briefing").clock)
    }

    @Test
    fun quickActionsFollowServerFeatures() {
        val none = QuickActions.visible(QuickActions.DEFAULT, emptyMap()).map { it.label }
        assertTrue("Lights" !in none && "Today" !in none && "Briefing" in none && "Todos" in none)
        val all = QuickActions.visible(QuickActions.DEFAULT, mapOf("home" to true, "today" to true))
        assertEquals(QuickActions.DEFAULT, all)
        assertTrue(QuickActions.DEFAULT.any { it.kind == QuickAction.Kind.SEND && it.value == "/todos" })
    }
}
