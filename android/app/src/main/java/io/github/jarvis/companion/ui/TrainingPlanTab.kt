package io.github.jarvis.companion.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.PlanItem
import io.github.jarvis.companion.data.PlanLogic
import io.github.jarvis.companion.data.PlanRule
import io.github.jarvis.companion.data.PlanSet
import io.github.jarvis.companion.data.WoTemplate
import io.github.jarvis.companion.data.WorkoutLogic
import kotlinx.coroutines.delay

/** Plan: the list of workout types, a type's exercises, and the set editor of one exercise. Edits go through the outbox. */
@Composable
fun TrainingPlanTab(training: TrainingController) {
    val ui by training.state.collectAsStateWithLifecycle()
    var typeId by rememberSaveable { mutableStateOf<Int?>(null) }
    var exId by rememberSaveable { mutableStateOf<Int?>(null) }
    val types = ui.state?.templates.orEmpty().filter { !it.archived }
    val type = typeId?.let { id -> types.firstOrNull { it.id == id } }
    BackHandler(typeId != null) { if (exId != null) exId = null else typeId = null }
    val item = exId?.let { e -> type?.plan?.firstOrNull { it.exerciseId == e } }
    when {
        type != null && item != null -> SetEditor(training, type, item) { exId = null }
        type != null -> TypeDetail(training, type, onOpen = { exId = it }, onBack = { typeId = null })
        else -> TypeList(training, types, onOpen = { typeId = it })
    }
}

@Composable
private fun TypeList(training: TrainingController, types: List<WoTemplate>, onOpen: (Int) -> Unit) {
    val de = isDe()
    var creating by remember { mutableStateOf(false) }
    Text(stringResource(R.string.ui_tr_plan_hint), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
    GlassCard(Modifier.fillMaxWidth(), padding = 4.dp) {
        types.forEach { t -> TypeRow(t, de, onClick = { onOpen(t.id) }) }
        if (types.isEmpty()) Text(stringResource(R.string.ui_tr_no_types), Modifier.padding(12.dp), color = Jarvis.TextMuted)
    }
    Pill(stringResource(R.string.ui_tr_new_type), strong = true) { creating = true }
    if (creating) {
        var name by remember { mutableStateOf("") }
        AlertDialog(
            onDismissRequest = { creating = false },
            title = { Text(stringResource(R.string.ui_tr_new_type_title)) },
            text = { OutlinedTextField(name, { name = it }, singleLine = true, label = { Text(stringResource(R.string.ui_tr_type_name)) }) },
            confirmButton = { TextButton(onClick = { training.createType(name); creating = false }, enabled = name.isNotBlank()) { Text(stringResource(R.string.ui_tr_create)) } },
            dismissButton = { TextButton(onClick = { creating = false }) { Text(stringResource(R.string.ui_wo_cancel)) } },
        )
    }
}

@Composable
private fun TypeDetail(training: TrainingController, type: WoTemplate, onOpen: (Int) -> Unit, onBack: () -> Unit) {
    val ui by training.state.collectAsStateWithLifecycle()
    val de = isDe()
    val unit = ui.unit
    var menu by remember { mutableStateOf(false) }
    var renaming by remember { mutableStateOf(false) }
    var picker by remember { mutableStateOf(false) }
    val warm = stringResource(R.string.ui_tr_warm_short)
    val body = stringResource(R.string.ui_tr_bodyweight)
    Row(verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.ui_tr_back)) }
        Column(Modifier.weight(1f)) {
            Text(type.name, style = MaterialTheme.typography.titleLarge)
            Text(pluralStringResource(R.plurals.ui_tr_exercises_n, type.plan.size, type.plan.size) + " · " + lastDoneText(type), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        }
        Box {
            IconButton(onClick = { menu = true }) { Icon(Icons.Default.MoreVert, stringResource(R.string.ui_wo_more)) }
            DropdownMenu(menu, { menu = false }, containerColor = Jarvis.Panel) {
                DropdownMenuItem({ Text(stringResource(R.string.ui_tr_rename)) }, { menu = false; renaming = true })
                DropdownMenuItem({ Text(stringResource(R.string.ui_tr_archive)) }, { menu = false; training.editType(type, archived = true); onBack() })
            }
        }
    }
    if (type.id < 0) Text(stringResource(R.string.ui_tr_pending_edit), color = Jarvis.Warn, style = MaterialTheme.typography.labelSmall)
    if (type.plan.isEmpty()) Text(stringResource(R.string.ui_tr_no_exercises), color = Jarvis.TextMuted)
    type.plan.forEachIndexed { i, item ->
        val ex = ui.exercises.firstOrNull { it.id == item.exerciseId }
        val linked = item.superset != null && (type.plan.getOrNull(i - 1)?.superset == item.superset || type.plan.getOrNull(i + 1)?.superset == item.superset)
        Row(Modifier.fillMaxWidth()) {
            if (linked) Box(Modifier.width(4.dp).height(64.dp).background(Jarvis.Accent, Jarvis.Pill))
            GlassCard(Modifier.weight(1f).padding(start = if (linked) 6.dp else 0.dp), padding = 10.dp, onClick = { onOpen(item.exerciseId) }) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(ex?.name(de) ?: "#${item.exerciseId}", style = MaterialTheme.typography.titleSmall)
                        Text(PlanLogic.shortSets(item.sets, unit, warm, body), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium.copy(fontFeatureSettings = "tnum"))
                    }
                    RuleChip(PlanLogic.ruleChip(item.rule, unit) ?: stringResource(R.string.ui_tr_fixed), ruleTone(item.rule.kind))
                    Column {
                        IconButton(onClick = { training.editType(type, items = PlanLogic.move(type.plan, i, i - 1)) }, Modifier.width(36.dp).height(30.dp), enabled = i > 0) { Icon(Icons.Default.KeyboardArrowUp, stringResource(R.string.ui_tr_move_up)) }
                        IconButton(onClick = { training.editType(type, items = PlanLogic.move(type.plan, i, i + 1)) }, Modifier.width(36.dp).height(30.dp), enabled = i < type.plan.lastIndex) { Icon(Icons.Default.KeyboardArrowDown, stringResource(R.string.ui_tr_move_down)) }
                    }
                }
            }
        }
    }
    Pill(stringResource(R.string.ui_tr_add_exercise)) { picker = true }
    var note by remember(type.id) { mutableStateOf(type.note) }
    LaunchedEffect(note) { if (note != type.note) { delay(700); training.editType(type, note = note) } }
    OutlinedTextField(note, { note = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_tr_note)) }, minLines = 1, maxLines = 4)
    if (ui.active == null && type.plan.isNotEmpty()) Button(onClick = { training.start(type.id) }, Modifier.fillMaxWidth().height(56.dp)) { Text(stringResource(R.string.ui_wo_start_named, type.name)) }
    if (renaming) {
        var name by remember { mutableStateOf(type.name) }
        AlertDialog(
            onDismissRequest = { renaming = false },
            title = { Text(stringResource(R.string.ui_tr_rename)) },
            text = { OutlinedTextField(name, { name = it }, singleLine = true, label = { Text(stringResource(R.string.ui_tr_type_name)) }) },
            confirmButton = { TextButton(onClick = { training.editType(type, name = name); renaming = false }, enabled = name.isNotBlank()) { Text(stringResource(R.string.ui_tr_save)) } },
            dismissButton = { TextButton(onClick = { renaming = false }) { Text(stringResource(R.string.ui_wo_cancel)) } },
        )
    }
    if (picker) {
        ExercisePicker(
            ui.exercises.filter { e -> type.plan.none { it.exerciseId == e.id } }, de,
            onPick = { id ->
                picker = false
                val kind = ui.exercises.firstOrNull { it.id == id }?.kind ?: "weight"
                val sets = if (kind == "time") List(3) { PlanSet("working", null, null, 30) } else List(3) { PlanSet("working", 8, null) }
                training.editType(type, items = type.plan + PlanItem(id, sets))
            },
            onCustom = { n, k, m, e -> picker = false; training.addCustomExercise(n, k, m, e) },
        ) { picker = false }
    }
}

/** The set editor of one exercise of a type: sets (all equal or one row each), progression rule, rest, note, superset. */
@Composable
private fun SetEditor(training: TrainingController, type: WoTemplate, item: PlanItem, onBack: () -> Unit) {
    val ui by training.state.collectAsStateWithLifecycle()
    val de = isDe()
    val unit = ui.unit
    val ex = ui.exercises.firstOrNull { it.id == item.exerciseId }
    val kind = ex?.kind ?: "weight"
    val timed = kind == "time"
    val showKg = kind == "weight"
    val index = type.plan.indexOfFirst { it.exerciseId == item.exerciseId }
    fun put(next: PlanItem) = training.editType(type, items = type.plan.map { if (it.exerciseId == next.exerciseId) next else it })
    fun sets(next: List<PlanSet>) = put(item.copy(sets = next))
    var allEqual by remember(item.exerciseId) { mutableStateOf(PlanLogic.uniform(item.sets)) }
    val working = PlanLogic.working(item.sets)
    val ref = working.firstOrNull() ?: PlanSet("working", 8, null)

    Row(verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.ui_tr_back)) }
        Text(ex?.name(de) ?: "#${item.exerciseId}", Modifier.weight(1f), style = MaterialTheme.typography.titleLarge)
    }
    if (!timed) Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        listOf(3 to 8, 5 to 5, 4 to 10).forEach { (n, r) -> Pill("$n × $r") { sets(PlanLogic.pattern(item.sets, n, r)); allEqual = true } }
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(stringResource(R.string.ui_tr_all_equal), Modifier.weight(1f))
        Switch(allEqual, { on ->
            allEqual = on
            if (on && !PlanLogic.uniform(item.sets)) sets(PlanLogic.uniformSets(item.sets, working.size, ref.reps, ref.weightKg, ref.seconds))
        })
    }
    // sets
    if (allEqual) {
        GlassCard(Modifier.fillMaxWidth(), padding = 10.dp) {
            Stepper(working.size.toString(), stringResource(R.string.ui_tr_sets), { if (working.size > 1) sets(PlanLogic.uniformSets(item.sets, working.size - 1, ref.reps, ref.weightKg, ref.seconds)) }, { sets(PlanLogic.uniformSets(item.sets, working.size + 1, ref.reps, ref.weightKg, ref.seconds)) })
            Box(Modifier.height(8.dp))
            if (timed) {
                Stepper(ref.seconds?.toString().orEmpty(), stringResource(R.string.ui_tr_secs), { sets(PlanLogic.applyToWorking(item.sets, seconds = WorkoutLogic.stepSeconds(ref.seconds, -1).coerceAtLeast(15))) }, { sets(PlanLogic.applyToWorking(item.sets, seconds = WorkoutLogic.stepSeconds(ref.seconds, 1))) })
            } else {
                Stepper(ref.reps?.toString().orEmpty(), stringResource(R.string.ui_tr_reps), { sets(PlanLogic.applyToWorking(item.sets, reps = WorkoutLogic.stepReps(ref.reps, -1).coerceAtLeast(1))) }, { sets(PlanLogic.applyToWorking(item.sets, reps = WorkoutLogic.stepReps(ref.reps, 1))) },
                    onType = { s -> s.toIntOrNull()?.takeIf { it > 0 }?.let { sets(PlanLogic.applyToWorking(item.sets, reps = it)) } })
            }
            if (showKg) {
                Box(Modifier.height(8.dp))
                KgStepper(ref.weightKg, unit, { kg -> sets(PlanLogic.applyToWorking(item.sets, kg = kg)) })
            }
        }
    } else {
        item.sets.forEachIndexed { i, s ->
            GlassCard(Modifier.fillMaxWidth(), padding = 8.dp) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(if (s.type == "working") "${i + 1 - item.sets.take(i).count { it.type != "working" }}" else s.type.take(1).uppercase(), Modifier.width(26.dp), color = Jarvis.TextMuted)
                    Box(Modifier.weight(1f)) {
                        if (timed) Stepper(s.seconds?.toString().orEmpty(), "s", { sets(item.sets.mapIndexed { j, x -> if (j == i) x.copy(seconds = WorkoutLogic.stepSeconds(x.seconds, -1).coerceAtLeast(15)) else x }) }, { sets(item.sets.mapIndexed { j, x -> if (j == i) x.copy(seconds = WorkoutLogic.stepSeconds(x.seconds, 1)) else x }) }, size = 44.dp)
                        else Stepper(s.reps?.toString().orEmpty(), stringResource(R.string.ui_tr_reps), { sets(item.sets.mapIndexed { j, x -> if (j == i) x.copy(reps = WorkoutLogic.stepReps(x.reps, -1).coerceAtLeast(1)) else x }) }, { sets(item.sets.mapIndexed { j, x -> if (j == i) x.copy(reps = WorkoutLogic.stepReps(x.reps, 1)) else x }) }, size = 44.dp)
                    }
                    if (showKg) Box(Modifier.weight(1f).padding(start = 6.dp)) { KgStepper(s.weightKg, unit, { kg -> sets(item.sets.mapIndexed { j, x -> if (j == i) x.copy(weightKg = kg) else x }) }, size = 44.dp) }
                    if (item.sets.size > 1) IconButton(onClick = { sets(item.sets.filterIndexed { j, _ -> j != i }) }) { Icon(Icons.Default.Delete, stringResource(R.string.ui_tr_remove_set), tint = Jarvis.TextMuted) }
                }
            }
        }
        Pill(stringResource(R.string.ui_tr_add_set)) { sets(PlanLogic.addWorking(item.sets)) }
    }
    RuleSection(item.rule, unit, ref, !timed) { r -> put(item.copy(rule = r)) }
    // rest
    val defaultRest = ui.state?.restSeconds ?: PlanLogic.DEFAULT_REST
    MonoLabel(stringResource(R.string.ui_tr_rest), Modifier.padding(top = 6.dp))
    Stepper(
        item.restS?.let { WorkoutLogic.clock(it) } ?: (WorkoutLogic.clock(defaultRest)), if (item.restS == null) stringResource(R.string.ui_tr_rest_default) else "",
        { put(item.copy(restS = ((item.restS ?: defaultRest) - 15).coerceAtLeast(15))) }, { put(item.copy(restS = (item.restS ?: defaultRest) + 15)) },
    )
    // note + superset + remove
    var note by remember(item.exerciseId) { mutableStateOf(item.note) }
    LaunchedEffect(note) { if (note != item.note) { delay(700); put(item.copy(note = note)) } }
    OutlinedTextField(note, { note = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_tr_note)) }, minLines = 1, maxLines = 3)
    if (index >= 0 && (item.superset != null || index < type.plan.lastIndex)) {
        Pill(stringResource(if (item.superset != null) R.string.ui_tr_superset_unlink else R.string.ui_tr_superset_link)) { training.editType(type, items = PlanLogic.toggleSuperset(type.plan, index)) }
    }
    TextButton(onClick = { training.editType(type, items = type.plan.filter { it.exerciseId != item.exerciseId }); onBack() }) { Text(stringResource(R.string.ui_tr_remove_exercise), color = Jarvis.Warn) }
}

@Composable
private fun KgStepper(kg: Double?, unit: String, onChange: (Double) -> Unit, size: androidx.compose.ui.unit.Dp = 56.dp) {
    Stepper(
        WorkoutLogic.weightField(kg, unit), unit, { onChange(WorkoutLogic.stepWeight(kg, unit, -1)) }, { onChange(WorkoutLogic.stepWeight(kg, unit, 1)) },
        onType = { s -> s.replace(',', '.').toDoubleOrNull()?.let { onChange(WorkoutLogic.toKg(it, unit)) } }, size = size,
    )
}

/** Progression: Fixed | Linear | Double, step chips, rep range, deload. */
@Composable
private fun RuleSection(rule: PlanRule, unit: String, ref: PlanSet, repsBased: Boolean, onChange: (PlanRule) -> Unit) {
    val kinds = listOf("none", "linear", "double")
    MonoLabel(stringResource(R.string.ui_tr_progression), Modifier.padding(top = 6.dp))
    SegmentedControl(
        listOf(stringResource(R.string.ui_tr_rule_none), stringResource(R.string.ui_tr_rule_linear), stringResource(R.string.ui_tr_rule_double)),
        kinds.indexOf(rule.kind).coerceAtLeast(0),
    ) { i ->
        val k = kinds[i]
        val lo = rule.repMin ?: ref.reps ?: 8
        onChange(rule.copy(kind = k, repMin = if (k == "double") lo else rule.repMin, repMax = if (k == "double") (rule.repMax ?: (lo + 4)) else rule.repMax))
    }
    val step = WorkoutLogic.fmtWeight(rule.stepKg, unit)
    Text(
        when (rule.kind) {
            "linear" -> stringResource(R.string.ui_tr_rule_linear_hint, step, rule.deloadAfter, rule.deloadPct)
            "double" -> stringResource(R.string.ui_tr_rule_double_hint, step)
            else -> stringResource(R.string.ui_tr_rule_none_hint)
        },
        color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall,
    )
    if (rule.kind != "none") {
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(R.string.ui_tr_step), color = Jarvis.TextMuted, modifier = Modifier.padding(end = 4.dp))
            PlanLogic.STEPS.forEach { st -> Pill(WorkoutLogic.fmtWeight(st, unit), strong = rule.stepKg == st) { onChange(rule.copy(stepKg = st)) } }
        }
    }
    if (rule.kind == "double" && repsBased) {
        val lo = rule.repMin ?: 8
        val hi = rule.repMax ?: (lo + 4)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Box(Modifier.weight(1f)) { Stepper(lo.toString(), stringResource(R.string.ui_tr_rep_min), { onChange(rule.copy(repMin = (lo - 1).coerceAtLeast(1))) }, { onChange(rule.copy(repMin = (lo + 1).coerceAtMost(hi), repMax = hi)) }, size = 44.dp) }
            Box(Modifier.weight(1f)) { Stepper(hi.toString(), stringResource(R.string.ui_tr_rep_max), { onChange(rule.copy(repMax = (hi - 1).coerceAtLeast(lo))) }, { onChange(rule.copy(repMax = hi + 1)) }, size = 44.dp) }
        }
    }
    if (rule.kind == "linear") {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Box(Modifier.weight(1f)) { Stepper(rule.deloadAfter.toString(), stringResource(R.string.ui_tr_deload_after) + " " + stringResource(R.string.ui_tr_misses), { onChange(rule.copy(deloadAfter = (rule.deloadAfter - 1).coerceAtLeast(1))) }, { onChange(rule.copy(deloadAfter = (rule.deloadAfter + 1).coerceAtMost(9))) }, size = 44.dp) }
            Box(Modifier.weight(1f)) { Stepper("${rule.deloadPct} %", stringResource(R.string.ui_tr_deload_pct), { onChange(rule.copy(deloadPct = (rule.deloadPct - 5).coerceAtLeast(5))) }, { onChange(rule.copy(deloadPct = (rule.deloadPct + 5).coerceAtMost(30))) }, size = 44.dp) }
        }
    }
}
