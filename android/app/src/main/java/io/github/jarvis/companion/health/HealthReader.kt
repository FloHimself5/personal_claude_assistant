package io.github.jarvis.companion.health

import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.records.ActiveCaloriesBurnedRecord
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.HeartRateRecord
import androidx.health.connect.client.records.OxygenSaturationRecord
import androidx.health.connect.client.records.Record
import androidx.health.connect.client.records.RestingHeartRateRecord
import androidx.health.connect.client.records.SleepSessionRecord
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.records.WeightRecord
import androidx.health.connect.client.aggregate.AggregateMetric
import androidx.health.connect.client.request.AggregateGroupByDurationRequest
import androidx.health.connect.client.request.AggregateGroupByPeriodRequest
import androidx.health.connect.client.request.AggregateRequest
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import org.json.JSONArray
import org.json.JSONObject
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.Period
import java.time.ZoneId
import kotlin.math.roundToInt
import kotlin.reflect.KClass

/** What one read produced, ready to upload (see docs/app-api.md, POST /health). */
class HealthChunk(
    val days: List<JSONObject>,
    val sleep: List<JSONObject>,
    val hr: List<JSONObject>,
    val spo2: List<JSONObject>,
) {
    val empty get() = days.isEmpty() && sleep.isEmpty() && hr.isEmpty() && spo2.isEmpty()
}

/** Reads Health Connect for a date range and builds per-day summaries plus sessions, 5-min HR and SpO2. */
class HealthReader(private val client: HealthConnectClient, private val granted: Set<String>) {
    private val zone: ZoneId = ZoneId.systemDefault()

    private fun has(p: String) = p in granted

    private suspend fun <T : Record> readAll(type: KClass<T>, filter: TimeRangeFilter, maxPages: Int = 20): List<T> {
        val out = mutableListOf<T>()
        var token: String? = null
        var pages = 0
        do {
            val resp = client.readRecords(ReadRecordsRequest(type, filter, pageSize = 1000, pageToken = token))
            out += resp.records
            token = resp.pageToken
            pages++
        } while (token != null && pages < maxPages)
        return out
    }

    /** [from]..[to] inclusive (local dates). HR buckets/SpO2 samples only from [detailFrom] on (null = all). */
    suspend fun read(from: LocalDate, to: LocalDate, detailFrom: Instant? = null): HealthChunk {
        val start = from.atStartOfDay(zone).toInstant()
        val end = minOf(to.plusDays(1).atStartOfDay(zone).toInstant(), Instant.now())
        if (!end.isAfter(start)) return HealthChunk(emptyList(), emptyList(), emptyList(), emptyList())
        val days = sortedMapOf<LocalDate, JSONObject>()
        fun day(d: LocalDate) = days.getOrPut(d) { JSONObject().put("date", d.toString()) }

        // ---- daily aggregates
        val metrics = buildSet<AggregateMetric<*>> {
            if (has(HealthAccess.STEPS)) add(StepsRecord.COUNT_TOTAL)
            if (has(HealthAccess.CALORIES)) add(ActiveCaloriesBurnedRecord.ACTIVE_CALORIES_TOTAL)
            if (has(HealthAccess.HEART_RATE)) { add(HeartRateRecord.BPM_AVG); add(HeartRateRecord.BPM_MAX) }
            if (has(HealthAccess.RESTING_HR)) add(RestingHeartRateRecord.BPM_AVG)
        }
        if (metrics.isNotEmpty()) {
            val groups = client.aggregateGroupByPeriod(
                AggregateGroupByPeriodRequest(
                    metrics,
                    TimeRangeFilter.between(from.atStartOfDay(), to.plusDays(1).atStartOfDay()),
                    Period.ofDays(1),
                ),
            )
            for (g in groups) {
                val d = g.startTime.toLocalDate()
                val r = g.result
                r[StepsRecord.COUNT_TOTAL]?.takeIf { it > 0 }?.let { day(d).put("steps", it) }
                r[ActiveCaloriesBurnedRecord.ACTIVE_CALORIES_TOTAL]?.inKilocalories?.takeIf { it > 0 }
                    ?.let { day(d).put("active_kcal", it.roundToInt()) }
                r[HeartRateRecord.BPM_AVG]?.let { day(d).put("avg_hr", it) }
                r[HeartRateRecord.BPM_MAX]?.let { day(d).put("max_hr", it) }
                r[RestingHeartRateRecord.BPM_AVG]?.let { day(d).put("resting_hr", it) }
            }
        }

        // ---- sleep (a night belongs to the day it ended; read from the evening before `from`)
        val sleepOut = mutableListOf<JSONObject>()
        if (has(HealthAccess.SLEEP)) {
            val recs = readAll(SleepSessionRecord::class, TimeRangeFilter.between(start.minus(Duration.ofHours(18)), end))
            val byDay = mutableMapOf<LocalDate, MutableList<SleepSpan>>()
            for (r in recs) {
                val span = SleepSpan(
                    r.startTime.epochSecond, r.endTime.epochSecond,
                    r.stages.map { StageSpan(it.startTime.epochSecond, it.endTime.epochSecond, HealthMath.stageName(it.stage)) },
                )
                val d = HealthMath.dayOf(span.end, zone)
                if (d < from || d > to) continue
                byDay.getOrPut(d) { mutableListOf() } += span
                sleepOut += JSONObject().put("start", span.start).put("end", span.end).put("date", d.toString())
                    .put("stages", JSONArray(span.stages.take(300).map {
                        JSONObject().put("start", it.start).put("end", it.end).put("stage", it.type)
                    }))
            }
            for ((d, spans) in byDay) {
                val t = HealthMath.sleepTotals(spans) ?: continue
                day(d).put(
                    "sleep",
                    JSONObject().put("total_min", t.totalMin).put("deep_min", t.deepMin).put("rem_min", t.remMin)
                        .put("light_min", t.lightMin).put("awake_min", t.awakeMin).put("start", t.start).put("end", t.end),
                )
            }
        }

        // ---- exercises
        if (has(HealthAccess.EXERCISE)) {
            val recs = readAll(ExerciseSessionRecord::class, TimeRangeFilter.between(start, end))
            for (r in recs.take(31 * 30)) {
                if (WorkoutHc.ownRecord(r.metadata.clientRecordId)) continue // a Jarvis workout: the server has it already
                val d = HealthMath.dayOf(r.startTime.epochSecond, zone)
                val arr = day(d).optJSONArray("exercises") ?: JSONArray().also { day(d).put("exercises", it) }
                if (arr.length() >= 30) continue
                val e = JSONObject()
                    .put("start", r.startTime.epochSecond).put("end", r.endTime.epochSecond)
                    .put("type", r.title?.takeIf { it.isNotBlank() }?.take(40) ?: HealthMath.exerciseName(r.exerciseType, EXERCISES))
                val m = buildSet<AggregateMetric<*>> {
                    if (has(HealthAccess.CALORIES)) add(ActiveCaloriesBurnedRecord.ACTIVE_CALORIES_TOTAL)
                    if (has(HealthAccess.HEART_RATE)) add(HeartRateRecord.BPM_AVG)
                }
                if (m.isNotEmpty()) {
                    runCatching { client.aggregate(AggregateRequest(m, TimeRangeFilter.between(r.startTime, r.endTime))) }
                        .getOrNull()?.let { a ->
                            a[ActiveCaloriesBurnedRecord.ACTIVE_CALORIES_TOTAL]?.inKilocalories?.takeIf { it > 0 }
                                ?.let { e.put("kcal", it.roundToInt()) }
                            a[HeartRateRecord.BPM_AVG]?.let { e.put("avg_hr", it) }
                        }
                }
                arr.put(e)
            }
        }

        // ---- SpO2 (samples + daily average) and weight (last of the day)
        val detailStart = maxOf(start, detailFrom ?: start)
        val spo2Out = mutableListOf<JSONObject>()
        if (has(HealthAccess.SPO2)) {
            val recs = readAll(OxygenSaturationRecord::class, TimeRangeFilter.between(start, end))
            recs.groupBy { HealthMath.dayOf(it.time.epochSecond, zone) }.forEach { (d, rs) ->
                day(d).put("spo2_avg", (rs.sumOf { it.percentage.value } / rs.size * 10).roundToInt() / 10.0)
            }
            recs.filter { !it.time.isBefore(detailStart) }.forEach {
                spo2Out += JSONObject().put("ts", it.time.epochSecond).put("value", it.percentage.value)
            }
        }
        if (has(HealthAccess.WEIGHT)) {
            readAll(WeightRecord::class, TimeRangeFilter.between(start, end))
                .groupBy { HealthMath.dayOf(it.time.epochSecond, zone) }
                .forEach { (d, rs) -> day(d).put("weight_kg", (rs.maxBy { it.time }.weight.inKilograms * 100).roundToInt() / 100.0) }
        }

        // ---- heart rate, 5-minute buckets (one request per day)
        val hrOut = mutableListOf<JSONObject>()
        if (has(HealthAccess.HEART_RATE) && end.isAfter(detailStart)) {
            var a = detailStart
            while (a.isBefore(end)) {
                val b = minOf(a.plus(Duration.ofDays(1)), end)
                val groups = client.aggregateGroupByDuration(
                    AggregateGroupByDurationRequest(
                        setOf(HeartRateRecord.BPM_AVG, HeartRateRecord.BPM_MIN, HeartRateRecord.BPM_MAX, HeartRateRecord.MEASUREMENTS_COUNT),
                        TimeRangeFilter.between(a, b),
                        Duration.ofMinutes(5),
                    ),
                )
                for (g in groups) {
                    val avg = g.result[HeartRateRecord.BPM_AVG] ?: continue
                    hrOut += JSONObject().put("ts", g.startTime.epochSecond).put("avg", avg)
                        .put("min", g.result[HeartRateRecord.BPM_MIN] ?: avg).put("max", g.result[HeartRateRecord.BPM_MAX] ?: avg)
                        .apply { g.result[HeartRateRecord.MEASUREMENTS_COUNT]?.let { put("n", it) } }
                }
                a = b
            }
        }
        val kept = days.values.filter { it.length() > 1 }
        return HealthChunk(kept, sleepOut, hrOut, spo2Out)
    }

    companion object {
        val EXERCISES: Map<Int, String> = mapOf(
            ExerciseSessionRecord.EXERCISE_TYPE_RUNNING to "running",
            ExerciseSessionRecord.EXERCISE_TYPE_RUNNING_TREADMILL to "treadmill",
            ExerciseSessionRecord.EXERCISE_TYPE_WALKING to "walking",
            ExerciseSessionRecord.EXERCISE_TYPE_HIKING to "hiking",
            ExerciseSessionRecord.EXERCISE_TYPE_BIKING to "cycling",
            ExerciseSessionRecord.EXERCISE_TYPE_BIKING_STATIONARY to "indoor cycling",
            ExerciseSessionRecord.EXERCISE_TYPE_SWIMMING_POOL to "pool swim",
            ExerciseSessionRecord.EXERCISE_TYPE_SWIMMING_OPEN_WATER to "open water swim",
            ExerciseSessionRecord.EXERCISE_TYPE_STRENGTH_TRAINING to "strength",
            ExerciseSessionRecord.EXERCISE_TYPE_WEIGHTLIFTING to "weightlifting",
            ExerciseSessionRecord.EXERCISE_TYPE_YOGA to "yoga",
            ExerciseSessionRecord.EXERCISE_TYPE_HIGH_INTENSITY_INTERVAL_TRAINING to "hiit",
            ExerciseSessionRecord.EXERCISE_TYPE_ELLIPTICAL to "elliptical",
            ExerciseSessionRecord.EXERCISE_TYPE_ROWING_MACHINE to "rowing machine",
            ExerciseSessionRecord.EXERCISE_TYPE_OTHER_WORKOUT to "workout",
        )
    }
}
