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
        assertEquals("Dentist", WidgetFormat.nextTitle(dentist))
        assertEquals("today 11:00 · Main St 1", WidgetFormat.nextWhen(dentist))
        assertEquals("Leave by 10:12 · U2 10:17 · +4 min", WidgetFormat.leaveLine(dentist))
        assertTrue(WidgetFormat.leaveAlert(dentist))
        val onTime = dentist.copy(delayMin = null)
        assertEquals("Leave by 10:12 · U2 10:17", WidgetFormat.leaveLine(onTime))
        assertFalse(WidgetFormat.leaveAlert(onTime))
        assertEquals("Connection cancelled, check alternatives", WidgetFormat.leaveLine(dentist.copy(cancelled = true)))
        val holiday = NextUp("Holiday", "tomorrow", null, true, "", null, null, null, false)
        assertEquals("tomorrow all day", WidgetFormat.nextWhen(holiday))
        assertNull(WidgetFormat.leaveLine(holiday))
        assertEquals("Nothing coming up", WidgetFormat.nextTitle(null))
        assertNull(WidgetFormat.leaveLine(null))
    }

    @Test
    fun todos() {
        assertEquals("• Call mum · today 18:00", WidgetFormat.todoLine(TodoItem("Call mum", "2026-12-10 18:00", false, true)))
        assertEquals("! Tax return · 08.12.", WidgetFormat.todoLine(TodoItem("Tax return", "2026-12-08", true, false)))
        assertEquals("• Someday", WidgetFormat.todoLine(TodoItem("Someday", null, false, false)))
        val d = WidgetData(null, emptyList(), 7, 1, true, null)
        assertEquals("Todos · 7 open, 1 overdue", WidgetFormat.todosHeader(d))
        assertEquals("Todos · all done", WidgetFormat.todosHeader(d.copy(openTodos = 0, overdue = 0)))
        assertEquals("Todos", WidgetFormat.todosHeader(null))
    }

    @Test
    fun jobAndUpdated() {
        assertEquals("Job hunt: nothing new", WidgetFormat.jobLine(null))
        assertEquals("2 new leads", WidgetFormat.jobLine(WidgetData(null, emptyList(), 0, 0, true, "2 new leads")))
        val now = 10_000_000L
        assertEquals("tap to refresh", WidgetFormat.updated(0, now))
        assertEquals("updated just now", WidgetFormat.updated(now - 20_000, now))
        assertEquals("updated 5 min ago", WidgetFormat.updated(now - 300_000, now))
        assertEquals("updated 2 h ago", WidgetFormat.updated(now - 7_200_000, now))
        assertEquals("updated just now · offline", WidgetFormat.updated(now, now, "timeout"))
        assertEquals("offline · timeout", WidgetFormat.updated(0, now, "timeout"))
    }
}
