package io.github.jarvis.companion

import io.github.jarvis.companion.data.CardKind
import io.github.jarvis.companion.data.DayCards
import io.github.jarvis.companion.data.DayInput
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.data.TodayItem
import io.github.jarvis.companion.data.TodosLogic
import io.github.jarvis.companion.data.parseToday
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.LocalDateTime

class TodosSlippedTest {
    private val today = LocalDate.of(2026, 12, 16)
    private val strings = Strings { id, args -> "s$id:" + args.joinToString(",") }

    private fun row(json: String) = TodosLogic.parseOne(JSONObject(json), today)

    @Test
    fun parsesNewFieldsAndDefaultsForOlderServers() {
        val n = row("""{"id":1,"text":"a","due":"2026-12-15","source":"automation","kind":"bill","show_from":"2026-12-20","archived":true,"slipped":true}""")
        assertEquals("automation", n.source)
        assertEquals("bill", n.kind)
        assertEquals("2026-12-20", n.showFrom)
        assertTrue(n.archived)
        assertTrue(n.slipped) // the server's value wins
        val old = row("""{"id":2,"text":"b","due":null}""")
        assertEquals("", old.source)
        assertNull(old.showFrom)
        assertFalse(old.archived)
        assertFalse(old.slipped)
        assertEquals(listOf(n, old), TodosLogic.parse(TodosLogic.toJson(listOf(n, old))))
    }

    @Test
    fun slippedComputedLocallyOnlyWithoutServerFlag() {
        assertTrue(row("""{"id":1,"text":"a","due":"2026-12-12"}""").slipped) // 4 days
        assertFalse(row("""{"id":1,"text":"a","due":"2026-12-13"}""").slipped) // 3 days
        assertFalse(row("""{"id":1,"text":"a","due":"2026-11-01","kind":"bill"}""").slipped)
        assertFalse(row("""{"id":1,"text":"a","due":"2026-11-01","slipped":false}""").slipped)
        val (open, slipped) = TodosLogic.split(listOf(row("""{"id":1,"text":"a","due":"2026-11-01"}"""), row("""{"id":2,"text":"b"}""")))
        assertEquals(listOf(2), open.map { it.id })
        assertEquals(listOf(1), slipped.map { it.id })
    }

    @Test
    fun todaySlippedSectionParsesInEveryShape() {
        assertEquals(2, TodosLogic.slippedCount(JSONObject("""{"slipped":[{"id":1},{"id":2}]}""")))
        assertEquals(3, TodosLogic.slippedCount(JSONObject("""{"slipped":{"count":3,"items":[]}}""")))
        assertEquals(1, TodosLogic.slippedCount(JSONObject("""{"slipped":{"items":[{"id":1}]}}""")))
        assertEquals(4, TodosLogic.slippedCount(JSONObject("""{"slipped":4}""")))
        assertNull(TodosLogic.slippedCount(JSONObject("""{"items":[]}""")))
        assertEquals(2, parseToday(JSONObject("""{"date":"2026-12-16","items":[],"slipped":[{"id":1},{"id":2}]}""")).slipped)
    }

    @Test
    fun slippedFromOverdueDetails() {
        assertTrue(TodosLogic.slippedDetail("overdue since 08.12.", today))
        assertFalse(TodosLogic.slippedDetail("overdue since 14.12.", today))
        assertTrue(TodosLogic.slippedDetail("overdue since 30.12.", today)) // last year's
        assertFalse(TodosLogic.slippedDetail("due today", today))
        assertEquals(1, TodosLogic.slippedFromDetails(listOf("overdue since 08.12.", "overdue since 15.12.", ""), today))
    }

    @Test
    fun todayCardShowsSlippedCountInsteadOfList() {
        fun item(detail: String) = TodayItem(null, "todo", "t", detail, false, null)
        val now = LocalDateTime.of(2026, 12, 16, 12, 0)
        val local = DayCards.build(DayInput(now, listOf(item("overdue since 01.12."), item("overdue since 02.12."), item("due today"))), strings)[CardKind.TODOS]!!
        assertEquals("1", local.value) // slipped rows are out of the list
        assertTrue(local.sub!!.contains("2"))
        val server = DayCards.build(DayInput(now, listOf(item("due today")), slipped = 5), strings)[CardKind.TODOS]!!
        assertTrue(server.sub!!.contains("5"))
        val onlySlipped = DayCards.build(DayInput(now, emptyList(), slipped = 2), strings)[CardKind.TODOS]!!
        assertEquals("2", onlySlipped.value)
        assertNull(DayCards.build(DayInput(now, emptyList(), slipped = 0), strings)[CardKind.TODOS])
    }

    @Test
    fun snoozeDatesAndOps() {
        assertEquals("2026-12-17", TodosLogic.snoozeDate(0, today))
        assertEquals("2026-12-21", TodosLogic.snoozeDate(1, today)) // Wed -> next Monday
        assertNull(TodosLogic.snoozeDate(2, today))
        val s = TodosLogic.snoozeOp(7, "2026-12-17")
        assertEquals("td:snooze:7", TodosLogic.opId(s.getString("op"), 7))
        assertTrue(s.getString("client_id").startsWith("td-"))
        assertTrue(s.getString("client_id") != TodosLogic.snoozeOp(7, "2026-12-17").getString("client_id"))
        assertEquals("2026-12-17", TodosLogic.patchBody(s).getString("show_from"))
        assertEquals(s.getString("client_id"), TodosLogic.patchBody(s).getString("client_id"))
        val r = TodosLogic.rescheduleOp(7, "someday")
        assertEquals("someday", TodosLogic.postBody(r).getString("when"))
        assertTrue(TodosLogic.patchBody(TodosLogic.idOp(TodosLogic.ARCHIVE, 7)).getBoolean("archived"))
        assertFalse(TodosLogic.postBody(TodosLogic.idOp(TodosLogic.ACCEPT, 7)).has("when"))
    }

    @Test
    fun pendingOpsShowOnTheList() {
        val items = listOf(
            row("""{"id":1,"text":"a","due":"2026-11-01"}"""), row("""{"id":2,"text":"b"}"""), row("""{"id":3,"text":"c"}"""), row("""{"id":4,"text":"d"}"""),
        )
        val ops = listOf(
            TodosLogic.snoozeOp(2, "2026-12-17"), TodosLogic.rescheduleOp(1, "2026-12-20"), TodosLogic.idOp(TodosLogic.ARCHIVE, 3),
        )
        val shown = TodosLogic.withPending(items, ops)
        assertEquals(listOf(1, 4), shown.map { it.id })
        assertEquals("2026-12-20", shown[0].due)
        assertFalse(shown[0].slipped)
        val inbox = TodosLogic.inboxWithPending(items, listOf(TodosLogic.idOp(TodosLogic.ACCEPT, 1), TodosLogic.idOp(TodosLogic.DROP, 4), TodosLogic.snoozeOp(2, "x")))
        assertEquals(listOf(2, 3), inbox.map { it.id })
    }
}
