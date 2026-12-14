package io.github.jarvis.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimePicker
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.TodoFilter
import io.github.jarvis.companion.data.TodoRow
import io.github.jarvis.companion.data.TodosLogic
import org.json.JSONObject
import java.time.LocalDate
import java.time.LocalDateTime

/**
 * Todos as project lists: a chip row (All, each project with its open count, No project), one add field on the list
 * (a natural-language line, sent to `/todos/quick`; on a project list it adds to that project), ticks, and a detail row
 * per todo (tap its text) for priority, repeat, project, due date and reminder.
 */
@Composable
fun TodosSheet(c: ToolSheetsController, onDismiss: () -> Unit) {
    val ui by c.todos.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { c.refreshTodos() }
    var text by rememberSaveable { mutableStateOf("") }
    var editing by rememberSaveable { mutableStateOf<Int?>(null) }
    val rows = TodosLogic.forFilter(ui.items, ui.filter)
    val project = TodosLogic.projectOf(ui.filter)
    ToolSheetFrame(stringResource(R.string.tool_todos_name), onDismiss) {
        AsOfMarker(ui.asOf, ui.stale)
        ui.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
        ProjectChips(ui, c::setFilter)
        OutlinedTextField(
            text, { text = it }, Modifier.fillMaxWidth().padding(top = 10.dp),
            placeholder = { Text(stringResource(if (project != null) R.string.ts_todos_hint_in else R.string.ts_todos_hint, project.orEmpty()), color = Jarvis.TextMuted) },
            supportingText = { Text(stringResource(R.string.ts_todos_quick_help), color = Jarvis.TextMuted) },
            singleLine = true,
            trailingIcon = {
                Pill(stringResource(R.string.ts_todos_add), Modifier.padding(end = 6.dp), strong = true, enabled = TodosLogic.canAdd(text)) {
                    c.addTodo(text)
                    text = ""
                }
            },
        )
        if (ui.loaded && rows.isEmpty()) {
            Text(stringResource(R.string.ts_todos_empty), Modifier.padding(top = 8.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
        }
        rows.forEach { t ->
            TodoLine(t, open = editing == t.id, onTick = { c.tick(t.id) }, onDelete = { c.deleteTodo(t.id) }, onToggle = { editing = if (editing == t.id) null else t.id })
            if (editing == t.id) TodoEditor(t, ui, onEdit = { c.editTodo(t.id, it) })
        }
    }
}

@Composable
private fun ProjectChips(ui: TodosUi, onPick: (TodoFilter) -> Unit) {
    val projects = TodosLogic.projects(ui.items)
    val none = TodosLogic.noneOpen(ui.items)
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Pill(stringResource(R.string.ts_todos_all, ui.items.size), strong = ui.filter == TodoFilter.All) { onPick(TodoFilter.All) }
        projects.forEach { (name, n) ->
            Pill("$name · $n", strong = (ui.filter as? TodoFilter.Project)?.name.equals(name, ignoreCase = true)) { onPick(TodoFilter.Project(name)) }
        }
        if (none > 0 && projects.isNotEmpty()) Pill(stringResource(R.string.ts_todos_no_project, none), strong = ui.filter == TodoFilter.NoProject) { onPick(TodoFilter.NoProject) }
    }
}

/** The small priority marker: nothing for none, a muted dot for low, an accent dot for normal, a warning dot for high. */
@Composable
internal fun TodoPriorityDot(priority: String) {
    val colour: Color = when (priority) {
        "high" -> Jarvis.Warn
        "normal" -> Jarvis.Accent
        "low" -> Jarvis.TextMuted
        else -> return
    }
    Box(Modifier.padding(end = 6.dp).size(8.dp).background(colour, CircleShape))
}

@Composable
private fun TodoLine(t: TodoRow, open: Boolean, onTick: () -> Unit, onDelete: () -> Unit, onToggle: () -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked = false, onCheckedChange = { onTick() })
        TodoPriorityDot(t.priority)
        Column(Modifier.weight(1f).clickable(onClick = onToggle)) {
            Text(t.text, color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium, maxLines = if (open) 6 else 2, overflow = TextOverflow.Ellipsis)
            if (TodosLogic.hasMeta(t)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    t.due?.let {
                        Text(
                            TodosLogic.dueLabel(it) + if (t.overdue) " · " + stringResource(R.string.ts_todo_overdue) else "",
                            color = if (t.overdue) Jarvis.Warn else Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall,
                        )
                    }
                    if (t.repeat != "none") {
                        Icon(Icons.Default.Refresh, stringResource(R.string.ts_todo_repeat), Modifier.size(13.dp), tint = Jarvis.TextMuted)
                        Text(repeatLabel(t.repeat), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                    }
                    t.remindAt?.let {
                        Icon(Icons.Default.Notifications, stringResource(R.string.ts_todo_remind), Modifier.size(13.dp), tint = Jarvis.TextMuted)
                        Text(TodosLogic.dueLabel(it), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                    }
                    t.project?.let { Text("#$it", color = Jarvis.Accent, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis) }
                }
            }
        }
        IconButton(onClick = onDelete) { Icon(Icons.Default.Close, stringResource(R.string.ts_todo_delete), tint = Jarvis.TextMuted) }
    }
}

@Composable
private fun repeatLabel(r: String) = stringResource(
    when (r) {
        "daily" -> R.string.ts_repeat_daily
        "weekly" -> R.string.ts_repeat_weekly
        "monthly" -> R.string.ts_repeat_monthly
        "weekdays" -> R.string.ts_repeat_weekdays
        else -> R.string.ts_repeat_none
    },
)

@Composable
private fun priorityLabel(p: String) = stringResource(
    when (p) {
        "high" -> R.string.ts_prio_high
        "normal" -> R.string.ts_prio_normal
        "low" -> R.string.ts_prio_low
        else -> R.string.ts_prio_none
    },
)

/** Detail row of one todo: priority, repeat, project, due date, reminder. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun TodoEditor(t: TodoRow, ui: TodosUi, onEdit: (JSONObject) -> Unit) {
    var project by rememberSaveable(t.id) { mutableStateOf(t.project.orEmpty()) }
    var pickDate by remember { mutableStateOf(false) }
    var pickTime by remember { mutableStateOf(false) }
    if (pickDate) {
        val picker = rememberDatePickerState(initialSelectedDateMillis = (t.due?.take(10) ?: LocalDate.now().toString()).let { runCatching { LocalDate.parse(it).toEpochDay() * 86_400_000L }.getOrNull() })
        DatePickerDialog(
            onDismissRequest = { pickDate = false },
            confirmButton = {
                TextButton(onClick = {
                    picker.selectedDateMillis?.let { ms ->
                        onEdit(JSONObject().put("due", TodosLogic.dueAt(LocalDate.ofEpochDay(Math.floorDiv(ms, 86_400_000L)).toString(), TodosLogic.dueTime(t.due))))
                    }
                    pickDate = false
                }) { Text(stringResource(R.string.ok)) }
            },
            dismissButton = { TextButton(onClick = { pickDate = false }) { Text(stringResource(R.string.cancel)) } },
        ) { DatePicker(picker) }
    }
    if (pickTime && t.due != null) {
        val at = TodosLogic.dueTime(t.due)?.split(":")
        val picker = rememberTimePickerState(at?.getOrNull(0)?.toIntOrNull() ?: 9, at?.getOrNull(1)?.toIntOrNull() ?: 0, is24Hour = true)
        AlertDialog(
            onDismissRequest = { pickTime = false },
            confirmButton = {
                TextButton(onClick = { onEdit(JSONObject().put("due", TodosLogic.dueAt(t.due.take(10), TodosLogic.clock(picker.hour, picker.minute)))); pickTime = false }) { Text(stringResource(R.string.ok)) }
            },
            dismissButton = {
                Row {
                    if (TodosLogic.dueTime(t.due) != null) TextButton(onClick = { onEdit(JSONObject().put("due", t.due.take(10))); pickTime = false }) { Text(stringResource(R.string.ts_due_no_time)) }
                    TextButton(onClick = { pickTime = false }) { Text(stringResource(R.string.cancel)) }
                }
            },
            text = { TimePicker(picker) },
        )
    }
    Column(Modifier.fillMaxWidth().padding(start = 40.dp, bottom = 10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        EditRow(R.string.ts_todo_priority) {
            TodosLogic.LEVELS.forEach { p -> Pill(priorityLabel(p), strong = t.priority == p) { onEdit(JSONObject().put("priority", p)) } }
        }
        EditRow(R.string.ts_todo_repeat) {
            TodosLogic.REPEATS.forEach { r -> Pill(repeatLabel(r), strong = t.repeat == r) { onEdit(JSONObject().put("repeat", r)) } }
        }
        EditRow(R.string.ts_todo_due) {
            val today = LocalDate.now()
            listOf(R.string.ts_due_none, R.string.ts_due_today, R.string.ts_due_tomorrow, R.string.ts_due_week).forEachIndexed { i, label ->
                val value = TodosLogic.dueFor(i, today)
                Pill(stringResource(label), strong = t.due?.take(10) == value) { onEdit(JSONObject().put("due", value ?: JSONObject.NULL)) }
            }
            val presets = (1..3).map { TodosLogic.dueFor(it, today) }
            val custom = t.due != null && t.due.take(10) !in presets
            Pill(if (custom) TodosLogic.dueLabel(t.due!!) else stringResource(R.string.ts_due_pick), strong = custom) { pickDate = true }
            if (t.due != null) {
                val time = TodosLogic.dueTime(t.due)
                Pill(time ?: stringResource(R.string.ts_due_time), strong = time != null) { pickTime = true }
            }
        }
        EditRow(R.string.ts_todo_remind) {
            val now = LocalDateTime.now()
            listOf(R.string.ts_remind_none, R.string.ts_remind_hour, R.string.ts_remind_evening, R.string.ts_remind_morning).forEachIndexed { i, label ->
                val value = TodosLogic.remindFor(i, now)
                if (i == 0 || value != null) Pill(stringResource(label), strong = if (i == 0) t.remindAt == null else t.remindAt == value) { onEdit(JSONObject().put("remind_at", value ?: JSONObject.NULL)) }
            }
        }
        EditRow(R.string.ts_todo_project) {
            TodosLogic.projects(ui.items).forEach { (name, _) -> Pill(name, strong = t.project.equals(name, ignoreCase = true)) { project = name; onEdit(JSONObject().put("project", name)) } }
            Pill(stringResource(R.string.ts_todos_no_project_short), strong = t.project == null) { project = ""; onEdit(JSONObject().put("project", JSONObject.NULL)) }
        }
        OutlinedTextField(
            project, { project = it }, Modifier.fillMaxWidth(), singleLine = true,
            placeholder = { Text(stringResource(R.string.ts_todo_project_new), color = Jarvis.TextMuted) },
            trailingIcon = {
                Pill(stringResource(R.string.ts_todo_save), Modifier.padding(end = 6.dp), enabled = project.isNotBlank() && !project.trim().equals(t.project, ignoreCase = false)) {
                    onEdit(JSONObject().put("project", project.trim()))
                }
            },
        )
    }
}

@Composable
private fun EditRow(label: Int, content: @Composable () -> Unit) {
    Column {
        Text(stringResource(label), color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall)
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) { content() }
    }
}
