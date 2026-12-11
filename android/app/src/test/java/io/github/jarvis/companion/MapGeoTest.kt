package io.github.jarvis.companion

import io.github.jarvis.companion.data.LatLon
import io.github.jarvis.companion.ui.MapGeo
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MapGeoTest {
    private val a = LatLon(52.52, 13.40)
    private val b = LatLon(52.40, 13.10)

    @Test
    fun rejectsNonFiniteAndOutOfBoundsCoordinates() {
        assertTrue(MapGeo.valid(a))
        assertFalse(MapGeo.valid(LatLon(Double.NaN, 1.0)))
        assertFalse(MapGeo.valid(LatLon(1.0, Double.POSITIVE_INFINITY)))
        assertFalse(MapGeo.valid(LatLon(91.0, 0.0)))
        assertFalse(MapGeo.valid(LatLon(0.0, -181.0)))
        assertEquals(listOf(a, b), MapGeo.points(listOf(a, LatLon(Double.NaN, 0.0), b, LatLon(1e300, 1e300))))
    }

    @Test
    fun noPlanForDegenerateSizeOrNoPoints() {
        assertNull(MapGeo.plan(listOf(a, b), 0, 200, 28, 20))
        assertNull(MapGeo.plan(listOf(a, b), 300, -1, 28, 20))
        assertNull(MapGeo.plan(listOf(a, b), 100_000, 200, 28, 20))
        assertNull(MapGeo.plan(emptyList(), 300, 200, 28, 20))
        assertNull(MapGeo.plan(listOf(LatLon(Double.NaN, Double.NaN)), 300, 200, 28, 20))
        assertNull(MapGeo.fitZoom(listOf(a), 0, 0, 28, 20))
    }

    @Test
    fun fitsTheRouteInsideTheBox() {
        val p = MapGeo.plan(listOf(a, b), 400, 225, 28, 20)!!
        assertTrue(p.zoom in MapGeo.MIN_ZOOM..20)
        for (pt in listOf(a, b)) {
            assertTrue(p.x(pt) in 0.0..400.0)
            assertTrue(p.y(pt) in 0.0..225.0)
        }
        // one zoom closer would not fit
        val span = MapGeo.worldX(a.lon, p.zoom + 1) - MapGeo.worldX(b.lon, p.zoom + 1)
        assertTrue(span > 400 - 56 || MapGeo.worldY(b.lat, p.zoom + 1) - MapGeo.worldY(a.lat, p.zoom + 1) > 225 - 56)
        // tiles cover the box and are in range
        val n = 1 shl p.zoom
        assertTrue(p.tiles.all { it.x in 0 until n && it.y in 0 until n })
        assertTrue(p.tiles.size <= (400 / 256 + 2) * (225 / 256 + 2))
    }

    @Test
    fun singlePointUsesStreetZoomCappedBySource() {
        assertEquals(MapGeo.POINT_ZOOM, MapGeo.fitZoom(listOf(a), 400, 225, 28, 20))
        assertEquals(MapGeo.POINT_ZOOM, MapGeo.fitZoom(listOf(a, a), 400, 225, 28, 20))
        assertEquals(12, MapGeo.fitZoom(listOf(a), 400, 225, 28, 12))
    }

    @Test
    fun extremeInputsStayBounded() {
        // whole-world span and pole-near points: lowest zoom, tiles wrapped into range, no rows beyond the poles
        val p = MapGeo.plan(listOf(LatLon(89.9, -180.0), LatLon(-89.9, 180.0)), 2048, 2048, 0, 20)!!
        assertEquals(MapGeo.MIN_ZOOM, p.zoom)
        val n = 1 shl p.zoom
        assertTrue(p.tiles.all { it.x in 0 until n && it.y in 0 until n })
        assertTrue(p.tiles.size <= 10 * 10)
        assertTrue(MapGeo.worldY(90.0, 3).isFinite())
        assertEquals(MapGeo.MIN_ZOOM.toDouble(), MapGeo.clampZoom(Double.NaN, 20), 0.0)
        assertEquals(20.0, MapGeo.clampZoom(99.0, 20), 0.0)
        assertEquals(MapGeo.MIN_ZOOM.toDouble(), MapGeo.clampZoom(-5.0, 20), 0.0)
        assertNotNull(MapGeo.plan(listOf(LatLon(0.0, 179.9999), LatLon(0.0, -179.9999)), 300, 200, 28, 20))
    }
}
