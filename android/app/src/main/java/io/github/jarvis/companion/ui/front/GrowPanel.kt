package io.github.jarvis.companion.ui.front

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.CubicBezierEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.MotionDurationScale
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.paneTitle
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.util.lerp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.LocalReducedMotion
import kotlinx.coroutines.withContext

/** True inside a section opened from the front page: the panel already shows the title, pages leave out theirs. */
val LocalInPanel = staticCompositionLocalOf { false }

/** Height at the bottom that the orb at the side covers; things pinned to the bottom of a page stay above it. */
val LocalOrbSpace = staticCompositionLocalOf<Dp> { 0.dp }

private val GROW = CubicBezierEasing(.2f, .8f, .2f, 1f)
private val SHRINK = CubicBezierEasing(.4f, 0f, .7f, .4f)
private const val GROW_MS = 420
private const val SHRINK_MS = 300
private const val FADE_MS = 160

/** How far a section is open: 0 = its tile, 1 = the whole panel. */
class PanelMotion(open: Boolean) {
    internal val anim = Animatable(if (open) 1f else 0f)
    internal var closing by mutableStateOf(false)
    val progress get() = anim.value
}

/** Drives [PanelMotion]: grows in 420 ms, shrinks in 300 ms like the kiosk; with "remove animations" a plain short fade. */
@Composable
fun rememberPanelMotion(open: Boolean): PanelMotion {
    val m = remember { PanelMotion(open) }
    val reduced = LocalReducedMotion.current
    LaunchedEffect(open) {
        m.closing = !open
        val target = if (open) 1f else 0f
        // the system setting would skip the animation altogether; a fade is not motion and keeps the change readable
        if (reduced) withContext(object : MotionDurationScale { override val scaleFactor = 1f }) { m.anim.animateTo(target, tween(FADE_MS)) }
        else m.anim.animateTo(target, if (open) tween(GROW_MS, easing = GROW) else tween(SHRINK_MS, easing = SHRINK))
    }
    return m
}

/**
 * A section over the front page: grows out of [origin] (its tile, in root coordinates) and shrinks back into it.
 * [back]: progress 0..1 of a running back gesture. The title bar has Close, and an arrow when there is a page to go back to.
 */
@Composable
fun GrowPanel(
    motion: PanelMotion,
    origin: Rect?,
    back: Float,
    title: String,
    onBack: (() -> Unit)?,
    onClose: () -> Unit,
    modifier: Modifier = Modifier,
    content: @Composable () -> Unit,
) {
    val reduced = LocalReducedMotion.current
    var own by remember { mutableStateOf<Rect?>(null) }
    val shape = RoundedCornerShape(30.dp)
    Column(
        modifier.fillMaxSize().onGloballyPositioned { own = it.boundsInRoot() }.graphicsLayer {
            val p = motion.progress
            if (!reduced) {
                val o = origin
                val me = own
                val gx = if (o != null && me != null && me.width > 0) (o.width / me.width).coerceIn(.05f, .98f) else .9f
                val gy = if (o != null && me != null && me.height > 0) (o.height / me.height).coerceIn(.03f, .98f) else .9f
                if (o != null && me != null) transformOrigin = TransformOrigin(
                    ((o.left - me.left) / (1 - gx) / me.width).coerceIn(-1f, 2f), ((o.top - me.top) / (1 - gy) / me.height).coerceIn(-1f, 2f),
                )
                scaleX = lerp(gx, 1f, p) * (1f - .05f * back)
                scaleY = lerp(gy, 1f, p) * (1f - .05f * back)
            }
            alpha = if (reduced) p else (p / .3f).coerceIn(0f, 1f)
        }
            .clip(shape).background(Front.Low, shape).border(2.dp, Jarvis.Accent.copy(alpha = .7f), shape)
            .semantics { paneTitle = title }
            .padding(2.dp),
    ) {
        Row(Modifier.fillMaxWidth().heightIn(min = 60.dp).padding(start = if (onBack != null) 6.dp else 18.dp, end = 10.dp, top = 6.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            if (onBack != null) IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.back), tint = Jarvis.Accent) }
            Text(
                title, Modifier.weight(1f).semantics { heading() }, style = frontText(26f, FontWeight.SemiBold, 1.15f), color = Front.Text,
                maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
            FrontPill(stringResource(R.string.front_close), onClick = onClose)
        }
        Box(Modifier.weight(1f).fillMaxWidth().clipToBounds()) { content() }
    }
}

/**
 * Room for the orb at the end of any page: once its list cannot scroll further, the page itself slides up by [max] px and
 * comes back first when scrolling the other way. Works for every scrolling page without touching it.
 */
class OrbLift(private val max: Float) : NestedScrollConnection {
    var offset by mutableFloatStateOf(0f)
        private set

    override fun onPreScroll(available: Offset, source: NestedScrollSource): Offset {
        if (available.y <= 0f || offset <= 0f) return Offset.Zero
        val c = minOf(available.y, offset)
        offset -= c
        return Offset(0f, c)
    }

    override fun onPostScroll(consumed: Offset, available: Offset, source: NestedScrollSource): Offset {
        if (available.y >= 0f || offset >= max) return Offset.Zero
        val c = minOf(-available.y, max - offset)
        offset += c
        return Offset(0f, -c)
    }
}

fun Modifier.orbLift(lift: OrbLift?): Modifier =
    if (lift == null) this else nestedScroll(lift).offset { IntOffset(0, -lift.offset.toInt()) }
