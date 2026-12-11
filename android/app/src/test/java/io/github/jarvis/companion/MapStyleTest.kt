package io.github.jarvis.companion

import io.github.jarvis.companion.ui.MapStyle
import io.github.jarvis.companion.ui.MapTiles
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class MapStyleTest {
    @Test fun autoFollowsTheTheme() {
        val light = MapTiles.resolve(MapStyle.AUTO, dark = false)
        val dark = MapTiles.resolve(MapStyle.AUTO, dark = true)
        assertEquals("https://a.basemaps.cartocdn.com/rastertiles/voyager/3/4/5.png", MapTiles.tileUrl(light.bases[0], 3, 4, 5))
        assertEquals("https://d.basemaps.cartocdn.com/rastertiles/dark_all/3/4/5.png", MapTiles.tileUrl(dark.bases[3], 3, 4, 5))
        assertTrue(light.attribution.contains("CARTO") && light.attribution.contains("OpenStreetMap"))
    }

    @Test fun fixedStylesIgnoreTheTheme() {
        for (s in listOf(MapStyle.OSM, MapStyle.HOT, MapStyle.TOPO)) assertEquals(MapTiles.resolve(s, true), MapTiles.resolve(s, false))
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
