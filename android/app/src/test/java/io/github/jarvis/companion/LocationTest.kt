package io.github.jarvis.companion

import io.github.jarvis.companion.location.Geofence
import io.github.jarvis.companion.location.PointQueue
import io.github.jarvis.companion.location.Zone
import io.github.jarvis.companion.location.ZoneTransition
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files

class LocationTest {
    private val home = Zone("home", 52.5, 13.4, 100.0)
    private val work = Zone("work", 52.52, 13.45, 150.0)

    /** About [m] metres north of [z]'s centre. */
    private fun north(z: Zone, m: Double) = (z.lat + m / 111_195.0) to z.lon

    @Test
    fun distanceIsRoughlyRight() {
        val (lat, lon) = north(home, 1000.0)
        assertEquals(1000.0, Geofence.distanceM(home.lat, home.lon, lat, lon), 1.0)
    }

    @Test
    fun enterAndLeaveWithHysteresis() {
        val zones = listOf(home, work)
        val (inLat, inLon) = north(home, 50.0)
        val (after, t) = Geofence.evaluate(zones, emptySet(), inLat, inLon, 20.0)
        assertEquals(setOf("home"), after)
        assertEquals(listOf(ZoneTransition("home", true)), t)
        // Just outside the radius but within the hysteresis band (30 m): still home, no event.
        val (edgeLat, edgeLon) = north(home, 120.0)
        val (still, none) = Geofence.evaluate(zones, after, edgeLat, edgeLon, 20.0)
        assertEquals(setOf("home"), still)
        assertTrue(none.isEmpty())
        // ...but entering from outside at that distance doesn't count.
        assertTrue(Geofence.evaluate(zones, emptySet(), edgeLat, edgeLon, 20.0).first.isEmpty())
        // Far away: leave.
        val (farLat, farLon) = north(home, 500.0)
        val (gone, left) = Geofence.evaluate(zones, still, farLat, farLon, 20.0)
        assertTrue(gone.isEmpty())
        assertEquals(listOf(ZoneTransition("home", false)), left)
    }

    @Test
    fun inaccurateFixesAndDeletedZonesChangeNothing() {
        val (farLat, farLon) = north(home, 5000.0)
        val (kept, t) = Geofence.evaluate(listOf(home), setOf("home", "gone"), farLat, farLon, 900.0)
        assertEquals(setOf("home"), kept)
        assertTrue(t.isEmpty())
    }

    @Test
    fun queuePersistsAndCaps() {
        val dir = Files.createTempDirectory("q").toFile()
        val f = File(dir, "q.txt")
        val q = PointQueue(f, cap = 3)
        (1..5).forEach { q.add("""{"n":$it}""") }
        assertEquals(3, q.size)
        assertEquals(listOf("""{"n":3}""", """{"n":4}"""), q.peek(2))
        q.drop(1)
        val reloaded = PointQueue(f, cap = 3)
        assertEquals(listOf("""{"n":4}""", """{"n":5}"""), reloaded.peek(10))
        reloaded.clear()
        assertEquals(0, PointQueue(f).size)
        dir.deleteRecursively()
    }
}
