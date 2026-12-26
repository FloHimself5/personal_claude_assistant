package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.SwipeToDismissBox
import androidx.compose.material3.SwipeToDismissBoxValue
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.rememberSwipeToDismissBoxState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.AnswerProblem
import io.github.jarvis.companion.data.InboxChoice
import io.github.jarvis.companion.data.InboxItem
import io.github.jarvis.companion.data.InboxLogic
import androidx.compose.ui.graphics.Color
import io.github.jarvis.companion.ui.kit.DropdownMenu
import io.github.jarvis.companion.ui.kit.SnackbarHost

/**
 * The action inbox: every open decision with its own buttons; "Nothing waiting" when it is empty.
 * Swipe right to dismiss, left to snooze (Undo on a snackbar); long-press for the full menu; a collapsible
 * "Snoozed (n)" section lists what is hidden for now.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun InboxScreen(inbox: InboxController, onOpen: (String) -> Unit, modifier: Modifier = Modifier) {
    val ui by inbox.state.collectAsStateWithLifecycle()
    val snackbar = remember { SnackbarHostState() }
    var snoozedOpen by remember { mutableStateOf(false) }
    var pickFor by remember { mutableStateOf<InboxItem?>(null) }
    val ctx = LocalContext.current
    LaunchedEffect(Unit) { inbox.refresh() }
    LaunchedEffect(Unit) {
        inbox.problems.collect { p ->
            snackbar.currentSnackbarData?.dismiss()
            snackbar.showSnackbar(
                ctx.getString(
                    when (p) {
                        AnswerProblem.OFFLINE -> R.string.inbox_answer_offline
                        AnswerProblem.ALREADY -> R.string.inbox_answer_already
                        AnswerProblem.EXPIRED -> R.string.inbox_answer_expired
                        AnswerProblem.GONE -> R.string.inbox_answer_gone
                        AnswerProblem.FAILED -> R.string.inbox_answer_failed
                    },
                ),
            )
        }
    }
    LaunchedEffect(Unit) {
        inbox.undo.collect { u ->
            val msg = u.snoozedFor?.let { ctx.getString(R.string.inbox_snoozed_msg, ctx.getString(InboxLogic.snoozeRes(it))) } ?: ctx.getString(R.string.inbox_dismissed_msg)
            snackbar.currentSnackbarData?.dismiss()
            if (snackbar.showSnackbar(msg, ctx.getString(R.string.inbox_undo), duration = SnackbarDuration.Long) == SnackbarResult.ActionPerformed) inbox.restore(u.item)
        }
    }
    LaunchedEffect(Unit) {
        inbox.cleared.collect { ids ->
            snackbar.currentSnackbarData?.dismiss()
            val msg = ctx.resources.getQuantityString(R.plurals.inbox_cleared_msg, ids.size, ids.size)
            if (snackbar.showSnackbar(msg, ctx.getString(R.string.inbox_undo), duration = SnackbarDuration.Long) == SnackbarResult.ActionPerformed) inbox.restoreAll(ids)
        }
    }
    Box(modifier.fillMaxSize()) {
        PullToRefreshBox(isRefreshing = ui.loading, onRefresh = inbox::refresh, modifier = Modifier.fillMaxSize()) {
            if (ui.loaded && ui.items.isEmpty() && ui.snoozed.isEmpty()) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    androidx.compose.foundation.layout.Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text(stringResource(R.string.inbox_empty), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyLarge)
                        OfflineNote(ui.offline, ui.asOf)
                    }
                }
            } else {
                val listState = androidx.compose.foundation.lazy.rememberLazyListState()
                ScrollToTopOnRetap(listState)
                // a link (My day card, chat strip, notification) points at an item: scroll to it once it is listed
                val at = InboxLogic.indexOf(ui.items, ui.focusId)
                LaunchedEffect(at, ui.focusId) { if (at >= 0) listState.animateScrollToItem(at) }
                LazyColumn(Modifier.fillMaxSize(), listState, contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    if (ui.offline) item(key = "offline") { OfflineNote(true, ui.asOf) }
                    ui.error?.let { e -> item(key = "error") { Text(e, color = Jarvis.Error, style = MaterialTheme.typography.bodySmall) } }
                    val info = ui.infoCount
                    if (InboxLogic.canClearInfo(info)) {
                        item(key = "clear-info") {
                            TextButton(inbox::clearInfo) { Text(stringResource(R.string.inbox_clear_info, info ?: 0), color = Jarvis.TextMuted) }
                        }
                    }
                    items(ui.items, key = { it.id }) { item -> InboxCard(item, inbox, onOpen, focused = item.id == ui.focusId, busy = item.id in ui.answering) { pickFor = item } }
                    if (ui.snoozed.isNotEmpty()) {
                        item(key = "snoozed-header") {
                            TextButton({ snoozedOpen = !snoozedOpen }) {
                                Text((if (snoozedOpen) "▾ " else "▸ ") + stringResource(R.string.inbox_snoozed_n, ui.snoozed.size), color = Jarvis.TextMuted)
                            }
                        }
                        if (snoozedOpen) items(ui.snoozed, key = { "snoozed:" + it.id }) { item -> SnoozedRow(item, inbox) }
                    }
                }
            }
        }
        SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter).padding(bottom = 8.dp + io.github.jarvis.companion.ui.front.LocalOrbSpace.current))
    }
    pickFor?.let { item ->
        val picker = androidx.compose.material3.rememberDatePickerState()
        androidx.compose.material3.DatePickerDialog(
            onDismissRequest = { pickFor = null },
            confirmButton = {
                TextButton(onClick = {
                    picker.selectedDateMillis?.let { inbox.snooze(item, InboxLogic.dateWhen(it)) }
                    pickFor = null
                }) { Text(stringResource(R.string.ok)) }
            },
            dismissButton = { TextButton(onClick = { pickFor = null }) { Text(stringResource(R.string.cancel)) } },
        ) { androidx.compose.material3.DatePicker(picker) }
    }
}

@Composable
private fun SnoozedRow(item: InboxItem, inbox: InboxController) {
    GlassCard(Modifier.fillMaxWidth(), padding = 12.dp) {
        Text(item.title, style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text)
        item.until?.let {
            val text = java.text.DateFormat.getDateTimeInstance(java.text.DateFormat.MEDIUM, java.text.DateFormat.SHORT).format(java.util.Date(it * 1000))
            Text(stringResource(R.string.inbox_snoozed_until, text), Modifier.padding(top = 2.dp), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        }
        Pill(stringResource(R.string.inbox_restore), Modifier.padding(top = 8.dp)) { inbox.restore(item) }
    }
}

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class, ExperimentalMaterial3Api::class)
@Composable
internal fun InboxCard(item: InboxItem, inbox: InboxController, onOpen: (String) -> Unit, focused: Boolean, busy: Boolean, pickDate: () -> Unit) {
    val target = InboxLogic.target(item.open)
    var menu by remember { mutableStateOf(false) }
    val choose = { c: InboxChoice -> if (c is InboxChoice.PickDate) pickDate() else inbox.choose(item, c) }
    val state = rememberSwipeToDismissBoxState(confirmValueChange = {
        when (it) {
            SwipeToDismissBoxValue.StartToEnd -> { choose(InboxLogic.swipe(true)); true }
            SwipeToDismissBoxValue.EndToStart -> { choose(InboxLogic.swipe(false)); true }
            else -> false
        }
    })
    SwipeToDismissBox(state, backgroundContent = {
        val right = state.dismissDirection == SwipeToDismissBoxValue.StartToEnd
        Box(Modifier.fillMaxSize().padding(horizontal = 16.dp), contentAlignment = if (right) Alignment.CenterStart else Alignment.CenterEnd) {
            // the card is see-through: the hint belongs to a swipe only
            if (state.dismissDirection != SwipeToDismissBoxValue.Settled) Text(stringResource(if (right) R.string.inbox_dismiss else R.string.inbox_snooze), color = Jarvis.TextMuted)
        }
    }) {
        Box {
            GlassCard(Modifier.fillMaxWidth(), padding = 14.dp, onClick = target?.let { t -> { onOpen(t) } }, onLongClick = { menu = true }, tone = if (focused) Jarvis.Accent else Color.Unspecified) {
                MonoLabel(stringResource(InboxLogic.kindRes(item.kind)))
                Text(item.title, Modifier.padding(top = 4.dp), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
                if (item.body.isNotBlank()) Text(item.body, Modifier.padding(top = 4.dp), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = InboxLogic.bodyLines(item))
                androidx.compose.foundation.layout.FlowRow(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (InboxLogic.inline(item)) AnswerRow(item, inbox, busy)
                    else item.actions.forEach { a -> Pill(a.label, strong = true) { inbox.act(item, a) } }
                    if (item.actions.isEmpty() && item.kind != "digest" && target != null) Pill(stringResource(InboxLogic.openRes(item.openAction)), strong = true) { onOpen(target) }
                    if (item.kind == "digest") Pill(stringResource(R.string.inbox_mark_read)) { inbox.read(item) }
                    Pill(stringResource(R.string.inbox_later)) { menu = true }
                    Pill(stringResource(R.string.inbox_dismiss)) { inbox.dismiss(item) }
                }
            }
            DropdownMenu(menu, { menu = false }) {
                InboxLogic.menu().forEach { c ->
                    val label = when (c) {
                        is InboxChoice.Snooze -> stringResource(InboxLogic.snoozeRes(c.whenValue))
                        InboxChoice.PickDate -> stringResource(R.string.inbox_snooze_pick)
                        InboxChoice.Dismiss -> stringResource(R.string.inbox_dismiss)
                    }
                    DropdownMenuItem(text = { Text(label) }, onClick = { menu = false; choose(c) })
                }
            }
        }
    }
}

/** The inline answer of an item by its `answer` kind: two buttons, option buttons or a short text field. */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun AnswerRow(item: InboxItem, inbox: InboxController, busy: Boolean) {
    val a = item.answer ?: return
    when (a.kind) {
        "approve_deny" -> {
            Pill(a.approveLabel.ifBlank { stringResource(R.string.inbox_approve) }, strong = true, enabled = !busy) { inbox.answer(item, "approve") }
            Pill(a.denyLabel.ifBlank { stringResource(R.string.inbox_deny) }, enabled = !busy) { inbox.answer(item, "deny") }
            a.options.forEach { o -> Pill(o.label, enabled = !busy) { inbox.answer(item, "option", optionId = o.id) } }
        }
        "options" -> a.options.forEach { o -> Pill(o.label, strong = true, enabled = !busy) { inbox.answer(item, "option", optionId = o.id) } }
        "text" -> {
            var text by rememberSaveable(item.id) { mutableStateOf("") }
            androidx.compose.foundation.layout.Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                io.github.jarvis.companion.ui.kit.TextField(
                    text, { text = it }, Modifier.weight(1f), singleLine = true, enabled = !busy,
                    placeholder = { Text(stringResource(R.string.inbox_answer_hint)) },
                )
                Pill(stringResource(R.string.inbox_send), strong = true, enabled = !busy && InboxLogic.canSendText(text)) { inbox.answer(item, "text", text = text) }
            }
        }
    }
}
