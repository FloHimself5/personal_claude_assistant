package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.TodoRow
import io.github.jarvis.companion.data.TodosLogic
import java.time.LocalDate

/** Open todos: tick, delete and add (with a Today / Tomorrow chip), all against `/todos`. */
@Composable
fun TodosSheet(c: ToolSheetsController, onDismiss: () -> Unit) {
    val ui by c.todos.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { c.refreshTodos() }
    var text by rememberSaveable { mutableStateOf("") }
    var dueChoice by rememberSaveable { mutableIntStateOf(0) }
    ToolSheetFrame(stringResource(R.string.tool_todos_name), onDismiss) {
        ui.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
        if (ui.loaded && ui.items.isEmpty()) {
            Text(stringResource(R.string.ts_todos_empty), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
        }
        ui.items.forEach { t -> TodoLine(t, onTick = { c.tick(t.id) }, onDelete = { c.deleteTodo(t.id) }) }
        OutlinedTextField(
            text, { text = it }, Modifier.fillMaxWidth().padding(top = 12.dp),
            placeholder = { Text(stringResource(R.string.ts_todos_hint), color = Jarvis.TextMuted) },
            singleLine = true,
        )
        Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            listOf(R.string.ts_due_none, R.string.ts_due_today, R.string.ts_due_tomorrow).forEachIndexed { i, label ->
                Pill(stringResource(label), strong = dueChoice == i) { dueChoice = i }
            }
            Pill(stringResource(R.string.ts_todos_add), strong = true, enabled = TodosLogic.canAdd(text)) {
                c.addTodo(text, TodosLogic.dueFor(dueChoice, LocalDate.now()))
                text = ""
                dueChoice = 0
            }
        }
    }
}

@Composable
private fun TodoLine(t: TodoRow, onTick: () -> Unit, onDelete: () -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked = false, onCheckedChange = { onTick() })
        androidx.compose.foundation.layout.Column(Modifier.weight(1f)) {
            Text(t.text, color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
            t.due?.let {
                Text(
                    TodosLogic.dueLabel(it) + if (t.overdue) " · " + stringResource(R.string.ts_todo_overdue) else "",
                    color = if (t.overdue) Jarvis.Warn else Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall,
                )
            }
        }
        IconButton(onClick = onDelete) { Icon(Icons.Default.Close, stringResource(R.string.ts_todo_delete), tint = Jarvis.TextMuted) }
    }
}
