package io.github.jarvis.companion.ui

import io.github.jarvis.companion.ui.kit.rememberDiscardAsk
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.LearnedItem
import io.github.jarvis.companion.data.Note
import io.github.jarvis.companion.data.NotesLogic
import java.time.LocalDate
import io.github.jarvis.companion.ui.kit.AlertDialog
import io.github.jarvis.companion.ui.kit.FilterChip
import io.github.jarvis.companion.ui.kit.LineIcons
import io.github.jarvis.companion.ui.kit.TextField
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState

/** Notes page (More): add, list, search, pin, tags; and the journal by date. */
@Composable
fun NotesScreen(notes: NotesController, onOpenLists: (() -> Unit)? = null, ideasOn: Boolean = false, learnedOn: Boolean = false) {
    val ui by notes.state.collectAsState()
    LaunchedEffect(Unit) { notes.refresh() }
    var tab by rememberSaveable { mutableStateOf(0) }
    var draft by rememberSaveable { mutableStateOf("") }
    LaunchedEffect(tab) { if (tab == 2) notes.refreshIdeas() else if (tab == 3) notes.refreshLearned() }
    val searching = ui.query.isNotBlank() && tab < 2
    var editing by remember { mutableStateOf<LearnedItem?>(null) }

    LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item {
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(tab == 0, { tab = 0 }, { Text(stringResource(R.string.notes_tab_notes)) })
                FilterChip(tab == 1, { tab = 1 }, { Text(stringResource(R.string.notes_tab_journal)) })
                if (ideasOn) FilterChip(tab == 2, { tab = 2 }, { Text(stringResource(R.string.notes_tab_ideas)) })
                if (learnedOn) FilterChip(tab == 3, { tab = 3 }, { Text(stringResource(R.string.notes_tab_learned)) })
                onOpenLists?.let { FilterChip(false, it, { Text(stringResource(R.string.lists_open)) }) }
            }
        }
        ui.error?.let { e -> item { Text(e, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) } }
        if (tab < 2) item {
            TextField(
                ui.query, { notes.search(it) }, Modifier.fillMaxWidth(),
                placeholder = { Text(stringResource(R.string.notes_search_hint), color = Jarvis.TextMuted) },
                singleLine = true,
            )
        }
        if (searching) {
            if (ui.results.isEmpty()) item { Text(stringResource(R.string.search_none), color = Jarvis.TextMuted) }
            items(ui.results, key = { "r${it.id}" }) { NoteRow(it, notes) }
        } else if (tab == 0) {
            item {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextField(
                        draft, { draft = it }, Modifier.weight(1f),
                        placeholder = { Text(stringResource(R.string.notes_add_hint), color = Jarvis.TextMuted) },
                    )
                    IconButton(onClick = { notes.add(draft); draft = "" }, enabled = draft.isNotBlank()) {
                        Icon(LineIcons.Add, stringResource(R.string.notes_add), tint = Jarvis.Accent)
                    }
                }
            }
            val tags = NotesLogic.tags(ui.notes).let { if (ui.tag.isNotEmpty() && ui.tag !in it) it + ui.tag else it }
            if (tags.isNotEmpty()) {
                item {
                    androidx.compose.foundation.layout.FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        tags.forEach { t -> FilterChip(ui.tag == t, { notes.setTag(t) }, { Text("#$t") }) }
                    }
                }
            }
            if (ui.notes.isEmpty()) item { Text(stringResource(if (ui.loaded) R.string.notes_empty else R.string.notes_loading), color = Jarvis.TextMuted) }
            items(ui.notes, key = { "n${it.id}" }) { NoteRow(it, notes) }
        } else if (tab == 2) {
            item { IdeaAdd(notes) }
            if (ui.ideas.isEmpty()) item { Text(stringResource(R.string.ideas_empty), color = Jarvis.TextMuted) }
            items(ui.ideas.asReversed(), key = { "i${it.id}" }) { i ->
                GlassCard(Modifier.fillMaxWidth(), padding = 4.dp) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f).padding(start = 8.dp, top = 6.dp, bottom = 6.dp)) {
                            Text(i.text, color = Jarvis.Text)
                            Text(i.ts, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                        }
                        IconButton(onClick = { notes.deleteIdea(i) }) {
                            Icon(LineIcons.Delete, stringResource(R.string.notes_delete), tint = Jarvis.TextMuted)
                        }
                    }
                }
            }
        } else if (tab == 3) {
            if (ui.learned.isEmpty()) item { Text(stringResource(R.string.learned_empty), color = Jarvis.TextMuted) }
            items(ui.learned, key = { "l${it.id}" }) { l ->
                GlassCard(Modifier.fillMaxWidth(), padding = 4.dp) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f).padding(start = 8.dp, top = 6.dp, bottom = 6.dp)) {
                            Text(l.text, color = Jarvis.Text)
                            Text(l.date, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                        }
                        IconButton(onClick = { editing = l }) {
                            Icon(LineIcons.Edit, stringResource(R.string.learned_edit), tint = Jarvis.Accent)
                        }
                    }
                }
            }
        } else {
            item { JournalToday(ui.journal, notes) }
            if (ui.journal.isEmpty()) item { Text(stringResource(R.string.journal_empty), color = Jarvis.TextMuted) }
            items(ui.journal, key = { "j${it.id}" }) { j ->
                GlassCard(Modifier.fillMaxWidth()) {
                    Column {
                        Text(j.day, style = Jarvis.Label, color = Jarvis.TextMuted)
                        Text(j.text, color = Jarvis.Text)
                    }
                }
            }
        }
    }
    editing?.let { LearnedEditDialog(it, notes) { editing = null } }
}

/** Add one idea to the inbox. */
@Composable
private fun IdeaAdd(notes: NotesController) {
    var draft by rememberSaveable { mutableStateOf("") }
    Row(verticalAlignment = Alignment.CenterVertically) {
        TextField(
            draft, { draft = it }, Modifier.weight(1f),
            placeholder = { Text(stringResource(R.string.ideas_add_hint), color = Jarvis.TextMuted) },
        )
        IconButton(onClick = { notes.addIdea(draft); draft = "" }, enabled = draft.isNotBlank()) {
            Icon(LineIcons.Add, stringResource(R.string.notes_add), tint = Jarvis.Accent)
        }
    }
}

/** Edit one learned fact: change the text and save, or forget it. */
@Composable
private fun LearnedEditDialog(item: LearnedItem, notes: NotesController, onClose: () -> Unit) {
    var text by rememberSaveable(item.id) { mutableStateOf(item.text) }
    val leave = rememberDiscardAsk(text != item.text, onClose)
    AlertDialog(
        onDismissRequest = leave,
        title = { Text(stringResource(R.string.learned_edit)) },
        text = { TextField(text, { text = it }, Modifier.fillMaxWidth()) },
        confirmButton = {
            TextButton(onClick = { notes.editLearned(item, text); onClose() }, enabled = text.isNotBlank() && text.trim() != item.text) {
                Text(stringResource(R.string.journal_save))
            }
        },
        dismissButton = {
            Row {
                TextButton(onClick = { notes.forgetLearned(item); onClose() }) { Text(stringResource(R.string.notes_delete), color = Jarvis.Warn) }
                TextButton(onClick = onClose) { Text(stringResource(R.string.cancel)) }
            }
        },
    )
}

@Composable
private fun NoteRow(n: Note, notes: NotesController) {
    var confirm by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf(false) }
    if (editing) NoteEditDialog(n, notes) { editing = false }
    if (confirm) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            title = { Text(stringResource(R.string.notes_delete_title)) },
            text = { Text(n.text.take(120)) },
            confirmButton = { TextButton(onClick = { confirm = false; notes.delete(n) }) { Text(stringResource(R.string.notes_delete)) } },
            dismissButton = { TextButton(onClick = { confirm = false }) { Text(stringResource(R.string.cancel)) } },
        )
    }
    GlassCard(Modifier.fillMaxWidth(), padding = 4.dp) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f).clickable(enabled = n.id >= 0) { editing = true }.padding(start = 8.dp, top = 6.dp, bottom = 6.dp)) {
                Text(n.text, color = Jarvis.Text)
                Text(
                    (if (n.isJournal) stringResource(R.string.notes_tab_journal) + " · " else "") + n.day,
                    style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted,
                )
            }
            if (!n.isJournal) {
                IconButton(onClick = { notes.pin(n) }) {
                    Icon(LineIcons.Star, stringResource(R.string.notes_pin), tint = if (n.pinned) Jarvis.Accent else Jarvis.TextMuted)
                }
            }
            IconButton(onClick = { confirm = true }) {
                Icon(LineIcons.Delete, stringResource(R.string.notes_delete), tint = Jarvis.TextMuted)
            }
        }
    }
}

/** Write or replace today's journal line. */
@Composable
private fun JournalToday(days: List<Note>, notes: NotesController) {
    val today = remember { LocalDate.now().toString() }
    val existing = days.firstOrNull { it.day == today }?.text.orEmpty()
    var text by rememberSaveable(existing) { mutableStateOf(existing) }
    Column {
        TextField(
            text, { text = it }, Modifier.fillMaxWidth(),
            label = { Text(stringResource(R.string.journal_today)) },
        )
        TextButton(onClick = { notes.saveJournal(today, text) }, enabled = text.isNotBlank() && text != existing) {
            Text(stringResource(R.string.journal_save))
        }
    }
}

/** Edit the text of one note (journal lines have their own editor). */
@Composable
private fun NoteEditDialog(n: Note, notes: NotesController, onClose: () -> Unit) {
    var text by rememberSaveable(n.id) { mutableStateOf(n.text) }
    val leave = rememberDiscardAsk(text != n.text, onClose)
    AlertDialog(
        onDismissRequest = leave,
        title = { Text(stringResource(R.string.notes_edit)) },
        text = { TextField(text, { text = it }, Modifier.fillMaxWidth()) },
        confirmButton = {
            TextButton(onClick = { notes.edit(n, text); onClose() }, enabled = text.isNotBlank() && text.trim() != n.text) {
                Text(stringResource(R.string.journal_save))
            }
        },
        dismissButton = { TextButton(onClick = onClose) { Text(stringResource(R.string.cancel)) } },
    )
}
