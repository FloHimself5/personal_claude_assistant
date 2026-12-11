package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.data.DuplicateRow
import io.github.jarvis.companion.data.KitchenFormat
import io.github.jarvis.companion.data.ShopEntry
import io.github.jarvis.companion.data.StockRow
import io.github.jarvis.companion.data.StockSearch
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.FilterChip
import androidx.compose.runtime.key
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight

// ---- Shopping tab ----

fun LazyListScope.shoppingTab(ui: KitchenUi, kitchen: KitchenController) {
    item { AddItemRow("Add") { n, q, u -> kitchen.addShopping(n, q, u) } }
    if (ui.shopping.isEmpty()) emptyHint(if (ui.loaded) "The shopping list is empty." else "Pull down to load.")
    items(ui.shopping, key = { "s${it.id}" }) { ShopRow(it, ui.me, kitchen) }
}

@Composable
private fun ShopRow(e: ShopEntry, me: String, kitchen: KitchenController) {
    GlassCard(Modifier.fillMaxWidth(), padding = 4.dp) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Checkbox(
                checked = false,
                onCheckedChange = { kitchen.check(e.id) },
                colors = CheckboxDefaults.colors(uncheckedColor = Jarvis.Accent),
            )
            Column(Modifier.weight(1f)) {
                NameWithBy(e.text, KitchenFormat.byOther(e.addedByInstance, me))
                val q = KitchenFormat.qty(e.qty, e.unit)
                val by = if (e.addedBy == "user" || e.addedBy.isEmpty()) "" else e.addedBy
                if (q.isNotEmpty() || by.isNotEmpty()) {
                    Text(listOf(q, by).filter { it.isNotEmpty() }.joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                }
            }
            IconButton(onClick = { kitchen.removeShopping(e.id) }) { Icon(Icons.Default.Delete, "Delete", tint = Jarvis.TextMuted) }
        }
    }
}

/** Item name plus a small "by <name>" chip when another Jarvis instance added it (shared kitchen). */
@Composable
private fun NameWithBy(name: String, by: String?, query: String = "") {
    Row(verticalAlignment = Alignment.CenterVertically) {
        val hl = StockSearch.highlight(name, query)
        val text = buildAnnotatedString {
            append(name)
            hl?.let { addStyle(SpanStyle(color = Jarvis.Accent, fontWeight = FontWeight.Bold), it.first, it.last + 1) }
        }
        Text(text, color = Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
        if (by != null) {
            Box(
                Modifier
                    .padding(start = 6.dp)
                    .border(1.dp, Jarvis.BorderSoft, Jarvis.Pill)
                    .padding(horizontal = 7.dp, vertical = 1.dp),
            ) { Text(by, style = Jarvis.Label, color = Jarvis.TextMuted, maxLines = 1) }
        }
    }
}

// ---- Stock tab ----

fun LazyListScope.stockTab(ui: KitchenUi, kitchen: KitchenController) {
    item { AddItemRow("Add") { n, q, u -> kitchen.addStock(n, q, u, null) } }
    if (ui.stock.isEmpty()) {
        emptyHint(if (ui.loaded) "Nothing in stock yet. Scan your purchases to fill it." else "Pull down to load.")
        return
    }
    if (ui.duplicates.isNotEmpty()) item { DuplicatesSection(ui.duplicates, kitchen) }
    item { StockSearchBar(ui, kitchen) }
}

/** "In two places": products an earlier stock take left in more than one place; keep both or only one. */
@Composable
private fun DuplicatesSection(rows: List<DuplicateRow>, kitchen: KitchenController) {
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        MonoLabel(stringResource(R.string.ui_dups_title))
        rows.forEach { d ->
            GlassCard(Modifier.fillMaxWidth(), padding = 8.dp, border = Jarvis.Warn) {
                Column {
                    Text(d.name, color = Jarvis.Text)
                    val labels = d.places.map { "${KitchenFormat.qty(it.qty, it.unit)} ${stockLocLabel(it.location)}" }
                    Text(
                        labels.joinToString(" · "),
                        style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted,
                    )
                    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Pill(stringResource(R.string.ui_dups_keep_both)) { kitchen.keepOnly(d, "both") }
                        d.places.forEach { p ->
                            Pill(stringResource(R.string.ui_dups_keep_only, stockLocLabel(p.location))) { kitchen.keepOnly(d, p.location) }
                        }
                    }
                }
            }
        }
        Spacer(Modifier.height(8.dp))
    }
}

/** Localized label for a stock location key; custom locations are just capitalized. */
@Composable
internal fun stockLocLabel(loc: String): String = when (loc) {
    "storage", "pantry" -> stringResource(R.string.ui_stock_loc_storage)
    "fridge" -> stringResource(R.string.ui_stocktake_loc_fridge)
    "freezer" -> stringResource(R.string.ui_stocktake_loc_freezer)
    "household" -> stringResource(R.string.ui_stocktake_loc_household)
    else -> loc.replaceFirstChar { it.uppercase() }
}

@Composable
private fun StockSearchBar(ui: KitchenUi, kitchen: KitchenController) {
    var query by rememberSaveable { mutableStateOf("") }
    var loc by rememberSaveable { mutableStateOf<String?>(null) }
    val counts = StockSearch.counts(ui.stock, query)
    val locations = (ui.locations + ui.stock.map { it.location }).distinct()
    val shown = StockSearch.filter(ui.stock, query, loc)
    Column(Modifier.fillMaxWidth()) {
        OutlinedTextField(
            query, { query = it }, Modifier.fillMaxWidth(), singleLine = true,
            label = { Text(stringResource(R.string.ui_stock_search)) },
            trailingIcon = { if (query.isNotEmpty()) IconButton(onClick = { query = "" }) { Icon(Icons.Default.Close, null, tint = Jarvis.TextMuted) } },
        )
        Row(Modifier.horizontalScroll(rememberScrollState()).padding(vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            FilterChip(loc == null, { loc = null }, { Text("${stringResource(R.string.ui_stock_all)} ${counts[null] ?: 0}") })
            locations.forEach { l ->
                FilterChip(loc == l, { loc = l }, { Text("${stockLocLabel(l)} ${counts[l] ?: 0}") })
            }
        }
        Text(stringResource(R.string.ui_stock_n_of_m, shown.size, ui.stock.size), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        if (shown.isEmpty()) {
            val q = query.trim()
            Text(stringResource(R.string.ui_stock_no_match, q), Modifier.padding(vertical = 12.dp), color = Jarvis.TextMuted)
            if (q.isNotEmpty()) TextButton(onClick = { kitchen.addShopping(q, null, null) }) { Text(stringResource(R.string.ui_stock_add_to_list, q)) }
        }
        // Expiring first, then by location and name.
        val sorted = shown.sortedWith(compareBy<StockRow>({ it.id !in ui.expiringIds }, { it.location }, { it.name.lowercase() }))
        sorted.forEach { key(it.id) { StockCard(it, it.id in ui.expiringIds, ui.me, kitchen, query, locations); Spacer(Modifier.height(8.dp)) } }
    }
}

@Composable
private fun StockCard(row: StockRow, expiring: Boolean, me: String, kitchen: KitchenController, query: String, locations: List<String>) {
    var editing by rememberSaveable(row.id) { mutableStateOf(false) }
    val step = KitchenFormat.step(row.unit)
    GlassCard(Modifier.fillMaxWidth(), padding = 8.dp, border = if (expiring) Jarvis.Warn else Jarvis.BorderSoft, onClick = { editing = true }) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                NameWithBy(row.name, KitchenFormat.byOther(row.addedByInstance, me), query)
                val bb = row.bestBefore?.let { " · best before $it" }.orEmpty()
                Text(
                    "${KitchenFormat.qty(row.qty, row.unit)} · ${stockLocLabel(row.location)}$bb",
                    style = MaterialTheme.typography.bodySmall,
                    color = if (expiring) Jarvis.Warn else Jarvis.TextMuted,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            IconButton(onClick = { kitchen.bump(row, -step) }) { Text("−", color = Jarvis.Accent, style = MaterialTheme.typography.titleLarge) }
            IconButton(onClick = { kitchen.bump(row, step) }) { Icon(Icons.Default.Add, "More", tint = Jarvis.Accent) }
        }
    }
    if (editing) EditQtyDialog(row, kitchen, locations) { editing = false }
}

@Composable
private fun EditQtyDialog(row: StockRow, kitchen: KitchenController, locations: List<String>, close: () -> Unit) {
    var text by rememberSaveable { mutableStateOf(KitchenFormat.num(row.qty)) }
    val qty = text.trim().replace(',', '.').toDoubleOrNull()
    AlertDialog(
        onDismissRequest = close,
        containerColor = Jarvis.Panel,
        title = { Text(row.name) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(text, { text = it }, label = { Text(stringResource(R.string.ui_amount_at, row.unit, row.location)) }, singleLine = true)
                Text(stringResource(R.string.ui_stock_move_to), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    locations.filter { it != row.location && !(it == "pantry" && row.location == "storage") }.forEach { l ->
                        Pill(stockLocLabel(l)) { kitchen.moveStock(row, l); close() }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(enabled = qty != null && qty >= 0, onClick = { qty?.let { kitchen.setQty(row, it) }; close() }) { Text(stringResource(R.string.ui_save)) }
        },
        dismissButton = {
            Row {
                TextButton(onClick = { kitchen.deleteStock(row); close() }) { Text(stringResource(R.string.ui_remove), color = Jarvis.Error) }
                TextButton(onClick = close) { Text(stringResource(R.string.cancel)) }
            }
        },
    )
}
