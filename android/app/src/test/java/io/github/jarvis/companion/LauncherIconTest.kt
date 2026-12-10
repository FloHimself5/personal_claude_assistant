package io.github.jarvis.companion

import io.github.jarvis.companion.ui.LauncherIcon
import io.github.jarvis.companion.ui.LauncherVariant
import org.junit.Assert.assertEquals
import org.junit.Test

class LauncherIconTest {
    @Test
    fun roseForPinkAccent() {
        assertEquals(LauncherVariant.ROSE, LauncherIcon.variantFor("#e879a6"))
        assertEquals(LauncherVariant.ROSE, LauncherIcon.variantFor("#E879A6"))
        assertEquals(LauncherVariant.ROSE, LauncherIcon.variantFor("#ff4fa3"))
    }

    @Test
    fun cyanOtherwise() {
        assertEquals(LauncherVariant.CYAN, LauncherIcon.variantFor("#4cc9f0"))
        assertEquals(LauncherVariant.CYAN, LauncherIcon.variantFor("#4caf50"))
        assertEquals(LauncherVariant.CYAN, LauncherIcon.variantFor(""))
        assertEquals(LauncherVariant.CYAN, LauncherIcon.variantFor("pink"))
        assertEquals(LauncherVariant.CYAN, LauncherIcon.variantFor("#888888"))
    }
}
