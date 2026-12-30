package io.github.jarvis.companion

import io.github.jarvis.companion.ui.Accent
import io.github.jarvis.companion.ui.LauncherIcon
import io.github.jarvis.companion.ui.LauncherVariant
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class LauncherIconTest {
    @Test fun rose_for_pink_accents() {
        assertEquals(LauncherVariant.ROSE, LauncherIcon.variantFor("#e879a6"))
        assertEquals(LauncherVariant.ROSE, LauncherIcon.variantFor("#E879A6"))
        assertEquals(LauncherVariant.ROSE, LauncherIcon.variantFor("#ff4fa3"))
    }

    @Test fun blue_without_a_usable_colour() {
        assertEquals(LauncherVariant.CYAN, LauncherIcon.variantFor("#4cc9f0"))
        assertEquals(LauncherVariant.CYAN, LauncherIcon.variantFor(""))
        assertEquals(LauncherVariant.CYAN, LauncherIcon.variantFor("pink"))
        assertEquals(LauncherVariant.CYAN, LauncherIcon.variantFor("#888888"))
    }

    @Test fun other_instance_colours_get_their_accent() {
        assertEquals(LauncherVariant.ORB_GREEN, LauncherIcon.variantFor("#4caf50"))
        assertEquals(LauncherVariant.ORB_ORANGE, LauncherIcon.variantFor("#f59e42"))
        assertEquals(Accent.entries.toSet(), Accent.entries.map { LauncherIcon.orbFor(it).look }.toSet())
    }

    @Test fun picker_shows_each_look_once() {
        assertEquals(Accent.entries, LauncherIcon.choices.map { it.look })
    }

    @Test fun every_accent_has_its_own_orb() {
        val orbs = Accent.entries.map { LauncherIcon.orbFor(it) }
        assertEquals(Accent.entries.size, orbs.toSet().size)
        assertEquals(LauncherVariant.ORB_BLUE, LauncherIcon.orbFor(Accent.BLUE))
        assertEquals(LauncherVariant.ORB_TEAL, LauncherIcon.orbFor(Accent.TEAL))
        assertEquals("LauncherOrbPurple", LauncherIcon.orbFor(Accent.PURPLE).alias)
    }

    @Test fun follow_accent_wins_over_manual_and_instance() {
        assertEquals(LauncherVariant.ORB_GREEN, LauncherIcon.choose(true, LauncherVariant.ROSE, Accent.GREEN, "#e879a6"))
    }

    @Test fun off_keeps_classic_behaviour() {
        assertEquals(LauncherVariant.ROSE, LauncherIcon.choose(false, null, Accent.BLUE, "#e879a6"))
        assertEquals(LauncherVariant.CYAN, LauncherIcon.choose(false, null, Accent.PINK, "#4cc9f0"))
        assertEquals(LauncherVariant.ORB_ORANGE, LauncherIcon.choose(false, LauncherVariant.ORB_ORANGE, Accent.BLUE, ""))
    }

    @Test fun parse_ids() {
        assertEquals(LauncherVariant.ORB_PINK, LauncherIcon.parse("orb_pink"))
        assertNull(LauncherIcon.parse("nope"))
        assertNull(LauncherIcon.parse(null))
    }
}
