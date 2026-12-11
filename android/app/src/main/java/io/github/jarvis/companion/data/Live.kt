package io.github.jarvis.companion.data

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONObject
import java.net.URLEncoder
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlin.math.abs
import kotlin.math.ceil

/** One live leave-by (`notice.live`): updated in place by the server until departure. Times are epoch ms. */
data class LiveLeave(
    val id: String,
    val active: Boolean,
    val title: String,
    val departAt: Long,
    val startsAt: Long,
    val rideAt: Long?,
    val line: String,
    val from: String,
    val delayMin: Int?,
    val arriveAt: Long?,
    val destName: String,
    val destLat: Double?,
    val destLon: Double?,
    val raw: String = "",
)

/** Pure rules of the live leave-by (unit-tested): parsing, texts, progress, the sound rule, skipping. */
object LiveRules {
    /** A leave time that moves by more than this many minutes plays a sound again. */
    const val SOUND_MIN = 3
    const val LEAD_MIN = 30
    private val HM = DateTimeFormatter.ofPattern("H:mm")

    private fun ms(iso: String?): Long? =
        if (iso.isNullOrBlank()) null else runCatching { OffsetDateTime.parse(iso).toInstant().toEpochMilli() }.getOrNull()

    fun parse(o: JSONObject?): LiveLeave? {
        o ?: return null
        val id = o.optString("id").ifEmpty { return null }
        val depart = ms(o.optString("depart_at")) ?: return null
        val dest = o.optJSONObject("dest")
        return LiveLeave(
            id = id,
            active = o.optString("state", "active") != "done",
            title = o.optString("title"),
            departAt = depart,
            startsAt = ms(o.optString("starts_at")) ?: (depart - LEAD_MIN * 60_000L),
            rideAt = ms(o.optString("ride_at")),
            line = o.optString("line"),
            from = o.optString("from"),
            delayMin = if (o.isNull("delay_min") || !o.has("delay_min")) null else o.optInt("delay_min"),
            arriveAt = ms(o.optString("arrive_at")),
            destName = dest?.optString("name").orEmpty(),
            destLat = dest?.takeIf { it.has("lat") && !it.isNull("lat") }?.optDouble("lat"),
            destLon = dest?.takeIf { it.has("lon") && !it.isNull("lon") }?.optDouble("lon"),
            raw = o.toString(),
        )
    }

    fun clock(ms: Long, zone: ZoneId = ZoneId.systemDefault()): String =
        HM.format(Instant.ofEpochMilli(ms).atZone(zone))

    /** Whether the notification / Today row should show: active, not yet departed, not skipped. */
    fun visible(l: LiveLeave?, nowMs: Long, skipped: Set<String>): Boolean =
        l != null && l.active && nowMs < l.departAt && l.id !in skipped

    /** "Leave 8:12 · S6 8:21 from X" (labels come from string resources). */
    fun headline(l: LiveLeave, leave: String, from: String, zone: ZoneId = ZoneId.systemDefault()): String {
        val ride = if (l.line.isBlank()) "" else {
            val at = l.rideAt?.let { " " + clock(it, zone) }.orEmpty()
            " · ${l.line}$at" + if (l.from.isBlank()) "" else " $from ${l.from}"
        }
        return "$leave ${clock(l.departAt, zone)}$ride"
    }

    /** `null` = unknown, 0 or less = on time, else the delay in minutes. */
    fun onTime(l: LiveLeave): Boolean? = l.delayMin?.let { it <= 0 }

    /** Bar position 0..100 between the start of the window and departure. */
    fun progress(l: LiveLeave, nowMs: Long): Int {
        val span = (l.departAt - l.startsAt).coerceAtLeast(1)
        return (((nowMs - l.startsAt).toDouble() / span) * 100).toInt().coerceIn(0, 100)
    }

    fun minutesLeft(l: LiveLeave, nowMs: Long): Int = ceil((l.departAt - nowMs) / 60_000.0).toInt().coerceAtLeast(0)

    /**
     * Sound only for the first post of a leave-by or when the leave time (or the delay) moved by more than
     * [SOUND_MIN] minutes since the last one shown; every other update is silent.
     */
    fun soundOn(prev: LiveLeave?, next: LiveLeave): Boolean {
        if (prev == null || prev.id != next.id) return true
        val shift = abs(next.departAt - prev.departAt) / 60_000.0
        val delay = abs((next.delayMin ?: 0) - (prev.delayMin ?: 0))
        return shift > SOUND_MIN || delay > SOUND_MIN
    }

    /** The google.navigation URI for the destination (coordinates when known), or null. */
    fun navigateUri(l: LiveLeave): String? = when {
        l.destLat != null && l.destLon != null -> "google.navigation:q=${l.destLat},${l.destLon}"
        l.destName.isNotBlank() -> "google.navigation:q=" + URLEncoder.encode(l.destName, "UTF-8")
        else -> null
    }
}

/** The current live leave-by, shared by the notification and the Today screen (persisted, survives restarts). */
object LiveStore {
    private const val PREFS = "live_leave"
    private val _state = MutableStateFlow<LiveLeave?>(null)
    val state: StateFlow<LiveLeave?> = _state
    private val skipped = LinkedHashSet<String>()
    private var loaded = false

    @Synchronized
    private fun load(ctx: Context) {
        if (loaded) return
        loaded = true
        val p = ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        skipped += p.getStringSet("skipped", emptySet()).orEmpty()
        p.getString("live", null)?.let { raw -> _state.value = runCatching { LiveRules.parse(JSONObject(raw)) }.getOrNull() }
    }

    @Synchronized
    fun skippedIds(ctx: Context): Set<String> { load(ctx); return skipped.toSet() }

    /** The live leave-by to show now, or null. */
    @Synchronized
    fun current(ctx: Context, nowMs: Long = System.currentTimeMillis()): LiveLeave? {
        load(ctx)
        return _state.value?.takeIf { LiveRules.visible(it, nowMs, skipped) }
    }

    /** A server update: stores it (a "done" or skipped one clears the row). Returns the previous value shown. */
    @Synchronized
    fun update(ctx: Context, l: LiveLeave): LiveLeave? {
        load(ctx)
        val prev = _state.value
        _state.value = l
        ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString("live", l.raw).apply()
        return prev
    }

    @Synchronized
    fun skip(ctx: Context, id: String) {
        load(ctx)
        skipped += id
        while (skipped.size > 20) skipped.remove(skipped.first())
        ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putStringSet("skipped", skipped.toSet()).apply()
        if (_state.value?.id == id) _state.value = _state.value?.copy(active = false)
    }
}
