package io.github.jarvis.companion.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Switch
import androidx.compose.material3.SwipeToDismissBox
import androidx.compose.material3.SwipeToDismissBoxValue
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberSwipeToDismissBoxState
import androidx.compose.runtime.Composable
import kotlinx.coroutines.launch
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.ListItem
import io.github.jarvis.companion.data.ListSummary
import io.github.jarvis.companion.data.ListsLogic

/** Lists page (More): all lists with counts, and one list with tick-off, up/down order, swipe delete, add, archive, share. */
@Composable
fun ListsScreen(lists: ListsController) {
    val ui by lists.state.collectAsState()
    LaunchedEffect(Unit) { lists.refresh() }
    val detail = ui.detail
    BackHandler(enabled = detail != null) { lists.close() }
    if (detail == null) Overview(ui, lists) else Detail(ui, lists)
}

@Composable
private fun Overview(ui: ListsUi, lists: ListsController) {
    var creating by rememberSaveable { mutableStateOf(false) }
    Box(Modifier.fillMaxSize()) {
    LazyColumn(
        Modifier.fillMaxSize().padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
        contentPadding = androidx.compose.foundation.layout.PaddingValues(bottom = 88.dp),
    ) {
        item { Text(stringResource(R.string.lists_header), color = Jarvis.Text, style = MaterialTheme.typography.titleLarge) }
        ui.error?.let { e -> item { Text(e, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) } }
        if (ui.lists.isEmpty()) item { Text(stringResource(if (ui.loaded) R.string.lists_empty else R.string.lists_loading), color = Jarvis.TextMuted) }
        items(ui.lists, key = { it.id }) { SummaryRow(it) { s -> lists.open(s) } }
        item {
            TextButton(onClick = { lists.toggleArchived() }) {
                Text(stringResource(if (ui.showArchived) R.string.lists_hide_archived else R.string.lists_show_archived))
            }
        }
        if (ui.showArchived) items(ui.archived, key = { "a" + it.id }) { SummaryRow(it) { s -> lists.open(s) } }
    }
    FloatingActionButton(
        onClick = { creating = true },
        Modifier.align(Alignment.BottomEnd).padding(16.dp).padding(bottom = io.github.jarvis.companion.ui.front.LocalOrbSpace.current),
        containerColor = Jarvis.Accent,
    ) { Icon(Icons.Default.Add, stringResource(R.string.lists_new)) }
    }
    if (creating) NewListDialog({ creating = false }) { lists.create(it) }
}

/** Name dialog for a new list (max 60 chars, create disabled while blank). */
@Composable
private fun NewListDialog(onClose: () -> Unit, onCreate: (String) -> Unit) {
    var text by rememberSaveable { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(stringResource(R.string.lists_new)) },
        text = {
            OutlinedTextField(
                text, { text = it.take(60) }, Modifier.fillMaxWidth(), singleLine = true,
                placeholder = { Text(stringResource(R.string.lists_new_hint), color = Jarvis.TextMuted) },
            )
        },
        confirmButton = {
            TextButton(onClick = { onCreate(text); onClose() }, enabled = text.isNotBlank()) {
                Text(stringResource(R.string.lists_create))
            }
        },
        dismissButton = { TextButton(onClick = onClose) { Text(stringResource(R.string.lists_cancel)) } },
    )
}

@Composable
private fun SummaryRow(s: ListSummary, onOpen: (ListSummary) -> Unit) {
    GlassCard(Modifier.fillMaxWidth().clickable { onOpen(s) }) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(s.title, color = Jarvis.Text)
                if (s.shared) Text(stringResource(R.string.lists_shared_by, s.ownerName), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            }
            Text("${s.done}/${s.count}", color = Jarvis.TextMuted)
        }
    }
}

@Composable
private fun Detail(ui: ListsUi, lists: ListsController) {
    val d = ui.detail ?: return
    val s = d.summary
    var draft by rememberSaveable(s.id) { mutableStateOf("") }
    var confirmDelete by remember { mutableStateOf(false) }
    var renaming by remember { mutableStateOf(false) }
    var editItem by remember { mutableStateOf<ListItem?>(null) }
    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val undoLabel = stringResource(R.string.lists_undo)
    val removedMsg = stringResource(R.string.lists_item_removed)
    // swipe-delete: hide now, delete for real once the Undo snackbar is gone
    val onRemove: (ListItem) -> Unit = { item ->
        lists.hide(item.id)?.let { at ->
            scope.launch {
                val r = snackbar.showSnackbar(removedMsg, actionLabel = undoLabel, duration = SnackbarDuration.Short)
                if (r == SnackbarResult.ActionPerformed) lists.restore(at) else lists.commitRemove(item.id)
            }
        }
    }
    Box(Modifier.fillMaxSize()) {
    LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { lists.close() }) { Text("\u2190 " + stringResource(R.string.lists_back)) }
                Spacer(Modifier.weight(1f))
                Text("${s.done}/${s.count}", color = Jarvis.TextMuted)
            }
        }
        item { Text(s.title, Modifier.fillMaxWidth().clickable { renaming = true }, color = Jarvis.Text, style = MaterialTheme.typography.headlineSmall) }
        ui.error?.let { e -> item { Text(e, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) } }
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                OutlinedTextField(
                    draft, { draft = it }, Modifier.weight(1f), singleLine = true,
                    placeholder = { Text(stringResource(R.string.lists_add_hint), color = Jarvis.TextMuted) },
                )
                IconButton(onClick = { lists.add(draft); draft = "" }, enabled = draft.isNotBlank()) {
                    Icon(Icons.Default.Add, stringResource(R.string.lists_add), tint = Jarvis.Accent)
                }
            }
        }
        if (d.items.isEmpty()) item { Text(stringResource(R.string.lists_items_empty), color = Jarvis.TextMuted) }
        items(d.items, key = { it.id }) { ItemRow(it, s.shared, lists, onRemove) { i -> editItem = i } }
        item {
            if (ui.canShare && (s.mine || !s.shared)) {
                Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(R.string.lists_share, ui.partner.ifBlank { stringResource(R.string.lists_partner) }), color = Jarvis.Text)
                        Text(stringResource(R.string.lists_share_sub), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                    }
                    Switch(s.shared, { lists.share(it) })
                }
            }
        }
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                TextButton(onClick = { lists.archive(!s.archived) }) {
                    Text(stringResource(if (s.archived) R.string.lists_unarchive else R.string.lists_archive))
                }
                if (s.mine || !s.shared) {
                    TextButton(onClick = { confirmDelete = true }) { Text(stringResource(R.string.lists_delete), color = Jarvis.TextMuted) }
                }
            }
        }
    }
    SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter).padding(bottom = io.github.jarvis.companion.ui.front.LocalOrbSpace.current))
    }
    if (renaming) TextDialog(R.string.lists_rename, s.name, { renaming = false }) { lists.rename(it) }
    editItem?.let { i -> TextDialog(R.string.lists_edit_item, i.text, { editItem = null }) { lists.editItem(i.id, it) } }
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            title = { Text(stringResource(R.string.lists_delete_title, s.name)) },
            text = { Text(stringResource(R.string.lists_delete_body, s.count)) },
            confirmButton = { TextButton(onClick = { confirmDelete = false; lists.deleteList() }) { Text(stringResource(R.string.lists_delete)) } },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(stringResource(R.string.lists_cancel)) } },
        )
    }
}

@Composable
private fun ItemRow(item: ListItem, shared: Boolean, lists: ListsController, onRemove: (ListItem) -> Unit, onEdit: (ListItem) -> Unit) {
    val state = rememberSwipeToDismissBoxState(confirmValueChange = {
        if (it != SwipeToDismissBoxValue.Settled) onRemove(item)
        it != SwipeToDismissBoxValue.Settled
    })
    SwipeToDismissBox(state, backgroundContent = {
        Box(Modifier.fillMaxSize().padding(horizontal = 16.dp), contentAlignment = Alignment.CenterEnd) {
            Icon(Icons.Default.Delete, stringResource(R.string.lists_delete), tint = Jarvis.TextMuted)
        }
    }) {
        GlassCard(Modifier.fillMaxWidth(), padding = 2.dp) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(item.done, { lists.tick(item.id, it) })
                Column(Modifier.weight(1f).clickable(enabled = item.id >= 0) { onEdit(item) }) {
                    Text(
                        item.text,
                        color = if (item.done) Jarvis.TextMuted else Jarvis.Text,
                        textDecoration = if (item.done) TextDecoration.LineThrough else null,
                    )
                    ListsLogic.byline(shared, item).takeIf { it.isNotBlank() }?.let {
                        Text(it, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                    }
                }
                IconButton(onClick = { lists.move(item.id, -1) }) {
                    Icon(Icons.Default.KeyboardArrowUp, stringResource(R.string.lists_move_up), tint = Jarvis.TextMuted)
                }
                IconButton(onClick = { lists.move(item.id, 1) }) {
                    Icon(Icons.Default.KeyboardArrowDown, stringResource(R.string.lists_move_down), tint = Jarvis.TextMuted)
                }
            }
        }
    }
}

/** One-line text editor dialog (rename a list, edit an item). */
@Composable
private fun TextDialog(title: Int, initial: String, onClose: () -> Unit, onSave: (String) -> Unit) {
    var text by rememberSaveable(initial) { mutableStateOf(initial) }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(stringResource(title)) },
        text = { OutlinedTextField(text, { text = it }, Modifier.fillMaxWidth(), singleLine = true) },
        confirmButton = {
            TextButton(onClick = { onSave(text); onClose() }, enabled = text.isNotBlank() && text.trim() != initial) {
                Text(stringResource(R.string.journal_save))
            }
        },
        dismissButton = { TextButton(onClick = onClose) { Text(stringResource(R.string.lists_cancel)) } },
    )
}
