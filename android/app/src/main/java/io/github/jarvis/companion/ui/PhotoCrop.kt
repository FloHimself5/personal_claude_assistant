package io.github.jarvis.companion.ui

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.media.ExifInterface
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChange
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.CropMath
import io.github.jarvis.companion.data.CropRect
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import io.github.jarvis.companion.ui.kit.FilterChip
import io.github.jarvis.companion.ui.kit.FullScreenDialog

/** Longest edge the crop step works on (the server keeps at most 1280 px; a cut-out still has detail). */
private const val CROP_MAX_EDGE = 3000

/** What is sent: a dish photo a little above the 1280 px the server keeps, a cookbook page so that it stays readable. */
private const val DISH_EDGE = 1600
internal const val PAGE_EDGE = 2000
private const val SMALL_ENOUGH = 700_000L

/** [file] decoded (subsampled to about [CROP_MAX_EDGE]) and turned upright by its EXIF orientation. */
private fun loadUpright(file: File, edge: Int = CROP_MAX_EDGE): Bitmap? = runCatching {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeFile(file.path, bounds)
    var sample = 1
    while (maxOf(bounds.outWidth, bounds.outHeight) / (sample * 2) >= edge) sample *= 2
    val bmp = BitmapFactory.decodeFile(file.path, BitmapFactory.Options().apply { inSampleSize = sample }) ?: return null
    val m = Matrix()
    when (ExifInterface(file.path).getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL)) {
        ExifInterface.ORIENTATION_ROTATE_90 -> m.postRotate(90f)
        ExifInterface.ORIENTATION_ROTATE_180 -> m.postRotate(180f)
        ExifInterface.ORIENTATION_ROTATE_270 -> m.postRotate(270f)
        ExifInterface.ORIENTATION_FLIP_HORIZONTAL -> m.postScale(-1f, 1f)
        ExifInterface.ORIENTATION_FLIP_VERTICAL -> m.postScale(1f, -1f)
        ExifInterface.ORIENTATION_TRANSPOSE -> { m.postRotate(90f); m.postScale(-1f, 1f) }
        ExifInterface.ORIENTATION_TRANSVERSE -> { m.postRotate(270f); m.postScale(-1f, 1f) }
        else -> return bmp
    }
    Bitmap.createBitmap(bmp, 0, 0, bmp.width, bmp.height, m, true)
}.getOrNull()

/** Writes the cut-out as a JPEG next to [src] (the server re-encodes it and drops all metadata). */
private fun writeCrop(bmp: Bitmap, r: CropRect, src: File): File {
    val (l, t, w, h) = CropMath.pixels(r, bmp.width, bmp.height).toList()
    val out = File(src.parentFile, "dish-crop-${System.nanoTime()}.jpg")
    val cut = scaledTo(Bitmap.createBitmap(bmp, l, t, w, h), DISH_EDGE)
    out.outputStream().use { cut.compress(Bitmap.CompressFormat.JPEG, 88, it) }
    return out
}

private fun scaledTo(b: Bitmap, edge: Int): Bitmap {
    val (w, h) = CropMath.within(b.width, b.height, edge)
    return if (w == b.width && h == b.height) b else Bitmap.createScaledBitmap(b, w, h, true)
}

/** Makes a big photo small enough to send quickly ([edge] px, upright), in place. One that cannot be read stays as it is. */
internal fun shrinkPhoto(file: File, edge: Int) {
    if (file.length() < SMALL_ENOUGH) return
    val small = File(file.parentFile, file.name + ".small")
    runCatching {
        val b = scaledTo(loadUpright(file, edge) ?: return, edge)
        small.outputStream().use { b.compress(Bitmap.CompressFormat.JPEG, 88, it) }
        if (small.length() in 1 until file.length()) small.renameTo(file)
    }
    small.delete()
}

/**
 * Crop step before a dish photo is uploaded: usually a cookbook page, so the user cuts out the dish picture.
 * Drag corners/edges to resize, inside to move, two fingers to zoom/pan; Free / 1:1 / 4:3. [onDone] gets the
 * cropped file (the original is deleted either way) or null on Cancel.
 */
@Composable
fun PhotoCropDialog(file: File, onDone: (File?) -> Unit) {
    val bmp by produceState<Bitmap?>(null, file) { value = withContext(Dispatchers.IO) { loadUpright(file) } }
    var aspect by remember { mutableStateOf<Float?>(null) }
    var rect by remember { mutableStateOf<CropRect?>(null) }
    var zoom by remember { mutableStateOf(1f) }
    var pan by remember { mutableStateOf(Offset.Zero) }
    var view by remember { mutableStateOf(IntSize.Zero) }
    var saving by remember { mutableStateOf(false) }
    fun finish(out: File?) { file.delete(); onDone(out) }
    FullScreenDialog({ finish(null) }, color = Jarvis.Panel) {
        Column(Modifier.fillMaxSize().background(Jarvis.Panel).padding(12.dp)) {
            Box(Modifier.weight(1f).fillMaxWidth().onSizeChanged { view = it }, contentAlignment = Alignment.Center) {
                val b = bmp
                if (b == null || view == IntSize.Zero) { BreathSpinner(size = 40.dp); return@Box }
                val w = b.width; val h = b.height
                val r = rect ?: CropMath.initial(w, h).also { rect = it }
                val scale = CropMath.fitScale(w, h, view.width.toFloat(), view.height.toFloat()) * zoom
                val ox = (view.width - w * scale) / 2 + pan.x
                val oy = (view.height - h * scale) / 2 + pan.y
                val image = remember(b) { b.asImageBitmap() }
                val slop = with(androidx.compose.ui.platform.LocalDensity.current) { 24.dp.toPx() }
                Canvas(
                    Modifier.fillMaxSize().pointerInput(b, aspect) {
                        awaitEachGesture {
                            val down = awaitFirstDown()
                            val s0 = CropMath.fitScale(w, h, size.width.toFloat(), size.height.toFloat()) * zoom
                            val ox0 = (size.width - w * s0) / 2 + pan.x
                            val oy0 = (size.height - h * s0) / 2 + pan.y
                            val (bx, by) = CropMath.viewToBitmap(down.position.x, down.position.y, s0, ox0, oy0)
                            val handle = rect?.let { CropMath.hit(bx, by, it, slop / s0) }
                            var multi = false
                            do {
                                val ev = awaitPointerEvent()
                                val s = CropMath.fitScale(w, h, size.width.toFloat(), size.height.toFloat()) * zoom
                                if (ev.changes.count { it.pressed } >= 2) {
                                    multi = true
                                    zoom = (zoom * ev.calculateZoom()).coerceIn(1f, 6f)
                                    pan += ev.calculatePan()
                                } else if (!multi && handle != null) {
                                    val d = ev.changes.first().positionChange()
                                    rect = rect?.let { CropMath.drag(it, handle, d.x / s, d.y / s, w, h, aspect, 48f) }
                                }
                                ev.changes.forEach { it.consume() }
                            } while (ev.changes.any { it.pressed })
                        }
                    },
                ) {
                    drawImage(image, dstOffset = IntOffset(ox.toInt(), oy.toInt()), dstSize = IntSize((w * scale).toInt(), (h * scale).toInt()))
                    val l = ox + r.left * scale; val t = oy + r.top * scale
                    val rr = ox + r.right * scale; val bb = oy + r.bottom * scale
                    val dim = Color.Black.copy(alpha = 0.55f)
                    drawRect(dim, Offset.Zero, Size(size.width, t))
                    drawRect(dim, Offset(0f, bb), Size(size.width, size.height - bb))
                    drawRect(dim, Offset(0f, t), Size(l, bb - t))
                    drawRect(dim, Offset(rr, t), Size(size.width - rr, bb - t))
                    drawRect(Color.White, Offset(l, t), Size(rr - l, bb - t), style = Stroke(2.dp.toPx()))
                    val k = 7.dp.toPx()
                    listOf(Offset(l, t), Offset(rr, t), Offset(l, bb), Offset(rr, bb)).forEach { drawCircle(Color.White, k, it) }
                }
            }
            Row(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                val choices = listOf(R.string.ui_crop_free to null, R.string.ui_crop_square to 1f, R.string.ui_crop_4_3 to 4f / 3f)
                choices.forEach { (label, a) ->
                    FilterChip(aspect == a, {
                        aspect = a
                        val b = bmp
                        if (a != null && b != null) rect = CropMath.withAspect(rect ?: CropMath.initial(b.width, b.height), a, b.width, b.height)
                    }, { Text(stringResource(label)) })
                }
            }
            Row(Modifier.fillMaxWidth().padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                Pill(stringResource(R.string.cancel), enabled = !saving) { finish(null) }
                Pill(stringResource(R.string.ui_crop_use), strong = true, enabled = bmp != null && !saving) {
                    val b = bmp; val r = rect
                    if (b != null && r != null) {
                        saving = true
                        finish(runCatching { writeCrop(b, r, file) }.getOrNull())
                    }
                }
            }
        }
    }
}
