package io.github.jarvis.companion.widget

import android.content.Context
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.state.updateAppWidgetState
import androidx.glance.appwidget.updateAll
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

/** Persists the [AskState] (the widget process and the recording service share it) and redraws the widget. */
object AskStore {
    private fun prefs(ctx: Context) = ctx.applicationContext.getSharedPreferences("ask_widget", Context.MODE_PRIVATE)

    fun load(ctx: Context, now: Long = System.currentTimeMillis()): AskState {
        val p = prefs(ctx)
        val phase = runCatching { AskPhase.valueOf(p.getString("phase", null) ?: "IDLE") }.getOrDefault(AskPhase.IDLE)
        return AskState(
            phase, p.getString("transcript", "").orEmpty(), p.getString("answer", "").orEmpty(),
            p.getString("error", "").orEmpty(), p.getLong("since", 0L),
            p.getLong("last_event", 0L), p.getString("notice", "").orEmpty(), p.getLong("notice_at", 0L),
        ).tidied(now)
    }

    /** Persists [state] right away (no suspend, safe in a dying service). */
    fun write(ctx: Context, state: AskState) {
        prefs(ctx).edit()
            .putString("phase", state.phase.name).putString("transcript", state.transcript)
            .putString("answer", state.answer).putString("error", state.error).putLong("since", state.since)
            .putLong("last_event", state.lastEvent).putString("notice", state.notice).putLong("notice_at", state.noticeAt)
            .apply()
    }

    /** Current answer page; resets to 0 whenever the answer text changed. */
    fun page(ctx: Context, answer: String): Int {
        val p = prefs(ctx)
        return if (p.getInt("page_key", 0) == answer.hashCode()) p.getInt("page", 0).coerceAtLeast(0) else 0
    }

    fun setPage(ctx: Context, answer: String, page: Int) {
        prefs(ctx).edit().putInt("page_key", answer.hashCode()).putInt("page", page).apply()
    }

    fun tipDismissed(ctx: Context) = prefs(ctx).getBoolean("tip_dismissed", false)

    fun dismissTip(ctx: Context) { prefs(ctx).edit().putBoolean("tip_dismissed", true).apply() }

    /** Saves [state], redraws the widget (throttled while busy, the 1 s ticker catches up) and schedules the reset. */
    suspend fun save(ctx: Context, state: AskState) {
        write(ctx, state)
        if (state.phase != scheduledPhase) {
            scheduledPhase = state.phase
            schedule(ctx, state)
        }
        if (throttle.tryAcquire(System.currentTimeMillis(), force = !state.busy)) redraw(ctx)
    }

    suspend fun update(ctx: Context, change: (AskState) -> AskState): AskState =
        change(load(ctx)).also { save(ctx, it) }

    suspend fun redraw(ctx: Context) {
        throttle.tryAcquire(System.currentTimeMillis(), force = true)
        val m = GlanceAppWidgetManager(ctx)
        val now = System.currentTimeMillis()
        m.getGlanceIds(AskWidget::class.java).forEach { id -> updateAppWidgetState(ctx, id) { it[STAMP] = now } }
        AskWidget().updateAll(ctx)
    }

    private fun schedule(ctx: Context, state: AskState) {
        val wm = WorkManager.getInstance(ctx)
        val wait = state.expiresIn(System.currentTimeMillis())
        if (wait == null) {
            wm.cancelUniqueWork(TIDY)
        } else {
            wm.enqueueUniqueWork(TIDY, ExistingWorkPolicy.REPLACE, OneTimeWorkRequestBuilder<AskTidyWorker>().setInitialDelay(wait, TimeUnit.MILLISECONDS).build())
        }
    }

    private val throttle = UpdateThrottle()

    @Volatile private var scheduledPhase: AskPhase? = null

    private const val TIDY = "ask_widget_tidy"
}

class AskTidyWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        AskStore.save(applicationContext, AskStore.load(applicationContext))
        return Result.success()
    }
}
