package io.github.jarvis.companion

import io.github.jarvis.companion.ui.Accent
import io.github.jarvis.companion.ui.AccentChoice
import io.github.jarvis.companion.ui.Palettes
import io.github.jarvis.companion.ui.ThemeMode
import io.github.jarvis.companion.ui.isDark
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PalettesTest {
    @Test fun everyAccentIsReadableInBothModes() {
        for (a in Accent.entries) for (dark in listOf(true, false)) {
            val p = Palettes.resolve(a, dark)
            val label = "${a.id} dark=$dark"
            fun ok(name: String, fg: Long, bg: Long) =
                assertTrue("$label $name ${Palettes.contrast(fg, bg)}", Palettes.contrast(fg, bg) >= Palettes.AA)
            for (bg in listOf(p.bgTop, p.bgBottom, p.panel)) {
                ok("text", p.text, bg); ok("muted", p.textMuted, bg); ok("accent", p.accent, bg)
                ok("warn", p.warn, bg); ok("ok", p.ok, bg); ok("error", p.error, bg)
            }
            ok("onAccent", p.onAccent, p.accent)
            ok("primaryContainer", p.onPrimaryContainer, p.primaryContainer)
            ok("secondaryContainer", p.onSecondaryContainer, p.secondaryContainer)
            ok("errorContainer", p.onErrorContainer, p.errorContainer)
            ok("onError", p.onError, p.error)
        }
    }

    @Test fun accentsDiffer() {
        assertEquals(Accent.entries.size, Accent.entries.map { Palettes.resolve(it, true).accent }.toSet().size)
        assertEquals(Accent.entries.size, Accent.entries.map { Palettes.resolve(it, false).accent }.toSet().size)
    }

    @Test fun instanceColorFollowsStatus() {
        assertEquals(Accent.PINK, AccentChoice.resolve("instance", "#e91e8c"))
        assertEquals(Accent.GREEN, AccentChoice.resolve("instance", "#22aa55"))
        assertEquals(Accent.ORANGE, AccentChoice.resolve("instance", "#ff8800"))
        assertEquals(Accent.BLUE, AccentChoice.resolve("instance", ""))
        assertEquals(Accent.BLUE, AccentChoice.resolve("instance", "#808080"))
        assertEquals(Accent.BLUE, AccentChoice.resolve("instance", "pink"))
    }

    @Test fun fixedChoiceIgnoresInstanceColor() {
        assertEquals(Accent.TEAL, AccentChoice.resolve("teal", "#e91e8c"))
        assertEquals("instance", AccentChoice.parse(null))
        assertEquals("instance", AccentChoice.parse("nonsense"))
        assertEquals("purple", AccentChoice.parse("purple"))
    }

    @Test fun modeDecidesDark() {
        assertTrue(ThemeMode.SYSTEM.isDark(true)); assertTrue(!ThemeMode.SYSTEM.isDark(false))
        assertTrue(!ThemeMode.LIGHT.isDark(true)); assertTrue(ThemeMode.DARK.isDark(false))
    }
}
