package io.github.jarvis.companion.ui

/** Settings → Map style. AUTO follows the app theme (CARTO Voyager light / Dark Matter dark). */
enum class MapStyle(val id: String) { AUTO("auto"), OSM("osm"), HOT("hot"), TOPO("topo") }

/** A raster tile source: base URLs (with trailing slash; the tile path is `{z}/{x}/{y}.png`) and its credit line. */
data class TileSpec(val name: String, val bases: List<String>, val maxZoom: Int, val attribution: String)

object MapTiles {
    fun parse(stored: String?): MapStyle = MapStyle.entries.firstOrNull { it.id == stored } ?: MapStyle.AUTO

    private fun carto(kind: String) =
        listOf("a", "b", "c", "d").map { "https://$it.basemaps.cartocdn.com/rastertiles/$kind/" }

    private const val OSM_CREDIT = "© OpenStreetMap contributors"

    /** The tile source for [style]; [dark] is the resolved app theme (only AUTO looks at it). */
    fun resolve(style: MapStyle, dark: Boolean): TileSpec = when (style) {
        MapStyle.AUTO ->
            if (dark) TileSpec("carto_dark", carto("dark_all"), 20, "$OSM_CREDIT, © CARTO")
            else TileSpec("carto_voyager", carto("voyager"), 20, "$OSM_CREDIT, © CARTO")
        MapStyle.OSM -> TileSpec("osm", listOf("https://tile.openstreetmap.org/"), 19, OSM_CREDIT)
        MapStyle.HOT -> TileSpec(
            "osm_hot", listOf("a", "b", "c").map { "https://$it.tile.openstreetmap.fr/hot/" }, 19,
            "$OSM_CREDIT, tiles: Humanitarian OSM Team",
        )
        MapStyle.TOPO -> TileSpec(
            "opentopomap", listOf("a", "b", "c").map { "https://$it.tile.opentopomap.org/" }, 17,
            "$OSM_CREDIT, SRTM | © OpenTopoMap (CC-BY-SA)",
        )
    }

    fun tileUrl(base: String, z: Int, x: Int, y: Int) = "$base$z/$x/$y.png"
}
