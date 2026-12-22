package io.github.jarvis.companion

import io.github.jarvis.companion.data.TodayItem
import io.github.jarvis.companion.data.parseHome
import io.github.jarvis.companion.widget.AgentsLogic
import io.github.jarvis.companion.widget.BriefingLogic
import io.github.jarvis.companion.widget.CommuteFormat
import io.github.jarvis.companion.widget.MessageLogic
import io.github.jarvis.companion.widget.ParkingLogic
import io.github.jarvis.companion.widget.RoomRow
import io.github.jarvis.companion.widget.RoomsLogic
import io.github.jarvis.companion.widget.parseCommute
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WidgetFeedsTest {
    private val commute = parseCommute(
        JSONObject(
            """{"label":"Work","active":true,"until":"09:00","car":{"minutes":34,"traffic_min":6,"km":41,"leave_by":"07:50"},
            "trains":[{"dep":"07:42","arr":"08:31","line":"S6","changes":1,"delay_min":2,"minutes":49},
                      {"dep":"08:12","arr":"09:01","line":"S6","changes":0,"delay_min":0,"minutes":49}],"recommendation":null}""",
        ),
    )

    @Test
    fun commuteLinesAndChips() {
        val car = commute.car!!
        assertEquals("34 min · +6 traffic", CommuteFormat.carLine(car, S))
        assertEquals("34 min", CommuteFormat.carLine(car.copy(trafficMin = 0), S))
        assertEquals("leave 07:50", CommuteFormat.leaveChip(car, S))
        val t = commute.trains[0]
        assertEquals("07:42 → 08:31 · S6", CommuteFormat.trainLine(t))
        assertEquals("+2 min" to true, CommuteFormat.trainChip(t, S))
        assertEquals("on time" to false, CommuteFormat.trainChip(commute.trains[1], S))
    }

    @Test
    fun commuteWindowAndNextTrain() {
        assertTrue(CommuteFormat.show(commute, "07:15"))
        assertFalse(CommuteFormat.show(commute, "09:00"))
        assertFalse(CommuteFormat.show(commute.copy(active = false), "07:15"))
        assertFalse(CommuteFormat.show(commute.copy(car = null, trains = emptyList()), "07:15"))
        assertFalse(CommuteFormat.show(null, "07:15"))
        assertEquals("08:12", CommuteFormat.nextTrain(commute.trains, "07:50")!!.dep)
        assertEquals("07:42", CommuteFormat.nextTrain(commute.trains, "09:30")!!.dep) // all gone: first listed
    }

    @Test
    fun nextAppointmentIsFirstTimedUnfinished() {
        fun row(title: String, time: String?, done: Boolean = false) = TodayItem(time, "event", title, "", done, null)
        val items = listOf(row("all day", null), row("past", "2026-12-10T08:00:00+01:00", done = true), row("dentist", "2026-12-10T11:00:00+01:00"))
        assertEquals("dentist", CommuteFormat.nextAppointment(items)!!.title)
        assertNull(CommuteFormat.nextAppointment(listOf(row("all day", null))))
    }

    @Test
    fun roomRowsIncludePlugsAndFormat() {
        val home = parseHome(
            JSONObject(
                """{"groups":[{"id":"g1","kind":"room","name":"Living room","grouped_light":"gl1","on":true,"brightness":80,"lights":[],"scenes":[]},
                {"id":"g2","kind":"room","name":"Bedroom","grouped_light":"gl2","on":false,"brightness":null,"lights":[],"scenes":[]}],
                "plugs":[{"id":"p1","name":"Coffee machine","on":true,"watts":850}],"any_on":true}""",
            ),
        )
        val rows = RoomsLogic.rows(home)
        assertEquals(listOf("Living room", "Bedroom", "Coffee machine"), rows.map { it.name })
        assertEquals(listOf("🛋", "🛏", "🔌"), rows.map(RoomsLogic::icon))
        assertEquals(listOf("80%", "off", "850 W"), rows.map { RoomsLogic.value(it, S) })
        assertEquals(listOf("ON", "OFF", "ON"), rows.map { RoomsLogic.pill(it, S) })
        val body = RoomsLogic.toggleBody(rows[0])
        assertEquals("gl1", body.getString("id"))
        assertEquals("grouped_light", body.getString("type"))
        assertFalse(body.getBoolean("on"))
        assertEquals("plug", RoomsLogic.toggleBody(rows[2]).getString("type"))
        assertEquals("on", RoomsLogic.value(RoomRow("x", "room", "Hall", true, null, null), S))
        assertEquals(1, RoomsLogic.slots(40))
        assertEquals(2, RoomsLogic.slots(120)) // 48 dp rows
    }

    @Test
    fun agentsSummary() {
        val json = """{"jobs":[{"id":"a","agent":"jobhunt","mode":"search","status":"running","activity":"web search: x"},
            {"id":"b","agent":"mail","status":"waiting","activity":"waiting for your answer"},
            {"id":"c","agent":"docs","status":"running","activity":"reading file"},
            {"id":"d","agent":"old","status":"done"}]}"""
        val s = AgentsLogic.parse(json)
        assertEquals("jobhunt · searching", AgentsLogic.line(s, S))
        assertEquals("+1 more running", AgentsLogic.more(s, S))
        assertEquals("1 pending", AgentsLogic.chip(s, S))
        val idle = AgentsLogic.parse("""{"jobs":[]}""")
        assertEquals("No agents running", AgentsLogic.line(idle, S))
        assertNull(AgentsLogic.chip(idle, S))
        assertEquals("Waiting for you", AgentsLogic.line(AgentsLogic.parse("""{"jobs":[{"id":"b","agent":"m","status":"waiting"}]}"""), S))
    }

    @Test
    fun messageSnippetAndParse() {
        val m = MessageLogic.parse("""{"message":{"id":3,"person":"Alex","text":"Dinner at 7?","at":"x","unread":true}}""")!!
        assertEquals("Alex", m.person)
        assertTrue(m.unread)
        assertNull(MessageLogic.parse("""{"message":null}"""))
        assertEquals("a b", MessageLogic.snippet("a\n  b"))
        assertEquals(10, MessageLogic.snippet("x".repeat(40), 10).length)
    }

    @Test
    fun parkingTexts() {
        val p = ParkingLogic.parse("""{"spot":{"ts":1000.0,"address":"Main St 1","left":false,"walk_min":6,"maps_url":"https://m"}}""")!!
        val now = 1000_000L + 2 * 3600_000L
        assertEquals("Parked 2 h ago", ParkingLogic.title(p, now, S))
        assertEquals("Last parked 2 h ago", ParkingLogic.title(p.copy(left = true), now, S))
        assertEquals("Main St 1 · 6 min walk", ParkingLogic.detail(p, S))
        assertEquals("Main St 1", ParkingLogic.detail(p.copy(walkMin = null), S))
        assertEquals("just now", ParkingLogic.ago(1000.0, 1000_000L, S))
        assertEquals("5 min ago", ParkingLogic.ago(1000.0, 1000_000L + 5 * 60_000, S))
        assertEquals("2 d ago", ParkingLogic.ago(1000.0, 1000_000L + 49 * 3600_000L, S))
        assertNull(ParkingLogic.parse("""{"spot":null}"""))
        assertEquals("Parked by Sam 2 h ago", ParkingLogic.title(p.copy(by = "Sam"), now, S))
        assertEquals("Sam", ParkingLogic.parse("""{"spot":{"ts":1.0,"by":"Sam"}}""")!!.by)
    }

    @Test
    fun briefingItemsAndEmptyState() {
        val b = BriefingLogic.parse("""{"items":["a","b","c","d"],"at":null,"next_at":"07:30"}""")
        assertEquals(listOf("a", "b", "c"), b.items)
        val empty = BriefingLogic.parse("""{"items":[],"at":null,"next_at":null}""")
        assertEquals("Briefing at 08:00", BriefingLogic.empty(empty, S))
        assertEquals("Briefing at 07:30", BriefingLogic.empty(b.copy(items = emptyList()), S))
    }
}
