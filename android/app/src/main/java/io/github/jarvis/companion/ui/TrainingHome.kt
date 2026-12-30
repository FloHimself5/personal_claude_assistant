package io.github.jarvis.companion.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.TrainingHomeLogic
import io.github.jarvis.companion.data.WoTemplate
import io.github.jarvis.companion.data.WorkoutLogic
import kotlinx.coroutines.delay
import io.github.jarvis.companion.ui.kit.AlertDialog
import io.github.jarvis.companion.ui.kit.Button

/** The Training section: Today | Plan | History. Its own pinnable section; Health keeps a shortcut. */
@Composable
fun TrainingScreen(training: TrainingController) {
    val ui by training.state.collectAsStateWithLifecycle()
    var tab by rememberSaveable { mutableIntStateOf(0) }
    var showActive by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(Unit) { training.refresh() }
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp)) { // the page brings the side margins
        SegmentedControl(listOf(stringResource(R.string.ui_tr_tab_today), stringResource(R.string.ui_tr_tab_plan), stringResource(R.string.ui_tr_tab_history)), tab) { tab = it }
        AsOfMarker(ui.asOf, ui.stale, Modifier.padding(horizontal = 0.dp))
        when (tab) {
            0 -> TrainingToday(training, onStarted = { showActive = true }, onContinue = { showActive = true })
            1 -> TrainingPlanTab(training) { showActive = true }
            else -> TrainingHistory(training)
        }
    }
    TrainingDialogs(training, showActive) { showActive = false }
}

/** Heute: the suggested type with Start, other type / empty / repeat last, the week. */
@Composable
private fun TrainingToday(training: TrainingController, onStarted: () -> Unit, onContinue: () -> Unit) {
    val ui by training.state.collectAsStateWithLifecycle()
    val de = isDe()
    val unit = ui.unit
    val types = ui.state?.templates.orEmpty().filter { !it.archived }
    val active = ui.active
    val suggested = remember(types) { TrainingHomeLogic.suggest(types) }
    val last = remember(types) { TrainingHomeLogic.lastTrained(types) }
    var pick by remember { mutableStateOf(false) }
    GlassCard(Modifier.fillMaxWidth()) {
        if (active != null) {
            MonoLabel(stringResource(R.string.ui_wo_title))
            Text(active.title.ifBlank { stringResource(R.string.ui_wo_untitled) }, style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(top = 2.dp))
            Text(
                stringResource(R.string.ui_wo_running, active.startedAt.drop(11).take(5), pluralStringResource(R.plurals.ui_wo_sets, active.sets, active.sets)),
                color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall,
            )
            Button(onClick = onContinue, Modifier.fillMaxWidth().padding(top = 12.dp)) { Text(stringResource(R.string.ui_wo_continue)) }
        } else {
            if (suggested != null) {
                MonoLabel(stringResource(R.string.ui_tr_next))
                Text(suggested.name, style = MaterialTheme.typography.titleLarge, modifier = Modifier.padding(top = 2.dp))
                Text(suggested.exercises(de).joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 2)
                Text(lastDoneText(suggested), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            } else {
                Text(stringResource(R.string.ui_tr_no_types), style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted)
            }
            Button(
                onClick = { training.start(suggested?.id); onStarted() },
                Modifier.fillMaxWidth().padding(top = 12.dp).heightIn(min = 56.dp),
            ) { Text(if (suggested != null) stringResource(R.string.ui_wo_start_named, suggested.name) else stringResource(R.string.ui_wo_start)) }
            Row(Modifier.fillMaxWidth().padding(top = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                if (types.size > 1) Pill(stringResource(R.string.ui_tr_other)) { pick = true }
                if (suggested != null) Pill(stringResource(R.string.ui_tr_empty)) { training.start(); onStarted() }
                if (last != null) Pill(stringResource(R.string.ui_tr_repeat)) { training.start(last.id); onStarted() }
            }
        }
        val w = ui.state?.week
        Text(
            if (w == null || w.sessions == 0) stringResource(R.string.ui_wo_week_none)
            else stringResource(R.string.ui_wo_week, pluralStringResource(R.plurals.ui_wo_sessions, w.sessions, w.sessions), pluralStringResource(R.plurals.ui_wo_sets, w.sets, w.sets), WorkoutLogic.fmtVolume(w.volume, unit)),
            Modifier.padding(top = 12.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall,
        )
        w?.prs.orEmpty().forEach { Text("◆ $it", Modifier.padding(top = 2.dp), color = Jarvis.On, style = MaterialTheme.typography.bodySmall) }
    }
    ui.snack?.let { s ->
        Text(s.message, color = Jarvis.Accent, style = MaterialTheme.typography.bodySmall)
        LaunchedEffect(s.nonce) { delay(6000); training.dismissSnack() }
    }
    if (active == null && types.isNotEmpty()) {
        MonoLabel(stringResource(R.string.ui_wo_templates), Modifier.padding(top = 4.dp))
        types.forEach { t -> TypeRow(t, de, onClick = { training.start(t.id); onStarted() }) }
    }
    if (pick) {
        AlertDialog(
            onDismissRequest = { pick = false },
            title = { Text(stringResource(R.string.ui_tr_pick_title)) },
            text = { Column { types.forEach { t -> TypeRow(t, de, onClick = { pick = false; training.start(t.id); onStarted() }) } } },
            confirmButton = { TextButton(onClick = { pick = false }) { Text(stringResource(R.string.ui_wo_cancel)) } },
        )
    }
}

/** "last: 3 days ago" / "not done yet" for a type. */
@Composable
internal fun lastDoneText(t: WoTemplate): String {
    val days = TrainingHomeLogic.daysSince(t.lastDone, java.time.LocalDate.now())
    return stringResource(
        R.string.ui_tr_last_done,
        when (days) {
            null -> stringResource(R.string.ui_tr_never)
            0 -> stringResource(R.string.ui_tr_today)
            1 -> stringResource(R.string.ui_tr_yesterday)
            else -> pluralStringResource(R.plurals.ui_tr_days_ago, days, days)
        },
    )
}

/** One workout type as a list row: name, its exercises, when it was last done. */
@Composable
internal fun TypeRow(t: WoTemplate, de: Boolean, onClick: () -> Unit, trailing: (@Composable () -> Unit)? = null) {
    ClearListItem(
        modifier = Modifier.clickable(onClick = onClick),
        headlineContent = { Text(t.name) },
        supportingContent = { Text(t.exercises(de).joinToString(" · ") + "\n" + lastDoneText(t), maxLines = 3) },
        trailingContent = trailing,
    )
}
