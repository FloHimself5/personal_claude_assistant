package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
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
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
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
import androidx.compose.foundation.layout.Box
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.data.KitchenFormat
import io.github.jarvis.companion.ui.kit.LineIcons
import io.github.jarvis.companion.ui.kit.SnackbarHost
import io.github.jarvis.companion.ui.kit.TextField
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState

private val BASE_TABS = listOf(R.string.ui_tab_shopping, R.string.ui_tab_stock, R.string.ui_tab_recipes)

/** Kitchen page (More → Kitchen, `features.kitchen`): shopping list, stock, recipes and purchase scanning;
 *  [initialTab] is shown at first and again whenever [tabAsk] counts up (a link into the open page);
 *  a fourth tab "Week" (the meal plan) when [weekOn] (`features.mealplan`). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun KitchenScreen(kitchen: KitchenController, modifier: Modifier = Modifier, initialTab: Int = 0, tabAsk: Int = 0, onAddExpense: (ExpenseOffer) -> Unit = {}, weekOn: Boolean = false) {
    val ui by kitchen.state.collectAsStateWithLifecycle()
    val weekUi by kitchen.week.state.collectAsStateWithLifecycle()
    val TABS = if (weekOn) BASE_TABS + R.string.ui_tab_week else BASE_TABS
    LaunchedEffect(weekOn) { if (weekOn && !weekUi.loaded) kitchen.week.refresh() }
    var tab by rememberSaveable { mutableIntStateOf(initialTab.coerceIn(0, TABS.lastIndex)) }
    var asked by rememberSaveable { mutableIntStateOf(tabAsk) }
    LaunchedEffect(tabAsk) { if (tabAsk != asked) { asked = tabAsk; tab = initialTab.coerceIn(0, TABS.lastIndex) } }
    val pager = rememberPagerState(initialPage = tab) { TABS.size }
    LaunchedEffect(tab) { if (pager.currentPage != tab) pager.animateScrollToPage(tab) }
    LaunchedEffect(pager.settledPage) { if (pager.targetPage == pager.settledPage) tab = pager.settledPage }
    val scan = rememberBarcodeScanner(onCode = kitchen::lookup)
    LaunchedEffect(ui.scanRequest) { if (ui.scanRequest) { kitchen.scanStarted(); scan() } }
    LaunchedEffect(Unit) { if (!ui.loaded || ui.offline) kitchen.refresh() }
    val fridgeUi by kitchen.fridge.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { if (fridgeUi.available == null) kitchen.fridge.probe() }

    val snackbar = remember { SnackbarHostState() }
    UndoBar(kitchen.undo, snackbar) { res, _ -> res.getString(R.string.lists_item_removed) }
    Box(modifier.fillMaxSize()) {
    Column(Modifier.fillMaxSize()) {
        // the counts have their own line: next to three buttons they were cut off on a phone
        FlowRow(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            MonoLabel(stringResource(R.string.ui_kitchen_counts, ui.shopping.size, ui.stock.size))
            if (ui.expiringIds.isNotEmpty()) MonoLabel(stringResource(R.string.ui_kitchen_expiring, ui.expiringIds.size), color = Jarvis.Warn)
        }
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Pill(stringResource(R.string.tool_scan_name), strong = true, icon = LineIcons.Barcode) { scan() }
            if (fridgeUi.available == true && (ui.locations.isEmpty() || "fridge" in ui.locations)) Pill(stringResource(R.string.fridge_btn)) { kitchen.fridge.open() }
            Pill(stringResource(R.string.ui_stocktake_btn)) { kitchen.stockTake.open(ui.locations) }
        }
        OfflineNote(ui.offline, ui.asOf)
        ui.notice?.let { Notice(it, kitchen::dismissNotice) }
        ui.expenseOffer?.let { o -> ExpenseOfferCard(o, { onAddExpense(o); kitchen.dismissOffer() }, kitchen::dismissOffer) }
        if (ui.purchases.isNotEmpty()) PurchasesCard(ui, kitchen, scan)
        SegmentedControl(TABS.map { stringResource(it) }, pager.targetPage, Modifier.padding(horizontal = 16.dp, vertical = 4.dp)) { tab = it }
        PullToRefreshBox(isRefreshing = ui.loading || weekUi.loading, onRefresh = { kitchen.refresh(); if (weekOn) kitchen.week.refresh() }, modifier = Modifier.weight(1f).fillMaxWidth()) {
            // Swipe between Shopping / Stock / Recipes; each page keeps its own list scroll and inputs.
            HorizontalPager(state = pager, modifier = Modifier.fillMaxSize(), beyondViewportPageCount = TABS.size - 1, key = { it }) { page ->
                val stockFilter = rememberSaveable(saver = StockFilterState.Saver) { StockFilterState() }
                val recipeFilter = rememberSaveable(saver = RecipeFilterState.Saver) { RecipeFilterState() }
                LazyColumn(
                    Modifier.fillMaxSize(),
                    contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    ui.error?.let { e ->
                        item { Text(e, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
                    }
                    when (page) {
                        0 -> shoppingTab(ui, kitchen)
                        1 -> stockTab(ui, kitchen, stockFilter)
                        2 -> recipesTab(ui, kitchen, recipeFilter)
                        else -> weekTab(weekUi, kitchen.week)
                    }
                }
            }
        }
    }
    SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter).padding(bottom = io.github.jarvis.companion.ui.front.LocalOrbSpace.current))
    }
    ui.candidate?.let { ScanConfirmSheet(it, kitchen, scanNext = scan) }
    ui.detail?.let { RecipeDetailDialog(it, kitchen) }
    if (weekOn) {
        MealDaySheet(weekUi, kitchen.week, openRecipe = kitchen::openRecipe)
        MealAcceptSheet(weekUi, kitchen.week)
    }
    StockTakeSheet(kitchen.stockTake)
    FridgeSheet(kitchen.fridge)
    RecipeAddSheet(kitchen.recipeAdd)
}

@Composable
private fun Notice(text: String, dismiss: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), padding = 10.dp) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(text, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = Jarvis.Text)
            IconButton(onClick = dismiss) { Icon(LineIcons.Close, stringResource(R.string.ui_dismiss), tint = Jarvis.TextMuted) }
        }
    }
}

@Composable
private fun PurchasesCard(ui: KitchenUi, kitchen: KitchenController, scan: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), padding = 12.dp) {
        MonoLabel(stringResource(R.string.ui_kitchen_scanned, ui.purchases.size))
        ui.purchases.forEachIndexed { i, p ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(p.name, Modifier.weight(1f), color = Jarvis.Text, maxLines = 1)
                Text(KitchenFormat.qty(p.qty, p.unit), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                IconButton(onClick = { kitchen.removePurchase(i) }) { Icon(LineIcons.Close, stringResource(R.string.ui_remove), tint = Jarvis.TextMuted) }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 6.dp)) {
            Pill(stringResource(R.string.ui_kitchen_add_stock, ui.purchases.size), strong = true, enabled = !ui.sending) { kitchen.submitPurchases() }
            Pill(stringResource(R.string.ui_scan_next), enabled = !ui.sending) { scan() }
            Pill(stringResource(R.string.ui_discard), enabled = !ui.sending) { kitchen.discardPurchases() }
        }
    }
}

/** Name / qty / unit inputs plus an action, shared by the "add" rows of the shopping and stock tabs. */
@Composable
fun AddItemRow(label: String = stringResource(R.string.kt_add), onAdd: (name: String, qty: Double?, unit: String?) -> Unit) {
    var name by rememberSaveable { mutableStateOf("") }
    var qty by rememberSaveable { mutableStateOf("") }
    var unit by rememberSaveable { mutableStateOf("") }
    GlassCard(Modifier.fillMaxWidth(), padding = 10.dp) {
        TextField(name, { name = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_item)) }, singleLine = true)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            TextField(qty, { qty = it }, Modifier.weight(1f), label = { Text(stringResource(R.string.ui_qty)) }, singleLine = true)
            TextField(unit, { unit = it }, Modifier.weight(1f), label = { Text(stringResource(R.string.ui_unit)) }, singleLine = true)
            Pill(label, strong = true, enabled = name.isNotBlank()) {
                onAdd(name, KitchenFormat.parseQty(qty), unit.ifBlank { null })
                name = ""; qty = ""; unit = ""
            }
        }
    }
}

fun LazyListScope.emptyHint(@androidx.annotation.StringRes text: Int) = item {
    Text(stringResource(text), Modifier.padding(16.dp), color = Jarvis.TextMuted)
}

/** "Add 23,40 € groceries?" after a finished shopping trip. */
@Composable
private fun ExpenseOfferCard(o: ExpenseOffer, add: () -> Unit, dismiss: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), padding = 12.dp) {
        Text(stringResource(R.string.ui_kitchen_offer, io.github.jarvis.companion.data.MoneyFormat.cents(o.cents, o.currency), io.github.jarvis.companion.data.MoneyFormat.category(o.category)), color = Jarvis.Text)
        Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Pill(stringResource(R.string.ui_kitchen_offer_add), strong = true) { add() }
            Pill(stringResource(R.string.ui_kitchen_offer_no)) { dismiss() }
        }
    }
}
