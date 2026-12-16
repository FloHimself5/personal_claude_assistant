package io.github.jarvis.companion.ui

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Draft
import io.github.jarvis.companion.data.PlanLogic
import io.github.jarvis.companion.data.RunLogic
import io.github.jarvis.companion.data.RunRow
import io.github.jarvis.companion.data.WoSet
import io.github.jarvis.companion.data.WorkoutLogic
import io.github.jarvis.companion.voice.SpeechInput
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private val PR_ORANGE = androidx.compose.ui.graphics.Color(0xFFF0A030)

/** "8", "45 s", "400 m" for the amount cell of a row. */
internal fun amountText(d: Draft?): String = when {
    d == null -> ""
    d.reps != null -> d.reps.toString()
    d.seconds != null -> "${d.seconds} s"
    d.metres != null -> WorkoutLogic.rowText(Draft(metres = d.metres), "kg")
    else -> ""
}

/**
 * The running workout as ONE scrolling list: every exercise a card with its set table (planned target, previous value of the same type,
 * one tap on the check logs the row). Tap a value to edit it inline, "+ set" adds a row, supersets are grouped, the rest timer runs on top.
 */
@Composable
fun ActiveWorkoutDialog(training: TrainingController, onClose: () -> Unit) {
    val ui by training.state.collectAsStateWithLifecycle()
    val w = ui.active ?: return
    val de = isDe()
    val ctx = LocalContext.current
    var picker by remember { mutableStateOf(false) }
    var confirmDiscard by remember { mutableStateOf(false) }
    var confirmEmpty by remember { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    var listening by remember { mutableStateOf<Int?>(null) }
    var partial by remember { mutableStateOf("") }
    var nowMs by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(Unit) {
        while (true) {
            nowMs = System.currentTimeMillis()
            delay(1000)
        }
    }
    val speech = remember {
        SpeechInput(
            ctx,
            onPartial = { partial = it },
            onResult = { text -> listening?.let { training.voice(it, text) }; listening = null; partial = "" },
            onError = { listening = null; partial = "" },
        )
    }
    DisposableEffect(Unit) { onDispose { speech.stop() } }
    var micFor by remember { mutableStateOf<Int?>(null) }
    val askMic = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        val ex = micFor
        if (ok && ex != null) { listening = ex; speech.start() }
    }
    fun mic(exerciseId: Int) {
        if (listening == exerciseId) { speech.stop(); listening = null; return }
        if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            listening = exerciseId
            partial = ""
            speech.start()
        } else { micFor = exerciseId; askMic.launch(Manifest.permission.RECORD_AUDIO) }
    }

    val local = remember(ui.active, ui.extra, ui.order) { training.localWorkout() }
    val rows: Map<Int, List<RunRow>> = remember(local, ui.extra) { local?.let { l -> ui.order.associateWith { training.rowsOf(l, it) } }.orEmpty() }
    // the exercise holding the next open row = "current": the list scrolls there, the mic logs into it
    val current = ui.order.firstOrNull { id -> rows[id]?.any { it.done == null } == true } ?: ui.order.lastOrNull()
    val listState = rememberLazyListState()
    val reduced = LocalReducedMotion.current
    LaunchedEffect(current) {
        val i = ui.order.indexOf(current)
        if (i >= 0) { if (reduced) listState.scrollToItem(i) else listState.animateScrollToItem(i) }
    }
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    val groups = RunLogic.groups(ui.order, ui.plan)
    val (doneRows, allRows) = RunLogic.progress(rows.values)

    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Column(Modifier.fillMaxSize().background(Jarvis.BgBottom)) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = onClose) { Icon(Icons.Default.Close, stringResource(R.string.ui_wo_minimize)) }
                Column(Modifier.weight(1f)) {
                    Text(w.title.ifBlank { stringResource(R.string.ui_wo_untitled) }, style = MaterialTheme.typography.titleMedium)
                    val sets = pluralStringResource(R.plurals.ui_wo_sets, w.sets, w.sets)
                    Text(listOfNotNull(WorkoutLogic.elapsed(w.startedAt, nowMs), sets, if (allRows > 0) "$doneRows/$allRows" else null).joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                    if (ui.pending > 0) Text(stringResource(R.string.ui_wo_offline_sync), style = MaterialTheme.typography.labelSmall, color = Jarvis.Warn)
                }
                Button(onClick = { if (w.sets == 0) confirmEmpty = true else { training.finish(); onClose() } }) { Text(stringResource(R.string.ui_wo_finish)) }
                Box {
                    IconButton(onClick = { menu = true }) { Icon(Icons.Default.MoreVert, stringResource(R.string.ui_wo_more)) }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, containerColor = Jarvis.Panel) {
                        DropdownMenuItem(text = { Text(stringResource(R.string.ui_wo_discard)) }, onClick = { menu = false; confirmDiscard = true })
                    }
                }
            }
            ui.restEndMs?.let { end ->
                val left = WorkoutLogic.restLeft(end, nowMs)
                Row(Modifier.fillMaxWidth().background(Jarvis.Accent.copy(alpha = 0.16f)).padding(horizontal = 16.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(R.string.ui_wo_resting) + "  " + WorkoutLogic.clock(left), style = MaterialTheme.typography.titleLarge.copy(fontFeatureSettings = "tnum"), color = Jarvis.Accent, modifier = Modifier.weight(1f))
                    TextButton(onClick = { training.startRest(left + 30) }) { Text(stringResource(R.string.ui_wo_rest_more)) }
                    TextButton(onClick = training::stopRest) { Text(stringResource(R.string.ui_wo_rest_skip)) }
                }
            }
            if (listening != null) {
                Text(partial.ifBlank { stringResource(R.string.ui_wo_listening) }, Modifier.fillMaxWidth().background(Jarvis.Surface).padding(12.dp), color = Jarvis.Accent)
            }
            // jump bar
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                ui.order.forEachIndexed { i, id ->
                    val nm = ui.exercises.firstOrNull { it.id == id }?.name(de) ?: "#$id"
                    val n = rows[id]?.count { it.done != null } ?: 0
                    val total = rows[id]?.size ?: 0
                    Pill(if (total > 0) "$nm · $n/$total" else nm, strong = id == current) { scope.launch { listState.animateScrollToItem(i) } }
                }
                Pill("+ " + stringResource(R.string.ui_wo_add_exercise)) { picker = true }
            }
            Box(Modifier.weight(1f).fillMaxWidth()) {
                if (ui.order.isEmpty()) Text(stringResource(R.string.ui_wo_add_exercise), Modifier.padding(16.dp), color = Jarvis.TextMuted)
                LazyColumn(Modifier.fillMaxSize().padding(horizontal = 12.dp), state = listState, verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    itemsIndexed(ui.order, key = { _, id -> id }) { _, exId ->
                        val ex = ui.exercises.firstOrNull { it.id == exId }
                        val group = groups.firstOrNull { exId in it }
                        val inSuperset = ui.plan[exId]?.superset != null && (group?.size ?: 1) > 1
                        Row(Modifier.fillMaxWidth()) {
                            if (inSuperset) Box(Modifier.width(4.dp).height(120.dp).background(Jarvis.Accent, Jarvis.Pill))
                            Box(Modifier.weight(1f).padding(start = if (inSuperset) 6.dp else 0.dp)) {
                                ExerciseTable(
                                    training = training, exId = exId, name = ex?.name(de) ?: "#$exId", kind = ex?.kind ?: "weight",
                                    rows = rows[exId].orEmpty(), unit = ui.unit, superset = inSuperset,
                                    isCurrent = exId == current, planNote = ui.plan[exId]?.note.orEmpty(), note = ui.notes[exId].orEmpty(),
                                    ruleChip = ui.plan[exId]?.let { PlanLogic.ruleChip(it.rule, ui.unit) }, ruleKind = ui.plan[exId]?.rule?.kind ?: "none",
                                    drafts = ui.drafts, doneEmpty = rows[exId].orEmpty().none { it.done != null },
                                    carry = local?.sets?.lastOrNull { it.exerciseId == exId && !it.warmup }?.draft(),
                                )
                            }
                        }
                    }
                    item { Spacer(Modifier.height(96.dp)) }
                }
                current?.let { exId ->
                    FloatingActionButton(onClick = { mic(exId) }, Modifier.align(Alignment.BottomEnd).padding(16.dp), containerColor = if (listening != null) Jarvis.Accent else Jarvis.SurfaceStrong) {
                        Icon(painterResource(R.drawable.ic_mic), stringResource(R.string.ui_wo_mic), tint = if (listening != null) Jarvis.OnAccent else Jarvis.Text)
                    }
                }
            }
            ui.snack?.let { s ->
                Row(Modifier.fillMaxWidth().background(Jarvis.Panel).padding(horizontal = 16.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(s.message, Modifier.weight(1f), color = if (s.message.contains('◆')) PR_ORANGE else Jarvis.Text)
                    if (s.undoSetIds.isNotEmpty()) TextButton(onClick = { training.undo(s.undoSetIds) }) { Text(stringResource(R.string.ui_wo_cancel)) }
                    IconButton(onClick = training::dismissSnack) { Icon(Icons.Default.Close, null, Modifier.size(16.dp)) }
                }
                LaunchedEffect(s.nonce) { delay(6000); training.dismissSnack() }
            }
        }
        if (picker) ExercisePicker(ui.exercises, de, onPick = { training.addExercise(it); picker = false }, onCustom = { n, k, m, eq -> training.addCustomExercise(n, k, m, eq); picker = false }) { picker = false }
        if (confirmDiscard) {
            AlertDialog(
                onDismissRequest = { confirmDiscard = false },
                confirmButton = { TextButton(onClick = { confirmDiscard = false; training.discard(); onClose() }) { Text(stringResource(R.string.ui_wo_discard)) } },
                dismissButton = { TextButton(onClick = { confirmDiscard = false }) { Text(stringResource(R.string.ui_wo_cancel)) } },
                text = { Text(stringResource(R.string.ui_wo_discard)) },
            )
        }
        if (confirmEmpty) {
            AlertDialog(
                onDismissRequest = { confirmEmpty = false },
                confirmButton = { TextButton(onClick = { confirmEmpty = false; training.discard(); onClose() }) { Text(stringResource(R.string.ui_wo_discard)) } },
                dismissButton = { TextButton(onClick = { confirmEmpty = false }) { Text(stringResource(R.string.ui_wo_keep_going)) } },
                text = { Text(stringResource(R.string.ui_wo_finish_empty)) },
            )
        }
        ui.history?.let { ExerciseHistoryDialog(it, ui.historyRange, ui.metric, ui.unit, training) }
    }
}

/** One exercise: header (name, rule chip, chart), the set table and "+ set". */
@Composable
private fun ExerciseTable(
    training: TrainingController,
    exId: Int,
    name: String,
    kind: String,
    rows: List<RunRow>,
    unit: String,
    superset: Boolean,
    isCurrent: Boolean,
    planNote: String,
    note: String,
    ruleChip: String?,
    ruleKind: String,
    drafts: Map<String, Draft>,
    doneEmpty: Boolean,
    carry: Draft?,
) {
    var editing by remember(exId) { mutableStateOf<Int?>(null) }
    var noteText by remember(exId) { mutableStateOf(note) }
    var showNote by remember(exId) { mutableStateOf(note.isNotBlank()) }
    var menu by remember { mutableStateOf(false) }
    LaunchedEffect(noteText) { if (noteText != note) { delay(600); training.setNote(exId, noteText) } }
    val showKg = kind == "weight"
    GlassCard(Modifier.fillMaxWidth(), padding = 10.dp, border = if (isCurrent) Jarvis.Accent.copy(alpha = 0.5f) else Jarvis.BorderSoft) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                if (superset) MonoLabel(stringResource(R.string.ui_tr_superset), color = Jarvis.Accent)
                Text(name, style = MaterialTheme.typography.titleMedium)
            }
            if (ruleChip != null) RuleChip(ruleChip, ruleTone(ruleKind))
            IconButton(onClick = { training.openHistory(exId) }) { Icon(painterResource(R.drawable.ic_wo_chart), stringResource(R.string.ui_wo_chart), tint = Jarvis.TextMuted) }
            Box {
                IconButton(onClick = { menu = true }) { Icon(Icons.Default.MoreVert, stringResource(R.string.ui_wo_more), tint = Jarvis.TextMuted) }
                DropdownMenu(menu, { menu = false }, containerColor = Jarvis.Panel) {
                    DropdownMenuItem({ Text(stringResource(R.string.ui_tr_note)) }, { menu = false; showNote = true })
                    if (doneEmpty) DropdownMenuItem({ Text(stringResource(R.string.ui_tr_remove_exercise)) }, { menu = false; training.removePlanned(exId) })
                }
            }
        }
        if (planNote.isNotBlank()) Text(planNote, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        if (showNote) OutlinedTextField(noteText, { noteText = it }, Modifier.fillMaxWidth().padding(vertical = 4.dp), label = { Text(stringResource(R.string.ui_tr_note)) }, minLines = 1, maxLines = 3)
        Row(Modifier.fillMaxWidth().padding(start = 10.dp, end = 6.dp, top = 6.dp, bottom = 2.dp)) {
            val h = MaterialTheme.typography.labelSmall
            Text("#", Modifier.width(30.dp), color = Jarvis.TextMuted, style = h)
            Text(stringResource(R.string.ui_tr_previous), Modifier.weight(1.2f), color = Jarvis.TextMuted, style = h)
            if (showKg) Text(unit, Modifier.weight(1f), color = Jarvis.TextMuted, style = h)
            Text(stringResource(if (kind == "time") R.string.ui_tr_secs else R.string.ui_tr_reps), Modifier.weight(1f), color = Jarvis.TextMuted, style = h)
            Spacer(Modifier.width(48.dp))
        }
        var firstOpenSeen = false
        rows.forEach { row ->
            val doneSet: WoSet? = row.done
            val draft: Draft = doneSet?.let(WorkoutLogic::draftOf) ?: drafts["$exId:${row.index}"] ?: RunLogic.tickDraft(row, carry)
            val state = when {
                doneSet != null -> SetRowState.DONE
                !firstOpenSeen && isCurrent -> SetRowState.CURRENT
                else -> SetRowState.PLAN
            }
            if (doneSet == null) firstOpenSeen = true
            val ordinal = rows.take(row.index + 1).count { !it.warmup }
            Box(Modifier.padding(top = 6.dp)) {
                SetRow(
                    label = if (row.warmup) "W" else ordinal.toString(),
                    previous = row.previous?.let { p -> listOfNotNull(if (showKg && (p.weightKg ?: 0.0) > 0) WorkoutLogic.weightField(p.weightKg, unit) else null, amountText(p).ifBlank { null }).joinToString(" × ") }.orEmpty(),
                    kg = WorkoutLogic.weightField(draft.weightKg, unit).takeIf { (draft.weightKg ?: 0.0) > 0 }.orEmpty(),
                    reps = amountText(draft),
                    state = state, showKg = showKg, pr = doneSet?.pr?.isNotEmpty() == true,
                    onCheck = { if (doneSet != null) training.deleteSet(doneSet.id) else training.tickRow(exId, row.index) },
                    onEdit = { editing = if (editing == row.index) null else row.index },
                    editor = if (editing == row.index) {
                        {
                            RowEditor(kind, unit, draft) { d -> if (doneSet != null) training.editSet(doneSet.id, d) else training.setRowDraft(exId, row.index, d) }
                        }
                    } else null,
                )
            }
        }
        Pill(stringResource(R.string.ui_tr_add_set), Modifier.padding(top = 8.dp)) { training.addSetRow(exId) }
    }
}

/** The inline editor under a row: kg and reps (or seconds) steppers. */
@Composable
private fun RowEditor(kind: String, unit: String, d: Draft, onChange: (Draft) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        if (kind == "weight") Box(Modifier.weight(1f)) {
            Stepper(
                WorkoutLogic.weightField(d.weightKg, unit), unit, { onChange(d.copy(weightKg = WorkoutLogic.stepWeight(d.weightKg, unit, -1))) }, { onChange(d.copy(weightKg = WorkoutLogic.stepWeight(d.weightKg, unit, 1))) },
                onType = { s -> s.replace(',', '.').toDoubleOrNull()?.let { onChange(d.copy(weightKg = WorkoutLogic.toKg(it, unit))) } }, size = 44.dp,
            )
        }
        val secs = kind == "time" || (d.seconds != null && d.reps == null)
        Box(Modifier.weight(1f)) {
            Stepper(
                (if (secs) d.seconds else d.reps)?.toString().orEmpty(), if (secs) "s" else "×",
                { onChange(if (secs) d.copy(seconds = WorkoutLogic.stepSeconds(d.seconds, -1)) else d.copy(reps = WorkoutLogic.stepReps(d.reps, -1))) },
                { onChange(if (secs) d.copy(seconds = WorkoutLogic.stepSeconds(d.seconds, 1)) else d.copy(reps = WorkoutLogic.stepReps(d.reps, 1))) },
                onType = { s -> s.toIntOrNull()?.let { v -> onChange(if (secs) d.copy(seconds = v) else d.copy(reps = v)) } }, size = 44.dp,
            )
        }
    }
}
