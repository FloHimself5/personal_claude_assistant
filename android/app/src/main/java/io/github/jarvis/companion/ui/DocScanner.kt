package io.github.jarvis.companion.ui

import io.github.jarvis.companion.ui.kit.rememberDiscardAsk
import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.IntentSenderRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.toMutableStateList
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import com.google.mlkit.vision.documentscanner.GmsDocumentScannerOptions
import com.google.mlkit.vision.documentscanner.GmsDocumentScanning
import com.google.mlkit.vision.documentscanner.GmsDocumentScanningResult
import io.github.jarvis.companion.R
import io.github.jarvis.companion.share.Staging
import java.io.File
import io.github.jarvis.companion.ui.kit.AlertDialog

private tailrec fun Context.activity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.activity()
    else -> null
}

/** Copy a content URI into a private temp file (deleted after the upload); null when it cannot be read. */
internal fun scanTemp(ctx: Context, uri: Uri, ext: String): File? = runCatching {
    val f = File(Staging.dir(ctx), "scan-${System.nanoTime()}.$ext")
    ctx.contentResolver.openInputStream(uri)?.use { i -> f.outputStream().use { o -> i.copyTo(o) } } ?: return null
    f
}.getOrNull()

/**
 * "Scan document": Google's ML Kit Document Scanner (edge detection, crop, multi-page; on-device, its own UI, no
 * camera permission). The PDF it makes is uploaded (or its JPEG pages when there is no PDF). When the scanner is
 * unavailable (no Play services / module not installable) it falls back to the camera plus a manual crop.
 * [pdf] false: always the pages as JPEGs. [onCancel]: closed without a photo.
 */
@Composable
fun rememberDocScanner(pdf: Boolean = true, onCancel: () -> Unit = {}, onFiles: (List<File>) -> Unit): () -> Unit {
    val ctx = LocalContext.current
    var fallback by rememberSaveable { mutableStateOf(false) }
    fun done(files: List<File>) = if (files.isEmpty()) onCancel() else onFiles(files)
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.StartIntentSenderForResult()) { res ->
        val scan = if (res.resultCode == Activity.RESULT_OK) GmsDocumentScanningResult.fromActivityResultIntent(res.data) else null
        val doc = if (pdf) scan?.pdf?.uri?.let { scanTemp(ctx, it, "pdf") } else null
        done(if (doc != null) listOf(doc) else scan?.pages.orEmpty().mapNotNull { scanTemp(ctx, it.imageUri, "jpg") })
    }
    if (fallback) CameraCropScanner(onDone = { fallback = false; done(it) })
    return remember(ctx, pdf) {
        {
            val act = ctx.activity()
            val opts = GmsDocumentScannerOptions.Builder()
                .setGalleryImportAllowed(true)
                .setPageLimit(10)
                .apply {
                    if (pdf) setResultFormats(GmsDocumentScannerOptions.RESULT_FORMAT_PDF, GmsDocumentScannerOptions.RESULT_FORMAT_JPEG)
                    else setResultFormats(GmsDocumentScannerOptions.RESULT_FORMAT_JPEG)
                }
                .setScannerMode(GmsDocumentScannerOptions.SCANNER_MODE_FULL)
                .build()
            if (act == null) {
                fallback = true
            } else {
                GmsDocumentScanning.getClient(opts).getStartScanIntent(act)
                    .addOnSuccessListener { sender -> launcher.launch(IntentSenderRequest.Builder(sender).build()) }
                    .addOnFailureListener { e ->
                        Toast.makeText(ctx, ctx.getString(R.string.paper_scanner_fallback, e.message ?: "$e"), Toast.LENGTH_LONG).show()
                        fallback = true
                    }
            }
        }
    }
}

/** Fallback scanner: take a photo per page, drag the corners of the crop frame, add more pages, then send. */
@Composable
private fun CameraCropScanner(onDone: (List<File>) -> Unit) {
    val ctx = LocalContext.current
    // saved: the camera app may push this one out of memory, and the photo must still be there afterwards
    val pages = rememberSaveable(saver = listSaver({ l -> l.map(File::getPath) }, { l -> l.map { File(it) }.toMutableStateList() })) { mutableStateListOf<File>() }
    var shot by rememberSaveable { mutableStateOf<File?>(null) }
    var cropping by rememberSaveable { mutableStateOf<File?>(null) }
    var started by rememberSaveable { mutableStateOf(false) }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val f = shot
        if (ok && f != null) cropping = f else { f?.delete(); if (pages.isEmpty()) onDone(emptyList()) }
        shot = null
    }
    fun take() {
        val f = File(Staging.dir(ctx), "page-${System.nanoTime()}.jpg")
        shot = f
        camera.launch(FileProvider.getUriForFile(ctx, ctx.packageName + ".files", f))
    }
    val perm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) take() else { Toast.makeText(ctx, ctx.getString(R.string.ui_cam_needed), Toast.LENGTH_SHORT).show(); onDone(emptyList()) }
    }
    val start = {
        if (androidx.core.content.ContextCompat.checkSelfPermission(ctx, android.Manifest.permission.CAMERA) == android.content.pm.PackageManager.PERMISSION_GRANTED) take()
        else perm.launch(android.Manifest.permission.CAMERA)
    }
    androidx.compose.runtime.LaunchedEffect(Unit) { if (!started) { started = true; start() } }
    val file = cropping
    if (file != null) {
        CropDialog(file, onCropped = { out -> file.delete(); cropping = null; pages += out }, onCancel = { file.delete(); cropping = null; if (pages.isEmpty()) onDone(emptyList()) })
    } else if (pages.isNotEmpty() && shot == null) {
        AlertDialog(
            onDismissRequest = rememberDiscardAsk(true) { pages.forEach { it.delete() }; onDone(emptyList()) },
            title = { Text(stringResource(R.string.paper_pages, pages.size)) },
            confirmButton = { Pill(stringResource(R.string.paper_send_pages), strong = true) { onDone(pages.toList()) } },
            dismissButton = {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Pill(stringResource(R.string.paper_add_page)) { start() }
                    Pill(stringResource(R.string.cancel)) { pages.forEach { it.delete() }; onDone(emptyList()) }
                }
            },
        )
    }
}

/** Crop frame in 0..1 image coordinates; dragging moves the nearest corner. */
private data class Frame(val l: Float = 0.05f, val t: Float = 0.05f, val r: Float = 0.95f, val b: Float = 0.95f)

private fun decodeScaled(file: File, maxEdge: Int = 2000): Bitmap? {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeFile(file.path, bounds)
    var sample = 1
    while (maxOf(bounds.outWidth, bounds.outHeight) / sample > maxEdge) sample *= 2
    return BitmapFactory.decodeFile(file.path, BitmapFactory.Options().apply { inSampleSize = sample })
}

@Composable
private fun CropDialog(file: File, onCropped: (File) -> Unit, onCancel: () -> Unit) {
    val ctx = LocalContext.current
    val bmp = remember(file) { decodeScaled(file) }
    if (bmp == null) { onCancel(); return }
    var frame by remember(file) { mutableStateOf(Frame()) }
    var corner by remember { mutableStateOf(0) }
    AlertDialog(
        onDismissRequest = onCancel,
        title = { Text(stringResource(R.string.paper_crop)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.paper_crop_hint), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                Box(Modifier.fillMaxWidth().aspectRatio(bmp.width.toFloat() / bmp.height)) {
                    Image(bmp.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.FillBounds)
                    Canvas(
                        Modifier.fillMaxSize().pointerInput(file) {
                            detectDragGestures(
                                onDragStart = { p ->
                                    val x = p.x / size.width; val y = p.y / size.height
                                    val f = frame
                                    val corners = listOf(f.l to f.t, f.r to f.t, f.r to f.b, f.l to f.b)
                                    corner = corners.indices.minBy { i -> val (cx, cy) = corners[i]; (cx - x) * (cx - x) + (cy - y) * (cy - y) }
                                },
                                onDrag = { change, d ->
                                    change.consume()
                                    val dx = d.x / size.width; val dy = d.y / size.height
                                    val f = frame
                                    frame = when (corner) {
                                        0 -> f.copy(l = (f.l + dx).coerceIn(0f, f.r - 0.1f), t = (f.t + dy).coerceIn(0f, f.b - 0.1f))
                                        1 -> f.copy(r = (f.r + dx).coerceIn(f.l + 0.1f, 1f), t = (f.t + dy).coerceIn(0f, f.b - 0.1f))
                                        2 -> f.copy(r = (f.r + dx).coerceIn(f.l + 0.1f, 1f), b = (f.b + dy).coerceIn(f.t + 0.1f, 1f))
                                        else -> f.copy(l = (f.l + dx).coerceIn(0f, f.r - 0.1f), b = (f.b + dy).coerceIn(f.t + 0.1f, 1f))
                                    }
                                },
                            )
                        },
                    ) {
                        val f = frame
                        val tl = Offset(f.l * size.width, f.t * size.height)
                        val rect = Size((f.r - f.l) * size.width, (f.b - f.t) * size.height)
                        drawRect(Color.Black.copy(alpha = 0.35f), Offset.Zero, Size(size.width, tl.y))
                        drawRect(Color.Black.copy(alpha = 0.35f), Offset(0f, tl.y + rect.height), Size(size.width, size.height - tl.y - rect.height))
                        drawRect(Jarvis.Accent, tl, rect, style = Stroke(width = 3.dp.toPx()))
                        listOf(tl, Offset(tl.x + rect.width, tl.y), Offset(tl.x + rect.width, tl.y + rect.height), Offset(tl.x, tl.y + rect.height))
                            .forEach { drawCircle(Jarvis.Accent, 10.dp.toPx(), it) }
                    }
                }
            }
        },
        confirmButton = {
            Pill(stringResource(R.string.paper_crop_use), strong = true) {
                val f = frame
                val x = (f.l * bmp.width).toInt(); val y = (f.t * bmp.height).toInt()
                val w = ((f.r - f.l) * bmp.width).toInt().coerceAtLeast(1); val h = ((f.b - f.t) * bmp.height).toInt().coerceAtLeast(1)
                val out = File(Staging.dir(ctx), "page-${System.nanoTime()}.jpg")
                runCatching {
                    val cut = Bitmap.createBitmap(bmp, x, y, w.coerceAtMost(bmp.width - x), h.coerceAtMost(bmp.height - y))
                    out.outputStream().use { cut.compress(Bitmap.CompressFormat.JPEG, 85, it) }
                }.onSuccess { onCropped(out) }.onFailure { onCancel() }
            }
        },
        dismissButton = { Pill(stringResource(R.string.cancel)) { onCancel() } },
        modifier = Modifier.padding(8.dp),
    )
}
