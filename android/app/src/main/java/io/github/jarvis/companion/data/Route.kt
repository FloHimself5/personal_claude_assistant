package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

/** One map point (WGS84). */
data class LatLon(val lat: Double, val lon: Double)

/** Payload of a `route` card (car route checked with `drive_time`). */
data class RouteData(
    val origin: String,
    val destination: String,
    val minutes: Int,
    val delayMin: Int,
    val km: Double,
    /** "HH:MM" or "". */
    val leaveBy: String,
    val start: LatLon,
    val end: LatLon,
    /** Simplified geometry, start to end; may be empty (then only start and end are drawn). */
    val points: List<LatLon>,
    val mapsUrl: String,
) {
    /** Geometry to draw: [points], or the straight start-end pair when the server sent none. */
    val line: List<LatLon> get() = if (points.size >= 2) points else listOf(start, end)

    /** "25 min", "1 h 05 min". */
    val durationText: String get() = if (minutes >= 60) "${minutes / 60} h %02d min".format(minutes % 60) else "$minutes min"
    val trafficText: String get() = if (delayMin > 0) "+$delayMin min traffic" else "no delay"
    /** True for a destination-only card (e.g. the parked car): no duration/distance summary. */
    val destinationOnly: Boolean get() = minutes == 0 && km == 0.0 && start == end
    val kmText: String get() = "%.1f km".format(java.util.Locale.ROOT, km)
}

private fun JSONObject.str(key: String) = if (isNull(key)) "" else optString(key, "")

private fun JSONArray?.latLon(): LatLon? =
    if (this == null || length() < 2) null else LatLon(optDouble(0, Double.NaN), optDouble(1, Double.NaN))
        .takeIf { it.lat.isFinite() && it.lon.isFinite() && it.lat in -90.0..90.0 && it.lon in -180.0..180.0 }

/** Parses a route card's `data`; null when start/end are missing (the card then shows as a plain card). */
fun parseRoute(d: JSONObject?): RouteData? {
    d ?: return null
    val end = d.optJSONArray("end").latLon() ?: return null
    val start = d.optJSONArray("start").latLon() ?: end
    val pts = d.optJSONArray("points")
    val points = if (pts == null) emptyList() else (0 until pts.length()).mapNotNull { pts.optJSONArray(it).latLon() }
    val url = d.str("maps_url").ifEmpty {
        "https://www.google.com/maps/dir/?api=1&origin=${start.lat},${start.lon}&destination=${end.lat},${end.lon}&travelmode=driving"
    }
    return RouteData(
        d.str("origin"), d.str("destination"), d.optInt("minutes"), d.optInt("delay_min"), d.optDouble("km", 0.0),
        d.str("leave_by"), start, end, points, url,
    )
}
