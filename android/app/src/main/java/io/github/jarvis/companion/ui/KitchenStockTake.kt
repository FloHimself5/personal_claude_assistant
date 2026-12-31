package io.github.jarvis.companion.ui

import io.github.jarvis.companion.ui.kit.rememberDiscardAsk
import io.github.jarvis.companion.ui.kit.FormSheet
import android.net.Uri
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.KitchenFormat
import io.github.jarvis.companion.data.StockCheck
import io.github.jarvis.companion.data.StockTakeLogic
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.share.Staging
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.File
import io.github.jarvis.companion.ui.kit.Checkbox
import io.github.jarvis.companion.ui.kit.ModalBottomSheet
import io.github.jarvis.companion.ui.kit.Switch
import io.github.jarvis.companion.ui.kit.TextField

enum class StockStep { Closed, Setup, Analyzing, Review, Applying, Done }

data class StockTakeUi(
    val step: StockStep = StockStep.Closed,
    val location: String = "fridge",
    val places: List<String> = StockTakeLogic.LOCATIONS,
    val rows: List<StockCheck> = emptyList(),
    val error: String? = null,
    /** Last apply summary, shown as a toast once. */
    val toast: String? = null,
) {
    /** The answer to a request made in [during]; closed meanwhile it changes nothing on screen, a failure is said in passing. */
    fun answered(during: StockStep, then: StockTakeUi.() -> StockTakeUi) = if (step == during) then() else this
    fun failed(during: StockStep, back: StockStep, message: String) = if (step == during) copy(step = back, error = message) else copy(toast = message)
}

/** The guided stock take: pick a place, photograph or type what is there, check the list, apply (quantities are set, not added). */
class StockTakeController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val str: Strings,
    private val onApplied: () -> Unit,
) {
    private val _state = MutableStateFlow(StockTakeUi())
    val state: StateFlow<StockTakeUi> = _state

    /** [known]: the stock places the server keeps. */
    fun open(known: List<String> = emptyList()) = _state.update {
        val places = StockTakeLogic.offered(known)
        StockTakeUi(StockStep.Setup, it.location.takeIf { l -> l in places } ?: places.first(), places)
    }
    fun close() = _state.update { StockTakeUi(location = it.location, places = it.places) }
    fun pick(location: String) = _state.update { it.copy(location = location) }
    fun toastShown() = _state.update { it.copy(toast = null) }

    /** Photos are temp files: deleted as soon as the server answered. */
    fun analyze(files: List<File>, text: String) {
        val a = api() ?: return
        if (files.isEmpty() && text.isBlank()) return
        val loc = _state.value.location
        _state.update { it.copy(step = StockStep.Analyzing, error = null) }
        scope.launch {
            try {
                val rows = a.kitchenStocktakeAnalyze(loc, files, text)
                _state.update { it.answered(StockStep.Analyzing) { copy(step = StockStep.Review, rows = StockTakeLogic.initial(rows)) } }
            } catch (e: Exception) {
                _state.update { it.failed(StockStep.Analyzing, StockStep.Setup, e.message ?: "$e") }
            } finally {
                files.forEach { it.delete() }
            }
        }
    }

    fun edit(i: Int, f: (StockCheck) -> StockCheck) =
        _state.update { s -> s.copy(rows = s.rows.mapIndexed { j, r -> if (i == j) f(r) else r }) }

    fun confirm() {
        val a = api() ?: return
        val s = _state.value
        _state.update { it.copy(step = StockStep.Applying, error = null) }
        scope.launch {
            try {
                val res = a.kitchenStocktakeApply(StockTakeLogic.applyBody(s.location, s.rows))
                val (upd, new, rem) = StockTakeLogic.summary(res)
                val msg = str.get(R.string.ui_stocktake_done, upd, new, rem)
                _state.update { it.answered(StockStep.Applying) { copy(step = StockStep.Done, rows = emptyList()) }.copy(toast = msg) }
                onApplied()
            } catch (e: Exception) {
                _state.update { it.failed(StockStep.Applying, StockStep.Review, e.message ?: "$e") }
            }
        }
    }

    fun nextPlace() {
        _state.update { it.copy(step = StockStep.Setup, rows = emptyList()) }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun StockTakeSheet(c: StockTakeController) {
    val ui by c.state.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    LaunchedEffect(ui.toast) { ui.toast?.let { Toast.makeText(ctx, it, Toast.LENGTH_LONG).show(); c.toastShown() } }
    if (ui.step == StockStep.Closed) return
    var typed by remember { mutableStateOf(false) } // words or photos not sent yet, or a list to go through
    LaunchedEffect(ui.step) { typed = ui.step == StockStep.Review }
    val leave = rememberDiscardAsk(typed, c::close)
    FormSheet(typed, leave, c::close) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            MonoLabel(stringResource(R.string.ui_stocktake_title))
            ui.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            when (ui.step) {
                StockStep.Setup -> SetupPage(ui, c) { typed = it }
                StockStep.Analyzing, StockStep.Applying -> Row(horizontalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.padding(vertical = 24.dp)) {
                    CircularProgressIndicator(color = Jarvis.Accent)
                    Text(stringResource(if (ui.step == StockStep.Analyzing) R.string.ui_stocktake_analyzing else R.string.ui_stocktake_applying), color = Jarvis.TextMuted)
                }
                StockStep.Done -> DonePage(c)
                else -> ReviewPage(ui, c)
            }
        }
    }
}

private fun locationLabel(loc: String) = when (loc) {
    "fridge" -> R.string.ui_stocktake_loc_fridge
    "freezer" -> R.string.ui_stocktake_loc_freezer
    "pantry" -> R.string.ui_stocktake_loc_pantry
    else -> R.string.ui_stocktake_loc_household
}

@Composable
private fun SetupPage(ui: StockTakeUi, c: StockTakeController, onTyped: (Boolean) -> Unit) {
    val ctx = LocalContext.current
    var text by rememberSaveable { mutableStateOf("") }
    var photos by rememberSaveable { mutableStateOf<List<File>>(emptyList()) }
    LaunchedEffect(text, photos) { onTyped(text.isNotBlank() || photos.isNotEmpty()) }
    var cameraFile by rememberSaveable { mutableStateOf<File?>(null) }
    fun add(f: File) { photos = (photos + f).takeLast(3) }
    val gallery = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(3)) { uris ->
        uris.take(3).forEach { u -> copyToTemp(ctx, u)?.let(::add) }
    }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val f = cameraFile
        if (ok && f != null) add(f) else f?.delete()
        cameraFile = null
    }
    fun takePhoto() {
        val f = File(Staging.dir(ctx), "stocktake-${System.currentTimeMillis()}.jpg")
        cameraFile = f
        camera.launch(FileProvider.getUriForFile(ctx, ctx.packageName + ".files", f))
    }
    val perm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) takePhoto() else Toast.makeText(ctx, ctx.getString(R.string.ui_cam_needed), Toast.LENGTH_SHORT).show()
    }
    Text(stringResource(R.string.ui_stocktake_where), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        ui.places.forEach { l ->
            Pill(stringResource(locationLabel(l)), selected = ui.location == l) { c.pick(l) }
        }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        Pill(stringResource(R.string.ui_stocktake_camera), enabled = photos.size < 3) {
            if (androidx.core.content.ContextCompat.checkSelfPermission(ctx, android.Manifest.permission.CAMERA) == android.content.pm.PackageManager.PERMISSION_GRANTED) takePhoto()
            else perm.launch(android.Manifest.permission.CAMERA)
        }
        Pill(stringResource(R.string.ui_stocktake_gallery), enabled = photos.size < 3) {
            gallery.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
        }
        if (photos.isNotEmpty()) Text(stringResource(R.string.ui_stocktake_photos, photos.size), color = Jarvis.TextMuted)
    }
    TextField(
        text, { text = it }, Modifier.fillMaxWidth(),
        label = { Text(stringResource(R.string.ui_stocktake_text_hint)) },
        minLines = 2,
    )
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 16.dp)) {
        Pill(stringResource(R.string.ui_stocktake_analyze), strong = true, enabled = photos.isNotEmpty() || text.isNotBlank()) {
            c.analyze(photos, text)
        }
        Pill(stringResource(R.string.ui_stocktake_cancel)) { photos.forEach { it.delete() }; c.close() }
    }
}

/** Gallery pick → a private temp file (deleted after the analysis); null when it cannot be read. */
private fun copyToTemp(ctx: android.content.Context, uri: Uri): File? = runCatching {
    val f = File(Staging.dir(ctx), "stocktake-${System.nanoTime()}.jpg")
    ctx.contentResolver.openInputStream(uri)?.use { i -> f.outputStream().use { o -> i.copyTo(o) } } ?: return null
    f
}.getOrNull()

@Composable
private fun ReviewPage(ui: StockTakeUi, c: StockTakeController) {
    Text(stringResource(locationLabel(ui.location)), color = Jarvis.Accent, style = MaterialTheme.typography.titleSmall)
    if (ui.rows.isEmpty()) Text(stringResource(R.string.ui_stocktake_nothing), color = Jarvis.TextMuted)
    LazyColumn(Modifier.fillMaxWidth().heightIn(max = 420.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        itemsIndexed(ui.rows) { i, r ->
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                if (r.notSeen) Switch(r.remove, { v -> c.edit(i) { it.copy(remove = v) } })
                else Checkbox(r.checked, { v -> c.edit(i) { it.copy(checked = v) } })
                Column(Modifier.weight(1f)) {
                    Text((if (r.unsure) "? " else "") + r.p.name, color = Jarvis.Text, maxLines = 1)
                    val was = KitchenFormat.qty(r.p.inStock, r.p.unit)
                    Text(
                        if (r.notSeen) stringResource(R.string.ui_stocktake_not_seen, was) else stringResource(R.string.ui_stocktake_was_now, if (r.p.action == "new" || r.isMove) "–" else was, KitchenFormat.qty(r.qty, r.p.unit)),
                        color = if (r.notSeen) Jarvis.Warn else Jarvis.TextMuted,
                        style = MaterialTheme.typography.bodySmall,
                    )
                    if (r.isMove) {
                        val places = r.p.from.map { stockLocLabel(it.location) }.joinToString(", ")
                        Text(stringResource(R.string.ui_stocktake_from, places), color = Jarvis.Accent, style = MaterialTheme.typography.labelSmall)
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            Pill(stringResource(R.string.ui_stocktake_move), strong = r.move) { c.edit(i) { it.copy(move = true) } }
                            Pill(stringResource(R.string.ui_stocktake_keep_both), strong = !r.move) { c.edit(i) { it.copy(move = false) } }
                        }
                    } else if (r.p.elsewhere.isNotEmpty()) {
                        val places = r.p.elsewhere.map { stockLocLabel(it.location) }.joinToString(", ")
                        Text(stringResource(R.string.ui_stocktake_also_in, places), color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall)
                    }
                    if (r.notSeen) Text(stringResource(R.string.ui_stocktake_remove), color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall)
                }
                if (!r.notSeen) {
                    val st = StockTakeLogic.step(r.p.unit)
                    TextButton({ c.edit(i) { it.copy(qty = StockTakeLogic.bump(it.qty, -st)) } }) { Text("−") }
                    TextButton({ c.edit(i) { it.copy(qty = StockTakeLogic.bump(it.qty, st)) } }) { Text("+") }
                }
            }
        }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 16.dp)) {
        Pill(stringResource(R.string.ui_stocktake_confirm), strong = true) {
            c.confirm()
        }
        Pill(stringResource(R.string.ui_stocktake_cancel)) { c.nextPlace() }
    }
}

@Composable
private fun DonePage(c: StockTakeController) {
    Text(stringResource(R.string.ui_stocktake_saved), color = Jarvis.Text)
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 16.dp)) {
        Pill(stringResource(R.string.ui_stocktake_next), strong = true) { c.nextPlace() }
        Pill(stringResource(R.string.ui_stocktake_finish)) { c.close() }
    }
}
