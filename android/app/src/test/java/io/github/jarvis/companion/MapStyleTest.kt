package io.github.jarvis.companion

import io.github.jarvis.companion.ui.MapLook
import io.github.jarvis.companion.ui.MapStyle
import io.github.jarvis.companion.ui.MapTiles
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class MapStyleTest {
    @Test fun autoFollowsTheTheme() {
        val light = MapTiles.resolve(MapStyle.AUTO, dark = false)
        val dark = MapTiles.resolve(MapStyle.AUTO, dark = true)
        assertEquals("https://tile.openstreetmap.org/3/4/5.png", MapTiles.tileUrl(light.bases[0], 3, 4, 5))
        assertEquals(light.bases, dark.bases)
        assertTrue(light.attribution.contains("OpenStreetMap contributors"))
        assertEquals(MapLook.SOFT, light.look)
        assertEquals(MapLook.DARK, dark.look)
        assertEquals(20, MapTiles.colorMatrix(dark)!!.size)
        assertNotNull(MapTiles.colorMatrix(MapTiles.resolve(MapStyle.OSM, true)))
        assertNull(MapTiles.colorMatrix(MapTiles.resolve(MapStyle.CLASSIC, false)))
        assertNotNull(MapTiles.colorMatrix(MapTiles.resolve(MapStyle.DARK, false)))
        assertNull(MapTiles.colorMatrix(MapTiles.resolve(MapStyle.TOPO, true)))
    }

    private fun apply(m: FloatArray, r: Int, g: Int, b: Int): IntArray = IntArray(3) { i ->
        (m[i * 5] * r + m[i * 5 + 1] * g + m[i * 5 + 2] * b + m[i * 5 + 4]).coerceIn(0f, 255f).toInt()
    }

    private fun near(exp: IntArray, got: IntArray) = exp.indices.forEach { assertEquals("channel $it ${got.toList()}", exp[it].toDouble(), got[it].toDouble(), 2.0) }

    @Test fun softLookMatchesTheCssFilter() {
        val m = MapTiles.colorMatrix(MapTiles.resolve(MapStyle.OSM, false))!!
        near(intArrayOf(255, 255, 255), apply(m, 255, 255, 255))
        near(intArrayOf(10, 10, 10), apply(m, 0, 0, 0))
        near(intArrayOf(205, 154, 93), apply(m, 255, 140, 0)) // road orange
    }

    @Test fun darkLookMatchesTheCssFilter() {
        val m = MapTiles.colorMatrix(MapTiles.resolve(MapStyle.DARK, false))!!
        near(intArrayOf(13, 13, 13), apply(m, 255, 255, 255))
        near(intArrayOf(255, 255, 255), apply(m, 0, 0, 0))
        near(intArrayOf(208, 96, 0), apply(m, 255, 140, 0))
    }

    @Test fun userAgentNamesAppAndVersion() {
        assertEquals("JarvisCompanion/1.2.3", MapTiles.userAgent("1.2.3"))
        assertEquals("JarvisCompanion/unknown", MapTiles.userAgent(null))
    }

    @Test fun fixedStylesIgnoreTheTheme() {
        for (s in listOf(MapStyle.OSM, MapStyle.DARK, MapStyle.HOT, MapStyle.TOPO)) assertEquals(MapTiles.resolve(s, true), MapTiles.resolve(s, false))
        assertEquals("https://tile.openstreetmap.org/1/2/3.png", MapTiles.tileUrl(MapTiles.resolve(MapStyle.OSM, true).bases[0], 1, 2, 3))
        assertTrue(MapTiles.resolve(MapStyle.HOT, false).bases.all { it.contains("tile.openstreetmap.fr/hot/") })
        assertTrue(MapTiles.resolve(MapStyle.TOPO, false).bases.all { it.contains("opentopomap.org") })
    }

    @Test fun everyStyleCreditsOpenStreetMapAndParses() {
        for (s in MapStyle.entries) {
            assertTrue(MapTiles.resolve(s, false).attribution.startsWith("© OpenStreetMap contributors"))
            assertEquals(s, MapTiles.parse(s.id))
        }
        assertEquals(MapStyle.AUTO, MapTiles.parse(null))
        assertEquals(MapStyle.AUTO, MapTiles.parse("bogus"))
    }
}
