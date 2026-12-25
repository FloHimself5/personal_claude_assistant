package io.github.jarvis.companion

import io.github.jarvis.companion.ui.front.StartScreen
import org.junit.Assert.assertEquals
import org.junit.Test

class StartScreenTest {
    @Test
    fun `classic is the start screen until something else is chosen`() {
        assertEquals(StartScreen.CLASSIC, StartScreen.from(null))
        assertEquals(StartScreen.CLASSIC, StartScreen.from("unknown"))
    }

    @Test
    fun `a stored choice stays`() {
        StartScreen.entries.forEach { assertEquals(it, StartScreen.from(it.id)) }
    }
}
