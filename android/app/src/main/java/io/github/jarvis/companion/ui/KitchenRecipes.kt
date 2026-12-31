package io.github.jarvis.companion.ui

import androidx.compose.runtime.saveable.rememberSaveable
import io.github.jarvis.companion.R
import android.content.pm.PackageManager
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import io.github.jarvis.companion.data.RecipeTile
import io.github.jarvis.companion.share.Staging
import java.io.File
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.data.Coverage
import io.github.jarvis.companion.data.KitchenFormat
import io.github.jarvis.companion.data.RecipeDetail
import io.github.jarvis.companion.data.RecipeSearch
import io.github.jarvis.companion.data.RecipeSummary
import io.github.jarvis.companion.ui.kit.AlertDialog
import io.github.jarvis.companion.ui.kit.FilterChip
import io.github.jarvis.companion.ui.kit.LineIcons
import io.github.jarvis.companion.ui.kit.TextField

fun LazyListScope.recipesTab(ui: KitchenUi, kitchen: KitchenController, filter: RecipeFilterState) {
    item(key = "add") {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Pill(stringResource(R.string.ui_recipe_add), strong = true) { kitchen.recipeAdd.open() }
        }
    }
    if (ui.drafts.isNotEmpty()) {
        item(key = "drafts") { MonoLabel(stringResource(R.string.ui_recipe_drafts)) }
        items(ui.drafts, key = { "d${it.id}" }) { d ->
            GlassCard(Modifier.fillMaxWidth(), padding = 12.dp, onClick = { kitchen.recipeAdd.openDraft(d.id) }) {
                Text(d.title, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(stringResource(R.string.ui_recipe_draft_meta, d.ingredients, stringResource(originLabel(d.origin))), style = MaterialTheme.typography.bodySmall, color = Jarvis.Warn)
            }
        }
    }
    if (ui.cookView) {
        // "What can I cook?": the server's best-coverage list (GET /kitchen/cookable), fully cookable first
        item(key = "cookview") {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                MonoLabel(stringResource(R.string.ts_cook_title), Modifier.weight(1f), color = Jarvis.Accent)
                Pill(stringResource(R.string.ts_cook_all)) { kitchen.showAllRecipes() }
            }
        }
        if (ui.loaded && ui.cookable.isEmpty()) item(key = "cookempty") { Text(stringResource(R.string.ts_cook_empty), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium) }
    }
    if (ui.recipes.isEmpty()) {
        emptyHint(if (ui.loaded) R.string.kt_recipes_empty else R.string.kt_pull_to_load)
        return
    }
    if (ui.cookView) {
        // Best coverage first.
        val sorted = ui.recipes.filter { it.id in ui.cookable }.sortedByDescending { ui.cookable[it.id]?.share ?: -1.0 }
        items(sorted, key = { "r${it.id}" }) { RecipeCard(it, ui.cookable[it.id], kitchen) }
        return
    }
    // All recipes A-Z (or most cookable first), searchable by name, tag, ingredient or alias.
    val shown = RecipeSearch.filter(ui.recipes, filter.query, filter.byCookable)
    item(key = "rsearch") { RecipeSearchBar(filter, shown.size, ui.recipes.size) }
    items(shown, key = { "r${it.id}" }) { RecipeCard(it, ui.cookable[it.id], kitchen) }
}

/** Search text and sort order of the recipe list; lives above the lazy list so rows stay real items. */
class RecipeFilterState(query: String = "", byCookable: Boolean = false) {
    var query by mutableStateOf(query)
    var byCookable by mutableStateOf(byCookable)

    companion object {
        val Saver = androidx.compose.runtime.saveable.Saver<RecipeFilterState, List<String>>(
            save = { listOf(it.query, it.byCookable.toString()) },
            restore = { RecipeFilterState(it[0], it[1] == "true") },
        )
    }
}

@Composable
private fun RecipeSearchBar(filter: RecipeFilterState, shownCount: Int, total: Int) {
    var query by filter::query
    Column(Modifier.fillMaxWidth()) {
        TextField(
            query, { query = it }, Modifier.fillMaxWidth(), singleLine = true,
            label = { Text(stringResource(R.string.ui_recipe_list_search)) },
            trailingIcon = { if (query.isNotEmpty()) IconButton(onClick = { query = "" }) { Icon(LineIcons.Close, null, tint = Jarvis.TextMuted) } },
        )
        Row(Modifier.padding(vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            FilterChip(!filter.byCookable, { filter.byCookable = false }, { Text(stringResource(R.string.ui_recipe_sort_az)) })
            FilterChip(filter.byCookable, { filter.byCookable = true }, { Text(stringResource(R.string.ui_recipe_sort_cookable)) })
            Text(stringResource(R.string.ui_recipe_n_of_m, shownCount, total), Modifier.weight(1f).padding(start = 6.dp), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        }
        if (shownCount == 0) Text(stringResource(R.string.ui_recipe_no_match, query.trim()), Modifier.padding(vertical = 12.dp), color = Jarvis.TextMuted)
    }
}

private fun originLabel(origin: String) = when (origin) {
    "link" -> R.string.ui_recipe_link
    "photo" -> R.string.ui_recipe_photo
    "manual" -> R.string.ui_recipe_manual
    "chat" -> R.string.ui_recipe_chat
    else -> R.string.ui_recipe_text
}

@Composable
private fun RecipeCard(r: RecipeSummary, c: Coverage?, kitchen: KitchenController) {
    GlassCard(Modifier.fillMaxWidth(), padding = 12.dp, onClick = { kitchen.openRecipe(r.id) }) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            RecipePhoto(r, kitchen, thumb = true, Modifier.size(52.dp))
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(r.title, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                val meta = listOfNotNull(r.timeMin?.let { "$it min" }, "${r.servings} servings", r.tags.take(3).joinToString(", ").ifEmpty { null })
                Text(meta.joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 1)
                c?.expiring?.takeIf { it.isNotEmpty() }?.let {
                    Text(stringResource(R.string.ui_uses_up, it.joinToString(", ")), style = MaterialTheme.typography.bodySmall, color = Jarvis.Warn, maxLines = 1)
                }
            }
            // Newer servers send every recipe's share; older ones only the top /cookable hits (else no chip).
            val share = r.share ?: c?.share
            when {
                r.unknown -> Unit
                KitchenFormat.cookable(c) || (r.untracked == 0 && RecipeSearch.band(share) == RecipeSearch.Band.FULL) -> Badge(stringResource(R.string.ui_cookable), ok = true)
                share != null -> ShareChip(share)
            }
        }
    }
}

/** Dish photo ([thumb]: list row size) or, without one / while loading, the coloured letter tile. */
@Composable
private fun RecipePhoto(r: RecipeSummary, kitchen: KitchenController, thumb: Boolean, modifier: Modifier) {
    val path = r.image
    val bmp by produceState<android.graphics.Bitmap?>(null, path, thumb) { value = path?.let { kitchen.recipePhoto(it, thumb) } }
    Box(modifier.clip(RoundedCornerShape(if (thumb) 12.dp else 16.dp)), contentAlignment = Alignment.Center) {
        val b = bmp
        if (b != null) Image(b.asImageBitmap(), r.title, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
        else LetterTile(r.title, large = !thumb)
    }
}

/** Theme tokens the letter tiles pick from (by [RecipeTile.colorIndex]). */
private val tilePalette: List<Color> @Composable get() = listOf(Jarvis.Accent, Jarvis.Ok, Jarvis.Warn, Jarvis.Error, Jarvis.TextMuted)

@Composable
private fun LetterTile(title: String, large: Boolean) {
    val palette = tilePalette
    val color = palette[RecipeTile.colorIndex(title, palette.size)]
    Box(Modifier.fillMaxSize().background(color.copy(alpha = 0.2f)), contentAlignment = Alignment.Center) {
        Text(
            RecipeTile.letter(title), color = color,
            style = if (large) MaterialTheme.typography.displayMedium else MaterialTheme.typography.titleLarge,
        )
    }
}

/** Recipe detail header: photo or letter tile, and Add/Change (camera or gallery) / Remove photo. */
@Composable
private fun PhotoHeader(r: RecipeSummary, kitchen: KitchenController) {
    val ctx = LocalContext.current
    val busy = kitchen.state.collectAsState().value.photoBusy
    var choosing by remember { mutableStateOf(false) }
    var cameraFile by rememberSaveable { mutableStateOf<File?>(null) }
    var cropFile by rememberSaveable { mutableStateOf<File?>(null) } // picked/taken photo waiting for the crop step
    val gallery = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        uri?.let { recipeTemp(ctx, it) }?.let { cropFile = it }
    }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val f = cameraFile
        if (ok && f != null) cropFile = f else f?.delete()
        cameraFile = null
    }
    cropFile?.let { f ->
        PhotoCropDialog(f) { out ->
            cropFile = null
            if (out != null) kitchen.setRecipePhoto(r.id, out)
        }
    }
    fun takePhoto() {
        val f = File(Staging.dir(ctx), "dish-${System.currentTimeMillis()}.jpg")
        cameraFile = f
        camera.launch(FileProvider.getUriForFile(ctx, ctx.packageName + ".files", f))
    }
    val perm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) takePhoto() else Toast.makeText(ctx, ctx.getString(R.string.ui_cam_needed), Toast.LENGTH_SHORT).show()
    }
    val maxH = (LocalConfiguration.current.screenHeightDp * 0.4f).dp
    val path = r.image
    val full by produceState<android.graphics.Bitmap?>(null, path) { value = path?.let { kitchen.recipePhoto(it, false) } }
    Box(Modifier.fillMaxWidth().heightIn(min = 120.dp, max = maxH), contentAlignment = Alignment.Center) {
        val b = full
        // the whole (already cropped) dish picture, fit to width; the letter tile while loading / without one
        if (b != null) {
            Image(b.asImageBitmap(), r.title, Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)), contentScale = ContentScale.Fit)
        } else {
            Box(Modifier.fillMaxWidth().height(160.dp).clip(RoundedCornerShape(16.dp))) { LetterTile(r.title, large = true) }
        }
        if (busy) {
            Box(Modifier.fillMaxSize().clip(RoundedCornerShape(16.dp)).background(Jarvis.Panel.copy(alpha = 0.6f)), contentAlignment = Alignment.Center) {
                BreathSpinner(size = 40.dp)
            }
        }
    }
    if (!r.photos) return // older server: letter tile only
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        if (choosing) {
            Pill(stringResource(R.string.ui_stocktake_camera), enabled = !busy) {
                choosing = false
                if (ContextCompat.checkSelfPermission(ctx, android.Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) takePhoto()
                else perm.launch(android.Manifest.permission.CAMERA)
            }
            Pill(stringResource(R.string.ui_stocktake_gallery), enabled = !busy) {
                choosing = false
                gallery.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
            }
            TextButton(onClick = { choosing = false }) { Text(stringResource(R.string.cancel)) }
        } else {
            TextButton(onClick = { choosing = true }, enabled = !busy) {
                Text(stringResource(if (r.image == null) R.string.ui_recipe_photo_add else R.string.ui_recipe_photo_change))
            }
            if (r.image != null) {
                TextButton(onClick = { kitchen.removeRecipePhoto(r.id) }, enabled = !busy) {
                    Text(stringResource(R.string.ui_recipe_photo_remove), color = Jarvis.TextMuted)
                }
            }
        }
    }
}

/** "71 %" coverage chip, coloured by band (at least half: warn, less: muted). */
@Composable
private fun ShareChip(share: Double) {
    val color = when (RecipeSearch.band(share)) { RecipeSearch.Band.FULL -> Jarvis.Ok; RecipeSearch.Band.MID -> Jarvis.Warn; else -> Jarvis.TextMuted }
    Text(
        stringResource(R.string.ui_percent, RecipeSearch.percent(share) ?: 0),
        Modifier.clip(Jarvis.Pill).background(color.copy(alpha = 0.15f)).padding(horizontal = 10.dp, vertical = 4.dp),
        style = Jarvis.Label,
        color = color,
    )
}

@Composable
private fun Badge(text: String, ok: Boolean) {
    val color = if (ok) Jarvis.Ok else Jarvis.TextMuted
    Text(
        text,
        Modifier.clip(Jarvis.Pill).background(color.copy(alpha = 0.15f)).padding(horizontal = 10.dp, vertical = 4.dp),
        style = Jarvis.Label,
        color = color,
    )
}

@Composable
fun RecipeDetailDialog(d: RecipeDetail, kitchen: KitchenController) {
    val id = d.summary.id
    var askDelete by remember(id) { mutableStateOf(false) }
    if (askDelete) AlertDialog(
        onDismissRequest = { askDelete = false },
        title = { Text(stringResource(R.string.ui_recipe_delete_ask, d.summary.title)) },
        text = { Text(stringResource(R.string.ui_recipe_delete_hint)) },
        confirmButton = { TextButton(onClick = { askDelete = false; kitchen.deleteRecipe(id) }) { Text(stringResource(R.string.ui_delete), color = Jarvis.Error) } },
        dismissButton = { TextButton(onClick = { askDelete = false }) { Text(stringResource(R.string.cancel)) } },
    ) else AlertDialog(
        onDismissRequest = kitchen::closeRecipe,
        title = { Text(d.summary.title) },
        text = {
            Column(Modifier.heightIn(max = 560.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                PhotoHeader(d.summary, kitchen)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(onClick = { kitchen.editRecipe(id) }) { Text(stringResource(R.string.ui_recipe_edit)) }
                    TextButton(onClick = { askDelete = true }) { Text(stringResource(R.string.ui_delete), color = Jarvis.Error) }
                }
                KitchenFormat.badge(d.coverage, LocalContext.current.appStrings())?.let { Badge(it, ok = KitchenFormat.cookable(d.coverage)) }
                MonoLabel(stringResource(R.string.ui_ingredients, d.coverage?.servings ?: d.summary.servings), Modifier.padding(top = 6.dp))
                if (d.coverage?.untracked?.isNotEmpty() == true) Text(stringResource(R.string.ui_untracked_hint), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                d.ingredients.forEach { ing ->
                    val missing = KitchenFormat.isMissing(ing, d.coverage)
                    val unknown = KitchenFormat.isUntracked(ing, d.coverage)
                    val similar = if (missing) null else KitchenFormat.similarFor(ing, d.coverage)
                    Row {
                        Text(
                            if (unknown) "•  " else if (missing) "✗ " else if (similar != null) "≈ " else "✓ ",
                            color = if (unknown) Jarvis.TextMuted else if (missing) Jarvis.Error else if (similar != null) Jarvis.Accent else Jarvis.Ok,
                        )
                        Column(Modifier.weight(1f)) {
                            Text(
                                ing.name + (if (ing.optional) " (optional)" else ""),
                                color = if (missing) Jarvis.Text else Jarvis.TextMuted,
                            )
                            if (similar != null) {
                                Text(stringResource(R.string.ui_similar_have, similar), color = Jarvis.Accent, style = MaterialTheme.typography.bodySmall)
                            }
                        }
                        Text(KitchenFormat.qty(ing.qty, ing.unit), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                    }
                }
                if (d.steps.isNotEmpty()) {
                    MonoLabel(stringResource(R.string.ui_steps), Modifier.padding(top = 8.dp))
                    d.steps.forEachIndexed { i, s -> Text("${i + 1}. $s", style = MaterialTheme.typography.bodySmall, color = Jarvis.Text) }
                }
            }
        },
        confirmButton = { TextButton(onClick = { kitchen.cooked(id) }) { Text(stringResource(R.string.ui_cooked)) } },
        dismissButton = {
            Row {
                if (d.coverage?.missing?.isNotEmpty() == true || d.coverage?.untracked?.isNotEmpty() == true) TextButton(onClick = { kitchen.shopMissing(id) }) { Text(stringResource(R.string.ui_shop_missing)) }
                TextButton(onClick = kitchen::closeRecipe) { Text(stringResource(R.string.ui_close)) }
            }
        },
    )
}
