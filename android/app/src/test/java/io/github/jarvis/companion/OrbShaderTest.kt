package io.github.jarvis.companion

import io.github.jarvis.companion.ui.FrameWatch
import io.github.jarvis.companion.ui.OrbLogic
import io.github.jarvis.companion.ui.OrbMorph
import io.github.jarvis.companion.ui.OrbRender
import io.github.jarvis.companion.ui.OrbState
import io.github.jarvis.companion.ui.OrbUniforms
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** When the shader draws the orb, and what it is told about each state (the kiosk's orbgl.js is the reference). */
class OrbShaderTest {
    private fun wanted(sdk: Int = 34, reduced: Boolean = false, save: Boolean = false, dark: Boolean = true, failed: Boolean = false) =
        OrbRender.shader(sdk, reduced, save, dark, failed)

    @Test fun theCanvasOrbTakesOverWheneverTheShaderShouldNot() {
        assertTrue(wanted())
        assertTrue(wanted(sdk = 33))
        assertFalse("Android 12", wanted(sdk = 32))
        assertFalse("remove animations", wanted(reduced = true))
        assertFalse("battery saver", wanted(save = true))
        assertFalse("light look", wanted(dark = false))
        assertFalse("did not compile or too slow", wanted(failed = true))
    }

    @Test fun smallOrbsStayLight() {
        assertEquals(0f, OrbRender.share(56f), 0f)
        assertEquals(1f, OrbRender.share(92f), 0f)
        assertEquals(1f, OrbRender.share(150f), 0f)
        assertTrue(OrbRender.share(72f) in .3f..0.7f)
    }

    @Test fun thirtyFramesOnlyAtRest() {
        assertTrue(OrbRender.calm(OrbState.IDLE, moving = false))
        assertFalse("still changing", OrbRender.calm(OrbState.IDLE, moving = true))
        for (s in listOf(OrbState.LISTENING, OrbState.RECORDING, OrbState.THINKING, OrbState.SPEAKING, OrbState.TOOLS, OrbState.NEEDS_YOU)) assertFalse("$s", OrbRender.calm(s, false))
    }

    @Test fun slowFramesAreNoticedAndGapsAreNot() {
        fun run(ms: Float, expected: Float) = FrameWatch(frames = 10, warmUp = 2).let { w -> List(12) { w.tick(ms, expected) }.last() }
        assertEquals(FrameWatch.Verdict.OK, run(16.7f, 16.7f))
        assertEquals(FrameWatch.Verdict.SLOW, run(30f, 16.7f))
        assertEquals("30 a second is right at rest", FrameWatch.Verdict.OK, run(33.3f, 33.3f))
        val w = FrameWatch(frames = 3, warmUp = 0)
        assertEquals(FrameWatch.Verdict.NONE, w.tick(5_000f, 16.7f)) // came back from the background
        w.tick(16f, 16.7f); w.tick(16f, 16.7f)
        assertEquals(FrameWatch.Verdict.OK, w.tick(16f, 16.7f))
    }

    /** A settled orb in [s]. */
    private fun of(s: OrbState, agents: Int = 0, level: Float = 0f): OrbUniforms {
        val m = OrbMorph(s, OrbMorph.target(s, agents, 197f, true))
        return OrbUniforms(s, 197f).also { it.update(m, 197f, 0f, level) }
    }

    private fun OrbUniforms.ringsOn() = (0..2).count { rings[it * 4 + 3] > .05f }
    private fun OrbUniforms.dotsOn() = (0..4).count { moons[it * 4 + 3] > .05f }

    @Test fun ringsAndDotsPerStateAreTheKiosks() {
        val want = mapOf(
            OrbState.IDLE to (1 to 1), OrbState.LISTENING to (0 to 0), OrbState.RECORDING to (1 to 1), OrbState.CANCEL to (0 to 0),
            OrbState.THINKING to (2 to 3), OrbState.SPEAKING to (1 to 1), OrbState.NEEDS_YOU to (1 to 1), OrbState.OFFLINE to (1 to 0),
        )
        want.forEach { (s, w) -> assertEquals("$s", w, of(s).let { it.ringsOn() to it.dotsOn() }) }
        for (n in 1..3) assertEquals("$n helpers", n to n, of(OrbState.TOOLS, n).let { it.ringsOn() to it.dotsOn() })
    }

    @Test fun strengthsAreCloseToTheKiosks() {
        // orbgl.js: ring alphas .3 idle, .4 thinking, .5 speaking, .14 offline; body .29, listening .325
        assertEquals(.3f, of(OrbState.IDLE).rings[3], .05f)
        assertEquals(.4f, of(OrbState.THINKING).rings[3], .05f)
        assertEquals(.5f, of(OrbState.SPEAKING).rings[3], .05f)
        assertEquals(.14f, of(OrbState.OFFLINE).rings[3], .05f)
        assertEquals(.29f, of(OrbState.IDLE).radius, .015f)
        assertEquals(.325f, of(OrbState.LISTENING).radius, .02f)
    }

    @Test fun theVoiceMovesTheBodyButNeverOutOfThePicture() {
        for (s in listOf(OrbState.LISTENING, OrbState.RECORDING, OrbState.SPEAKING)) {
            val quiet = of(s)
            val loud = of(s, level = 1f)
            assertTrue("$s grows", loud.radius > quiet.radius)
            assertTrue("$s glows", loud.glow > quiet.glow)
            assertTrue("$s wobbles", loud.wobble > quiet.wobble)
            assertTrue("$s stays inside", loud.radius <= .4f)
        }
        assertEquals("a resting orb does not listen", of(OrbState.IDLE).radius, of(OrbState.IDLE, level = 1f).radius, 0f)
    }

    @Test fun coloursFollowTheState() {
        val idle = of(OrbState.IDLE).a
        assertTrue("blue", idle[2] > idle[0] * 3)
        val needs = of(OrbState.NEEDS_YOU).a
        assertTrue("amber", needs[0] > needs[2] * 3)
        val rec = of(OrbState.RECORDING).a
        assertTrue("red", rec[0] > rec[1] * 1.4f && rec[0] > rec[2])
        val off = of(OrbState.OFFLINE).a
        assertTrue("grey", off.max() - off.min() < .15f)
        val think = of(OrbState.THINKING).b
        assertTrue("violet joins", think[2] > think[1] && think[0] > think[1])
    }

    @Test fun everyValueIsFiniteOnEveryTransition() {
        val tour = OrbLogic.transitionTour()
        val m = OrbMorph(tour[0], OrbMorph.target(tour[0], 2, 197f, true))
        val u = OrbUniforms(tour[0], 197f)
        for (s in tour) {
            m.setTarget(s, OrbMorph.target(s, 2, 197f, true))
            repeat(6) {
                m.step(.05f, .7f)
                u.update(m, 197f, .05f)
                val all = u.a.toList() + u.b.toList() + u.hi.toList() + u.deep.toList() + u.rings.toList() + u.moons.toList() + u.trails.toList() + listOf(u.radius, u.wobble, u.glow, u.flow)
                assertTrue("$s", all.all { it.isFinite() })
                assertTrue("$s ring tilt", (0..2).all { u.rings[it * 4 + 1] > 0f })
                assertTrue("$s dot size", (0..4).all { u.moons[it * 4 + 1] > 0f })
            }
        }
    }
}
