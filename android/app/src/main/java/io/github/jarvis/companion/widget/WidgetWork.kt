package io.github.jarvis.companion.widget

import android.content.Context
import android.util.Log
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.updateAll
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
import io.github.jarvis.companion.location.Uploader
import java.util.concurrent.TimeUnit

/** Last `/widgets` response (raw JSON) + when it was fetched; shared by all three widgets. */
class WidgetStore private constructor(ctx: Context) {
    private val prefs = ctx.getSharedPreferences("widgets", Context.MODE_PRIVATE)

    val json: String? get() = prefs.getString(KEY_JSON, null)
    val fetchedAt: Long get() = prefs.getLong(KEY_AT, 0)
    val error: String? get() = prefs.getString(KEY_ERROR, null)

    fun data(): WidgetData? = json?.let { runCatching { parseWidgets(it) }.getOrNull() }

    fun saved(json: String) = prefs.edit().putString(KEY_JSON, json).putLong(KEY_AT, System.currentTimeMillis()).remove(KEY_ERROR).apply()

    fun failed(message: String) = prefs.edit().putString(KEY_ERROR, message).apply()

    fun clear() = prefs.edit().clear().apply()

    companion object {
        private const val KEY_JSON = "json"
        private const val KEY_AT = "at"
        private const val KEY_ERROR = "error"
        @Volatile private var instance: WidgetStore? = null
        fun get(ctx: Context) = instance ?: synchronized(this) {
            instance ?: WidgetStore(ctx.applicationContext).also { instance = it }
        }
    }
}

class WidgetRefreshWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val ctx = applicationContext
        val api = Uploader.api(ctx) ?: return Result.success()
        val store = WidgetStore.get(ctx)
        try {
            store.saved(api.widgets(refresh = inputData.getBoolean(FORCE, false)))
        } catch (e: Exception) {
            Log.i("JarvisWidgets", "refresh failed: $e")
            store.failed(e.message ?: e.javaClass.simpleName)
        }
        WidgetWork.redraw(ctx)
        return Result.success()
    }

    companion object {
        const val FORCE = "force"
    }
}

/** Widget refresh: every 30 min (WorkManager), on tap (fresh from the server), after chat events (debounced). */
object WidgetWork {
    private const val PERIODIC = "widgets-periodic"
    private const val NOW = "widgets-now"
    private const val SOON = "widgets-soon"
    private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    suspend fun anyPlaced(ctx: Context): Boolean {
        val m = GlanceAppWidgetManager(ctx)
        return listOf(NextUpWidget::class.java, TodosWidget::class.java, JobHuntWidget::class.java)
            .any { m.getGlanceIds(it).isNotEmpty() }
    }

    fun schedule(ctx: Context) {
        val req = PeriodicWorkRequestBuilder<WidgetRefreshWorker>(30, TimeUnit.MINUTES).setConstraints(online).build()
        WorkManager.getInstance(ctx).enqueueUniquePeriodicWork(PERIODIC, ExistingPeriodicWorkPolicy.KEEP, req)
    }

    /** Tap to refresh: bypasses the server's 5-minute cache. */
    fun refreshNow(ctx: Context, force: Boolean = true) {
        val req = OneTimeWorkRequestBuilder<WidgetRefreshWorker>()
            .setConstraints(online)
            .setInputData(workDataOf(WidgetRefreshWorker.FORCE to force))
            .build()
        WorkManager.getInstance(ctx).enqueueUniqueWork(NOW, ExistingWorkPolicy.REPLACE, req)
    }

    /** After a chat event: one refresh ~30 s later however many events arrive meanwhile. */
    fun refreshSoon(ctx: Context) {
        val req = OneTimeWorkRequestBuilder<WidgetRefreshWorker>()
            .setConstraints(online)
            .setInitialDelay(30, TimeUnit.SECONDS)
            .setInputData(workDataOf(WidgetRefreshWorker.FORCE to true))
            .build()
        WorkManager.getInstance(ctx).enqueueUniqueWork(SOON, ExistingWorkPolicy.KEEP, req)
    }

    suspend fun redraw(ctx: Context) {
        bumpAll(ctx)
        NextUpWidget().updateAll(ctx)
        TodosWidget().updateAll(ctx)
        JobHuntWidget().updateAll(ctx)
    }

    fun cancelAll(ctx: Context) {
        val wm = WorkManager.getInstance(ctx)
        listOf(PERIODIC, NOW, SOON).forEach(wm::cancelUniqueWork)
        WidgetStore.get(ctx).clear()
    }
}
