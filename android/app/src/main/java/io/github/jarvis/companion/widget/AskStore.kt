package io.github.jarvis.companion.widget

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.jarvis.companion.data.Button
import io.github.jarvis.companion.ui.appStrings
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/** What widgets may show: a home screen is easily read by others. Stays on this phone. */
object WidgetPrivacy {
    /** The board starts with appointment titles and without money; each has its own switch in the settings. */
    const val BOARD_TITLES_DEFAULT = true
    const val BOARD_MONEY_DEFAULT = false

    private fun prefs(ctx: Context) = ctx.applicationContext.getSharedPreferences("widget_privacy", Context.MODE_PRIVATE)

    /** "Show message text on widgets", off by default. */
    fun showText(ctx: Context): Boolean = prefs(ctx).getBoolean("show_text", false)

    fun setShowText(ctx: Context, on: Boolean) {
        prefs(ctx).edit().putBoolean("show_text", on).apply()
        WidgetRefresh.all(ctx)
    }

    fun board(ctx: Context) = BoardShow(
        titles = prefs(ctx).getBoolean("board_titles", BOARD_TITLES_DEFAULT),
        money = prefs(ctx).getBoolean("board_money", BOARD_MONEY_DEFAULT),
    )

    fun setBoard(ctx: Context, show: BoardShow) {
        prefs(ctx).edit().putBoolean("board_titles", show.titles).putBoolean("board_money", show.money).apply()
        WidgetRefresh.all(ctx)
        if (show.money) WidgetWork.refreshNow(ctx, force = false) // its figure was not loaded so far
    }
}

/** Persists the [AskState] (service, widgets, assistant and Talk overlay share it) and redraws the widgets. */
object AskStore {
    private val _live = MutableStateFlow<AskState?>(null)

    /** The state as it changes, for the overlay (null until something was written in this process). */
    val live: StateFlow<AskState?> = _live

    /** Microphone level 0..1 while recording. */
    val level = MutableStateFlow(0f)

    private fun prefs(ctx: Context) = ctx.applicationContext.getSharedPreferences("ask_widget", Context.MODE_PRIVATE)

    fun load(ctx: Context, now: Long = System.currentTimeMillis()): AskState {
        val p = prefs(ctx)
        val phase = runCatching { AskPhase.valueOf(p.getString("phase", null) ?: "IDLE") }.getOrDefault(AskPhase.IDLE)
        return AskState(
            phase, p.getString("transcript", "").orEmpty(), p.getString("answer", "").orEmpty(),
            p.getString("error", null)?.let { e -> AskError.entries.firstOrNull { it.name == e } }, p.getLong("since", 0L),
            p.getLong("last_event", 0L), p.getBoolean("busy_notice", false), p.getLong("notice_at", 0L),
            decodeChoice(p.getString("choice", null)),
        ).tidied(now)
    }

    private fun encodeChoice(c: AskChoice?): String? = c?.let {
        JSONObject().put("id", it.messageId).put("blocking", it.blocking)
            .put("buttons", JSONArray(it.buttons.map { b -> JSONObject().put("label", b.label).put("action", b.actionId) })).toString()
    }

    private fun decodeChoice(raw: String?): AskChoice? = raw?.let {
        runCatching {
            val o = JSONObject(it)
            val a = o.getJSONArray("buttons")
            AskChoice(o.getString("id"), (0 until a.length()).map { i -> a.getJSONObject(i).let { b -> Button(b.getString("label"), b.getString("action"), "") } }, o.optBoolean("blocking"))
        }.getOrNull()
    }

    /** Persists [state] right away (no suspend, safe in a dying service). */
    @Synchronized
    fun write(ctx: Context, state: AskState) {
        prefs(ctx).edit()
            .putString("phase", state.phase.name).putString("transcript", state.transcript)
            .putString("answer", state.answer).putString("error", state.error?.name).putLong("since", state.since)
            .putLong("last_event", state.lastEvent).putBoolean("busy_notice", state.busyNotice).putLong("notice_at", state.noticeAt)
            .putString("choice", encodeChoice(state.choice))
            .apply()
        _live.value = state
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

    /** Saves [state], redraws the widgets if they look different now, and schedules the reset. */
    suspend fun save(ctx: Context, state: AskState) {
        write(ctx, state)
        settle(ctx, state)
    }

    private suspend fun settle(ctx: Context, state: AskState) {
        if (state.phase != scheduledPhase) {
            scheduledPhase = state.phase
            schedule(ctx, state)
        }
        val face = TalkFace.of(state, WidgetPrivacy.showText(ctx), ctx.appStrings())
        if (face != drawn) redraw(ctx)
        drawn = face
    }

    suspend fun update(ctx: Context, change: (AskState) -> AskState): AskState =
        synchronized(this) { change(load(ctx)).also { write(ctx, it) } }.also { settle(ctx, it) }

    suspend fun redraw(ctx: Context) {
        drawn = null
        AskWidget().redrawPlaced(ctx)
        TalkOrbWidget().redrawPlaced(ctx)
        BoardWidget().redrawPlaced(ctx)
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

    @Volatile private var drawn: TalkFace? = null

    @Volatile private var scheduledPhase: AskPhase? = null

    private const val TIDY = "ask_widget_tidy"
}

class AskTidyWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        AskStore.save(applicationContext, AskStore.load(applicationContext))
        return Result.success()
    }
}
