package io.github.jarvis.companion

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
        assertNull(MapTiles.darkMatrix(light))
        assertEquals(20, MapTiles.darkMatrix(dark)!!.size)
        assertNull(MapTiles.darkMatrix(MapTiles.resolve(MapStyle.OSM, true)))
        assertNotNull(MapTiles.darkMatrix(MapTiles.resolve(MapStyle.DARK, false)))
        assertNull(MapTiles.darkMatrix(MapTiles.resolve(MapStyle.TOPO, true)))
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
