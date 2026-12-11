package io.github.jarvis.companion

import io.github.jarvis.companion.ui.NavState
import io.github.jarvis.companion.ui.Navigation
import io.github.jarvis.companion.ui.Sections
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class NavigationTest {
    @Test fun retapMorePopsToList() {
        assertEquals(NavState(Sections.MORE, null), Navigation.onTabTap(NavState(Sections.MORE, "kitchen"), Sections.MORE))
    }

    @Test fun swipingBackToMoreKeepsSubPage() {
        val away = Navigation.onTabTap(NavState(Sections.MORE, "kitchen"), Sections.TODAY)
        assertEquals("kitchen", away.page)
        assertEquals("kitchen", Navigation.onTabTap(away, Sections.MORE).page)
    }

    @Test fun swipeGate() {
        assertTrue(Navigation.pagerSwipeEnabled(false, 0))
        assertFalse(Navigation.pagerSwipeEnabled(true, 0))
        assertFalse(Navigation.pagerSwipeEnabled(false, 1))
    }
}
