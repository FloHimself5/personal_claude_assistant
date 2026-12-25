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
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.SwipeToDismissBox
import androidx.compose.material3.SwipeToDismissBoxValue
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.material3.rememberSwipeToDismissBoxState
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.DateRange
import androidx.compose.material3.TimePicker
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SnackbarHostState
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
    var snoozing by remember { mutableStateOf<Pair<TodoRow, Boolean>?>(null) } // todo, true = reschedule (slipped) / false = snooze
    var inboxOpen by rememberSaveable { mutableStateOf(false) }
    var slippedOpen by rememberSaveable { mutableStateOf(false) }
    val (rows, slipped) = TodosLogic.split(TodosLogic.forFilter(ui.items, ui.filter))
    val project = TodosLogic.projectOf(ui.filter)
    val snackbar = remember { SnackbarHostState() }
    UndoBar(c.undo, snackbar) { res, _ -> res.getString(R.string.ts_todo_deleted) }
    ToolSheetFrame(stringResource(R.string.tool_todos_name), onDismiss, snackbar) {
        AsOfMarker(ui.asOf, ui.stale)
        ui.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
        if (ui.inbox.isNotEmpty()) {
            Pill(stringResource(R.string.ts_todos_confirm, ui.inbox.size), Modifier.padding(bottom = 8.dp), strong = true) { inboxOpen = true }
        }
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
        if (ui.loaded && rows.isEmpty() && slipped.isEmpty()) {
            Text(stringResource(R.string.ts_todos_empty), Modifier.padding(top = 8.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
        }
        rows.forEach { t ->
            SwipeTodo(t, onDone = { c.tick(t.id) }, onSnooze = { snoozing = t to false }) {
                TodoLine(t, open = editing == t.id, onTick = { c.tick(t.id) }, onDelete = { c.deleteTodo(t.id) }, onToggle = { editing = if (editing == t.id) null else t.id })
            }
            if (editing == t.id) TodoEditor(t, ui, onEdit = { c.editTodo(t.id, it) })
        }
        if (slipped.isNotEmpty()) {
            Text(
                (if (slippedOpen) "▾ " else "▸ ") + stringResource(R.string.ts_todos_slipped, slipped.size),
                Modifier.fillMaxWidth().clickable { slippedOpen = !slippedOpen }.padding(top = 14.dp, bottom = 4.dp),
                color = Jarvis.TextMuted, style = MaterialTheme.typography.titleSmall,
            )
            if (slippedOpen) slipped.forEach { t ->
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(t.text, color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        t.due?.let { Text(TodosLogic.dueLabel(it), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) }
                    }
                    TextButton(onClick = { snoozing = t to true }) { Text(stringResource(R.string.ts_todo_reschedule)) }
                    TextButton(onClick = { c.archive(t.id) }) { Text(stringResource(R.string.ts_todo_archive)) }
                }
            }
        }
    }
    snoozing?.let { (t, resched) ->
        WhenSheet(
            stringResource(if (resched) R.string.ts_reschedule_title else R.string.ts_snooze_title), t.text,
            onPick = { date -> if (resched) c.reschedule(t.id, date ?: "someday") else if (date != null) c.snooze(t.id, date) else c.reschedule(t.id, "someday"); snoozing = null },
            onDismiss = { snoozing = null },
        )
    }
    if (inboxOpen && ui.inbox.isNotEmpty()) InboxSheet(ui.inbox, onAccept = { c.acceptInbox(it) }, onDrop = { c.dropInbox(it) }) { inboxOpen = false }
    else if (inboxOpen) inboxOpen = false
}

/** Swipe right = done, swipe left = snooze sheet; the row always snaps back (the list update moves it away). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SwipeTodo(t: TodoRow, onDone: () -> Unit, onSnooze: () -> Unit, content: @Composable () -> Unit) {
    val state = rememberSwipeToDismissBoxState(confirmValueChange = {
        when (it) {
            SwipeToDismissBoxValue.StartToEnd -> onDone()
            SwipeToDismissBoxValue.EndToStart -> onSnooze()
            else -> Unit
        }
        false
    })
    SwipeToDismissBox(state, backgroundContent = {
        val toDone = state.dismissDirection == SwipeToDismissBoxValue.StartToEnd
        Box(Modifier.fillMaxSize().padding(horizontal = 16.dp), contentAlignment = if (toDone) Alignment.CenterStart else Alignment.CenterEnd) {
            if (toDone) Icon(Icons.Default.Check, stringResource(R.string.ts_todos_add), tint = Jarvis.Accent)
            else Icon(Icons.Default.DateRange, stringResource(R.string.ts_snooze_title), tint = Jarvis.TextMuted)
        }
    }) { Box(Modifier.background(Jarvis.Panel)) { content() } }
}

/** Bottom sheet: Tomorrow / Next week / Pick date / Someday. [onPick] gets a "yyyy-MM-dd" date, or null for Someday. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun WhenSheet(title: String, text: String, onPick: (String?) -> Unit, onDismiss: () -> Unit) {
    var pickDate by remember { mutableStateOf(false) }
    val today = LocalDate.now()
    if (pickDate) {
        val picker = rememberDatePickerState(initialSelectedDateMillis = today.plusDays(1).toEpochDay() * 86_400_000L)
        DatePickerDialog(
            onDismissRequest = { pickDate = false },
            confirmButton = {
                TextButton(onClick = { picker.selectedDateMillis?.let { onPick(LocalDate.ofEpochDay(Math.floorDiv(it, 86_400_000L)).toString()) }; pickDate = false }) { Text(stringResource(R.string.ok)) }
            },
            dismissButton = { TextButton(onClick = { pickDate = false }) { Text(stringResource(R.string.cancel)) } },
        ) { DatePicker(picker) }
    }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true), containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 16.dp).navigationBarsPadding(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
            Text(text, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Pill(stringResource(R.string.ts_snooze_tomorrow)) { onPick(TodosLogic.snoozeDate(0, today)) }
                Pill(stringResource(R.string.ts_snooze_next_week)) { onPick(TodosLogic.snoozeDate(1, today)) }
                Pill(stringResource(R.string.ts_snooze_pick)) { pickDate = true }
                Pill(stringResource(R.string.ts_snooze_someday)) { onPick(null) }
            }
        }
    }
}

/** "To confirm": automation items with accept / drop each. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun InboxSheet(items: List<TodoRow>, onAccept: (Int) -> Unit, onDrop: (Int) -> Unit, onDismiss: () -> Unit) {
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true), containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 16.dp).navigationBarsPadding(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(R.string.ts_todos_confirm, items.size), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
            items.forEach { t ->
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(t.text, color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium, maxLines = 3, overflow = TextOverflow.Ellipsis)
                        t.due?.let { Text(TodosLogic.dueLabel(it), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) }
                    }
                    TextButton(onClick = { onAccept(t.id) }) { Text(stringResource(R.string.ts_todos_accept)) }
                    TextButton(onClick = { onDrop(t.id) }) { Text(stringResource(R.string.ts_todos_drop)) }
                }
            }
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
