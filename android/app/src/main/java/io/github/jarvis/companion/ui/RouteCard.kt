package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.graphics.Color as AColor
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.jarvis.companion.data.Card
import io.github.jarvis.companion.data.LatLon
import io.github.jarvis.companion.data.RouteData
import org.osmdroid.config.Configuration
import org.osmdroid.tileprovider.MapTileProviderBasic
import android.graphics.ColorMatrix
import android.graphics.ColorMatrixColorFilter
import org.osmdroid.tileprovider.tilesource.XYTileSource
import org.osmdroid.util.GeoPoint
import org.osmdroid.views.MapView
import org.osmdroid.views.overlay.Marker
import org.osmdroid.views.overlay.Polyline
import java.io.File
import kotlin.math.cos

/** Route card: 16:9 map preview (tap = fullscreen), summary row and a Navigate button (Google Maps). */
@Composable
fun RouteCardView(card: Card, route: RouteData) {
    val ctx = LocalContext.current
    var full by remember { mutableStateOf(false) }
    GlassCard(Modifier.fillMaxWidth(), border = Jarvis.Border) {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(card.title, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
            Box(
                Modifier
                    .fillMaxWidth()
                    .aspectRatio(16f / 9f)
                    .clip(RoundedCornerShape(12.dp))
                    .semantics { contentDescription = "Route map, tap to enlarge" },
            ) {
                RouteSnapshot(route, Modifier.fillMaxSize())
                Box(Modifier.fillMaxSize().clickable { full = true })
            }
            if (!route.destinationOnly) Row(horizontalArrangement = Arrangement.spacedBy(14.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(route.durationText, style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
                Text(route.trafficText, style = MaterialTheme.typography.bodyMedium, color = if (route.delayMin > 0) Jarvis.Warn else Jarvis.Ok)
                Text(route.kmText, style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted)
            }
            if (route.leaveBy.isNotEmpty()) MonoLabel(stringResource(R.string.ui_leave_by, route.leaveBy))
            Pill(stringResource(R.string.ui_navigate), strong = true) { openNavigation(ctx, route) }
        }
    }
    if (full) RouteDialog(route) { full = false }
}

@Composable
private fun RouteDialog(route: RouteData, onClose: () -> Unit) {
    val ctx = LocalContext.current
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(Modifier.fillMaxSize().background(Jarvis.BgBottom)) {
            RouteMap(route, Modifier.fillMaxSize())
            IconButton(onClick = onClose, Modifier.statusBarsPadding().align(Alignment.TopEnd).padding(8.dp)) {
                Icon(Icons.Default.Close, stringResource(R.string.ui_close_map), tint = Jarvis.Text)
            }
            Row(
                Modifier
                    .align(Alignment.BottomCenter)
                    .fillMaxWidth()
                    .background(Jarvis.Panel)
                    .padding(14.dp),
                horizontalArrangement = Arrangement.spacedBy(14.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(Modifier.weight(1f)) {
                    Text("${route.durationText} · ${route.kmText}", color = Jarvis.Text, style = MaterialTheme.typography.titleSmall)
                    Text(route.trafficText, color = if (route.delayMin > 0) Jarvis.Warn else Jarvis.Ok, style = MaterialTheme.typography.bodyMedium)
                }
                Pill(stringResource(R.string.ui_navigate), strong = true) { openNavigation(ctx, route) }
            }
        }
    }
}

/**
 * Plain sketch (no tiles): the route on a Canvas over a styled grid. Shown while the [RouteSnapshot] loads or when
 * no tile arrives. The interactive OpenStreetMap only opens in the fullscreen dialog.
 */
@Composable
private fun RoutePreview(route: RouteData, modifier: Modifier) {
    val accent = Jarvis.Accent
    val ok = Jarvis.Ok
    val err = Jarvis.Error
    val grid = Jarvis.BorderSoft
    val pts = remember(route) { MapGeo.points(route.line) }
    Canvas(modifier.background(Jarvis.Panel)) {
        if (pts.isEmpty() || size.width <= 0f || size.height <= 0f) return@Canvas
        val step = 28.dp.toPx()
        var x = step / 2
        while (x < size.width) {
            drawLine(grid, Offset(x, 0f), Offset(x, size.height), 1f)
            x += step
        }
        var y = step / 2
        while (y < size.height) {
            drawLine(grid, Offset(0f, y), Offset(size.width, y), 1f)
            y += step
        }
        val pad = 28.dp.toPx()
        val minLat = pts.minOf { it.lat }
        val maxLat = pts.maxOf { it.lat }
        val minLon = pts.minOf { it.lon }
        val maxLon = pts.maxOf { it.lon }
        val midLat = (minLat + maxLat) / 2
        val kx = cos(Math.toRadians(midLat)).toFloat() // metres per degree of longitude shrink with latitude
        val spanX = ((maxLon - minLon).toFloat() * kx).coerceAtLeast(1e-6f)
        val spanY = (maxLat - minLat).toFloat().coerceAtLeast(1e-6f)
        val scale = minOf((size.width - 2 * pad) / spanX, (size.height - 2 * pad) / spanY)
        val ox = (size.width - spanX * scale) / 2
        val oy = (size.height - spanY * scale) / 2
        fun at(p: LatLon) = Offset(ox + (p.lon - minLon).toFloat() * kx * scale, oy + (maxLat - p.lat).toFloat() * scale)
        val path = Path()
        pts.forEachIndexed { i, p -> at(p).let { if (i == 0) path.moveTo(it.x, it.y) else path.lineTo(it.x, it.y) } }
        drawPath(path, accent, style = Stroke(width = 4.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round))
        for ((p, c) in listOf(pts.first() to ok, pts.last() to err)) {
            drawCircle(Color.White, 8.dp.toPx(), at(p))
            drawCircle(c, 6.dp.toPx(), at(p))
        }
    }
}

/**
 * Chat-list map: a static bitmap of the chosen map style (see [MapSnapshot]), rendered off the main thread once the box
 * has a real size. Until it is ready, or when no tile arrives, the plain [RoutePreview] sketch is shown. No live
 * MapView in the list: drawing one mid-scroll froze the app.
 */
@Composable
private fun RouteSnapshot(route: RouteData, modifier: Modifier) {
    val ctx = LocalContext.current
    val density = LocalDensity.current.density
    val spec = MapTiles.resolve(Appearance.mapStyle, Appearance.dark)
    val style = MapSnapshot.Style(Jarvis.Accent.toArgb(), Jarvis.Ok.toArgb(), Jarvis.Error.toArgb())
    val pts = remember(route) { MapGeo.points(route.line) }
    var size by remember { mutableStateOf(IntSize.Zero) }
    val key = MapSnapshot.key(pts, spec, size.width, size.height, style)
    var result by remember(key) { mutableStateOf<MapSnapshot.Result?>(MapSnapshot.cached(key)?.let { MapSnapshot.Result.Ready(it) }) }
    LaunchedEffect(key) {
        if (result == null && size.width > 0 && size.height > 0 && pts.isNotEmpty()) {
            result = MapSnapshot.render(ctx, pts, spec, size.width, size.height, density / 1.5f, style) ?: MapSnapshot.Result.Unavailable
        }
    }
    Box(modifier.onSizeChanged { size = it }) {
        when (val r = result) {
            is MapSnapshot.Result.Ready -> {
                Image(r.bitmap.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.FillBounds)
                Text(
                    spec.attribution,
                    Modifier.align(Alignment.BottomEnd).background(Jarvis.Panel.copy(alpha = 0.7f)).padding(horizontal = 4.dp),
                    style = MaterialTheme.typography.labelSmall,
                    color = Jarvis.TextMuted,
                    maxLines = 1,
                )
            }
            else -> {
                if (pts.isNotEmpty()) RoutePreview(route, Modifier.fillMaxSize()) else Box(Modifier.fillMaxSize().background(Jarvis.Panel))
                if (r == MapSnapshot.Result.Unavailable) Text(
                    stringResource(R.string.ui_map_unavailable),
                    Modifier.align(Alignment.Center).background(Jarvis.Panel.copy(alpha = 0.8f), RoundedCornerShape(8.dp)).padding(horizontal = 10.dp, vertical = 4.dp),
                    style = MaterialTheme.typography.labelMedium,
                    color = Jarvis.TextMuted,
                )
            }
        }
    }
}

/**
 * Interactive OpenStreetMap (fullscreen dialog only, never inside the chat list) in the style from Settings → Map style:
 * created once per route and style, paused/resumed with the lifecycle, detached on release. Guarded against degenerate
 * projections: only valid coordinates, no map repetition, scroll limited to the world, zoom clamped, and the camera is
 * set only once the view has a real size.
 */
@Composable
private fun RouteMap(route: RouteData, modifier: Modifier) {
    val ctx = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val spec = MapTiles.resolve(Appearance.mapStyle, Appearance.dark)
    val pts = remember(route) { MapGeo.points(route.line) }
    if (pts.isEmpty()) {
        Box(modifier.background(Jarvis.Panel))
        return
    }
    val map = remember(route, spec) {
        configureOsmdroid(ctx)
        val source = XYTileSource(spec.name, 0, spec.maxZoom, 256, ".png", spec.bases.toTypedArray(), spec.attribution)
        MapView(ctx, MapTileProviderBasic(ctx, source)).apply {
            MapTiles.colorMatrix(spec)?.let { overlayManager.tilesOverlay.setColorFilter(ColorMatrixColorFilter(ColorMatrix(it))) }
            setMultiTouchControls(true)
            setBuiltInZoomControls(false)
            isHorizontalMapRepetitionEnabled = false
            isVerticalMapRepetitionEnabled = false
            setScrollableAreaLimitLatitude(MapGeo.MAX_LAT, -MapGeo.MAX_LAT, 0)
            setScrollableAreaLimitLongitude(-180.0, 180.0, 0)
            minZoomLevel = MapGeo.MIN_ZOOM.toDouble()
            maxZoomLevel = maxOf(MapGeo.MIN_ZOOM, spec.maxZoom).toDouble()
            drawRoute(route, pts)
            // the camera needs the view's size; a zero-size layout retries on the next one
            addOnLayoutChangeListener(object : android.view.View.OnLayoutChangeListener {
                override fun onLayoutChange(v: android.view.View, l: Int, t: Int, r: Int, b: Int, ol: Int, ot: Int, or: Int, ob: Int) {
                    if (r - l <= 0 || b - t <= 0) return
                    removeOnLayoutChangeListener(this)
                    zoomToRoute(pts, spec.maxZoom)
                }
            })
        }
    }
    DisposableEffect(map, owner) {
        val obs = LifecycleEventObserver { _, e ->
            when (e) {
                Lifecycle.Event.ON_RESUME -> map.onResume()
                Lifecycle.Event.ON_PAUSE -> map.onPause()
                else -> {}
            }
        }
        owner.lifecycle.addObserver(obs)
        map.onResume()
        onDispose {
            owner.lifecycle.removeObserver(obs)
            map.onPause()
            map.onDetach()
        }
    }
    Box(modifier) {
        AndroidView(factory = { map }, modifier = Modifier.fillMaxSize().blocksPagerSwipe())
        Text(
            spec.attribution,
            Modifier.align(Alignment.BottomEnd).background(Jarvis.Panel.copy(alpha = 0.7f)).padding(horizontal = 4.dp),
            style = MaterialTheme.typography.labelSmall,
            color = Jarvis.TextMuted,
            maxLines = 1,
        )
    }
}

private fun MapView.drawRoute(route: RouteData, pts: List<LatLon>) {
    val line = pts.map { GeoPoint(it.lat.coerceIn(-MapGeo.MAX_LAT, MapGeo.MAX_LAT), it.lon) }
    if (line.size >= 2) overlays.add(
        Polyline(this).apply {
            setPoints(line)
            outlinePaint.color = Jarvis.Accent.toArgb()
            outlinePaint.strokeWidth = 9f
            outlinePaint.strokeCap = android.graphics.Paint.Cap.ROUND
        },
    )
    overlays.add(dot(this, pts.first(), Jarvis.Ok.toArgb(), route.origin))
    overlays.add(dot(this, pts.last(), Jarvis.Error.toArgb(), route.destination))
}

private fun dot(map: MapView, at: LatLon, color: Int, label: String) = Marker(map).apply {
    position = GeoPoint(at.lat.coerceIn(-MapGeo.MAX_LAT, MapGeo.MAX_LAT), at.lon)
    icon = GradientDrawable().apply {
        shape = GradientDrawable.OVAL
        setColor(color)
        setStroke(4, AColor.WHITE)
        setSize(36, 36)
    }
    setAnchor(Marker.ANCHOR_CENTER, Marker.ANCHOR_CENTER)
    title = label
    setOnMarkerClickListener { _, _ -> true } // no info bubble
}

/** Camera on the route with the same fit as the chat preview ([MapGeo.fitZoom]); only called with a real view size. */
private fun MapView.zoomToRoute(pts: List<LatLon>, maxZoom: Int) {
    val z = MapGeo.fitZoom(pts, width, height, pad = 48, maxZoom = maxZoom) ?: return
    val lat = (pts.minOf { it.lat } + pts.maxOf { it.lat }) / 2
    val lon = (pts.minOf { it.lon } + pts.maxOf { it.lon }) / 2
    controller.setZoom(MapGeo.clampZoom(z.toDouble(), maxZoom))
    controller.setCenter(GeoPoint(lat.coerceIn(-MapGeo.MAX_LAT, MapGeo.MAX_LAT), lon))
}

/** Tiles are cached in the app's cache dir (no storage permission); the user agent names app and version (OSM tile policy). */
private fun configureOsmdroid(ctx: Context) {
    val c = Configuration.getInstance()
    c.userAgentValue = MapTiles.userAgent(
        runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName }.getOrNull(),
    )
    c.expirationOverrideDuration = MapTiles.CACHE_TTL_MS
    val base = File(ctx.cacheDir, "osmdroid")
    c.osmdroidBasePath = base
    c.osmdroidTileCache = File(base, "tiles")
}

/** D02: turn-by-turn in Google Maps (`google.navigation:`), the maps link when no navigation app answers. */
private fun openNavigation(ctx: Context, route: RouteData) {
    val nav = Intent(Intent.ACTION_VIEW, Uri.parse("google.navigation:q=${route.end.lat},${route.end.lon}&mode=d")).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    try {
        ctx.startActivity(nav)
    } catch (_: ActivityNotFoundException) {
        openMaps(ctx, route.mapsUrl)
    }
}

private fun openMaps(ctx: Context, url: String) {
    try {
        ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    } catch (_: ActivityNotFoundException) {
    }
}
