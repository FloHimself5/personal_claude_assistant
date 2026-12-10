package io.github.jarvis.companion.health

import android.content.Context
import android.util.Log
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import java.util.concurrent.TimeUnit

/** Runs [HealthSync]: kind "sync" (periodic / on app open / Sync now) or "backfill" (chained until done). */
class HealthSyncWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val backfill = inputData.getString(KIND) == BACKFILL
        val outcome = if (backfill) HealthSync.backfillStep(applicationContext) else HealthSync.sync(applicationContext)
        if (outcome is HealthSync.Outcome.Failed) {
            // never report success when nothing reached the server: transient → retry with backoff, else failure
            Log.i(TAG, "worker ${if (backfill) BACKFILL else SYNC} failed (attempt $runAttemptCount): ${outcome.message}")
            return if (outcome.retry && runAttemptCount < 5) Result.retry() else Result.failure()
        }
        if (!HealthSync.backfillDone(applicationContext)) HealthWork.backfill(applicationContext, chained = backfill)
        return Result.success()
    }

    companion object {
        const val KIND = "kind"
        const val SYNC = "sync"
        const val BACKFILL = "backfill"
        private const val TAG = "JarvisHealth"
    }
}

object HealthWork {
    private const val PERIODIC = "health-periodic"
    private const val NOW = "health-sync"
    private const val BACKFILL = "health-backfill"
    private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    /** Every ~3 hours while paired and Health Connect access is granted. */
    fun schedule(ctx: Context) {
        val req = PeriodicWorkRequestBuilder<HealthSyncWorker>(3, TimeUnit.HOURS)
            .setConstraints(online)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .setInputData(workDataOf(HealthSyncWorker.KIND to HealthSyncWorker.SYNC))
            .build()
        WorkManager.getInstance(ctx).enqueueUniquePeriodicWork(PERIODIC, ExistingPeriodicWorkPolicy.KEEP, req)
    }

    fun syncNow(ctx: Context) {
        val req = OneTimeWorkRequestBuilder<HealthSyncWorker>()
            .setConstraints(online)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .setInputData(workDataOf(HealthSyncWorker.KIND to HealthSyncWorker.SYNC))
            .build()
        WorkManager.getInstance(ctx).enqueueUniqueWork(NOW, ExistingWorkPolicy.KEEP, req)
    }

    /** Next backfill step; `chained` = called from a running backfill step, so append behind it. */
    fun backfill(ctx: Context, chained: Boolean = false) {
        val req = OneTimeWorkRequestBuilder<HealthSyncWorker>()
            .setConstraints(online)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .setInputData(workDataOf(HealthSyncWorker.KIND to HealthSyncWorker.BACKFILL))
            .build()
        WorkManager.getInstance(ctx).enqueueUniqueWork(
            BACKFILL, if (chained) ExistingWorkPolicy.APPEND_OR_REPLACE else ExistingWorkPolicy.KEEP, req,
        )
    }

    fun cancelAll(ctx: Context) {
        val wm = WorkManager.getInstance(ctx)
        listOf(PERIODIC, NOW, BACKFILL).forEach(wm::cancelUniqueWork)
    }
}
