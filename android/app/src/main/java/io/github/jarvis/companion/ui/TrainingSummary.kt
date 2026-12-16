package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.PlanLogic
import io.github.jarvis.companion.data.WoProposal
import io.github.jarvis.companion.data.WoSummary
import io.github.jarvis.companion.data.WorkoutLogic

/**
 * Finish summary: duration, sets, volume, PRs and the server's weight proposals for next time as a pre-ticked list.
 * "Apply" writes the ticked ones into the type; skipping leaves the plan unchanged.
 */
@Composable
internal fun FinishedDialog(s: WoSummary, unit: String, training: TrainingController) {
    val de = isDe()
    var name by remember(s.id) { mutableStateOf(s.title) }
    val key = s.proposals.map { it.exerciseId to it.applied }
    var sel by remember(s.id, key) { mutableStateOf(PlanLogic.initialSelection(s.proposals)) }
    val open = s.proposals.filter { !it.applied }
    val warm = stringResource(R.string.ui_tr_warm_short)
    val body = stringResource(R.string.ui_tr_bodyweight)
    AlertDialog(
        onDismissRequest = training::closeFinished,
        title = { Text(stringResource(R.string.ui_tr_summary_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.ui_wo_summary, s.minutes, pluralStringResource(R.plurals.ui_wo_sets, s.sets, s.sets), WorkoutLogic.fmtVolume(s.volume, unit)))
                if (s.prs > 0) Text("◆ " + stringResource(R.string.ui_wo_prs, s.prs), color = androidx.compose.ui.graphics.Color(0xFFF0A030))
                if (s.templateId != null && s.id < 0) Text(stringResource(R.string.ui_tr_waiting_proposals), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                if (s.proposals.isNotEmpty()) {
                    MonoLabel(stringResource(R.string.ui_tr_next_time), Modifier.padding(top = 4.dp))
                    s.proposals.forEach { p ->
                        ProposalRow(p, unit, de, warm, body, checked = p.exerciseId in sel && !p.applied, enabled = !p.applied) { sel = PlanLogic.toggle(sel, p.exerciseId) }
                    }
                }
                if (s.templateId == null) OutlinedTextField(name, { name = it }, singleLine = true, label = { Text(stringResource(R.string.ui_wo_template_name)) })
            }
        },
        confirmButton = {
            if (open.isNotEmpty()) {
                Button(onClick = { training.applyProposals(s, sel); training.closeFinished() }, enabled = sel.isNotEmpty()) { Text(stringResource(R.string.ui_tr_apply_n, sel.size)) }
            } else TextButton(onClick = training::closeFinished) { Text(stringResource(R.string.ui_wo_done)) }
        },
        dismissButton = {
            if (open.isNotEmpty()) TextButton(onClick = training::closeFinished) { Text(stringResource(R.string.ui_tr_skip)) }
            else if (s.templateId == null) TextButton(onClick = { training.saveTemplate(s.id, name) }) { Text(stringResource(R.string.ui_wo_save_template)) }
        },
    )
}

@Composable
private fun ProposalRow(p: WoProposal, unit: String, de: Boolean, warm: String, body: String, checked: Boolean, enabled: Boolean, onToggle: () -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked, { onToggle() }, enabled = enabled)
        Column(Modifier.weight(1f)) {
            Text(p.name(de), style = MaterialTheme.typography.titleSmall)
            Text(
                PlanLogic.shortSets(p.current, unit, warm, body) + "  →  " + PlanLogic.shortSets(p.next, unit, warm, body),
                color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall.copy(fontFeatureSettings = "tnum"),
            )
            if (p.reason.isNotBlank()) Text(p.reason, color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall)
        }
        val (text, tone) = when (p.action) {
            "increase" -> stringResource(R.string.ui_tr_prop_increase) to RuleTone.OK
            "deload" -> stringResource(R.string.ui_tr_prop_deload) to RuleTone.WARN
            "reps" -> stringResource(R.string.ui_tr_prop_reps) to RuleTone.ACCENT
            else -> stringResource(R.string.ui_tr_prop_miss) to RuleTone.MUTED
        }
        RuleChip(if (p.applied) stringResource(R.string.ui_tr_prop_applied) else text, if (p.applied) RuleTone.MUTED else tone)
    }
}
