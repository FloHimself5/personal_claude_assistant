package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.MoneyDates
import androidx.compose.ui.res.stringResource
import io.github.jarvis.companion.R
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.data.MONEY_CATEGORIES
import io.github.jarvis.companion.data.MoneyFormat
import io.github.jarvis.companion.data.MoneyLook
import io.github.jarvis.companion.data.MoneyOverlay
import io.github.jarvis.companion.data.MoneyReceipt
import io.github.jarvis.companion.data.MoneyReceipts
import io.github.jarvis.companion.data.MoneyRow
import io.github.jarvis.companion.data.MoneySummary
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import io.github.jarvis.companion.data.ReceiptUpload
import org.json.JSONArray
import org.json.JSONObject
import java.math.BigDecimal
import java.time.LocalDate

private val OnAccent get() = Jarvis.OnAccent

/** Money tab (`features.expenses`): balance, then Entries / Analysis with one compact filter row. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MoneyScreen(money: MoneyController, modifier: Modifier = Modifier, contracts: ContractsController? = null, onScanReceipt: (String) -> Unit = {}, onOpenReceipt: (String, MoneyReceipt) -> Unit = { _, _ -> }, onOpenContractDoc: (Int, io.github.jarvis.companion.data.ContractDoc) -> Unit = { _, _ -> }) {
    val ui by money.state.collectAsStateWithLifecycle()
    val cUi by (contracts?.state ?: remember { kotlinx.coroutines.flow.MutableStateFlow(ContractsUi()) }).collectAsStateWithLifecycle()
    var addingContract by rememberSaveable { mutableStateOf(false) }
    var editingContract by rememberSaveable { mutableStateOf(false) }
    var sub by rememberSaveable { mutableIntStateOf(0) }
    // `jarvis://open/money/contracts` (Papers > Contracts) lands on the Contracts section
    val focus = LocalSettingsFocus.current
    val ask = focus.request
    LaunchedEffect(ask, contracts != null) {
        if (ask != null && contracts != null && SettingsFocus.matches(ask.key, "money/contracts")) { sub = 2; focus.consume(ask) }
    }
    var adding by rememberSaveable { mutableStateOf(false) }
    var editing by rememberSaveable { mutableStateOf(false) }
    var settling by rememberSaveable { mutableStateOf(false) }
    var filtering by rememberSaveable { mutableStateOf(false) }
    val listState = rememberLazyListState()
    ScrollToTopOnRetap(listState)
    val receiptPicker = androidx.activity.compose.rememberLauncherForActivityResult(androidx.activity.result.contract.ActivityResultContracts.PickVisualMedia()) { uri -> uri?.let { onScanReceipt(it.toString()) } }
    val snackbar = remember { SnackbarHostState() }
    LaunchedEffect(Unit) { if (!ui.loaded) money.refresh() }
    LaunchedEffect(sub, contracts != null) { if (sub == 2 && contracts != null) contracts.refresh() }
    val nearEnd by remember { derivedStateOf { val l = listState.layoutInfo; (l.visibleItemsInfo.lastOrNull()?.index ?: 0) >= l.totalItemsCount - 4 } }
    LaunchedEffect(nearEnd, ui.rows.size, sub) { if (sub == 0 && nearEnd) money.loadMore() }
    val undoLabel = stringResource(R.string.mny_undo)
    LaunchedEffect(ui.snack?.nonce) {
        val s = ui.snack ?: return@LaunchedEffect
        val r = snackbar.showSnackbar(s.message, if (s.undoEntryId != null) undoLabel else null, duration = SnackbarDuration.Long)
        if (r == SnackbarResult.ActionPerformed) s.undoEntryId?.let(money::undoDelete)
        money.snackShown()
    }
    val currency = ui.summary?.currency ?: "EUR"
    val names = ui.summary?.members.orEmpty().associate { it.key to it.name }
    val (rows, delta) = remember(ui.rows, ui.pending, names) { MoneyOverlay.apply(ui.rows, ui.pending, names, currency) }

    Box(modifier.fillMaxSize()) {
        PullToRefreshBox(isRefreshing = ui.loading, onRefresh = money::refresh, modifier = Modifier.fillMaxSize()) {
            LazyColumn(Modifier.fillMaxSize(), listState, contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 4.dp, bottom = 32.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                item { TopBar(ui, money) }
                ui.error?.let { m ->
                    item {
                        GlassCard(Modifier.fillMaxWidth(), padding = 12.dp, border = Jarvis.Border, onClick = money::dismissNotice) {
                            Text(m, color = Jarvis.Error, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
                item { HeaderCard(ui.summary, ui.loaded, ui.pending.size, { settling = true }, { adding = true }) { receiptPicker.launch(androidx.activity.result.PickVisualMediaRequest(androidx.activity.result.contract.ActivityResultContracts.PickVisualMedia.ImageOnly)) } }
                item { Segmented(listOfNotNull(stringResource(R.string.ui_money_tab_entries), stringResource(R.string.ui_money_tab_analysis), if (contracts != null) stringResource(R.string.ctr_tab) else null), sub) { sub = it } }
                if (sub < 2) item { ControlRow(ui, money, showFilter = sub == 0) { filtering = true } }
                when {
                    sub == 0 -> entriesSection(ui, rows, ui.total + delta, money, currency)
                    sub == 1 -> analysisSection(ui, money, currency)
                    contracts != null -> contractsSection(cUi, contracts) { addingContract = true }
                }
            }
        }
        SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter).padding(bottom = 8.dp)) { d ->
            androidx.compose.material3.Snackbar(d, containerColor = Jarvis.Panel, contentColor = Jarvis.Text, actionColor = Jarvis.Accent, shape = Jarvis.Card)
        }
    }
    if (adding) EntrySheet(ui, money, null, null) { adding = false }
    if (editing) ui.detail?.let { d -> EntrySheet(ui, money, d, ui.detailSplit) { editing = false } } ?: run { editing = false }
    if (settling) SettleSheet(ui, money) { settling = false }
    if (contracts != null) {
        if (addingContract) ContractFormSheet(null, contracts) { addingContract = false }
        val cd = cUi.detail
        if (editingContract) { if (cd != null) ContractFormSheet(cd, contracts) { editingContract = false } else editingContract = false }
        else if (cd != null) ContractDetailSheet(cd, contracts, onOpenDoc = { onOpenContractDoc(cd.id, it) }) { editingContract = true }
    }
    if (filtering) FilterSheet(ui, money) { filtering = false }
    ui.detail?.let { d -> if (!editing) DetailSheet(d, ui.detailSplit, ui.detailReceipts, ui.receiptBusy, onOpenReceipt, { name, bytes, mime -> money.addReceipt(d.id, name, bytes, mime) }, ui.summary, currency, onEdit = { editing = true }, onDelete = { money.delete(d) }) { money.showDetail(null) } }
}

// ---- header -------------------------------------------------------------------------------------

@Composable
private fun TopBar(ui: MoneyUi, money: MoneyController) {
    var searching by rememberSaveable { mutableStateOf(ui.query.isNotBlank()) }
    var text by rememberSaveable { mutableStateOf(ui.query) }
    val focus = remember { FocusRequester() }
    LaunchedEffect(text) { if (text != ui.query) { delay(350); money.setQuery(text) } }
    LaunchedEffect(searching) { if (searching) runCatching { focus.requestFocus() } }
    if (searching) {
        OutlinedTextField(
            text, { text = it }, Modifier.fillMaxWidth().focusRequester(focus), placeholder = { Text(stringResource(R.string.ui_search_description)) }, singleLine = true,
            trailingIcon = { IconButton({ text = ""; money.setQuery(""); searching = false }) { Icon(Icons.Default.Close, stringResource(R.string.ui_close_search), tint = Jarvis.TextMuted) } },
        )
    } else {
        Row(Modifier.fillMaxWidth().heightIn(min = 56.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(R.string.sec_money_title), Modifier.weight(1f), style = MaterialTheme.typography.headlineSmall, color = Jarvis.Text)
            IconButton({ searching = true }, Modifier.size(48.dp)) { Icon(Icons.Default.Search, stringResource(R.string.ui_search_cd), tint = if (ui.query.isNotBlank()) Jarvis.Accent else Jarvis.TextMuted) }
        }
    }
}

@Composable
private fun HeaderCard(s: MoneySummary?, loaded: Boolean, pending: Int, settle: () -> Unit, add: () -> Unit, scan: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth(), padding = 18.dp) {
        if (s == null) {
            if (loaded) Text(stringResource(R.string.ui_no_data), color = Jarvis.TextMuted) else CircularProgressIndicator(Modifier.padding(8.dp), color = Jarvis.Accent)
        } else {
            Text(MoneyFormat.balance(s.youCents, s.partner?.name ?: stringResource(R.string.mny_partner), s.currency), style = Tnum.merge(MaterialTheme.typography.headlineMedium), color = Jarvis.Text)
            val line = if (s.sinceSettle == 1) stringResource(R.string.mny_since_one) else stringResource(R.string.mny_since_many, s.sinceSettle)
            Text(line, Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            if (pending > 0) {
                Row(Modifier.padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    CloudIcon(Jarvis.TextMuted)
                    Text(if (pending == 1) stringResource(R.string.mny_pending_one) else stringResource(R.string.mny_pending_many, pending), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                }
            }
            Row(Modifier.fillMaxWidth().padding(top = 16.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                ActionButton(stringResource(R.string.ui_settle_up), Modifier.weight(1f), filled = false, enabled = s.youCents != 0L && s.partner != null, onClick = settle)
                ActionButton(stringResource(R.string.ui_add_expense), Modifier.weight(1f), filled = true, onClick = add)
            }
            ActionButton(stringResource(R.string.ui_scan_receipt), Modifier.fillMaxWidth().padding(top = 10.dp), filled = false, onClick = scan)
        }
    }
}

@Composable
internal fun ActionButton(text: String, modifier: Modifier = Modifier, filled: Boolean, enabled: Boolean = true, danger: Boolean = false, onClick: () -> Unit) {
    val tint = if (danger) Jarvis.Error else Jarvis.Accent
    Box(
        modifier.heightIn(min = 48.dp).clip(Jarvis.Pill)
            .background(if (filled) tint.copy(alpha = if (enabled) 1f else 0.25f) else Color.Transparent, Jarvis.Pill)
            .border(1.dp, if (filled) tint else if (enabled) tint.copy(alpha = 0.6f) else Jarvis.BorderSoft, Jarvis.Pill)
            .clickable(enabled = enabled, onClick = onClick).padding(horizontal = 16.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(text, style = MaterialTheme.typography.labelLarge.copy(fontWeight = FontWeight.SemiBold), color = if (filled) OnAccent else if (enabled) tint else Jarvis.TextMuted, maxLines = 1)
    }
}

/** Two or more equal segments in one soft capsule. */
@Composable
internal fun Segmented(labels: List<String>, selected: Int, onPick: (Int) -> Unit) {
    Row(Modifier.fillMaxWidth().clip(Jarvis.Pill).background(Jarvis.Surface, Jarvis.Pill).border(1.dp, Jarvis.BorderSoft, Jarvis.Pill).padding(3.dp)) {
        labels.forEachIndexed { i, l ->
            Box(
                Modifier.weight(1f).heightIn(min = 42.dp).clip(Jarvis.Pill)
                    .background(if (i == selected) Jarvis.Accent.copy(alpha = 0.22f) else Color.Transparent, Jarvis.Pill)
                    .clickable { onPick(i) },
                contentAlignment = Alignment.Center,
            ) {
                Text(l, color = if (i == selected) Jarvis.Text else Jarvis.TextMuted, style = MaterialTheme.typography.labelLarge.copy(fontWeight = if (i == selected) FontWeight.SemiBold else FontWeight.Medium))
            }
        }
    }
}

/** Period dropdown on the left; Sort & filter on the right (entries only). */
@Composable
private fun ControlRow(ui: MoneyUi, money: MoneyController, showFilter: Boolean, openFilter: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    val active = ui.category != null || ui.payer != null || ui.sort != MoneySort.DATE
    val label = ui.month?.let { "${MoneyFormat.monthShort(it)} ${it.take(4)}" } ?: stringResource(ui.period.labelRes())
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Box {
            Row(Modifier.heightIn(min = 48.dp).clip(Jarvis.Pill).clickable { menu = true }.padding(start = 6.dp, end = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(label, color = Jarvis.Text, style = MaterialTheme.typography.titleMedium)
                Icon(Icons.Default.ArrowDropDown, null, tint = Jarvis.TextMuted)
            }
            DropdownMenu(menu, { menu = false }, containerColor = Jarvis.Panel) {
                MoneyPeriod.entries.forEach { p ->
                    DropdownMenuItem({ Text(stringResource(p.labelRes()), color = if (ui.month == null && ui.period == p) Jarvis.Accent else Jarvis.Text) }, { menu = false; money.setPeriod(p) }, Modifier.heightIn(min = 48.dp))
                }
            }
        }
        Box(Modifier.weight(1f))
        if (showFilter) {
            Box(Modifier.size(48.dp).clip(CircleShape).clickable(onClick = openFilter), Alignment.Center) {
                TuneIcon(if (active) Jarvis.Accent else Jarvis.TextMuted)
                if (active) Box(Modifier.align(Alignment.TopEnd).padding(10.dp).size(8.dp).clip(CircleShape).background(Jarvis.Accent))
            }
        }
    }
    val bits = listOfNotNull(
        ui.category?.let { MoneyFormat.category(it) },
        ui.payer?.let { k -> stringResource(R.string.ui_paid_by_name, ui.summary?.members?.firstOrNull { it.key == k }?.name ?: k) },
        if (ui.sort != MoneySort.DATE) stringResource(R.string.ui_sorted_by, stringResource(ui.sort.labelRes()).lowercase()) else null,
    )
    if (showFilter && bits.isNotEmpty()) {
        Row(Modifier.fillMaxWidth().clickable { money.resetFilters() }.heightIn(min = 36.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(bits.joinToString(" · "), Modifier.weight(1f), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(stringResource(R.string.ui_clear), color = Jarvis.Accent, style = MaterialTheme.typography.bodySmall)
        }
    }
}

// ---- entries --------------------------------------------------------------------------------------

private sealed interface Line {
    data class Header(val text: String) : Line
    data class Item(val row: MoneyRow) : Line
}

private fun lines(rows: List<MoneyRow>, sort: MoneySort): List<Line> {
    val out = mutableListOf<Line>()
    var last: String? = null
    val ordered = if (sort == MoneySort.DATE) rows.sortedByDescending { it.date } else rows
    for (r in ordered) {
        val key = when (sort) { MoneySort.DATE -> r.date; MoneySort.CATEGORY -> r.category; MoneySort.AMOUNT -> null }
        if (key != null && key != last) {
            out += Line.Header(if (sort == MoneySort.DATE) MoneyLook.dayHeader(key) else MoneyFormat.category(key))
            last = key
        }
        out += Line.Item(r)
    }
    return out
}

private fun LazyListScope.entriesSection(ui: MoneyUi, rows: List<MoneyRow>, total: Long, money: MoneyController, currency: String) {
    item {
        Column(Modifier.padding(top = 4.dp)) {
            Text(stringResource(if (ui.count == 1) R.string.ui_money_entry else R.string.ui_money_entries, rows.size.coerceAtLeast(ui.count)), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            Text(MoneyFormat.cents(total, currency), color = Jarvis.Text, style = Tnum.merge(MaterialTheme.typography.headlineSmall))
        }
    }
    if (!ui.loaded && ui.loading) item { Box(Modifier.fillMaxWidth().padding(24.dp), Alignment.Center) { CircularProgressIndicator(color = Jarvis.Accent) } }
    else if (rows.isEmpty()) item { Text(stringResource(if (ui.error != null) R.string.mny_load_failed else R.string.mny_no_entries), Modifier.padding(vertical = 16.dp), color = Jarvis.TextMuted) }
    val meKey = ui.summary?.meKey.orEmpty()
    val flat = lines(rows, ui.sort)
    items(flat, key = { l -> when (l) { is Line.Header -> "h-" + l.text; is Line.Item -> l.row.id } }) { l ->
        when (l) {
            is Line.Header -> Text(l.text, Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.labelLarge)
            is Line.Item -> EntryRow(l.row, meKey, showDate = ui.sort == MoneySort.AMOUNT, showCategory = ui.sort != MoneySort.CATEGORY) { money.showDetail(l.row) }
        }
    }
    if (ui.loadingMore) item { Box(Modifier.fillMaxWidth().padding(12.dp), Alignment.Center) { CircularProgressIndicator(color = Jarvis.Accent) } }
}

@Composable
private fun EntryRow(r: MoneyRow, meKey: String, showDate: Boolean, showCategory: Boolean, onClick: () -> Unit) {
    Column {
        Row(Modifier.fillMaxWidth().heightIn(min = 60.dp).clickable(onClick = onClick).padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(40.dp).clip(CircleShape).background(Jarvis.Surface), Alignment.Center) { Text(MoneyLook.emoji(r.category), fontSize = 18.sp) }
            Column(Modifier.weight(1f).padding(start = 12.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(r.description.ifBlank { stringResource(R.string.mny_no_description) }, Modifier.weight(1f, fill = false), color = Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyLarge)
                    if (r.pending) CloudIcon(Jarvis.TextMuted)
                }
                val sub = listOfNotNull(if (showCategory) MoneyFormat.category(r.category) else null, if (showDate) MoneyFormat.date(r.date) else null).joinToString(" · ")
                if (sub.isNotEmpty()) Text(sub, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall, maxLines = 1)
            }
            PayerAvatar(r.payerName, r.payer == meKey)
            Text(
                MoneyFormat.cents(r.cents, r.currency), Modifier.padding(start = 12.dp), style = Tnum.merge(MaterialTheme.typography.titleSmall),
                color = if (r.cents < 0) Jarvis.Ok else Jarvis.Text,
            )
        }
        HorizontalDivider(Modifier.padding(start = 52.dp), color = Jarvis.BorderSoft)
    }
}

/** Small solid cloud: "not synced yet". */
@Composable
private fun CloudIcon(color: Color) {
    Canvas(Modifier.size(16.dp)) {
        val w = size.width
        val c = color.copy(alpha = 0.85f)
        drawCircle(c, w * 0.2f, Offset(w * 0.28f, w * 0.64f))
        drawCircle(c, w * 0.28f, Offset(w * 0.5f, w * 0.46f))
        drawCircle(c, w * 0.2f, Offset(w * 0.74f, w * 0.64f))
        drawRect(c, Offset(w * 0.28f, w * 0.55f), androidx.compose.ui.geometry.Size(w * 0.46f, w * 0.29f))
    }
}

/** Three sliders ("sort & filter"). */
@Composable
private fun TuneIcon(color: Color) {
    Canvas(Modifier.size(22.dp)) {
        val w = size.width
        val sw = 2.dp.toPx()
        listOf(0.2f to 0.65f, 0.5f to 0.3f, 0.8f to 0.7f).forEach { (y, k) ->
            drawLine(color, Offset(0f, w * y), Offset(w, w * y), sw)
            drawCircle(Jarvis.BgBottom, w * 0.14f, Offset(w * k, w * y))
            drawCircle(color, w * 0.14f, Offset(w * k, w * y), style = Stroke(sw))
        }
    }
}

// ---- analysis -------------------------------------------------------------------------------------

@Composable
private fun SectionCard(title: String, content: @Composable () -> Unit) {
    GlassCard(Modifier.fillMaxWidth(), padding = 18.dp) {
        Text(title, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text, modifier = Modifier.padding(bottom = 14.dp))
        content()
    }
}

private fun LazyListScope.analysisSection(ui: MoneyUi, money: MoneyController, currency: String) {
    if (!ui.loaded && ui.loading) { item { Box(Modifier.fillMaxWidth().padding(24.dp), Alignment.Center) { CircularProgressIndicator(color = Jarvis.Accent) } }; return }
    item { SectionCard(stringResource(R.string.ui_where_went)) { CategoryDonut(ui.categories, currency) } }
    item {
        val now = java.time.YearMonth.now()
        val highlight = ui.month ?: when (ui.period) {
            MoneyPeriod.THIS_MONTH -> now.toString()
            MoneyPeriod.LAST_MONTH -> now.minusMonths(1).toString()
            else -> null
        }
        SectionCard(stringResource(R.string.ui_month_by_month)) { MonthBars(ui.months, ui.month, highlight, currency) { money.setMonth(it) } }
    }
    item {
        var all by rememberSaveable { mutableStateOf(false) }
        SectionCard(stringResource(R.string.ui_biggest)) {
            if (ui.top.isEmpty()) Text(stringResource(R.string.ui_nothing_yet), color = Jarvis.TextMuted)
            (if (all) ui.top else ui.top.take(5)).forEachIndexed { i, r ->
                Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(MoneyLook.emoji(r.category), Modifier.padding(end = 12.dp), fontSize = 18.sp)
                    Column(Modifier.weight(1f)) {
                        Text(r.description, color = Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyLarge)
                        Text(MoneyLook.dayHeader(r.date), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                    }
                    Text(MoneyFormat.cents(r.cents, r.currency), color = Jarvis.Text, style = Tnum.merge(MaterialTheme.typography.titleSmall))
                }
            }
            if (ui.top.size > 5) TextButton({ all = !all }, Modifier.heightIn(min = 48.dp)) { Text(if (all) stringResource(R.string.mny_show_fewer) else stringResource(R.string.mny_show_all, ui.top.size), color = Jarvis.Accent) }
        }
    }
    if (ui.persons.isNotEmpty()) item {
        SectionCard(stringResource(R.string.ui_who_paid)) { PersonSplit(ui.persons, ui.summary?.members.orEmpty().associate { it.key to it.name }, ui.summary?.meKey.orEmpty(), currency) }
    }
    if (ui.recurring.isNotEmpty()) item {
        SectionCard(stringResource(R.string.ui_regular)) {
            ui.recurring.take(5).forEach { r ->
                Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(r.key, color = Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyLarge)
                        Text("${r.count}x" + if (r.cadence.isNotBlank()) " · ${r.cadence}" else "", color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                    }
                    Text("~" + MoneyFormat.cents(r.avgCents, currency), color = Jarvis.Text, style = Tnum.merge(MaterialTheme.typography.titleSmall))
                }
            }
        }
    }
}

// ---- sheets ---------------------------------------------------------------------------------------

@Composable
internal fun Chip(text: String, selected: Boolean, onClick: () -> Unit) {
    Box(Modifier.heightIn(min = 48.dp).clickable(onClick = onClick), Alignment.Center) {
        Box(
            Modifier.clip(Jarvis.Pill).background(if (selected) Jarvis.Accent.copy(alpha = 0.22f) else Color.Transparent, Jarvis.Pill)
                .border(1.dp, if (selected) Jarvis.Accent else Jarvis.BorderSoft, Jarvis.Pill).padding(horizontal = 14.dp, vertical = 8.dp),
        ) {
            Text(text, color = if (selected) Jarvis.Text else Jarvis.TextMuted, style = MaterialTheme.typography.labelLarge, maxLines = 1)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
private fun FilterSheet(ui: MoneyUi, money: MoneyController, close: () -> Unit) {
    val members = ui.summary?.members.orEmpty()
    ModalBottomSheet(onDismissRequest = close, containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(stringResource(R.string.ui_sort_filter), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text, modifier = Modifier.padding(bottom = 8.dp))
            Text(stringResource(R.string.ui_sort_by), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) { MoneySort.entries.forEach { s -> Chip(stringResource(s.labelRes()), ui.sort == s) { money.setSort(s) } } }
            Text(stringResource(R.string.ui_category), Modifier.padding(top = 8.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Chip(stringResource(R.string.ui_all), ui.category == null) { money.setCategory(null) }
                ui.categories.forEach { c -> Chip(MoneyLook.emoji(c.key) + " " + MoneyFormat.category(c.key), ui.category == c.key) { money.setCategory(c.key) } }
            }
            if (members.size > 1) {
                Text(stringResource(R.string.ui_paid_by), Modifier.padding(top = 8.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Chip(stringResource(R.string.ui_anyone), ui.payer == null) { money.setPayer(null) }
                    members.forEach { m -> Chip(m.name, ui.payer == m.key) { money.setPayer(m.key) } }
                }
            }
            Row(Modifier.fillMaxWidth().padding(top = 12.dp, bottom = 40.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                ActionButton(stringResource(R.string.ui_reset), Modifier.weight(1f), filled = false) { money.resetFilters() }
                ActionButton(stringResource(R.string.ui_done), Modifier.weight(1f), filled = true, onClick = close)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DetailSheet(r: MoneyRow, split: Map<String, Long>?, receipts: MoneyReceipts, receiptBusy: Boolean, onOpenReceipt: (String, MoneyReceipt) -> Unit, onAddReceipt: (String, ByteArray, String?) -> Unit, s: MoneySummary?, currency: String, onEdit: () -> Unit, onDelete: () -> Unit, close: () -> Unit) {
    val names = s?.members.orEmpty().associate { it.key to it.name }
    var confirm by remember { mutableStateOf(false) }
    ModalBottomSheet(onDismissRequest = close, containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(MoneyLook.dayHeader(r.date) + " · " + MoneyFormat.date(r.date), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            Text(r.description, style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            Text(MoneyFormat.cents(r.cents, r.currency), style = Tnum.merge(MaterialTheme.typography.headlineMedium), color = Jarvis.Accent)
            Text(stringResource(R.string.ui_money_detail, MoneyLook.emoji(r.category), MoneyFormat.category(r.category), r.payerName), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            if (r.pending) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                CloudIcon(Jarvis.TextMuted); Text(stringResource(R.string.ui_waiting_to_sync), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            }
            if (split != null) {
                Text(stringResource(R.string.ui_split), Modifier.padding(top = 10.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
                split.forEach { (k, v) ->
                    Row(Modifier.fillMaxWidth()) {
                        Text(names[k] ?: k, Modifier.weight(1f), color = Jarvis.Text)
                        Text(MoneyFormat.cents(v, currency), color = Jarvis.Text, style = Tnum)
                    }
                }
            }
            io.github.jarvis.companion.data.ReceiptCardLogic.listed(receipts.files).forEach { f ->
                ActionButton(stringResource(R.string.ui_money_receipt_open, if (io.github.jarvis.companion.data.ReceiptCardLogic.isCardName(f.name)) f.name.removeSuffix(".json") else f.name), Modifier.fillMaxWidth().padding(top = 8.dp), filled = false) { onOpenReceipt(r.id, f) }
            }
            AddReceiptRow(receiptBusy, onAddReceipt)
            if (receipts.missing > 0) Text(stringResource(R.string.ui_money_receipt_missing), Modifier.padding(top = 8.dp), color = Jarvis.Error, style = MaterialTheme.typography.bodySmall)
            Row(Modifier.fillMaxWidth().padding(top = 16.dp, bottom = 40.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                ActionButton(stringResource(R.string.ui_delete), Modifier.weight(1f), filled = false, danger = true) { confirm = true }
                if (r.type == "expense") ActionButton(stringResource(R.string.ui_edit), Modifier.weight(1f), filled = true, onClick = onEdit)
            }
        }
    }
    if (confirm) AlertDialog(
        onDismissRequest = { confirm = false }, containerColor = Jarvis.Panel,
        title = { Text(stringResource(R.string.ui_delete_this_entry), color = Jarvis.Text) },
        text = { Text(stringResource(R.string.ui_delete_text, r.description), color = Jarvis.TextMuted) },
        confirmButton = { TextButton({ confirm = false; onDelete() }, Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.ui_delete), color = Jarvis.Error) } },
        dismissButton = { TextButton({ confirm = false }, Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.cancel), color = Jarvis.TextMuted) } },
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SettleSheet(ui: MoneyUi, money: MoneyController, close: () -> Unit) {
    val s = ui.summary ?: return close()
    ModalBottomSheet(onDismissRequest = close, containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text(stringResource(R.string.ui_settle_up), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            Text(MoneyFormat.balance(s.youCents, s.partner?.name ?: stringResource(R.string.mny_partner), s.currency), color = Jarvis.Text, style = MaterialTheme.typography.bodyLarge)
            Text(stringResource(R.string.ui_this_records_a_payment_tha), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            Row(Modifier.fillMaxWidth().padding(top = 6.dp, bottom = 40.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                ActionButton(stringResource(R.string.cancel), Modifier.weight(1f), filled = false, onClick = close)
                ActionButton(stringResource(R.string.ui_settle), Modifier.weight(1f), filled = true, enabled = !ui.sending) { money.settle(); close() }
            }
        }
    }
}

/** Add form; with [edit] it is prefilled and saves only the fields that changed. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun EntrySheet(ui: MoneyUi, money: MoneyController, edit: MoneyRow?, origSplit: Map<String, Long>?, close: () -> Unit) {
    val s = ui.summary
    val me = s?.members?.firstOrNull { it.key == s.meKey }
    val partner = s?.partner
    var amount by rememberSaveable { mutableStateOf(edit?.let { plain(it.cents) } ?: "") }
    var desc by rememberSaveable { mutableStateOf(edit?.description ?: "") }
    var date by rememberSaveable { mutableStateOf(edit?.date ?: LocalDate.now().toString()) }
    var payerMe by rememberSaveable { mutableStateOf(edit?.let { it.payer == me?.key } ?: true) }
    var category by rememberSaveable { mutableStateOf(edit?.category) }
    var split by rememberSaveable { mutableIntStateOf(origSplit?.takeIf { it.size == 1 }?.keys?.first()?.let { if (it == me?.key) 1 else 2 } ?: 0) }
    var splitTouched by rememberSaveable { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    var pickDate by remember { mutableStateOf(false) }
    val cents = amount.replace(',', '.').toBigDecimalOrNull()?.movePointRight(2)?.toLong()
    val dateOk = runCatching { LocalDate.parse(date) }.isSuccess
    ModalBottomSheet(onDismissRequest = close, containerColor = Jarvis.Panel, sheetState = androidx.compose.material3.rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().verticalScroll(androidx.compose.foundation.rememberScrollState()).padding(horizontal = 20.dp, vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(stringResource(if (edit == null) R.string.ui_add_expense else R.string.mny_edit_expense), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            OutlinedTextField(amount, { amount = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_amount)) }, singleLine = true)
            OutlinedTextField(desc, { desc = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_description)) }, singleLine = true)
            Text(stringResource(R.string.ui_category), Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            Box {
                Chip(category?.let { MoneyLook.emoji(it) + " " + MoneyFormat.category(it) } ?: stringResource(R.string.ui_auto_from_description), category != null) { menu = true }
                DropdownMenu(menu, { menu = false }, containerColor = Jarvis.Panel) {
                    if (edit == null) DropdownMenuItem({ Text(stringResource(R.string.ui_auto_from_description), color = Jarvis.Text) }, { menu = false; category = null }, Modifier.heightIn(min = 48.dp))
                    MONEY_CATEGORIES.forEach { c -> DropdownMenuItem({ Text(MoneyLook.emoji(c) + " " + MoneyFormat.category(c), color = Jarvis.Text) }, { menu = false; category = c }, Modifier.heightIn(min = 48.dp)) }
                }
            }
            Text(stringResource(R.string.ui_paid_by), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Chip(me?.name ?: stringResource(R.string.mny_me), payerMe) { payerMe = true }
                partner?.let { Chip(it.name, !payerMe) { payerMe = false } }
            }
            Text(stringResource(R.string.ui_split), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Chip(stringResource(R.string.ui_equal), split == 0) { split = 0; splitTouched = true }
                Chip(stringResource(R.string.ui_only_me), split == 1) { split = 1; splitTouched = true }
                partner?.let { Chip(stringResource(R.string.ui_only_name, it.name), split == 2) { split = 2; splitTouched = true } }
            }
            Text(stringResource(R.string.money_date), Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                val today = MoneyDates.today()
                val yesterday = MoneyDates.yesterday()
                Chip(stringResource(R.string.money_today), date == today) { date = today }
                Chip(stringResource(R.string.money_yesterday), date == yesterday) { date = yesterday }
                Chip(if (date == today || date == yesterday) stringResource(R.string.money_pick_date) else MoneyFormat.date(date), date != today && date != yesterday) { pickDate = true }
            }
            if (pickDate) {
                val picker = androidx.compose.material3.rememberDatePickerState(initialSelectedDateMillis = MoneyDates.toPickerMillis(date))
                androidx.compose.material3.DatePickerDialog(
                    onDismissRequest = { pickDate = false },
                    confirmButton = {
                        androidx.compose.material3.TextButton(onClick = {
                            picker.selectedDateMillis?.let { date = MoneyDates.fromPickerMillis(it) }
                            pickDate = false
                        }) { Text(stringResource(R.string.ok)) }
                    },
                    dismissButton = { androidx.compose.material3.TextButton(onClick = { pickDate = false }) { Text(stringResource(R.string.cancel)) } },
                ) { androidx.compose.material3.DatePicker(picker) }
            }
            Row(Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 40.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                ActionButton(stringResource(R.string.cancel), Modifier.weight(1f), filled = false, onClick = close)
                ActionButton(stringResource(if (edit == null) R.string.ui_add else R.string.ui_save), Modifier.weight(1f), filled = true, enabled = cents != null && cents > 0 && desc.isNotBlank() && dateOk && me != null && (partner != null || payerMe)) {
                    val payer = if (payerMe) me!!.key else partner!!.key
                    val only = when (split) { 1 -> me!!.key; 2 -> partner?.key; else -> null }
                    val spec = only?.let { JSONObject().put("mode", "equal").put("members", JSONArray().put(it)) } ?: if (splitTouched) JSONObject().put("mode", "equal") else null
                    if (edit == null) money.add(desc, cents!!, date, payer, category, spec.takeIf { only != null })
                    else {
                        val ch = JSONObject()
                        if (desc.trim() != edit.description) ch.put("description", desc.trim())
                        if (cents != edit.cents) ch.put("amount_cents", cents)
                        if (date != edit.date) ch.put("date", date)
                        if (payer != edit.payer) ch.put("payer", payer)
                        if (category != null && category != edit.category) ch.put("category", category)
                        if (splitTouched && spec != null) ch.put("split", spec)
                        money.edit(edit.id, ch)
                    }
                    close()
                }
            }
        }
    }
}

private fun plain(cents: Long): String = BigDecimal(cents).movePointLeft(2).toPlainString()

@androidx.annotation.StringRes
private fun MoneyPeriod.labelRes() = when (this) {
    MoneyPeriod.THIS_MONTH -> R.string.ui_period_this_month
    MoneyPeriod.LAST_MONTH -> R.string.ui_period_last_month
    MoneyPeriod.THIS_YEAR -> R.string.ui_period_this_year
    MoneyPeriod.ALL -> R.string.ui_all
}

@androidx.annotation.StringRes
private fun MoneySort.labelRes() = when (this) {
    MoneySort.DATE -> R.string.ui_sort_date
    MoneySort.AMOUNT -> R.string.ui_sort_amount
    MoneySort.CATEGORY -> R.string.ui_category
}

/** "Add receipt": camera, photo picker or any file; the bytes go to the shared receipts folder. */
@Composable
private fun AddReceiptRow(busy: Boolean, onAdd: (String, ByteArray, String?) -> Unit) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    fun read(uri: android.net.Uri) {
        scope.launch {
            val picked = withContext(kotlinx.coroutines.Dispatchers.IO) {
                runCatching {
                    val mime = ctx.contentResolver.getType(uri)
                    val display = ctx.contentResolver.query(uri, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c -> if (c.moveToFirst()) c.getString(0) else null }
                    val bytes = ctx.contentResolver.openInputStream(uri)?.use { it.readBytes() }
                    if (bytes == null) null else Triple(ReceiptUpload.fileName(display, mime, System.currentTimeMillis()), bytes, mime)
                }.getOrNull()
            }
            picked?.let { onAdd(it.first, it.second, it.third) }
        }
    }
    val photo = androidx.activity.compose.rememberLauncherForActivityResult(androidx.activity.result.contract.ActivityResultContracts.PickVisualMedia()) { it?.let(::read) }
    val file = androidx.activity.compose.rememberLauncherForActivityResult(androidx.activity.result.contract.ActivityResultContracts.GetContent()) { it?.let(::read) }
    val camera = androidx.activity.compose.rememberLauncherForActivityResult(androidx.activity.result.contract.ActivityResultContracts.TakePicturePreview()) { bmp ->
        if (bmp != null) scope.launch {
            val bytes = withContext(kotlinx.coroutines.Dispatchers.Default) { java.io.ByteArrayOutputStream().also { bmp.compress(android.graphics.Bitmap.CompressFormat.JPEG, 90, it) }.toByteArray() }
            onAdd(ReceiptUpload.fileName(null, "image/jpeg", System.currentTimeMillis()), bytes, "image/jpeg")
        }
    }
    Text(stringResource(R.string.ui_money_receipt_add), Modifier.padding(top = 10.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        ActionButton(stringResource(R.string.ui_money_receipt_camera), Modifier.weight(1f), filled = false, enabled = !busy) { camera.launch(null) }
        ActionButton(stringResource(R.string.ui_money_receipt_photo), Modifier.weight(1f), filled = false, enabled = !busy) { photo.launch(androidx.activity.result.PickVisualMediaRequest(androidx.activity.result.contract.ActivityResultContracts.PickVisualMedia.ImageOnly)) }
        ActionButton(stringResource(R.string.ui_money_receipt_file), Modifier.weight(1f), filled = false, enabled = !busy) { file.launch("*/*") }
    }
}
