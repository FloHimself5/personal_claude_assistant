package io.github.jarvis.companion.car

import android.content.Context
import android.location.Location
import android.util.Log
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.location.Uploader
import java.util.concurrent.TimeUnit

/** Uploads one car event (retried with backoff while offline). */
class CarWork(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val api = Uploader.api(applicationContext) ?: return Result.failure()
        val kind = inputData.getString("kind") ?: return Result.failure()
        val hasFix = inputData.getBoolean("fix", false)
        return try {
            api.postCarEvent(
                kind, inputData.getLong("ts", 0),
                if (hasFix) inputData.getDouble("lat", 0.0) else null,
                if (hasFix) inputData.getDouble("lon", 0.0) else null,
                if (hasFix) inputData.getFloat("acc", 0f) else null,
            )
            DriveLogic.drivingFor(kind)?.let { on -> runCatching { api.postDriving(on) } }
            Result.success()
        } catch (e: ApiException) {
            Log.i("JarvisCar", "server refused car event: ${e.code}")
            if (e.code in 400..499 && e.code != 429) Result.failure() else Result.retry()
        } catch (e: Exception) {
            if (runAttemptCount < 8) Result.retry() else Result.failure()
        }
    }

    companion object {
        fun enqueue(ctx: Context, kind: CarEventKind, ts: Long, fix: Location?) {
            val data = workDataOf(
                "kind" to kind.wire, "ts" to ts, "fix" to (fix != null),
                "lat" to (fix?.latitude ?: 0.0), "lon" to (fix?.longitude ?: 0.0), "acc" to (fix?.accuracy ?: 0f),
            )
            val req = OneTimeWorkRequestBuilder<CarWork>()
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
                .setInputData(data)
                .build()
            WorkManager.getInstance(ctx).enqueue(req)
        }
    }
}
