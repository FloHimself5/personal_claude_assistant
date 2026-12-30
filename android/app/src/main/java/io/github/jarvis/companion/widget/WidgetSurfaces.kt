package io.github.jarvis.companion.widget

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.asAndroidPath
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.VectorPath
import androidx.compose.ui.graphics.vector.toPath
import androidx.compose.ui.unit.Dp
import androidx.glance.ColorFilter
import androidx.glance.GlanceModifier
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.background
import androidx.glance.layout.ContentScale
import androidx.glance.layout.size
import androidx.glance.unit.ColorProvider
import io.github.jarvis.companion.ui.kit.LineIcons

/** A rounded surface ([shape] is a white drawable) in a colour of the app's palette; day and night both travel along. */
internal fun GlanceModifier.surface(shape: Int, color: ColorProvider): GlanceModifier =
    background(ImageProvider(shape), ContentScale.FillBounds, ColorFilter.tint(color))

/** An icon of the app's own line set. Widgets only take pictures, so it is drawn once per size, in white, and tinted. */
@Composable
internal fun WidgetIcon(icon: ImageVector, side: Dp, color: ColorProvider, label: String? = null) {
    val px = (side.value * LocalContext.current.resources.displayMetrics.density).toInt().coerceIn(16, 192)
    val bmp = remember(icon, px) { lineIconBitmap(icon, px) }
    Image(ImageProvider(bmp), label, GlanceModifier.size(side), colorFilter = ColorFilter.tint(color))
}

private fun lineIconBitmap(icon: ImageVector, px: Int): Bitmap {
    val bmp = Bitmap.createBitmap(px, px, Bitmap.Config.ARGB_8888)
    val canvas = Canvas(bmp)
    canvas.scale(px / icon.viewportWidth, px / icon.viewportHeight)
    val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = LineIcons.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
        color = Color.WHITE
    }
    icon.root.filterIsInstance<VectorPath>().forEach { canvas.drawPath(it.pathData.toPath().asAndroidPath(), paint) }
    return bmp
}
