package io.github.jarvis.companion.location

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/** Tracking modes, OwnTracks-style. */
enum class TrackMode(val label: String, val intervalMs: Long, val distanceM: Float, val highAccuracy: Boolean) {
    /** Only arrivals/departures at saved places (proximity alerts, no foreground service, no notification). */
    ZONES("Nur Orte", 0L, 0f, false),
    SIGNIFICANT("Significant", 15 * 60_000L, 500f, false),
    MOVE("Move", 60_000L, 50f, true),
    OFF("Off", 0L, 0f, false),
}

data class LocationSnapshot(
    val mode: TrackMode = TrackMode.ZONES,
    val paused: Boolean = false,
    val startOnBoot: Boolean = true,
    val running: Boolean = false,
    val lastFixMs: Long? = null,
    val lastAcc: Float? = null,
    val lastLat: Double? = null,
    val lastLon: Double? = null,
    val queued: Int = 0,
    val lastUploadMs: Long? = null,
    val lastError: String? = null,
    val inside: Set<String> = emptySet(),
    val zones: List<Zone> = emptyList(),
)

object TrackModes {
    /** [stored] is the saved mode name. Zones-only is the default; an install that already shared positions
     *  keeps full tracking (leave-by and parking use coordinates), now with a silent notification. */
    fun initial(stored: String?, usedBefore: Boolean): TrackMode =
        runCatching { TrackMode.valueOf(stored ?: "") }.getOrNull() ?: if (usedBefore) TrackMode.SIGNIFICANT else TrackMode.ZONES

    val FULL = setOf(TrackMode.SIGNIFICANT, TrackMode.MOVE)
}

/** Persistent location settings/state (SharedPreferences) plus a process-wide flow for the UI. */
class LocationSettings private constructor(context: Context) {
    private val prefs = context.getSharedPreferences("location", Context.MODE_PRIVATE)
    val queue = PointQueue(File(context.filesDir, "location_queue.txt"))

    private val _state = MutableStateFlow(load())
    val state: StateFlow<LocationSnapshot> = _state

    var zonesFetchedMs: Long
        get() = prefs.getLong("zones_at", 0)
        set(v) = prefs.edit().putLong("zones_at", v).apply()

    private fun load() = LocationSnapshot(
        mode = TrackModes.initial(prefs.getString("mode", null), prefs.getLong("fix_ms", 0) > 0 || prefs.getLong("upload_ms", 0) > 0),
        paused = prefs.getBoolean("paused", false),
        startOnBoot = prefs.getBoolean("boot", true),
        lastFixMs = prefs.getLong("fix_ms", 0).takeIf { it > 0 },
        lastAcc = prefs.getFloat("fix_acc", -1f).takeIf { it >= 0 },
        lastLat = prefs.getString("fix_lat", null)?.toDoubleOrNull(),
        lastLon = prefs.getString("fix_lon", null)?.toDoubleOrNull(),
        queued = queue.size,
        lastUploadMs = prefs.getLong("upload_ms", 0).takeIf { it > 0 },
        inside = prefs.getStringSet("inside", emptySet())!!.toSet(),
        zones = decodeZones(prefs.getString("zones", null)),
    )

    fun setMode(mode: TrackMode) {
        prefs.edit().putString("mode", mode.name).apply()
        _state.update { it.copy(mode = mode) }
    }

    fun setPaused(paused: Boolean) {
        prefs.edit().putBoolean("paused", paused).apply()
        _state.update { it.copy(paused = paused) }
    }

    fun setStartOnBoot(on: Boolean) {
        prefs.edit().putBoolean("boot", on).apply()
        _state.update { it.copy(startOnBoot = on) }
    }

    fun setRunning(on: Boolean) = _state.update { it.copy(running = on) }

    fun recordFix(ms: Long, lat: Double, lon: Double, acc: Float?, inside: Set<String>) {
        prefs.edit()
            .putLong("fix_ms", ms).putFloat("fix_acc", acc ?: -1f)
            .putString("fix_lat", lat.toString()).putString("fix_lon", lon.toString())
            .putStringSet("inside", inside)
            .apply()
        _state.update { it.copy(lastFixMs = ms, lastAcc = acc, lastLat = lat, lastLon = lon, inside = inside) }
    }

    fun setZones(zones: List<Zone>) {
        prefs.edit().putString("zones", encodeZones(zones)).apply()
        zonesFetchedMs = System.currentTimeMillis()
        _state.update { it.copy(zones = zones) }
    }

    fun uploaded(error: String?) {
        if (error == null) prefs.edit().putLong("upload_ms", System.currentTimeMillis()).apply()
        _state.update {
            it.copy(
                lastUploadMs = if (error == null) System.currentTimeMillis() else it.lastUploadMs,
                lastError = error,
                queued = queue.size,
            )
        }
    }

    fun queueChanged() = _state.update { it.copy(queued = queue.size) }

    /** Forget everything (unpair). */
    fun reset() {
        queue.clear()
        prefs.edit().clear().apply()
        _state.value = load()
    }

    companion object {
        @Volatile private var instance: LocationSettings? = null

        fun get(context: Context): LocationSettings =
            instance ?: synchronized(this) {
                instance ?: LocationSettings(context.applicationContext).also { instance = it }
            }

        private fun encodeZones(zones: List<Zone>): String = JSONArray().apply {
            zones.forEach {
                put(JSONObject().put("name", it.name).put("lat", it.lat).put("lon", it.lon).put("radius_m", it.radiusM))
            }
        }.toString()

        fun decodeZones(raw: String?): List<Zone> {
            if (raw.isNullOrBlank()) return emptyList()
            return runCatching {
                val arr = JSONArray(raw)
                (0 until arr.length()).map { i ->
                    val o = arr.getJSONObject(i)
                    Zone(o.getString("name"), o.getDouble("lat"), o.getDouble("lon"), o.optDouble("radius_m", 100.0))
                }
            }.getOrDefault(emptyList())
        }
    }
}
