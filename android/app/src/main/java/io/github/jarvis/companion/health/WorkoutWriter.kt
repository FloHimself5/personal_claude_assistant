package io.github.jarvis.companion.health

import android.content.Context
import android.util.Log
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.ExerciseSegment
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.metadata.Metadata
import io.github.jarvis.companion.data.WoSummary
import java.time.ZoneId

/**
 * Writes a finished workout to Health Connect as one strength-training session with a segment (rep count) per
 * exercise. Only when the user switched it on in Training and granted the write permission; weights stay in Jarvis.
 */
object WorkoutWriter {
    val PERMISSION = HealthPermission.getWritePermission(ExerciseSessionRecord::class)
    private const val PREFS = "workouts"
    private const val KEY = "hc_write"

    fun enabled(ctx: Context): Boolean = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(KEY, false)

    fun setEnabled(ctx: Context, on: Boolean) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean(KEY, on).apply()
    }

    suspend fun granted(ctx: Context): Boolean {
        val client = HealthAccess.client(ctx) ?: return false
        return PERMISSION in HealthAccess.granted(client)
    }

    /** True when written. Idempotent: the client record id is the workout id, so a retry replaces it. */
    suspend fun write(ctx: Context, w: WoSummary): Boolean {
        if (!enabled(ctx)) return false
        val client = HealthAccess.client(ctx) ?: return false
        if (PERMISSION !in HealthAccess.granted(client)) return false
        val zone = ZoneId.systemDefault()
        val plan = WorkoutHc.plan(w, zone) ?: return false
        fun record(withSegments: Boolean) = ExerciseSessionRecord(
            startTime = plan.start,
            startZoneOffset = zone.rules.getOffset(plan.start),
            endTime = plan.end,
            endZoneOffset = zone.rules.getOffset(plan.end),
            metadata = Metadata.manualEntry(clientRecordId = plan.clientId),
            exerciseType = ExerciseSessionRecord.EXERCISE_TYPE_STRENGTH_TRAINING,
            title = plan.title.ifBlank { null },
            notes = null,
            segments = if (withSegments) plan.segments.map { ExerciseSegment(it.start, it.end, it.type, it.reps) } else emptyList(),
        )
        return try {
            client.insertRecords(listOf(record(true)))
            true
        } catch (e: Exception) { // a segment type Health Connect refuses for strength training: keep the session
            Log.w("Jarvis", "workout HC write with segments failed (${e.javaClass.simpleName}); retrying without")
            runCatching { client.insertRecords(listOf(record(false))) }.isSuccess
        }
    }
}
