package io.github.jarvis.companion.ui

/** Settings → Map style. AUTO follows the app theme (standard OSM; darkened in the app in dark theme). */
enum class MapStyle(val id: String) { AUTO("auto"), OSM("osm"), DARK("dark"), HOT("hot"), TOPO("topo") }

/** A raster tile source: base URLs (with trailing slash; the tile path is `{z}/{x}/{y}.png`) and its credit line. */
data class TileSpec(val name: String, val bases: List<String>, val maxZoom: Int, val attribution: String, val darken: Boolean = false)

object MapTiles {
    fun parse(stored: String?): MapStyle = MapStyle.entries.firstOrNull { it.id == stored } ?: MapStyle.AUTO

    private const val OSM_CREDIT = "© OpenStreetMap contributors"

    private fun osm(darken: Boolean) = TileSpec("osm", listOf("https://tile.openstreetmap.org/"), 19, OSM_CREDIT, darken)

    /** The tile source for [style]; [dark] is the resolved app theme (only AUTO looks at it). */
    fun resolve(style: MapStyle, dark: Boolean): TileSpec = when (style) {
        MapStyle.AUTO -> osm(dark)
        MapStyle.OSM -> osm(false)
        MapStyle.DARK -> osm(true)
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

    /** OSM tile policy: a specific user agent (app + version), never a library default. */
    fun userAgent(versionName: String?) = "JarvisCompanion/" + (versionName?.takeIf { it.isNotBlank() } ?: "unknown")

    /** Tiles may be served from the disk cache this long (OSM asks clients to cache for at least a week). */
    const val CACHE_TTL_MS = 7L * 24 * 3600 * 1000

    /**
     * Row-major 4x5 colour matrix (Android ColorMatrix layout, offsets 0..255) that darkens an OSM tile:
     * invert, then rotate the hue by 180 degrees so water stays bluish and greens stay greenish.
     * Null when the tiles are used unchanged.
     */
    fun darkMatrix(spec: TileSpec): FloatArray? {
        if (!spec.darken) return null
        // hue rotation by 180 degrees (cos = -1, sin = 0)
        val h = floatArrayOf(
            -0.574f, 1.430f, 0.144f,
            0.426f, 0.430f, 0.144f,
            0.426f, 1.430f, -0.856f,
        )
        // invert(c) = 255 - c; H(255 - c) = 255 - H c because the rows of H sum to 1; scaled by 0.9 to soften the glare
        val k = 0.9f
        val m = FloatArray(20)
        for (r in 0 until 3) {
            for (c in 0 until 3) m[r * 5 + c] = -h[r * 3 + c] * k
            m[r * 5 + 4] = 255f * k
        }
        m[18] = 1f
        return m
    }
}
