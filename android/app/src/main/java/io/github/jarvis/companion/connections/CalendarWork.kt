package io.github.jarvis.companion.connections

import android.content.Context
import android.provider.CalendarContract
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

/** Posts the shared calendars to the server. */
class CalendarSyncWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val r = PhoneCalendar.sync(applicationContext)
        return if (r.isSuccess || runAttemptCount >= 3) Result.success() else Result.retry()
    }
}

/** Fires on a calendar content change (debounced 1 min), syncs, and arms the next trigger. */
class CalendarWatchWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        PhoneCalendar.sync(applicationContext)
        CalendarWork.watch(applicationContext)
        return Result.success()
    }
}

object CalendarWork {
    private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    /** Periodic every 30 min + the content-change trigger; call when the user shares calendars and on app open. */
    fun schedule(ctx: Context) {
        if (!PhoneCalendar.canRead(ctx)) return
        val wm = WorkManager.getInstance(ctx)
        wm.enqueueUniquePeriodicWork(
            "calendar-periodic", ExistingPeriodicWorkPolicy.KEEP,
            PeriodicWorkRequestBuilder<CalendarSyncWorker>(30, TimeUnit.MINUTES).setConstraints(online).build(),
        )
        watch(ctx)
    }

    fun watch(ctx: Context) {
        if (!PhoneCalendar.canRead(ctx)) return
        val c = Constraints.Builder().addContentUriTrigger(CalendarContract.CONTENT_URI, true)
            .setTriggerContentUpdateDelay(60, TimeUnit.SECONDS).setTriggerContentMaxDelay(5, TimeUnit.MINUTES).build()
        WorkManager.getInstance(ctx).enqueueUniqueWork(
            "calendar-watch", ExistingWorkPolicy.APPEND_OR_REPLACE, OneTimeWorkRequestBuilder<CalendarWatchWorker>().setConstraints(c).build(),
        )
    }

    fun syncNow(ctx: Context) {
        WorkManager.getInstance(ctx).enqueueUniqueWork(
            "calendar-now", ExistingWorkPolicy.REPLACE, OneTimeWorkRequestBuilder<CalendarSyncWorker>().setConstraints(online).build(),
        )
    }

    fun cancelAll(ctx: Context) {
        val wm = WorkManager.getInstance(ctx)
        wm.cancelUniqueWork("calendar-periodic")
        wm.cancelUniqueWork("calendar-watch")
        wm.cancelUniqueWork("calendar-now")
    }
}
