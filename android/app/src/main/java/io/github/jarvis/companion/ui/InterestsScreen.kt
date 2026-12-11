package io.github.jarvis.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.ForYouItem
import io.github.jarvis.companion.data.Interest
import io.github.jarvis.companion.data.InterestsLogic
import io.github.jarvis.companion.data.MoneyDates
import io.github.jarvis.companion.data.MoneyFormat
import java.time.LocalDate

private fun stars(n: Int) = "★".repeat(n) + "☆".repeat(InterestsLogic.MAX_STRENGTH - n)

@Composable
private fun strengthName(n: Int) = stringResource(
    when (n) { 1 -> R.string.int_strength_1; 3 -> R.string.int_strength_3; else -> R.string.int_strength_2 },
)

/** More > Interests: For you at the top, then the interests grouped by kind. Add, edit, mute, forget, "why". */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun InterestsScreen(c: InterestsController, modifier: Modifier = Modifier) {
    val ui by c.state.collectAsStateWithLifecycle()
    var form by rememberSaveable { mutableStateOf<Int?>(null) } // -1 = add, id = edit
    LaunchedEffect(Unit) { c.refresh() }
    val groups = InterestsLogic.grouped(ui.interests, ui.kinds)
    LazyColumn(modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item {
            ActionButton(stringResource(R.string.int_add), Modifier.fillMaxWidth(), filled = true) { form = -1 }
        }
        if (ui.error != null && !ui.loaded) {
            item {
                GlassCard(Modifier.fillMaxWidth(), padding = 16.dp) {
                    Text(stringResource(R.string.int_offline), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
                    ActionButton(stringResource(R.string.ui_retry), Modifier.padding(top = 10.dp), filled = false) { c.refresh() }
                }
            }
        } else if (!ui.loaded) {
            item { if (ui.loading) CircularProgressIndicator(color = Jarvis.Accent) }
        } else {
            if (ui.stale) item { AsOfMarker(ui.asOf, true) }
            val forYou = ui.forYou.filter { InterestsController.key(it) !in ui.dismissed }
            if (forYou.isNotEmpty()) {
                item { SectionLabel(stringResource(R.string.int_for_you)) }
                items(forYou, key = { "fy-" + InterestsController.key(it) }) {
                    val maxed = ui.interests.firstOrNull { i -> i.id == it.interestId }?.let { i -> i.strength >= InterestsLogic.MAX_STRENGTH } ?: true
                    ForYouRow(it, InterestsController.key(it) in ui.revealed, maxed, { c.reveal(InterestsController.key(it)) }, { c.dismissForYou(it) }, { c.moreLikeThis(it) })
                }
            } else if (ui.interests.isNotEmpty()) {
                item { SectionLabel(stringResource(R.string.int_for_you)) }
                item { Text(stringResource(R.string.int_for_you_empty), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium) }
            }
            if (ui.interests.isEmpty()) {
                item { Text(stringResource(R.string.int_none), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium) }
            }
            if (ui.shared.enabled) {
                item { SectionLabel(stringResource(R.string.int_shared_title, ui.shared.partner)) }
                if (ui.shared.shared.isEmpty() && ui.shared.waiting.isEmpty() && ui.shared.declined.isEmpty()) {
                    item { Text(stringResource(R.string.int_shared_none), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium) }
                }
                items(ui.shared.shared, key = { "sh-" + it.key }) { SharedRow(it.name, stringResource(R.string.int_shared_state), stringResource(R.string.int_unshare)) { c.unshare(it.key) } }
                items(ui.shared.waiting, key = { "sw-" + it.key }) { SharedRow(it.name, stringResource(R.string.int_shared_waiting, ui.shared.partner), stringResource(R.string.int_unshare_cancel)) { c.unshare(it.key) } }
                items(ui.shared.declined, key = { "sd-" + it.key }) { SharedRow(it.name, stringResource(R.string.int_shared_declined, ui.shared.partner), stringResource(R.string.int_shared_dismiss)) { c.dismissShared(it.key) } }
            }
            groups.forEach { (kind, list) ->
                val label = ui.kinds.firstOrNull { it.key == kind }?.label ?: kind
                item(key = "kind-$kind") { SectionLabel(label) }
                items(list, key = { "int-" + it.id }) { InterestRow(it) { c.show(it.id) } }
            }
            if (ui.error != null) item { Text(ui.error!!, color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall) }
        }
    }
    ui.detail?.let { d ->
        InterestSheet(d, c, onEdit = { form = d.id }, ui.why, canShare = InterestsLogic.canShare(d, ui.shared))
    }
    form?.let { f ->
        val edit = ui.interests.firstOrNull { it.id == f }
        InterestFormSheet(edit, ui.kinds.map { it.key to it.label }, c) { form = null }
    }
}

@Composable
private fun SectionLabel(text: String) =
    Text(text, Modifier.padding(top = 6.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.labelLarge)

@Composable
private fun InterestRow(i: Interest, onClick: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth(), padding = 14.dp, onClick = onClick) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(i.name, Modifier.weight(1f), color = Jarvis.Text, style = MaterialTheme.typography.titleSmall, maxLines = 1)
            Text(stars(i.strength), color = Jarvis.Accent, style = MaterialTheme.typography.bodyMedium)
        }
        if (InterestsLogic.muted(i)) {
            Text(
                stringResource(R.string.int_muted_until, i.mutedUntil?.let { MoneyFormat.date(it) } ?: "-"),
                color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall,
            )
        }
        if (i.watchFor.isNotEmpty() || i.spoiler) {
            @OptIn(ExperimentalLayoutApi::class)
            FlowRow(Modifier.padding(top = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                i.watchFor.forEach { WatchChip(it) }
                if (i.spoiler) WatchChip(stringResource(R.string.int_spoiler_chip))
            }
        }
    }
}

/** One shared / waiting / declined line with its single action (Unshare, Withdraw, Dismiss). */
@Composable
private fun SharedRow(name: String, status: String, action: String, onAction: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth(), padding = 14.dp) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(name, color = Jarvis.Text, style = MaterialTheme.typography.titleSmall, maxLines = 1)
                Text(status, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            }
            TextButton(onClick = onAction) { Text(action) }
        }
    }
}

@Composable
private fun WatchChip(text: String) {
    androidx.compose.foundation.layout.Box(
        Modifier.background(Jarvis.Accent.copy(alpha = 0.14f), Jarvis.Pill).padding(horizontal = 10.dp, vertical = 3.dp),
    ) { Text(text, color = Jarvis.Text, style = MaterialTheme.typography.labelMedium, maxLines = 1) }
}

/** A For you line; a result behind the spoiler guard stays hidden until tapped. */
@Composable
private fun ForYouRow(item: ForYouItem, revealed: Boolean, maxed: Boolean, onReveal: () -> Unit, onDismiss: () -> Unit, onMore: () -> Unit) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val hidden = InterestsLogic.hidden(item.spoiler, revealed)
    GlassCard(Modifier.fillMaxWidth(), padding = 14.dp, border = Jarvis.Border, onClick = if (hidden) onReveal else null) {
        Text(item.interest, color = Jarvis.TextMuted, style = MaterialTheme.typography.labelMedium)
        Text(
            if (hidden) stringResource(R.string.int_result_available) else InterestsLogic.shownTitle(item.title, item.fullTitle, item.spoiler, revealed),
            color = Jarvis.Text, style = MaterialTheme.typography.titleSmall,
        )
        if (!hidden) Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            val url = item.url?.takeIf { it.startsWith("http") }
            if (url != null) Pill(stringResource(R.string.int_fy_open)) {
                runCatching { ctx.startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse(url))) }
            }
            if (!maxed) Pill(stringResource(R.string.int_fy_more), onClick = onMore)
            Pill(stringResource(R.string.int_fy_dismiss), onClick = onDismiss)
        }
    }
}

/** Actions for one interest: edit, mute (1 week / 1 month / until), unmute, "why", forget (confirm). */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
private fun InterestSheet(i: Interest, c: InterestsController, onEdit: () -> Unit, why: io.github.jarvis.companion.data.InterestWhy?, canShare: Boolean) {
    var confirm by rememberSaveable { mutableStateOf(false) }
    var pick by rememberSaveable { mutableStateOf(false) }
    var showWhy by rememberSaveable { mutableStateOf(false) }
    var revealedWhy by rememberSaveable { mutableStateOf(false) }
    ModalBottomSheet(onDismissRequest = { c.show(null) }, containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(i.name, style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            Text("${stars(i.strength)}  ${strengthName(i.strength)} · ${i.kindLabel}", color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            if (InterestsLogic.muted(i)) {
                Text(stringResource(R.string.int_muted_until, i.mutedUntil?.let { MoneyFormat.date(it) } ?: "-"), color = Jarvis.Warn, style = MaterialTheme.typography.bodyMedium)
                ActionButton(stringResource(R.string.int_unmute), Modifier.fillMaxWidth(), filled = true) { c.unmute(i.id) }
            } else {
                Text(stringResource(R.string.int_mute), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Chip(stringResource(R.string.int_mute_week), false) { c.mute(i.id, 7) }
                    Chip(stringResource(R.string.int_mute_month), false) { c.mute(i.id, 30) }
                    Chip(stringResource(R.string.int_mute_until), false) { pick = true }
                }
            }
            if (canShare) ActionButton(stringResource(R.string.int_share), Modifier.fillMaxWidth(), filled = false) { c.share(i.id) }
            ActionButton(stringResource(R.string.int_why), Modifier.fillMaxWidth(), filled = false) {
                showWhy = !showWhy
                if (showWhy) c.loadWhy(i.id)
            }
            if (showWhy) {
                if (why == null) CircularProgressIndicator(color = Jarvis.Accent)
                else {
                    Text(why.rule, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                    Text(
                        stringResource(R.string.int_why_sources, why.sources.joinToString(", ").ifBlank { stringResource(R.string.int_why_no_sources) }),
                        color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall,
                    )
                    if (why.events.isEmpty()) Text(stringResource(R.string.int_why_none), color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium)
                    why.events.take(6).forEach { e ->
                        val hide = InterestsLogic.hidden(e.spoiler, revealedWhy)
                        Text(
                            (if (e.passes) "✓ " else "· ") + (if (hide) stringResource(R.string.int_result_available) else InterestsLogic.shownTitle(e.title, e.fullTitle, e.spoiler, revealedWhy)),
                            Modifier.then(if (hide) Modifier.clickable { revealedWhy = true } else Modifier),
                            color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium,
                        )
                    }
                }
            }
            Row(Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 40.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                ActionButton(stringResource(R.string.int_forget), Modifier.weight(1f), filled = false, danger = true) { confirm = true }
                ActionButton(stringResource(R.string.ui_edit), Modifier.weight(1f), filled = true, onClick = onEdit)
            }
        }
    }
    if (confirm) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            title = { Text(stringResource(R.string.int_forget_title, i.name)) },
            text = { Text(stringResource(R.string.int_forget_body)) },
            confirmButton = { TextButton(onClick = { confirm = false; c.forget(i.id) }) { Text(stringResource(R.string.int_forget), color = Jarvis.Error) } },
            dismissButton = { TextButton(onClick = { confirm = false }) { Text(stringResource(R.string.cancel)) } },
        )
    }
    if (pick) {
        val today = LocalDate.now()
        val state = rememberDatePickerState(initialSelectedDateMillis = MoneyDates.toPickerMillis(today.plusDays(14).toString()))
        DatePickerDialog(
            onDismissRequest = { pick = false },
            confirmButton = {
                TextButton(onClick = {
                    val until = state.selectedDateMillis?.let { LocalDate.parse(MoneyDates.fromPickerMillis(it)) }
                    val days = until?.let { InterestsLogic.muteDays(it, today) }
                    pick = false
                    if (days != null) c.mute(i.id, days)
                }) { Text(stringResource(R.string.ok)) }
            },
            dismissButton = { TextButton(onClick = { pick = false }) { Text(stringResource(R.string.cancel)) } },
        ) { DatePicker(state) }
    }
}

/** Add / edit: name, kind, strength, what to watch for, spoiler guard. */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
private fun InterestFormSheet(edit: Interest?, kinds: List<Pair<String, String>>, c: InterestsController, close: () -> Unit) {
    var name by rememberSaveable { mutableStateOf(edit?.name ?: "") }
    var kind by rememberSaveable { mutableStateOf(edit?.kind) } // null on add: the server guesses
    var strength by rememberSaveable { mutableStateOf(edit?.strength ?: 2) }
    var watch by rememberSaveable { mutableStateOf(edit?.watchFor?.joinToString(", ") ?: "") }
    var spoiler by rememberSaveable { mutableStateOf(edit?.spoiler ?: false) }
    var saving by remember { mutableStateOf(false) }
    var formError by remember { mutableStateOf<String?>(null) }
    ModalBottomSheet(onDismissRequest = close, containerColor = Jarvis.Panel, sheetState = androidx.compose.material3.rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(stringResource(if (edit == null) R.string.int_add else R.string.int_edit_title), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_name)) }, singleLine = true)
            Text(stringResource(R.string.int_f_kind), Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (edit == null) Chip(stringResource(R.string.int_kind_auto), kind == null) { kind = null }
                kinds.forEach { (k, label) -> Chip(label.substringBefore(" /"), kind == k) { kind = k } }
            }
            Text(stringResource(R.string.int_f_strength), Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                (1..InterestsLogic.MAX_STRENGTH).forEach { n -> Chip("${stars(n)} ${strengthName(n)}", strength == n) { strength = n } }
            }
            OutlinedTextField(watch, { watch = it }, Modifier.fillMaxWidth().padding(top = 4.dp), label = { Text(stringResource(R.string.int_f_watch)) }, supportingText = { Text(stringResource(R.string.int_f_watch_hint)) })
            Row(Modifier.fillMaxWidth().padding(top = 4.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.int_f_spoiler), color = Jarvis.Text, style = MaterialTheme.typography.bodyLarge)
                    Text(stringResource(R.string.int_f_spoiler_hint), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                }
                Switch(spoiler, { spoiler = it })
            }
            Row(Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 40.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                ActionButton(stringResource(R.string.cancel), Modifier.weight(1f), filled = false, onClick = close)
                ActionButton(stringResource(if (edit == null) R.string.ui_add else R.string.ui_save), Modifier.weight(1f), filled = true, enabled = name.isNotBlank() && !saving) {
                    saving = true; formError = null
                    c.saveThen(edit?.id, InterestsLogic.body(name, kind, strength, watch, spoiler)) { err ->
                        saving = false
                        if (err == null) close() else formError = err
                    }
                }
            }
            formError?.let { Text(it, color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall) }
        }
    }
}
