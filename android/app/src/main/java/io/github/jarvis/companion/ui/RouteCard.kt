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
import org.osmdroid.tileprovider.MapTileRequestState
import org.osmdroid.tileprovider.tilesource.OnlineTileSourceBase
import org.osmdroid.tileprovider.tilesource.XYTileSource
import org.osmdroid.util.BoundingBox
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
            var unavailable by remember(route) { mutableStateOf(false) }
            Box(
                Modifier
                    .fillMaxWidth()
                    .aspectRatio(16f / 9f)
                    .clip(RoundedCornerShape(12.dp))
                    .semantics { contentDescription = "Route map, tap to enlarge" },
            ) {
                if (unavailable) {
                    RoutePreview(route, Modifier.fillMaxSize())
                    Text(
                        stringResource(R.string.ui_map_unavailable),
                        Modifier.align(Alignment.Center).background(Jarvis.Panel.copy(alpha = 0.8f), RoundedCornerShape(8.dp)).padding(horizontal = 10.dp, vertical = 4.dp),
                        style = MaterialTheme.typography.labelMedium,
                        color = Jarvis.TextMuted,
                    )
                } else {
                    RouteMap(route, Modifier.fillMaxSize(), interactive = false) { unavailable = it }
                }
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
 * Chat-list preview: no MapView (a live map per list item hung scrolling); the route is drawn on a Canvas over a
 * plain styled background. The interactive OpenStreetMap only opens in the fullscreen dialog.
 */
@Composable
private fun RoutePreview(route: RouteData, modifier: Modifier) {
    val accent = Jarvis.Accent
    val ok = Jarvis.Ok
    val err = Jarvis.Error
    val grid = Jarvis.BorderSoft
    val pts = remember(route) { route.line }
    Canvas(modifier.background(Jarvis.Panel)) {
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
        for ((p, c) in listOf(route.start to ok, route.end to err)) {
            drawCircle(Color.White, 8.dp.toPx(), at(p))
            drawCircle(c, 6.dp.toPx(), at(p))
        }
    }
}

/** Tile provider that reports whether tiles arrive (osmdroid fails silently otherwise). */
private class WatchedProvider(ctx: Context, src: OnlineTileSourceBase, val onTile: () -> Unit, val onFail: () -> Unit) :
    MapTileProviderBasic(ctx, src) {
    override fun mapTileRequestCompleted(state: MapTileRequestState, drawable: android.graphics.drawable.Drawable?) {
        super.mapTileRequestCompleted(state, drawable)
        if (drawable != null) onTile()
    }

    override fun mapTileRequestFailed(state: MapTileRequestState) {
        super.mapTileRequestFailed(state)
        onFail()
    }
}

/** Seconds without any tile (after a failure) before the preview says "Map unavailable". */
private const val TILE_WAIT_MS = 8_000L

/**
 * OpenStreetMap-based view in the style from Settings → Map style: created once per route and style, paused/resumed with the
 * lifecycle, detached on release. [interactive] false = a still preview (the caller puts a tap target on top);
 * [onUnavailable] reports that no tile arrived.
 */
@Composable
private fun RouteMap(route: RouteData, modifier: Modifier, interactive: Boolean = true, onUnavailable: (Boolean) -> Unit = {}) {
    val ctx = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val spec = MapTiles.resolve(Appearance.mapStyle, Appearance.dark)
    val map = remember(route, spec) {
        configureOsmdroid(ctx)
        val source = XYTileSource(spec.name, 0, spec.maxZoom, 256, ".png", spec.bases.toTypedArray(), spec.attribution)
        var gotTile = false
        var failed = false
        val provider = WatchedProvider(ctx, source, { gotTile = true; onUnavailable(false) }, { failed = true })
        MapView(ctx, provider).apply {
            setMultiTouchControls(interactive)
            setBuiltInZoomControls(false)
            isHorizontalMapRepetitionEnabled = false
            isVerticalMapRepetitionEnabled = false
            minZoomLevel = 3.0
            drawRoute(route)
            // zoom needs the view's size
            addOnFirstLayoutListener { _, _, _, _, _ -> zoomToRoute(route) }
            postDelayed({ if (!gotTile && failed) onUnavailable(true) }, TILE_WAIT_MS)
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
        AndroidView(factory = { map }, modifier = Modifier.fillMaxSize())
        Text(
            spec.attribution,
            Modifier.align(Alignment.BottomEnd).background(Jarvis.Panel.copy(alpha = 0.7f)).padding(horizontal = 4.dp),
            style = MaterialTheme.typography.labelSmall,
            color = Jarvis.TextMuted,
            maxLines = 1,
        )
    }
}

private fun MapView.drawRoute(route: RouteData) {
    val line = route.line.map { GeoPoint(it.lat, it.lon) }
    overlays.add(
        Polyline(this).apply {
            setPoints(line)
            outlinePaint.color = Jarvis.Accent.toArgb()
            outlinePaint.strokeWidth = 9f
            outlinePaint.strokeCap = android.graphics.Paint.Cap.ROUND
        },
    )
    overlays.add(dot(this, route.start, Jarvis.Ok.toArgb(), route.origin))
    overlays.add(dot(this, route.end, Jarvis.Error.toArgb(), route.destination))
}

private fun dot(map: MapView, at: LatLon, color: Int, label: String) = Marker(map).apply {
    position = GeoPoint(at.lat, at.lon)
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

private fun MapView.zoomToRoute(route: RouteData) {
    val pts = route.line.map { GeoPoint(it.lat, it.lon) }
    val box = BoundingBox.fromGeoPoints(pts)
    if (box.latitudeSpan < 1e-4 && box.longitudeSpan < 1e-4) {
        controller.setZoom(15.0)
        controller.setCenter(box.centerWithDateLine)
    } else {
        zoomToBoundingBox(box, false, 48)
    }
}

/** Tiles are cached in the app's cache dir (no storage permission); the user agent is the app id (OSM tile policy). */
private fun configureOsmdroid(ctx: Context) {
    val c = Configuration.getInstance()
    c.userAgentValue = ctx.packageName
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
