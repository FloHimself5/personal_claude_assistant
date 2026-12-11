package io.github.jarvis.companion.ui

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/** Colour maths for the orb: HSL → sRGB → OKLab and back, so colours blend perceptually (pure, JVM-testable). */
object OrbColor {
    /** Standard HSL (h degrees, s/l 0..1) to sRGB 0..1 into [out] at [o]. */
    fun hslToRgb(h: Float, s: Float, l: Float, out: FloatArray, o: Int = 0) {
        val hh = ((h % 360f) + 360f) % 360f / 60f
        val c = (1f - abs(2f * l - 1f)) * s
        val x = c * (1f - abs(hh % 2f - 1f))
        val m = l - c / 2f
        val (r, g, b) = when (hh.toInt()) {
            0 -> Triple(c, x, 0f)
            1 -> Triple(x, c, 0f)
            2 -> Triple(0f, c, x)
            3 -> Triple(0f, x, c)
            4 -> Triple(x, 0f, c)
            else -> Triple(c, 0f, x)
        }
        out[o] = r + m
        out[o + 1] = g + m
        out[o + 2] = b + m
    }

    private fun toLin(c: Float): Double = if (c <= .04045f) c / 12.92 else Math.pow((c + .055) / 1.055, 2.4)
    private fun toSrgb(c: Double): Float =
        (if (c <= .0031308) 12.92 * c else 1.055 * Math.pow(c, 1 / 2.4) - .055).toFloat().coerceIn(0f, 1f)

    /** sRGB 0..1 (in place at [o]) → OKLab (L, a, b). */
    fun rgbToOklab(v: FloatArray, o: Int = 0) {
        val r = toLin(v[o]); val g = toLin(v[o + 1]); val b = toLin(v[o + 2])
        val l = Math.cbrt(.4122214708 * r + .5363325363 * g + .0514459929 * b)
        val m = Math.cbrt(.2119034982 * r + .6806995451 * g + .1073969566 * b)
        val s = Math.cbrt(.0883024619 * r + .2817188376 * g + .6299787005 * b)
        v[o] = (.2104542553 * l + .7936177850 * m - .0040720468 * s).toFloat()
        v[o + 1] = (1.9779984951 * l - 2.4285922050 * m + .4505937099 * s).toFloat()
        v[o + 2] = (.0259040371 * l + .7827717662 * m - .8086757660 * s).toFloat()
    }

    /** OKLab at [src]/[o] → sRGB 0..1 (clamped) into [out]. */
    fun oklabToRgb(src: FloatArray, o: Int, out: FloatArray) {
        val ll = src[o].toDouble(); val a = src[o + 1].toDouble(); val bb = src[o + 2].toDouble()
        val l = (ll + .3963377774 * a + .2158037573 * bb).let { it * it * it }
        val m = (ll - .1055613458 * a - .0638541728 * bb).let { it * it * it }
        val s = (ll - .0894841775 * a - 1.2914855480 * bb).let { it * it * it }
        out[0] = toSrgb(4.0767416621 * l - 3.3077115913 * m + .2309699292 * s)
        out[1] = toSrgb(-1.2684380046 * l + 2.6097574011 * m - .3413193965 * s)
        out[2] = toSrgb(-.0041960863 * l - .7034186147 * m + 1.7076147010 * s)
    }
}

/**
 * The orb as ONE living object: every state is a parameter set ([target]); [OrbMorph] eases all parameters from
 * their current on-screen values with critically damped springs (interruptible, velocity kept), and integrates
 * the motion phases (breathing, moon angles, ring spin) on one running clock, so nothing resets on a change.
 */
class OrbMorph(state: OrbState, target: FloatArray) {
    val v = target.copyOf()
    private val vel = FloatArray(N)
    private val goal = target.copyOf()
    private var omega = OMEGA
    private var omegaColour = OMEGA_COLOUR

    /** The state whose parameters are the current goal. */
    var state = state
        private set

    /** Breathing phase 0..1 (integrated, so a period change never jumps). */
    var breath = .31f
        private set
    val moonAngle = FloatArray(MOONS) { if (it in 1..2) it * 2.4f else 0f }
    var spin = 0f
        private set

    /** Low-passed voice level (attack ~60 ms, release ~250 ms). */
    var level = 0f
        private set

    /** Running clock in seconds (for the simulated voice level and the speaking ring flex). */
    var time = 0f
        private set

    /** Bumped whenever a colour moved, so the drawing rebuilds its brushes only then. */
    var colourVersion = 0
        private set
    var moving = false
        private set

    init {
        snapComets()
    }

    /** New goal; transitions touching recording/cancel run a little quicker (~400 ms). [snap]: reduced motion. */
    fun setTarget(s: OrbState, t: FloatArray, snap: Boolean = false) {
        if (s != state) {
            val quick = s in QUICK || state in QUICK
            omega = if (quick) OMEGA_QUICK else OMEGA
            omegaColour = if (quick) OMEGA_QUICK else OMEGA_COLOUR
            state = s
        }
        t.copyInto(goal)
        if (snap) {
            goal.copyInto(v)
            vel.fill(0f)
            colourVersion++
            snapComets()
        }
    }

    fun goal(i: Int) = goal[i]

    /** 0..1 breathing pulse: a sine, blended into a two-beat heartbeat by [P_BEAT]. */
    fun pulse(): Float {
        val sine = .5f + .5f * sin(TAU * breath)
        val b = v[P_BEAT].coerceIn(0f, 1f)
        return if (b <= 0f) sine else sine + (OrbLogic.beatAt(breath) - sine) * b
    }

    /** Advance by [dt] seconds; [levelIn]: the raw voice level 0..1. */
    fun step(dt: Float, levelIn: Float) {
        val d = dt.coerceIn(0f, MAX_DT)
        if (d <= 0f) return
        var left = d
        var colourMoved = false
        var any = false
        while (left > 0f) {
            val h = min(left, SUB_DT)
            for (i in 0 until N) {
                val w = if (i >= P_COLOUR) omegaColour else omega
                val x = v[i]
                val g = goal[i]
                if (x == g && vel[i] == 0f) continue
                vel[i] += (w * w * (g - x) - 2f * w * vel[i]) * h
                v[i] = x + vel[i] * h
                if (abs(v[i] - g) < EPS && abs(vel[i]) < EPS * 10f) {
                    v[i] = g
                    vel[i] = 0f
                }
                any = true
                if (i >= P_COLOUR) colourMoved = true
            }
            left -= h
        }
        moving = any
        if (colourMoved) colourVersion++
        breath = (breath + d / max(v[P_PERIOD], .2f)) % 1f
        for (k in 0 until MOONS) moonAngle[k] = (moonAngle[k] + v[moon(k, M_SPEED)] * d) % TAU
        snapComets()
        // the ring spins while speaking, then settles back to its resting tilt the short way round
        spin = wrapPi(spin + v[P_SPIN] * d)
        val rest = 1f - (v[P_SPIN] / SPIN_SPEED).coerceIn(0f, 1f)
        spin -= spin * rest * (1f - exp(-d / SPIN_RELAX))
        val tau = if (levelIn > level) ATTACK else RELEASE
        level += (levelIn.coerceIn(0f, 1f) - level) * (1f - exp(-d / tau))
        time = (time + d) % LOOP
    }

    /** Hidden comets wait right behind the lead moon, so they fade in at their place in the tail. */
    private fun snapComets() {
        for (k in COMET_FIRST until MOONS) {
            if (v[moon(k, M_ALPHA)] < HIDDEN) moonAngle[k] = moonAngle[0] - COMET_GAP * (k - COMET_FIRST + 1)
        }
    }

    companion object {
        const val TAU = (2 * PI).toFloat()
        const val P_BODY = 0 // core radius / orb size
        const val P_BODY_LEVEL = 1 // core growth per voice level
        const val P_GLOW = 2 // glow radius / core radius
        const val P_GLOW_BREATH = 3 // extra glow radius per pulse
        const val P_GLOW_A = 4 // glow alpha (times the theme's glow alpha)
        const val P_GLOW_A_BREATH = 5
        const val P_GLOW_LEVEL = 6 // glow follows the voice level
        const val P_PERIOD = 7 // breathing period, seconds
        const val P_BEAT = 8 // 0 sine … 1 heartbeat
        const val P_CORE_BREATH = 9
        const val P_FLEX = 10 // speaking: ring 0 flexes with the level
        const val P_SPIN = 11 // ring 0 spin, rad/s
        const val RINGS = 3
        const val R_ALPHA = 0
        const val R_RADIUS = 1
        const val R_TILT = 2
        const val R_ROT = 3
        const val R_WIDTH = 4
        const val R_DASH = 5
        private const val R_N = 6
        const val P_RING = 12
        const val MOONS = 5
        const val M_ALPHA = 0
        const val M_SIZE = 1
        const val M_SPEED = 2
        const val M_TRAIL = 3
        private const val M_N = 4
        const val P_MOON = P_RING + RINGS * R_N
        const val COMET_FIRST = 3
        const val COMET_GAP = .34f

        /** Ring each moon rides: lead moon and both comets on ring 0, agent moons 2 and 3 on rings 1 and 2. */
        val MOON_RING = intArrayOf(0, 1, 2, 0, 0)
        const val C_GLOW = 0
        const val C_CORE0 = 1
        const val C_CORE1 = 2
        const val C_CORE2 = 3
        const val C_RING = 4
        const val C_DOT = 5
        const val COLOURS = 6
        const val P_COLOUR = P_MOON + MOONS * M_N
        const val N = P_COLOUR + COLOURS * 3

        const val OMEGA = 9.5f // ~95 % in 0.5 s
        const val OMEGA_COLOUR = 7.2f // ~95 % in 0.65 s
        const val OMEGA_QUICK = 11.5f // ~95 % in 0.4 s

        /** Compose spring stiffness with the same feel (omega²), for the 150 ↔ 56 dp collapse. */
        const val STIFFNESS = OMEGA * OMEGA
        const val SPIN_SPEED = .12f
        private const val SPIN_RELAX = 1.2f
        private const val ATTACK = .06f
        private const val RELEASE = .25f
        private const val MAX_DT = .1f
        private const val SUB_DT = .008f
        private const val EPS = 1e-4f
        const val HIDDEN = .02f
        private const val LOOP = 3600f
        private val QUICK = setOf(OrbState.RECORDING, OrbState.CANCEL)

        fun ring(i: Int, f: Int) = P_RING + i * R_N + f
        fun moon(k: Int, f: Int) = P_MOON + k * M_N + f
        fun colour(c: Int) = P_COLOUR + c * 3

        private fun wrapPi(a: Float): Float {
            var x = a % TAU
            if (x > PI) x -= TAU
            if (x < -PI) x += TAU
            return x
        }

        /** Theme lightness (percent): core stops, glow, rim. */
        private fun lightness(dark: Boolean) =
            if (dark) floatArrayOf(84f, 44f, 16f, 62f, 80f) else floatArrayOf(72f, 32f, 12f, 42f, 34f)

        /** The six palette colours of [hu] as OKLab into [out] from [P_COLOUR]. */
        private fun palette(hu: OrbHue, dim: Boolean, dark: Boolean, out: FloatArray) {
            val (l0, l1, l2, gl, rim) = lightness(dark).toList()
            val lb = if (dim) -6f else 0f
            fun put(c: Int, s: Float, l: Float) {
                val o = colour(c)
                OrbColor.hslToRgb(hu.h, s.coerceIn(0f, 1f), (l / 100f).coerceIn(0f, 1f), out, o)
                OrbColor.rgbToOklab(out, o)
            }
            put(C_GLOW, hu.s, gl)
            put(C_CORE0, hu.s, l0 + lb)
            put(C_CORE1, hu.s * .95f, l1 + lb * .6f)
            put(C_CORE2, hu.s, l2)
            put(C_RING, hu.s, rim)
            put(C_DOT, hu.s, rim + 8f)
        }

        /** Every parameter of state [s] (its "pose"); [dots]: running agents (0..3). */
        fun target(s: OrbState, dots: Int, accentHue: Float, dark: Boolean): FloatArray {
            val t = FloatArray(N)
            // resting geometry of rings that are hidden (so they only fade, never fly in)
            for (i in 0 until RINGS) {
                t[ring(i, R_RADIUS)] = .44f - .035f * i
                t[ring(i, R_TILT)] = .42f - .1f * i
                t[ring(i, R_ROT)] = -.25f + 1.15f * i
                t[ring(i, R_WIDTH)] = 1f
            }
            t[ring(0, R_TILT)] = .38f
            for (k in 0 until MOONS) t[moon(k, M_SPEED)] = toolSpeed(k)
            t[P_CORE_BREATH] = .03f
            fun body(r: Float, period: Float, amp: Float) {
                t[P_BODY] = r
                t[P_PERIOD] = period
                t[P_GLOW] = 1.5625f
                t[P_GLOW_BREATH] = 1.25f * amp
                t[P_GLOW_A] = .75f
                t[P_GLOW_A_BREATH] = .35f
            }
            fun ringOn(i: Int, a: Float, r: Float, tilt: Float, rot: Float) {
                t[ring(i, R_ALPHA)] = a
                t[ring(i, R_RADIUS)] = r
                t[ring(i, R_TILT)] = tilt
                t[ring(i, R_ROT)] = rot
            }
            fun moonOn(k: Int, size: Float, speed: Float, trail: Float, a: Float = 1f) {
                t[moon(k, M_ALPHA)] = a
                t[moon(k, M_SIZE)] = size
                t[moon(k, M_SPEED)] = speed
                t[moon(k, M_TRAIL)] = trail
            }
            val orbitBody = .33f * .88f
            when (s) {
                OrbState.IDLE -> {
                    body(orbitBody, 4.2f, .16f)
                    ringOn(0, .07f, .44f, .38f, -.25f)
                    moonOn(0, 2f, TAU / 14f, 0f)
                }
                OrbState.LISTENING -> {
                    body(.33f, 1.6f, .3f)
                    t[P_BODY_LEVEL] = .16f
                    t[P_GLOW_LEVEL] = .5f
                }
                OrbState.RECORDING -> {
                    // gentle: idle's pose, a little larger and brighter, a faint orbit; the glow follows the mic
                    body(.31f, 1.6f, .14f)
                    t[P_BODY_LEVEL] = .06f
                    t[P_GLOW_LEVEL] = 1f
                    t[P_GLOW_A] = .9f
                    ringOn(0, .04f, .44f, .38f, -.25f)
                    moonOn(0, 2f, TAU / 14f, 0f, .5f)
                }
                OrbState.CANCEL -> body(.33f * .9f, 1.1f, .2f)
                OrbState.THINKING -> {
                    body(.29f, 2.4f, 0f)
                    t[P_GLOW] = 1.7f
                    t[P_GLOW_A] = .8f
                    t[P_GLOW_A_BREATH] = .2f
                    ringOn(0, .14f, .43f, .38f, -.25f)
                    ringOn(1, .07f, .43f, .25f, .9f)
                    moonOn(0, 2.6f, TAU / 1.5f, 7f)
                    moonOn(3, 2.2f, TAU / 1.5f, 7f)
                    moonOn(4, 1.8f, TAU / 1.5f, 7f)
                }
                OrbState.SPEAKING -> {
                    body(orbitBody, 2f, .28f)
                    t[P_BODY_LEVEL] = .16f
                    t[P_GLOW_LEVEL] = .3f
                    ringOn(0, .18f, .43f, .4f, -.25f)
                    t[P_FLEX] = 1f
                    t[P_SPIN] = SPIN_SPEED
                }
                OrbState.TOOLS -> {
                    body(if (dots > 0) orbitBody else .33f, 3.2f, .2f)
                    for (i in 0 until dots.coerceIn(0, RINGS)) {
                        ringOn(i, .12f, .44f - .035f * i, .42f - .1f * i, -.25f + 1.15f * i)
                        moonOn(i, 2.7f, toolSpeed(i), 3f)
                    }
                }
                OrbState.NEEDS_YOU -> {
                    body(orbitBody, 1.8f, .32f)
                    t[P_BEAT] = 1f
                    ringOn(0, .1f, .44f, .38f, -.25f)
                    moonOn(0, 3.5f, TAU / 2.4f, 5f)
                }
                OrbState.OFFLINE -> {
                    body(.29f, 6f, 0f)
                    t[P_GLOW] = 1.7f
                    t[P_GLOW_A] = .4f
                    t[P_GLOW_A_BREATH] = 0f
                    t[P_CORE_BREATH] = .012f
                    ringOn(0, .22f, .44f, .38f, -.25f)
                    t[ring(0, R_DASH)] = 1f
                }
            }
            if (t[moon(0, M_SPEED)] == toolSpeed(0) && t[moon(0, M_ALPHA)] == 0f) t[moon(0, M_SPEED)] = TAU / 14f
            for (k in COMET_FIRST until MOONS) if (t[moon(k, M_ALPHA)] == 0f) t[moon(k, M_SPEED)] = t[moon(0, M_SPEED)]
            val dim = s == OrbState.OFFLINE || s == OrbState.CANCEL
            if (s == OrbState.RECORDING) {
                // the accent, its hue turned a little toward a warm tint (OKLCh: chroma and lightness kept, so it
                // never greys out on the way), then lifted a touch
                palette(OrbLogic.hue(OrbState.IDLE, accentHue), false, dark, t)
                val warm = FloatArray(N)
                palette(OrbLogic.hue(OrbState.RECORDING, accentHue), false, dark, warm)
                for (c in 0 until COLOURS) {
                    val o = colour(c)
                    val chroma = hypot(t[o + 1], t[o + 2])
                    val h = atan2(t[o + 2], t[o + 1])
                    val h2 = h + wrapPi(atan2(warm[o + 2], warm[o + 1]) - h) * WARM
                    t[o] += LIFT
                    t[o + 1] = chroma * cos(h2)
                    t[o + 2] = chroma * sin(h2)
                }
            } else {
                palette(OrbLogic.hue(s, accentHue), dim, dark, t)
            }
            return t
        }

        /** How far recording leans from the accent toward the warm (red) tint; .75 = clearly red, still eased. */
        const val WARM = .75f
        private const val LIFT = .03f

        private fun toolSpeed(k: Int): Float = when (k) {
            1 -> -TAU / 8f
            2 -> TAU / 10f
            else -> TAU / 6f
        }
    }
}
