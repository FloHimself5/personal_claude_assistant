package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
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
import io.github.jarvis.companion.data.PriceSeries
import io.github.jarvis.companion.data.PriceSpark
import io.github.jarvis.companion.data.UseItUp
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import io.github.jarvis.companion.data.KitchenFormat
import io.github.jarvis.companion.data.ShopEntry
import io.github.jarvis.companion.data.StockRow
import io.github.jarvis.companion.data.StockSearch
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.rememberScrollState
import androidx.compose.runtime.key
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.graphics.Color
import io.github.jarvis.companion.ui.kit.AlertDialog
import io.github.jarvis.companion.ui.kit.Checkbox
import io.github.jarvis.companion.ui.kit.FilterChip
import io.github.jarvis.companion.ui.kit.LineIcons
import io.github.jarvis.companion.ui.kit.TextField
import androidx.compose.foundation.background

// ---- Shopping tab ----

fun LazyListScope.shoppingTab(ui: KitchenUi, kitchen: KitchenController) {
    item { AddItemRow { n, q, u -> kitchen.addShopping(n, q, u) } }
    if (ui.shopping.isEmpty()) emptyHint(if (ui.loaded) R.string.kt_shopping_empty else R.string.kt_pull_to_load)
    items(ui.shopping, key = { "s${it.id}" }) { ShopRow(it, ui.me, kitchen) }
}

@Composable
private fun ShopRow(e: ShopEntry, me: String, kitchen: KitchenController) {
    GlassCard(Modifier.fillMaxWidth(), padding = 4.dp) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Checkbox(
                checked = false,
                onCheckedChange = { kitchen.check(e.id) },
            )
            Column(Modifier.weight(1f)) {
                NameWithBy(e.text, KitchenFormat.byOther(e.addedByInstance, me))
                val q = KitchenFormat.qty(e.qty, e.unit)
                val by = if (e.addedBy == "user" || e.addedBy.isEmpty()) "" else e.addedBy
                if (q.isNotEmpty() || by.isNotEmpty()) {
                    Text(listOf(q, by).filter { it.isNotEmpty() }.joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                }
            }
            IconButton(onClick = { kitchen.removeShopping(e.id) }) { Icon(LineIcons.Delete, stringResource(R.string.kt_delete), tint = Jarvis.TextMuted) }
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
                    .background(Jarvis.SurfaceStrong, Jarvis.Pill)
                    .padding(horizontal = 7.dp, vertical = 1.dp),
            ) { Text(by, style = Jarvis.Label, color = Jarvis.TextMuted, maxLines = 1) }
        }
    }
}

// ---- Stock tab ----

fun LazyListScope.stockTab(ui: KitchenUi, kitchen: KitchenController, filter: StockFilterState) {
    item { AddItemRow { n, q, u -> kitchen.addStock(n, q, u, null) } }
    if (ui.stock.isEmpty()) {
        emptyHint(if (ui.loaded) R.string.kt_stock_empty else R.string.kt_pull_to_load)
        return
    }
    ui.useItUp?.takeIf { it.items.isNotEmpty() }?.let { u -> item { UseItUpSection(u, kitchen) } }
    if (ui.duplicates.isNotEmpty()) item { DuplicatesSection(ui.duplicates, kitchen) }
    val locations = (ui.locations + ui.stock.map { it.location }).distinct()
    val shown = StockSearch.filter(ui.stock, filter.query, filter.loc)
    item { StockSearchBar(ui, kitchen, filter, locations, shown.size) }
    // Expiring first, then by location and name; one lazy item per row.
    val sorted = shown.sortedWith(compareBy<StockRow>({ it.id !in ui.expiringIds }, { it.location }, { it.name.lowercase() }))
    items(sorted, key = { "k${it.id}" }) { StockCard(it, it.id in ui.expiringIds, ui.me, kitchen, filter.query, locations) }
}

/** Search text and location chip of the stock tab; lives above the lazy list so rows can be real items. */
class StockFilterState(query: String = "", loc: String? = null) {
    var query by mutableStateOf(query)
    var loc by mutableStateOf(loc)

    companion object {
        val Saver = androidx.compose.runtime.saveable.Saver<StockFilterState, List<String>>(
            save = { listOf(it.query, it.loc.orEmpty()) },
            restore = { StockFilterState(it[0], it[1].ifEmpty { null }) },
        )
    }
}

/** "Use it up": stock that expires soon and the top recipes that use it (ranked on the server, no model). */
@Composable
private fun UseItUpSection(u: UseItUp, kitchen: KitchenController) {
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        MonoLabel(stringResource(R.string.ui_useup_title))
        GlassCard(Modifier.fillMaxWidth(), padding = 8.dp, tone = Jarvis.Warn) {
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                u.items.take(8).forEach { e ->
                    val whenText = when {
                        e.daysLeft < 0 -> stringResource(R.string.ui_useup_expired)
                        e.daysLeft == 0 -> stringResource(R.string.ui_useup_today)
                        e.daysLeft == 1 -> stringResource(R.string.ui_useup_tomorrow)
                        else -> stringResource(R.string.ui_useup_in_days, e.daysLeft)
                    }
                    Text("${e.name} · ${KitchenFormat.qty(e.qty, e.unit)} · $whenText", color = Jarvis.Text, style = MaterialTheme.typography.bodySmall)
                }
                if (u.items.size > 8) Text(stringResource(R.string.ui_useup_more, u.items.size - 8), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            }
        }
        u.recipes.forEach { r ->
            GlassCard(Modifier.fillMaxWidth(), padding = 8.dp, onClick = { kitchen.openRecipe(r.id) }) {
                Text(r.title, color = Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(stringResource(R.string.ui_uses_up, r.uses.joinToString(", ")), style = MaterialTheme.typography.bodySmall, color = Jarvis.Warn, maxLines = 1)
            }
        }
        Spacer(Modifier.height(8.dp))
    }
}

/** Receipt unit prices of a product over time (stock dialog); nothing when fewer than two purchases. */
@Composable
private fun PriceSparkline(series: PriceSeries) {
    val pts = PriceSpark.normalize(series.points)
    if (pts.isEmpty()) return
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(stringResource(R.string.ui_price_title, series.unit), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        val line = Jarvis.Accent
        androidx.compose.foundation.Canvas(Modifier.fillMaxWidth().height(36.dp)) {
            val path = androidx.compose.ui.graphics.Path()
            pts.forEachIndexed { i, (x, y) ->
                val px = x * size.width
                val py = size.height - y * size.height
                if (i == 0) path.moveTo(px, py) else path.lineTo(px, py)
            }
            drawPath(path, line, style = androidx.compose.ui.graphics.drawscope.Stroke(width = 3f))
            val (lx, ly) = pts.last()
            drawCircle(line, 5f, androidx.compose.ui.geometry.Offset(lx * size.width, size.height - ly * size.height))
        }
        Text(stringResource(R.string.ui_price_now, series.latest, series.median), color = Jarvis.Text, style = MaterialTheme.typography.bodySmall)
    }
}

/** "In two places": products an earlier stock take left in more than one place; keep both or only one. */
@Composable
private fun DuplicatesSection(rows: List<DuplicateRow>, kitchen: KitchenController) {
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        MonoLabel(stringResource(R.string.ui_dups_title))
        rows.forEach { d ->
            GlassCard(Modifier.fillMaxWidth(), padding = 8.dp, tone = Jarvis.Warn) {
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
private fun StockSearchBar(ui: KitchenUi, kitchen: KitchenController, filter: StockFilterState, locations: List<String>, shownCount: Int) {
    var query by filter::query
    var loc by filter::loc
    val counts = StockSearch.counts(ui.stock, query)
    Column(Modifier.fillMaxWidth()) {
        TextField(
            query, { query = it }, Modifier.fillMaxWidth(), singleLine = true,
            label = { Text(stringResource(R.string.ui_stock_search)) },
            trailingIcon = { if (query.isNotEmpty()) IconButton(onClick = { query = "" }) { Icon(LineIcons.Close, null, tint = Jarvis.TextMuted) } },
        )
        Row(Modifier.horizontalScroll(rememberScrollState()).padding(vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            FilterChip(loc == null, { loc = null }, { Text("${stringResource(R.string.ui_stock_all)} ${counts[null] ?: 0}") })
            locations.forEach { l ->
                FilterChip(loc == l, { loc = l }, { Text("${stockLocLabel(l)} ${counts[l] ?: 0}") })
            }
        }
        Text(stringResource(R.string.ui_stock_n_of_m, shownCount, ui.stock.size), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        if (shownCount == 0) {
            val q = query.trim()
            Text(stringResource(R.string.ui_stock_no_match, q), Modifier.padding(vertical = 12.dp), color = Jarvis.TextMuted)
            if (q.isNotEmpty()) TextButton(onClick = { kitchen.addShopping(q, null, null) }) { Text(stringResource(R.string.ui_stock_add_to_list, q)) }
        }
    }
}

@Composable
private fun StockCard(row: StockRow, expiring: Boolean, me: String, kitchen: KitchenController, query: String, locations: List<String>) {
    var editing by rememberSaveable(row.id) { mutableStateOf(false) }
    val step = KitchenFormat.step(row.unit)
    GlassCard(Modifier.fillMaxWidth(), padding = 8.dp, tone = if (expiring) Jarvis.Warn else Color.Unspecified, onClick = { editing = true }) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                NameWithBy(row.name, KitchenFormat.byOther(row.addedByInstance, me), query)
                val bb = row.bestBefore?.let { " · " + stringResource(R.string.ui_stock_bb, it) }.orEmpty()
                Text(
                    if (row.always) stringResource(R.string.ui_stock_always) else "${KitchenFormat.qty(row.qty, row.unit)} · ${stockLocLabel(row.location)}$bb",
                    style = MaterialTheme.typography.bodySmall,
                    color = if (expiring) Jarvis.Warn else Jarvis.TextMuted,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            if (!row.always) IconButton(onClick = { kitchen.bump(row, -step) }) { Text("−", color = Jarvis.Accent, style = MaterialTheme.typography.titleLarge) }
            if (!row.always) IconButton(onClick = { kitchen.bump(row, step) }) { Icon(LineIcons.Add, stringResource(R.string.kt_more), tint = Jarvis.Accent) }
        }
    }
    if (editing) EditQtyDialog(row, kitchen, locations) { editing = false }
}

@Composable
private fun EditQtyDialog(row: StockRow, kitchen: KitchenController, locations: List<String>, close: () -> Unit) {
    var text by rememberSaveable { mutableStateOf(if (row.always) "" else KitchenFormat.num(row.qty)) }
    val qty = text.trim().replace(',', '.').toDoubleOrNull()
    var prices by remember(row.name) { mutableStateOf<PriceSeries?>(null) }
    LaunchedEffect(row.name) { prices = kitchen.prices(row.name) }
    AlertDialog(
        onDismissRequest = close,
        title = { Text(row.name) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (row.always) Text(stringResource(R.string.ui_stock_always_hint), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                TextField(text, { text = it }, label = { Text(stringResource(R.string.ui_amount_at, row.unit, stockLocLabel(row.location))) }, singleLine = true)
                if (!row.always) Pill(stringResource(R.string.ui_stock_always)) { kitchen.setAlways(row, true); close() }
                prices?.let { PriceSparkline(it) }
                if (!row.always) Text(stringResource(R.string.ui_stock_move_to), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                if (!row.always) Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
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
