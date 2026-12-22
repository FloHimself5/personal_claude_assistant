package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.CONTRACT_CATEGORIES
import io.github.jarvis.companion.data.CONTRACT_INTERVALS
import io.github.jarvis.companion.data.CONTRACT_RENEWALS
import io.github.jarvis.companion.data.ContractItem
import io.github.jarvis.companion.data.ContractsLogic
import io.github.jarvis.companion.data.MoneyFormat
import java.time.LocalDate

@androidx.annotation.StringRes
private fun intervalLabel(i: String) = when (i) {
    "weekly" -> R.string.ctr_interval_weekly
    "quarterly" -> R.string.ctr_interval_quarterly
    "yearly" -> R.string.ctr_interval_yearly
    else -> R.string.ctr_interval_monthly
}

@androidx.annotation.StringRes
private fun perLabel(i: String) = when (i) {
    "weekly" -> R.string.ctr_per_week
    "quarterly" -> R.string.ctr_per_quarter
    "yearly" -> R.string.ctr_per_year
    else -> R.string.ctr_per_month
}

@androidx.annotation.StringRes
private fun intentLabel(i: String) = when (i) {
    "cancel" -> R.string.ctr_intent_cancel
    "unused" -> R.string.ctr_intent_unused
    else -> R.string.ctr_intent_keep
}

private fun renewalLabel(r: String) = when (r) {
    "none" -> R.string.ctr_renewal_none
    "yearly" -> R.string.ctr_renewal_yearly
    else -> R.string.ctr_renewal_monthly
}

@Composable
private fun ContractError(message: String) = Text(
    stringResource(R.string.ctr_failed, message.ifBlank { stringResource(R.string.ctr_no_connection) }),
    Modifier.padding(vertical = 4.dp), color = Jarvis.Error, style = MaterialTheme.typography.bodyMedium,
)

/** The "Verträge & Abos" tab of Money: totals, suggestions (confirm first), then the contracts. */
fun LazyListScope.contractsSection(ui: ContractsUi, c: ContractsController, onAdd: () -> Unit) {
    item {
        GlassCard(Modifier.fillMaxWidth(), padding = 18.dp) {
            Text(stringResource(R.string.ctr_title), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
            OfflineNote(ui.offline, ui.asOf)
            ui.error?.let { ContractError(it) }
            if (!ui.loaded) {
                if (ui.loading) CircularProgressIndicator(Modifier.padding(top = 8.dp), color = Jarvis.Accent)
            } else if (ui.data.totals.isEmpty()) {
                Text(stringResource(R.string.ctr_none), Modifier.padding(top = 6.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            } else {
                ui.data.totals.forEach { t ->
                    Text(stringResource(R.string.ctr_total_month, MoneyFormat.cents(t.monthlyCents, t.currency)), Modifier.padding(top = 8.dp), style = Tnum.merge(MaterialTheme.typography.headlineSmall), color = Jarvis.Text)
                    Text(stringResource(R.string.ctr_total_year, MoneyFormat.cents(t.yearlyCents, t.currency)), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
                    Text(stringResource(R.string.ctr_by_category), Modifier.padding(top = 10.dp, bottom = 2.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.labelMedium)
                    t.byCategory.forEach { (cat, cents) ->
                        Row(Modifier.fillMaxWidth().padding(vertical = 2.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text(MoneyFormat.category(cat), color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium)
                            Text(MoneyFormat.cents(cents, t.currency), color = Jarvis.Text, style = Tnum.merge(MaterialTheme.typography.bodyMedium))
                        }
                    }
                }
            }
            ActionButton(stringResource(R.string.ctr_add), Modifier.fillMaxWidth().padding(top = 14.dp), filled = true, onClick = onAdd)
        }
    }
    if (ui.data.suggestions.isNotEmpty()) {
        item { Text(stringResource(R.string.ctr_suggestions), color = Jarvis.TextMuted, style = MaterialTheme.typography.labelLarge) }
        ui.data.suggestions.forEach { s ->
            item(key = "sug-" + s.key) {
                GlassCard(Modifier.fillMaxWidth(), padding = 14.dp, border = Jarvis.Border) {
                    Text(s.name, color = Jarvis.Text, style = MaterialTheme.typography.titleSmall)
                    Text(s.text, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                    Text(stringResource(perLabel(s.interval), MoneyFormat.cents(s.amountCents, s.currency)), color = Jarvis.Text, style = Tnum.merge(MaterialTheme.typography.bodyMedium))
                    Row(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        ActionButton(stringResource(R.string.ctr_suggest_skip), Modifier.weight(1f), filled = false) { c.dismiss(s.key) }
                        ActionButton(stringResource(R.string.ctr_suggest_add), Modifier.weight(1f), filled = true) { c.accept(s.key) }
                    }
                }
            }
        }
    }
    ui.data.items.forEach { it0 ->
        item(key = "ctr-" + it0.id) { ContractRow(it0) { c.show(it0.id) } }
    }
}

@Composable
private fun ContractRow(x: ContractItem, onClick: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth(), padding = 14.dp, onClick = onClick) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Column(Modifier.weight(1f)) {
                Text(x.name, color = Jarvis.Text, style = MaterialTheme.typography.titleSmall, maxLines = 1)
                Text(MoneyFormat.category(x.category), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            }
            Text(stringResource(perLabel(x.interval), MoneyFormat.cents(x.amountCents, x.currency)), color = Jarvis.Text, style = Tnum.merge(MaterialTheme.typography.bodyMedium))
        }
        Text(noticeLine(x), Modifier.padding(top = 4.dp), color = if (x.daysLeft != null && x.daysLeft <= 30 && x.cancelledFor.isBlank()) Jarvis.Warn else Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
    }
}

@Composable
private fun noticeLine(x: ContractItem): String = when {
    x.ended -> stringResource(R.string.ctr_ended)
    x.cancelledFor.isNotBlank() -> stringResource(R.string.ctr_cancelled_for, MoneyFormat.date(x.cancelledFor))
    x.noticeBy != null && x.end != null -> stringResource(R.string.ctr_next_notice, MoneyFormat.date(x.noticeBy), MoneyFormat.date(x.end))
    else -> stringResource(R.string.ctr_no_notice)
}

/** Detail: next notice date, terms, I-gave-notice toggle, edit, delete. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ContractDetailSheet(x: ContractItem, c: ContractsController, onOpenDoc: (io.github.jarvis.companion.data.ContractDoc) -> Unit = {}, onEdit: () -> Unit) {
    ModalBottomSheet(onDismissRequest = { c.show(null) }, containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(x.name, style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            Text(stringResource(perLabel(x.interval), MoneyFormat.cents(x.amountCents, x.currency)), color = Jarvis.Text, style = Tnum.merge(MaterialTheme.typography.titleMedium))
            Text(noticeLine(x), color = Jarvis.Accent, style = MaterialTheme.typography.bodyLarge)
            x.daysLeft?.let { if (x.cancelledFor.isBlank()) Text(stringResource(R.string.ctr_days_left, it), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium) }
            val facts = listOfNotNull(
                x.provider.takeIf { it.isNotBlank() && it != x.name },
                MoneyFormat.category(x.category),
                x.start.takeIf { it.isNotBlank() }?.let { stringResource(R.string.ctr_since, MoneyFormat.date(it)) },
                if (x.minTerm.isNotBlank() || x.notice.isNotBlank()) stringResource(R.string.ctr_term_line, x.minTerm.ifBlank { "-" }, x.notice.ifBlank { "-" }) else null,
                stringResource(renewalLabel(x.renewal)),
                if (x.doc.isNotBlank()) stringResource(R.string.ctr_letter_linked) else null,
                x.note.takeIf { it.isNotBlank() },
            )
            facts.forEach { Text(it, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium) }
            x.docFile?.let { d -> ActionButton(stringResource(R.string.ctr_doc_open, d.name), Modifier.fillMaxWidth().padding(top = 8.dp), filled = false) { onOpenDoc(d) } }
            if (x.noticeBy != null || x.cancelledFor.isNotBlank()) {
                val cancelled = x.cancelledFor.isNotBlank()
                ActionButton(stringResource(if (cancelled) R.string.ctr_undo_cancelled else R.string.ctr_mark_cancelled), Modifier.fillMaxWidth().padding(top = 8.dp), filled = !cancelled) { c.setCancelled(x.id, !cancelled) }
            }
            Text(stringResource(R.string.ctr_f_intent), Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                ContractsLogic.INTENTS.forEach { Chip(stringResource(intentLabel(it)), x.intent == it) { c.setIntent(x.id, it) } }
            }
            Text(stringResource(R.string.ctr_f_intent_hint), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            Row(Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 40.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                ActionButton(stringResource(R.string.ui_delete), Modifier.weight(1f), filled = false, danger = true) { c.delete(x.id) }
                ActionButton(stringResource(R.string.ui_edit), Modifier.weight(1f), filled = true, onClick = onEdit)
            }
        }
    }
}

/** Add form; with [edit] it is prefilled. The server computes the notice date from start, term and notice. */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun ContractFormSheet(edit: ContractItem?, c: ContractsController, close: () -> Unit) {
    val ui by c.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { c.errorShown() } // an older failure is not about this form
    var name by rememberSaveable { mutableStateOf(edit?.name ?: "") }
    var provider by rememberSaveable { mutableStateOf(edit?.provider ?: "") }
    var amount by rememberSaveable { mutableStateOf(edit?.let { java.math.BigDecimal(it.amountCents).movePointLeft(2).toPlainString() } ?: "") }
    var category by rememberSaveable { mutableStateOf(edit?.category ?: "other") }
    var interval by rememberSaveable { mutableStateOf(edit?.interval ?: "monthly") }
    var start by rememberSaveable { mutableStateOf(edit?.start ?: LocalDate.now().toString()) }
    var minTerm by rememberSaveable { mutableStateOf(edit?.minTerm ?: "") }
    var notice by rememberSaveable { mutableStateOf(edit?.notice ?: "") }
    var eom by rememberSaveable { mutableStateOf(edit?.endOfMonth ?: false) }
    var renewal by rememberSaveable { mutableStateOf(edit?.renewal ?: "monthly") }
    var intent by rememberSaveable { mutableStateOf(edit?.intent ?: "keep") }
    val cents = ContractsLogic.cents(amount)
    val valid = name.isNotBlank() && cents != null && ContractsLogic.dateOk(start)
    ModalBottomSheet(onDismissRequest = close, containerColor = Jarvis.Panel, sheetState = androidx.compose.material3.rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(stringResource(if (edit == null) R.string.ctr_add else R.string.ctr_edit_title), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ctr_f_name)) }, singleLine = true)
            OutlinedTextField(provider, { provider = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ctr_f_provider)) }, singleLine = true)
            OutlinedTextField(amount, { amount = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_amount)) }, singleLine = true)
            Text(stringResource(R.string.ctr_f_interval), Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                CONTRACT_INTERVALS.forEach { Chip(stringResource(intervalLabel(it)), interval == it) { interval = it } }
            }
            Text(stringResource(R.string.ui_category), Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                CONTRACT_CATEGORIES.forEach { Chip(MoneyFormat.category(it), category == it) { category = it } }
            }
            OutlinedTextField(start, { start = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ctr_f_start)) }, singleLine = true, isError = !ContractsLogic.dateOk(start))
            OutlinedTextField(minTerm, { minTerm = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ctr_f_term)) }, singleLine = true)
            OutlinedTextField(notice, { notice = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ctr_f_notice)) }, singleLine = true)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { Chip(stringResource(R.string.ctr_f_eom), eom) { eom = !eom } }
            Text(stringResource(R.string.ctr_f_renewal), Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                CONTRACT_RENEWALS.forEach { Chip(stringResource(renewalLabel(it)), renewal == it) { renewal = it } }
            }
            Text(stringResource(R.string.ctr_f_intent), Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                ContractsLogic.INTENTS.forEach { Chip(stringResource(intentLabel(it)), intent == it) { intent = it } }
            }
            Text(stringResource(R.string.ctr_f_intent_hint), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            ui.error?.let { ContractError(it) }
            Row(Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 40.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                ActionButton(stringResource(R.string.cancel), Modifier.weight(1f), filled = false, onClick = close)
                ActionButton(stringResource(if (edit == null) R.string.ui_add else R.string.ui_save), Modifier.weight(1f).heightIn(min = 48.dp), filled = true, enabled = valid && !ui.saving) {
                    c.save(edit?.id, ContractsLogic.body(name, provider, category, cents!!, interval, start, minTerm, notice, eom, renewal, intent), onSaved = close)
                }
            }
        }
    }
}
