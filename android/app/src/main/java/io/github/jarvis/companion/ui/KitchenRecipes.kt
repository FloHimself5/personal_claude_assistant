package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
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
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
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

fun LazyListScope.recipesTab(ui: KitchenUi, kitchen: KitchenController, filter: RecipeFilterState) {
    item(key = "add") {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Pill(stringResource(R.string.ui_recipe_add), strong = true) { kitchen.recipeAdd.open() }
        }
    }
    if (ui.drafts.isNotEmpty()) {
        item(key = "drafts") { MonoLabel(stringResource(R.string.ui_recipe_drafts)) }
        items(ui.drafts, key = { "d${it.id}" }) { d ->
            GlassCard(Modifier.fillMaxWidth(), padding = 12.dp, border = Jarvis.Border, onClick = { kitchen.recipeAdd.openDraft(d.id) }) {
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
        OutlinedTextField(
            query, { query = it }, Modifier.fillMaxWidth(), singleLine = true,
            label = { Text(stringResource(R.string.ui_recipe_list_search)) },
            trailingIcon = { if (query.isNotEmpty()) IconButton(onClick = { query = "" }) { Icon(Icons.Default.Close, null, tint = Jarvis.TextMuted) } },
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
                KitchenFormat.cookable(c) || RecipeSearch.band(share) == RecipeSearch.Band.FULL -> Badge(stringResource(R.string.ui_cookable), ok = true)
                share != null -> ShareChip(share)
            }
        }
    }
}

/** "71 %" coverage chip, coloured by band (at least half: warn, less: muted). */
@Composable
private fun ShareChip(share: Double) {
    val color = if (RecipeSearch.band(share) == RecipeSearch.Band.MID) Jarvis.Warn else Jarvis.TextMuted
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
        text.uppercase(),
        Modifier.clip(Jarvis.Pill).background(color.copy(alpha = 0.15f)).padding(horizontal = 10.dp, vertical = 4.dp),
        style = Jarvis.Label,
        color = color,
    )
}

@Composable
fun RecipeDetailDialog(d: RecipeDetail, kitchen: KitchenController) {
    val id = d.summary.id
    AlertDialog(
        onDismissRequest = kitchen::closeRecipe,
        containerColor = Jarvis.Panel,
        title = { Text(d.summary.title) },
        text = {
            Column(Modifier.heightIn(max = 480.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                KitchenFormat.badge(d.coverage, LocalContext.current.appStrings())?.let { Badge(it, ok = KitchenFormat.cookable(d.coverage)) }
                MonoLabel(stringResource(R.string.ui_ingredients, d.coverage?.servings ?: d.summary.servings), Modifier.padding(top = 6.dp))
                d.ingredients.forEach { ing ->
                    val missing = KitchenFormat.isMissing(ing, d.coverage)
                    val similar = if (missing) null else KitchenFormat.similarFor(ing, d.coverage)
                    Row {
                        Text(
                            if (missing) "✗ " else if (similar != null) "≈ " else "✓ ",
                            color = if (missing) Jarvis.Error else if (similar != null) Jarvis.Accent else Jarvis.Ok,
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
                if (d.coverage?.missing?.isNotEmpty() == true) TextButton(onClick = { kitchen.shopMissing(id) }) { Text(stringResource(R.string.ui_shop_missing)) }
                TextButton(onClick = kitchen::closeRecipe) { Text(stringResource(R.string.ui_close)) }
            }
        },
    )
}
