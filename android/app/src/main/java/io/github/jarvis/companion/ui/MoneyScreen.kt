package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.data.MoneyFormat
import io.github.jarvis.companion.data.MoneyRow
import io.github.jarvis.companion.data.MoneySummary
import kotlinx.coroutines.delay
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate

/** Money tab (`features.expenses`): balance header, Entries / Analysis. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MoneyScreen(money: MoneyController, modifier: Modifier = Modifier) {
    val ui by money.state.collectAsStateWithLifecycle()
    var sub by rememberSaveable { mutableIntStateOf(0) }
    var adding by rememberSaveable { mutableStateOf(false) }
    var settling by rememberSaveable { mutableStateOf(false) }
    val listState = rememberLazyListState()
    LaunchedEffect(Unit) { if (!ui.loaded) money.refresh() }
    val nearEnd by remember { androidx.compose.runtime.derivedStateOf { val l = listState.layoutInfo; (l.visibleItemsInfo.lastOrNull()?.index ?: 0) >= l.totalItemsCount - 4 } }
    LaunchedEffect(nearEnd, ui.rows.size, sub) { if (sub == 0 && nearEnd) money.loadMore() }
    val currency = ui.summary?.currency ?: "EUR"

    PullToRefreshBox(isRefreshing = ui.loading, onRefresh = money::refresh, modifier = modifier.fillMaxSize()) {
        LazyColumn(Modifier.fillMaxSize(), listState, contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item { ScreenTitle("Money", "Shared expenses", Modifier.padding(horizontal = 0.dp)) }
            (ui.error ?: ui.notice)?.let { m ->
                item {
                    GlassCard(Modifier.fillMaxWidth(), padding = 10.dp, border = Jarvis.Border, onClick = money::dismissNotice) {
                        Text(m, color = if (ui.error != null) Jarvis.Error else Jarvis.Text, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
            item { HeaderCard(ui.summary, ui.loaded, { settling = true }, { adding = true }) }
            item {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Pill("Entries", strong = sub == 0) { sub = 0 }
                    Pill("Analysis", strong = sub == 1) { sub = 1 }
                }
            }
            item { PeriodChips(ui, money) }
            if (sub == 0) entriesSection(ui, money, currency) else analysisSection(ui, money, currency)
        }
    }
    if (adding) AddSheet(ui, money) { adding = false }
    if (settling) SettleSheet(ui, money) { settling = false }
    ui.detail?.let { DetailSheet(it, ui.detailSplit, ui.summary, currency) { money.showDetail(null) } }
}

@Composable
private fun HeaderCard(s: MoneySummary?, loaded: Boolean, settle: () -> Unit, add: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth(), border = Jarvis.Border) {
        MonoLabel("Balance")
        if (s == null) {
            if (loaded) Text("No data", color = Jarvis.TextMuted) else CircularProgressIndicator(Modifier.padding(8.dp), color = Jarvis.Accent)
        } else {
            Text(
                MoneyFormat.balance(s.youCents, s.partner?.name ?: "Partner", s.currency),
                style = Tnum.merge(MaterialTheme.typography.headlineSmall), color = Jarvis.Text, modifier = Modifier.padding(vertical = 6.dp),
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Pill("Settle up", enabled = s.youCents != 0L && s.partner != null, onClick = settle)
                Pill("+ Add", strong = true, onClick = add)
            }
        }
    }
}

@Composable
private fun PeriodChips(ui: MoneyUi, money: MoneyController) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        MoneyPeriod.entries.forEach { p -> Pill(p.label, strong = ui.month == null && ui.period == p) { money.setPeriod(p) } }
    }
    ui.month?.let { m ->
        Pill("${MoneyFormat.monthShort(m)} ${m.take(4)}  ✕", Modifier.padding(top = 6.dp), strong = true) { money.setMonth(null) }
    }
}

private fun androidx.compose.foundation.lazy.LazyListScope.entriesSection(ui: MoneyUi, money: MoneyController, currency: String) {
    item { FilterRow(ui, money) }
    item {
        MonoLabel("${ui.count} entries · ${MoneyFormat.cents(ui.total, currency)}")
    }
    if (!ui.loaded && ui.loading) item { Box(Modifier.fillMaxWidth().padding(24.dp), Alignment.Center) { CircularProgressIndicator(color = Jarvis.Accent) } }
    else if (ui.rows.isEmpty()) item { Text(if (ui.error != null) "Could not load entries." else "No entries for these filters.", Modifier.padding(16.dp), color = Jarvis.TextMuted) }
    items(ui.rows, key = { it.id }) { r -> EntryRow(r) { money.showDetail(r) } }
    if (ui.loadingMore) item { Box(Modifier.fillMaxWidth().padding(12.dp), Alignment.Center) { CircularProgressIndicator(color = Jarvis.Accent) } }
}

@Composable
private fun FilterRow(ui: MoneyUi, money: MoneyController) {
    var text by rememberSaveable { mutableStateOf(ui.query) }
    var menu by remember { mutableStateOf(false) }
    LaunchedEffect(text) { if (text != ui.query) { delay(350); money.setQuery(text) } }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            MoneySort.entries.forEach { s -> Pill(s.label, strong = ui.sort == s) { money.setSort(s) } }
            Box {
                Pill(ui.category?.let { MoneyFormat.category(it) } ?: "All categories ▾", strong = ui.category != null) { menu = true }
                DropdownMenu(menu, { menu = false }, containerColor = Jarvis.Panel) {
                    DropdownMenuItem({ Text("All categories", color = Jarvis.Text) }, { menu = false; money.setCategory(null) })
                    ui.categories.forEach { c ->
                        DropdownMenuItem({ Text(MoneyFormat.category(c.key), color = Jarvis.Text) }, { menu = false; money.setCategory(c.key) })
                    }
                }
            }
        }
        OutlinedTextField(text, { text = it }, Modifier.fillMaxWidth(), placeholder = { Text("Search description") }, singleLine = true)
    }
}

@Composable
private fun EntryRow(r: MoneyRow, onClick: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth(), padding = 10.dp, onClick = onClick) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(r.description.ifBlank { "(no description)" }, color = Jarvis.Text, maxLines = 1, fontWeight = FontWeight.Medium)
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    CategoryDot(r.category)
                    Text(
                        "${MoneyFormat.category(r.category)} · ${r.payerName} · ${MoneyFormat.date(r.date)}",
                        color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall, maxLines = 1,
                    )
                }
            }
            Text(
                MoneyFormat.cents(r.cents, r.currency), style = Tnum.merge(MaterialTheme.typography.titleSmall),
                color = if (r.cents < 0) Jarvis.Ok else Jarvis.Text, modifier = Modifier.padding(start = 8.dp),
            )
        }
    }
}

private fun androidx.compose.foundation.lazy.LazyListScope.analysisSection(ui: MoneyUi, money: MoneyController, currency: String) {
    if (!ui.loaded && ui.loading) { item { Box(Modifier.fillMaxWidth().padding(24.dp), Alignment.Center) { CircularProgressIndicator(color = Jarvis.Accent) } }; return }
    item { GlassCard(Modifier.fillMaxWidth()) { MonoLabel("By category"); Box(Modifier.padding(top = 8.dp)) { CategoryDonut(ui.categories, currency) } } }
    item {
        GlassCard(Modifier.fillMaxWidth()) {
            MonoLabel("Last 12 months")
            Box(Modifier.padding(top = 8.dp)) { MonthBars(ui.months, ui.month) { money.setMonth(it) } }
        }
    }
    item {
        GlassCard(Modifier.fillMaxWidth()) {
            MonoLabel("Top 10 expenses")
            if (ui.top.isEmpty()) Text("Nothing yet.", color = Jarvis.TextMuted)
            ui.top.forEachIndexed { i, r ->
                Row(Modifier.fillMaxWidth().padding(top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("${i + 1}", Modifier.width(28.dp), color = Jarvis.TextMuted, style = Tnum.merge(MaterialTheme.typography.bodySmall))
                    Column(Modifier.weight(1f)) {
                        Text(r.description, color = Jarvis.Text, maxLines = 1, style = MaterialTheme.typography.bodyMedium)
                        Text(MoneyFormat.date(r.date), color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall)
                    }
                    Text(MoneyFormat.cents(r.cents, r.currency), color = Jarvis.Text, style = Tnum.merge(MaterialTheme.typography.bodyMedium))
                }
            }
        }
    }
    if (ui.persons.isNotEmpty()) item {
        GlassCard(Modifier.fillMaxWidth()) {
            MonoLabel("Paid vs consumed")
            Box(Modifier.padding(top = 8.dp)) { PersonBars(ui.persons, ui.summary?.members.orEmpty().associate { it.key to it.name }, currency) }
        }
    }
    if (ui.recurring.isNotEmpty()) item {
        GlassCard(Modifier.fillMaxWidth()) {
            MonoLabel("Recurring")
            ui.recurring.forEach { r ->
                Row(Modifier.fillMaxWidth().padding(top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(r.key, color = Jarvis.Text, maxLines = 1)
                        Text("${r.count}x" + if (r.cadence.isNotBlank()) " · ${r.cadence}" else "", color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall)
                    }
                    Text("~" + MoneyFormat.cents(r.avgCents, currency), color = Jarvis.Text, style = Tnum.merge(MaterialTheme.typography.bodyMedium))
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DetailSheet(r: MoneyRow, split: Map<String, Long>?, s: MoneySummary?, currency: String, close: () -> Unit) {
    val names = s?.members.orEmpty().associate { it.key to it.name }
    ModalBottomSheet(onDismissRequest = close, containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            MonoLabel(MoneyFormat.date(r.date))
            Text(r.description, style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            Text(MoneyFormat.cents(r.cents, r.currency), style = Tnum.merge(MaterialTheme.typography.headlineSmall), color = Jarvis.Accent)
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                CategoryDot(r.category); Text(MoneyFormat.category(r.category), color = Jarvis.TextMuted)
            }
            Text("Paid by ${r.payerName}", color = Jarvis.TextMuted)
            if (split != null) {
                MonoLabel("Split", Modifier.padding(top = 8.dp))
                split.forEach { (k, v) ->
                    Row(Modifier.fillMaxWidth()) {
                        Text(names[k] ?: k, Modifier.weight(1f), color = Jarvis.Text)
                        Text(MoneyFormat.cents(v, currency), color = Jarvis.Text, style = Tnum)
                    }
                }
            }
            Text("Editing and deleting entries is not available in the API yet.", color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 8.dp, bottom = 16.dp))
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SettleSheet(ui: MoneyUi, money: MoneyController, close: () -> Unit) {
    val s = ui.summary ?: return close()
    ModalBottomSheet(onDismissRequest = close, containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("Settle up?", style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            Text(MoneyFormat.balance(s.youCents, s.partner?.name ?: "Partner", s.currency), color = Jarvis.TextMuted)
            Text("This records a payment that brings the balance to zero.", color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 16.dp)) {
                Pill("Settle", strong = true, enabled = !ui.sending) { money.settle(); close() }
                Pill("Cancel", onClick = close)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AddSheet(ui: MoneyUi, money: MoneyController, close: () -> Unit) {
    val s = ui.summary
    val me = s?.members?.firstOrNull { it.key == s.me || it.name == s.me }
    val partner = s?.partner
    var amount by rememberSaveable { mutableStateOf("") }
    var desc by rememberSaveable { mutableStateOf("") }
    var date by rememberSaveable { mutableStateOf(LocalDate.now().toString()) }
    var payerMe by rememberSaveable { mutableStateOf(true) }
    var split by rememberSaveable { mutableIntStateOf(0) }
    val cents = amount.replace(',', '.').toBigDecimalOrNull()?.movePointRight(2)?.toLong()
    val dateOk = runCatching { LocalDate.parse(date) }.isSuccess
    ModalBottomSheet(onDismissRequest = close, containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Add expense", style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            OutlinedTextField(amount, { amount = it }, Modifier.fillMaxWidth(), label = { Text("Amount (€)") }, singleLine = true)
            OutlinedTextField(desc, { desc = it }, Modifier.fillMaxWidth(), label = { Text("Description") }, singleLine = true)
            MonoLabel("Paid by")
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Pill(me?.name ?: "Me", strong = payerMe) { payerMe = true }
                partner?.let { Pill(it.name, strong = !payerMe) { payerMe = false } }
            }
            MonoLabel("Split")
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Pill("Equal", strong = split == 0) { split = 0 }
                Pill("Only me", strong = split == 1) { split = 1 }
                partner?.let { Pill("Only ${it.name}", strong = split == 2) { split = 2 } }
            }
            OutlinedTextField(date, { date = it }, Modifier.fillMaxWidth(), label = { Text("Date (YYYY-MM-DD)") }, singleLine = true, isError = !dateOk)
            ui.error?.let { Text(it, color = Jarvis.Error, style = MaterialTheme.typography.bodySmall) }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 16.dp)) {
                Pill("Add", strong = true, enabled = !ui.sending && cents != null && cents > 0 && desc.isNotBlank() && dateOk && me != null) {
                    val payer = if (payerMe) me!!.key else partner!!.key
                    val only = when (split) { 1 -> me!!.key; 2 -> partner!!.key; else -> null }
                    val spec = only?.let { JSONObject().put("mode", "equal").put("members", JSONArray().put(it)) }
                    money.add(desc, cents!!, date, payer, spec, close)
                }
                Pill("Cancel", onClick = close)
            }
        }
    }
}
