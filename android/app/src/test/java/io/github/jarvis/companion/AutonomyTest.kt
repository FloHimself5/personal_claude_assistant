package io.github.jarvis.companion

import io.github.jarvis.companion.data.AutonomyLogic
import io.github.jarvis.companion.data.DidItem
import io.github.jarvis.companion.data.shownState
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneOffset

class AutonomyTest {
    private val zone = ZoneOffset.UTC

    // 2026-12-11 12:00 UTC
    private val now = LocalDate.of(2026, 12, 11).atTime(12, 0).toEpochSecond(zone)

    private fun item(
        id: String, created: Long, state: String = "done", level: String = "tell", expires: Long? = null,
        canUndo: Boolean = false, canDecide: Boolean = false, kind: String = "kitchen.add",
    ) = DidItem(id, kind, "Kitchen", "Title $id", level, state, created, expires, canUndo, canDecide)

    @Test
    fun groupsByLocalDayNewestFirst() {
        val items = listOf(
            item("a", now - 3600),
            item("b", now - 86_400 - 60),
            item("c", now - 60),
            item("d", now - 86_400 - 7200),
        )
        val days = AutonomyLogic.groupByDay(items, zone)
        assertEquals(listOf(LocalDate.of(2026, 12, 11), LocalDate.of(2026, 12, 10)), days.map { it.date })
        assertEquals(listOf("c", "a"), days[0].items.map { it.id })
        assertEquals(listOf("b", "d"), days[1].items.map { it.id })
    }

    @Test
    fun groupingUsesTheGivenZone() {
        val t = LocalDate.of(2026, 12, 11).atTime(23, 30).toEpochSecond(zone)
        val plus2 = ZoneOffset.ofHours(2)
        assertEquals(LocalDate.of(2026, 12, 12), AutonomyLogic.groupByDay(listOf(item("a", t)), plus2).single().date)
    }

    @Test
    fun undoCountdown() {
        val undoable = item("u", now - 600, expires = now + 5400, canUndo = true)
        assertEquals(5400L, AutonomyLogic.undoLeft(undoable, now))
        assertEquals(LocalTime.of(13, 30), AutonomyLogic.undoUntil(undoable, zone))
        assertNull(AutonomyLogic.undoLeft(undoable, now + 5400)) // window over
        assertNull(AutonomyLogic.undoLeft(undoable.copy(canUndo = false), now))
        assertNull(AutonomyLogic.undoLeft(item("n", now), now)) // no expiry
    }

    @Test
    fun shownState() {
        assertEquals("done", item("a", now, state = "approved").shownState())
        assertEquals("pending", item("b", now, state = "pending", canDecide = true).shownState())
        assertEquals("expired", item("c", now, state = "pending", canDecide = false).shownState())
        assertEquals("undone", item("d", now, state = "undone").shownState())
    }

    @Test
    fun recentCountCountsOnlyActionsOfTheLastDay() {
        val items = listOf(
            item("a", now - 100),
            item("b", now - 200, state = "approved"),
            item("c", now - 300, state = "undone"),
            item("d", now - 400, state = "pending", canDecide = true),
            item("e", now - 500, state = "denied"),
            item("f", now - 600, state = "failed"),
            item("g", now - 700, kind = "system.usage_defer", state = "done"),
            item("h", now - 86_400 - 1),
        )
        assertEquals(3, AutonomyLogic.recentCount(items, now))
        assertEquals(1, AutonomyLogic.pending(items, now))
        assertEquals(0, AutonomyLogic.recentCount(emptyList(), now))
    }

    @Test
    fun parsesFeedAndUsage() {
        val f = AutonomyLogic.parseFeed(
            JSONObject(
                """{"items":[{"id":"x1","kind":"kitchen.add","kind_title":"Add to shopping list","title":"Added milk","level":"tell",
                  "state":"done","created":1000.5,"expires":2000.0,"can_undo":true,"can_decide":false,"source":""}],
                  "meta":{"enabled":true,"kill_switch":true,"usage":{"percent":92.4,"threshold":90,"deferring":true,"resets_at":3000.0,"waiting":[]}}}""",
            ),
        )
        val i = f.items.single()
        assertEquals(1000L, i.created)
        assertEquals(2000L, i.expires)
        assertTrue(i.canUndo)
        assertFalse(f.meta.on) // kill switch
        assertTrue(f.meta.deferring)
        assertEquals(92.4, f.meta.usagePercent!!, 0.001)
        assertEquals(3000L, f.meta.resetsAt)
    }

    @Test
    fun parsesLevelsWithServerLabelsAndLocksHardNever() {
        val d = AutonomyLogic.parseLevels(
            JSONObject(
                """{"enabled":true,"kill_switch":false,"levels_allowed":["off","ask","tell","silent"],
                  "labels":{"kitchen.add":"Add to the shopping list","bank.pay":"Pay"},
                  "kinds":[{"name":"kitchen.add","title":"t","level":"tell","cap":"silent","lowered":true,"suggest_raise":false},
                           {"name":"bank.pay","title":"Pay","level":"off","cap":"off"},
                           {"name":"mail.send","title":"Send mail","level":"ask","cap":"ask"}]}""",
            ),
        )
        assertEquals("Add to the shopping list", d.kinds[0].label)
        assertTrue(d.kinds[0].lowered)
        assertTrue(d.kinds[1].locked)
        assertFalse(d.kinds[0].locked)
        assertEquals("Send mail", d.kinds[2].label) // no server label: the kind's title
    }

    @Test
    fun levelChoicesStopAtTheCap() {
        val d = AutonomyLogic.parseLevels(
            JSONObject("""{"kinds":[{"name":"a","level":"ask","cap":"ask"},{"name":"b","level":"tell","cap":"silent"},{"name":"c","level":"off","cap":"off"}]}"""),
        )
        assertEquals(listOf("off", "ask"), AutonomyLogic.choices(d.kinds[0], d.allowed))
        assertEquals(listOf("off", "ask", "tell", "silent"), AutonomyLogic.choices(d.kinds[1], d.allowed))
        assertEquals(listOf("off"), AutonomyLogic.choices(d.kinds[2], d.allowed))
    }

    @Test
    fun requestBodies() {
        assertEquals("""{"levels":{"a.b":"ask"}}""", AutonomyLogic.levelBody("a.b", "ask").toString())
        assertEquals("""{"kill_switch":true}""", AutonomyLogic.killBody(true).toString())
    }
}
