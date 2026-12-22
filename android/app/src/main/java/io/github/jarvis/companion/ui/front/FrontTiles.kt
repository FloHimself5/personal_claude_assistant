package io.github.jarvis.companion.ui.front

import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.DayCards
import io.github.jarvis.companion.data.MoneyFormat
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.data.TodayData
import io.github.jarvis.companion.data.TodayItem
import io.github.jarvis.companion.data.TrainingHomeLogic
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.Sections
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneId

/**
 * What one tile says under its name: the figure ([big]), a short line ([sub]) and, on My day, up to two open things
 * ([lines]). [lit]: something is running or switched on (accent edge; the words say it too).
 */
data class TileFace(val big: String? = null, val sub: String? = null, val lines: List<String> = emptyList(), val lit: Boolean = false)

/** What the tiles need besides the server's figures. */
data class TileInput(
    val ui: FrontUi,
    val now: LocalDateTime,
    /** The workout running on this phone: its title ("" = without a name), null when none runs. */
    val workout: String? = null,
    /** Open items of the inbox. */
    val inbox: Int = 0,
    val zone: ZoneId = ZoneId.systemDefault(),
)

/** Pure rules for the tiles' texts (unit tested). Counts and own words only: never a mail's sender, subject or text. */
object FrontTiles {
    /** A figure this old, that could not be renewed, shows when it was true. */
    const val OLD_MIN = 10

    /** While the answer is still on its way only a much older figure says so (no flicker at every start). */
    const val OLD_WAITING_MIN = 120

    fun face(tile: String, i: TileInput, s: Strings): TileFace {
        val f = i.ui.facts
        val face = when (tile) {
            Sections.TODAY -> f.today?.takeIf { it.date == i.now.toLocalDate().toString() }?.let { today(it, i.now, s) }
            MorePage.KITCHEN -> f.shopping?.let { TileFace("$it", s.get(R.string.front_kitchen_sub)) }
            Sections.POST -> f.replies?.let { TileFace("$it", s.get(if (it == 1) R.string.front_post_one else R.string.front_post_many)) }
            Sections.HOME -> f.lit?.let {
                if (it.isEmpty()) TileFace(s.get(R.string.front_home_off), s.get(R.string.front_home_off_sub))
                else TileFace(s.get(R.string.front_home_on, it.size), it.joinToString(", "), lit = true)
            }
            Sections.TRAINING -> when {
                i.workout != null -> TileFace(s.get(R.string.front_training_running), i.workout.ifBlank { null }, lit = true)
                f.training == null -> null
                f.training.next.isBlank() -> TileFace(sub = s.get(R.string.front_training_none))
                else -> TileFace(f.training.next, lastDone(f.training.lastDone, i.now.toLocalDate(), s))
            }
            Sections.MONEY -> f.money?.let { money(it, s) }
            MorePage.LISTS -> f.lists?.let {
                if (it.isEmpty()) TileFace("0", s.get(R.string.front_lists_none)) else TileFace("${it.size}", it.joinToString(", "))
            }
            Sections.INBOX -> TileFace("${i.inbox}", s.get(R.string.front_inbox_sub))
            else -> return Sections.detailRes(tile)?.let { TileFace(sub = s.get(it)) } ?: TileFace()
        }
        val source = FrontParse.sources(tile).firstOrNull()
        if (source == null || (tile == Sections.TRAINING && i.workout != null)) return face ?: TileFace()
        val state = i.ui.states[source]
        if (face == null) return TileFace(
            sub = s.get(
                when (state) {
                    SourceState.OFFLINE -> R.string.front_no_data
                    SourceState.MISSING -> R.string.front_not_set_up
                    // answered, but nothing to show (My day of yesterday until the new one is there)
                    else -> R.string.front_loading
                },
            ),
        )
        if (state == SourceState.OK) return face
        return asOf(i.ui.savedAt[source], i.now, i.zone, s, if (state == null) OLD_WAITING_MIN else OLD_MIN)?.let { face.copy(sub = it) } ?: face
    }

    /** "as of 14:32" / "as of 3.12." for a figure that is [oldMin] minutes old or older; null for a fresher one. */
    fun asOf(savedAt: Long?, now: LocalDateTime, zone: ZoneId, s: Strings, oldMin: Int = OLD_MIN): String? {
        val at = Instant.ofEpochMilli(savedAt ?: return null).atZone(zone).toLocalDateTime()
        if (at.isAfter(now.minusMinutes(oldMin.toLong()))) return null
        val text = if (at.toLocalDate() == now.toLocalDate()) hm(at.toLocalTime()) else "${at.dayOfMonth}.${at.monthValue}."
        return s.get(R.string.front_as_of, text)
    }

    /** My day: the next event with its time, beside it the first two open things of today. */
    private fun today(d: TodayData, now: LocalDateTime, s: Strings): TileFace {
        val todos = (d.focus.filterNot { it.done || it.slipped }.map { it.text } + d.items.filter { it.kind == "todo" && !it.done }.map { it.title })
            .map(DayCards::clean).distinct().take(2)
        val next = nextEvent(d, now.toLocalTime())
        val allDay = d.items.firstOrNull { it.kind == "event" && it.time == null && !it.done }
        return when {
            next != null -> TileFace(next.clock, DayCards.clean(next.title), todos)
            allDay != null -> TileFace(s.get(R.string.md_today), DayCards.clean(allDay.title), todos)
            else -> TileFace(s.get(R.string.front_day_free), s.get(R.string.front_day_free_sub), todos)
        }
    }

    /** The next event of today still ahead, else the one going on now. */
    fun nextEvent(d: TodayData, now: LocalTime): TodayItem? {
        val timed = d.items.filter { it.kind == "event" && !it.done && it.time != null }
        return timed.firstOrNull { x -> DayCards.localTime(x.time!!)?.let { !it.isBefore(now) } == true } ?: timed.lastOrNull()
    }

    private fun lastDone(iso: String?, today: LocalDate, s: Strings): String = when (val days = TrainingHomeLogic.daysSince(iso, today)) {
        null -> s.get(R.string.front_training_never)
        0 -> s.get(R.string.front_training_today)
        1 -> s.get(R.string.front_training_yesterday)
        else -> s.get(R.string.front_training_days, days)
    }

    private fun money(m: MoneyFact, s: Strings): TileFace {
        val amount = MoneyFormat.cents(kotlin.math.abs(m.cents), m.currency)
        return when {
            m.cents == 0L -> TileFace(amount, s.get(R.string.front_money_even))
            m.cents > 0 -> TileFace("+$amount", if (m.partner.isBlank()) s.get(R.string.front_money_owed) else s.get(R.string.front_money_from, m.partner))
            else -> TileFace("−$amount", if (m.partner.isBlank()) s.get(R.string.front_money_owe) else s.get(R.string.front_money_to, m.partner))
        }
    }

    fun hm(t: LocalTime): String = "%02d:%02d".format(t.hour, t.minute)
}
