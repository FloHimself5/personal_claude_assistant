package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.PrimaryTabRow
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.data.KitchenFormat

private val TABS = listOf("Shopping", "Stock", "Recipes")

/** Kitchen page (More → Kitchen, `features.kitchen`): shopping list, stock, recipes and purchase scanning. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun KitchenScreen(kitchen: KitchenController, modifier: Modifier = Modifier, initialTab: Int = 0) {
    val ui by kitchen.state.collectAsStateWithLifecycle()
    var tab by rememberSaveable { mutableIntStateOf(initialTab.coerceIn(0, TABS.lastIndex)) }
    val pager = rememberPagerState(initialPage = tab) { TABS.size }
    LaunchedEffect(tab) { if (pager.currentPage != tab) pager.animateScrollToPage(tab) }
    LaunchedEffect(pager.settledPage) { if (pager.targetPage == pager.settledPage) tab = pager.settledPage }
    val scan = rememberBarcodeScanner(onCode = kitchen::lookup)
    LaunchedEffect(Unit) { if (!ui.loaded) kitchen.refresh() }

    Column(modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                MonoLabel("${ui.shopping.size} to buy · ${ui.stock.size} in stock")
                if (ui.expiringIds.isNotEmpty()) MonoLabel("${ui.expiringIds.size} expiring soon", color = Jarvis.Warn)
            }
            Pill("Scan purchases", strong = true) { scan() }
        }
        ui.notice?.let { Notice(it, kitchen::dismissNotice) }
        if (ui.purchases.isNotEmpty()) PurchasesCard(ui, kitchen, scan)
        PrimaryTabRow(selectedTabIndex = pager.targetPage, containerColor = Color.Transparent, contentColor = Jarvis.Accent) {
            TABS.forEachIndexed { i, t ->
                val sel = pager.targetPage == i
                Tab(selected = sel, onClick = { tab = i }, text = { Text(t, color = if (sel) Jarvis.Accent else Jarvis.TextMuted) })
            }
        }
        PullToRefreshBox(isRefreshing = ui.loading, onRefresh = kitchen::refresh, modifier = Modifier.weight(1f).fillMaxWidth()) {
            // Swipe between Shopping / Stock / Recipes; each page keeps its own list scroll and inputs.
            HorizontalPager(state = pager, modifier = Modifier.fillMaxSize(), beyondViewportPageCount = TABS.size - 1, key = { it }) { page ->
                LazyColumn(
                    Modifier.fillMaxSize(),
                    contentPadding = PaddingValues(12.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    ui.error?.let { e ->
                        item { Text(e, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
                    }
                    when (page) {
                        0 -> shoppingTab(ui, kitchen)
                        1 -> stockTab(ui, kitchen)
                        else -> recipesTab(ui, kitchen)
                    }
                }
            }
        }
    }
    ui.candidate?.let { ScanConfirmSheet(it, kitchen, scanNext = scan) }
    ui.detail?.let { RecipeDetailDialog(it, kitchen) }
}

@Composable
private fun Notice(text: String, dismiss: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), padding = 10.dp, border = Jarvis.Border) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(text, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = Jarvis.Text)
            IconButton(onClick = dismiss) { Icon(Icons.Default.Close, "Dismiss", tint = Jarvis.TextMuted) }
        }
    }
}

@Composable
private fun PurchasesCard(ui: KitchenUi, kitchen: KitchenController, scan: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), padding = 12.dp, border = Jarvis.Border) {
        MonoLabel("Scanned · ${ui.purchases.size}")
        ui.purchases.forEachIndexed { i, p ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(p.name, Modifier.weight(1f), color = Jarvis.Text, maxLines = 1)
                Text(KitchenFormat.qty(p.qty, p.unit), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                IconButton(onClick = { kitchen.removePurchase(i) }) { Icon(Icons.Default.Close, "Remove", tint = Jarvis.TextMuted) }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 6.dp)) {
            Pill("Add ${ui.purchases.size} to stock", strong = true, enabled = !ui.sending) { kitchen.submitPurchases() }
            Pill("Scan next", enabled = !ui.sending) { scan() }
            Pill("Discard", enabled = !ui.sending) { kitchen.discardPurchases() }
        }
    }
}

/** Name / qty / unit inputs plus an action, shared by the "add" rows of the shopping and stock tabs. */
@Composable
fun AddItemRow(label: String, onAdd: (name: String, qty: Double?, unit: String?) -> Unit) {
    var name by rememberSaveable { mutableStateOf("") }
    var qty by rememberSaveable { mutableStateOf("") }
    var unit by rememberSaveable { mutableStateOf("") }
    GlassCard(Modifier.fillMaxWidth(), padding = 10.dp) {
        OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth(), label = { Text("Item") }, singleLine = true)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(qty, { qty = it }, Modifier.weight(1f), label = { Text("Qty") }, singleLine = true)
            OutlinedTextField(unit, { unit = it }, Modifier.weight(1f), label = { Text("Unit") }, singleLine = true)
            Pill(label, strong = true, enabled = name.isNotBlank()) {
                onAdd(name, KitchenFormat.parseQty(qty), unit.ifBlank { null })
                name = ""; qty = ""; unit = ""
            }
        }
    }
}

fun LazyListScope.emptyHint(text: String) = item {
    Text(text, Modifier.padding(16.dp), color = Jarvis.TextMuted)
}
