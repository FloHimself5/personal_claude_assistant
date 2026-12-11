package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.LatLon
import kotlin.math.PI
import kotlin.math.floor
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/**
 * Web-Mercator maths for map previews, free of Android and osmdroid, so it is unit-tested. Every input is checked
 * (finite, inside lat/lon bounds, positive size) and every loop is bounded: a degenerate projection hung the chat once
 * (osmdroid's tile bookkeeping looped on huge values while a MapView in the chat list was drawn mid-scroll).
 */
object MapGeo {
    /** Web Mercator's latitude limit. */
    const val MAX_LAT = 85.05112878
    const val TILE = 256
    const val MIN_ZOOM = 3
    /** Zoom for a single point (or a route shorter than a few metres). */
    const val POINT_ZOOM = 15
    /** Largest preview edge in tile pixels; bigger requests are refused rather than fetching hundreds of tiles. */
    const val MAX_EDGE = 2048

    fun valid(p: LatLon): Boolean =
        p.lat.isFinite() && p.lon.isFinite() && p.lat in -90.0..90.0 && p.lon in -180.0..180.0

    /** The route's drawable points: invalid ones dropped; empty when nothing valid is left. */
    fun points(line: List<LatLon>): List<LatLon> = line.filter(::valid)

    fun clampZoom(z: Double, maxZoom: Int): Double =
        if (!z.isFinite()) MIN_ZOOM.toDouble() else z.coerceIn(MIN_ZOOM.toDouble(), max(MIN_ZOOM, maxZoom).toDouble())

    private fun worldSize(z: Int): Double = TILE.toDouble() * (1L shl z)

    /** World pixel x of [lon] at zoom [z] (0 at the antimeridian, west). */
    fun worldX(lon: Double, z: Int): Double = (lon.coerceIn(-180.0, 180.0) + 180.0) / 360.0 * worldSize(z)

    /** World pixel y of [lat] at zoom [z] (0 at the top). */
    fun worldY(lat: Double, z: Int): Double {
        val s = sin(Math.toRadians(lat.coerceIn(-MAX_LAT, MAX_LAT)))
        return (0.5 - ln((1 + s) / (1 - s)) / (4 * PI)) * worldSize(z)
    }

    /** A tile to fetch ([x],[y] at [z]) and where its top-left corner lands in the preview (tile pixels). */
    data class Tile(val z: Int, val x: Int, val y: Int, val left: Double, val top: Double)

    /** What a static preview shows: zoom, the world pixel of the preview's top-left corner, and the tiles. */
    data class Plan(val zoom: Int, val originX: Double, val originY: Double, val width: Int, val height: Int, val tiles: List<Tile>) {
        fun x(p: LatLon): Double = MapGeo.worldX(p.lon, zoom) - originX
        fun y(p: LatLon): Double = MapGeo.worldY(p.lat, zoom) - originY
    }

    /**
     * The largest zoom in [MIN_ZOOM]..[maxZoom] at which [pts] fit into [width]×[height] tile pixels with [pad] on
     * every side; [POINT_ZOOM] (capped) for a single point. Null for no points or a non-positive size.
     */
    fun fitZoom(pts: List<LatLon>, width: Int, height: Int, pad: Int, maxZoom: Int): Int? {
        val good = points(pts)
        if (good.isEmpty() || width <= 0 || height <= 0) return null
        val top = max(MIN_ZOOM, min(maxZoom, 20))
        val innerW = max(1, width - 2 * pad).toDouble()
        val innerH = max(1, height - 2 * pad).toDouble()
        val spanW0 = worldX(good.maxOf { it.lon }, 0) - worldX(good.minOf { it.lon }, 0)
        val spanH0 = worldY(good.minOf { it.lat }, 0) - worldY(good.maxOf { it.lat }, 0)
        if (spanW0 * (1L shl POINT_ZOOM) < 4 && spanH0 * (1L shl POINT_ZOOM) < 4) return min(POINT_ZOOM, top)
        var z = top
        while (z > MIN_ZOOM && (spanW0 * (1L shl z) > innerW || spanH0 * (1L shl z) > innerH)) z--
        return z
    }

    /** The static preview for [pts] in a [width]×[height] (tile pixels) box; null when it can't be drawn safely. */
    fun plan(pts: List<LatLon>, width: Int, height: Int, pad: Int, maxZoom: Int): Plan? {
        if (width <= 0 || height <= 0 || width > MAX_EDGE || height > MAX_EDGE) return null
        val good = points(pts)
        val z = fitZoom(good, width, height, pad, maxZoom) ?: return null
        val cx = (worldX(good.minOf { it.lon }, z) + worldX(good.maxOf { it.lon }, z)) / 2
        val cy = (worldY(good.maxOf { it.lat }, z) + worldY(good.minOf { it.lat }, z)) / 2
        val world = worldSize(z)
        // keep the box inside the world vertically (no tiles above the pole), centre horizontally as fitted
        val ox = cx - width / 2.0
        val oy = if (height >= world) (world - height) / 2 else (cy - height / 2.0).coerceIn(0.0, world - height)
        val n = 1 shl z
        val x0 = floor(ox / TILE).toInt()
        val x1 = floor((ox + width - 1) / TILE).toInt()
        val y0 = max(0, floor(oy / TILE).toInt())
        val y1 = min(n - 1, floor((oy + height - 1) / TILE).toInt())
        val tiles = buildList {
            for (ty in y0..y1) for (tx in x0..x1) {
                add(Tile(z, Math.floorMod(tx, n), ty, tx * TILE.toDouble() - ox, ty * TILE.toDouble() - oy))
            }
        }
        return Plan(z, ox, oy, width, height, tiles)
    }
}
