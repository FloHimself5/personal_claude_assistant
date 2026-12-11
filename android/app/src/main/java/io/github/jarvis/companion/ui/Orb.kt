package io.github.jarvis.companion.ui

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.waitForUpOrCancellation
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.graphics.drawscope.withTransform
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.currentStateAsState
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.NowStrip
import kotlinx.coroutines.delay
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin

/**
 * The glowing orb, push-to-talk: recording starts on finger down ([onDown] returns whether it did), finger
 * movement reports the distance from the down point to [onMove] (cancel threshold 120 dp), release → [onUp];
 * a cancelled gesture or the orb leaving the screen → [onAbort]. [level]: mic level 0..1 while voiced.
 */
@Composable
fun Orb(
    state: OrbState,
    level: Float,
    onDown: () -> Boolean,
    onMove: (distance: Float, threshold: Float) -> Unit,
    onUp: () -> Unit,
    onAbort: () -> Unit,
    modifier: Modifier = Modifier,
    agents: Int = 0,
    diameter: Dp = NowStrip.ORB_FULL.dp,
) {
    val down by rememberUpdatedState(onDown)
    val move by rememberUpdatedState(onMove)
    val up by rememberUpdatedState(onUp)
    val abort by rememberUpdatedState(onAbort)
    val voiceCd = stringResource(R.string.ui_cd_voice_ptt)
    OrbCanvas(
        state,
        level,
        agents = agents,
        diameter = diameter,
        modifier = modifier
            .pointerInput(Unit) {
                val threshold = 120.dp.toPx()
                awaitEachGesture {
                    val first = awaitFirstDown(requireUnconsumed = false)
                    first.consume()
                    if (!down()) {
                        waitForUpOrCancellation()
                        return@awaitEachGesture
                    }
                    var done = false
                    try {
                        while (true) {
                            val ev = awaitPointerEvent()
                            val c = ev.changes.firstOrNull { it.id == first.id }
                            if (c == null) break // pointer gone without an up: treat as cancelled
                            if (!c.pressed) {
                                c.consume()
                                done = true
                                up()
                                break
                            }
                            if (c.isConsumed) break // a parent took over the gesture
                            move((c.position - first.position).getDistance(), threshold)
                            c.consume()
                        }
                    } finally {
                        // also runs when the orb leaves the composition (keyboard opened, tab switched)
                        if (!done) abort()
                    }
                }
            }
            .semantics {
                role = Role.Button
                contentDescription = voiceCd
                stateDescription = state.name.lowercase()
            },
    )
}

/**
 * Drawing only: one Canvas, one time source (an infinite transition read in the draw lambda, so frames
 * redraw without recomposing). Runs only while the screen is started and motion is allowed; with reduced
 * motion every state is a frozen pose in its colour. State changes crossfade in ~300 ms.
 * [simulate]: drive voiced states with a simulated level (debug gallery).
 */
@Composable
fun OrbCanvas(
    state: OrbState,
    level: Float,
    modifier: Modifier = Modifier,
    agents: Int = 0,
    diameter: Dp = NowStrip.ORB_FULL.dp,
    simulate: Boolean = false,
) {
    val reduced = LocalReducedMotion.current
    val lifecycle by LocalLifecycleOwner.current.lifecycle.currentStateAsState()
    val animate = !reduced && lifecycle.isAtLeast(Lifecycle.State.STARTED)
    val time: State<Float>? = if (animate) {
        rememberInfiniteTransition(label = "orb").animateFloat(
            0f, LOOP_S, infiniteRepeatable(tween((LOOP_S * 1000).toInt(), easing = LinearEasing)), label = "t",
        )
    } else {
        null
    }
    val lv by animateFloatAsState(level, tween(if (reduced) 0 else 100), label = "level")
    // crossfade: the previous state fades out while the new one fades in
    var shown by remember { mutableStateOf(state) }
    var prev by remember { mutableStateOf<OrbState?>(null) }
    val fade = remember { Animatable(1f) }
    LaunchedEffect(state, reduced) {
        if (state == shown) return@LaunchedEffect
        if (reduced) {
            shown = state
            prev = null
            return@LaunchedEffect
        }
        prev = shown
        shown = state
        fade.snapTo(0f)
        fade.animateTo(1f, tween(FADE_MS))
        prev = null
    }
    val dark = Appearance.dark
    val hue = Appearance.accent.hue
    val paints = remember(dark, hue) { OrbPaints(hue, dark) }
    val dots = OrbLogic.orbitDots(agents)
    Canvas(modifier.size(diameter)) {
        val t = time?.value ?: FROZEN_T
        fun levelFor(s: OrbState) = when {
            !OrbLogic.voiced(s) -> 0f
            time == null -> FROZEN_LEVEL
            s == OrbState.SPEAKING || simulate -> OrbLogic.simulatedLevel(t)
            else -> lv
        }
        translate(size.width / 2, size.height / 2) {
            val p = prev
            if (p != null) {
                val x = fade.value
                val e = x * x * (3 - 2 * x)
                drawState(paints, p, t, levelFor(p), dots, 1f - e)
                drawState(paints, shown, t, levelFor(shown), dots, e)
            } else {
                drawState(paints, shown, t, levelFor(shown), dots, 1f)
            }
        }
    }
}

private const val LOOP_S = 3600f
private const val FADE_MS = 300
private const val FROZEN_T = 1.3f
private const val FROZEN_LEVEL = .45f
private const val S150 = 150f

/** Brushes per state for one accent and theme, built once (unit radius, drawn under a scale). */
private class OrbPaints(accentHue: Float, dark: Boolean) {
    // lightness (percent) per theme: core stops, glow, glow alpha, rim, highlight alpha
    val c0 = if (dark) 84f else 72f
    val c1 = if (dark) 44f else 32f
    val c2 = if (dark) 16f else 12f
    val gl = if (dark) 62f else 42f
    val ga = if (dark) .45f else .32f
    val rim = if (dark) 80f else 34f
    val hl = if (dark) .22f else .3f
    private val all = OrbState.entries.map { s -> StatePaint(OrbLogic.hue(s, accentHue), s == OrbState.OFFLINE || s == OrbState.CANCEL) }
    operator fun get(s: OrbState) = all[s.ordinal]

    val highlight = Brush.radialGradient(
        0f to Color.White.copy(alpha = hl), 1f to Color.White.copy(alpha = 0f), center = Offset.Zero, radius = .34f,
    )
    val dash = Stroke(width = 1f, pathEffect = PathEffect.dashPathEffect(floatArrayOf(3f, 5f)))

    inner class StatePaint(hu: OrbHue, dim: Boolean) {
        private val lb = if (dim) -6f else 0f
        val glow = Brush.radialGradient(
            0f to hsl(hu.h, hu.s, gl, 1f), .55f to hsl(hu.h, hu.s, gl, .4f), 1f to hsl(hu.h, hu.s, gl, 0f),
            center = Offset.Zero, radius = 1f,
        )
        val core = Brush.radialGradient(
            0f to hsl(hu.h, hu.s, c0 + lb), .55f to hsl(hu.h, hu.s * .95f, c1 + lb * .6f), 1f to hsl(hu.h, hu.s, c2),
            center = Offset(-.2f, -.3f), radius = 1.3f,
        )
        val ring = hsl(hu.h, hu.s, rim)
        val dot = hsl(hu.h, hu.s, rim + 8f)
        val dotGlow = hsl(hu.h, hu.s, gl)
    }

    companion object {
        fun hsl(h: Float, s: Float, l: Float, a: Float = 1f) =
            Color.hsl(((h % 360f) + 360f) % 360f, s.coerceIn(0f, 1f), (l / 100f).coerceIn(0f, 1f), a.coerceIn(0f, 1f))
    }
}

/** One state in its style; origin = orb centre, [alpha] multiplies everything (crossfade). */
private fun DrawScope.drawState(paints: OrbPaints, s: OrbState, t: Float, lv: Float, dots: Int, alpha: Float) {
    if (alpha <= 0.001f) return
    val sz = size.minDimension
    when (OrbLogic.style(s)) {
        OrbStyle.A -> drawBody(paints, s, t, lv, alpha)
        OrbStyle.C -> {
            val pal = paints[s]
            val off = s == OrbState.OFFLINE
            val p = .5f + .5f * sin(OrbLogic.TAU * t / OrbLogic.period(s))
            val r = sz * .29f
            unitCircle(pal.glow, min(r * 1.7f, sz / 2), alpha * paints.ga * if (off) .4f else .8f + .2f * p)
            ringsC(paints, s, t, false, alpha)
            unitCircle(pal.core, r, alpha)
            highlight(paints, r, alpha)
            ringsC(paints, s, t, true, alpha)
        }
        OrbStyle.H -> {
            val has = s != OrbState.TOOLS || dots > 0
            if (has) ringsH(paints, s, t, lv, dots, false, alpha)
            scale(if (has) .88f else 1f, Offset.Zero) { drawBody(paints, s, t, lv, alpha) }
            if (has) ringsH(paints, s, t, lv, dots, true, alpha)
        }
    }
}

/** Style A: the breathing body (glow swell + core), size follows [lv]; needs-you beats twice then rests. */
private fun DrawScope.drawBody(paints: OrbPaints, s: OrbState, t: Float, lv: Float, alpha: Float) {
    val pal = paints[s]
    val sz = size.minDimension
    val p = if (s == OrbState.NEEDS_YOU) OrbLogic.beat(t, 1.8f) else .5f + .5f * sin(OrbLogic.TAU * t / OrbLogic.period(s))
    val off = s == OrbState.OFFLINE
    val grow = when (s) {
        OrbState.RECORDING -> .05f
        OrbState.CANCEL -> -.1f
        else -> 0f
    }
    val r = sz * .33f * (1f + .16f * lv + grow)
    val glowR = min(r * (1.25f + OrbLogic.amp(s) * p) * 1.25f, sz / 2)
    unitCircle(pal.glow, glowR, alpha * paints.ga * (.75f + .35f * p) * if (off) .5f else 1f)
    unitCircle(pal.core, r * (1f + .03f * p), alpha)
    highlight(paints, r, alpha)
}

private fun DrawScope.unitCircle(brush: Brush, r: Float, alpha: Float) {
    if (r <= 0f) return
    scale(r, Offset.Zero) { drawCircle(brush, radius = 1f, center = Offset.Zero, alpha = alpha.coerceIn(0f, 1f)) }
}

/** The soft light spot top left. */
private fun DrawScope.highlight(paints: OrbPaints, r: Float, alpha: Float) = withTransform({
    translate(-.3f * r, -.38f * r)
    rotate(-28.6f, Offset.Zero)
    scale(r, r * .6f, Offset.Zero)
}) { drawCircle(paints.highlight, radius = .34f, center = Offset.Zero, alpha = alpha) }

/** Size unit: prototype pixels at 150 dp, shrinking a little less than the orb so 56 dp stays legible. */
private fun DrawScope.unit(): Float = density * (.55f + .45f * size.minDimension / (S150 * density))

/** Style C's rings for thinking (three comets) and offline (dashed, still). */
private fun DrawScope.ringsC(paints: OrbPaints, s: OrbState, t: Float, front: Boolean, alpha: Float) {
    val sz = size.minDimension
    val pal = paints[s]
    when (s) {
        OrbState.THINKING -> {
            ring(pal, sz * .43f, .38f, -.25f, .14f, 1f, front, alpha)
            for (i in 0 until 3) dot(pal, sz * .43f, .38f, -.25f, t * OrbLogic.TAU / 1.5f - i * .34f, 2.6f - i * .4f, 7, front, alpha)
            ring(pal, sz * .43f, .25f, .9f, .07f, 1f, front, alpha)
        }
        OrbState.OFFLINE -> ring(pal, sz * .44f, .38f, -.25f, .22f, 1f, front, alpha, paints.dash)
        else -> Unit
    }
}

/** The hybrid's orbits: one faint moon (idle), a flexing ring (speaking), a moon per agent (tools), a bright moon (needs you). */
private fun DrawScope.ringsH(paints: OrbPaints, s: OrbState, t: Float, lv: Float, dots: Int, front: Boolean, alpha: Float) {
    val sz = size.minDimension
    val pal = paints[s]
    val r0 = sz * .44f
    when (s) {
        OrbState.IDLE -> {
            ring(pal, r0, .38f, -.25f, .07f, 1f, front, alpha)
            dot(pal, r0, .38f, -.25f, t * OrbLogic.TAU / 14f, 2f, 0, front, alpha)
        }
        OrbState.SPEAKING -> {
            val m = 1f + .08f * lv * sin(t * 9f)
            ring(pal, sz * .43f * m, .4f, -.25f + t * .12f, .18f + .4f * lv, 1f + 1.6f * lv, front, alpha)
        }
        OrbState.TOOLS -> for (i in 0 until dots) {
            val r = sz * (.44f - .035f * i)
            val tilt = .42f - .1f * i
            val rot = -.25f + i * 1.15f
            ring(pal, r, tilt, rot, .12f, 1f, front, alpha)
            dot(pal, r, tilt, rot, (if (i % 2 == 1) -1f else 1f) * t * OrbLogic.TAU / (6f + 2f * i) + i * 2.4f, 2.7f, 3, front, alpha)
        }
        OrbState.NEEDS_YOU -> {
            ring(pal, r0, .38f, -.25f, .1f, 1f, front, alpha)
            dot(pal, r0, .38f, -.25f, t * OrbLogic.TAU / 2.4f, 3.5f, 5, front, alpha)
        }
        else -> Unit
    }
}

/** Half of a tilted ring: the back half (top) is drawn before the core, the front half after it. */
private fun DrawScope.ring(
    pal: OrbPaints.StatePaint, r: Float, tilt: Float, rotRad: Float, a: Float, w: Float, front: Boolean, alpha: Float,
    dashed: Stroke? = null,
) {
    val u = unit()
    rotate(Math.toDegrees(rotRad.toDouble()).toFloat(), Offset.Zero) {
        drawArc(
            pal.ring.copy(alpha = (a * (if (front) 1f else .6f) * alpha).coerceIn(0f, 1f)),
            startAngle = if (front) 0f else 180f,
            sweepAngle = 180f,
            useCenter = false,
            topLeft = Offset(-r, -r * tilt),
            size = Size(2 * r, 2 * r * tilt),
            style = dashed?.let { Stroke(width = maxOf(1f, w * u), pathEffect = it.pathEffect) } ?: Stroke(width = maxOf(1f, w * u)),
        )
    }
}

/** A moon on a tilted ring at angle [a] with a fading trail of [trail] beads; only the half matching [front]. */
private fun DrawScope.dot(
    pal: OrbPaints.StatePaint, r: Float, tilt: Float, rotRad: Float, a: Float, sizePx: Float, trail: Int, front: Boolean, alpha: Float,
) {
    val u = unit()
    rotate(Math.toDegrees(rotRad.toDouble()).toFloat(), Offset.Zero) {
        for (j in trail downTo 0) {
            val aj = a - j * .07f
            if ((sin(aj) > 0f) != front) continue
            val c = Offset(r * cos(aj), r * tilt * sin(aj))
            val fade = 1f - j / (trail + 1f)
            val s = sizePx * u * (1f - .6f * (1f - fade))
            if (j == 0) drawCircle(pal.dotGlow.copy(alpha = (if (front) .35f else .18f) * alpha), radius = s * 2.6f, center = c)
            drawCircle(pal.dot.copy(alpha = ((if (front) 1f else .55f) * fade * alpha).coerceIn(0f, 1f)), radius = s, center = c)
        }
    }
}

/**
 * Debug gallery (long-press the status card in More, or the @Preview): cycles every orb state at 150 dp and
 * 56 dp, two agents for the tools state, simulated voice level.
 */
@Composable
fun OrbGallery(modifier: Modifier = Modifier, stepMs: Long = 2_500) {
    var i by remember { mutableIntStateOf(0) }
    LaunchedEffect(stepMs) {
        while (true) {
            delay(stepMs)
            i = (i + 1) % OrbState.entries.size
        }
    }
    val s = OrbState.entries[i]
    Column(modifier.background(Jarvis.BgBottom).padding(16.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
            OrbCanvas(s, 0f, agents = 2, diameter = NowStrip.ORB_FULL.dp, simulate = true)
            OrbCanvas(s, 0f, agents = 2, diameter = NowStrip.ORB_SMALL.dp, simulate = true)
        }
        MonoLabel(s.name.lowercase().replace('_', ' ') + " · " + OrbLogic.style(s).name, color = Jarvis.Accent)
    }
}

@Preview(widthDp = 260, heightDp = 220)
@Composable
private fun OrbGalleryPreview() = CompanionTheme { OrbGallery() }
