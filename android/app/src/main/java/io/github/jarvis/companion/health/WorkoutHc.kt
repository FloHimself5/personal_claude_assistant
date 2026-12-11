package io.github.jarvis.companion.health

import androidx.health.connect.client.records.ExerciseSegment
import io.github.jarvis.companion.data.WoSummary
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId

/** One segment of the Health Connect session: an exercise with its rep count. */
data class HcSegment(val type: Int, val start: Instant, val end: Instant, val reps: Int)

/** What gets written for a finished workout (pure, unit tested); kg never leave Jarvis. */
data class HcPlan(val clientId: String, val title: String, val start: Instant, val end: Instant, val segments: List<HcSegment>)

object WorkoutHc {
    const val CLIENT_PREFIX = "jarvis-workout-"

    /** Strength-training segment types by library key; everything else is "other workout". */
    private val TYPES = mapOf(
        "bench_press" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_BENCH_PRESS,
        "incline_bench" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_BENCH_PRESS,
        "dumbbell_bench" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_BENCH_PRESS,
        "close_grip_bench" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_BENCH_PRESS,
        "squat" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_SQUAT,
        "front_squat" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_SQUAT,
        "goblet_squat" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_SQUAT,
        "deadlift" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_DEADLIFT,
        "romanian_deadlift" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_DEADLIFT,
        "lat_pulldown" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_LAT_PULL_DOWN,
        "pull_up" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_PULL_UP,
        "chin_up" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_PULL_UP,
        "overhead_press" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_BARBELL_SHOULDER_PRESS,
        "dumbbell_shoulder_press" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_SHOULDER_PRESS,
        "lateral_raise" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_LATERAL_RAISE,
        "bicep_curl" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_ARM_CURL,
        "hammer_curl" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_ARM_CURL,
        "dumbbell_row" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_DUMBBELL_ROW,
        "leg_press" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_LEG_PRESS,
        "leg_extension" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_LEG_EXTENSION,
        "leg_curl" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_LEG_CURL,
        "lunge" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_LUNGE,
        "hip_thrust" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_HIP_THRUST,
        "back_extension" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_BACK_EXTENSION,
        "crunch" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_CRUNCH,
        "sit_up" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_SIT_UP,
        "hanging_leg_raise" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_LEG_RAISE,
        "plank" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_PLANK,
        "burpee" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_BURPEE,
        "kettlebell_swing" to ExerciseSegment.EXERCISE_SEGMENT_TYPE_KETTLEBELL_SWING,
    )

    fun segmentType(key: String): Int = TYPES[key] ?: ExerciseSegment.EXERCISE_SEGMENT_TYPE_OTHER_WORKOUT

    fun ownRecord(clientRecordId: String?): Boolean = clientRecordId?.startsWith(CLIENT_PREFIX) == true

    private fun at(s: String, zone: ZoneId): Instant = LocalDateTime.parse(s.take(19)).atZone(zone).toInstant()

    /**
     * Session = start..finish; one segment per exercise from about a minute before its first set to its last set,
     * kept in order and never overlapping (Health Connect rejects overlaps). Reps = working-set reps.
     */
    fun plan(w: WoSummary, zone: ZoneId): HcPlan? {
        val start = at(w.startedAt, zone)
        val blocks = w.blocks.filter { it.sets.isNotEmpty() }.sortedBy { b -> b.sets.minOf { it.doneAt } }
        if (blocks.isEmpty()) return null
        var prevEnd = start
        val segs = blocks.map { b ->
            val first = at(b.sets.minOf { it.doneAt }, zone)
            val last = at(b.sets.maxOf { it.doneAt }, zone)
            val s = maxOf(prevEnd, first.minusSeconds(60))
            val e = maxOf(s.plusSeconds(30), last)
            prevEnd = e
            HcSegment(segmentType(b.key), s, e, b.sets.filter { !it.warmup }.sumOf { it.reps ?: 0 })
        }
        val end = maxOf(w.finishedAt?.let { at(it, zone) } ?: prevEnd, prevEnd)
        return HcPlan(CLIENT_PREFIX + w.id, w.title, start, end, segs)
    }
}
