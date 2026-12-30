package io.github.jarvis.companion

import io.github.jarvis.companion.data.TodayData
import io.github.jarvis.companion.data.TodayItem
import io.github.jarvis.companion.data.WeekItem
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.Sections
import io.github.jarvis.companion.ui.front.FrontFacts
import io.github.jarvis.companion.ui.front.FrontLine
import io.github.jarvis.companion.ui.front.FrontSource
import io.github.jarvis.companion.ui.front.FrontTiles
import io.github.jarvis.companion.ui.front.LineInput
import io.github.jarvis.companion.ui.front.MoneyFact
import io.github.jarvis.companion.ui.front.SourceState
import io.github.jarvis.companion.ui.front.TileChoice
import io.github.jarvis.companion.ui.front.TileInput
import io.github.jarvis.companion.ui.front.TrainingFact
import io.github.jarvis.companion.widget.BoardFace
import io.github.jarvis.companion.widget.BoardLogic
import io.github.jarvis.companion.widget.BoardShow
import io.github.jarvis.companion.widget.WidgetPrivacy
import java.io.File
import java.time.LocalDateTime
import java.time.ZoneOffset
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** "Jarvis board": the front page's tiles and line on a widget of any size, with figures that age. */
class BoardWidgetTest {
    private val now = LocalDateTime.of(2026, 3, 10, 17, 0)
    private val nowMs = now.toInstant(ZoneOffset.UTC).toEpochMilli()
    private val all = TileChoice.DEFAULT
    private val four = listOf(listOf(MorePage.KITCHEN, Sections.POST), listOf(Sections.HOME, Sections.TRAINING))

    private fun day(vararg items: TodayItem) = TodayData("2026-03-10", items.toList(), null, null, emptyList())

    private fun item(kind: String, time: String) = TodayItem("2026-03-10T$time:00+00:00", kind, "Yoga", "", false, null)

    @Test fun theNormalBoardShowsTheFourTilesOfThePage() {
        for (h in listOf(306, 360, 400)) assertEquals("height $h", four, BoardLogic.plan(340, h, 1f, all).rows)
        assertTrue(BoardLogic.plan(340, 306, 1f, all).sub)
    }

    @Test fun tallerShowsMoreInTheFrontPagesOrder() {
        assertEquals(listOf(listOf(Sections.TODAY)) + four, BoardLogic.plan(340, 450, 1f, all).rows)
        val tall = BoardLogic.plan(340, 600, 1f, all).rows
        assertEquals(all, tall.flatten())
        // the user's own order counts
        val own = listOf(Sections.MONEY, Sections.HOME, Sections.TODAY, Sections.POST, MorePage.LISTS)
        assertEquals(listOf(listOf(Sections.MONEY, Sections.HOME), listOf(Sections.POST, MorePage.LISTS)), BoardLogic.plan(340, 320, 1f, own).rows)
        assertEquals(own, BoardLogic.plan(340, 450, 1f, own).rows.flatten())
    }

    @Test fun shrinksDownToTheLine() {
        assertEquals(four.take(1), BoardLogic.plan(340, 180, 1f, all).rows)
        assertEquals(emptyList<List<String>>(), BoardLogic.plan(340, 80, 1f, all).rows)
        assertEquals(48, BoardLogic.plan(340, 80, 1f, all).orbDp)
        assertEquals(listOf(Sections.TODAY), BoardLogic.plan(340, 320, 1f, listOf(Sections.TODAY)).rows.flatten())
    }

    @Test fun nothingIsCutAtAnySizeOrFont() {
        for (font in listOf(1f, 1.15f, 1.3f, 1.6f, 2f)) for (w in 180..420 step 40) for (h in 60..700 step 10) {
            val p = BoardLogic.plan(w, h, font, all)
            assertTrue(p.lines >= 2 && p.lines * 18 * font <= p.headDp + 1 && p.headDp >= p.orbDp)
            val need = 2 * BoardLogic.PAD + p.headDp + p.rows.size * (BoardLogic.need(p.sub, font) + BoardLogic.GAP)
            if (p.rows.isNotEmpty()) assertTrue("$w x $h at $font needs $need", need <= h + .5f)
            if (font >= 1.6f || w < 220) assertTrue(p.rows.all { it.size == 1 })
        }
    }

    @Test fun textsAreTheFrontPagesOwn() {
        val facts = FrontFacts(today = day(item("event", "18:30")), shopping = 6, replies = 1, lit = listOf("Kitchen"), training = TrainingFact("Push", "2026-03-07"))
        val saved = FrontSource.entries.associateWith { nowMs - 60_000 }
        val ui = BoardLogic.ui(facts, saved, failed = false, now = nowMs)
        val tiles = four.flatten()
        val face = BoardLogic.face(ui, tiles, 0, null, "", "", now, S, ZoneOffset.UTC)
        tiles.forEach { assertEquals(FrontTiles.face(it, TileInput(ui, now, zone = ZoneOffset.UTC), S), face.tiles[it]) }
        assertEquals("6", face.tiles[MorePage.KITCHEN]?.big)
        assertTrue(face.tiles[Sections.HOME]!!.lit)
        assertEquals(FrontLine.pick(LineInput(now, facts), S), face.line)
        assertEquals("Next at 18:30: Yoga.", face.line)
        assertEquals("I have 2 questions for you.", BoardLogic.face(ui, tiles, 2, null, "", "", now, S, ZoneOffset.UTC).line)
    }

    private fun privateFace(show: BoardShow, vararg items: TodayItem, at: LocalDateTime = now, leaveFor: String = ""): BoardFace {
        val facts = FrontFacts(today = day(*items).copy(week = listOf(WeekItem("2026-03-11", "09:00", "event", "Lawyer", ""))), money = MoneyFact(-1250, "EUR", "Sam"))
        val ms = at.toInstant(ZoneOffset.UTC).toEpochMilli()
        val ui = BoardLogic.ui(facts, FrontSource.entries.associateWith { ms - 60_000 }, failed = false, now = ms)
        return BoardLogic.face(ui, listOf(Sections.TODAY, Sections.MONEY), 0, if (leaveFor.isEmpty()) null else at.toLocalTime().plusMinutes(20), leaveFor, "", at, S, ZoneOffset.UTC, show)
    }

    private fun BoardFace.words() = (listOf(line) + tiles.values.flatMap { listOfNotNull(it.big, it.sub) + it.lines }).joinToString(" | ")

    @Test fun byDefaultTitlesShowAndMoneyNever() {
        assertEquals(BoardShow(titles = true, money = false), BoardShow())
        val f = privateFace(BoardShow(), item("event", "18:30"))
        assertTrue(f.words(), "Yoga" in f.words())
        assertFalse(f.words(), "Sam" in f.words() || Sections.MONEY in f.tiles)
        val mine = listOf(Sections.MONEY) + (all - Sections.MONEY)
        for (h in 60..900 step 20) assertFalse("height $h", Sections.MONEY in BoardLogic.plan(340, h, 1f, BoardLogic.allowed(mine, BoardShow())).rows.flatten())
    }

    @Test fun moneyShowsOnceSwitchedOn() {
        val on = BoardShow(money = true)
        assertEquals(all, BoardLogic.allowed(all, on))
        val f = privateFace(on, item("event", "18:30"))
        assertTrue("12" in f.tiles[Sections.MONEY]!!.big!! && "Sam" in f.tiles[Sections.MONEY]!!.sub!!)
    }

    @Test fun withoutTitlesOnlyTheTimeIsLeft() {
        val hide = BoardShow(titles = false)
        val f = privateFace(hide, item("event", "18:30"))
        assertEquals("Next at 18:30: Appointment.", f.line)
        assertEquals("18:30", f.tiles[Sections.TODAY]?.big)
        assertTrue("money has its own switch", "Sam" in privateFace(BoardShow(titles = false, money = true)).words())
        // the other ways a title gets into the line: leave-by (row and live), and tomorrow
        val cases = listOf(privateFace(hide, item("leave", "17:30")), privateFace(hide, item("event", "18:30"), leaveFor = "Yoga"), privateFace(hide, at = now.withHour(19)))
        for (c in cases) assertFalse(c.words(), "Yoga" in c.words() || "Lawyer" in c.words())
        assertTrue("17:30" in cases[0].line && "17:20" in cases[1].line && "Appointment" in cases[2].line)
        assertTrue("Lawyer" in privateFace(BoardShow(), at = now.withHour(19)).line)
    }

    @Test fun oldFiguresShowTheirTime() {
        val at = mapOf(FrontSource.KITCHEN to nowMs - 3 * 3600_000L, FrontSource.POST to nowMs - 30 * 60_000L)
        val ui = BoardLogic.ui(FrontFacts(shopping = 6, replies = 3), at, failed = true, now = nowMs)
        assertEquals(SourceState.OFFLINE, ui.states[FrontSource.KITCHEN])
        assertEquals(SourceState.OK, ui.states[FrontSource.POST])
        val face = BoardLogic.face(ui, four.flatten(), 0, null, "", "", now, S, ZoneOffset.UTC)
        assertEquals("as of 14:00", face.tiles[MorePage.KITCHEN]?.sub)
        assertEquals("need a reply", face.tiles[Sections.POST]?.sub)
        assertEquals("Offline, no data yet", face.tiles[Sections.HOME]?.sub)
        assertTrue(BoardLogic.ui(FrontFacts(), emptyMap(), failed = false, now = nowMs).states.isEmpty())
    }

    @Test fun lightsInTheLineOnlyWhileTheFigureIsFresh() {
        val late = LocalDateTime.of(2026, 3, 10, 22, 30)
        val ms = late.toInstant(ZoneOffset.UTC).toEpochMilli()
        fun line(age: Long): String {
            val ui = BoardLogic.ui(FrontFacts(lit = listOf("Kitchen")), mapOf(FrontSource.HOME to ms - age * 60_000), false, ms)
            return BoardLogic.face(ui, emptyList(), 0, null, "", "", late, S, ZoneOffset.UTC).line
        }
        assertTrue("Kitchen" in line(2))
        assertFalse("Kitchen" in line(20))
    }

    @Test fun redrawsWhenThePictureWouldBecomeWrong() {
        fun next(facts: FrontFacts = FrontFacts(), newest: LocalDateTime? = null, at: LocalDateTime = now) = BoardLogic.nextChange(facts, newest, at)
        assertEquals(now.withHour(18), next())
        assertEquals(now.withMinute(31), next(FrontFacts(today = day(item("event", "17:30")))))
        // a leave-by at 18:45 enters the line 90 minutes before
        assertEquals(now.withMinute(16), next(FrontFacts(today = day(item("leave", "18:45")))))
        // refreshed at 16:20: old from 17:21 on
        assertEquals(now.withMinute(21), next(newest = now.withHour(16).withMinute(20)))
        // never in a hurry, always ahead
        assertEquals(now.plusMinutes(5), next(FrontFacts(today = day(item("event", "17:01")))))
        assertEquals(LocalDateTime.of(2026, 3, 11, 0, 1), next(at = now.withHour(23)))
    }

    @Test fun staysOffTheLockScreen() {
        val f = listOf("src/main/res", "app/src/main/res").map(::File).first { it.exists() }
        assertTrue("not_keyguard" in File(f, "xml-v36/widget_board.xml").readText())
    }
}
