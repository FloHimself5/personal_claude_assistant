package io.github.jarvis.companion

import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.DayWeather
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.TodayData
import io.github.jarvis.companion.data.TodayItem
import io.github.jarvis.companion.data.TodoRow
import io.github.jarvis.companion.data.WeekItem
import io.github.jarvis.companion.ui.Accent
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.NavStack
import io.github.jarvis.companion.ui.NavState
import io.github.jarvis.companion.ui.Palettes
import io.github.jarvis.companion.ui.Sections
import io.github.jarvis.companion.ui.front.FrontController
import io.github.jarvis.companion.ui.front.FrontFacts
import io.github.jarvis.companion.ui.front.FrontLayout
import io.github.jarvis.companion.ui.front.FrontLine
import io.github.jarvis.companion.ui.front.FrontPalette
import io.github.jarvis.companion.ui.front.FrontParse
import io.github.jarvis.companion.ui.front.FrontSource
import io.github.jarvis.companion.ui.front.FrontStep
import io.github.jarvis.companion.ui.front.FrontTiles
import io.github.jarvis.companion.ui.front.FrontUi
import io.github.jarvis.companion.ui.front.LineInput
import io.github.jarvis.companion.ui.front.MealFact
import io.github.jarvis.companion.ui.front.MoneyFact
import io.github.jarvis.companion.ui.front.SourceState
import io.github.jarvis.companion.ui.front.TileChoice
import io.github.jarvis.companion.ui.front.TileInput
import io.github.jarvis.companion.ui.front.TrainingFact
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneOffset
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The rules of the front page: which tiles, what they say, his line, the layout steps, loading. */
class FrontPageTest {
    private val now = LocalDateTime.of(2026, 3, 10, 17, 0)
    private val nowMs = now.toInstant(ZoneOffset.UTC).toEpochMilli()

    private fun item(kind: String, title: String, time: String? = null, done: Boolean = false) =
        TodayItem(time?.let { "2026-03-10T$it:00+01:00" }, kind, title, "", done, null)

    private fun todo(id: Int, text: String) = TodoRow(id, text, null, done = false, overdue = false, today = true)

    private fun day(vararg items: TodayItem, focus: List<TodoRow> = emptyList(), week: List<WeekItem>? = null, date: String = "2026-03-10") =
        TodayData(date, items.toList(), week, DayWeather(1, 7, 5, "clear"), focus)

    private fun face(tile: String, facts: FrontFacts, state: SourceState? = SourceState.OK, savedAt: Long = nowMs, workout: String? = null) =
        FrontTiles.face(
            tile, TileInput(FrontUi(facts, FrontSource.entries.associateWith { savedAt }, if (state == null) emptyMap() else FrontSource.entries.associateWith { state }), now, workout, zone = ZoneOffset.UTC), S,
        )

    // ---- layout ----

    @Test fun theDraftsThreeHeights() {
        assertEquals(FrontStep.TALL, FrontLayout.plan(844, 1f, 4).step)
        assertEquals(168, FrontLayout.plan(740, 1f, 4).orb)
        assertEquals(FrontStep.SHORT, FrontLayout.plan(740, 1f, 4).step)
        assertEquals(FrontStep.TINY, FrontLayout.plan(600, 1f, 4).step)
    }

    @Test fun neverScrollsAtNormalFontSizes() {
        for (h in 560..960 step 10) for (font in listOf(.85f, 1f, 1.15f, 1.29f)) {
            val p = FrontLayout.plan(h, font, 4)
            assertFalse("$h dp at $font scrolls", p.scroll)
        }
    }

    @Test fun nothingIsCutOnTheUsualPhones() {
        // 360x640 without its bars up to a tall phone; the tiles keep all three lines
        for (h in listOf(590, 640, 700, 740, 800, 844, 900)) {
            val p = FrontLayout.plan(h, 1f, 4)
            assertTrue("$h dp drops a line", p.sub)
            assertTrue("$h dp cuts a tile", p.rowDp >= FrontLayout.need(p.step, true, 1f).toInt())
        }
    }

    @Test fun largeFontsMayScrollInsteadOfCutting() {
        assertTrue(FrontLayout.plan(740, 1.3f, 4).scroll)
        assertTrue(FrontLayout.plan(844, 2f, 4).scroll)
        assertTrue(FrontLayout.plan(330, 1f, 4).scroll) // landscape
    }

    @Test fun theFirstTileIsWideAndALonelyLastOneFillsItsRow() {
        val seven = FrontLayout.rows(TileChoice.DEFAULT)
        assertEquals(listOf(1, 2, 2, 2), seven.map { it.tiles.size })
        assertEquals(listOf(Sections.TODAY), seven[0].tiles)
        assertEquals(listOf(1, 2, 1), FrontLayout.rows(listOf("a", "b", "c", "d")).map { it.tiles.size })
        assertTrue(FrontLayout.rows(emptyList()).isEmpty())
        assertEquals(7, FrontLayout.rows(TileChoice.DEFAULT, 2f).size) // very large text: one column
    }

    // ---- which tiles ----

    @Test fun switchedOffSectionsHaveNoTileAndNoRequest() {
        val features = mapOf("today" to true, "kitchen" to true, "mail" to false, "home" to true, "expenses" to false, "workouts" to true, "lists" to true)
        val avail = { id: String -> Sections.available(id, features, hasDashboard = false, admin = false) }
        val shown = TileChoice.shown(null, avail)
        assertEquals(listOf(Sections.TODAY, MorePage.KITCHEN, Sections.HOME, Sections.TRAINING, MorePage.LISTS), shown)
        assertEquals(
            listOf(FrontSource.TODAY, FrontSource.KITCHEN, FrontSource.HOME, FrontSource.TRAINING, FrontSource.LISTS),
            FrontParse.wanted(shown, features),
        )
        assertFalse(MorePage.SERVER in TileChoice.rest(shown, avail)) // not for this role
        assertFalse(Sections.JARVIS in TileChoice.candidates { true })
    }

    @Test fun tilesCanBeMovedSwappedAndRemoved() {
        val l = listOf("a", "b", "c", "d")
        assertEquals(listOf("b", "c", "a", "d"), TileChoice.move(l, "a", "c"))
        assertEquals(listOf("d", "a", "b", "c"), TileChoice.move(l, "d", "a"))
        assertEquals(listOf("b", "a", "c", "d"), TileChoice.moveBy(l, "a", 1))
        assertEquals(l, TileChoice.moveBy(l, "a", -1))
        assertEquals(listOf("a", "x", "c", "d"), TileChoice.replace(l, "b", "x"))
        assertEquals(listOf("a", "c", "b", "d"), TileChoice.replace(l, "b", "c"))
        assertEquals(TileChoice.DEFAULT, TileChoice.add(TileChoice.DEFAULT, MorePage.NOTES)) // seven fit
    }

    @Test fun aTileOfAFeatureThatIsOffForNowComesBack() {
        val shown = TileChoice.DEFAULT - Sections.HOME
        val stored = TileChoice.merge(null, shown, TileChoice.moveBy(shown, Sections.TODAY, 1))
        assertEquals(MorePage.KITCHEN, stored.first())
        assertTrue(Sections.HOME in stored)
        assertFalse(Sections.POST in TileChoice.merge(null, shown, shown - Sections.POST))
        assertEquals(stored, TileChoice.decode(TileChoice.encode(stored)))
        assertNull(TileChoice.decode(null))
    }

    @Test fun switchingLayoutsKeepsThePlaceAndTheWayBack() {
        val front = listOf(Sections.FRONT, Sections.MORE)
        val classic = listOf(Sections.JARVIS, Sections.TODAY, Sections.MORE)
        val start = NavState(Sections.FRONT, null)
        val s = NavStack(start).go(NavState(Sections.MORE, "settings")).go(NavState(Sections.MORE, "front_page"))
        val c = s.fit(classic)
        assertEquals("front_page", c.here.place)
        assertEquals(Sections.JARVIS, c.places.first().tab)
        assertEquals("front_page", c.fit(front).here.place)
    }

    // ---- tiles ----

    @Test fun myDayShowsTheNextEventAndTwoOpenThings() {
        val d = day(
            item("event", "Gym", "09:00", done = true), item("event", "Yoga", "18:30"), item("event", "Late call", "21:00"),
            focus = listOf(todo(1, "Fetch parcel"), todo(2, "Water plants"), todo(3, "Third")),
        )
        val f = face(Sections.TODAY, FrontFacts(today = d))
        assertEquals("18:30", f.big)
        assertEquals("Yoga", f.sub)
        assertEquals(listOf("Fetch parcel", "Water plants"), f.lines)
        assertEquals("Free", face(Sections.TODAY, FrontFacts(today = day())).big)
    }

    @Test fun yesterdaysDayIsNotShownAsToday() {
        assertNull(face(Sections.TODAY, FrontFacts(today = day(item("event", "Yoga", "18:30"), date = "2026-03-09"))).big)
    }

    @Test fun figuresInPlainWords() {
        assertEquals("6", face(MorePage.KITCHEN, FrontFacts(shopping = 6)).big)
        assertEquals("needs a reply", face(Sections.POST, FrontFacts(replies = 1)).sub)
        val home = face(Sections.HOME, FrontFacts(lit = listOf("Kitchen", "Hall")))
        assertEquals("2 on", home.big)
        assertEquals("Kitchen, Hall", home.sub)
        assertTrue(home.lit)
        assertFalse(face(Sections.HOME, FrontFacts(lit = emptyList())).lit)
        assertEquals("last 3 days ago", face(Sections.TRAINING, FrontFacts(training = TrainingFact("Push", "2026-03-07T18:00:00"))).sub)
        assertEquals("Running", face(Sections.TRAINING, FrontFacts(), workout = "Push").big)
        val owed = face(Sections.MONEY, FrontFacts(money = MoneyFact(1840, "EUR", "Sam")))
        assertEquals("+18,40 €", owed.big)
        assertEquals("from Sam", owed.sub)
        assertEquals("to Sam", face(Sections.MONEY, FrontFacts(money = MoneyFact(-500, "EUR", "Sam"))).sub)
    }

    @Test fun offlineShowsTheAgeOrAQuietEmptyState() {
        val old = nowMs - 3 * 3600_000
        assertEquals("as of 14:00", face(MorePage.KITCHEN, FrontFacts(shopping = 6), SourceState.OFFLINE, old).sub)
        assertEquals("as of 7.3.", face(MorePage.KITCHEN, FrontFacts(shopping = 6), SourceState.OFFLINE, nowMs - 3 * 24 * 3600_000L).sub)
        assertEquals("on the list", face(MorePage.KITCHEN, FrontFacts(shopping = 6), SourceState.OFFLINE, nowMs - 60_000).sub)
        val none = face(MorePage.KITCHEN, FrontFacts(), SourceState.OFFLINE)
        assertNull(none.big)
        assertEquals("Offline, no data yet", none.sub)
        assertEquals("Not reachable", face(Sections.HOME, FrontFacts(), SourceState.MISSING).sub)
        assertEquals("Loading…", face(Sections.HOME, FrontFacts(), null).sub)
    }

    // ---- his line ----

    private fun line(facts: FrontFacts, at: LocalDateTime = now, questions: Int = 0, leaveAt: LocalTime? = null, homeFresh: Boolean = true) =
        FrontLine.pick(LineInput(at, facts, questions, leaveAt, "Yoga", homeFresh, "Alex"), S)

    @Test fun theMostPressingTrueThingComesFirst() {
        val d = day(item("leave", "Leave for Yoga", "18:05"), item("event", "Yoga", "18:30"), item("meal", "Dinner: Soup"))
        val meal = MealFact("2026-03-10", "Lentil dal", listOf("Coconut milk"))
        assertEquals("I have a question for you.", line(FrontFacts(d, meal = meal), questions = 1))
        assertEquals("You need to leave at 18:05 for: Yoga.", line(FrontFacts(d, meal = meal)))
        assertEquals("You need to leave at 17:40 for: Yoga.", line(FrontFacts(d), leaveAt = LocalTime.of(17, 40)))
        val noLeave = day(item("event", "Yoga", "18:30"), item("meal", "Dinner: Soup"))
        assertEquals("Tonight there is Lentil dal. You still need: Coconut milk.", line(FrontFacts(noLeave, meal = meal)))
        assertEquals("Next at 18:30: Yoga.", line(FrontFacts(noLeave)))
        assertEquals("Tonight there is Soup.", line(FrontFacts(day(item("meal", "Dinner: Soup")))))
    }

    @Test fun aLeaveByFarAwayOrPastSaysNothing() {
        assertEquals("Next at 21:00: Call.", line(FrontFacts(day(item("leave", "Leave for Call", "20:30"), item("event", "Call", "21:00")))))
        assertEquals("Good afternoon, Alex.", line(FrontFacts(day(item("leave", "Leave for Call", "16:00")))))
        val late = LocalDateTime.of(2026, 3, 10, 23, 30)
        assertEquals("You need to leave at 23:45 for: Yoga.", line(FrontFacts(day()), late, leaveAt = LocalTime.of(23, 45)))
    }

    @Test fun missingIngredientsByNumber() {
        fun meal(vararg m: String) = FrontFacts(day(), meal = MealFact("2026-03-10", "Dal", m.toList()))
        assertTrue(line(meal("A", "B")).endsWith("You still need: A and B."))
        assertTrue(line(meal("A", "B", "C")).endsWith("You still need 3 ingredients."))
        assertEquals("Good afternoon, Alex.", line(FrontFacts(day(), meal = MealFact("2026-03-09", "Dal", listOf("A"))))) // yesterday's plan
    }

    @Test fun lightsOnlyLateAndOnlyWhenTheFigureIsFresh() {
        val late = LocalDateTime.of(2026, 3, 10, 22, 30)
        val facts = FrontFacts(day(), lit = listOf("Kitchen"))
        assertEquals("There is still light on: Kitchen.", line(facts, late))
        assertEquals("Good evening, Alex.", line(facts, late, homeFresh = false))
        assertEquals("Good afternoon, Alex.", line(facts))
    }

    @Test fun eveningLooksAtTomorrowAndOpenThingsComeLast() {
        val d = day(focus = listOf(todo(1, "Fetch parcel")), week = listOf(WeekItem("2026-03-11", "09:00", "event", "Dentist", "")))
        assertEquals("Tomorrow at 09:00: Dentist.", line(FrontFacts(d), LocalDateTime.of(2026, 3, 10, 19, 0)))
        assertEquals("Still open today: Fetch parcel.", line(FrontFacts(d)))
        assertEquals("Good afternoon, Alex.", line(FrontFacts()))
    }

    @Test fun weatherInTheHeader() {
        assertEquals("up to 7°, dry", FrontLine.weather(DayWeather(1, 7, 5, "clear"), S))
        assertEquals("up to 7°, 60% rain", FrontLine.weather(DayWeather(1, 7, 60, "rain"), S))
        assertNull(FrontLine.weather(null, S))
    }

    // ---- loading ----

    @Test fun mailIsReducedToANumberBeforeItIsStored() {
        val raw = """{"counts":{"reply":3,"info":1,"bulk":9},"mails":[{"id":1,"category":"reply","sender":"sam@example.org","name":"Sam","subject":"Friday?"}]}"""
        assertEquals("""{"n":3}""", FrontParse.reduce(FrontSource.POST, raw, "2026-03-10"))
    }

    @Test fun roomsCountOnceAndLightPlugsCount() {
        val raw = """{"groups":[{"id":"1","kind":"room","name":"Kitchen","on":true},{"id":"2","kind":"zone","name":"Downstairs","on":true},{"id":"3","kind":"room","name":"Hall","on":false}],
            "any_on":true,"extra_lights":[{"name":"Tree","on":true,"kind":"plug"}]}"""
        val f = FrontParse.apply(FrontFacts(), FrontSource.HOME, FrontParse.reduce(FrontSource.HOME, raw, "2026-03-10"))
        assertEquals(listOf("Kitchen", "Tree"), f.lit)
    }

    @Test fun onlyAnAcceptedPlanSaysWhatThereIsTonight() {
        fun plan(status: String) = """{"plan":{"week":"2026-03-09","end":"2026-03-15","status":"$status","days":[
            {"date":"2026-03-10","weekday":"tue","kind":"recipe","recipe":{"id":4,"title":"Dal","servings":2},"missing":[{"name":"Coconut milk","qty":1,"unit":"can"}]}]}}"""
        fun meal(status: String) = FrontParse.apply(FrontFacts(), FrontSource.MEAL, FrontParse.reduce(FrontSource.MEAL, plan(status), "2026-03-10")).meal
        assertEquals(MealFact("2026-03-10", "Dal", listOf("Coconut milk")), meal("accepted"))
        assertNull(meal("proposed"))
    }

    private class Loader(dir: File, var clock: Long) {
        val asked = ArrayList<String>()
        var running = 0
        var most = 0
        var answer: (String) -> String = { "{}" }
        val cache = OfflineCache(File(dir, "cache.json"))
        private val scope = CoroutineScope(Dispatchers.Unconfined + Job())
        fun controller() = FrontController(scope, cache, ZoneOffset.UTC, { clock }) { path ->
            running++
            most = maxOf(most, running)
            asked += path
            try { answer(path) } finally { running-- }
        }
    }

    private fun loader() = Loader(Files.createTempDirectory("front").toFile(), nowMs)

    @Test fun oneRequestAtATimeAndSavedFiguresFirst() {
        val l = loader()
        l.answer = { if (it == "/kitchen/shopping") """{"items":[{"id":1,"name":"Milk"}]}""" else """{"lists":[{"id":"l1","name":"Gifts","count":3,"done":1}]}""" }
        val c = l.controller()
        c.refresh(listOf(FrontSource.KITCHEN, FrontSource.LISTS))
        assertEquals(1, l.most)
        assertEquals(1, c.state.value.facts.shopping)
        assertEquals(listOf("Gifts"), c.state.value.facts.lists)
        // the next start has them before any request, and does not ask again while they are fresh
        l.asked.clear()
        val again = l.controller()
        assertEquals(1, again.state.value.facts.shopping)
        again.refresh(listOf(FrontSource.KITCHEN, FrontSource.LISTS))
        assertTrue(l.asked.isEmpty())
        l.clock += FrontSource.KITCHEN.ttlMs
        again.refresh(listOf(FrontSource.KITCHEN, FrontSource.LISTS))
        assertEquals(listOf("/kitchen/shopping"), l.asked)
        again.refresh(listOf(FrontSource.LISTS), force = true)
        assertEquals(2, l.asked.size)
    }

    @Test fun withoutAConnectionItStopsAfterTheFirstTry() {
        val l = loader()
        l.answer = { throw IOException("no route") }
        val c = l.controller()
        c.refresh(listOf(FrontSource.TODAY, FrontSource.KITCHEN, FrontSource.HOME))
        assertEquals(1, l.asked.size)
        assertEquals(SourceState.OFFLINE, c.state.value.states[FrontSource.HOME])
    }

    @Test fun aMissingFeatureDoesNotStopTheOthers() {
        val l = loader()
        l.answer = { if (it == "/home") throw ApiException(404, "off") else """{"items":[]}""" }
        val c = l.controller()
        c.refresh(listOf(FrontSource.HOME, FrontSource.KITCHEN))
        assertEquals(SourceState.MISSING, c.state.value.states[FrontSource.HOME])
        assertEquals(0, c.state.value.facts.shopping)
        l.answer = { if (it == "/home") throw ApiException(502, "bridge") else """{"items":[]}""" }
        c.refresh(listOf(FrontSource.HOME, FrontSource.KITCHEN), force = true)
        assertEquals(4, l.asked.size)
    }

    // ---- colours ----

    @Test fun textReadsOnEveryAccentInBothThemes() {
        for (a in Accent.entries) for (dark in listOf(true, false)) {
            val base = Palettes.resolve(a, dark)
            val p = FrontPalette.of(base, a.hue)
            for (bg in listOf(p.page, p.low, p.high, p.bubble)) {
                assertTrue("$a dark=$dark text", Palettes.contrast(p.text, bg) >= 7)
                assertTrue("$a dark=$dark muted ${Palettes.contrast(p.muted, bg)}", Palettes.contrast(p.muted, bg) >= Palettes.AA)
            }
        }
    }
}
