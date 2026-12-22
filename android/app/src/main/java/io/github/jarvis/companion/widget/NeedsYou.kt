package io.github.jarvis.companion.widget

import android.content.Context
import android.util.Log
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.InboxItem
import io.github.jarvis.companion.data.InboxLogic
import io.github.jarvis.companion.data.LiveJob
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.notify.NotifyRules
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/** One thing Jarvis waits for, as the widget keeps it. */
data class OpenQuestion(val id: String, val title: String)

/** What the "Needs you" widget draws. [title] is only filled when the owner allowed text on widgets. */
data class NeedsFace(val headline: String, val title: String?, val more: String?, val waiting: Boolean)

/** [below]: buttons under the text, else beside it. [later]: room for the second button. */
data class NeedsLook(val below: Boolean, val later: Boolean, val titleLines: Int)

/** Rules of the "Needs you" widget (pure, unit tested). */
object NeedsYouLogic {
    const val LATER_MS = 60 * 60_000L

    /** Exactly the questions the front page's orb counts: they can be answered on the spot; no information, no chores. */
    fun waiting(items: List<InboxItem>): List<InboxItem> = io.github.jarvis.companion.ui.front.TalkLogic.questions(items)

    fun encode(items: List<InboxItem>): String =
        JSONObject().put("items", JSONArray(waiting(items).map { JSONObject().put("id", it.id).put("title", it.title) })).toString()

    fun decode(raw: String?): List<OpenQuestion>? = raw?.let {
        runCatching {
            val a = JSONObject(it).getJSONArray("items")
            (0 until a.length()).map { i -> a.getJSONObject(i).let { o -> OpenQuestion(o.getString("id"), o.optString("title")) } }
        }.getOrNull()
    }

    /** Without the ones put off with "Later"; [later] is id → the time they come back. */
    fun visible(all: List<OpenQuestion>, later: Map<String, Long>, now: Long): List<OpenQuestion> = all.filter { (later[it.id] ?: 0) <= now }

    /** "Later": everything shown right now rests for an hour. A question that arrives meanwhile still shows up. */
    fun putOff(all: List<OpenQuestion>, later: Map<String, Long>, now: Long): Map<String, Long> =
        later.filterValues { it > now } + visible(all, later, now).associate { it.id to now + LATER_MS }

    /** Buttons (48 dp) go under the text where both fit; one row high they stand beside it. */
    fun look(width: Int, height: Int, font: Float, title: Boolean): NeedsLook {
        val room = height - 16 - 52 - if (title) 32 * font else 0f // headline and "+2 more" next to the question
        val below = room >= 21 * font
        return NeedsLook(below, later = below || width >= 300, titleLines = if (below) (room / (20 * font)).toInt().coerceIn(1, 4) else 1)
    }

    /** When the first resting question comes back; null when none rests. */
    fun nextReturn(all: List<OpenQuestion>, later: Map<String, Long>, now: Long): Long? = all.mapNotNull { later[it.id] }.filter { it > now }.minOrNull()

    fun face(all: List<OpenQuestion>?, later: Map<String, Long>, showText: Boolean, now: Long, s: Strings, zone: ZoneId = ZoneId.systemDefault()): NeedsFace {
        if (all == null) return NeedsFace(s.get(R.string.w_load), null, null, waiting = false)
        val open = visible(all, later, now)
        if (open.isEmpty()) {
            val back = nextReturn(all, later, now)?.let { Instant.ofEpochMilli(it).atZone(zone).format(DateTimeFormatter.ofPattern("HH:mm")) }
            return NeedsFace(back?.let { s.get(R.string.needs_later_until, it) } ?: s.get(R.string.needs_none), null, null, waiting = false)
        }
        val count = if (open.size == 1) s.get(R.string.needs_one) else s.get(R.string.needs_many, open.size)
        val title = open.first().title.trim().takeIf { showText && it.isNotEmpty() }
        return NeedsFace(
            headline = if (title == null) count else s.get(R.string.needs_asks),
            title = title,
            more = if (title != null && open.size > 1) s.get(R.string.w_more, open.size - 1) else null,
            waiting = true,
        )
    }

    /** A chat event after which the list may look different: a card with a question or buttons arrived, or was answered. */
    fun concerns(m: Message): Boolean = !m.isUser && !NotifyRules.streaming(m) &&
        (m.notice.kind == "needs_you" || m.notice.inboxId.isNotBlank() || m.actions.isNotEmpty() || m.card?.buttons.orEmpty().isNotEmpty())

    /** A sub-agent started or stopped waiting. */
    fun concerns(job: LiveJob, known: List<OpenQuestion>): Boolean = job.needsYou != known.any { it.id == "job:${job.id}" }
}

/**
 * The open questions on the home screen. No polling of its own: the list arrives with the live connection's events
 * ([onMessage], [onJob]), with the app's inbox ([show]), and with the normal 15-minute widget refresh.
 */
object NeedsYou {
    const val FEED = "needs_you"
    private const val WAKE = "needs-you-wake"

    /** Outlives the sheet: an answer on its way is finished even when the sheet is closed. */
    internal val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val pending = AtomicBoolean(false)

    private fun prefs(ctx: Context) = ctx.applicationContext.getSharedPreferences("needs_you", Context.MODE_PRIVATE)

    fun known(ctx: Context): List<OpenQuestion>? = NeedsYouLogic.decode(WidgetStore.get(ctx).feed(FEED))

    fun laterMap(ctx: Context): Map<String, Long> = runCatching {
        val o = JSONObject(prefs(ctx).getString("later", null) ?: "{}")
        o.keys().asSequence().associateWith { o.getLong(it) }
    }.getOrDefault(emptyMap())

    /** The feed of [WidgetRefreshWorker]: `GET /inbox`, reduced to ids and titles. */
    suspend fun fetch(api: Api): String = NeedsYouLogic.encode(InboxLogic.parse(JSONObject(api.rawFeed("/inbox"))))

    /** The app (or the sheet) just loaded or changed the inbox: the widget follows at once. */
    fun show(ctx: Context, items: List<InboxItem>) {
        val app = ctx.applicationContext
        scope.launch {
            val store = WidgetStore.get(app)
            val next = NeedsYouLogic.encode(items)
            val same = next == store.feed(FEED) && WidgetFormat.fresh(store.feedAt(FEED), System.currentTimeMillis())
            store.saveFeed(FEED, next)
            if (!same) redraw(app)
        }
    }

    fun onMessage(ctx: Context, m: Message) {
        if (NeedsYouLogic.concerns(m)) refreshSoon(ctx)
    }

    fun onJob(ctx: Context, job: LiveJob) {
        if (NeedsYouLogic.concerns(job, known(ctx).orEmpty())) refreshSoon(ctx)
    }

    /** One look at the inbox a second from now, however many events arrive until then. */
    private fun refreshSoon(ctx: Context) {
        val app = ctx.applicationContext
        if (!pending.compareAndSet(false, true)) return
        scope.launch {
            delay(1_000)
            pending.set(false)
            if (!wanted(WidgetWork.placed(app))) return@launch
            val api = Uploader.api(app) ?: return@launch
            try {
                WidgetStore.get(app).saveFeed(FEED, fetch(api))
                redraw(app)
            } catch (e: Exception) {
                Log.i("JarvisWidgets", "inbox refresh failed: $e")
                WidgetWork.refreshSoon(app)
            }
        }
    }

    /** "Later" on the widget. Only this widget rests; the inbox and its notifications stay as they are. */
    suspend fun later(ctx: Context) {
        val now = System.currentTimeMillis()
        val next = NeedsYouLogic.putOff(known(ctx).orEmpty(), laterMap(ctx), now)
        prefs(ctx).edit().putString("later", JSONObject(next).toString()).apply()
        wakeAtNext(ctx, now)
        redraw(ctx)
    }

    internal fun wakeAtNext(ctx: Context, now: Long = System.currentTimeMillis()) {
        val at = NeedsYouLogic.nextReturn(known(ctx).orEmpty(), laterMap(ctx), now) ?: return
        val req = OneTimeWorkRequestBuilder<NeedsYouWakeWorker>().setInitialDelay(at - now + 500, TimeUnit.MILLISECONDS).build()
        WorkManager.getInstance(ctx).enqueueUniqueWork(WAKE, ExistingWorkPolicy.APPEND_OR_REPLACE, req)
    }

    /** The widgets that show the questions or their number. */
    fun wanted(placed: Set<Class<*>>): Boolean = NeedsYouWidget::class.java in placed || BoardWidget::class.java in placed

    suspend fun redraw(ctx: Context) {
        NeedsYouWidget().redrawPlaced(ctx)
        BoardWidget().redrawPlaced(ctx)
    }
}

/** The hour of "Later" is over: the question shows again (from what the phone knows, no connection needed). */
class NeedsYouWakeWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        NeedsYou.redraw(applicationContext)
        NeedsYou.wakeAtNext(applicationContext)
        return Result.success()
    }
}
