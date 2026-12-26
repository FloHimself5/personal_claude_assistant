package io.github.jarvis.companion.ui

import kotlin.math.PI
import kotlin.math.exp
import kotlin.math.sin

/** What the orb shows. One state at a time; [OrbLogic.resolve] picks it. */
enum class OrbState { IDLE, LISTENING, RECORDING, CANCEL, THINKING, SPEAKING, TOOLS, NEEDS_YOU, OFFLINE }

/** How a state is drawn: A = breathing body, C = orbits around a smaller core, H = A's body with C's orbits on top. */
enum class OrbStyle { A, C, H }

/** Hue (degrees), saturation (0..1) and a second hue for accents of one state. */
data class OrbHue(val h: Float, val s: Float, val h2: Float)

/** Everything the orb state depends on (plain values, so the resolver is JVM-testable). */
data class OrbInput(
    val cancelArmed: Boolean = false,
    val recording: Boolean = false,
    val listening: Boolean = false,
    val speaking: Boolean = false,
    val sending: Boolean = false,
    val typing: Boolean = false,
    val connected: Boolean = true,
    val needsYou: Boolean = false,
    val agents: Int = 0,
)

/** Pure orb rules: state, style, colours, motion tuning, haptics. Drawing lives in Orb.kt. */
object OrbLogic {
    /** Highest first: the voice states, then offline, thinking, needs-you, running agents. */
    fun resolve(i: OrbInput): OrbState = when {
        i.cancelArmed -> OrbState.CANCEL
        i.recording -> OrbState.RECORDING
        i.listening -> OrbState.LISTENING
        i.speaking -> OrbState.SPEAKING
        !i.connected -> OrbState.OFFLINE
        i.sending || i.typing -> OrbState.THINKING
        i.needsYou -> OrbState.NEEDS_YOU
        i.agents > 0 -> OrbState.TOOLS
        else -> OrbState.IDLE
    }

    /** Inbox kinds that mean "waiting for your answer" (approvals and questions, e.g. autonomy asks). */
    val NEEDS_KINDS = setOf("approval", "question")

    fun needsYou(jobsWaiting: Int, inboxKinds: Collection<String>): Boolean =
        jobsWaiting > 0 || inboxKinds.any { it in NEEDS_KINDS }

    /** The user's picks per state. */
    fun style(s: OrbState): OrbStyle = when (s) {
        OrbState.IDLE, OrbState.SPEAKING, OrbState.TOOLS, OrbState.NEEDS_YOU -> OrbStyle.H
        OrbState.LISTENING, OrbState.RECORDING, OrbState.CANCEL -> OrbStyle.A
        OrbState.THINKING, OrbState.OFFLINE -> OrbStyle.C
    }

    /** States whose size follows a voice level (mic or spoken reply). */
    fun voiced(s: OrbState): Boolean = s == OrbState.LISTENING || s == OrbState.RECORDING || s == OrbState.SPEAKING

    /**
     * A light haptic tick on these moments: a reply arrives (thinking ends), needs-you appears. Recording ticks
     * only on the push-to-talk press-down itself (in the gesture), never on the state change.
     */
    fun buzz(prev: OrbState, next: OrbState): Boolean = prev != next && when {
        next == OrbState.RECORDING -> false
        next == OrbState.NEEDS_YOU -> true
        prev == OrbState.THINKING -> next != OrbState.OFFLINE && next != OrbState.CANCEL
        else -> false
    }

    /** Colours per state; accent-coloured states follow [accentHue] (the prototype is tuned for Blue, 197°). */
    fun hue(s: OrbState, accentHue: Float): OrbHue {
        fun a(d: Float) = ((accentHue + d) % 360f + 360f) % 360f
        return when (s) {
            OrbState.IDLE -> OrbHue(a(0f), .85f, a(0f))
            OrbState.LISTENING -> OrbHue(a(0f), .9f, a(-12f))
            OrbState.RECORDING -> OrbHue(347f, .75f, 330f)
            OrbState.THINKING -> OrbHue(a(3f), .85f, a(65f))
            OrbState.SPEAKING -> OrbHue(a(-9f), .9f, a(8f))
            OrbState.TOOLS -> OrbHue(a(0f), .85f, a(33f))
            OrbState.NEEDS_YOU -> OrbHue(40f, .95f, 25f)
            OrbState.OFFLINE, OrbState.CANCEL -> OrbHue(200f, .16f, 200f)
        }
    }

    /** Hue and saturation of the second light inside the shader's sphere ([OrbUniforms]); equals `hues` in orbgl.js. */
    fun inner(s: OrbState, accentHue: Float): Pair<Float, Float> {
        fun a(d: Float) = ((accentHue + d) % 360f + 360f) % 360f
        return when (s) {
            OrbState.IDLE -> a(16f) to .85f
            OrbState.LISTENING -> a(-14f) to .9f
            OrbState.RECORDING -> 322f to .8f
            OrbState.THINKING -> a(65f) to .85f
            OrbState.SPEAKING -> a(14f) to .9f
            OrbState.TOOLS -> a(40f) to .85f
            OrbState.NEEDS_YOU -> 20f to .95f
            OrbState.OFFLINE, OrbState.CANCEL -> 204f to .14f
        }
    }

    /** How fast the light inside the shader's sphere moves; equals `flow` in orbgl.js. */
    fun flow(s: OrbState): Float = when (s) {
        OrbState.IDLE, OrbState.CANCEL -> .55f
        OrbState.LISTENING -> 1.5f
        OrbState.RECORDING -> 1.8f
        OrbState.THINKING -> 2.6f
        OrbState.SPEAKING -> 1.7f
        OrbState.TOOLS -> 1f
        OrbState.NEEDS_YOU -> .9f
        OrbState.OFFLINE -> .08f
    }

    /** Breathing period in seconds and glow amplitude ("medium" intensity, "normal" speed). */
    fun period(s: OrbState): Float = when (s) {
        OrbState.IDLE -> 4.2f
        OrbState.LISTENING -> 1.6f
        OrbState.RECORDING, OrbState.CANCEL -> 1.1f
        OrbState.THINKING -> 2.4f
        OrbState.SPEAKING -> 2f
        OrbState.TOOLS -> 3.2f
        OrbState.OFFLINE -> 6f
        OrbState.NEEDS_YOU -> 1.8f
    }

    fun amp(s: OrbState): Float = when (s) {
        OrbState.IDLE -> .16f
        OrbState.LISTENING -> .3f
        OrbState.RECORDING, OrbState.CANCEL -> .34f
        OrbState.THINKING -> .26f
        OrbState.SPEAKING -> .28f
        OrbState.TOOLS -> .2f
        OrbState.OFFLINE -> .04f
        OrbState.NEEDS_YOU -> .32f
    }

    /** Heartbeat: two beats (the second weaker), then rest; 0..1. */
    fun beat(t: Float, per: Float): Float = beatAt((t / per) % 1f)

    /** [beat] at a phase 0..1 of the period. */
    fun beatAt(ph: Float): Float {
        fun g(c: Float) = exp(-((ph - c) / .06f).let { it * it })
        return maxOf(g(.08f), .7f * g(.3f))
    }

    /** A gentle, speech-like level (0..1) for a spoken reply when the real audio level is not available. */
    fun simulatedLevel(t: Float): Float {
        fun w(f: Float, ph: Float = 0f) = .5f + .5f * sin(t * f + ph)
        return (.7f * (.12f + .55f * w(2.3f) * w(5.7f, 1.2f) + .28f * w(13.1f) * w(1.1f))).coerceIn(0f, 1f)
    }

    /** Orbit dots shown for running agents: one per agent, at most three. */
    fun orbitDots(agents: Int): Int = agents.coerceIn(0, 3)

    /**
     * Debug gallery's transition tour: idle → recording → thinking → speaking → idle, then an Euler circuit
     * through every ordered pair of states (each transition exactly once), back to idle.
     */
    fun transitionTour(): List<OrbState> {
        val n = OrbState.entries.size
        val next = IntArray(n) // next unused successor per node (skipping itself)
        val out = ArrayList<Int>()
        val stack = ArrayDeque<Int>().apply { addLast(OrbState.IDLE.ordinal) }
        while (stack.isNotEmpty()) { // Hierholzer on the complete digraph
            val u = stack.last()
            if (next[u] == u) next[u]++
            if (next[u] < n) {
                val v = next[u]++
                stack.addLast(v)
            } else {
                out.add(stack.removeLast())
            }
        }
        out.reverse()
        val head = listOf(OrbState.IDLE, OrbState.RECORDING, OrbState.THINKING, OrbState.SPEAKING)
        return head + out.map { OrbState.entries[it] }
    }

    const val TAU = (2 * PI).toFloat()
}
