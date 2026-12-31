package io.github.jarvis.companion.ui

import io.github.jarvis.companion.ui.kit.rememberDiscardAsk
import io.github.jarvis.companion.ui.kit.FormSheet
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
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
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.DraftLine
import io.github.jarvis.companion.data.KitchenFormat
import io.github.jarvis.companion.data.ProductRef
import io.github.jarvis.companion.data.RecipeDraft
import io.github.jarvis.companion.data.RecipeDraftLogic
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.share.Staging
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import io.github.jarvis.companion.ui.kit.AlertDialog
import io.github.jarvis.companion.ui.kit.LineIcons
import io.github.jarvis.companion.ui.kit.ModalBottomSheet
import io.github.jarvis.companion.ui.kit.TextField

enum class AddStep { Closed, Choose, Link, Photo, Text, Manual, Working, Review }

/** The steps where something is entered; Back leads to the choice before them. */
private val ENTRY = setOf(AddStep.Link, AddStep.Photo, AddStep.Text, AddStep.Manual)

data class RecipeAddUi(
    val step: AddStep = AddStep.Closed,
    val draft: RecipeDraft? = null,
    val error: String? = null,
    /** Shown once as a toast (saved / discarded). */
    val toast: String? = null,
    /** Save hit a duplicate: ask "update or keep both?". */
    val askDuplicate: Boolean = false,
    /** Line index whose product is being changed, and the picker's search results. */
    val pickerFor: Int? = null,
    val products: List<ProductRef> = emptyList(),
    val busy: Boolean = false,
    /** Link prefilled from a share. */
    val link: String = "",
    /** The draft as the server has it; what differs from it is lost with the sheet. */
    val synced: RecipeDraft? = null,
    /** The draft as it was opened. */
    val opened: RecipeDraft? = null,
) {
    /** A saved recipe is being changed: its draft goes with the sheet, so everything since opening counts. */
    val editing: Boolean get() = draft?.editId != null
    val edited: Boolean get() = draft != (if (editing) opened else synced)

    /** The server has read it. Closed meanwhile: the draft waits in the list and does not jump at the person. */
    fun arrived(d: RecipeDraft) = if (step == AddStep.Working) copy(step = AddStep.Review, draft = d, synced = d, opened = d) else this

    /** It could not be read. Closed meanwhile: said in passing instead of on the sheet. */
    fun failed(back: AddStep, message: String) = when {
        step != AddStep.Working -> copy(toast = message)
        back == AddStep.Closed -> RecipeAddUi(toast = message)
        else -> copy(step = back, error = message)
    }

    /** The edits are stored; [d] is the server's version. */
    fun stored(d: RecipeDraft) = if (draft?.id == d.id) copy(draft = d, synced = d, busy = false) else copy(busy = false)
}

/** Add recipe (Link · Photo · Upload file · Text · Manual) → one draft → review (products, duplicates) → Save / Discard. */
class RecipeAddController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val str: Strings,
    private val onChanged: () -> Unit,
) {
    private val _state = MutableStateFlow(RecipeAddUi())
    val state: StateFlow<RecipeAddUi> = _state

    /** The reading that counts; an older one that ends later must not take over the sheet. */
    private var run = 0

    fun open() = _state.update { RecipeAddUi(AddStep.Choose) }
    fun choose(step: AddStep) = _state.update { it.copy(step = step, error = null) }
    fun close() {
        dropEdit()
        _state.update { RecipeAddUi() }
    }

    /** An edit that is left is over: its draft goes, the saved recipe stays as it was. */
    private fun dropEdit() {
        val d = _state.value.draft?.takeIf { it.editId != null } ?: return
        val a = api() ?: return
        scope.launch { runCatching { a.recipeDraftDiscard(d.id) } }
    }

    /** One step back: a way to add leads to the choice of ways, the choice closes the sheet. */
    fun back() = if (_state.value.step in ENTRY) _state.update { it.copy(step = AddStep.Choose, error = null) } else close()
    fun toastShown() = _state.update { it.copy(toast = null) }

    private fun create(block: suspend (Api) -> RecipeDraft, back: AddStep, cleanup: () -> Unit = {}) {
        val a = api() ?: return cleanup()
        val me = ++run
        _state.update { it.copy(step = AddStep.Working, error = null) }
        scope.launch {
            try {
                val d = block(a)
                _state.update { if (me == run) it.arrived(d) else it }
                onChanged()
            } catch (e: Exception) {
                val text = e.message ?: "$e"
                _state.update { if (me == run) it.failed(back, text) else it.copy(toast = text) }
            } finally {
                cleanup()
            }
        }
    }

    fun fromUrl(url: String) {
        if (url.isBlank()) return
        create({ it.recipeDraftCreate(JSONObject().put("url", url.trim())) }, AddStep.Link)
    }

    fun fromText(text: String) {
        if (text.isBlank()) return
        create({ it.recipeDraftCreate(JSONObject().put("text", text.trim())) }, AddStep.Text)
    }

    /** Photos are temp files: deleted as soon as the server answered. */
    fun fromPhotos(files: List<File>) {
        if (files.isEmpty()) return
        create({ withContext(Dispatchers.IO) { files.forEach { f -> shrinkPhoto(f, PAGE_EDGE) } }; it.recipeDraftPhoto(files) }, AddStep.Photo) { files.forEach { f -> f.delete() } }
    }

    /** Picked files (Upload file / share): a PDF goes to the PDF endpoint, images are pages of one draft. */
    fun fromFiles(files: List<File>) {
        if (files.isEmpty()) return
        val pdf = files.firstOrNull { f -> runCatching { f.inputStream().use { i -> ByteArray(4).also { i.read(it) } } }.map(RecipeDraftLogic::isPdfHeader).getOrDefault(false) }
        if (pdf == null) return fromPhotos(files.take(4))
        create({ it.recipeDraftPdf(pdf) }, AddStep.Choose) { files.forEach { f -> f.delete() } }
    }

    fun manual(body: JSONObject) = create({ it.recipeDraftCreate(body) }, AddStep.Manual)

    /** A share ("Save as recipe"): a link → link draft; text → text draft; photos → photo draft. */
    fun fromShare(text: String, photos: List<File>) {
        val link = RecipeDraftLogic.linkIn(text)
        when {
            photos.isNotEmpty() -> fromFiles(photos)
            link != null -> { _state.update { it.copy(link = link) }; fromUrl(link) }
            text.isNotBlank() -> fromText(text)
        }
    }

    fun openDraft(id: String) = create({ it.recipeDraft(id) }, AddStep.Choose)

    /** A saved recipe to change; saving writes it back in place. */
    fun openSaved(id: Int) = create({ it.kitchenRecipeEdit(id) }, AddStep.Closed)

    fun edit(f: (RecipeDraft) -> RecipeDraft) = _state.update { s -> s.copy(draft = s.draft?.let(f)) }

    fun editLine(i: Int, f: (DraftLine) -> DraftLine) = edit { d -> d.copy(lines = d.lines.mapIndexed { j, l -> if (i == j) f(l) else l }) }

    /** Sends the edits; the server parses typed lines, re-matches products and re-checks duplicates. */
    fun sync(then: (suspend (Api, RecipeDraft) -> Unit)? = null) {
        val a = api() ?: return
        val d = _state.value.draft ?: return
        _state.update { it.copy(busy = true, error = null) }
        scope.launch {
            try {
                val fresh = a.recipeDraftPatch(d.id, RecipeDraftLogic.patchBody(d))
                _state.update { it.stored(fresh) }
                then?.invoke(a, fresh)
            } catch (e: Exception) {
                _state.update { it.copy(busy = false, error = e.message ?: "$e") }
            }
        }
    }

    /** The edits first, then the model sorts the recipe; the result is looked through before it is saved. */
    fun tidy() = sync { a, d ->
        _state.update { it.copy(busy = true) }
        val fresh = a.recipeDraftTidy(d.id)
        _state.update { if (it.draft?.id == fresh.id) it.stored(fresh).copy(toast = str.get(R.string.ui_recipe_tidied)) else it }
    }

    fun save(update: Boolean? = null) = sync { a, d ->
        val res = a.recipeDraftSave(d.id, update)
        if (res.optBoolean("ok")) {
            _state.update { RecipeAddUi(toast = str.get(R.string.ui_recipe_saved)) }
            onChanged()
        } else {
            _state.update { it.stored(RecipeDraftLogic.parse(res)).copy(askDuplicate = true) }
        }
    }

    fun dismissDuplicate() = _state.update { it.copy(askDuplicate = false) }

    fun discard() {
        val a = api() ?: return
        val d = _state.value.draft ?: return close()
        scope.launch {
            try {
                a.recipeDraftDiscard(d.id)
            } catch (e: Exception) {
                // 404: already gone. Else it still waits on the server: say so instead of "discarded"
                if ((e as? io.github.jarvis.companion.data.ApiException)?.code != 404) return@launch _state.update { it.copy(error = e.message ?: "$e") }
            }
            _state.update { RecipeAddUi(toast = str.get(R.string.ui_recipe_discarded)) }
            onChanged()
        }
    }

    // --- product picker ---
    fun pickFor(i: Int?) {
        _state.update { it.copy(pickerFor = i, products = emptyList()) }
        if (i != null) search(_state.value.draft?.lines?.getOrNull(i)?.typed.orEmpty())
    }

    fun search(q: String) {
        val a = api() ?: return
        scope.launch {
            val found = runCatching { a.kitchenProducts(q.trim()) }.getOrDefault(emptyList())
            _state.update { it.copy(products = found) }
        }
    }

    fun pick(i: Int, p: ProductRef?) {
        editLine(i) { l -> if (p == null) RecipeDraftLogic.asNew(l) else RecipeDraftLogic.pick(l, p) }
        _state.update { it.copy(pickerFor = null) }
        sync()
    }

    /** Live split of the manual form's lines (local parser on the server, no model). */
    suspend fun parseLines(lines: List<String>): List<DraftLine> {
        val a = api() ?: return emptyList()
        return runCatching { a.kitchenParseLines(lines) }.getOrDefault(emptyList())
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RecipeAddSheet(c: RecipeAddController) {
    val ui by c.state.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    LaunchedEffect(ui.toast) { ui.toast?.let { Toast.makeText(ctx, it, Toast.LENGTH_SHORT).show(); c.toastShown() } }
    if (ui.step == AddStep.Closed) return
    var entered by remember(ui.step) { mutableStateOf(false) }
    val typed = entered || (ui.step == AddStep.Review && ui.edited) // a stored draft waits in the list
    val leave = rememberDiscardAsk(typed, c::back)
    FormSheet(typed, leave, c::close, back = leave) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            MonoLabel(stringResource(if (ui.editing) R.string.ui_recipe_edit else if (ui.step == AddStep.Review) R.string.ui_recipe_review else R.string.ui_recipe_add))
            ui.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            when (ui.step) {
                AddStep.Choose -> ChoosePage(c)
                AddStep.Link -> LinkPage(ui, c) { entered = it }
                AddStep.Text -> TextPage(c) { entered = it }
                AddStep.Photo -> PhotoPage(c) { entered = it }
                AddStep.Manual -> ManualPage(c) { entered = it }
                AddStep.Working -> Row(horizontalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.padding(vertical = 24.dp)) {
                    CircularProgressIndicator(color = Jarvis.Accent)
                    Text(stringResource(R.string.ui_recipe_working), color = Jarvis.TextMuted)
                }
                AddStep.Review -> ui.draft?.let { ReviewPage(ui, it, c, leave) { entered = it } }
                AddStep.Closed -> Unit
            }
        }
    }
    val d = ui.draft
    if (ui.askDuplicate && d?.duplicate != null) {
        AlertDialog(
            onDismissRequest = c::dismissDuplicate,
            text = { Text(stringResource(R.string.ui_recipe_dup_ask, d.duplicate.title)) },
            confirmButton = { TextButton(onClick = { c.dismissDuplicate(); c.save(update = true) }) { Text(stringResource(R.string.ui_recipe_update)) } },
            dismissButton = {
                Row {
                    TextButton(onClick = { c.dismissDuplicate(); c.save(update = false) }) { Text(stringResource(R.string.ui_recipe_keep_both)) }
                    TextButton(onClick = c::dismissDuplicate) { Text(stringResource(R.string.cancel)) }
                }
            },
        )
    }
    ui.pickerFor?.let { i -> ProductPicker(ui, i, c) }
}

@Composable
private fun ChoosePage(c: RecipeAddController) {
    val ctx = LocalContext.current
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        c.fromFiles(uris.take(4).mapNotNull { u -> recipeTemp(ctx, u) })
    }
    Text(stringResource(R.string.ui_recipe_how), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 24.dp)) {
        Pill(stringResource(R.string.ui_recipe_link), strong = true) { c.choose(AddStep.Link) }
        Pill(stringResource(R.string.ui_recipe_photo), strong = true) { c.choose(AddStep.Photo) }
        Pill(stringResource(R.string.ui_recipe_upload), strong = true) { picker.launch(arrayOf("image/*", "application/pdf")) }
        Pill(stringResource(R.string.ui_recipe_text), strong = true) { c.choose(AddStep.Text) }
        Pill(stringResource(R.string.ui_recipe_manual), strong = true) { c.choose(AddStep.Manual) }
    }
}

@Composable
private fun LinkPage(ui: RecipeAddUi, c: RecipeAddController, onTyped: (Boolean) -> Unit) {
    var url by rememberSaveable { mutableStateOf(ui.link) }
    LaunchedEffect(url) { onTyped(url.isNotBlank()) }
    TextField(
        url, { url = it }, Modifier.fillMaxWidth(),
        label = { Text(stringResource(R.string.ui_recipe_url)) },
        singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
    )
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 16.dp)) {
        Pill(stringResource(R.string.ui_recipe_fetch), strong = true, enabled = RecipeDraftLogic.linkIn(url) != null) {
            c.fromUrl(RecipeDraftLogic.linkIn(url) ?: url)
        }
        Pill(stringResource(R.string.cancel)) { c.close() }
    }
}

@Composable
private fun TextPage(c: RecipeAddController, onTyped: (Boolean) -> Unit) {
    var text by rememberSaveable { mutableStateOf("") }
    LaunchedEffect(text) { onTyped(text.isNotBlank()) }
    TextField(
        text, { text = it }, Modifier.fillMaxWidth().heightIn(max = 320.dp),
        label = { Text(stringResource(R.string.ui_recipe_text_hint)) },
        minLines = 5,
    )
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 16.dp)) {
        Pill(stringResource(R.string.ui_recipe_read), strong = true, enabled = text.isNotBlank()) { c.fromText(text) }
        Pill(stringResource(R.string.cancel)) { c.close() }
    }
}

@Composable
private fun PhotoPage(c: RecipeAddController, onTyped: (Boolean) -> Unit) {
    val ctx = LocalContext.current
    var photos by rememberSaveable { mutableStateOf<List<File>>(emptyList()) }
    LaunchedEffect(photos) { onTyped(photos.isNotEmpty()) }
    var cameraFile by rememberSaveable { mutableStateOf<File?>(null) }
    fun add(f: File) { photos = (photos + f).takeLast(3) }
    val gallery = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(3)) { uris ->
        uris.take(3).forEach { u -> recipeTemp(ctx, u)?.let(::add) }
    }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val f = cameraFile
        if (ok && f != null) add(f) else f?.delete()
        cameraFile = null
    }
    fun takePhoto() {
        val f = File(Staging.dir(ctx), "recipe-${System.currentTimeMillis()}.jpg")
        cameraFile = f
        camera.launch(FileProvider.getUriForFile(ctx, ctx.packageName + ".files", f))
    }
    val perm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) takePhoto() else Toast.makeText(ctx, ctx.getString(R.string.ui_cam_needed), Toast.LENGTH_SHORT).show()
    }
    Text(stringResource(R.string.ui_recipe_photo_hint), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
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
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 16.dp)) {
        Pill(stringResource(R.string.ui_recipe_read), strong = true, enabled = photos.isNotEmpty()) { c.fromPhotos(photos); photos = emptyList() }
        Pill(stringResource(R.string.cancel)) { photos.forEach { it.delete() }; c.close() }
    }
}

/** Gallery pick → a private temp file (deleted after the upload); null when it cannot be read. */
internal fun recipeTemp(ctx: android.content.Context, uri: android.net.Uri): File? = runCatching {
    val f = File(Staging.dir(ctx), "recipe-${System.nanoTime()}.tmp")
    ctx.contentResolver.openInputStream(uri)?.use { i -> f.outputStream().use { o -> i.copyTo(o) } } ?: return null
    f
}.getOrNull()

@Composable
private fun ManualPage(c: RecipeAddController, onTyped: (Boolean) -> Unit) {
    var title by rememberSaveable { mutableStateOf("") }
    var servings by rememberSaveable { mutableStateOf("2") }
    var time by rememberSaveable { mutableStateOf("") }
    var tags by rememberSaveable { mutableStateOf("") }
    var ings by rememberSaveable { mutableStateOf("") }
    var steps by rememberSaveable { mutableStateOf("") }
    LaunchedEffect(title, time, tags, ings, steps) { onTyped(listOf(title, time, tags, ings, steps).any { it.isNotBlank() }) }
    var preview by remember { mutableStateOf<List<DraftLine>>(emptyList()) }
    LaunchedEffect(ings) {
        delay(600) // debounce: split "200g Mehl" while typing, without a request per key
        val lines = ings.lines().map { it.trim() }.filter { it.isNotEmpty() }
        preview = if (lines.isEmpty()) emptyList() else c.parseLines(lines)
    }
    LazyColumn(Modifier.fillMaxWidth().heightIn(max = 560.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        item { TextField(title, { title = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_recipe_title)) }, singleLine = true) }
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                TextField(servings, { servings = it.filter(Char::isDigit).take(2) }, Modifier.weight(1f), label = { Text(stringResource(R.string.ui_recipe_servings)) }, singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                TextField(time, { time = it.filter(Char::isDigit).take(4) }, Modifier.weight(1f), label = { Text(stringResource(R.string.ui_recipe_time)) }, singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
            }
        }
        item { TextField(tags, { tags = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_recipe_tags)) }, singleLine = true) }
        item { TextField(ings, { ings = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_recipe_ingredients_hint)) }, minLines = 4) }
        if (preview.isNotEmpty()) {
            item { MonoLabel(stringResource(R.string.ui_recipe_preview)) }
            items(preview) { l -> LinePreview(l) }
        }
        item { TextField(steps, { steps = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_recipe_steps_hint)) }, minLines = 3) }
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 16.dp)) {
                Pill(stringResource(R.string.ui_recipe_next), strong = true, enabled = title.isNotBlank() && ings.isNotBlank()) {
                    c.manual(RecipeDraftLogic.manualBody(title, servings.toIntOrNull(), time.toIntOrNull(), tags, ings, steps))
                }
                Pill(stringResource(R.string.cancel)) { c.close() }
            }
        }
    }
}

@Composable
private fun LinePreview(l: DraftLine) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(if (l.qty != null) KitchenFormat.qty(l.qty, l.unit) else "–", Modifier.width(72.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        Text((if (l.unsure) "? " else "") + l.name, Modifier.weight(1f), color = Jarvis.Text, style = MaterialTheme.typography.bodySmall)
        Text(if (l.matched) "✓" else stringResource(R.string.ui_recipe_new), color = if (l.matched) Jarvis.Ok else Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall)
    }
}

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun ReviewPage(ui: RecipeAddUi, d: RecipeDraft, c: RecipeAddController, leave: () -> Unit, onTyped: (Boolean) -> Unit) {
    var newLine by rememberSaveable(d.id) { mutableStateOf("") }
    LaunchedEffect(newLine) { onTyped(newLine.isNotBlank()) }
    LazyColumn(Modifier.fillMaxWidth().heightIn(max = 620.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        d.duplicate?.let { dup ->
            item { Text(stringResource(R.string.ui_recipe_dup, dup.title), color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall) }
        }
        item { TextField(d.title, { v -> c.edit { it.copy(title = v) } }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_recipe_title)) }, singleLine = true) }
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                TextField(d.servings.toString(), { v -> v.filter(Char::isDigit).take(2).toIntOrNull()?.let { n -> c.edit { it.copy(servings = n.coerceIn(1, 99)) } } }, Modifier.weight(1f), label = { Text(stringResource(R.string.ui_recipe_servings)) }, singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                TextField(d.timeMin?.toString().orEmpty(), { v -> c.edit { it.copy(timeMin = v.filter(Char::isDigit).take(4).toIntOrNull()) } }, Modifier.weight(1f), label = { Text(stringResource(R.string.ui_recipe_time)) }, singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
            }
        }
        item {
            TextField(
                d.tags.joinToString(", "),
                { v -> c.edit { it.copy(tags = v.split(',').map(String::trim).filter(String::isNotEmpty)) } },
                Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_recipe_tags)) }, singleLine = true,
            )
        }
        d.sourceUrl?.let { u -> item { Text(stringResource(R.string.ui_recipe_source, u), color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall, maxLines = 1) } }
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Pill(stringResource(R.string.ui_recipe_tidy), enabled = !ui.busy) { c.tidy() }
                if (ui.busy) CircularProgressIndicator(Modifier.padding(start = 10.dp).width(20.dp), color = Jarvis.Accent, strokeWidth = 2.dp)
            }
            Text(stringResource(R.string.ui_recipe_tidy_hint), Modifier.padding(top = 4.dp, bottom = 6.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall)
            Row(verticalAlignment = Alignment.CenterVertically) {
                MonoLabel(stringResource(R.string.ui_ingredients, d.servings), Modifier.weight(1f))
                Pill(stringResource(R.string.ui_recipe_rematch), enabled = !ui.busy) { c.sync() }
            }
        }
        itemsIndexed(d.lines) { i, l -> LineRow(i, l, c) }
        item {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                TextField(newLine, { newLine = it }, Modifier.weight(1f), label = { Text(stringResource(R.string.ui_recipe_add_line)) }, singleLine = true)
                Pill("+", enabled = newLine.isNotBlank()) {
                    val l = RecipeDraftLogic.retyped(DraftLine("", "", null, "", null, false, null, false), newLine)
                    c.edit { it.copy(lines = it.lines + l) }
                    newLine = ""
                    c.sync()
                }
            }
        }
        item { MonoLabel(stringResource(R.string.ui_steps), Modifier.padding(top = 6.dp)) }
        itemsIndexed(d.steps) { i, s ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextField(s, { v -> c.edit { it.copy(steps = it.steps.mapIndexed { j, x -> if (j == i) v else x }) } }, Modifier.weight(1f), label = { Text("${i + 1}") })
                IconButton(onClick = { c.edit { it.copy(steps = it.steps.filterIndexed { j, _ -> j != i }) } }) { Icon(LineIcons.Close, stringResource(R.string.ui_remove), tint = Jarvis.TextMuted) }
            }
        }
        item { TextButton(onClick = { c.edit { it.copy(steps = it.steps + "") } }) { Text(stringResource(R.string.ui_recipe_add_step)) } }
        item {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 24.dp)) {
                Pill(stringResource(R.string.ui_recipe_save), strong = true, enabled = !ui.busy && RecipeDraftLogic.canSave(d)) { c.save() }
                if (ui.editing) Pill(stringResource(R.string.cancel), enabled = !ui.busy) { leave() }
                else Pill(stringResource(R.string.ui_recipe_discard), enabled = !ui.busy) { c.discard() }
                if (ui.busy) CircularProgressIndicator(Modifier.width(20.dp), color = Jarvis.Accent, strokeWidth = 2.dp)
            }
        }
    }
}

@Composable
private fun LineRow(i: Int, l: DraftLine, c: RecipeAddController) {
    GlassCard(Modifier.fillMaxWidth(), padding = 8.dp) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Row {
                    Text(if (l.qty != null) KitchenFormat.qty(l.qty, l.unit) + " " else "", color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
                    Text((if (l.unsure) "? " else "") + l.name, color = if (l.unsure) Jarvis.Warn else Jarvis.Text, style = MaterialTheme.typography.bodyMedium)
                }
                l.note?.let { Text(it, color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall, maxLines = 1) }
                val sug = l.suggestion
                when {
                    l.raw -> Unit
                    l.matched -> Text(stringResource(R.string.ui_recipe_matched, l.name), color = Jarvis.Ok, style = MaterialTheme.typography.labelSmall)
                    sug != null -> TextButton(onClick = { c.pick(i, sug) }, contentPadding = androidx.compose.foundation.layout.PaddingValues(0.dp)) {
                        Text(stringResource(R.string.ui_recipe_maybe, sug.name), color = Jarvis.Accent, style = MaterialTheme.typography.labelSmall)
                    }
                    else -> Text(stringResource(R.string.ui_recipe_new), color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall)
                }
                if (l.unsure) Text(stringResource(R.string.ui_recipe_unsure), color = Jarvis.Warn, style = MaterialTheme.typography.labelSmall)
            }
            TextButton(onClick = { c.pickFor(i) }) { Text(stringResource(R.string.ui_recipe_change)) }
            IconButton(onClick = { c.edit { it.copy(lines = it.lines.filterIndexed { j, _ -> j != i }) } }) {
                Icon(LineIcons.Close, stringResource(R.string.ui_remove), tint = Jarvis.TextMuted)
            }
        }
    }
}

@Composable
private fun ProductPicker(ui: RecipeAddUi, i: Int, c: RecipeAddController) {
    val line = ui.draft?.lines?.getOrNull(i) ?: return
    var q by rememberSaveable(i) { mutableStateOf(line.typed) }
    var text by rememberSaveable(i) { mutableStateOf(RecipeDraftLogic.lineText(line)) }
    LaunchedEffect(q) { delay(300); c.search(q) }
    AlertDialog(
        onDismissRequest = { c.pickFor(null) },
        title = { Text(stringResource(R.string.ui_recipe_pick)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                // Retype the whole line ("200g Mehl"): the server splits and re-matches it.
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextField(text, { text = it }, Modifier.weight(1f), label = { Text(stringResource(R.string.ui_recipe_line)) }, singleLine = true)
                    TextButton(onClick = { c.editLine(i) { RecipeDraftLogic.retyped(it, text) }; c.pickFor(null); c.sync() }, enabled = text.isNotBlank()) { Text(stringResource(R.string.ui_recipe_apply)) }
                }
                TextField(q, { q = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_recipe_search)) }, singleLine = true)
                LazyColumn(Modifier.heightIn(max = 260.dp)) {
                    items(ui.products, key = { it.id }) { p ->
                        TextButton(onClick = { c.pick(i, p) }, modifier = Modifier.fillMaxWidth()) {
                            Text(p.name, Modifier.fillMaxWidth(), color = if (p.id == line.productId) Jarvis.Accent else Jarvis.Text)
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = { c.pick(i, null) }) { Text(stringResource(R.string.ui_recipe_new)) } },
        dismissButton = { TextButton(onClick = { c.pickFor(null) }) { Text(stringResource(R.string.cancel)) } },
    )
}
