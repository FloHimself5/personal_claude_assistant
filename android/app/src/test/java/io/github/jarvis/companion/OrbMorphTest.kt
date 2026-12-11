package io.github.jarvis.companion

import io.github.jarvis.companion.ui.OrbColor
import io.github.jarvis.companion.ui.OrbLogic
import io.github.jarvis.companion.ui.OrbMorph
import io.github.jarvis.companion.ui.OrbState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs
import kotlin.math.sqrt

class OrbMorphTest {
    private val accent = 197f
    private fun t(s: OrbState, dots: Int = 0) = OrbMorph.target(s, dots, accent, true)
    private fun morph(s: OrbState = OrbState.IDLE) = OrbMorph(s, t(s))
    private fun run(m: OrbMorph, seconds: Float, level: Float = 0f) {
        repeat((seconds * 60).toInt()) { m.step(1 / 60f, level) }
    }

    @Test
    fun settlesOnTheTargetWithinAboutHalfASecond() {
        val m = morph()
        m.setTarget(OrbState.THINKING, t(OrbState.THINKING))
        run(m, .6f)
        val goal = t(OrbState.THINKING)
        val body = OrbMorph.P_BODY
        val start = t(OrbState.IDLE)[body]
        // ≥ 90 % of the way for shape after 0.6 s, fully there after 2 s
        assertTrue(abs(m.v[body] - goal[body]) < .1f * abs(goal[body] - start))
        run(m, 2f)
        for (i in 0 until OrbMorph.N) assertEquals("param $i", goal[i], m.v[i], 1e-3f)
    }

    @Test
    fun interruptedTransitionContinuesFromCurrentValuesWithoutJumps() {
        val m = morph()
        m.setTarget(OrbState.RECORDING, t(OrbState.RECORDING))
        run(m, .15f)
        val before = m.v.copyOf()
        m.step(1 / 60f, 0f)
        val mid = m.v.copyOf()
        // change mind mid-flight: the next frame continues from the mid values with the same velocity
        // (no snap back, no jump, no kink beyond one frame of spring acceleration)
        val a = t(OrbState.IDLE)
        val b = t(OrbState.RECORDING)
        val c = t(OrbState.THINKING)
        m.setTarget(OrbState.THINKING, c)
        m.step(1 / 60f, 0f)
        for (i in 0 until OrbMorph.N) {
            val range = maxOf(abs(a[i] - b[i]), abs(b[i] - c[i]), abs(a[i] - c[i]), 1e-3f)
            val kink = abs((m.v[i] - mid[i]) - (mid[i] - before[i]))
            assertTrue("param $i kinked", kink < .06f * range)
            assertTrue("param $i jumped", abs(m.v[i] - mid[i]) < .25f * range)
        }
    }

    @Test
    fun recordingArrivesInAboutFourHundredMilliseconds() {
        val m = morph()
        val goal = t(OrbState.RECORDING)
        val from = t(OrbState.IDLE)
        m.setTarget(OrbState.RECORDING, goal)
        run(m, .4f)
        val c = OrbMorph.colour(OrbMorph.C_CORE1) + 1
        assertTrue((m.v[c] - from[c]) / (goal[c] - from[c]) > .9f)
    }

    @Test
    fun noOvershootFromRest() {
        val m = morph()
        val goal = t(OrbState.LISTENING)
        m.setTarget(OrbState.LISTENING, goal)
        val start = t(OrbState.IDLE)[OrbMorph.P_BODY]
        repeat(200) {
            m.step(1 / 60f, 0f)
            assertTrue(m.v[OrbMorph.P_BODY] in start..goal[OrbMorph.P_BODY] + 1e-4f)
        }
    }

    @Test
    fun colourPathRunsThroughOklabNotRgbAndLagsTheShape() {
        val m = morph()
        val goal = t(OrbState.NEEDS_YOU)
        m.setTarget(OrbState.NEEDS_YOU, goal)
        run(m, .3f)
        val body = OrbMorph.P_BODY
        val c = OrbMorph.colour(OrbMorph.C_CORE1)
        val from = t(OrbState.IDLE)
        fun frac(i: Int) = (m.v[i] - from[i]) / (goal[i] - from[i])
        // colour is a bit slower than the shape
        assertTrue(frac(c) < frac(body) || abs(goal[body] - from[body]) < 1e-6f)
        // all colour channels move together along a straight OKLab line (same fraction per channel)
        assertEquals(frac(c), frac(c + 1), 1e-3f)
        assertEquals(frac(c), frac(c + 2), 1e-3f)
        val rgb = FloatArray(3)
        OrbColor.oklabToRgb(m.v, c, rgb)
        assertTrue(rgb.all { it in 0f..1f })
    }

    @Test
    fun oklabRoundTrip() {
        val v = FloatArray(3)
        OrbColor.hslToRgb(197f, .85f, .44f, v)
        val rgb = v.copyOf()
        OrbColor.rgbToOklab(v)
        val back = FloatArray(3)
        OrbColor.oklabToRgb(v, 0, back)
        for (i in 0..2) assertEquals(rgb[i], back[i], 1e-3f)
        OrbColor.hslToRgb(0f, 0f, 1f, v)
        OrbColor.rgbToOklab(v)
        assertEquals(1f, v[0], 1e-3f) // white has L = 1
    }

    @Test
    fun recordingTurnsClearlyRedButKeepsSize() {
        val idle = t(OrbState.IDLE)
        val rec = t(OrbState.RECORDING)
        val c = OrbMorph.colour(OrbMorph.C_CORE1)
        fun hueDist(x: FloatArray, y: FloatArray) = sqrt((x[c + 1] - y[c + 1]).let { it * it } + (x[c + 2] - y[c + 2]).let { it * it })
        // a full rose orb (the old recording look), for comparison
        val rose = OrbMorph.target(OrbState.IDLE, 0, 347f, true)
        assertTrue(rec[c + 1] > idle[c + 1]) // a* rises toward red: warmer
        assertTrue(rec[c] >= idle[c]) // a little brighter
        assertTrue(hueDist(rec, rose) < hueDist(rec, idle)) // clearly red now (user asked for more red)
        assertTrue(rec[OrbMorph.P_BODY] > idle[OrbMorph.P_BODY])
        assertTrue(rec[OrbMorph.P_BODY] < idle[OrbMorph.P_BODY] * 1.1f) // no size pop
    }

    @Test
    fun phasesNeverResetOnStateChange() {
        val m = morph()
        run(m, 1.3f)
        val angle = m.moonAngle[0]
        val breath = m.breath
        m.setTarget(OrbState.NEEDS_YOU, t(OrbState.NEEDS_YOU))
        m.step(1 / 60f, 0f)
        assertTrue(abs(m.moonAngle[0] - angle) < .1f) // keeps its orbit angle
        assertTrue(abs(m.breath - breath) < .05f)
        // orbit speed eases: right after the change it is still close to idle's
        assertTrue(m.v[OrbMorph.moon(0, OrbMorph.M_SPEED)] < OrbLogic.TAU / 2.4f * .3f)
    }

    @Test
    fun moonsFadeInAndOutIndividuallyAndHiddenCometsWaitBehindTheLead() {
        val m = morph(OrbState.TOOLS)
        val a = { k: Int -> m.v[OrbMorph.moon(k, OrbMorph.M_ALPHA)] }
        assertEquals(0f, a(1), 0f)
        m.setTarget(OrbState.TOOLS, t(OrbState.TOOLS, dots = 2))
        run(m, .1f)
        assertTrue(a(1) in .01f..1f) // fading in
        assertEquals(0f, a(2), 0f) // third agent moon stays hidden
        run(m, 2f)
        assertEquals(1f, a(0), 1e-3f)
        assertEquals(1f, a(1), 1e-3f)
        // comets are hidden in tools and sit right behind the lead moon
        val gap = (m.moonAngle[0] - m.moonAngle[OrbMorph.COMET_FIRST] + 2 * OrbLogic.TAU) % OrbLogic.TAU
        assertEquals(OrbMorph.COMET_GAP, gap, 1e-3f)
        // thinking: comets fade in at their place in the tail; agent moon 2 fades out but keeps orbiting
        val before = m.moonAngle[1]
        m.setTarget(OrbState.THINKING, t(OrbState.THINKING, dots = 2))
        run(m, .1f)
        assertTrue(a(OrbMorph.COMET_FIRST) > OrbMorph.HIDDEN)
        assertTrue(a(1) < 1f)
        assertTrue(m.moonAngle[1] != before)
        run(m, 2f)
        assertEquals(0f, a(1), 1e-3f)
        assertEquals(0f, m.v[OrbMorph.moon(1, OrbMorph.M_SIZE)], 1e-3f) // scaled out too
    }

    @Test
    fun levelFollowerAttacksFastAndReleasesSlowly() {
        val m = morph(OrbState.RECORDING)
        repeat(6) { m.step(1 / 60f, 1f) } // 100 ms
        assertTrue(m.level > .75f)
        repeat(6) { m.step(1 / 60f, 0f) }
        assertTrue(m.level > .5f) // still decaying after 100 ms
        run(m, 1.5f)
        assertTrue(m.level < .01f)
    }

    @Test
    fun snapForReducedMotion() {
        val m = morph()
        val goal = t(OrbState.OFFLINE)
        m.setTarget(OrbState.OFFLINE, goal, snap = true)
        for (i in 0 until OrbMorph.N) assertEquals(goal[i], m.v[i], 0f)
    }

    @Test
    fun colourVersionOnlyMovesWhileColoursMove() {
        val m = morph()
        run(m, .5f)
        val v0 = m.colourVersion
        run(m, .5f)
        assertEquals(v0, m.colourVersion) // at rest: brushes are not rebuilt
        m.setTarget(OrbState.NEEDS_YOU, t(OrbState.NEEDS_YOU))
        m.step(1 / 60f, 0f)
        assertTrue(m.colourVersion > v0)
        assertFalse(m.v.any { it.isNaN() })
    }

    @Test
    fun transitionTourCoversEveryOrderedPairOnce() {
        val tour = OrbLogic.transitionTour()
        assertEquals(listOf(OrbState.IDLE, OrbState.RECORDING, OrbState.THINKING, OrbState.SPEAKING, OrbState.IDLE), tour.take(5))
        val pairs = tour.drop(4).zipWithNext()
        val n = OrbState.entries.size
        assertEquals(n * (n - 1), pairs.size)
        assertEquals(n * (n - 1), pairs.toSet().size)
        assertTrue(pairs.none { it.first == it.second })
        assertEquals(OrbState.IDLE, tour.last())
    }
}
