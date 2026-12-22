package io.github.jarvis.companion

import io.github.jarvis.companion.widget.NextUp
import io.github.jarvis.companion.widget.TodoItem
import io.github.jarvis.companion.widget.WidgetData
import io.github.jarvis.companion.widget.WidgetFormat
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WidgetFormatTest {
    private val dentist = NextUp("Dentist", "today", "11:00", false, "Main St 1", "10:12", "U2 10:17", 4, false)

    @Test
    fun nextUp() {
        assertEquals("Dentist", WidgetFormat.nextTitle(dentist, S))
        assertEquals("today 11:00 · Main St 1", WidgetFormat.nextWhen(dentist, S))
        assertEquals("Leave by 10:12 · U2 10:17 · +4 min", WidgetFormat.leaveLine(dentist, S))
        assertTrue(WidgetFormat.leaveAlert(dentist))
        val onTime = dentist.copy(delayMin = null)
        assertEquals("Leave by 10:12 · U2 10:17", WidgetFormat.leaveLine(onTime, S))
        assertFalse(WidgetFormat.leaveAlert(onTime))
        assertEquals("Connection cancelled, check alternatives", WidgetFormat.leaveLine(dentist.copy(cancelled = true), S))
        val holiday = NextUp("Holiday", "tomorrow", null, true, "", null, null, null, false)
        assertEquals("tomorrow all day", WidgetFormat.nextWhen(holiday, S))
        assertNull(WidgetFormat.leaveLine(holiday, S))
        assertEquals("Nothing coming up", WidgetFormat.nextTitle(null, S))
        assertNull(WidgetFormat.leaveLine(null, S))
    }

    @Test
    fun todos() {
        assertEquals("• Call mum · today 18:00", WidgetFormat.todoLine(TodoItem("Call mum", "2026-12-10 18:00", false, true), S))
        assertEquals("! Tax return · 08.12.", WidgetFormat.todoLine(TodoItem("Tax return", "2026-12-08", true, false), S))
        assertEquals("• Someday", WidgetFormat.todoLine(TodoItem("Someday", null, false, false), S))
        val d = WidgetData(null, emptyList(), 7, 1, true, null)
        assertEquals("Todos · 7 open, 1 overdue", WidgetFormat.todosHeader(d, S))
        assertEquals("Todos · all done", WidgetFormat.todosHeader(d.copy(openTodos = 0, overdue = 0), S))
        assertEquals("Todos", WidgetFormat.todosHeader(null, S))
    }

    @Test
    fun jobAndUpdated() {
        assertEquals("Job hunt: nothing new", WidgetFormat.jobLine(null, S))
        assertEquals("2 new leads", WidgetFormat.jobLine(WidgetData(null, emptyList(), 0, 0, true, "2 new leads"), S))
        val now = 10_000_000L
        assertEquals("tap to refresh", WidgetFormat.updated(0, now, false, S))
        assertEquals("updated just now", WidgetFormat.updated(now - 20_000, now, false, S))
        assertEquals("updated 5 min ago", WidgetFormat.updated(now - 300_000, now, false, S))
        assertEquals("updated 2 h ago", WidgetFormat.updated(now - 7_200_000, now, false, S))
        assertEquals("updated just now · offline", WidgetFormat.updated(now, now, true, S))
        assertEquals("offline", WidgetFormat.updated(0, now, true, S))
    }

    @Test
    fun oldDataSaysSo() {
        val utc = java.time.ZoneOffset.UTC
        val at = java.time.Instant.parse("2026-12-21T14:05:00Z").toEpochMilli()
        val hour = 60 * 60_000L
        assertNull(WidgetFormat.asOf(0, at, true, S, utc)) // never fetched: the widget has its own empty text
        assertNull(WidgetFormat.asOf(at, at + hour - 1, true, S, utc)) // a missed refresh or two is nothing to report
        assertEquals("As of 14:05", WidgetFormat.asOf(at, at + hour, false, S, utc))
        assertEquals("As of 14:05 · offline", WidgetFormat.asOf(at, at + 3 * hour, true, S, utc))
        assertEquals("As of 21.12. 14:05 · offline", WidgetFormat.asOf(at, at + 20 * hour, true, S, utc))
    }
}
