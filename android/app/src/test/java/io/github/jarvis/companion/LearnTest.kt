package io.github.jarvis.companion

import io.github.jarvis.companion.data.ActivityDay
import io.github.jarvis.companion.data.LearnLogic
import io.github.jarvis.companion.data.LearnParse
import io.github.jarvis.companion.data.LearnSession
import io.github.jarvis.companion.data.LearnSettings
import io.github.jarvis.companion.data.LearnWidgetLogic
import io.github.jarvis.companion.data.ReviewResult
import io.github.jarvis.companion.data.SessionPhase
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class LearnTest {
    private val json = """{"streak":{"current":4,"best":9,"freezes":1},"due":2,"goal_min":10,"minutes_today":2.5,
        "goal_progress":0.25,"level":"A2","placed":false,
        "cards":[{"id":1,"front":"le pain","back":"bread","example":"Du pain.","tags":["food"]},{"id":2,"front":"l'eau","back":"water","example":"","tags":[]}],
        "new_item":{"kind":"card","id":7,"front":"le lait","back":"milk","example":""},
        "immersion":{"language":"fr","daily_goal_min":10,"surfaces":["chat"],"french_days":["sat"],"full_switch":false,"rescue_switch":true,"rescue_active":false}}"""

    private fun today() = LearnParse.today(JSONObject(json))

    @Test
    fun parsesToday() {
        val t = today()
        assertEquals(4, t.streak.current)
        assertEquals(2, t.cards.size)
        assertEquals(7, t.newItem?.id)
        assertFalse(t.placed)
        assertEquals(setOf("sat"), t.settings?.frenchDays)
        assertTrue(LearnParse.today(JSONObject("{}")).placed)
        assertNull(LearnParse.today(JSONObject("""{"new_item":null}""")).newItem)
    }

    @Test
    fun fiveMinuteSessionCapsTheCards() {
        val t = today()
        val many = t.copy(cards = List(25) { t.cards.first() })
        assertEquals(LearnLogic.FIVE_MIN_CARDS, io.github.jarvis.companion.data.LearnSession.start(many, LearnLogic.FIVE_MIN_CARDS).queue.size)
        assertEquals(25, io.github.jarvis.companion.data.LearnSession.start(many).queue.size)
    }

    @Test
    fun goalAndRisk() {
        val t = today()
        assertEquals(25, LearnLogic.goalPct(t))
        assertEquals("2/10 min", LearnLogic.goalLabel(t, S))
        assertTrue(LearnLogic.streakAtRisk(t))
        assertTrue(LearnLogic.showCard(t))
        assertFalse(LearnLogic.showCard(null))
        val done = t.copy(due = 0, minutesToday = 6.0, goalProgress = 0.0)
        assertFalse(LearnLogic.showCard(done))
        assertEquals(60, LearnLogic.goalPct(done))
        assertEquals("🔥 4 · ❄️ 1", LearnLogic.streakLine(t.streak))
        assertEquals("2 cards due · 🔥 4-day streak at risk", LearnLogic.cardText(t, S))
    }

    @Test
    fun sessionFlow() {
        var s = LearnSession.start(today())
        assertEquals(SessionPhase.REVIEW, s.phase)
        assertEquals(s, s.rate(3, null)) // not flipped yet: ignored
        s = s.flip().rate(1, ReviewResult(2, 4, 0.3, 1))
        assertEquals(0.5f, s.progress, 0f)
        s = s.flip().rate(3, ReviewResult(3, 5, 0.5, 0))
        assertEquals(SessionPhase.NEW_ITEM, s.phase)
        s = s.finishNew(ReviewResult(1, 5, 0.6, 0))
        assertEquals(SessionPhase.DONE, s.phase)
        assertEquals(6, s.xp)
        assertEquals(1, s.streakGain)
        assertEquals(listOf("le pain"), s.mistakes.map { it.front })
    }

    @Test
    fun failedPostKeepsGoing() {
        val s = LearnSession.start(today()).flip().rate(3, null)
        assertEquals(0, s.xp)
        assertEquals(4, s.streak)
        assertEquals(1, s.index)
    }

    @Test
    fun settingsSerialization() {
        val old = LearnSettings(dailyGoalMin = 10, surfaces = setOf("chat"), frenchDays = setOf("sat"))
        assertEquals(0, LearnLogic.settingsPatch(old, old).length())
        val p = LearnLogic.settingsPatch(old, old.copy(surfaces = setOf("voice", "chat"), frenchDays = setOf("sun", "mon"), fullSwitch = true, rescueSwitch = true, dailyGoalMin = 20))
        assertEquals(listOf("chat", "voice"), (0 until p.getJSONArray("surfaces").length()).map { p.getJSONArray("surfaces").getString(it) })
        assertEquals("mon", p.getJSONArray("french_days").getString(0))
        assertEquals(20, p.getInt("daily_goal_min"))
        assertTrue(p.getBoolean("full_switch"))
        assertEquals(setOf("a"), LearnLogic.toggle(emptySet(), "a"))
    }

    @Test
    fun progressParsingAndMap() {
        val p = LearnParse.progress(JSONObject("""{"streak":{"current":1,"best":1,"freezes":0},
            "activity":[{"day":"2026-12-09","minutes":3,"intensity":1},{"day":"2026-12-10","minutes":0,"intensity":0}],
            "levels":{"read":"B1"},"due_forecast":[{"day":"2026-12-10","due":3},{"day":"2026-12-11","due":0}],
            "week":{"minutes":12.5,"sessions":2,"xp":30,"new_words":4,"reviews":20,"recall_pct":null}}"""))
        assertEquals("B1", p.levels["read"])
        assertNull(p.week.recallPct)
        assertEquals(2, p.forecast.size)
        val weeks = LearnLogic.activityWeeks(p.activity)
        assertEquals(1, weeks.size)
        assertEquals(2, weeks[0].indexOfFirst { it != null }) // 2026-12-09 is a Wednesday
        assertEquals(listOf(1f, 0f), LearnLogic.barFractions(listOf(3, 0)))
        assertEquals(listOf(0f, 0f), LearnLogic.barFractions(listOf(0, 0)))
        assertEquals("Thu", LearnLogic.weekday("2026-12-10"))
        assertEquals(emptyList<List<ActivityDay?>>(), LearnLogic.activityWeeks(emptyList()))
    }

    @Test
    fun widgetAndHelpers() {
        val t = today()
        assertEquals("🔥 4 · ❄️ 1", LearnWidgetLogic.title(t))
        assertEquals("2 due · 25% of goal", LearnWidgetLogic.detail(t, S))
        assertEquals("Start session · 2 due + 1 new", LearnLogic.startLabel(t, S))
        assertEquals(1, LearnLogic.seconds(0, 100))
        assertEquals(120, LearnLogic.seconds(0, 900_000))
    }

    @Test
    fun theFiveMinuteButtonAndTheWidgetStartAShortSession() {
        val cards = (1..25).joinToString(",") { """{"id":$it,"front":"f$it","back":"b","example":"","tags":[]}""" }
        val body = JSONObject(json).put("due", 25).put("cards", org.json.JSONArray("[$cards]")).toString()
        TestServer { 200 to body }.use { server ->
            val c = io.github.jarvis.companion.ui.LearnController(
                kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Dispatchers.Unconfined), { io.github.jarvis.companion.data.Api(server.url, "t") },
            )
            c.refresh()
            TestServer.until { c.state.value.today != null }
            c.startShortSession()
            val short = c.state.value.session!!
            assertEquals((1..LearnLogic.FIVE_MIN_CARDS).toList(), short.queue.map { it.id })
            assertNull(short.newItem) // five minutes are full
            assertEquals(25, c.state.value.today!!.due) // the rest stays due
            c.startSession()
            assertEquals(25, c.state.value.session!!.queue.size)

            c.requestStart() // the widget's "5 min" does not restart a running session
            assertEquals(false, c.state.value.autoStart)
            assertEquals(25, c.state.value.session!!.queue.size)

            c.endSession()
            c.requestStart()
            TestServer.until { !c.state.value.autoStart }
            TestServer.until { c.state.value.session?.queue?.size == LearnLogic.FIVE_MIN_CARDS }
        }
    }

    @Test
    fun aShortSessionWithFewCardsKeepsTheNewItem() {
        assertEquals(7, LearnSession.start(today(), LearnLogic.FIVE_MIN_CARDS).newItem?.id)
        val none = today().copy(cards = emptyList())
        assertEquals(SessionPhase.NEW_ITEM, LearnSession.start(none, LearnLogic.FIVE_MIN_CARDS).phase)
        assertEquals(7, LearnSession.start(today()).newItem?.id)
    }
}
