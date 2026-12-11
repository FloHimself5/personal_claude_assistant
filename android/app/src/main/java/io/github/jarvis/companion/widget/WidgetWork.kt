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

    /** Raw JSON of the extra feeds ([FEED_SHOPPING], [FEED_TODAY], [FEED_HOME]); null before the first fetch. */
    fun feed(name: String): String? = prefs.getString("feed_$name", null)

    fun saveFeed(name: String, json: String) = prefs.edit().putString("feed_$name", json).remove("off_$name").apply()

    /** The server answered 404 for this feed: the feature is off, the widget says so. */
    fun feedOff(name: String): Boolean = prefs.getBoolean("off_$name", false)

    fun markOff(name: String) = prefs.edit().putBoolean("off_$name", true).apply()

    var instanceName: String
        get() = prefs.getString("instance", "").orEmpty()
        set(v) = prefs.edit().putString("instance", v).apply()

    /** Scene button feedback: `<scene id>=busy|ok|fail` while an action runs, null otherwise. */
    var pressed: Pair<String, String>?
        get() = prefs.getString("pressed", null)?.split("=", limit = 2)?.takeIf { it.size == 2 }?.let { it[0] to it[1] }
        set(v) = prefs.edit().apply { if (v == null) remove("pressed") else putString("pressed", "${v.first}=${v.second}") }.apply()

    /** Scenes picked for one widget instance (null = never configured → defaults). */
    fun scenesFor(widgetId: Int): List<String>? = WidgetLogic.decodeScenes(prefs.getString("scenes_$widgetId", null))

    fun saveScenes(widgetId: Int, ids: List<String>) = prefs.edit().putString("scenes_$widgetId", WidgetLogic.encodeScenes(ids)).apply()

    fun forgetScenes(widgetId: Int) = prefs.edit().remove("scenes_$widgetId").apply()

    companion object {
        const val FEED_SHOPPING = "shopping"
        const val FEED_TODAY = "today"
        const val FEED_HOME = "home"
        const val FEED_COMMUTE = "commute"
        const val FEED_JOBS = "jobs"
        const val FEED_MESSAGE = "message"
        const val FEED_PARKING = "parking"
        const val FEED_BRIEFING = "briefing"
        const val FEED_LEARN = "learn"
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
        var offline = false
        try {
            store.saved(api.widgets(refresh = inputData.getBoolean(FORCE, false)))
        } catch (e: Exception) {
            Log.i("JarvisWidgets", "refresh failed: $e")
            store.failed(e.message ?: e.javaClass.simpleName)
            offline = io.github.jarvis.companion.data.OfflineLogic.isOffline(e)
        }
        val force = inputData.getBoolean(FORCE, false)
        val placed = WidgetWork.placed(ctx)
        if (ShoppingWidget::class.java in placed) {
            feed(store, WidgetStore.FEED_SHOPPING) { api.rawShopping() }
            runCatching { api.status().instanceName }.getOrNull()?.let { store.instanceName = it }
        }
        if (TodayWidget::class.java in placed) {
            feed(store, WidgetStore.FEED_TODAY) { api.rawToday(force) }
            feed(store, WidgetStore.FEED_COMMUTE) { api.rawFeed("/commute" + if (force) "?refresh=1" else "") }
        }
        if (ScenesWidget::class.java in placed || RoomsWidget::class.java in placed) feed(store, WidgetStore.FEED_HOME) { api.rawHome(force) }
        if (AgentsWidget::class.java in placed) feed(store, WidgetStore.FEED_JOBS) { api.rawFeed("/jobs") }
        if (MessagesWidget::class.java in placed) feed(store, WidgetStore.FEED_MESSAGE) { api.rawFeed("/messages/latest") }
        if (ParkingWidget::class.java in placed) feed(store, WidgetStore.FEED_PARKING) { api.rawFeed("/car/parking") }
        if (BriefingWidget::class.java in placed) feed(store, WidgetStore.FEED_BRIEFING) { api.rawFeed("/briefing/today") }
        if (LearnWidget::class.java in placed) feed(store, WidgetStore.FEED_LEARN) { api.rawFeed("/learn/today") }
        WidgetWork.redraw(ctx)
        // offline: keep the last good data on the widgets (with its age) and try again when the connection is back
        return if (offline && runAttemptCount < MAX_RETRIES) Result.retry() else Result.success()
    }

    /** Fetches one extra feed; a 404 means the server feature is off, other errors keep the old copy. */
    private suspend fun feed(store: WidgetStore, name: String, fetch: suspend () -> String) {
        try {
            store.saveFeed(name, fetch())
        } catch (e: io.github.jarvis.companion.data.ApiException) {
            if (e.code == 404) store.markOff(name)
        } catch (e: Exception) {
            Log.i("JarvisWidgets", "$name refresh failed: $e")
        }
    }

    companion object {
        const val FORCE = "force"
        const val MAX_RETRIES = 6
    }
}

/** Widget refresh: every 15 min (WorkManager, the minimum), on tap (fresh from the server), after chat events (debounced). */
object WidgetWork {
    private const val PERIODIC = "widgets-periodic"
    private const val NOW = "widgets-now"
    private const val SOON = "widgets-soon"
    private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    private val ALL = listOf(
        NextUpWidget::class.java, TodosWidget::class.java, JobHuntWidget::class.java,
        ShoppingWidget::class.java, TodayWidget::class.java, ScenesWidget::class.java,
        RoomsWidget::class.java, AgentsWidget::class.java, MessagesWidget::class.java,
        ParkingWidget::class.java, BriefingWidget::class.java, LearnWidget::class.java,
    )

    /** Widget classes with at least one instance on a home screen. */
    suspend fun placed(ctx: Context): Set<Class<out androidx.glance.appwidget.GlanceAppWidget>> {
        val m = GlanceAppWidgetManager(ctx)
        return ALL.filter { m.getGlanceIds(it).isNotEmpty() }.toSet()
    }

    suspend fun anyPlaced(ctx: Context): Boolean = placed(ctx).isNotEmpty()

    fun schedule(ctx: Context) {
        val req = PeriodicWorkRequestBuilder<WidgetRefreshWorker>(15, TimeUnit.MINUTES).setConstraints(online).build()
        WorkManager.getInstance(ctx).enqueueUniquePeriodicWork(PERIODIC, ExistingPeriodicWorkPolicy.UPDATE, req)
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
        ShoppingWidget().updateAll(ctx)
        TodayWidget().updateAll(ctx)
        ScenesWidget().updateAll(ctx)
        RoomsWidget().updateAll(ctx)
        AgentsWidget().updateAll(ctx)
        MessagesWidget().updateAll(ctx)
        ParkingWidget().updateAll(ctx)
        BriefingWidget().updateAll(ctx)
        LearnWidget().updateAll(ctx)
    }

    fun cancelAll(ctx: Context) {
        val wm = WorkManager.getInstance(ctx)
        listOf(PERIODIC, NOW, SOON).forEach(wm::cancelUniqueWork)
        WidgetStore.get(ctx).clear()
    }
}
