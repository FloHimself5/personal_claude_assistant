package io.github.jarvis.companion

import io.github.jarvis.companion.ui.Accent
import io.github.jarvis.companion.ui.Palettes
import io.github.jarvis.companion.vault.VaultLook
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** The vault screens read in light and dark mode (WCAG AA for every token pair they draw with) and say what they should. */
class VaultLookTest {
    @Test
    fun everyVaultColourPairReachesAA() {
        val bad = mutableListOf<String>()
        for (a in Accent.entries) for (dark in listOf(true, false)) {
            val p = Palettes.resolve(a, dark)
            for ((name, fg, bg) in VaultLook.pairs(p)) {
                val c = Palettes.contrast(fg, bg)
                if (c < Palettes.AA) bad += "${a.id} dark=$dark $name %.2f".format(c)
            }
        }
        assertTrue("below 4.5:1: $bad", bad.isEmpty())
    }

    @Test
    fun glyphsSizesDates() {
        assertEquals("🖼", VaultLook.glyph("image/jpeg"))
        assertEquals("📝", VaultLook.glyph("text/plain"))
        assertEquals("📄", VaultLook.glyph("application/pdf"))
        assertEquals("📦", VaultLook.glyph("application/octet-stream"))
        assertEquals("512 B", VaultLook.size(512))
        assertEquals("2 KB", VaultLook.size(2048))
        assertEquals("1.5 MB", VaultLook.size(1572864))
        assertEquals("2026-01-02", VaultLook.day("2026-01-02T10:00:00+00:00"))
    }

    /** The setup checkbox has its label (it once rendered without one) and the screen uses Jarvis tokens, not defaults. */
    @Test
    fun setupCheckboxIsLabelledAndScreensUseTokens() {
        val module = File(System.getProperty("user.dir") ?: ".").let { if (File(it, "src/main").exists()) it else File(it, "app") }
        fun str(dir: String) = Regex("""<string name="vault_understood">(.*?)</string>""").find(File(module, "src/main/res/$dir/strings.xml").readText())!!.groupValues[1]
        assertTrue(str("values").startsWith("I understand: if I forget this passphrase"))
        assertEquals("Ich habe verstanden: Ohne dieses Passwort lassen sich die Dateien nicht wiederherstellen", str("values-de"))
        val screen = File(module, "src/main/java/io/github/jarvis/companion/vault/VaultScreen.kt").readText()
        assertTrue(screen.contains("jarvisBackground()") && screen.contains("LocalContentColor provides Jarvis.Text"))
        assertTrue(screen.contains("R.string.vault_understood"))
        assertTrue("no hard-coded colours", !Regex("""Color\(0x""").containsMatchIn(screen) && !screen.contains("Color.Black"))
    }
}
