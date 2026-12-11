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
    fun shortcutsSkipTabDuplicatesAndLocalizePrompts() {
        assertEquals(
            listOf("Briefing", "Leave by?", "Todos"),
            QuickActions.DEFAULT.filter { it.kind != QuickAction.Kind.TOOL }.map { S.get(it.labelRes) },
        )
        assertEquals(listOf("voice_memo", "photo", "paperwork"), QuickActions.DEFAULT.filter { it.kind == QuickAction.Kind.TOOL }.map { it.value })
        assertTrue(QuickActions.DEFAULT.any { it.kind == QuickAction.Kind.SEND && it.text(S) == "/todos" })
        assertEquals("When do I have to leave for my next appointment?", QuickActions.DEFAULT[1].text(S))
    }
}
