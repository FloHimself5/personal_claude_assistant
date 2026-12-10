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
        ).tidied(now)
    }

    /** Saves [state], redraws the widget and schedules the reset to "Ask Jarvis anything…". */
    suspend fun save(ctx: Context, state: AskState) {
        prefs(ctx).edit()
            .putString("phase", state.phase.name).putString("transcript", state.transcript)
            .putString("answer", state.answer).putString("error", state.error).putLong("since", state.since)
            .apply()
        schedule(ctx, state)
        redraw(ctx)
    }

    suspend fun update(ctx: Context, change: (AskState) -> AskState): AskState =
        change(load(ctx)).also { save(ctx, it) }

    suspend fun redraw(ctx: Context) {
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

    private const val TIDY = "ask_widget_tidy"
}

class AskTidyWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        AskStore.save(applicationContext, AskStore.load(applicationContext))
        return Result.success()
    }
}
