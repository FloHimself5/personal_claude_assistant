package io.github.jarvis.companion

import io.github.jarvis.companion.data.CardKind
import io.github.jarvis.companion.data.DayCard
import io.github.jarvis.companion.data.DayCards
import io.github.jarvis.companion.data.DayInput
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.TodoFilter
import io.github.jarvis.companion.data.TodosLogic
import io.github.jarvis.companion.data.parseToday
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDateTime

class TodosRedesignTest {
    private val list = TodosLogic.parse(
        JSONObject(
            """{"items":[
            {"id":1,"text":"Pay rent","due":"2026-12-10","done":false,"overdue":true,"today":false,"project":"Home","priority":"high","repeat":"monthly","remind_at":"2026-12-12 09:00"},
            {"id":2,"text":"Buy milk","due":null,"done":false,"project":"Errands","priority":"none","repeat":"none","remind_at":null},
            {"id":3,"text":"Call","due":null,"done":false,"project":null},
            {"id":4,"text":"Soap","due":null,"done":false,"project":"errands"}]}""",
        ),
    )

    @Test
    fun parsesNewFieldsAndDefaults() {
        assertEquals("high", list[0].priority)
        assertEquals("monthly", list[0].repeat)
        assertEquals("2026-12-12 09:00", list[0].remindAt)
        assertEquals("none", list[2].priority)
        assertNull(list[2].project)
        assertEquals(list, TodosLogic.parse(TodosLogic.toJson(list))) // cache round trip
    }

    @Test
    fun projectChipsCountAndFilter() {
        assertEquals(listOf("Errands" to 2, "Home" to 1), TodosLogic.projects(list))
        assertEquals(1, TodosLogic.noneOpen(list))
        assertEquals(listOf(2, 4), TodosLogic.forFilter(list, TodoFilter.Project("Errands")).map { it.id })
        assertEquals(listOf(3), TodosLogic.forFilter(list, TodoFilter.NoProject).map { it.id })
        assertEquals(4, TodosLogic.forFilter(list, TodoFilter.All).size)
        assertEquals(TodoFilter.All, TodosLogic.validFilter(list, TodoFilter.Project("Gone")))
        assertEquals("Home", TodosLogic.projectOf(TodoFilter.Project("Home")))
        assertNull(TodosLogic.projectOf(TodoFilter.All))
    }

    @Test
    fun quickTextCarriesTheProjectOfTheList() {
        assertEquals("buy milk #Errands", TodosLogic.quickText(" buy milk ", "Errands"))
        assertEquals("buy milk #home", TodosLogic.quickText("buy milk #home", "Errands"))
        assertEquals("buy milk", TodosLogic.quickText("buy milk", null))
        assertFalse(TodosLogic.hashable("Big Project"))
    }

    @Test
    fun addBodyHasOnlySetFields() {
        val b = TodosLogic.addBody("x", null, "P", "high", "weekly", "2026-12-12 17:30")
        assertEquals("P", b.getString("project"))
        assertEquals("high", b.getString("priority"))
        assertEquals("weekly", b.getString("repeat"))
        assertEquals("2026-12-12 17:30", b.getString("remind_at"))
        val plain = TodosLogic.addBody("x", null, null)
        assertFalse(plain.has("priority") || plain.has("repeat") || plain.has("project") || plain.has("remind_at"))
    }

    @Test
    fun remindChoices() {
        val now = LocalDateTime.of(2026, 12, 12, 17, 45)
        assertEquals("2026-12-12 18:45", TodosLogic.remindFor(1, now))
        assertNull(TodosLogic.remindFor(2, LocalDateTime.of(2026, 12, 12, 19, 0)))
        assertEquals("2026-12-13 09:00", TodosLogic.remindFor(3, now))
        assertNull(TodosLogic.remindFor(0, now))
    }

    @Test
    fun pendingOpsSitOnTheServerList() {
        val tid = TodosLogic.tempId(123456789L)
        assertTrue(TodosLogic.isLocal(tid))
        val ops = listOf(
            TodosLogic.addOp(tid, " New one ", quick = true, project = "Home"),
            JSONObject().put("op", TodosLogic.DONE).put("id", 3),
            JSONObject().put("op", TodosLogic.DEL).put("id", 2),
            JSONObject().put("op", TodosLogic.EDIT).put("id", 1).put("priority", "low").put("due", JSONObject.NULL),
        )
        val shown = TodosLogic.withPending(list, ops)
        assertEquals(listOf(1, 4, tid), shown.map { it.id })
        assertEquals("low", shown[0].priority)
        assertNull(shown[0].due)
        assertEquals("monthly", shown[0].repeat)
        assertEquals("New one", shown.last().text)
        assertEquals("Home", shown.last().project)
    }

    @Test
    fun editsOfOneTodoMergeIntoOneOp() {
        val first = TodosLogic.mergeFields(null, TodosLogic.editBody(JSONObject().put("priority", "high").put("junk", 1)))
        assertFalse(first.has("junk"))
        val merged = TodosLogic.mergeFields(first, TodosLogic.editBody(JSONObject().put("repeat", "daily").put("priority", "low")))
        assertEquals("low", merged.getString("priority"))
        assertEquals("daily", merged.getString("repeat"))
        assertEquals(TodosLogic.opId(TodosLogic.EDIT, 7), "td:edit:7")
    }

    @Test
    fun todoOpsAreStateKindsNeverOldPrompts() {
        val op = QueuedOp("td:done:3", QueuedOp.TODO, "{}", 0L)
        assertFalse(OfflineLogic.isOld(op, 10L * 24 * 3600 * 1000))
        assertEquals(listOf(op), OfflineLogic.sendable(listOf(op), 10L * 24 * 3600 * 1000, oldApproved = false))
    }

    @Test
    fun todayFocusParsesAndFillsTheCard() {
        val d = parseToday(
            JSONObject(
                """{"date":"2026-12-12","items":[],"focus":[{"id":1,"text":"Pay rent","priority":"high","overdue":true},{"id":2,"text":"Milk"}],"more":4}""",
            ),
        )
        assertEquals(listOf(1, 2), d.focus.map { it.id })
        assertEquals(4, d.moreTodos)
        val card = DayCards.build(DayInput(LocalDateTime.of(2026, 12, 12, 12, 0), d.items, focus = d.focus, moreTodos = d.moreTodos), S)[CardKind.TODOS]!!
        assertEquals("6", card.value)
        assertTrue(card.alert)
        assertEquals(4, card.more)
        assertEquals(2, card.focus.size)
        // no focus (older server): the card still counts the todo items
        assertNull(DayCards.build(DayInput(LocalDateTime.of(2026, 12, 12, 12, 0)), S)[CardKind.TODOS])
    }

    @Test
    fun focusCardTakesAWholeRow() {
        val small = { k: CardKind -> DayCard(k, "1", "x") }
        val focus = DayCard(CardKind.TODOS, "3", "x", focus = list.take(1), more = 2)
        val rows = DayCards.rows(listOf(small(CardKind.WEATHER), focus, small(CardKind.LEAVE), small(CardKind.AGENDA), small(CardKind.DINNER)))
        assertEquals(listOf(1, 1, 2, 1), rows.map { it.size })
        assertEquals(CardKind.TODOS, rows[1][0].kind)
    }

    @Test
    fun dueFromPickersAndClientId() {
        assertEquals("2026-12-24", TodosLogic.dueAt("2026-12-24", null))
        assertEquals("2026-12-24 09:05", TodosLogic.dueAt("2026-12-24", TodosLogic.clock(9, 5)))
        assertEquals("09:05", TodosLogic.dueTime("2026-12-24 09:05"))
        assertNull(TodosLogic.dueTime("2026-12-24"))
        val a = TodosLogic.addOp(-1, "x", quick = true, project = null)
        val b = TodosLogic.addOp(-1, "x", quick = true, project = null)
        assertTrue(a.optString("client_id").startsWith("td-"))
        assertTrue(a.optString("client_id") != b.optString("client_id"))
    }
}
