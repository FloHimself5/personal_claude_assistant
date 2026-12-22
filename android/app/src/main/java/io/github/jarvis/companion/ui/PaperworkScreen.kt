package io.github.jarvis.companion.ui

import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.PaperDraft
import io.github.jarvis.companion.data.PaperFields
import io.github.jarvis.companion.data.PaperLetter
import io.github.jarvis.companion.data.PaperworkLogic
import java.time.LocalDate

/** Paperwork: Scan document, letters waiting for review, open deadlines and the filed letters (search). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PaperworkScreen(c: PaperworkController, modifier: Modifier = Modifier) {
    val ui by c.state.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    val scan = rememberDocScanner { files -> c.scan(files) }
    LaunchedEffect(Unit) { c.refresh() }
    LaunchedEffect(ui.toast) { ui.toast?.let { Toast.makeText(ctx, it, Toast.LENGTH_LONG).show(); c.toastShown() } }
    LaunchedEffect(ui.error) { ui.error?.let { if (ui.review == null) { Toast.makeText(ctx, it, Toast.LENGTH_LONG).show(); c.errorShown() } } }
    PullToRefreshBox(isRefreshing = ui.loading, onRefresh = c::refresh, modifier = modifier.fillMaxSize()) {
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            ui.filed?.let { f ->
                item {
                    GlassCard(Modifier.fillMaxWidth()) {
                        Text(
                            stringResource(R.string.paper_auto_filed, typeLabel(f.fields.type), f.fields.sender.ifBlank { "?" }, f.fields.date.ifBlank { "?" }),
                            color = Jarvis.Text,
                        )
                        Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Pill(stringResource(R.string.paper_undo), strong = true) { c.unfile() }
                            Pill(stringResource(R.string.paper_ok)) { c.filedShown() }
                        }
                    }
                }
            }
            item {
                GlassCard(Modifier.fillMaxWidth()) {
                    Text(stringResource(R.string.paper_intro), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                    Row(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                        Pill(stringResource(R.string.paper_scan), strong = true, enabled = !ui.reading) { scan() }
                        if (ui.reading) {
                            CircularProgressIndicator(Modifier.padding(2.dp), color = Jarvis.Accent)
                            Text(stringResource(R.string.paper_reading), color = Jarvis.TextMuted)
                        }
                    }
                }
            }
            if (ui.drafts.isNotEmpty()) {
                item { MonoLabel(stringResource(R.string.paper_to_review)) }
                items(ui.drafts, key = { "d" + it.id }) { d ->
                    GlassCard(Modifier.fillMaxWidth(), border = Jarvis.Accent, onClick = { c.openReview(d) }) {
                        Text(d.fields.sender.ifBlank { "?" }, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
                        Text("${typeLabel(d.fields.type)} · ${d.fields.date.ifBlank { "?" }}", color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
            if (ui.deadlines.isNotEmpty()) {
                item { MonoLabel(stringResource(R.string.paper_deadlines)) }
                items(ui.deadlines, key = { "dl" + it.date + it.letter.id + it.what }) { it ->
                    GlassCard(Modifier.fillMaxWidth()) {
                        val left = it.daysLeft
                        val whenText = when {
                            left == null -> it.date
                            left <= 0 -> stringResource(R.string.paper_due_today, it.date)
                            left == 1 -> stringResource(R.string.paper_due_tomorrow, it.date)
                            else -> stringResource(R.string.paper_due_in, left, it.date)
                        }
                        MonoLabel(whenText, color = if (left != null && left <= 1) Jarvis.Accent else Jarvis.TextMuted)
                        Text(it.what, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
                        Text(letterLine(it.letter), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                        if (it.letter.fields.action.isNotEmpty() && !it.letter.actionDone) {
                            Row(Modifier.padding(top = 8.dp)) { Pill(stringResource(R.string.paper_mark_done)) { c.done(it.letter) } }
                        }
                    }
                }
            }
            item { MonoLabel(stringResource(R.string.paper_letters)) }
            item {
                OutlinedTextField(
                    ui.query, { c.search(it) }, Modifier.fillMaxWidth(),
                    label = { Text(stringResource(R.string.paper_search)) }, singleLine = true,
                )
            }
            if (ui.letters.isEmpty()) {
                item { Text(stringResource(R.string.paper_none), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) }
            }
            items(ui.letters, key = { "l" + it.id }) { l ->
                GlassCard(Modifier.fillMaxWidth()) {
                    Text(letterLine(l), style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
                    if (l.fields.summary.isNotBlank()) Text(l.fields.summary, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall, maxLines = 3)
                    Text(l.path, color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall)
                }
            }
        }
    }
    ui.review?.let { ReviewSheet(it, ui, c) }
}

@Composable
private fun typeLabel(type: String): String = stringResource(
    when (type) {
        "invoice" -> R.string.paper_type_invoice
        "contract" -> R.string.paper_type_contract
        "tax" -> R.string.paper_type_tax
        "insurance" -> R.string.paper_type_insurance
        "official" -> R.string.paper_type_official
        else -> R.string.paper_type_other
    },
)

@Composable
private fun letterLine(l: PaperLetter): String {
    val f = l.fields
    val amount = f.amount?.let { " · ${PaperworkLogic.amountText(it)} ${f.currency}" }.orEmpty()
    return "${f.date.ifBlank { "?" }} · ${f.sender.ifBlank { "?" }} · ${typeLabel(f.type)}$amount"
}

/** The confirm card: every extracted field editable, then Save (file it) or Discard. */
@OptIn(ExperimentalMaterial3Api::class, androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun ReviewSheet(d: PaperDraft, ui: PaperworkUi, c: PaperworkController) {
    val f0 = d.fields
    var sender by rememberSaveable(d.id) { mutableStateOf(f0.sender) }
    var type by rememberSaveable(d.id) { mutableStateOf(f0.type) }
    var date by rememberSaveable(d.id) { mutableStateOf(f0.date) }
    var deadlines by rememberSaveable(d.id) { mutableStateOf(PaperworkLogic.deadlinesText(f0.deadlines)) }
    var amount by rememberSaveable(d.id) { mutableStateOf(PaperworkLogic.amountText(f0.amount)) }
    var refs by rememberSaveable(d.id) { mutableStateOf(f0.references.joinToString(", ")) }
    var summary by rememberSaveable(d.id) { mutableStateOf(f0.summary) }
    var action by rememberSaveable(d.id) { mutableStateOf(f0.action) }
    val read = PaperworkLogic.readDeadlines(deadlines, date, LocalDate.now())
    val unread = read.filter { it.deadline == null }
    val fields = PaperFields(
        sender = sender, type = type, date = date.trim(), deadlines = read.mapNotNull { it.deadline },
        amount = PaperworkLogic.parseAmount(amount), currency = f0.currency, references = PaperworkLogic.parseRefs(refs),
        summary = PaperworkLogic.summaryWithNotes(summary, read), action = action,
    )
    val savedText = stringResource(R.string.paper_saved)
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    ModalBottomSheet(onDismissRequest = c::closeReview, sheetState = sheet, containerColor = Jarvis.Panel) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            MonoLabel(stringResource(R.string.paper_review))
            ui.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            OutlinedTextField(sender, { sender = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.paper_sender)) }, singleLine = true)
            MonoLabel(stringResource(R.string.paper_type))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                PaperworkLogic.TYPES.forEach { t -> FilterChip(selected = type == t, onClick = { type = t }, label = { Text(typeLabel(t)) }) }
            }
            OutlinedTextField(
                date, { date = it }, Modifier.fillMaxWidth(), singleLine = true,
                label = { Text(stringResource(R.string.paper_date)) },
                isError = !PaperworkLogic.validDate(date),
            )
            OutlinedTextField(
                deadlines, { deadlines = it }, Modifier.fillMaxWidth().heightIn(min = 80.dp),
                label = { Text(stringResource(R.string.paper_deadlines_field)) }, minLines = 2,
                isError = unread.isNotEmpty(),
                supportingText = {
                    Column {
                        read.forEach { l ->
                            val d = l.deadline
                            if (d == null) Text(stringResource(R.string.paper_deadline_unread, l.text))
                            else if (!l.text.startsWith(d.date)) Text(stringResource(R.string.paper_deadline_read, l.text, d.date), color = Jarvis.TextMuted)
                        }
                        if (unread.isNotEmpty()) Text(stringResource(R.string.paper_deadline_unread_hint))
                    }
                },
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    amount, { amount = it }, Modifier.weight(1f), singleLine = true,
                    label = { Text(stringResource(R.string.paper_amount, f0.currency)) },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                )
                OutlinedTextField(refs, { refs = it }, Modifier.weight(1f), singleLine = true, label = { Text(stringResource(R.string.paper_refs)) })
            }
            OutlinedTextField(summary, { summary = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.paper_summary)) }, maxLines = 4)
            MonoLabel(stringResource(R.string.paper_needs))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                listOf("" to R.string.paper_needs_nothing, "reply" to R.string.paper_needs_reply, "payment" to R.string.paper_needs_payment).forEach { (k, res) ->
                    FilterChip(selected = action == k, onClick = { action = k }, label = { Text(stringResource(res)) })
                }
            }
            Text(
                stringResource(R.string.paper_file_as, PaperworkLogic.fileName(fields, LocalDate.now().toString())),
                color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall,
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 4.dp, bottom = 24.dp)) {
                Pill(stringResource(if (unread.isEmpty()) R.string.paper_save else R.string.paper_save_as_note), strong = true, enabled = !ui.saving && PaperworkLogic.validDate(date)) { c.save(fields, savedText) }
                Pill(stringResource(R.string.paper_discard), enabled = !ui.saving) { c.discard() }
                if (ui.saving) CircularProgressIndicator(Modifier.padding(2.dp), color = Jarvis.Accent)
            }
        }
    }
}
