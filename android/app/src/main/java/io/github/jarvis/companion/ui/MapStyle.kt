package io.github.jarvis.companion.ui

/** Settings → Map style. AUTO follows the app theme (standard OSM; darkened in the app in dark theme). */
enum class MapStyle(val id: String) { AUTO("auto"), OSM("osm"), CLASSIC("classic"), DARK("dark"), HOT("hot"), TOPO("topo") }

/** How OSM tiles are recoloured in the app: [SOFT] = CSS `saturate(.45) brightness(1.06) contrast(.92)`, [DARK] = `invert(1) hue-rotate(180deg) brightness(1.08) contrast(.9)`. */
enum class MapLook { NONE, SOFT, DARK }

/** A raster tile source: base URLs (with trailing slash; the tile path is `{z}/{x}/{y}.png`) and its credit line. */
data class TileSpec(val name: String, val bases: List<String>, val maxZoom: Int, val attribution: String, val look: MapLook = MapLook.NONE)

object MapTiles {
    fun parse(stored: String?): MapStyle = MapStyle.entries.firstOrNull { it.id == stored } ?: MapStyle.AUTO

    private const val OSM_CREDIT = "© OpenStreetMap contributors"

    private fun osm(look: MapLook) = TileSpec("osm", listOf("https://tile.openstreetmap.org/"), 19, OSM_CREDIT, look)

    /** The tile source for [style]; [dark] is the resolved app theme (only AUTO looks at it). */
    fun resolve(style: MapStyle, dark: Boolean): TileSpec = when (style) {
        MapStyle.AUTO -> osm(if (dark) MapLook.DARK else MapLook.SOFT)
        MapStyle.OSM -> osm(MapLook.SOFT)
        MapStyle.CLASSIC -> osm(MapLook.NONE)
        MapStyle.DARK -> osm(MapLook.DARK)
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

    /** Row-major 4x5 colour matrix (Android ColorMatrix layout, offsets 0..255) for the tile's look; null when unchanged. */
    fun colorMatrix(spec: TileSpec): FloatArray? = when (spec.look) {
        MapLook.NONE -> null
        MapLook.SOFT -> compose(saturate(0.45), brightness(1.06), contrast(0.92))
        MapLook.DARK -> compose(invert(1.0), hueRotate(180.0), brightness(1.08), contrast(0.9))
    }

    // W3C filter-effects matrices as 4x5 (row-major, offsets in 0..1), applied in CSS order by [compose].
    private fun rgb(a: DoubleArray, off: DoubleArray = DoubleArray(3)) = DoubleArray(20).also {
        for (r in 0 until 3) { for (c in 0 until 3) it[r * 5 + c] = a[r * 3 + c]; it[r * 5 + 4] = off[r] }
        it[18] = 1.0
    }

    internal fun saturate(s: Double) = rgb(doubleArrayOf(
        0.213 + 0.787 * s, 0.715 - 0.715 * s, 0.072 - 0.072 * s,
        0.213 - 0.213 * s, 0.715 + 0.285 * s, 0.072 - 0.072 * s,
        0.213 - 0.213 * s, 0.715 - 0.715 * s, 0.072 + 0.928 * s,
    ))

    internal fun hueRotate(deg: Double): DoubleArray {
        val c = Math.cos(Math.toRadians(deg)); val s = Math.sin(Math.toRadians(deg))
        return rgb(doubleArrayOf(
            0.213 + c * 0.787 - s * 0.213, 0.715 - c * 0.715 - s * 0.715, 0.072 - c * 0.072 + s * 0.928,
            0.213 - c * 0.213 + s * 0.143, 0.715 + c * 0.285 + s * 0.140, 0.072 - c * 0.072 - s * 0.283,
            0.213 - c * 0.213 - s * 0.787, 0.715 - c * 0.715 + s * 0.715, 0.072 + c * 0.928 + s * 0.072,
        ))
    }

    internal fun invert(a: Double) = rgb(
        doubleArrayOf(1 - 2 * a, 0.0, 0.0, 0.0, 1 - 2 * a, 0.0, 0.0, 0.0, 1 - 2 * a),
        doubleArrayOf(a, a, a),
    )

    internal fun brightness(b: Double) = rgb(doubleArrayOf(b, 0.0, 0.0, 0.0, b, 0.0, 0.0, 0.0, b))

    internal fun contrast(c: Double) = rgb(
        doubleArrayOf(c, 0.0, 0.0, 0.0, c, 0.0, 0.0, 0.0, c),
        doubleArrayOf(0.5 - 0.5 * c, 0.5 - 0.5 * c, 0.5 - 0.5 * c),
    )

    /** Applies [steps] left to right (like a CSS filter list); returns the Android layout with offsets scaled to 0..255. */
    internal fun compose(vararg steps: DoubleArray): FloatArray {
        var acc = DoubleArray(20).also { for (i in 0 until 4) it[i * 5 + i] = 1.0 }
        for (m in steps) acc = mul(m, acc)
        return FloatArray(20) { (if (it % 5 == 4) acc[it] * 255 else acc[it]).toFloat() }
    }

    /** `b` after `a`... i.e. result = [b] applied to the output of [a] (both 4x5, treated as 5x5 with a 0,0,0,0,1 row). */
    private fun mul(b: DoubleArray, a: DoubleArray) = DoubleArray(20).also { o ->
        for (r in 0 until 4) for (c in 0 until 5) {
            var v = 0.0
            for (k in 0 until 4) v += b[r * 5 + k] * a[k * 5 + c]
            if (c == 4) v += b[r * 5 + 4]
            o[r * 5 + c] = v
        }
    }
}
