package io.github.jarvis.companion.ui

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.ColorMatrix
import android.graphics.ColorMatrixColorFilter
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.util.LruCache
import io.github.jarvis.companion.data.LatLon
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.util.concurrent.TimeUnit

/**
 * Static route previews for the chat list: the map tiles of the chosen style are fetched off the main thread, stitched
 * into one bitmap with the route on top, and cached. The list then only draws a bitmap; a live MapView per list item
 * froze scrolling (ANR in osmdroid's tile bookkeeping while drawing mid-scroll). Tiles are cached on disk in the app's
 * cache dir; the user agent names app and version (OSM tile policy); dark mode filters the bitmaps in-app.
 */
object MapSnapshot {
    /** Route and dot colours (ARGB). */
    data class Style(val line: Int, val start: Int, val end: Int)

    sealed interface Result {
        data class Ready(val bitmap: Bitmap) : Result
        /** No tile arrived (offline, blocked): the caller shows the plain sketch. */
        data object Unavailable : Result
    }

    private val http by lazy {
        OkHttpClient.Builder().connectTimeout(8, TimeUnit.SECONDS).readTimeout(10, TimeUnit.SECONDS).build()
    }
    private val fetches = Semaphore(4)
    private val cache = object : LruCache<String, Bitmap>(12 * 1024 * 1024) {
        override fun sizeOf(key: String, value: Bitmap) = value.byteCount
    }

    fun key(pts: List<LatLon>, spec: TileSpec, w: Int, h: Int, style: Style) = "v2|${spec.name}|${spec.look}|$w|$h|${style.hashCode()}|${pts.hashCode()}"

    fun cached(key: String): Bitmap? = cache.get(key)

    /**
     * The preview [w]×[h] px; [scale] px per tile pixel (≥1, so labels stay readable on dense screens).
     * Null when it can't be drawn (bad size or no valid coordinates).
     */
    suspend fun render(ctx: Context, pts: List<LatLon>, spec: TileSpec, w: Int, h: Int, scale: Float, style: Style): Result? {
        val key = key(pts, spec, w, h, style)
        cache.get(key)?.let { return Result.Ready(it) }
        val s = scale.coerceIn(1f, 4f)
        val logicalW = (w / s).toInt()
        val logicalH = (h / s).toInt()
        val plan = MapGeo.plan(pts, logicalW, logicalH, pad = 28, maxZoom = spec.maxZoom) ?: return null
        val good = MapGeo.points(pts)
        val tiles = withContext(Dispatchers.IO) {
            coroutineScope {
                plan.tiles.map { t -> async { t to fetches.withPermit { tile(ctx, spec, t) } } }.awaitAll()
            }
        }
        if (tiles.none { it.second != null }) return Result.Unavailable
        val bmp = withContext(Dispatchers.Default) {
            Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { out ->
                val c = Canvas(out)
                c.scale(s, s)
                val paint = Paint(Paint.FILTER_BITMAP_FLAG)
                MapTiles.colorMatrix(spec)?.let { paint.colorFilter = ColorMatrixColorFilter(ColorMatrix(it)) }
                for ((t, b) in tiles) {
                    b ?: continue
                    val l = t.left.toFloat()
                    val tp = t.top.toFloat()
                    c.drawBitmap(b, null, RectF(l, tp, l + MapGeo.TILE, tp + MapGeo.TILE), paint)
                    b.recycle()
                }
                drawRoute(c, plan, good, style)
            }
        }
        cache.put(key, bmp)
        return Result.Ready(bmp)
    }

    private fun drawRoute(c: Canvas, plan: MapGeo.Plan, pts: List<LatLon>, style: Style) {
        val line = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = style.line
            this.style = Paint.Style.STROKE
            strokeWidth = 4.5f
            strokeCap = Paint.Cap.ROUND
            strokeJoin = Paint.Join.ROUND
        }
        if (pts.size >= 2) {
            val path = Path()
            pts.forEachIndexed { i, p ->
                val x = plan.x(p).toFloat()
                val y = plan.y(p).toFloat()
                if (i == 0) path.moveTo(x, y) else path.lineTo(x, y)
            }
            c.drawPath(path, line)
        }
        val white = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = android.graphics.Color.WHITE }
        val dot = Paint(Paint.ANTI_ALIAS_FLAG)
        for ((p, col) in listOf(pts.first() to style.start, pts.last() to style.end)) {
            val x = plan.x(p).toFloat()
            val y = plan.y(p).toFloat()
            c.drawCircle(x, y, 7f, white)
            dot.color = col
            c.drawCircle(x, y, 5f, dot)
        }
    }

    /** One tile: from the disk cache, else from the network (then cached). Null on any failure. */
    private fun tile(ctx: Context, spec: TileSpec, t: MapGeo.Tile): Bitmap? {
        val file = File(ctx.cacheDir, "maptiles/${spec.name}/${t.z}/${t.x}/${t.y}.png")
        if (file.isFile && System.currentTimeMillis() - file.lastModified() < TILE_TTL_MS) {
            BitmapFactory.decodeFile(file.path)?.let { return it }
        }
        if (spec.bases.isEmpty()) return null
        val base = spec.bases[Math.floorMod(t.x + t.y, spec.bases.size)]
        return try {
            val req = Request.Builder().url(MapTiles.tileUrl(base, t.z, t.x, t.y)).header("User-Agent", MapTiles.userAgent(versionName(ctx))).build()
            http.newCall(req).execute().use { r ->
                if (!r.isSuccessful) return null
                val bytes = r.body.bytes()
                val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size) ?: return null
                runCatching {
                    file.parentFile?.mkdirs()
                    file.writeBytes(bytes)
                }
                bmp
            }
        } catch (_: Exception) {
            null
        }
    }

    private const val TILE_TTL_MS = MapTiles.CACHE_TTL_MS

    private fun versionName(ctx: Context): String? =
        runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName }.getOrNull()
}
