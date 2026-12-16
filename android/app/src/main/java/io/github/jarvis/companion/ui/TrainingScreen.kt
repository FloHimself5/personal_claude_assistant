package io.github.jarvis.companion.ui

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.ChartMetric
import io.github.jarvis.companion.data.Draft
import io.github.jarvis.companion.data.SetLine
import io.github.jarvis.companion.data.WoBlock
import io.github.jarvis.companion.data.WoHistory
import io.github.jarvis.companion.data.WoSummary
import io.github.jarvis.companion.data.WorkoutLogic
import io.github.jarvis.companion.voice.SpeechInput
import kotlinx.coroutines.delay

private val PR_COLOR = Color(0xFFF0A030)

@Composable
internal fun isDe(): Boolean = AppLocale.current(LocalContext.current).startsWith("de")

/** The Training part of More → Health: this week, start/continue, templates, weekly chart, recent workouts. */
@Composable
fun TrainingSection(training: TrainingController) {
    val ui by training.state.collectAsStateWithLifecycle()
    val de = isDe()
    LaunchedEffect(Unit) { training.refresh() }
    var showActive by remember { mutableStateOf(false) }
    val st = ui.state
    val unit = ui.unit
    val active = ui.active
    val next = WorkoutLogic.nextTemplate(st?.templates.orEmpty(), ui.list)
    var seg by rememberSaveable { mutableIntStateOf(0) }
    // Top: what to do now (continue the running workout, or the next template with one Start button).
    GlassCard(Modifier.fillMaxWidth()) {
        if (active != null) {
            Text(active.title.ifBlank { stringResource(R.string.ui_wo_untitled) }, style = MaterialTheme.typography.titleMedium)
            Text(stringResource(R.string.ui_wo_running, active.startedAt.drop(11).take(5), androidx.compose.ui.res.pluralStringResource(R.plurals.ui_wo_sets, active.sets, active.sets)), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            Button(onClick = { showActive = true }, Modifier.fillMaxWidth().padding(top = 10.dp)) { Text(stringResource(R.string.ui_wo_continue)) }
        } else {
            if (next != null) {
                MonoLabel(stringResource(R.string.ui_wo_next_up))
                Text(next.name, style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(top = 2.dp))
                Text(next.exercises(de).joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 2)
            }
            Button(onClick = { if (next != null) training.start(next.id) else training.start(); showActive = true }, Modifier.fillMaxWidth().padding(top = 10.dp)) {
                Text(if (next != null) stringResource(R.string.ui_wo_start_named, next.name) else stringResource(R.string.ui_wo_start))
            }
            if (next != null) TextButton(onClick = { training.start(); showActive = true }, Modifier.fillMaxWidth()) { Text(stringResource(R.string.ui_wo_start_empty)) }
        }
        val w = st?.week
        Text(
            if (w == null || w.sessions == 0) stringResource(R.string.ui_wo_week_none)
            else stringResource(R.string.ui_wo_week, androidx.compose.ui.res.pluralStringResource(R.plurals.ui_wo_sessions, w.sessions, w.sessions), androidx.compose.ui.res.pluralStringResource(R.plurals.ui_wo_sets, w.sets, w.sets), WorkoutLogic.fmtVolume(w.volume, unit)),
            Modifier.padding(top = 10.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall,
        )
    }
    if (!showActive) ui.snack?.let { s ->
        Text(s.message, Modifier.padding(top = 8.dp), color = if (s.message.contains('◆')) PR_COLOR else Jarvis.Accent, style = MaterialTheme.typography.bodySmall)
        LaunchedEffect(s.nonce) { delay(6000); training.dismissSnack() }
    }
    if (active == null && (st?.templates?.size ?: 0) > 1) {
        MonoLabel(stringResource(R.string.ui_wo_templates), Modifier.padding(top = 14.dp, bottom = 6.dp))
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            st?.templates.orEmpty().forEach { t ->
                GlassCard(Modifier.widthIn(min = 140.dp, max = 220.dp), padding = 10.dp, onClick = { training.start(t.id); showActive = true }) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(t.name, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f), maxLines = 1)
                        Icon(Icons.Default.Close, stringResource(R.string.ui_wo_cancel), Modifier.size(16.dp).clickable { training.deleteTemplate(t.id) }, tint = Jarvis.TextMuted)
                    }
                    Text(t.exercises(de).joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 2)
                }
            }
        }
    }
    TrainingHistory(training)
    TrainingDialogs(training, showActive) { showActive = false }
}

/** History: List / Charts / Records (the Verlauf tab). */
@Composable
fun TrainingHistory(training: TrainingController) {
    val ui by training.state.collectAsStateWithLifecycle()
    val de = isDe()
    val unit = ui.unit
    val st = ui.state
    val active = ui.active
    var seg by rememberSaveable { mutableIntStateOf(0) }
    Box(Modifier.padding(top = 14.dp)) {
        Segmented(listOf(stringResource(R.string.ui_wo_seg_list), stringResource(R.string.ui_wo_seg_charts), stringResource(R.string.ui_wo_seg_records)), seg) { seg = it }
    }
    when (seg) {
        0 -> {
            if (ui.list.isEmpty()) Text(stringResource(R.string.ui_wo_none_yet), Modifier.padding(top = 8.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            ui.list.filter { it.id != active?.id }.take(10).forEach { WorkoutListRow(it, de, unit, training) }
        }
        1 -> {
            if (ui.weeks.any { it.sessions > 0 }) {
                MonoLabel(stringResource(R.string.ui_wo_weekly), Modifier.padding(top = 12.dp, bottom = 6.dp))
                RangePills(ui.weeksRange, training::setWeeksRange)
                WeekChart(ui.weeks)
            } else Text(stringResource(R.string.ui_wo_no_data), Modifier.padding(top = 8.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        }
        else -> {
            st?.week?.prs.orEmpty().forEach { Text("◆ $it", Modifier.padding(top = 8.dp), color = PR_COLOR, style = MaterialTheme.typography.bodySmall) }
            val recs = WorkoutLogic.recordSessions(ui.list)
            if (recs.isEmpty() && st?.week?.prs.isNullOrEmpty()) Text(stringResource(R.string.ui_wo_records_none), Modifier.padding(top = 8.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            recs.forEach { WorkoutListRow(it, de, unit, training) }
        }
    }

}

/** The dialogs of the Training section: running workout, finished summary, workout detail, exercise history. */
@Composable
fun TrainingDialogs(training: TrainingController, showActive: Boolean, onCloseActive: () -> Unit) {
    val ui by training.state.collectAsStateWithLifecycle()
    val unit = ui.unit
    if (showActive && ui.active != null) ActiveWorkoutDialog(training, onCloseActive)
    ui.finished?.let { FinishedDialog(it, unit, training) }
    ui.detail?.let { WorkoutDetailDialog(it, unit, training) }
    if (!showActive) ui.history?.let { ExerciseHistoryDialog(it, ui.historyRange, ui.metric, unit, training) }
}

@Composable
internal fun WorkoutListRow(w: io.github.jarvis.companion.data.WoListItem, de: Boolean, unit: String, training: TrainingController) {
    ClearListItem(
        modifier = Modifier.clickable { training.openWorkout(w.id) },
        headlineContent = { Text((if (w.pr) "◆ " else "") + w.title.ifBlank { stringResource(R.string.ui_wo_untitled) } + " · " + w.startedAt.take(10)) },
        supportingContent = {
            Text(
                (if (de) w.exercisesDe else w.exercisesEn).joinToString(", ") + "\n" +
                    stringResource(R.string.ui_wo_summary, w.minutes, androidx.compose.ui.res.pluralStringResource(R.plurals.ui_wo_sets, w.sets, w.sets), WorkoutLogic.fmtVolume(w.volume, unit)),
                maxLines = 3,
            )
        },
    )
}

/** Unit and partner-share rows; they live on the Sync tab, next to the Health Connect write-back. */
@Composable
fun TrainingSettingsRows(training: TrainingController) {
    val ui by training.state.collectAsStateWithLifecycle()
    Row(Modifier.padding(top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) { Text(stringResource(R.string.ui_wo_unit)) }
        listOf("kg", "lb").forEach { u -> Pill(u, Modifier.padding(start = 6.dp), strong = ui.unit == u) { training.setPrefs(unit = u) } }
    }
    Row(Modifier.padding(top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(stringResource(R.string.ui_wo_share))
            Text(stringResource(R.string.ui_wo_share_hint), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        }
        Switch(checked = ui.state?.sharePartner == true, onCheckedChange = { training.setPrefs(sharePartner = it) })
    }
}

/** "Write workouts to Health Connect": asks for the write permission when switched on; off = nothing is written. */
@Composable
fun HcWriteRow() {
    val ctx = LocalContext.current
    if (remember { io.github.jarvis.companion.health.HealthAccess.client(ctx) } == null) return
    var on by remember { mutableStateOf(io.github.jarvis.companion.health.WorkoutWriter.enabled(ctx)) }
    var granted by remember { mutableStateOf(false) }
    LaunchedEffect(on) { granted = io.github.jarvis.companion.health.WorkoutWriter.granted(ctx) }
    val ask = rememberLauncherForActivityResult(androidx.health.connect.client.PermissionController.createRequestPermissionResultContract()) { got ->
        val ok = io.github.jarvis.companion.health.WorkoutWriter.PERMISSION in got
        granted = ok
        on = ok
        io.github.jarvis.companion.health.WorkoutWriter.setEnabled(ctx, ok)
    }
    Row(Modifier.padding(top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(stringResource(R.string.ui_wo_hc_write))
            Text(stringResource(R.string.ui_wo_hc_write_hint), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        }
        Switch(checked = on && granted, onCheckedChange = { want ->
            if (!want) { on = false; io.github.jarvis.companion.health.WorkoutWriter.setEnabled(ctx, false) }
            else if (granted) { on = true; io.github.jarvis.companion.health.WorkoutWriter.setEnabled(ctx, true) }
            else ask.launch(setOf(io.github.jarvis.companion.health.WorkoutWriter.PERMISSION))
        })
    }
}

@Composable
internal fun RangePills(selected: String, onPick: (String) -> Unit) {
    val ranges = listOf("4w" to R.string.ui_wo_range_4w, "3m" to R.string.ui_wo_range_3m, "1y" to R.string.ui_wo_range_1y, "all" to R.string.ui_wo_range_all)
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        ranges.forEach { (k, res) -> Pill(stringResource(res), strong = selected == k) { onPick(k) } }
    }
}

/** Sessions per week as bars, volume per week as a line over them. */
@Composable
internal fun WeekChart(weeks: List<io.github.jarvis.companion.data.WoWeek>) {
    val (bars, line) = WorkoutLogic.weekBars(weeks)
    val accent = Jarvis.Accent
    val muted = Jarvis.TextMuted
    Canvas(Modifier.fillMaxWidth().height(110.dp).padding(top = 8.dp)) {
        if (bars.isEmpty()) return@Canvas
        val slot = size.width / bars.size
        val bw = (slot * 0.6f).coerceAtMost(18.dp.toPx())
        bars.forEachIndexed { i, b ->
            val h = (size.height - 4) * b
            drawRect(accent.copy(alpha = 0.55f), Offset(i * slot + (slot - bw) / 2, size.height - h), androidx.compose.ui.geometry.Size(bw, h))
        }
        val p = Path()
        line.forEachIndexed { i, v ->
            val x = i * slot + slot / 2
            val y = size.height - (size.height - 4) * v
            if (i == 0) p.moveTo(x, y) else p.lineTo(x, y)
        }
        drawPath(p, muted, style = Stroke(2.dp.toPx(), cap = StrokeCap.Round))
    }
}

@Composable
internal fun ExercisePicker(
    all: List<io.github.jarvis.companion.data.WoExercise>,
    de: Boolean,
    onPick: (Int) -> Unit,
    onCustom: (String, String, String, String) -> Unit,
    onDismiss: () -> Unit,
) {
    var q by remember { mutableStateOf("") }
    var kind by remember { mutableStateOf("weight") }
    var muscle by remember { mutableStateOf("") }
    var equipment by remember { mutableStateOf("") }
    val norm = q.trim().lowercase()
    val hits = all.filter { norm.isEmpty() || it.nameEn.lowercase().contains(norm) || it.nameDe.lowercase().contains(norm) || it.key.contains(norm.replace(' ', '_')) }
        .sortedBy { it.name(de) }
    Dialog(onDismissRequest = onDismiss) {
        Column(Modifier.fillMaxWidth().height(520.dp).clip(Jarvis.Card).background(Jarvis.Panel).padding(12.dp)) {
            OutlinedTextField(q, { q = it }, Modifier.fillMaxWidth(), singleLine = true, placeholder = { Text(stringResource(R.string.ui_wo_search)) })
            LazyColumn(Modifier.weight(1f)) {
                items(hits, key = { it.id }) { e ->
                    ClearListItem(modifier = Modifier.clickable { onPick(e.id) }, headlineContent = { Text(e.name(de)) }, supportingContent = { Text(exerciseSubtitle(e, de), color = Jarvis.TextMuted) })
                }
                if (q.isNotBlank() && hits.none { it.name(de).equals(q.trim(), ignoreCase = true) }) {
                    item {
                        ChipRow {
                            WO_KINDS.forEach { (k, r) -> Pill(stringResource(r), strong = kind == k) { kind = k } }
                        }
                        Text(stringResource(R.string.ui_wo_muscle), color = Jarvis.TextMuted, modifier = Modifier.padding(top = 6.dp))
                        ChipRow {
                            WO_MUSCLES.forEach { (k, r) -> Pill(stringResource(r), strong = muscle == k) { muscle = if (muscle == k) "" else k } }
                        }
                        Text(stringResource(R.string.ui_wo_equipment), color = Jarvis.TextMuted, modifier = Modifier.padding(top = 6.dp))
                        ChipRow {
                            WO_EQUIPMENT.forEach { (k, r) -> Pill(stringResource(r), strong = equipment == k) { equipment = if (equipment == k) "" else k } }
                        }
                        TextButton(onClick = { onCustom(q.trim(), kind, muscle, equipment) }) { Text(stringResource(R.string.ui_wo_custom_add, q.trim())) }
                    }
                }
            }
        }
    }
}

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun ChipRow(content: @Composable () -> Unit) {
    androidx.compose.foundation.layout.FlowRow(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) { content() }
}

private val WO_KINDS = listOf("weight" to R.string.ui_wo_kind_weight, "bodyweight" to R.string.ui_wo_kind_bodyweight, "time" to R.string.ui_wo_kind_time, "distance" to R.string.ui_wo_kind_distance)
private val WO_MUSCLES = listOf(
    "chest" to R.string.ui_wo_muscle_chest, "back" to R.string.ui_wo_muscle_back, "shoulders" to R.string.ui_wo_muscle_shoulders, "biceps" to R.string.ui_wo_muscle_biceps,
    "triceps" to R.string.ui_wo_muscle_triceps, "legs" to R.string.ui_wo_muscle_legs, "glutes" to R.string.ui_wo_muscle_glutes, "core" to R.string.ui_wo_muscle_core,
    "full_body" to R.string.ui_wo_muscle_full_body, "cardio" to R.string.ui_wo_muscle_cardio, "other" to R.string.ui_wo_other,
)
private val WO_EQUIPMENT = listOf(
    "barbell" to R.string.ui_wo_eq_barbell, "dumbbell" to R.string.ui_wo_eq_dumbbell, "machine" to R.string.ui_wo_eq_machine, "cable" to R.string.ui_wo_eq_cable,
    "bodyweight" to R.string.ui_wo_kind_bodyweight, "band" to R.string.ui_wo_eq_band, "kettlebell" to R.string.ui_wo_eq_kettlebell, "none" to R.string.ui_wo_eq_none, "other" to R.string.ui_wo_other,
)

@Composable
private fun exerciseSubtitle(e: io.github.jarvis.companion.data.WoExercise, de: Boolean): String {
    val tags = listOf(e.muscle to WO_MUSCLES, e.equipment to WO_EQUIPMENT).mapNotNull { (k, list) -> list.firstOrNull { it.first == k }?.let { stringResource(it.second) } }
    return (listOf(e.name(!de)) + tags).joinToString(" · ")
}

@Composable
internal fun FinishedDialog(s: WoSummary, unit: String, training: TrainingController) {
    var name by remember(s.id) { mutableStateOf(s.title) }
    AlertDialog(
        onDismissRequest = training::closeFinished,
        title = { Text(stringResource(R.string.ui_wo_saved_title)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.ui_wo_summary, s.minutes, androidx.compose.ui.res.pluralStringResource(R.plurals.ui_wo_sets, s.sets, s.sets), WorkoutLogic.fmtVolume(s.volume, unit)))
                if (s.prs > 0) Text("◆ " + stringResource(R.string.ui_wo_prs, s.prs), color = PR_COLOR)
                OutlinedTextField(name, { name = it }, singleLine = true, label = { Text(stringResource(R.string.ui_wo_template_name)) })
            }
        },
        confirmButton = { TextButton(onClick = training::closeFinished) { Text(stringResource(R.string.ui_wo_done)) } },
        dismissButton = { TextButton(onClick = { training.saveTemplate(s.id, name) }) { Text(stringResource(R.string.ui_wo_save_template)) } },
    )
}

@Composable
internal fun WorkoutDetailDialog(w: WoSummary, unit: String, training: TrainingController) {
    val de = isDe()
    var name by remember(w.id) { mutableStateOf(w.title) }
    Dialog(onDismissRequest = training::closeWorkout, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Column(Modifier.fillMaxSize().background(Jarvis.BgBottom).padding(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = training::closeWorkout) { Icon(Icons.Default.Close, stringResource(R.string.ui_wo_cancel)) }
                Column(Modifier.weight(1f)) {
                    Text(w.title.ifBlank { stringResource(R.string.ui_wo_untitled) } + " · " + w.startedAt.take(10), style = MaterialTheme.typography.titleMedium)
                    Text(stringResource(R.string.ui_wo_summary, w.minutes, androidx.compose.ui.res.pluralStringResource(R.plurals.ui_wo_sets, w.sets, w.sets), WorkoutLogic.fmtVolume(w.volume, unit)), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                }
            }
            LazyColumn(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                items(w.blocks, key = { it.exerciseId }) { b -> BlockCard(b, de, unit) { training.openHistory(b.exerciseId) } }
                item {
                    OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth().padding(top = 8.dp), singleLine = true, label = { Text(stringResource(R.string.ui_wo_template_name)) })
                    Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilledTonalButton(onClick = { training.saveTemplate(w.id, name) }) { Text(stringResource(R.string.ui_wo_save_template)) }
                        OutlinedButton(onClick = { training.deleteWorkout(w.id) }) { Text(stringResource(R.string.ui_wo_delete_workout)) }
                    }
                }
            }
        }
    }
}

@Composable
private fun BlockCard(b: WoBlock, de: Boolean, unit: String, onChart: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth(), padding = 12.dp, onClick = onChart) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(b.name(de), style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
            Icon(painterResource(R.drawable.ic_wo_chart), stringResource(R.string.ui_wo_chart), tint = Jarvis.TextMuted)
        }
        b.sets.forEachIndexed { i, s ->
            Row {
                Text("${i + 1}", Modifier.width(24.dp), color = Jarvis.TextMuted)
                Text(WorkoutLogic.rowText(WorkoutLogic.draftOf(s), unit) + (if (s.warmup) "  W" else ""), Modifier.weight(1f))
                if (s.pr.isNotEmpty()) Text("◆", color = PR_COLOR)
            }
        }
    }
}

/** Per exercise: metric chart with PR markers (◆), range picker, records and the past sessions. */
@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
internal fun ExerciseHistoryDialog(h: WoHistory, range: String, metric: ChartMetric, unit: String, training: TrainingController) {
    val de = isDe()
    ModalBottomSheet(onDismissRequest = training::closeHistory, containerColor = Jarvis.BgBottom) {
        Column(Modifier.fillMaxWidth().heightIn(max = 560.dp).padding(horizontal = 12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = training::closeHistory) { Icon(Icons.Default.Close, stringResource(R.string.ui_wo_cancel)) }
                Text(h.exercise.name(de), style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
            }
            Row(Modifier.horizontalScroll(rememberScrollState()).padding(vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                listOf(ChartMetric.WEIGHT to R.string.ui_wo_metric_weight, ChartMetric.E1RM to R.string.ui_wo_metric_e1rm, ChartMetric.VOLUME to R.string.ui_wo_metric_volume, ChartMetric.REPS to R.string.ui_wo_metric_reps)
                    .forEach { (m, r) -> Pill(stringResource(r), strong = metric == m) { training.setMetric(m) } }
            }
            RangePills(range) { training.openHistory(h.exercise.id, it) }
            val data = WorkoutLogic.chart(h.points, metric, unit)
            if (data.empty) Text(stringResource(R.string.ui_wo_no_data), Modifier.padding(16.dp), color = Jarvis.TextMuted)
            else ProgressChart(data, if (metric == ChartMetric.REPS) "" else " $unit")
            if (h.recordKg != null && h.recordE1rm != null) {
                Text(stringResource(R.string.ui_wo_record, WorkoutLogic.fmtWeight(h.recordKg, unit), WorkoutLogic.fmtWeight(h.recordE1rm, unit)), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            }
            MonoLabel(stringResource(R.string.ui_wo_history), Modifier.padding(top = 12.dp, bottom = 4.dp))
            LazyColumn(Modifier.weight(1f, fill = false)) {
                items(h.sessions, key = { it.workoutId }) { p ->
                    ClearListItem(
                        headlineContent = { Text((if (p.pr) "◆ " else "") + p.date) },
                        supportingContent = { Text(p.rows.joinToString("  ·  ") { WorkoutLogic.rowText(WorkoutLogic.draftOf(it), unit) + if (it.warmup) " W" else "" }) },
                    )
                }
            }
        }
    }
}

@Composable
private fun ProgressChart(d: io.github.jarvis.companion.data.ChartData, suffix: String) {
    val accent = Jarvis.Accent
    val grid = Jarvis.BorderSoft
    Column {
        Canvas(Modifier.fillMaxWidth().height(180.dp).padding(vertical = 8.dp)) {
            val pad = 8.dp.toPx()
            val w = size.width - 2 * pad
            val h = size.height - 2 * pad
            for (i in 0..3) drawLine(grid, Offset(pad, pad + h * i / 3f), Offset(pad + w, pad + h * i / 3f), 1f)
            val pts = d.xs.indices.map { Offset(pad + w * d.xs[it], pad + h * (1 - d.ys[it])) }
            if (pts.size > 1) {
                val p = Path()
                pts.forEachIndexed { i, o -> if (i == 0) p.moveTo(o.x, o.y) else p.lineTo(o.x, o.y) }
                drawPath(p, accent, style = Stroke(2.5.dp.toPx(), cap = StrokeCap.Round))
            }
            pts.forEachIndexed { i, o ->
                if (d.pr[i]) {
                    val r = 6.dp.toPx()
                    val dia = Path().apply { moveTo(o.x, o.y - r); lineTo(o.x + r, o.y); lineTo(o.x, o.y + r); lineTo(o.x - r, o.y); close() }
                    drawPath(dia, PR_COLOR)
                } else drawCircle(accent, 3.5.dp.toPx(), o)
            }
        }
        Row {
            Text(d.first, style = MaterialTheme.typography.labelSmall, color = Jarvis.TextMuted, modifier = Modifier.weight(1f))
            Text("%.0f–%.0f".format(java.util.Locale.ROOT, d.min, d.max) + suffix, style = MaterialTheme.typography.labelSmall, color = Jarvis.TextMuted)
            Spacer(Modifier.weight(1f))
            Text(d.last, style = MaterialTheme.typography.labelSmall, color = Jarvis.TextMuted)
        }
    }
}
