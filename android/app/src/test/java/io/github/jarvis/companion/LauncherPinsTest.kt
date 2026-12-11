package io.github.jarvis.companion

import io.github.jarvis.companion.ui.tools.LauncherPins
import io.github.jarvis.companion.ui.tools.ToolRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class LauncherPinsTest {
    @Test fun capsAtFour() = assertEquals(4, LauncherPins.pick(ToolRegistry.ALL).size)

    @Test fun keepsOrder() =
        assertEquals(listOf("shopping", "home"), LauncherPins.pick(listOf("shopping", "home").map { ToolRegistry.find(it)!! }).map { it.id })

    @Test fun goToRoundTrip() {
        assertEquals("commute", LauncherPins.toolIdOf(LauncherPins.goTo("commute")))
        assertNull(LauncherPins.toolIdOf("today"))
        assertNull(LauncherPins.toolIdOf(null))
    }
}
