package io.github.jarvis.companion

import io.github.jarvis.companion.data.CardKind
import io.github.jarvis.companion.data.DayCard
import io.github.jarvis.companion.data.DayCards
import io.github.jarvis.companion.data.DayInput
import io.github.jarvis.companion.data.DayMode
import io.github.jarvis.companion.data.DayWeather
import io.github.jarvis.companion.data.MoneyMember
import io.github.jarvis.companion.data.MoneySummary
import io.github.jarvis.companion.data.TodayItem
import io.github.jarvis.companion.data.WeekItem
import io.github.jarvis.companion.data.parseToday
import io.github.jarvis.companion.ui.DayCardStore
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDateTime
import java.time.LocalTime

class DayCardsTest {
    private fun at(h: Int, m: Int = 0) = LocalDateTime.of(2026, 12, 10, h, m)
    private fun item(time: String?, kind: String, title: String, detail: String = "", done: Boolean = false) =
        TodayItem(time?.let { "2026-12-10T$it:00+01:00" }, kind, title, detail, done, null)

    private val items = listOf(
        item(null, "todo", "Pay rent", "overdue since 08.12."),
        item("08:00", "briefing", "Morning briefing", "sent", done = true),
        item("10:12", "leave", "Leave for Dentist", "U2 10:17"),
        item("11:00", "event", "Dentist"),
        item("15:00", "event", "Call with Sam"),
        item("18:30", "meal", "Dinner: Spinach pasta", "Alex cooks"),
        item("21:00", "routine", "Evening wrap-up"),
    )
    private val week = listOf(
        WeekItem("2026-12-11", "09:00", "event", "Standup", ""),
        WeekItem("2026-12-11", null, "birthday", "🎂 Sam Example (turns 36)", "birthday"),
        WeekItem("2026-12-14", null, "paperwork", "Letter deadline: Pay invoice", "Example Energy"),
    )
    private val weather = DayWeather(min = 2, max = 7, rainPct = 40, sky = "cloudy")

    private fun kinds(cards: List<DayCard>) = cards.map { it.kind }

    @Test
    fun modeFollowsTheClock() {
        assertEquals(DayMode.MORNING, DayCards.mode(LocalTime.of(6, 0)))
        assertEquals(DayMode.MORNING, DayCards.mode(LocalTime.of(10, 59)))
        assertEquals(DayMode.DAY, DayCards.mode(LocalTime.of(11, 0)))
        assertEquals(DayMode.DAY, DayCards.mode(LocalTime.of(17, 59)))
        assertEquals(DayMode.EVENING, DayCards.mode(LocalTime.of(18, 0)))
    }

    @Test
    fun morningStartsWithWeatherLeaveAndAgenda() {
        val cards = DayCards.cards(DayInput(at(7), items, week, weather), emptySet(), S)
        assertEquals(listOf(CardKind.WEATHER, CardKind.LEAVE, CardKind.AGENDA), kinds(cards).take(3))
        assertTrue(cards.size <= DayCards.MAX)
        val w = cards.first()
        assertEquals("7°", w.value)
        assertEquals("Low 2° · rain 40%", w.line)
        val agenda = cards.first { it.kind == CardKind.AGENDA }
        assertEquals("11:00", agenda.value)
        assertEquals("Dentist · +1 more", agenda.line)
        val leave = cards.first { it.kind == CardKind.LEAVE }
        assertEquals("10:12" to "Dentist", leave.value to leave.line)
        assertFalse(leave.alert) // more than an hour away
    }

    @Test
    fun anUrgentLeaveGoesFirstAndOnlyOnce() {
        val cards = DayCards.cards(DayInput(at(9, 30), items, week, weather), emptySet(), S)
        assertEquals(CardKind.LEAVE, cards.first().kind)
        assertTrue(cards.first().alert)
        assertEquals(1, cards.count { it.kind == CardKind.LEAVE })
        // the phone's live leave-by wins over the server row
        val live = DayCards.cards(DayInput(at(9, 30), items, liveLeaveAt = LocalTime.of(9, 50), liveLeaveTitle = "Gym"), emptySet(), S)
        assertEquals("09:50" to "Gym", live.first().value to live.first().line)
        // long past: gone
        assertNull(DayCards.build(DayInput(at(12), items), S)[CardKind.LEAVE])
    }

    @Test
    fun eveningShowsTonightTomorrowDoneAndShutdown() {
        val evening = items.map { if (it.kind == "event") it.copy(done = true) else it }
        val cards = DayCards.cards(DayInput(at(19), evening, week, weather), emptySet(), S)
        assertEquals(listOf(CardKind.TONIGHT, CardKind.TOMORROW, CardKind.DONE, CardKind.SHUTDOWN), kinds(cards).take(4))
        assertFalse(CardKind.WEATHER in kinds(cards))
        assertFalse(CardKind.AGENDA in kinds(cards))
        val tomorrow = cards.first { it.kind == CardKind.TOMORROW }
        assertEquals("2" to "09:00 Standup", tomorrow.value to tomorrow.line)
        assertEquals("3", cards.first { it.kind == CardKind.DONE }.value) // briefing + 2 events
        assertEquals("1 still open", cards.first { it.kind == CardKind.SHUTDOWN }.line)
        // a morning event the server has not marked done yet is not "tonight"; past routine slots are not "next"
        val stale = DayCards.build(DayInput(at(19), items, week), S)
        assertEquals("1" to "18:30 Spinach pasta", stale.getValue(CardKind.TONIGHT).value to stale.getValue(CardKind.TONIGHT).line)
        assertEquals("21:00", stale.getValue(CardKind.ROUTINES).value)
        assertNull(DayCards.build(DayInput(at(21, 30), items), S)[CardKind.ROUTINES])
    }

    @Test
    fun tomorrowOnlyInTheEvening() {
        val day = DayCards.cards(DayInput(at(14), items, week, weather), emptySet(), S)
        assertFalse(CardKind.TOMORROW in kinds(day))
        assertFalse(CardKind.SHUTDOWN in kinds(day))
    }

    @Test
    fun cardsWithNothingToSayDisappear() {
        val cards = DayCards.build(DayInput(at(14)), S)
        assertEquals(setOf(CardKind.SHUTDOWN), cards.keys) // only the evening wrap-up always has something
        assertTrue(DayCards.cards(DayInput(at(14)), emptySet(), S).isEmpty())
        val settled = MoneySummary("me", "EUR", 0, emptyList())
        assertNull(DayCards.build(DayInput(at(14), money = settled), S)[CardKind.MONEY])
    }

    @Test
    fun hiddenCardsStayHiddenButCoreCardsCannotBeHidden() {
        val hidden = setOf("weather", "dinner", "agenda")
        val cards = DayCards.cards(DayInput(at(7), items, week, weather), hidden, S)
        assertFalse(CardKind.WEATHER in kinds(cards))
        assertFalse(CardKind.DINNER in kinds(cards))
        assertTrue(CardKind.AGENDA in kinds(cards)) // not hideable
        assertEquals(
            setOf("weather", "dinner", "learn", "us", "money", "health", "paperwork", "did", "birthdays", "routines"),
            DayCards.HIDEABLE.map { it.key }.toSet(),
        )
    }

    @Test
    fun jarvisDidCardOnlyWhenSomethingRanAndHideable() {
        assertFalse(CardKind.DID in DayCards.build(DayInput(at(14)), S).keys)
        val card = DayCards.build(DayInput(at(14), didCount = 3), S).getValue(CardKind.DID)
        assertEquals("3", card.value)
        assertFalse(card.alert)
        assertTrue(DayCards.build(DayInput(at(14), didCount = 3, didPending = 1), S).getValue(CardKind.DID).alert)
        assertFalse(CardKind.DID in kinds(DayCards.cards(DayInput(at(14), didCount = 3), setOf("did"), S)))
    }

    @Test
    fun neverMoreThanSeven() {
        val input = DayInput(
            at(14), items, week, weather, jobsRunning = 1, learnDue = 12,
            money = MoneySummary("me", "EUR", -1250, listOf(MoneyMember("me", "Alex", -1250), MoneyMember("sam", "Sam", 1250))),
        )
        assertTrue(DayCards.build(input, S).size > DayCards.MAX)
        assertEquals(DayCards.MAX, DayCards.cards(input, emptySet(), S).size)
    }

    @Test
    fun oneValueOneLinePerCard() {
        val input = DayInput(
            at(14), items + item(null, "us", "💛 Anniversary (6.) today", "2026-12-10"), week, weather,
            jobsWaiting = 2, learnStreakAtRisk = 9,
            money = MoneySummary("me", "EUR", -1250, listOf(MoneyMember("me", "Alex", -1250), MoneyMember("sam", "Sam", 1250))),
        )
        val c = DayCards.build(input, S)
        assertEquals("2" to "waiting for you", c.getValue(CardKind.JARVIS).value to c.getValue(CardKind.JARVIS).line)
        assertTrue(c.getValue(CardKind.JARVIS).alert)
        assertEquals("1" to "1 overdue", c.getValue(CardKind.TODOS).value to c.getValue(CardKind.TODOS).line)
        assertEquals("18:30" to "Spinach pasta", c.getValue(CardKind.DINNER).value to c.getValue(CardKind.DINNER).line)
        assertEquals("Today" to "Anniversary (6.)", c.getValue(CardKind.US).value to c.getValue(CardKind.US).line)
        assertEquals("Tomorrow" to "Sam Example (turns 36)", c.getValue(CardKind.BIRTHDAYS).value to c.getValue(CardKind.BIRTHDAYS).line)
        assertEquals("4 days" to "Pay invoice", c.getValue(CardKind.PAPERWORK).value to c.getValue(CardKind.PAPERWORK).line)
        assertEquals("9" to "day streak at risk", c.getValue(CardKind.LEARN).value to c.getValue(CardKind.LEARN).line)
        assertTrue(c.getValue(CardKind.MONEY).line == "you owe Sam" && c.getValue(CardKind.MONEY).value.contains("12"))
        assertEquals("21:00" to "Evening wrap-up", c.getValue(CardKind.ROUTINES).value to c.getValue(CardKind.ROUTINES).line)
    }

    @Test
    fun cleanStripsEmojiPrefixAndRelativeDay() {
        assertEquals("Anniversary (6.)", DayCards.clean("💛 Anniversary (6.) in 3 days"))
        assertEquals("Sam", DayCards.clean("🎂 Sam"))
        assertEquals("Soup", DayCards.clean("Dinner: Soup"))
        assertEquals("Plain", DayCards.clean("Plain"))
        assertEquals("", DayCards.clean(""))
    }

    @Test
    fun weekGroupsByDay() {
        val days = DayCards.weekDays(week.reversed())
        assertEquals(listOf("2026-12-11", "2026-12-14"), days.map { it.first })
        assertEquals(2, days.first().second.size)
    }

    @Test
    fun parsesWeekAndWeather() {
        val d = parseToday(
            JSONObject(
                """{"date":"2026-12-10","items":[],"week":[{"date":"2026-12-11","time":null,"kind":"event","title":"Trip","detail":""},
                {"date":"","kind":"x"}],"weather":{"city":"Town","min":2,"max":7,"rain_pct":null,"sky":"cloudy"}}""",
            ),
        )
        assertEquals(listOf(WeekItem("2026-12-11", null, "event", "Trip", "")), d.week)
        assertEquals(DayWeather(2, 7, null, "cloudy"), d.weather)
        val old = parseToday(JSONObject("""{"date":"2026-12-10","items":[]}"""))
        assertNull(old.week)
        assertNull(old.weather)
    }

    @Test
    fun hiddenSetRoundTrips() {
        assertEquals("dinner,weather", DayCardStore.encode(setOf("weather", "dinner")))
        assertEquals(setOf("weather", "dinner"), DayCardStore.decode("weather, dinner,"))
        assertTrue(DayCardStore.decode(null).isEmpty())
    }

    @Test
    fun usCardShowsPartnerPresence() {
        val pres = io.github.jarvis.companion.data.PresenceInfo(
            true, io.github.jarvis.companion.data.PresenceState("home"), false, null, "Sam",
            io.github.jarvis.companion.data.PresenceState("on_the_way", 15),
        )
        val alone = DayCards.build(DayInput(at(17), emptyList(), presence = pres), S).getValue(CardKind.US)
        assertEquals("~15 min" to "Sam: on the way · ~15 min", alone.value to alone.line)
        val withDate = DayCards.build(
            DayInput(at(17), listOf(item(null, "us", "💛 Anniversary (6.) today", "2026-12-10")), presence = pres), S,
        ).getValue(CardKind.US)
        assertEquals("Today", withDate.value)
        assertEquals("Sam: on the way · ~15 min", withDate.sub)
        assertNull(DayCards.build(DayInput(at(17), emptyList()), S)[CardKind.US])
    }
}
