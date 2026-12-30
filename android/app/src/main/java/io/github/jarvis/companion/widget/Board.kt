package io.github.jarvis.companion.widget

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.DayCards
import io.github.jarvis.companion.data.LiveStore
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.Roles
import io.github.jarvis.companion.data.Status
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.data.parseStatus
import io.github.jarvis.companion.ui.Sections
import io.github.jarvis.companion.ui.front.FrontController
import io.github.jarvis.companion.ui.front.FrontFacts
import io.github.jarvis.companion.ui.front.FrontLayout
import io.github.jarvis.companion.ui.front.FrontLine
import io.github.jarvis.companion.ui.front.FrontParse
import io.github.jarvis.companion.ui.front.FrontSource
import io.github.jarvis.companion.ui.front.FrontStore
import io.github.jarvis.companion.ui.front.FrontTiles
import io.github.jarvis.companion.ui.front.FrontUi
import io.github.jarvis.companion.ui.front.LineInput
import io.github.jarvis.companion.ui.front.SourceState
import io.github.jarvis.companion.ui.front.TileChoice
import io.github.jarvis.companion.ui.front.TileFace
import io.github.jarvis.companion.ui.front.TileInput
import kotlinx.coroutines.coroutineScope
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneId
import java.util.concurrent.TimeUnit

/** How the board fills one widget size. [rows]: tile ids, one or two per row. [sub]: room for the tiles' third line. [headDp], [lines]: his line. */
data class BoardPlan(val rows: List<List<String>>, val sub: Boolean, val orbDp: Int, val headDp: Int, val lines: Int)

/** What the board may show of private things ([WidgetPrivacy], two switches in the settings). */
data class BoardShow(val titles: Boolean = WidgetPrivacy.BOARD_TITLES_DEFAULT, val money: Boolean = WidgetPrivacy.BOARD_MONEY_DEFAULT)

/** Everything the "Jarvis board" draws. */
data class BoardFace(val line: String, val questions: Int, val tiles: Map<String, TileFace>)

/**
 * The "Jarvis board" is the front page as a widget: its tiles, their order and texts and Jarvis's line come from the
 * front page's own rules ([TileChoice], [FrontTiles], [FrontLine]). Here is only what a widget needs on top (pure).
 */
object BoardLogic {
    const val GAP = 7
    const val PAD = 10

    /** With less than this for a third row the tiles grow instead (a 4x4 board shows four, a taller one more). */
    private const val COMFORT = 115
    private const val TWO_COLUMNS = 220

    /** One line of his sentence (15 sp). */
    private const val LINE = 18

    /** What a tile needs: name, figure and, with [sub], the small line. */
    fun need(sub: Boolean, font: Float): Float = 14 + (18 + 27 + if (sub) 17 else 0) * font

    /** [tiles] are the front page's, in its order. */
    fun plan(width: Int, height: Int, font: Float, tiles: List<String>): BoardPlan {
        val orb = if (height < 90) 48 else 62
        val head = maxOf(orb, Math.ceil(2.0 * LINE * font).toInt())
        val free = height - 2f * PAD - head - GAP
        val columns = if (width < TWO_COLUMNS || font >= FrontLayout.ONE_COLUMN_FONT) 1 else 2
        fun fit(need: Float) = ((free + GAP) / (need + GAP)).toInt().coerceAtLeast(0)
        val small = 2 * (3 - columns) // rows of the normal board: 2 x 2, or four under each other
        val sub = fit(need(true, font)) >= minOf(small, fit(need(false, font)))
        val count = maxOf(minOf(fit(need(sub, font)), small), minOf(fit(need(sub, font)), fit(COMFORT * font)))
        // My day's news is Jarvis's line already, so its wide tile only comes with a row to spare
        val rows = if (count > small) { if (columns == 1) tiles.chunked(1) else FrontLayout.rows(tiles, font).map { it.tiles } }
        else (tiles - Sections.TODAY).ifEmpty { tiles }.chunked(columns)
        return BoardPlan(rows.take(count), sub, orb, head, (head / (LINE * font)).toInt())
    }

    /**
     * The saved figures as the front page's rules want them. A widget has no running request: figures of the last hour
     * count as answered, older ones as "could not be renewed", so that they show their time.
     */
    fun ui(facts: FrontFacts, savedAt: Map<FrontSource, Long>, failed: Boolean, now: Long): FrontUi = FrontUi(
        facts, savedAt,
        FrontSource.entries.mapNotNull { s ->
            val at = savedAt[s]
            when {
                at != null -> s to if (WidgetFormat.fresh(at, now)) SourceState.OK else SourceState.OFFLINE
                failed -> s to SourceState.OFFLINE
                else -> null // still on its way
            }
        }.toMap(),
    )

    fun face(ui: FrontUi, tiles: List<String>, questions: Int, leaveAt: LocalTime?, leaveFor: String, person: String, now: LocalDateTime, s: Strings, zone: ZoneId = ZoneId.systemDefault(), show: BoardShow = BoardShow()): BoardFace {
        val facts = if (show.titles) ui.facts else untitled(ui.facts, s.get(R.string.w_board_appointment))
        val home = ui.savedAt[FrontSource.HOME]?.let { Instant.ofEpochMilli(it).atZone(zone).toLocalDateTime() }
        val homeFresh = home != null && home.isAfter(now.minusMinutes(FrontTiles.OLD_MIN.toLong()))
        val input = TileInput(ui.copy(facts = facts), now, inbox = questions, zone = zone)
        return BoardFace(
            line = FrontLine.pick(LineInput(now, facts, questions, leaveAt, if (show.titles) leaveFor else "", homeFresh, person), s),
            questions = questions,
            tiles = allowed(tiles, show).associateWith { FrontTiles.face(it, input, s) },
        )
    }

    /** Without the money switch there is no Money tile at any size; the next tile takes its place and nothing is loaded for it. */
    fun allowed(tiles: List<String>, show: BoardShow): List<String> = if (show.money) tiles else tiles - Sections.MONEY

    /** Appointments keep their time and lose their title; to-dos, dinner and lists are not appointments and stay. */
    private fun untitled(f: FrontFacts, word: String): FrontFacts = f.copy(
        today = f.today?.let { d ->
            d.copy(
                items = d.items.map { i ->
                    when (i.kind) {
                        "event" -> i.copy(title = word, fullTitle = null)
                        "leave" -> i.copy(title = "", fullTitle = null)
                        else -> i
                    }
                },
                week = d.week?.map { if (it.kind == "event") it.copy(title = word) else it },
            )
        },
    )

    /**
     * A widget keeps showing its last picture. This is the next moment that picture would be wrong without any news: an
     * event starts, a leave-by begins or passes, the line's hours change, a day ends, or the figures get old.
     */
    fun nextChange(facts: FrontFacts, newest: LocalDateTime?, now: LocalDateTime): LocalDateTime {
        val date = now.toLocalDate()
        val day = facts.today?.takeIf { it.date == date.toString() }
        val times = buildList {
            day?.items.orEmpty().filter { !it.done }.mapNotNull { i -> i.time?.let(DayCards::localTime)?.let { i.kind to date.atTime(it) } }.forEach { (kind, at) ->
                add(at.plusMinutes(1))
                if (kind == "leave") add(at.minusMinutes(FrontLine.LEAVE_WINDOW_MIN - 1))
            }
            LINE_HOURS.forEach { add(date.atTime(it, 0)) }
            add(date.plusDays(1).atTime(0, 1))
            newest?.let { add(it.plusMinutes(WidgetFormat.STALE_MS / 60_000 + 1)) }
        }
        return maxOf(times.filter { it.isAfter(now) }.min(), now.plusMinutes(MIN_WAIT_MIN))
    }

    /** Hours at which the front page's line changes its mind (greetings, dinner, tomorrow, lights). */
    private val LINE_HOURS = listOf(5, 9, 11, 12, 17, 18, 21, 22)
    private const val MIN_WAIT_MIN = 5L
}

/** The board's data: the front page's own saved figures, its loader and its tile choice. */
object BoardData {
    private const val CLOCK = "widgets-clock"

    fun status(ctx: Context): Status? =
        OfflineCache.shared(ctx).getJson("status")?.let { runCatching { parseStatus(it) }.getOrNull() }

    /** The front page's tiles on this phone, in its order, as far as a home screen may show them. */
    fun tiles(ctx: Context, status: Status?): List<String> {
        FrontStore.init(ctx)
        val admin = Roles.isAdmin(status?.role)
        val shown = TileChoice.shown(FrontStore.tiles) { Sections.available(it, status?.features, hasDashboard = status != null, admin = admin) }
        return BoardLogic.allowed(shown, WidgetPrivacy.board(ctx))
    }

    private fun controller(ctx: Context, scope: kotlinx.coroutines.CoroutineScope, api: Api?) =
        FrontController(scope, OfflineCache.shared(ctx)) { path -> api?.rawFeed(path) }

    fun face(ctx: Context, tiles: List<String>, s: Strings): BoardFace {
        val now = LocalDateTime.now()
        val saved = controller(ctx, NeedsYou.scope, null).state.value
        val store = WidgetStore.get(ctx)
        val live = LiveStore.current(ctx)
        val leave = live?.let { Instant.ofEpochMilli(it.departAt).atZone(ZoneId.systemDefault()).toLocalDateTime() }?.takeIf { it.toLocalDate() == LocalDate.now() }
        return BoardLogic.face(
            BoardLogic.ui(saved.facts, saved.savedAt, store.error != null, System.currentTimeMillis()), tiles,
            NeedsYou.known(ctx).orEmpty().size, leave?.toLocalTime(), live?.title.orEmpty(), status(ctx)?.person.orEmpty(), now, s, show = WidgetPrivacy.board(ctx),
        )
    }

    /** Loads what is out of date, one request after the other, exactly like the front page; returns when done. */
    suspend fun refresh(ctx: Context, api: Api, force: Boolean) {
        val cache = OfflineCache.shared(ctx)
        val status = status(ctx) ?: runCatching { api.statusJson().also { cache.put("status", it) } }.getOrNull()?.let { status(ctx) } ?: return
        val wanted = FrontParse.wanted(tiles(ctx, status), status.features)
        coroutineScope { controller(ctx, this, api).refresh(wanted, force) }
    }

    /** Redraws the widgets when their picture would become wrong, also without a connection. No request is made for it. */
    fun scheduleClock(ctx: Context) {
        val saved = controller(ctx, NeedsYou.scope, null).state.value
        val zone = ZoneId.systemDefault()
        val now = LocalDateTime.now()
        val newest = WidgetStore.get(ctx).fetchedAt.takeIf { it > 0 }?.let { Instant.ofEpochMilli(it).atZone(zone).toLocalDateTime() }
        val wait = Duration.between(now, BoardLogic.nextChange(saved.facts, newest, now)).toMillis()
        val req = OneTimeWorkRequestBuilder<WidgetClockWorker>().setInitialDelay(wait, TimeUnit.MILLISECONDS).build()
        WorkManager.getInstance(ctx).enqueueUniqueWork(CLOCK, ExistingWorkPolicy.REPLACE, req)
    }

    /** The front page has new figures or tiles. */
    suspend fun redraw(ctx: Context) {
        runCatching { BoardWidget().redrawPlaced(ctx) }
    }

    fun cancelClock(ctx: Context) = WorkManager.getInstance(ctx).cancelUniqueWork(CLOCK)
}

/** See [BoardData.scheduleClock]. */
class WidgetClockWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        WidgetWork.redraw(applicationContext)
        if (WidgetWork.anyPlaced(applicationContext)) BoardData.scheduleClock(applicationContext)
        return Result.success()
    }
}
