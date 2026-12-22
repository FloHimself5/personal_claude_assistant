package io.github.jarvis.companion.ui.front

import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.DayCards
import io.github.jarvis.companion.data.DayWeather
import io.github.jarvis.companion.data.NowStrip
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.data.TodayData
import java.time.LocalDateTime
import java.time.LocalTime

/** What Jarvis's sentence can be made of; all of it is data the app already has. */
data class LineInput(
    val now: LocalDateTime,
    val facts: FrontFacts,
    /** Open questions of his that wait for an answer. */
    val questions: Int = 0,
    /** The live leave-by, when one is being tracked: when and for what. */
    val leaveAt: LocalTime? = null,
    val leaveFor: String = "",
    /** The figures of the house are from the last few minutes (an old "light on" would be a false alarm). */
    val homeFresh: Boolean = false,
    /** The user's name for the greeting, "" when unknown. */
    val person: String = "",
)

/** Picks the one sentence next to the orb: the most pressing true thing, else a greeting. No model call, nothing made up. */
object FrontLine {
    /** A leave-by counts from this many minutes before. */
    const val LEAVE_WINDOW_MIN = 90L

    fun pick(i: LineInput, s: Strings): String {
        val time = i.now.toLocalTime()
        val day = i.facts.today?.takeIf { it.date == i.now.toLocalDate().toString() } // yesterday's copy says nothing about today
        if (i.questions > 0) return if (i.questions == 1) s.get(R.string.front_line_question) else s.get(R.string.front_line_questions, i.questions)
        leave(i, day, time)?.let { (at, what) ->
            return if (what.isBlank()) s.get(R.string.front_line_leave, FrontTiles.hm(at)) else s.get(R.string.front_line_leave_for, FrontTiles.hm(at), what)
        }
        val dinner = dinner(i, day, time)
        if (dinner != null && dinner.missing.isNotEmpty()) return s.get(R.string.front_line_dinner, dinner.title) + " " + missing(dinner.missing, s)
        day?.let { FrontTiles.nextEvent(it, time) }?.takeIf { e -> DayCards.localTime(e.time!!)?.isAfter(time) == true }?.let {
            return s.get(R.string.front_line_event, it.clock, DayCards.clean(it.title))
        }
        if (dinner != null) return s.get(R.string.front_line_dinner, dinner.title)
        if (i.homeFresh && time.hour >= 22 && !i.facts.lit.isNullOrEmpty()) return s.get(R.string.front_line_lights, i.facts.lit.joinToString(", "))
        if (time.hour >= 18) day?.week.orEmpty().firstOrNull { it.date == i.now.toLocalDate().plusDays(1).toString() && it.kind == "event" && it.time != null }?.let {
            return s.get(R.string.front_line_tomorrow, it.time!!, DayCards.clean(it.title))
        }
        day?.focus?.firstOrNull { !it.done && !it.slipped }?.let { return s.get(R.string.front_line_todo, DayCards.clean(it.text)) }
        return NowStrip.greeting(time.hour, i.person, s) + "."
    }

    private fun leave(i: LineInput, day: TodayData?, now: LocalTime): Pair<LocalTime, String>? {
        val until = now.plusMinutes(LEAVE_WINDOW_MIN)
        fun soon(t: LocalTime) = !t.isBefore(now) && (t.isBefore(until) || until.isBefore(now)) // the window may end after midnight
        i.leaveAt?.takeIf(::soon)?.let { return it to DayCards.clean(i.leaveFor) }
        return day?.items.orEmpty().filter { it.kind == "leave" && !it.done && it.time != null }
            .firstNotNullOfOrNull { x -> DayCards.localTime(x.time!!)?.takeIf(::soon)?.let { it to DayCards.clean(x.title) } }
    }

    /** Tonight's dinner while it is still ahead: the plan's (with what is missing), else the row of My day. */
    private fun dinner(i: LineInput, day: TodayData?, now: LocalTime): MealFact? {
        if (now.hour !in 9..20) return null
        i.facts.meal?.takeIf { it.date == i.now.toLocalDate().toString() }?.let { return it }
        return day?.items?.firstOrNull { it.kind == "meal" && !it.done }?.let { MealFact(day.date, DayCards.clean(it.title), emptyList()) }
    }

    private fun missing(names: List<String>, s: Strings): String = when (names.size) {
        1 -> s.get(R.string.front_line_missing_one, names[0])
        2 -> s.get(R.string.front_line_missing_two, names[0], names[1])
        else -> s.get(R.string.front_line_missing_many, names.size)
    }

    /** "up to 7°, dry" / "up to 7°, 60% rain" for the header; null without a forecast for today. */
    fun weather(w: DayWeather?, s: Strings): String? = w?.let {
        val rain = it.rainPct
        when {
            rain == null -> s.get(R.string.front_weather, it.max)
            rain < DRY_BELOW -> s.get(R.string.front_weather_dry, it.max)
            else -> s.get(R.string.front_weather_rain, it.max, rain)
        }
    }

    /** Below this chance of rain the day counts as dry. */
    const val DRY_BELOW = 20
}
