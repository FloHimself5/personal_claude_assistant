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

    @Test fun retapScrollsOnlyWithoutSubPage() {
        assertTrue(Navigation.retapScrolls(NavState(Sections.TODAY, null), Sections.TODAY))
        assertTrue(Navigation.retapScrolls(NavState(Sections.MORE, null), Sections.MORE))
        assertFalse(Navigation.retapScrolls(NavState(Sections.MORE, "kitchen"), Sections.MORE))
        assertFalse(Navigation.retapScrolls(NavState(Sections.TODAY, null), Sections.HOME))
    }

    @Test fun settingsFocusMatchesExactKey() {
        assertTrue(io.github.jarvis.companion.ui.SettingsFocus.matches("notifications/quiet", "notifications/quiet"))
        assertFalse(io.github.jarvis.companion.ui.SettingsFocus.matches("notifications/quiet", "notifications/voice"))
        assertFalse(io.github.jarvis.companion.ui.SettingsFocus.matches(null, "notifications/voice"))
    }
}
