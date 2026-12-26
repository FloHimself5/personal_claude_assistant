package io.github.jarvis.companion

import io.github.jarvis.companion.ui.Accent
import io.github.jarvis.companion.ui.LookSetting
import io.github.jarvis.companion.ui.Palettes
import io.github.jarvis.companion.ui.ThemeMode
import io.github.jarvis.companion.ui.isDark
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** The look: always dark by default, the kiosk's colours, one set of controls and icons. */
class LookTest {
    // ---- the setting ----

    @Test fun newInstallsAreAlwaysDark() {
        val m = LookSetting.resolve(null, null)
        assertEquals(ThemeMode.DARK, m)
        assertTrue(m.isDark(systemDark = false))
    }

    @Test fun theOldDefaultBecomesDarkButARealChoiceStays() {
        assertEquals("system was only the default", ThemeMode.DARK, LookSetting.resolve(null, "system"))
        assertEquals(ThemeMode.DARK, LookSetting.resolve(null, "dark"))
        assertEquals("light was chosen", ThemeMode.LIGHT, LookSetting.resolve(null, "light"))
        assertEquals(ThemeMode.DARK, LookSetting.resolve(null, "nonsense"))
    }

    @Test fun followThePhoneSticksAndFollows() {
        val m = LookSetting.resolve("system", "light")
        assertEquals(ThemeMode.SYSTEM, m)
        assertTrue(m.isDark(true))
        assertFalse(m.isDark(false))
        assertEquals("the new key wins", ThemeMode.DARK, LookSetting.resolve("dark", "light"))
    }

    @Test fun calmValuesAreForTheNight() {
        assertEquals(listOf(22, 23, 0, 1, 2, 3, 4, 5), (0..23).filter(LookSetting::calm).sortedBy { (it + 2) % 24 })
    }

    // ---- the colours ----

    private fun hex(v: Long) = "#%06x".format(v and 0xFFFFFF)

    @Test fun blueIsExactlyTheKiosk() {
        val color = JSONObject(File("../../docs/design-system/tokens.json").readText()).getJSONArray("color").let { a -> (0 until a.length()).map(a::getJSONObject) }
        for (night in listOf(false, true)) {
            val p = Palettes.resolve(Accent.BLUE, dark = true, calm = night)
            val got = mapOf(
                "bg0" to p.bgBottom, "bg1" to p.panel, "bg2" to p.surface, "bg3" to p.surfaceStrong, "text" to p.text, "muted" to p.textMuted,
                "accent" to p.accent, "accent-dim" to p.primaryContainer, "on-accent" to p.onAccent, "on" to p.on, "on-on" to p.onOn,
                "ok" to p.ok, "warn" to p.warn, "bad" to p.error, "banner-bad" to p.errorContainer, "banner-warn" to p.warnContainer, "banner-info" to p.infoContainer,
            )
            got.forEach { (name, v) ->
                val want = color.first { it.getString("name") == "color.$name" }.getString(if (night) "night" else "day")
                assertEquals("$name night=$night", want.lowercase(), hex(v))
            }
        }
    }

    @Test fun textReadsOnEveryStep() {
        val pairs = mutableListOf<String>()
        for (a in Accent.entries) for ((dark, calm) in listOf(true to false, true to true, false to false)) {
            val p = Palettes.resolve(a, dark, calm)
            fun ok(name: String, fg: Long, bg: Long) { if (Palettes.contrast(fg, bg) < Palettes.AA) pairs += "${a.id} dark=$dark calm=$calm $name %.2f".format(Palettes.contrast(fg, bg)) }
            for ((n, bg) in listOf("page" to p.bgBottom, "card" to p.panel, "control" to p.surface, "control on control" to p.surfaceStrong)) {
                ok("text/$n", p.text, bg)
                if (dark) ok("muted/$n", p.textMuted, bg)
            }
            ok("accent on card", p.accent, p.panel)
            ok("selected chip", p.bgBottom, p.text)
            ok("on", p.onOn, p.on)
            ok("action chip", if (dark) p.text else p.onPrimaryContainer, p.primaryContainer)
        }
        assertEquals(emptyList<String>(), pairs)
    }

    // ---- one set of controls and icons ----

    private val sources = File("src/main/java").walkTopDown().filter { it.extension == "kt" && "/ui/kit/" !in it.invariantSeparatorsPath }.toList()

    @Test fun screensUseTheAppsOwnControls() {
        val own = "Button|OutlinedButton|FilledTonalButton|FilterChip|Switch|Checkbox|RadioButton|Slider|AlertDialog|ModalBottomSheet|DropdownMenu|SnackbarHost|FloatingActionButton|OutlinedTextField|TextField|Card"
        val re = Regex("""androidx\.compose\.material3\.($own)\b(?!\w)""")
        assertEquals("import these from ui.kit", emptyList<String>(), sources.filter { re.containsMatchIn(it.readText()) }.map { it.name })
    }

    @Test fun iconsComeFromTheLineSet() {
        val re = Regex("""androidx\.compose\.material\.icons""")
        assertEquals("draw it in ui/kit/LineIcons.kt", emptyList<String>(), sources.filter { re.containsMatchIn(it.readText()) }.map { it.name })
    }
}
