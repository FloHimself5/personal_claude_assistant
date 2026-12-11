package io.github.jarvis.companion.health

import android.content.Context
import android.util.Log
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.location.Uploader
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.util.Locale

data class HealthSnapshot(
    val lastSyncMs: Long? = null,
    val lastError: String? = null,
    val today: String? = null,
    val syncing: Boolean = false,
    val backfillDone: Boolean = false,
    val backfillFrom: String? = null,
    /** Last outcome: counts per type read/uploaded or the precise reason (see [SyncReport.summary]). */
    val report: String? = null,
)

/**
 * Daily sync (last [RECENT_DAYS] days of summaries; HR buckets/SpO2 since the last sync) and a one-time,
 * resumable backfill of older history in [CHUNK_DAYS]-day chunks. Uploads are split into capped batches.
 */
object HealthSync {
    private const val TAG = "JarvisHealth"
    const val RECENT_DAYS = 7L
    const val CHUNK_DAYS = 14L
    private const val EMPTY_CHUNKS_TO_STOP = 6
    private const val HISTORY_YEARS = 10L
    private const val NO_HISTORY_DAYS = 30L
    private val CAPS = listOf(31, 50, 3000, 3000) // days, sleep sessions, HR buckets, SpO2 samples per POST
    private val lock = Mutex()

    private val _state = MutableStateFlow(HealthSnapshot())
    val state: StateFlow<HealthSnapshot> = _state
    private var loaded = false

    private fun prefs(ctx: Context) = ctx.getSharedPreferences("health", Context.MODE_PRIVATE)

    fun load(ctx: Context) {
        if (loaded) return
        val p = prefs(ctx)
        _state.value = HealthSnapshot(
            lastSyncMs = p.getLong("sync_ms", 0).takeIf { it > 0 },
            lastError = p.getString("error", null),
            today = p.getString("today", null),
            backfillDone = p.getBoolean("backfill_done", false),
            backfillFrom = p.getString("backfill_cursor", null),
            report = p.getString("report", null),
        )
        loaded = true
    }

    fun reset(ctx: Context) {
        prefs(ctx).edit().clear().apply()
        loaded = false
        load(ctx)
    }

    private fun fail(ctx: Context, msg: String) {
        prefs(ctx).edit().putString("error", msg).apply()
        _state.update { it.copy(lastError = msg, syncing = false) }
    }

    sealed interface Outcome {
        data object Ok : Outcome
        data class Failed(val message: String, val retry: Boolean) : Outcome
    }

    private fun describe(e: Exception): Outcome.Failed = when {
        e is SecurityException -> Outcome.Failed("Health Connect permission missing (or background reads not allowed)", false)
        e is ApiException && e.code == 404 -> Outcome.Failed("health sync is off on the server (health.provider app|auto)", false)
        e is ApiException && (e.code == 401 || e.code == 403) -> Outcome.Failed("device not authorized; pair again", false)
        e is ApiException && e.code == 400 -> Outcome.Failed("server rejected the data: ${e.message}", false)
        else -> Outcome.Failed(e.message ?: e.toString(), true)
    }

    /** The report for a failed read/upload, keeping what was read so far. */
    private fun failureReport(e: Exception, read: Map<String, Int>, missing: List<String>): SyncReport = when (e) {
        is ApiException -> SyncReport(SyncStatus.HTTP_ERROR, read, missing = missing, httpCode = e.code, detail = describe(e).message)
        is SecurityException -> SyncReport(SyncStatus.NO_PERMISSIONS, read, missing = missing.ifEmpty { listOf("background/history read") })
        else -> SyncReport(SyncStatus.EXCEPTION, read, missing = missing, detail = e.javaClass.simpleName + ": " + (e.message ?: ""))
    }

    private fun record(ctx: Context, label: String, report: SyncReport) {
        val line = "$label: ${report.summary()}"
        Log.i(TAG, line)
        prefs(ctx).edit().putString("report", line).apply()
        _state.update { it.copy(report = line) }
    }

    /** Data permissions not granted, as short names ("STEPS", "HEART_RATE", …). */
    private fun missing(granted: Set<String>) = (HealthAccess.DATA - granted).map(SyncReport::shortName).sorted()

    /** Per-type counts of what a read produced (no values). */
    fun counts(chunk: HealthChunk): Map<String, Int> = buildMap {
        put("days", chunk.days.size)
        for (k in listOf("steps", "sleep", "resting_hr", "avg_hr", "active_kcal", "exercises", "spo2_avg", "weight_kg")) {
            put("days_with_$k", chunk.days.count { it.has(k) })
        }
        put("sleep_sessions", chunk.sleep.size)
        put("heart_rate_5min", chunk.hr.size)
        put("spo2", chunk.spo2.size)
    }

    /** Uploads `chunk` in capped batches; returns what was accepted per type (throws on the first failure). */
    private suspend fun upload(ctx: Context, chunk: HealthChunk): Map<String, Int> {
        if (chunk.empty) return emptyMap()
        val api = Uploader.api(ctx) ?: throw ApiException(401, "not paired")
        val lists = listOf(chunk.days, chunk.sleep, chunk.hr, chunk.spo2)
        val keys = listOf("days", "sleep_sessions", "heart_rate_5min", "spo2")
        var sent = emptyMap<String, Int>()
        for (ranges in HealthMath.batches(lists.map { it.size }, CAPS)) {
            val body = JSONObject()
            ranges.forEachIndexed { i, r -> if (!r.isEmpty()) body.put(keys[i], JSONArray(lists[i].slice(r))) }
            if (body.length() > 0) {
                api.postHealth(body)
                sent = SyncReport.add(sent, ranges.indices.associate { keys[it] to ranges[it].count() })
            }
        }
        return sent
    }

    /** A reader, or the report saying why there is none (Health Connect missing / no permissions). */
    private suspend fun reader(ctx: Context): Pair<HealthReader?, SyncReport?> {
        val client = HealthAccess.client(ctx) ?: return null to SyncReport(SyncStatus.UNAVAILABLE)
        val granted = HealthAccess.granted(client)
        if (granted.none { it in HealthAccess.DATA }) return null to SyncReport(SyncStatus.NO_PERMISSIONS, missing = missing(granted))
        return HealthReader(client, granted) to SyncReport(SyncStatus.OK, missing = missing(granted))
    }

    /** The regular sync. */
    suspend fun sync(ctx: Context): Outcome = lock.withLock {
        load(ctx)
        val (r, pre) = reader(ctx)
        if (r == null) {
            record(ctx, "sync", pre!!)
            return Outcome.Failed(pre.summary(), false).also { fail(ctx, it.message) }
        }
        val miss = pre?.missing.orEmpty()
        _state.update { it.copy(syncing = true) }
        val today = LocalDate.now()
        val p = prefs(ctx)
        val detailFrom = p.getLong("detail_until", 0).takeIf { it > 0 }?.let { Instant.ofEpochSecond(it - 6 * 3600) }
        var read = emptyMap<String, Int>()
        return try {
            val started = Instant.now()
            val chunk = r.read(today.minusDays(RECENT_DAYS - 1), today, detailFrom)
            read = counts(chunk)
            Log.i(TAG, "sync: read ${SyncReport.counts(read)}")
            val sent = upload(ctx, chunk)
            record(
                ctx, "sync",
                if (chunk.empty) SyncReport(SyncStatus.NO_RECORDS, read, missing = miss)
                else SyncReport(SyncStatus.OK, read, sent, missing = miss),
            )
            io.github.jarvis.companion.briefing.WakeDetector.onSleepEnd(ctx, chunk.sleep.maxOfOrNull { it.optLong("end") })
            val todayJson = chunk.days.lastOrNull { it.optString("date") == today.toString() }
            val now = System.currentTimeMillis()
            p.edit().putLong("sync_ms", now).remove("error").putLong("detail_until", started.epochSecond)
                .putString("today", todayJson?.let(::todayLine)).apply()
            _state.update { it.copy(lastSyncMs = now, lastError = null, today = todayJson?.let(::todayLine), syncing = false) }
            Outcome.Ok
        } catch (e: Exception) {
            Log.w(TAG, "health sync failed: $e")
            record(ctx, "sync", failureReport(e, read, miss))
            describe(e).also { fail(ctx, it.message) }
        }
    }

    /** One backfill step (up to [maxChunks] chunks, newest first). Returns true when history is complete. */
    suspend fun backfillStep(ctx: Context, maxChunks: Int = 4): Outcome = lock.withLock {
        load(ctx)
        val p = prefs(ctx)
        if (p.getBoolean("backfill_done", false)) return Outcome.Ok
        val client = HealthAccess.client(ctx)
            ?: return Outcome.Failed("Health Connect unavailable", false).also { record(ctx, "history", SyncReport(SyncStatus.UNAVAILABLE)) }
        val granted = HealthAccess.granted(client)
        if (granted.none { it in HealthAccess.DATA }) {
            record(ctx, "history", SyncReport(SyncStatus.NO_PERMISSIONS, missing = missing(granted)))
            return Outcome.Failed("no Health Connect access", false)
        }
        val r = HealthReader(client, granted)
        var read = emptyMap<String, Int>()
        var sentAll = emptyMap<String, Int>()
        val today = LocalDate.now()
        val floor = today.minusDays(if (HealthAccess.HISTORY in granted) HISTORY_YEARS * 365 else NO_HISTORY_DAYS)
        var cursor = p.getString("backfill_cursor", null)?.let(LocalDate::parse) ?: today.minusDays(RECENT_DAYS)
        var empty = p.getInt("backfill_empty", 0)
        return try {
            repeat(maxChunks) {
                if (cursor < floor || empty >= EMPTY_CHUNKS_TO_STOP) return@repeat
                val from = maxOf(cursor.minusDays(CHUNK_DAYS - 1), floor)
                val chunk = r.read(from, cursor)
                read = SyncReport.add(read, counts(chunk))
                sentAll = SyncReport.add(sentAll, upload(ctx, chunk))
                empty = if (chunk.empty) empty + 1 else 0
                cursor = from.minusDays(1)
                p.edit().putString("backfill_cursor", cursor.toString()).putInt("backfill_empty", empty).apply()
                _state.update { it.copy(backfillFrom = cursor.toString()) }
            }
            val done = cursor < floor || empty >= EMPTY_CHUNKS_TO_STOP
            if (done) p.edit().putBoolean("backfill_done", true).apply()
            _state.update { it.copy(backfillDone = done) }
            if (read.isNotEmpty()) {
                val status = if (sentAll.values.any { it > 0 }) SyncStatus.OK else SyncStatus.NO_RECORDS
                record(ctx, "history", SyncReport(status, read, sentAll, missing = missing(granted)))
            }
            Outcome.Ok
        } catch (e: Exception) {
            Log.w(TAG, "health backfill step failed: $e")
            record(ctx, "history", failureReport(e, read, missing(granted)))
            describe(e)
        }
    }

    fun backfillDone(ctx: Context) = prefs(ctx).getBoolean("backfill_done", false)

    /** "8 432 steps · sleep 7h10 · resting HR 54" for the Status screen. */
    fun todayLine(day: JSONObject): String {
        val parts = mutableListOf<String>()
        if (day.has("steps")) parts += String.format(Locale.ROOT, "%,d steps", day.getLong("steps")).replace(',', ' ')
        day.optJSONObject("sleep")?.optInt("total_min")?.let { parts += "sleep %dh%02d".format(it / 60, it % 60) }
        if (day.has("resting_hr")) parts += "resting HR ${day.getLong("resting_hr")}"
        day.optJSONArray("exercises")?.length()?.takeIf { it > 0 }?.let { parts += "$it workout(s)" }
        return parts.joinToString(" · ").ifEmpty { "no data yet today" }
    }
}
