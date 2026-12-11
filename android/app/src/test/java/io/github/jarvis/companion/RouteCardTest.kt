package io.github.jarvis.companion

import io.github.jarvis.companion.data.LatLon
import io.github.jarvis.companion.data.parseMessage
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class RouteCardTest {
    private fun msg(data: String) = JSONObject(
        """
        {"id": "4", "role": "assistant", "text": "x", "created": 1.0, "importance": "low",
         "card": {"title": "🚗 home → Main St", "subtitle": "25 min", "accent": "default", "sections": [],
                  "buttons": [{"label": "Open in Google Maps", "action_id": "", "url": "https://maps/x"}],
                  "footer": "", "kind": "route", "data": $data}}
        """.trimIndent(),
    )

    @Test
    fun parsesRouteData() {
        val r = parseMessage(
            msg(
                """{"origin": "home", "destination": "Main St", "minutes": 65, "delay_min": 4, "km": 18.24,
                    "leave_by": "09:05", "arrive_by": "09:30", "start": [52.52, 13.4], "end": [52.4, 13.1],
                    "points": [[52.52, 13.4], [52.45, 13.2], [52.4, 13.1]], "maps_url": "https://maps/x"}""",
            ),
        ).card!!.route!!
        assertEquals("home", r.origin)
        assertEquals(LatLon(52.45, 13.2), r.points[1])
        assertEquals("1 h 05 min", r.durationText)
        assertEquals("+4 min traffic", r.trafficText)
        assertEquals("18.2 km", r.kmText)
        assertEquals("09:05", r.leaveBy)
        assertEquals("https://maps/x", r.mapsUrl)
    }

    @Test
    fun missingGeometryFallsBackToStartEnd() {
        val r = parseMessage(msg("""{"minutes": 5, "delay_min": 0, "km": 2, "start": [1.0, 2.0], "end": [3.0, 4.0]}""")).card!!.route!!
        assertEquals(listOf(LatLon(1.0, 2.0), LatLon(3.0, 4.0)), r.line)
        assertEquals("no delay", r.trafficText)
        assertEquals(true, r.mapsUrl.contains("travelmode=driving"))
    }

    @Test
    fun unusableDataGivesNoRoute() {
        assertNull(parseMessage(msg("""{"minutes": 5}""")).card!!.route)
        assertNotNull(parseMessage(msg("""{"start": [1, 2], "end": [3, 4]}""")).card!!.route)
    }

    @Test
    fun outOfRangeCoordinatesAreDropped() {
        val r = parseMessage(
            msg("""{"start": [52.52, 13.4], "end": [52.4, 13.1], "points": [[52.52, 13.4], [1e300, 13.2], [95.0, 0.0], [52.4, 13.1]]}"""),
        ).card!!.route!!
        assertEquals(2, r.points.size)
        assertNull(parseMessage(msg("""{"start": [52.52, 13.4], "end": [52.4, 500.0]}""")).card!!.route)
    }
}
