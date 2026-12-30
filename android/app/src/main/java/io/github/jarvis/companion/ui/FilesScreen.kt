package io.github.jarvis.companion.ui

import android.content.Context
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.border
import androidx.compose.foundation.combinedClickable
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items as gridItems
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.FilesLogic
import io.github.jarvis.companion.data.LibFacet
import io.github.jarvis.companion.data.LibItem
import io.github.jarvis.companion.data.LibSort
import io.github.jarvis.companion.data.MoneyFormat
import io.github.jarvis.companion.files.FileCache
import io.github.jarvis.companion.files.FileKinds
import kotlinx.coroutines.launch
import androidx.compose.ui.graphics.Color
import io.github.jarvis.companion.ui.kit.AlertDialog
import io.github.jarvis.companion.ui.kit.LineIcons
import io.github.jarvis.companion.ui.kit.ModalBottomSheet
import io.github.jarvis.companion.ui.kit.SnackbarHost
import io.github.jarvis.companion.ui.kit.TextField

private fun gridPref(ctx: Context) = ctx.getSharedPreferences("files_ui", Context.MODE_PRIVATE)

@Composable
private fun kindLabel(kind: String): String = stringResource(
    when (kind) {
        "Letters" -> R.string.files_k_letters
        "Receipts" -> R.string.files_k_receipts
        "Contracts" -> R.string.files_k_contracts
        "Reports" -> R.string.files_k_reports
        "Photos" -> R.string.files_k_photos
        "Documents" -> R.string.files_k_documents
        "Learning" -> R.string.files_k_learning
        "Vault" -> R.string.files_k_vault
        else -> R.string.files_k_other
    },
).let { if (kind in FilesLogic.KINDS || kind == FilesLogic.VAULT) it else kind }

private fun kindIcon(kind: String) = when (kind) {
    "Letters" -> LineIcons.Mail
    "Receipts" -> LineIcons.Receipt
    "Contracts" -> LineIcons.Contract
    "Reports" -> LineIcons.Chart
    "Photos" -> LineIcons.Image
    "Documents" -> LineIcons.Doc
    "Learning" -> LineIcons.Learn
    "Vault" -> LineIcons.Lock
    else -> LineIcons.Folder
}

/**
 * Files page (`features.files`): search, "needs attention", recents, then the kinds as folders; inside a kind filter chips,
 * sort and grid / list; a sheet per file; Senders, Storage and Trash. [onOpen] shows the file, [onChat] jumps to the chat
 * after "Ask about this file", [onVault] opens the vault unlock screen.
 */
@OptIn(ExperimentalMaterial3Api::class, androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
fun FilesScreen(c: FilesController, onOpen: (LibItem) -> Unit, onChat: () -> Unit, onVault: () -> Unit, modifier: Modifier = Modifier) {
    val ui by c.state.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var grid by remember { mutableStateOf(gridPref(ctx).getBoolean("grid", false)) }
    val snack = remember { SnackbarHostState() }
    LaunchedEffect(Unit) { c.refresh(); c.loadKept(ctx) }
    PageBackHandler(enabled = ui.view != FilesView.HOME || ui.query.isNotEmpty() || ui.selected.isNotEmpty()) { if (ui.selected.isNotEmpty()) c.clearSelection() else c.back() }
    val lists = rememberSaveableStateHolder() // a level left for a deeper one is found where it was scrolled to
    LaunchedEffect(ui.view) { if (ui.view == FilesView.HOME) { lists.removeState(FilesView.KIND); lists.removeState(FilesView.SENDERS) } }

    val undoText = ui.undo?.let { stringResource(undoRes(it.kind)) }
    val undoLabel = stringResource(R.string.files_undo)
    LaunchedEffect(ui.undo?.id) {
        val n = ui.undo ?: return@LaunchedEffect
        val r = snack.showSnackbar(undoText.orEmpty(), actionLabel = undoLabel, duration = SnackbarDuration.Long)
        if (r == SnackbarResult.ActionPerformed) c.undo(n) else c.undoShown()
    }

    val openItem: (LibItem) -> Unit = { item ->
        c.show(null)
        c.seen(item)
        onOpen(item)
    }
    val shareItem: (LibItem) -> Unit = { item ->
        c.show(null)
        scope.launch {
            val f = c.fetch(ctx, item)
            if (f != null) FileCache.share(ctx, f, item.filename.ifBlank { item.title }, item.mime)
        }
    }

    Box(modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            TextField(
                ui.query, { c.setQuery(it) }, Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp),
                placeholder = { Text(stringResource(R.string.files_search_hint), color = Jarvis.TextMuted) },
                leadingIcon = { Icon(LineIcons.Search, null, tint = Jarvis.TextMuted) },
                singleLine = true,
            )
            if (ui.offline) Text(stringResource(R.string.files_offline), Modifier.padding(horizontal = 20.dp), color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall)
            ui.error?.let { e -> Text(e, Modifier.clickable { c.errorShown() }.padding(horizontal = 20.dp, vertical = 4.dp), color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall) }
            if (ui.selected.isNotEmpty()) SelectionBar(c, ui, ctx)
            PullToRefreshBox(isRefreshing = ui.loading, onRefresh = { c.refresh(); if (ui.view == FilesView.KIND) c.loadList() }, modifier = Modifier.weight(1f).fillMaxWidth()) {
            when {
                ui.results != null -> ResultsList(c, ui.results.orEmpty(), ui.query) { c.show(it) }
                ui.view == FilesView.HOME -> lists.SaveableStateProvider(FilesView.HOME) { HomeList(c, ui, onVault) }
                ui.view == FilesView.KIND -> lists.SaveableStateProvider(FilesView.KIND) { KindList(c, ui, grid, onGrid = { grid = it; gridPref(ctx).edit().putBoolean("grid", it).apply() }) }
                ui.view == FilesView.SENDERS -> lists.SaveableStateProvider(FilesView.SENDERS) { SendersList(c, ui) }
                else -> StorageList(c, ui)
            }
            }
        }
        SnackbarHost(snack, Modifier.align(Alignment.BottomCenter).padding(bottom = io.github.jarvis.companion.ui.front.LocalOrbSpace.current))
        if (ui.busy) CircularProgressIndicator(Modifier.align(Alignment.Center), color = Jarvis.Accent)
    }
    ui.detail?.let { FileSheet(it, c, openItem, shareItem, onAsk = { item -> c.ask(item, onChat) }, onVault) }
}

private fun undoRes(k: UndoKind) = when (k) {
    UndoKind.RENAMED -> R.string.files_u_renamed
    UndoKind.TAGGED -> R.string.files_u_tagged
    UndoKind.MOVED -> R.string.files_u_moved
    UndoKind.DELETED -> R.string.files_u_deleted
}

private val Pad = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 24.dp)

@Composable
private fun Label(text: String, modifier: Modifier = Modifier) = Text(text, modifier.padding(top = 8.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.labelLarge)

// ---- first level ----------------------------------------------------------------------------

@Composable
private fun HomeList(c: FilesController, ui: FilesUi, onVault: () -> Unit) {
    val folders = FilesLogic.kindFolders(ui.facets)
    LazyColumn(Modifier.fillMaxSize(), contentPadding = Pad, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (ui.attention.isNotEmpty()) {
            item { Label(stringResource(R.string.files_attention)) }
            item {
                LazyRow(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    items(ui.attention, key = { "a-" + it.id }) { AttentionCard(it) { c.show(it) } }
                }
            }
        }
        if (ui.recents.isNotEmpty()) {
            item { Label(stringResource(R.string.files_recents)) }
            item {
                LazyRow(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    items(ui.recents, key = { "r-" + it.id }) { RecentCard(c, it) { c.show(it) } }
                }
            }
        }
        item { Label(stringResource(R.string.files_folders)) }
        if (!ui.loaded && ui.loading) item { CircularProgressIndicator(color = Jarvis.Accent) }
        items(folders.chunked(2), key = { "f-" + it.first().name }) { pair ->
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                pair.forEach { f ->
                    val vault = f.name == FilesLogic.VAULT
                    FolderTile(kindIcon(f.name), kindLabel(f.name), if (vault) stringResource(R.string.files_vault_sub) else stringResource(R.string.files_count, f.count), Modifier.weight(1f)) {
                        if (vault) onVault() else c.openKind(f.name)
                    }
                }
                if (pair.size == 1) Box(Modifier.weight(1f))
            }
        }
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                FolderTile(LineIcons.Person, stringResource(R.string.files_senders), stringResource(R.string.files_count, FilesLogic.senders(ui.facets).size), Modifier.weight(1f)) { c.openSenders() }
                FolderTile(LineIcons.Disk, stringResource(R.string.files_storage), stringResource(R.string.files_storage_sub), Modifier.weight(1f)) { c.openStorage() }
            }
        }
    }
}

@Composable
private fun FolderTile(icon: androidx.compose.ui.graphics.vector.ImageVector, title: String, sub: String, modifier: Modifier, onClick: () -> Unit) {
    GlassCard(modifier.fillMaxWidth(), padding = 14.dp, onClick = onClick) {
        Icon(icon, null, tint = Jarvis.TextMuted)
        Text(title, Modifier.padding(top = 4.dp), color = Jarvis.Text, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text(sub, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall, maxLines = 1)
    }
}

@Composable
private fun AttentionCard(item: LibItem, onClick: () -> Unit) {
    GlassCard(Modifier.size(width = 220.dp, height = 96.dp), padding = 12.dp, tone = Jarvis.Warn.copy(alpha = 0.5f), onClick = onClick) {
        Text(item.title, color = Jarvis.Text, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text(item.needsAttention.orEmpty(), Modifier.padding(top = 4.dp), color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
private fun RecentCard(c: FilesController, item: LibItem, onClick: () -> Unit) {
    Column(Modifier.size(width = 104.dp, height = 138.dp).clickable(onClick = onClick), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        LibThumb(c, item, Modifier.size(104.dp))
        Text(item.title, color = Jarvis.Text, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** Thumbnail of a file, or a type glyph while loading / when the server has none. */
@Composable
private fun LibThumb(c: FilesController, item: LibItem, modifier: Modifier) {
    val bmp by produceState<android.graphics.Bitmap?>(null, item.id) { value = c.thumbnail(item) }
    Box(modifier.clip(RoundedCornerShape(10.dp)).background(Jarvis.Surface), contentAlignment = Alignment.Center) {
        val b = bmp
        if (b != null) Image(b.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
        else Icon(LineIcons.file(item.mime, item.locked, item.source == "receipt"), null, tint = Jarvis.TextMuted)
    }
}

// ---- inside a kind ---------------------------------------------------------------------------

@Composable
private fun sortLabel(s: LibSort) = stringResource(
    when (s) {
        LibSort.DATE -> R.string.files_sort_date
        LibSort.ADDED -> R.string.files_sort_added
        LibSort.TITLE -> R.string.files_sort_title
        LibSort.SIZE -> R.string.files_sort_size
    },
)

@Composable
private fun KindList(c: FilesController, ui: FilesUi, grid: Boolean, onGrid: (Boolean) -> Unit) {
    val senders = FilesLogic.chips(ui.facets.senders, ui.items, ui.total, FilesLogic::senderOf).take(40)
    val years = FilesLogic.chips(ui.facets.years, ui.items, ui.total, FilesLogic::yearOf)
    val tags = FilesLogic.chips(ui.facets.tags, ui.items, ui.total, FilesLogic::tagsOf).take(40)
    val span: (androidx.compose.foundation.lazy.grid.LazyGridItemSpanScope.() -> GridItemSpan) = { GridItemSpan(maxLineSpan) }
    LazyVerticalGrid(
        GridCells.Fixed(if (grid) 3 else 1), Modifier.fillMaxSize(), contentPadding = Pad,
        horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        item(span = span) {
            Text(
                ui.kind?.let { kindLabel(it) } ?: ui.sender.orEmpty(), color = Jarvis.Text, style = MaterialTheme.typography.titleLarge,
            )
        }
        if (ui.kind != null && ui.sender != null) item(span = span) { Text(ui.sender, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium) }
        if (ui.kind != null) item(span = span) { ChipRow(stringResource(R.string.files_f_sender), senders, ui.sender) { c.setFilter(sender = it) } }
        item(span = span) { ChipRow(stringResource(R.string.files_f_year), years, ui.year) { c.setFilter(year = it) } }
        item(span = span) { ChipRow(stringResource(R.string.files_f_tag), tags, ui.tag) { c.setFilter(tag = it) } }
        item(span = span) {
            LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                items(LibSort.entries.toList(), key = { it.key }) { s ->
                    val on = ui.sort == s
                    Chip(sortLabel(s) + if (on) (if (ui.descending) " ↓" else " ↑") else "", on) { if (on) c.flipOrder() else c.setSort(s) }
                }
                item { Chip(stringResource(if (grid) R.string.files_view_list else R.string.files_view_grid), false) { onGrid(!grid) } }
            }
        }
        if (ui.items.isEmpty() && !ui.loading) item(span = span) { Text(stringResource(R.string.files_empty), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium) }
        gridItems(ui.items, key = { it.id }) { item ->
            val on = item.id in ui.selected
            val tap = { if (ui.selected.isNotEmpty()) c.toggleSelect(item) else c.show(item) }
            if (grid) GridCell(c, item, on, { c.toggleSelect(item) }, tap) else ItemRow(c, item, null, on, { c.toggleSelect(item) }, tap)
        }
        if (ui.loading) item(span = span) { CircularProgressIndicator(color = Jarvis.Accent) }
        else if (ui.items.size < ui.total) item(span = span) { ActionButton(stringResource(R.string.files_load_more, ui.total - ui.items.size), Modifier.fillMaxWidth(), filled = false) { c.loadMore() } }
    }
}

/** One filter group: "All" then each value; a tap on the selected value clears it. */
@Composable
private fun ChipRow(label: String, values: List<LibFacet>, selected: String?, onPick: (String?) -> Unit) {
    if (values.isEmpty() && selected == null) return
    Column {
        Text(label, color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall)
        LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            item { Chip(stringResource(R.string.files_all), selected == null) { onPick(null) } }
            items(values, key = { it.name }) { v -> Chip("${v.name} ${v.count}", selected == v.name) { onPick(if (selected == v.name) null else v.name) } }
        }
    }
}

@Composable
private fun itemSub(item: LibItem): String =
    listOfNotNull(
        item.sender.ifBlank { null },
        item.date.takeIf { it.isNotBlank() }?.let { MoneyFormat.date(it) },
        item.size.takeIf { it > 0 }?.let { FileKinds.sizeLabel(it) },
    ).joinToString(" · ")

@Composable
private fun ItemRow(c: FilesController, item: LibItem, snippet: String?, selected: Boolean = false, onLong: (() -> Unit)? = null, onClick: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth(), tone = if (selected) Jarvis.Accent else Color.Unspecified, padding = 10.dp, onClick = onClick, onLongClick = onLong) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            LibThumb(c, item, Modifier.size(52.dp))
            Column(Modifier.weight(1f)) {
                Text(item.title, color = Jarvis.Text, style = MaterialTheme.typography.titleSmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Text(itemSub(item), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                snippet?.let { Text(it, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis) }
                item.needsAttention?.let { Text(it, color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis) }
            }
        }
    }
}

@Composable
private fun GridCell(c: FilesController, item: LibItem, selected: Boolean, onLong: () -> Unit, onClick: () -> Unit) {
    Column(Modifier.then(if (selected) Modifier.border(2.dp, Jarvis.Accent) else Modifier).combinedClickable(onLongClick = onLong, onClick = onClick), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        LibThumb(c, item, Modifier.fillMaxWidth().aspectRatio(1f))
        Text(item.title, color = Jarvis.Text, style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
    }
}

// ---- search, senders -------------------------------------------------------------------------

@Composable
private fun ResultsList(c: FilesController, results: List<LibItem>, query: String, onClick: (LibItem) -> Unit) {
    LazyColumn(Modifier.fillMaxSize(), contentPadding = Pad, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (results.isEmpty()) item { Text(stringResource(R.string.files_no_hits, query), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium) }
        items(results, key = { "s-" + it.id }) { ItemRow(c, it, FilesLogic.plainSnippet(it.snippet)) { onClick(it) } }
    }
}

@Composable
private fun SendersList(c: FilesController, ui: FilesUi) {
    val senders = FilesLogic.senders(ui.facets)
    LazyColumn(Modifier.fillMaxSize(), contentPadding = Pad, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item { Text(stringResource(R.string.files_senders), color = Jarvis.Text, style = MaterialTheme.typography.titleLarge) }
        if (senders.isEmpty()) item { Text(stringResource(R.string.files_senders_none), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium) }
        items(senders, key = { "snd-" + it.name }) { s ->
            GlassCard(Modifier.fillMaxWidth(), padding = 14.dp, onClick = { c.openKind(null, s.name) }) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Icon(LineIcons.Person, null, Modifier.padding(end = 12.dp), tint = Jarvis.TextMuted)
                    Text(s.name, Modifier.weight(1f), color = Jarvis.Text, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(s.count.toString(), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
                }
            }
        }
    }
}

// ---- storage and trash -----------------------------------------------------------------------

@Composable
private fun StorageList(c: FilesController, ui: FilesUi) {
    var confirm by rememberSaveable { mutableStateOf(false) }
    val st = ui.storage
    LazyColumn(Modifier.fillMaxSize(), contentPadding = Pad, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item { Text(stringResource(R.string.files_storage), color = Jarvis.Text, style = MaterialTheme.typography.titleLarge) }
        if (st == null) item { if (ui.loading) CircularProgressIndicator(color = Jarvis.Accent) else Text(stringResource(R.string.files_offline), color = Jarvis.TextMuted) }
        st?.let { s ->
            item { Text(stringResource(R.string.files_total, FileKinds.sizeLabel(s.totalBytes)), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium) }
            items(s.kinds.filter { it.count > 0 || it.bytes > 0 }.sortedByDescending { it.bytes }, key = { "k-" + it.kind }) { k ->
                GlassCard(Modifier.fillMaxWidth(), padding = 12.dp) {
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Icon(kindIcon(k.kind), null, Modifier.padding(end = 12.dp).size(22.dp), tint = Jarvis.TextMuted)
                        Text(kindLabel(k.kind), Modifier.weight(1f), color = Jarvis.Text, style = MaterialTheme.typography.titleSmall)
                        Text(FileKinds.sizeLabel(k.bytes) + " · " + k.count, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
            item { Label(stringResource(R.string.files_trash)) }
            if (ui.trash.isEmpty()) item { Text(stringResource(R.string.files_trash_none), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium) }
            items(ui.trash, key = { "t-" + it.id }) { t ->
                GlassCard(Modifier.fillMaxWidth(), padding = 12.dp) {
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(t.title, color = Jarvis.Text, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text(kindLabel(t.kind) + " · " + FileKinds.sizeLabel(t.size), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                        }
                        TextButton(onClick = { c.restore(t.id) }) { Text(stringResource(R.string.files_restore), color = Jarvis.Accent) }
                    }
                }
            }
            if (ui.trash.isNotEmpty()) item { ActionButton(stringResource(R.string.files_trash_empty), Modifier.fillMaxWidth(), filled = false, danger = true) { confirm = true } }
        }
    }
    if (confirm) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            title = { Text(stringResource(R.string.files_trash_confirm_title)) },
            text = { Text(stringResource(R.string.files_trash_confirm_text, ui.trash.size)) },
            confirmButton = { TextButton(onClick = { confirm = false; c.emptyTrash() }) { Text(stringResource(R.string.files_trash_empty), color = Jarvis.Error) } },
            dismissButton = { TextButton(onClick = { confirm = false }) { Text(stringResource(R.string.files_cancel)) } },
        )
    }
}

// ---- the file sheet --------------------------------------------------------------------------

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
private fun FileSheet(item: LibItem, c: FilesController, onOpen: (LibItem) -> Unit, onShare: (LibItem) -> Unit, onAsk: (LibItem) -> Unit, onVault: () -> Unit) {
    val a = FilesLogic.actions(item)
    var dialog by rememberSaveable { mutableStateOf<String?>(null) } // rename | tags | move | delete
    ModalBottomSheet(onDismissRequest = { c.show(null) }) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                LibThumb(c, item, Modifier.size(72.dp))
                Column(Modifier.weight(1f)) {
                    Text(item.title, color = Jarvis.Text, style = MaterialTheme.typography.titleMedium, maxLines = 3, overflow = TextOverflow.Ellipsis)
                    Text(kindLabel(item.kind) + (itemSub(item).takeIf { it.isNotBlank() }?.let { " · $it" } ?: ""), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                }
            }
            item.needsAttention?.let { Text(it, color = Jarvis.Warn, style = MaterialTheme.typography.bodyMedium) }
            if (item.summary.isNotBlank()) Text(item.summary, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium, maxLines = 6, overflow = TextOverflow.Ellipsis)
            if (item.tags.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) { item.tags.forEach { Text("#$it", color = Jarvis.Accent, style = MaterialTheme.typography.labelMedium) } }
            if (item.locked) ActionButton(stringResource(R.string.files_open_vault), Modifier.fillMaxWidth(), filled = true) { c.show(null); onVault() }
            else if (!item.hasFile) Text(stringResource(R.string.files_no_file), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            if (a.open) ActionButton(stringResource(R.string.files_open), Modifier.fillMaxWidth(), filled = true) { onOpen(item) }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (a.share) ActionButton(stringResource(R.string.files_share), Modifier.weight(1f), filled = false) { onShare(item) }
                if (a.ask) ActionButton(stringResource(R.string.files_ask), Modifier.weight(1f), filled = false) { onAsk(item) }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (a.rename) ActionButton(stringResource(R.string.files_rename), Modifier.weight(1f), filled = false) { dialog = "rename" }
                if (a.rename) ActionButton(stringResource(R.string.files_retag), Modifier.weight(1f), filled = false) { dialog = "tags" }
                if (a.move) ActionButton(stringResource(R.string.files_move), Modifier.weight(1f), filled = false) { dialog = "move" }
            }
            if (a.delete) ActionButton(stringResource(R.string.files_delete), Modifier.fillMaxWidth(), filled = false, danger = true) { if (item.source == "vault") dialog = "delete" else { c.show(null); c.delete(item) } }
            Box(Modifier.size(16.dp))
        }
    }
    when (dialog) {
        "rename" -> TextDialog(stringResource(R.string.files_rename), item.title, stringResource(R.string.files_title_label), { dialog = null }) { c.rename(item, it); dialog = null; c.show(null) }
        "tags" -> TextDialog(stringResource(R.string.files_retag), item.tags.joinToString(", "), stringResource(R.string.files_tags_hint), { dialog = null }) { c.retag(item, FilesLogic.parseTags(it)); dialog = null; c.show(null) }
        "move" -> AlertDialog(
            onDismissRequest = { dialog = null },
            title = { Text(stringResource(R.string.files_move_to)) },
            text = { FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) { FilesLogic.KINDS.forEach { k -> Chip(kindLabel(k), k == item.kind) { c.move(item, k); dialog = null; c.show(null) } } } },
            confirmButton = {},
            dismissButton = { TextButton(onClick = { dialog = null }) { Text(stringResource(R.string.files_cancel)) } },
        )
        "delete" -> AlertDialog(
            onDismissRequest = { dialog = null },
            title = { Text(stringResource(R.string.files_delete_forever_title)) },
            text = { Text(stringResource(R.string.files_delete_forever_text, item.title)) },
            confirmButton = { TextButton(onClick = { dialog = null; c.show(null); c.delete(item) }) { Text(stringResource(R.string.files_delete), color = Jarvis.Error) } },
            dismissButton = { TextButton(onClick = { dialog = null }) { Text(stringResource(R.string.files_cancel)) } },
        )
    }
}

@Composable
private fun TextDialog(title: String, initial: String, label: String, onDismiss: () -> Unit, onSave: (String) -> Unit) {
    var text by rememberSaveable { mutableStateOf(initial) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = { TextField(text, { text = it }, Modifier.fillMaxWidth(), label = { Text(label) }, singleLine = false, maxLines = 3) },
        confirmButton = { TextButton(onClick = { onSave(text) }, enabled = title.isNotBlank()) { Text(stringResource(R.string.files_save), color = Jarvis.Accent) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.files_cancel)) } },
    )
}

/** Bulk bar: how many files are ticked; move or delete them, or cancel. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun SelectionBar(c: FilesController, ui: FilesUi, ctx: android.content.Context) {
    var dialog by remember { mutableStateOf<String?>(null) } // move | delete
    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(stringResource(R.string.files_selected, ui.selected.size), Modifier.weight(1f), color = Jarvis.Text, style = MaterialTheme.typography.titleSmall)
        val unkeep = FilesLogic.allKept(FilesLogic.keepTargets(ui.selected, c.known()), ui.kept)
        TextButton(onClick = { c.keepSelected(ctx) }) { Text(stringResource(if (unkeep) R.string.files_unkeep_offline else R.string.files_keep_offline)) }
        TextButton(onClick = { dialog = "move" }) { Text(stringResource(R.string.files_move)) }
        TextButton(onClick = { dialog = "delete" }) { Text(stringResource(R.string.files_delete), color = Jarvis.Error) }
        TextButton(onClick = { c.clearSelection() }) { Text(stringResource(R.string.files_cancel)) }
    }
    when (dialog) {
        "move" -> AlertDialog(
            onDismissRequest = { dialog = null },
            title = { Text(stringResource(R.string.files_move_to)) },
            text = { FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) { FilesLogic.KINDS.forEach { k -> Chip(kindLabel(k), false) { c.moveSelected(k); dialog = null } } } },
            confirmButton = {},
            dismissButton = { TextButton(onClick = { dialog = null }) { Text(stringResource(R.string.files_cancel)) } },
        )
        "delete" -> AlertDialog(
            onDismissRequest = { dialog = null },
            title = { Text(stringResource(R.string.files_delete_selected_title, ui.selected.size)) },
            confirmButton = { TextButton(onClick = { dialog = null; c.deleteSelected() }) { Text(stringResource(R.string.files_delete), color = Jarvis.Error) } },
            dismissButton = { TextButton(onClick = { dialog = null }) { Text(stringResource(R.string.files_cancel)) } },
        )
    }
}
