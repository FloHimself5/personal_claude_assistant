package io.github.jarvis.companion

import io.github.jarvis.companion.ui.NavStack
import io.github.jarvis.companion.ui.NavState
import io.github.jarvis.companion.ui.Navigation
import io.github.jarvis.companion.ui.Sections
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.random.Random

/** Where Back and the arrow lead, whatever was visited before: single ways, then many random ones. */
class NavStackWalkTest {
    private val more = NavState(Sections.MORE, null)
    private val jarvis = NavState(Sections.JARVIS, null)
    private val classic = listOf(Sections.JARVIS, Sections.TODAY, Sections.HOME, Sections.MONEY, Sections.MORE)
    private val fresh = listOf(Sections.FRONT, Sections.MORE)

    private fun page(id: String) = NavState(Sections.MORE, id)

    /** A tap on the bar, as CompanionApp does it. */
    private fun NavStack.tap(tab: String, first: String): NavStack {
        val next = Navigation.onTabTap(here, tab)
        return when (tab) {
            first -> home(NavState(tab, next.page))
            here.tab -> up(next)
            else -> tab(next)
        }
    }

    private fun NavStack.tapClassic(tab: String) = tap(tab, Sections.JARVIS)

    private fun NavStack.press(tabs: List<String> = classic) = back(NavState(tabs.first(), null))!!.fit(tabs)

    @Test fun settingsLeftForMoneyAndFoundAgainStillGoesBackToMore() {
        val s = NavStack(jarvis).tapClassic(Sections.MORE).go(page("settings")).tapClassic(Sections.MONEY).tapClassic(Sections.MORE)
        assertEquals(page("settings"), s.here)
        assertEquals(more, s.press().here)
        assertEquals(Sections.MONEY, s.press().press().here.place)
    }

    @Test fun aPageTwoLevelsDownGoesBackLevelByLevelAfterAnotherTab() {
        val s = NavStack(jarvis).tapClassic(Sections.MORE).go(page("settings")).go(page("connections"))
            .tapClassic(Sections.MONEY).tapClassic(Sections.MORE)
        assertEquals(page("settings"), s.press().here)
        assertEquals(more, s.press().press().here)
    }

    @Test fun aPageFromACardGoesBackToTheCardUntilItIsOpenedThroughMore() {
        val s = NavStack(jarvis).tapClassic(Sections.MONEY).go(page("kitchen"))
        assertEquals(Sections.MONEY, s.press().here.place)
        assertEquals(more, s.tapClassic(Sections.TODAY).tapClassic(Sections.MORE).press().here)
    }

    @Test fun theChangeToTheNewLayoutLeavesNoOldTabBehind() {
        val front = NavState(Sections.FRONT, null)
        var s = NavStack(jarvis).tapClassic(Sections.MONEY).tapClassic(Sections.MORE).go(page("settings")).go(page("front_page")).fit(fresh)
        s = s.press(fresh); assertEquals(page("settings"), s.here)
        s = s.press(fresh); assertEquals(more, s.here)
        s = s.press(fresh); assertEquals(front, s.here)
        assertNull(s.back(front))
    }

    @Test fun theFrontPageIsAlwaysTheEnd() {
        val front = NavState(Sections.FRONT, null)
        assertNull(NavStack(front).go(page("kitchen")).go(front).back(front))
    }

    @Test fun randomWalks() {
        repeat(4000) { seed ->
            val r = Random(seed)
            val newLayout = r.nextBoolean()
            val pages = listOf("settings", "connections", "update", "kitchen", "lists", Sections.POST)
            val others = if (newLayout) listOf(Sections.TODAY, Sections.MONEY, Sections.JARVIS) else emptyList()
            var tabs = if (newLayout) fresh else classic
            var start = NavState(tabs.first(), null)
            var s = NavStack(start)
            val openedFrom = HashMap<String, String>() // what a person would remember
            repeat(r.nextInt(3, 40)) {
                val here = s.here.place
                when (r.nextInt(10)) {
                    in 0..3 -> { // a row, a card, a link
                        val p = (pages + others).random(r)
                        if (p != here) if (p in tabs) openedFrom.remove(p) else openedFrom[p] = here
                        s = s.go(if (p in tabs) s.here.copy(tab = p) else page(p))
                    }
                    in 4..6 -> if (!newLayout) { // the bar, or a swipe
                        val t = tabs.random(r)
                        s = if (r.nextBoolean()) s.tap(t, start.tab) else s.tab(s.here.copy(tab = t))
                        openedFrom.remove(t)
                        val p = s.here
                        if (here != p.place && p.tab == Sections.MORE && openedFrom[p.page]?.let { it in tabs } == true) openedFrom[p.page!!] = Sections.MORE
                    } else s = s.go(more)
                    7 -> s.back(start)?.let { s = it.fit(tabs) }
                    8 -> s = NavStack.decode(s.encode())!! // rotation, or Android ended the app
                    else -> if (!newLayout) { // the server offers other sections now
                        tabs = if (r.nextBoolean()) classic else listOf(Sections.JARVIS, Sections.POST, Sections.MONEY, Sections.MORE)
                        start = NavState(tabs.first(), null)
                        s = s.fit(tabs)
                    }
                }
                val now = s.here.place
                assertEquals("listed once, seed $seed", s.places.map { it.place }.distinct(), s.places.map { it.place })
                if (now !in tabs && openedFrom[now] == Sections.MORE) assertEquals("seed $seed: $now", Sections.MORE, s.back(start)?.fit(tabs)?.here?.place)
            }
            var presses = 0
            while (true) {
                val before = s.here.place
                s = s.back(start)?.fit(tabs) ?: break
                assertNotEquals("same page twice, seed $seed", before, s.here.place)
                assertTrue("Back never ends, seed $seed", ++presses < 80)
            }
            assertEquals(start.place, s.here.place)
        }
    }
}
