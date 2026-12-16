package io.github.jarvis.companion.data

import io.github.jarvis.companion.R
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.temporal.ChronoUnit

/** The "My day" tab's mode, by the clock: morning until 11:00, evening from 18:00, day in between. */
enum class DayMode { MORNING, DAY, EVENING }

/**
 * A small card of the "My day" grid. [key] is stored in the hidden set; [hideable] cards can be switched off in
 * "Customize". [label] is the small mono header on the card.
 */
enum class CardKind(val key: String, val hideable: Boolean, val label: Int) {
    WEATHER("weather", true, R.string.md_card_weather),
    LEAVE("leave", false, R.string.md_card_leave),
    AGENDA("agenda", false, R.string.md_card_agenda),
    TODOS("todos", false, R.string.md_card_todos),
    DINNER("dinner", true, R.string.md_card_dinner),
    JARVIS("jarvis", false, R.string.md_card_jarvis),
    LEARN("learn", true, R.string.md_card_learn),
    US("us", true, R.string.md_card_us),
    MONEY("money", true, R.string.md_card_money),
    HEALTH("health", true, R.string.md_card_health),
    PAPERWORK("paperwork", true, R.string.md_card_paperwork),
    DID("did", true, R.string.md_card_did),
    BIRTHDAYS("birthdays", true, R.string.md_card_birthdays),
    ROUTINES("routines", true, R.string.md_card_routines),
    TONIGHT("tonight", false, R.string.md_card_tonight),
    TOMORROW("tomorrow", false, R.string.md_card_tomorrow),
    DONE("done", false, R.string.md_card_done),
    SHUTDOWN("shutdown", false, R.string.md_card_shutdown),
}

/** One card: a big [value] (a number or a word) and one [line] below; [alert] tints it (something waits on you); [sub] = an optional small extra line. */
data class DayCard(val kind: CardKind, val value: String, val line: String, val alert: Boolean = false, val sub: String? = null,
    /** The focus todos of the To-dos card (tickable) and "and N more". */
    val focus: List<TodoRow> = emptyList(), val more: Int = 0,
    /** goTo name of the Inbox (item) this card links to instead of repeating it ("inbox" or "inbox:<id>"), null for none. */
    val link: String? = null,
)

/** Everything the cards are made from; all optional, a missing source just means fewer cards. */
data class DayInput(
    val now: LocalDateTime,
    val items: List<TodayItem> = emptyList(),
    val week: List<WeekItem>? = null,
    val weather: DayWeather? = null,
    /** The phone's live leave-by (wins over the server's leave rows) and what it is for. */
    val liveLeaveAt: LocalTime? = null,
    val liveLeaveTitle: String? = null,
    val jobsRunning: Int = 0,
    val jobsWaiting: Int = 0,
    val learnDue: Int = 0,
    /** The streak when it is at risk today, else null. */
    val learnStreakAtRisk: Int? = null,
    val money: MoneySummary? = null,
    /** Sleep + steps for the Health card (null when health is off or not loaded). */
    val health: HealthSummary? = null,
    /** Coarse presence of the partner (Us card line); null when the us feature is off. */
    val presence: PresenceInfo? = null,
    /** Autonomous actions of the last 24 h and asks waiting (the "Jarvis did" card shows when the first is above 0). */
    val didCount: Int = 0,
    val didPending: Int = 0,
    /** Focus top 3 todos and the number of other open ones (from `/today`); empty = the card counts the todo items. */
    val focus: List<TodoRow> = emptyList(),
    val moreTodos: Int = 0,
    /** The server's slipped count (separate section); null = compute from the rows (overdue more than 3 days). */
    val slipped: Int? = null,
)

object DayCards {
    const val MAX = 7
    const val URGENT_LEAVE_MIN = 60

    val HIDEABLE = CardKind.entries.filter { it.hideable }

    fun mode(t: LocalTime): DayMode = when {
        t.hour < 11 -> DayMode.MORNING
        t.hour >= 18 -> DayMode.EVENING
        else -> DayMode.DAY
    }

    /** Card order per mode; kinds not listed never show in that mode. */
    val ORDER: Map<DayMode, List<CardKind>> = mapOf(
        DayMode.MORNING to listOf(
            CardKind.WEATHER, CardKind.LEAVE, CardKind.AGENDA, CardKind.TODOS, CardKind.JARVIS, CardKind.DID, CardKind.PAPERWORK,
            CardKind.BIRTHDAYS, CardKind.DINNER, CardKind.LEARN, CardKind.US, CardKind.ROUTINES, CardKind.HEALTH, CardKind.MONEY,
        ),
        DayMode.DAY to listOf(
            CardKind.LEAVE, CardKind.AGENDA, CardKind.TODOS, CardKind.JARVIS, CardKind.DID, CardKind.DINNER, CardKind.PAPERWORK,
            CardKind.LEARN, CardKind.BIRTHDAYS, CardKind.US, CardKind.WEATHER, CardKind.ROUTINES, CardKind.HEALTH, CardKind.MONEY,
        ),
        DayMode.EVENING to listOf(
            CardKind.LEAVE, CardKind.TONIGHT, CardKind.TOMORROW, CardKind.DONE, CardKind.SHUTDOWN, CardKind.JARVIS, CardKind.DID,
            CardKind.LEARN, CardKind.BIRTHDAYS, CardKind.US, CardKind.PAPERWORK, CardKind.HEALTH, CardKind.MONEY, CardKind.ROUTINES,
        ),
    )

    /**
     * The cards to show: the mode's order, without hidden ones and those with nothing to say, at most [MAX]. A leave-by
     * within [URGENT_LEAVE_MIN] minutes goes first in any mode.
     */
    fun select(cards: Map<CardKind, DayCard>, mode: DayMode, hidden: Set<String>): List<DayCard> {
        val order = ORDER.getValue(mode).filter { !(it.hideable && it.key in hidden) }
        val urgent = cards[CardKind.LEAVE]?.alert == true
        val ranked = if (urgent) listOf(CardKind.LEAVE) + (order - CardKind.LEAVE) else order
        return ranked.mapNotNull { cards[it] }.take(MAX)
    }

    /** The grid rows: two small cards side by side; the To-dos card with its focus list takes a whole row. */
    fun rows(cards: List<DayCard>): List<List<DayCard>> {
        val rows = mutableListOf<List<DayCard>>()
        var pending: DayCard? = null
        for (c in cards) {
            if (c.focus.isNotEmpty()) {
                pending?.let { rows += listOf(it) }
                pending = null
                rows += listOf(c)
            } else if (pending == null) pending = c
            else { rows += listOf(pending, c); pending = null }
        }
        pending?.let { rows += listOf(it) }
        return rows
    }

    fun cards(input: DayInput, hidden: Set<String>, s: Strings): List<DayCard> =
        select(build(input, s), mode(input.now.toLocalTime()), hidden)

    /** Every card that has something to say right now (mode and hidden set aside). */
    fun build(i: DayInput, s: Strings): Map<CardKind, DayCard> {
        val now = i.now.toLocalTime()
        val today = i.now.toLocalDate()
        val out = mutableMapOf<CardKind, DayCard>()
        fun put(c: DayCard?) { if (c != null) out[c.kind] = c }
        val open = i.items.filter { !it.done }

        i.weather?.let { w ->
            val line = if (w.rainPct != null) s.get(R.string.md_weather_line, w.min, w.rainPct) else s.get(R.string.md_weather_low, w.min)
            put(DayCard(CardKind.WEATHER, s.get(R.string.md_degrees, w.max), line))
        }
        put(leave(i, now, s))

        val events = open.filter { it.kind == "event" }
        val nextTimed = events.firstOrNull { it.time != null }
        if (nextTimed != null) {
            val more = events.size - 1
            put(DayCard(CardKind.AGENDA, nextTimed.clock, if (more > 0) s.get(R.string.md_more, clean(nextTimed.title), more) else clean(nextTimed.title)))
        } else if (events.isNotEmpty()) {
            put(DayCard(CardKind.AGENDA, s.get(R.string.md_all_day), events.joinToString(" · ") { clean(it.title) }))
        }

        val allTodos = open.filter { it.kind == "todo" }
        // slipped todos (overdue > 3 days) are a count, not rows: the server's section, else computed from the rows
        val slippedN = i.slipped ?: maxOf(TodosLogic.slippedFromDetails(allTodos.map { it.detail }, today), i.focus.count { it.slipped })
        val todos = if (i.slipped == null) allTodos.filterNot { TodosLogic.slippedDetail(it.detail, today) } else allTodos
        val focus = i.focus.filterNot { it.slipped }
        val slipSub = if (slippedN > 0) s.get(R.string.md_todos_slipped, slippedN) else null
        if (focus.isNotEmpty()) {
            val overdue = focus.count { it.overdue }
            put(DayCard(CardKind.TODOS, "${focus.size + i.moreTodos}", clean(focus.first().text), overdue > 0, sub = slipSub, focus = focus, more = i.moreTodos))
        } else if (todos.isEmpty() && slippedN > 0) {
            put(DayCard(CardKind.TODOS, "$slippedN", s.get(R.string.md_todos_slipped, slippedN)))
        } else if (todos.isNotEmpty()) {
            val overdue = todos.count { it.detail.startsWith("overdue") }
            put(DayCard(CardKind.TODOS, "${todos.size}", if (overdue > 0) s.get(R.string.md_todos_overdue, overdue) else clean(todos.first().title), overdue > 0, sub = slipSub))
        }

        val waiting = maxOf(i.jobsWaiting, open.count { it.kind == "job" }) + open.count { it.kind == "decision" }
        when {
            waiting > 0 -> put(DayCard(CardKind.JARVIS, "$waiting", s.get(R.string.md_jarvis_waiting), alert = true, link = InboxLogic.link(open.firstOrNull { it.kind in setOf("job", "decision") && it.inboxId.isNotBlank() }?.inboxId.orEmpty())))
            i.jobsRunning > 0 -> put(DayCard(CardKind.JARVIS, "${i.jobsRunning}", s.get(R.string.md_jarvis_working)))
        }

        if (i.didCount > 0) {
            put(DayCard(CardKind.DID, "${i.didCount}", if (i.didPending > 0) s.get(R.string.md_did_waiting, i.didPending) else s.get(R.string.md_did_line), alert = i.didPending > 0))
        }

        open.firstOrNull { it.kind == "meal" }?.let { put(DayCard(CardKind.DINNER, it.clock, clean(it.title))) }

        when {
            i.learnDue > 0 -> put(DayCard(CardKind.LEARN, "${i.learnDue}", s.get(R.string.md_learn_due)))
            i.learnStreakAtRisk != null -> put(DayCard(CardKind.LEARN, "${i.learnStreakAtRisk}", s.get(R.string.md_learn_streak), alert = true))
        }

        val presence = UsParse.partnerLine(i.presence, s)
        val us = dated(CardKind.US, "us", i, today, s)
        val partner = i.presence?.partner
        when {
            us != null -> put(us.copy(sub = presence))
            partner != null && presence != null -> {
                val value = if (partner.state == "on_the_way" && partner.etaMin != null) s.get(R.string.us_pres_eta_short, partner.etaMin) else UsParse.presenceLabel(partner, s)
                put(DayCard(CardKind.US, value, presence))
            }
        }
        put(dated(CardKind.BIRTHDAYS, "birthday", i, today, s))
        put(dated(CardKind.PAPERWORK, "paperwork", i, today, s))

        i.money?.takeIf { it.youCents != 0L }?.let { m ->
            val other = m.members.firstOrNull { it.key != m.meKey }?.name.orEmpty()
            val line = if (m.youCents < 0) s.get(R.string.md_money_owe, other) else s.get(R.string.md_money_owed, other)
            put(DayCard(CardKind.MONEY, MoneyFormat.cents(kotlin.math.abs(m.youCents), m.currency), line))
        }

        i.health?.let { HealthSummaryLogic.dayValue(it) }?.let { (value, steps) ->
            val line = steps?.let { s.get(R.string.md_health_steps, it) } ?: s.get(R.string.hs_sleep)
            put(DayCard(CardKind.HEALTH, value, line))
        }

        // the next routine still ahead (one that has not run yet and whose slot passed is not "next")
        open.firstOrNull { (it.kind == "routine" || it.kind == "briefing") && startsAtOrAfter(it, now) }?.let {
            put(DayCard(CardKind.ROUTINES, it.clock, clean(it.title)))
        }

        // evening: what is left of today from the late afternoon on (the server marks ended events done)
        val evening = minOf(now, EVENING_FROM)
        val tonight = open.filter { (it.kind == "event" || it.kind == "meal") && startsAtOrAfter(it, evening) }
        tonight.firstOrNull()?.let { first ->
            val line = "${first.clock} ${clean(first.title)}"
            put(DayCard(CardKind.TONIGHT, "${tonight.size}", line))
        }
        val tomorrow = i.week.orEmpty().filter { it.date == today.plusDays(1).toString() }
        tomorrow.firstOrNull()?.let { first ->
            put(DayCard(CardKind.TOMORROW, "${tomorrow.size}", listOfNotNull(first.time, clean(first.title)).joinToString(" ")))
        }
        val done = i.items.count { it.done && it.kind != "leave" }
        if (done > 0) put(DayCard(CardKind.DONE, "$done", s.get(R.string.md_done_line)))
        put(
            DayCard(
                CardKind.SHUTDOWN, s.get(R.string.md_shutdown_value),
                if (todos.isNotEmpty()) s.get(R.string.md_shutdown_open, todos.size) else s.get(R.string.md_shutdown_note),
            ),
        )
        return out
    }

    /** The leave-by: the phone's live one, else the next server leave row still ahead; alert when it is close. */
    private fun leave(i: DayInput, now: LocalTime, s: Strings): DayCard? {
        val (at, title) = if (i.liveLeaveAt != null) {
            i.liveLeaveAt to clean(i.liveLeaveTitle.orEmpty())
        } else {
            val row = i.items.firstOrNull { it.kind == "leave" && !it.done && it.time != null } ?: return null
            (localTime(row.time!!) ?: return null) to clean(row.title)
        }
        val left = ChronoUnit.MINUTES.between(now, at)
        if (left < -5) return null
        return DayCard(CardKind.LEAVE, "%02d:%02d".format(at.hour, at.minute), title, alert = left <= URGENT_LEAVE_MIN)
    }

    /** The soonest item of [kind]: today's (from the timeline) or the week's; value = "Today" / "Tomorrow" / "n days". */
    private fun dated(card: CardKind, kind: String, i: DayInput, today: LocalDate, s: Strings): DayCard? {
        i.items.firstOrNull { it.kind == kind && !it.done && dayOf(it, today) == today }?.let {
            return DayCard(card, days(0, s), clean(it.title))
        }
        val w = i.week.orEmpty().filter { it.kind == kind }.mapNotNull { x -> runCatching { LocalDate.parse(x.date) }.getOrNull()?.let { it to x } }
            .minByOrNull { it.first } ?: return null
        return DayCard(card, days(ChronoUnit.DAYS.between(today, w.first).toInt(), s), clean(w.second.title))
    }

    /** Us countdowns carry their date in `detail`; other dated rows are today's. */
    private fun dayOf(it: TodayItem, today: LocalDate): LocalDate? =
        if (it.kind == "us") runCatching { LocalDate.parse(it.detail) }.getOrNull() else today

    fun days(n: Int, s: Strings): String = when (n) {
        0 -> s.get(R.string.md_today)
        1 -> s.get(R.string.md_tomorrow)
        else -> s.get(R.string.md_in_days, n)
    }

    private val PREFIX = Regex("^(Dinner: |Letter deadline: |Leave for )")
    private val WHEN = Regex("\\s+(today|tomorrow|in \\d+ days)$")

    /** A server title without its emoji, kind prefix and relative-day suffix (the card says those already). */
    fun clean(title: String): String {
        var t = title.trim()
        val first = if (t.isNotEmpty()) t.codePointAt(0) else null
        if (first != null && Character.getType(first) == Character.OTHER_SYMBOL.toInt()) t = t.substring(Character.charCount(first)).trim()
        return t.replace(PREFIX, "").replace(WHEN, "")
    }

    fun localTime(iso: String): LocalTime? = runCatching { OffsetDateTime.parse(iso).toLocalTime() }.getOrNull()

    private val EVENING_FROM: LocalTime = LocalTime.of(17, 0)

    private fun startsAtOrAfter(it: TodayItem, t: LocalTime): Boolean = it.time?.let(::localTime)?.let { s -> !s.isBefore(t) } == true

    /** Week rows grouped by day (ISO date → rows), in order, for the "This week" card and sheet. */
    fun weekDays(week: List<WeekItem>): List<Pair<String, List<WeekItem>>> =
        week.groupBy { it.date }.toList().sortedBy { it.first }
}
