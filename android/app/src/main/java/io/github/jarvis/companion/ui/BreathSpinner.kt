package io.github.jarvis.companion.ui

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import kotlin.math.cos
import kotlin.math.sin

/**
 * The app icon's "Breath" mark as a loading indicator: faint ring, a comet-trail arc fading in
 * towards its head and a glowing dot, turning once every 6 s. Static when animations are off.
 */
@Composable
fun BreathSpinner(modifier: Modifier = Modifier, size: Dp = 56.dp, color: Color = Jarvis.Accent) {
    val reduced = LocalReducedMotion.current
    val turn = if (reduced) {
        0f
    } else {
        val t = rememberInfiniteTransition(label = "breath")
        t.animateFloat(0f, 360f, infiniteRepeatable(tween(6000, easing = LinearEasing), RepeatMode.Restart), label = "turn").value
    }
    Canvas(modifier.size(size)) {
        val s = this.size.minDimension
        val c = Offset(s / 2, s / 2)
        val r = s * 0.32f
        val w = s * 0.07f
        val tl = Offset(c.x - r, c.y - r)
        val box = Size(r * 2, r * 2)
        drawCircle(color.copy(alpha = 0.10f), r, c, style = Stroke(w))
        rotate(turn, c) {
            val segs = 36
            val a0 = -12f
            val sweep = 284f / segs
            for (i in 0 until segs) {
                val a = 0.08f + 0.92f * Math.pow(i / (segs - 1.0), 1.35).toFloat()
                drawArc(color.copy(alpha = a), a0 + i * sweep, sweep + 0.4f, false, tl, box, style = Stroke(w, cap = StrokeCap.Butt))
            }
            val rad = Math.toRadians(-50.0)
            val d = Offset(c.x + r * cos(rad).toFloat(), c.y + r * sin(rad).toFloat())
            drawCircle(color.copy(alpha = 0.35f), w * 1.9f, d)
            drawCircle(color, w * 1.15f, d)
        }
    }
}
