package io.github.jarvis.companion

import io.github.jarvis.companion.car.CarEventKind
import io.github.jarvis.companion.car.CarFilter
import io.github.jarvis.companion.data.parseRoute
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CarFilterTest {
    private val car = "AA:BB:CC:DD:EE:FF"
    private val connected = "android.bluetooth.device.action.ACL_CONNECTED"
    private val disconnected = "android.bluetooth.device.action.ACL_DISCONNECTED"

    @Test
    fun matchesChosenCarOnly() {
        assertEquals(CarEventKind.CONNECTED, CarFilter.kind(connected, car.lowercase(), car))
        assertEquals(CarEventKind.DISCONNECTED, CarFilter.kind(disconnected, car, car))
        assertNull(CarFilter.kind(connected, "11:22:33:44:55:66", car))
        assertNull(CarFilter.kind("other.action", car, car))
    }

    @Test
    fun noCarChosenIgnoresEverything() {
        assertNull(CarFilter.kind(connected, car, null))
        assertNull(CarFilter.kind(connected, car, ""))
        assertNull(CarFilter.kind(connected, null, car))
    }

    @Test
    fun destinationOnlyRouteCardParses() {
        val r = parseRoute(JSONObject("""{"destination": "Parked car", "end": [52.5, 13.4], "maps_url": "https://maps/x"}"""))
        assertNotNull(r)
        assertTrue(r!!.destinationOnly)
        assertEquals(r.start, r.end)
    }
}
