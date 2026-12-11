package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Star
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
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
import io.github.jarvis.companion.data.Note
import io.github.jarvis.companion.data.NotesLogic
import java.time.LocalDate

/** Notes page (More): add, list, search, pin, tags; and the journal by date. */
@Composable
fun NotesScreen(notes: NotesController, onOpenLists: (() -> Unit)? = null) {
    val ui by notes.state.collectAsState()
    LaunchedEffect(Unit) { notes.refresh() }
    var tab by rememberSaveable { mutableStateOf(0) }
    var draft by rememberSaveable { mutableStateOf("") }
    val searching = ui.query.isNotBlank()

    LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(tab == 0, { tab = 0 }, { Text(stringResource(R.string.notes_tab_notes)) })
                FilterChip(tab == 1, { tab = 1 }, { Text(stringResource(R.string.notes_tab_journal)) })
                onOpenLists?.let { FilterChip(false, it, { Text(stringResource(R.string.lists_open)) }) }
            }
        }
        ui.error?.let { e -> item { Text(e, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) } }
        item {
            OutlinedTextField(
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
                    OutlinedTextField(
                        draft, { draft = it }, Modifier.weight(1f),
                        placeholder = { Text(stringResource(R.string.notes_add_hint), color = Jarvis.TextMuted) },
                    )
                    IconButton(onClick = { notes.add(draft); draft = "" }, enabled = draft.isNotBlank()) {
                        Icon(Icons.Default.Add, stringResource(R.string.notes_add), tint = Jarvis.Accent)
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
}

@Composable
private fun NoteRow(n: Note, notes: NotesController) {
    GlassCard(Modifier.fillMaxWidth(), padding = 4.dp) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f).padding(start = 8.dp, top = 6.dp, bottom = 6.dp)) {
                Text(n.text, color = Jarvis.Text)
                Text(
                    (if (n.isJournal) stringResource(R.string.notes_tab_journal) + " · " else "") + n.day,
                    style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted,
                )
            }
            if (!n.isJournal) {
                IconButton(onClick = { notes.pin(n) }) {
                    Icon(Icons.Default.Star, stringResource(R.string.notes_pin), tint = if (n.pinned) Jarvis.Accent else Jarvis.TextMuted)
                }
            }
            IconButton(onClick = { notes.delete(n) }) {
                Icon(Icons.Default.Delete, stringResource(R.string.notes_delete), tint = Jarvis.TextMuted)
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
        OutlinedTextField(
            text, { text = it }, Modifier.fillMaxWidth(),
            label = { Text(stringResource(R.string.journal_today)) },
        )
        TextButton(onClick = { notes.saveJournal(today, text) }, enabled = text.isNotBlank() && text != existing) {
            Text(stringResource(R.string.journal_save))
        }
    }
}
