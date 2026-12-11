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
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.data.Coverage
import io.github.jarvis.companion.data.KitchenFormat
import io.github.jarvis.companion.data.RecipeDetail
import io.github.jarvis.companion.data.RecipeSummary

fun LazyListScope.recipesTab(ui: KitchenUi, kitchen: KitchenController) {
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
    if (ui.recipes.isEmpty()) emptyHint(if (ui.loaded) R.string.kt_recipes_empty else R.string.kt_pull_to_load)
    // Best coverage first.
    val sorted = ui.recipes.filter { !ui.cookView || it.id in ui.cookable }.sortedByDescending { ui.cookable[it.id]?.share ?: -1.0 }
    items(sorted, key = { "r${it.id}" }) { RecipeCard(it, ui.cookable[it.id], kitchen) }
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
            KitchenFormat.badge(c, LocalContext.current.appStrings())?.let { Badge(it, ok = KitchenFormat.cookable(c)) }
        }
    }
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
                    Row {
                        Text(if (missing) "✗ " else "✓ ", color = if (missing) Jarvis.Error else Jarvis.Ok)
                        Text(
                            ing.name + (if (ing.optional) " (optional)" else ""),
                            Modifier.weight(1f),
                            color = if (missing) Jarvis.Text else Jarvis.TextMuted,
                        )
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
