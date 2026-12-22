package io.github.jarvis.companion

import io.github.jarvis.companion.ui.NavStack
import io.github.jarvis.companion.ui.NavState
import io.github.jarvis.companion.ui.Sections
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class NavStackTest {
    private val start = NavState(Sections.JARVIS, null)
    private val today = NavState(Sections.TODAY, null)
    private fun page(id: String?) = NavState(Sections.MORE, id)

    @Test fun backReturnsToWhereTheUserCameFrom() {
        var s = NavStack(start).go(today).go(page("settings")).go(page("appearance"))
        s = s.back(start)!!
        assertEquals(page("settings"), s.here)
        s = s.back(start)!!
        assertEquals(today, s.here)
        s = s.back(start)!!
        assertEquals(start, s.here)
        assertNull(s.back(start))
    }

    @Test fun aNotificationComesBackToThePageItInterrupted() {
        val s = NavStack(start).go(page("kitchen")).go(start)
        assertEquals(page("kitchen"), s.back(start)!!.here)
    }

    @Test fun everyPlaceIsListedOnceSoBackNeverBounces() {
        val s = NavStack(start).go(today).go(page("kitchen")).go(today).go(page("kitchen"))
        assertEquals(listOf(start, today, page("kitchen")), s.places)
    }

    @Test fun aRememberedSubPageIsNotAPlaceOfItsOwn() {
        val s = NavStack(start).go(NavState(Sections.TODAY, "kitchen")).go(today)
        assertEquals(2, s.places.size)
        assertEquals(today, s.here)
    }

    @Test fun upForgetsThePageThatWasLeft() {
        val s = NavStack(start).go(page("kitchen")).up(page(null))
        assertEquals(listOf(start, page(null)), s.places)
        assertEquals(page(null), NavStack(page("kitchen")).up(page(null)).here)
    }

    @Test fun homeClearsTheList() {
        val s = NavStack(start).go(today).home(start)
        assertFalse(s.canGoBack(start))
        assertNull(s.back(start))
    }

    @Test fun withoutHistoryBackGoesToTheStartScreen() {
        val s = NavStack(today)
        assertTrue(s.canGoBack(start))
        assertEquals(start, s.back(start)!!.here)
    }

    @Test fun unpinnedTabsBecomePagesOfMoreAndPinnedPagesBecomeTabs() {
        val tabs = listOf(Sections.JARVIS, "kitchen", Sections.MORE)
        val s = NavStack(start).go(today).go(page("kitchen")).fit(tabs)
        assertEquals(listOf(start, page(Sections.TODAY), NavState("kitchen", null)), s.places)
    }

    @Test fun theListStaysSmall() {
        var s = NavStack(start)
        repeat(60) { s = s.go(page("p$it")) }
        assertEquals(NavStack.MAX, s.places.size)
        assertEquals(page("p59"), s.here)
    }

    @Test fun survivesSaving() {
        val s = NavStack(start).go(today).go(page("kitchen"))
        assertEquals(s, NavStack.decode(s.encode()))
        assertNull(NavStack.decode(emptyList()))
    }
}
