package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color as AColor
import android.graphics.pdf.PdfRenderer
import android.os.ParcelFileDescriptor
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.rememberTransformableState
import androidx.compose.foundation.gestures.transformable
import androidx.compose.foundation.clickable
import androidx.activity.compose.BackHandler
import androidx.compose.ui.geometry.Offset
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.files.FileCache
import io.github.jarvis.companion.files.FileKind
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File
import io.github.jarvis.companion.ui.kit.DropdownMenu
import io.github.jarvis.companion.ui.kit.FullScreenDialog
import io.github.jarvis.companion.ui.kit.LineIcons

private const val MAX_TEXT = 1024 * 1024
private const val MAX_IMAGE_PX = 2048

/** Full-screen viewer: images (pinch to zoom), PDFs (PdfRenderer), text and markdown. */
@Composable
fun FileViewer(v: ViewerState, vm: AppViewModel) {
    val ctx = LocalContext.current
    var menu by remember { mutableStateOf(false) }
    // its own window: on top of a sheet that opened it, and Back closes it first whatever the page behind it does with Back
    FullScreenDialog({ vm.closeViewer() }, color = MaterialTheme.colorScheme.surface) {
        Column(Modifier.fillMaxSize()) {
            Row(Modifier.fillMaxWidth().padding(4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = { vm.closeViewer() }) { Icon(LineIcons.Back, "Close") }
                Text(v.name, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleMedium)
                val f = v.file
                if (f != null) {
                    Box {
                        IconButton(onClick = { menu = true }) { Icon(LineIcons.More, "More") }
                        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                            DropdownMenuItem(text = { Text(stringResource(R.string.ui_open_with)) }, onClick = { menu = false; FileCache.openExternally(ctx, f, v.name, v.mime) })
                            DropdownMenuItem(text = { Text(stringResource(R.string.ui_share)) }, onClick = { menu = false; FileCache.share(ctx, f, v.name, v.mime) })
                            DropdownMenuItem(text = { Text(stringResource(R.string.ui_save_to_downloads)) }, onClick = { menu = false; vm.saveViewed() })
                        }
                    }
                }
            }
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                val f = v.file
                when {
                    v.error != null -> Text(stringResource(R.string.ui_cant_open, v.error!!), Modifier.padding(24.dp))
                    f == null -> BreathSpinner()
                    v.kind == FileKind.IMAGE -> ImageView(f)
                    v.kind == FileKind.PDF -> PdfView(f)
                    else -> TextView(f, markdown = v.kind == FileKind.MARKDOWN)
                }
            }
        }
    }
}

@Composable
private fun ImageView(f: File) {
    val bmp by produceState<Bitmap?>(null, f) { value = withContext(Dispatchers.IO) { decodeSampled(f) } }
    bmp?.let { ZoomableImage(it) } ?: BreathSpinner()
}

/** Pinch to zoom (1–6×), drag to pan while zoomed. */
@Composable
private fun ZoomableImage(b: Bitmap) {
    var scale by remember { mutableFloatStateOf(1f) }
    var offset by remember { mutableStateOf(Offset.Zero) }
    val state = rememberTransformableState { zoom, pan, _ ->
        scale = (scale * zoom).coerceIn(1f, 6f)
        offset = if (scale == 1f) Offset.Zero else offset + pan
    }
    Image(
        b.asImageBitmap(),
        contentDescription = null,
        modifier = Modifier.fillMaxSize().transformable(state).graphicsLayer {
            scaleX = scale; scaleY = scale; translationX = offset.x; translationY = offset.y
        },
    )
}

private fun decodeSampled(f: File): Bitmap? {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeFile(f.path, bounds)
    var sample = 1
    while (bounds.outWidth / sample > MAX_IMAGE_PX || bounds.outHeight / sample > MAX_IMAGE_PX) sample *= 2
    return BitmapFactory.decodeFile(f.path, BitmapFactory.Options().apply { inSampleSize = sample })
}

/** PdfRenderer allows one open page at a time: pages render one after another under a lock. */
private class PdfDoc(f: File) {
    private val fd = ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY)
    private val renderer = PdfRenderer(fd)
    private val lock = Mutex()
    val pages = renderer.pageCount

    fun ratio(i: Int): Float = renderer.openPage(i).use { it.width.toFloat() / it.height.coerceAtLeast(1) }

    suspend fun render(i: Int, width: Int): Bitmap = lock.withLock {
        withContext(Dispatchers.IO) {
            renderer.openPage(i).use { p ->
                val w = width.coerceIn(200, 2000)
                val bmp = Bitmap.createBitmap(w, (w.toFloat() * p.height / p.width).toInt().coerceAtLeast(1), Bitmap.Config.ARGB_8888)
                bmp.eraseColor(AColor.WHITE)
                p.render(bmp, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                bmp
            }
        }
    }

    fun close() {
        runCatching { renderer.close() }
        runCatching { fd.close() }
    }
}

@Composable
private fun PdfView(f: File) {
    val doc = remember(f) { runCatching { PdfDoc(f) }.getOrNull() }
    DisposableEffect(doc) { onDispose { doc?.close() } }
    if (doc == null) {
        Text(stringResource(R.string.ui_this_pdf_can_t_be_shown_he), Modifier.padding(24.dp))
        return
    }
    val ratios = remember(doc) { (0 until doc.pages).map { runCatching { doc.ratio(it) }.getOrDefault(0.707f) } }
    val width = LocalContext.current.resources.displayMetrics.widthPixels
    var zoomed by remember { mutableStateOf<Int?>(null) }
    val z = zoomed
    if (z != null) {
        BackHandler { zoomed = null }
        val bmp by produceState<Bitmap?>(null, z) { value = runCatching { doc.render(z, width * 2) }.getOrNull() }
        Box(Modifier.fillMaxSize().background(Color.White).clickable { zoomed = null }, contentAlignment = Alignment.Center) {
            bmp?.let { ZoomableImage(it) } ?: BreathSpinner()
        }
        return
    }
    LazyColumn(
        Modifier.fillMaxSize().background(Color(0xFF808080)),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        items(doc.pages) { i ->
            val bmp by produceState<Bitmap?>(null, i) { value = runCatching { doc.render(i, width) }.getOrNull() }
            Box(
                Modifier.fillMaxWidth().aspectRatio(ratios[i]).background(Color.White).clickable { zoomed = i },
                contentAlignment = Alignment.Center,
            ) {
                val b = bmp
                if (b != null) Image(b.asImageBitmap(), "Page ${i + 1} (tap to zoom)", Modifier.fillMaxSize()) else BreathSpinner()
            }
        }
    }
}

@Composable
private fun TextView(f: File, markdown: Boolean) {
    val text by produceState<String?>(null, f) {
        value = withContext(Dispatchers.IO) {
            val bytes = f.inputStream().use { it.readNBytes(MAX_TEXT) }
            String(bytes, Charsets.UTF_8) + if (f.length() > MAX_TEXT) "\n\n… (truncated, use Open with…)" else ""
        }
    }
    val t = text ?: return BreathSpinner()
    val colors = MaterialTheme.colorScheme
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp)) {
        SelectionContainer {
            if (markdown) {
                val annotated = remember(t, colors) { markdownToAnnotated(t, colors.primary, colors.surfaceContainerHighest) }
                Text(annotated, style = MaterialTheme.typography.bodyLarge)
            } else {
                Text(t, style = MaterialTheme.typography.bodyMedium, fontFamily = FontFamily.Monospace)
            }
        }
    }
}
