package io.github.jarvis.companion.ui

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Build
import android.os.PowerManager
import androidx.annotation.RequiresApi
import androidx.compose.runtime.DisposableEffect
import androidx.compose.ui.graphics.layer.CompositingStrategy
import androidx.compose.ui.graphics.layer.GraphicsLayer
import androidx.compose.ui.graphics.layer.drawLayer
import androidx.compose.ui.graphics.rememberGraphicsLayer
import androidx.compose.ui.layout.boundsInWindow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.IntSize
import androidx.core.content.ContextCompat
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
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
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.CanvasDrawScope
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.graphics.drawscope.withTransform
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.currentStateAsState
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.NowStrip
import kotlinx.coroutines.delay
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.roundToInt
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
 * Drawing only: one Canvas whose draw lambda reads a frame tick (frames redraw without recomposing). Every state
 * is a parameter pose ([OrbMorph.target]); a change springs all parameters from their current on-screen values
 * (interruptible), while breathing, moon angles and ring spin keep running on one clock. Runs only while the
 * screen is started, the orb is on screen and motion is allowed; with reduced motion the pose snaps and nothing moves.
 * Large orbs are drawn by the kiosk's shader ([OrbShaderPaint]) where the phone can ([OrbRender]), else by [drawOrb].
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
    var onScreen by remember { mutableStateOf(true) }
    val animate = !reduced && onScreen && lifecycle.isAtLeast(Lifecycle.State.STARTED)
    val dark = Appearance.dark
    val hue = Appearance.accent.hue
    val dots = OrbLogic.orbitDots(agents)
    val target = remember(state, dots, hue, dark) { OrbMorph.target(state, dots, hue, dark) }
    val morph = remember { OrbMorph(state, target) }
    SideEffect { morph.setTarget(state, target, snap = reduced) }
    val painter = remember(dark) { OrbPainter(dark) }
    val wanted = OrbRender.shader(Build.VERSION.SDK_INT, reduced, rememberPowerSave(), dark, OrbRender.failed) && diameter.value > OrbRender.SMALL_DP
    val shader = remember(wanted) {
        if (!wanted || Build.VERSION.SDK_INT < OrbRender.MIN_SDK) null else runCatching { OrbShaderPaint() }.onFailure { OrbRender.failed = true }.getOrNull()
    }
    val uniforms = remember { OrbUniforms(state, hue).also { it.update(morph, hue, 0f) } }
    val layer = rememberGraphicsLayer()
    var scaleStep by remember { mutableIntStateOf(0) }
    val levelNow by rememberUpdatedState(level)
    val stateNow by rememberUpdatedState(state)
    val simulateNow by rememberUpdatedState(simulate)
    val hueNow by rememberUpdatedState(hue)
    val shaderNow by rememberUpdatedState(shader)
    val frame = remember { mutableLongStateOf(0L) }
    LaunchedEffect(animate) {
        if (!animate) return@LaunchedEffect
        var last = -1L
        var calm = false
        val watch = FrameWatch()
        while (true) {
            withFrameNanos { now ->
                val dt = if (last < 0) 0f else (now - last) / 1e9f
                last = now
                val s = stateNow
                val lin = when {
                    s == OrbState.SPEAKING || (simulateNow && OrbLogic.voiced(s)) -> OrbLogic.simulatedLevel(morph.time)
                    OrbLogic.voiced(s) -> levelNow
                    else -> 0f
                }
                morph.step(dt, lin)
                uniforms.update(morph, hueNow, dt)
                frame.longValue = now
                if (shaderNow != null && watch.tick(dt * 1000f, if (calm) CALM_MS else FRAME_MS) == FrameWatch.Verdict.SLOW) {
                    if (scaleStep < OrbRender.SCALES.lastIndex) scaleStep++ else OrbRender.failed = true
                    watch.reset()
                }
            }
            // 30 pictures a second at rest, 60 otherwise (also on 120 Hz screens): skip to just before the wanted frame
            calm = OrbRender.calm(stateNow, morph.moving)
            delay(if (calm) 24L else 9L)
        }
    }
    Canvas(modifier.size(diameter).onGloballyPositioned { onScreen = it.isAttached && !it.boundsInWindow().isEmpty }) {
        frame.longValue // redraw on every frame tick
        val share = if (shader == null) 0f else OrbRender.share(diameter.value)
        if (share < 1f) translate(size.width / 2, size.height / 2) { drawOrb(painter, morph, if (reduced) FROZEN_LEVEL else morph.level) }
        if (share > 0f && shader != null && Build.VERSION.SDK_INT >= OrbRender.MIN_SDK) drawShader(shader, uniforms, morph.time, share, OrbRender.SCALES[scaleStep], layer)
    }
}

private const val FRAME_MS = 1000f / 60
private const val CALM_MS = 1000f / 30

/** The shader's picture; below full resolution it goes through a smaller [layer] that is stretched. */
@RequiresApi(OrbRender.MIN_SDK)
private fun DrawScope.drawShader(shader: OrbShaderPaint, u: OrbUniforms, time: Float, alpha: Float, scale: Float, layer: GraphicsLayer) {
    val full = size.minDimension
    val px = min(full * scale, OrbRender.MAX_PX.toFloat())
    shader.set(u, px, time)
    shader.paint.alpha = (alpha * 255).roundToInt()
    if (px >= full) {
        drawIntoCanvas { it.nativeCanvas.drawRect(0f, 0f, full, full, shader.paint) }
        return
    }
    layer.compositingStrategy = CompositingStrategy.Offscreen
    layer.record(IntSize(px.roundToInt(), px.roundToInt())) { drawIntoCanvas { it.nativeCanvas.drawRect(0f, 0f, px, px, shader.paint) } }
    scale(full / px.roundToInt(), Offset.Zero) { drawLayer(layer) }
}

/** Battery saver on: the light orb is enough. */
@Composable
private fun rememberPowerSave(): Boolean {
    val ctx = LocalContext.current
    val power = remember(ctx) { ctx.getSystemService(PowerManager::class.java) }
    var on by remember { mutableStateOf(power?.isPowerSaveMode == true) }
    DisposableEffect(ctx) {
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(c: Context?, i: Intent?) { on = power?.isPowerSaveMode == true }
        }
        ContextCompat.registerReceiver(ctx, receiver, IntentFilter(PowerManager.ACTION_POWER_SAVE_MODE_CHANGED), ContextCompat.RECEIVER_NOT_EXPORTED)
        onDispose { ctx.unregisterReceiver(receiver) }
    }
    return on
}

/** One still frame of the orb as a bitmap, for places Compose can't draw in (home-screen widgets). Same drawing as [OrbCanvas]. */
fun orbBitmap(state: OrbState, hue: Float, dark: Boolean, px: Int): android.graphics.Bitmap {
    val bmp = android.graphics.Bitmap.createBitmap(px, px, android.graphics.Bitmap.Config.ARGB_8888)
    val morph = OrbMorph(state, OrbMorph.target(state, 0, hue, dark))
    val canvas = androidx.compose.ui.graphics.Canvas(bmp.asImageBitmap())
    CanvasDrawScope().draw(Density(px / STILL_DP), LayoutDirection.Ltr, canvas, Size(px.toFloat(), px.toFloat())) {
        translate(size.width / 2, size.height / 2) { drawOrb(OrbPainter(dark), morph, FROZEN_LEVEL) }
    }
    return bmp
}

/** The still frame is drawn as if this many dp wide, so its strokes stay visible at widget size. */
private const val STILL_DP = 72f
private const val FROZEN_LEVEL = .45f
private const val S150 = 150f
private const val TRAIL_STEP = .07f
private const val RAD2DEG = (180.0 / Math.PI).toFloat()

/** Theme constants, brushes rebuilt only when a colour moved, and one reusable stroke paint (nothing allocated at rest). */
private class OrbPainter(dark: Boolean) {
    val ga = if (dark) .45f else .32f
    private val hl = if (dark) .22f else .3f
    val highlight = Brush.radialGradient(
        0f to Color.White.copy(alpha = hl), 1f to Color.White.copy(alpha = 0f), center = Offset.Zero, radius = .34f,
    )
    private var version = -1
    private val rgb = FloatArray(3)
    private val cols = Array(OrbMorph.COLOURS) { Color.Black }
    var glow: Brush = highlight
        private set
    var core: Brush = highlight
        private set
    val ring get() = cols[OrbMorph.C_RING]
    val dot get() = cols[OrbMorph.C_DOT]
    val dotGlow get() = cols[OrbMorph.C_GLOW]

    // ring strokes go through one mutable native paint; dash patterns are cached in tenths
    val arc = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
        style = android.graphics.Paint.Style.STROKE
    }
    val rect = android.graphics.RectF()
    val dashes = Array(DASH_STEPS + 1) { i ->
        if (i == 0) null else android.graphics.DashPathEffect(floatArrayOf(3f, 5f * i / DASH_STEPS), 0f)
    }

    fun refresh(m: OrbMorph) {
        if (m.colourVersion == version) return
        version = m.colourVersion
        for (c in 0 until OrbMorph.COLOURS) {
            OrbColor.oklabToRgb(m.v, OrbMorph.colour(c), rgb)
            cols[c] = Color(rgb[0], rgb[1], rgb[2])
        }
        val g = cols[OrbMorph.C_GLOW]
        glow = Brush.radialGradient(
            0f to g, .55f to g.copy(alpha = .4f), 1f to g.copy(alpha = 0f), center = Offset.Zero, radius = 1f,
        )
        core = Brush.radialGradient(
            0f to cols[OrbMorph.C_CORE0], .55f to cols[OrbMorph.C_CORE1], 1f to cols[OrbMorph.C_CORE2],
            center = Offset(-.2f, -.3f), radius = 1.3f,
        )
    }

    companion object {
        const val DASH_STEPS = 10
    }
}

/** The whole orb from the morph's current parameters; origin = orb centre. */
private fun DrawScope.drawOrb(paints: OrbPainter, m: OrbMorph, lv: Float) {
    paints.refresh(m)
    val v = m.v
    val sz = size.minDimension
    val p = m.pulse()
    val r = sz * v[OrbMorph.P_BODY] * (1f + v[OrbMorph.P_BODY_LEVEL] * lv)
    val gLevel = v[OrbMorph.P_GLOW_LEVEL] * lv
    val glowR = min(r * (v[OrbMorph.P_GLOW] + v[OrbMorph.P_GLOW_BREATH] * p) * (1f + .25f * gLevel), sz / 2)
    unitCircle(paints.glow, glowR, paints.ga * (v[OrbMorph.P_GLOW_A] + v[OrbMorph.P_GLOW_A_BREATH] * p + .3f * gLevel))
    orbits(paints, m, lv, front = false)
    unitCircle(paints.core, r * (1f + v[OrbMorph.P_CORE_BREATH] * p), 1f)
    highlight(paints, r)
    orbits(paints, m, lv, front = true)
}

private fun DrawScope.unitCircle(brush: Brush, r: Float, alpha: Float) {
    if (r <= 0f || alpha <= 0f) return
    scale(r, Offset.Zero) { drawCircle(brush, radius = 1f, center = Offset.Zero, alpha = alpha.coerceIn(0f, 1f)) }
}

/** The soft light spot top left. */
private fun DrawScope.highlight(paints: OrbPainter, r: Float) = withTransform({
    translate(-.3f * r, -.38f * r)
    rotate(-28.6f, Offset.Zero)
    scale(r, r * .6f, Offset.Zero)
}) { drawCircle(paints.highlight, radius = .34f, center = Offset.Zero) }

/** Size unit: prototype pixels at 150 dp, shrinking a little less than the orb so 56 dp stays legible. */
private fun DrawScope.unit(): Float = density * (.55f + .45f * size.minDimension / (S150 * density))

/** Ring [i]'s radius in px (ring 0 flexes with the level while speaking). */
private fun DrawScope.ringRadius(m: OrbMorph, i: Int, lv: Float): Float {
    val base = size.minDimension * m.v[OrbMorph.ring(i, OrbMorph.R_RADIUS)]
    return if (i == 0) base * (1f + .08f * lv * m.v[OrbMorph.P_FLEX] * sin(m.time * 9f)) else base
}

private fun ringRot(m: OrbMorph, i: Int): Float = m.v[OrbMorph.ring(i, OrbMorph.R_ROT)] + if (i == 0) m.spin else 0f

/** Back (top) or front (bottom) halves of every visible ring, then of every visible moon with its trail. */
private fun DrawScope.orbits(paints: OrbPainter, m: OrbMorph, lv: Float, front: Boolean) {
    val v = m.v
    val u = unit()
    for (i in 0 until OrbMorph.RINGS) {
        val flex = if (i == 0) v[OrbMorph.P_FLEX] * lv else 0f
        val a = (v[OrbMorph.ring(i, OrbMorph.R_ALPHA)] + .4f * flex) * if (front) 1f else .6f
        if (a <= .002f) continue
        val r = ringRadius(m, i, lv)
        val tilt = v[OrbMorph.ring(i, OrbMorph.R_TILT)]
        val dash = (v[OrbMorph.ring(i, OrbMorph.R_DASH)] * OrbPainter.DASH_STEPS).roundToInt().coerceIn(0, OrbPainter.DASH_STEPS)
        val paint = paints.arc
        paint.color = paints.ring.copy(alpha = a.coerceIn(0f, 1f)).toArgb()
        paint.strokeWidth = maxOf(1f, (v[OrbMorph.ring(i, OrbMorph.R_WIDTH)] + 1.6f * flex) * u)
        paint.pathEffect = paints.dashes[dash]
        paints.rect.set(-r, -r * tilt, r, r * tilt)
        rotate(ringRot(m, i) * RAD2DEG, Offset.Zero) {
            drawIntoCanvas { it.nativeCanvas.drawArc(paints.rect, if (front) 0f else 180f, 180f, false, paint) }
        }
    }
    for (k in 0 until OrbMorph.MOONS) {
        val alpha = v[OrbMorph.moon(k, OrbMorph.M_ALPHA)]
        val sizePx = v[OrbMorph.moon(k, OrbMorph.M_SIZE)] * u
        if (alpha <= OrbMorph.HIDDEN || sizePx <= 0f) continue
        val ri = OrbMorph.MOON_RING[k]
        val r = ringRadius(m, ri, lv)
        val tilt = v[OrbMorph.ring(ri, OrbMorph.R_TILT)]
        val trail = v[OrbMorph.moon(k, OrbMorph.M_TRAIL)].coerceAtLeast(0f)
        val dir = if (v[OrbMorph.moon(k, OrbMorph.M_SPEED)] < 0f) -1f else 1f
        val angle = m.moonAngle[k]
        rotate(ringRot(m, ri) * RAD2DEG, Offset.Zero) {
            for (j in ceil(trail).toInt() downTo 0) {
                val aj = angle - j * TRAIL_STEP * dir
                if ((sin(aj) > 0f) != front) continue
                val c = Offset(r * cos(aj), r * tilt * sin(aj))
                val fade = (1f - j / (trail + 1f)).coerceAtLeast(0f)
                val s = sizePx * (1f - .6f * (1f - fade))
                if (j == 0) {
                    drawCircle(paints.dotGlow.copy(alpha = ((if (front) .35f else .18f) * alpha).coerceIn(0f, 1f)), radius = s * 2.6f, center = c)
                }
                drawCircle(paints.dot.copy(alpha = ((if (front) 1f else .55f) * fade * alpha).coerceIn(0f, 1f)), radius = s, center = c)
            }
        }
    }
}

/**
 * Debug gallery (long-press the status card in More, or the @Preview) at 150 dp and 56 dp, two agents for the
 * tools state, simulated voice level. Two modes: every state in turn, or the transition tour (every ordered
 * pair of states, starting idle → recording → thinking → speaking → idle) every 2 s, to judge the morphs.
 */
@Composable
fun OrbGallery(modifier: Modifier = Modifier, stepMs: Long = 2_000, startTour: Boolean = false) {
    var tour by remember { mutableStateOf(startTour) }
    val seq = remember(tour) { if (tour) OrbLogic.transitionTour() else OrbState.entries.toList() }
    var i by remember(tour) { mutableIntStateOf(0) }
    LaunchedEffect(seq, stepMs) {
        while (true) {
            delay(stepMs)
            i = (i + 1) % seq.size
        }
    }
    val s = seq[i]
    val before = seq[(i - 1 + seq.size) % seq.size]
    fun name(x: OrbState) = x.name.lowercase().replace('_', ' ')
    Column(modifier.background(Jarvis.BgBottom).padding(16.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
            OrbCanvas(s, 0f, agents = 2, diameter = NowStrip.ORB_FULL.dp, simulate = true)
            OrbCanvas(s, 0f, agents = 2, diameter = NowStrip.ORB_SMALL.dp, simulate = true)
        }
        MonoLabel(if (tour) name(before) + " -> " + name(s) else name(s), color = Jarvis.Accent)
        MonoLabel(
            (if (tour) "[x]" else "[ ]") + " auto-cycle transitions",
            Modifier.padding(top = 8.dp).clickable { tour = !tour },
            color = Jarvis.TextMuted,
        )
    }
}

@Preview(widthDp = 260, heightDp = 220)
@Composable
private fun OrbGalleryPreview() = CompanionTheme { OrbGallery() }
