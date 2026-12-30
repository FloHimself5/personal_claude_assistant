package io.github.jarvis.companion.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.MailItem
import io.github.jarvis.companion.data.MailLogic
import java.time.Instant
import java.time.ZoneId
import io.github.jarvis.companion.ui.kit.AlertDialog
import io.github.jarvis.companion.ui.kit.Checkbox
import io.github.jarvis.companion.ui.kit.FilterChip
import io.github.jarvis.companion.ui.kit.LineIcons
import io.github.jarvis.companion.ui.kit.SnackbarHost
import io.github.jarvis.companion.ui.kit.Switch
import io.github.jarvis.companion.ui.kit.TextField
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState

/** Post tab: Antworten / Info / Werbung with counts, mail detail with summary, draft editor, bulk archive, unsubscribe. */
@Composable
fun PostScreen(post: PostController) {
    val ui by post.state.collectAsState()
    LaunchedEffect(Unit) { post.refresh() }
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_PAUSE) { post.keepEdits() }
    val uri = LocalUriHandler.current
    val noApp = stringResource(R.string.post_no_mail_app)
    LaunchedEffect(ui.openUrl) {
        ui.openUrl?.let {
            if (runCatching { uri.openUri(it) }.isFailure) post.openFailed(noApp)
            post.urlOpened()
        }
    }
    var scrolledTab by rememberSaveable { mutableStateOf(ui.tab) }
    var askDiscard by remember { mutableStateOf(false) }
    val draftBack: () -> Unit = {
        if (MailLogic.shouldConfirmDiscard(ui.draft, ui.draftOriginal)) askDiscard = true else post.discardDraft()
    }
    PageBackHandler(enabled = ui.open != null) { if (ui.draft != null) draftBack() else post.close() }
    val scroll = rememberLazyListState() // up here: the list is found where it was left
    LaunchedEffect(ui.tab) { if (ui.tab != scrolledTab) { scrolledTab = ui.tab; scroll.scrollToItem(0) } }
    val snackbar = remember { SnackbarHostState() }
    UndoBar(post.undo, snackbar) { res, u -> res.getString(R.string.post_archived, u.count) }
    Box(Modifier.fillMaxSize()) {
        when {
            ui.open != null && ui.draft != null -> DraftEditor(ui, post, onBack = draftBack)
            ui.open != null -> MailDetail(ui, post)
            else -> Overview(ui, post, scroll)
        }
        SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter).padding(bottom = io.github.jarvis.companion.ui.front.LocalOrbSpace.current))
    }
    if (askDiscard && ui.draft != null) {
        AlertDialog(
            onDismissRequest = { askDiscard = false },
            title = { Text(stringResource(R.string.post_discard_title)) },
            confirmButton = { TextButton(onClick = { askDiscard = false; post.discardDraft() }) { Text(stringResource(R.string.post_discard)) } },
            dismissButton = {
                Row {
                    TextButton(onClick = { askDiscard = false; post.putAside() }) { Text(stringResource(R.string.post_keep_later)) }
                    TextButton(onClick = { askDiscard = false }) { Text(stringResource(R.string.post_keep_editing)) }
                }
            },
        )
    }
    ui.askSent?.let { m ->
        AlertDialog(
            onDismissRequest = { post.confirmSent(false) },
            title = { Text(stringResource(R.string.post_sent_title)) },
            text = { Text(stringResource(R.string.post_sent_body, m.name)) },
            confirmButton = { TextButton(onClick = { post.confirmSent(true) }) { Text(stringResource(R.string.post_sent_yes)) } },
            dismissButton = { TextButton(onClick = { post.confirmSent(false) }) { Text(stringResource(R.string.post_sent_not_yet)) } },
        )
    }
    ui.confirmUnsub?.let { m ->
        AlertDialog(
            onDismissRequest = { post.confirmUnsubscribe(false) },
            title = { Text(stringResource(R.string.post_unsub_title, m.name)) },
            text = { Text(stringResource(R.string.post_unsub_body)) },
            confirmButton = { TextButton(onClick = { post.confirmUnsubscribe(true) }) { Text(stringResource(R.string.post_unsub)) } },
            dismissButton = { TextButton(onClick = { post.confirmUnsubscribe(false) }) { Text(stringResource(R.string.post_cancel)) } },
        )
    }
}

@Composable
private fun catLabel(c: String) = stringResource(
    when (c) {
        MailLogic.REPLY -> R.string.post_reply
        MailLogic.BULK -> R.string.post_bulk
        else -> R.string.post_info
    },
)

@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
private fun Overview(ui: PostUi, post: PostController, scroll: LazyListState) {
    val list = MailLogic.section(ui.mails, ui.tab)
    val yesterday = stringResource(R.string.post_yesterday)
    val now = Instant.now()
    val zone = ZoneId.systemDefault()
    androidx.compose.material3.pulltorefresh.PullToRefreshBox(isRefreshing = ui.syncing, onRefresh = { post.sync() }, modifier = Modifier.fillMaxSize()) {
    LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), scroll, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Row(Modifier.weight(1f).horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    MailLogic.CATEGORIES.forEach { c ->
                        FilterChip(ui.tab == c, { post.selectTab(c) }, { Text("${catLabel(c)} ${ui.counts[c] ?: 0}") })
                    }
                }
                IconButton(onClick = { post.sync() }, enabled = !ui.syncing) {
                    Icon(LineIcons.Refresh, stringResource(R.string.post_sync), tint = Jarvis.TextMuted)
                }
            }
        }
        if (ui.offline) item { OfflineNote(true, ui.asOf) }
        ui.error?.let { e -> item { Text(e, color = Jarvis.Error, style = MaterialTheme.typography.bodySmall) } }
        ui.toast?.let { t ->
            item {
                val text = when (t) {
                    "unsubscribed" -> stringResource(R.string.post_unsub_done)
                    else -> t
                }
                Text(text, color = Jarvis.Accent, style = MaterialTheme.typography.bodySmall, modifier = Modifier.clickable { post.toastShown() })
            }
        }
        ui.unsent.forEach { (id, d) ->
            item(key = "unsent-$id") {
                GlassCard(Modifier.fillMaxWidth().clickable { post.resume(id) }, padding = 10.dp, tone = Jarvis.Warn) {
                    MonoLabel(stringResource(R.string.post_unsent), color = Jarvis.Warn)
                    Text(d.subject.ifBlank { d.to }, color = Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
        if (ui.tab == MailLogic.BULK && list.isNotEmpty()) {
            item {
                GlassCard(Modifier.fillMaxWidth()) {
                    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        val n = MailLogic.bulkToArchive(ui.mails, ui.kept).size
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(stringResource(R.string.post_bulk_count, list.size), Modifier.weight(1f), color = Jarvis.Text)
                            Pill(stringResource(R.string.post_archive_all, n), strong = true, enabled = n > 0) { post.archiveBulk() }
                        }
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(stringResource(R.string.post_mark_read), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                            Switch(ui.markRead, { post.setMarkRead(it) })
                        }
                    }
                }
            }
        }
        if (list.isEmpty() && (ui.loaded || !ui.offline)) item { Text(stringResource(if (ui.loaded) R.string.post_empty else R.string.post_loading), color = Jarvis.TextMuted) }
        items(list, key = { it.id }) { m ->
            MailSwipe(m, post) { MailRow(m, MailLogic.timeLabel(m.date, now, zone, yesterday), ui, post) }
        }
    }
    }
}

/** Swipe right = Done (handled; leaves the list when the server confirmed), left = Archive (leaves at once, with Undo). */
@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
private fun MailSwipe(m: MailItem, post: PostController, content: @Composable () -> Unit) {
    val state = androidx.compose.material3.rememberSwipeToDismissBoxState(
        confirmValueChange = { v ->
            when (v) {
                androidx.compose.material3.SwipeToDismissBoxValue.StartToEnd -> post.done(m)
                androidx.compose.material3.SwipeToDismissBoxValue.EndToStart -> post.archive(listOf(m.id))
                else -> Unit
            }
            false
        },
    )
    androidx.compose.material3.SwipeToDismissBox(
        state,
        backgroundContent = {
            val right = state.dismissDirection == androidx.compose.material3.SwipeToDismissBoxValue.StartToEnd
            Row(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = if (right) Arrangement.Start else Arrangement.End) {
                Text(stringResource(if (right) R.string.post_done else R.string.post_archive), color = Jarvis.Accent, style = MaterialTheme.typography.labelLarge)
            }
        },
        content = { content() },
    )
}

@Composable
private fun MailRow(m: MailItem, time: String, ui: PostUi, post: PostController) {
    GlassCard(Modifier.fillMaxWidth().clickable { post.open(m) }, padding = 10.dp) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (m.category == MailLogic.BULK) Checkbox(m.id !in ui.kept, { post.toggleKeep(m.id) })
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        m.name, Modifier.weight(1f), color = Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        fontWeight = if (m.unread) FontWeight.Bold else FontWeight.Normal,
                    )
                    Text(time, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                }
                Text(m.subject, color = Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
                if (m.summary.isNotBlank()) {
                    Text(m.summary, color = Jarvis.TextMuted, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodySmall)
                }
            }
            if (m.category == MailLogic.BULK && m.unsubscribe != null && ui.settings.unsubscribe) {
                TextButton(onClick = { post.unsubscribe(m) }) { Text(stringResource(R.string.post_unsub)) }
            }
        }
    }
}

@Composable
private fun MailDetail(ui: PostUi, post: PostController) {
    val m = ui.open ?: return
    LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { post.close() }) { Text(stringResource(R.string.post_back)) }
                MonoLabel(catLabel(m.category), Modifier.weight(1f))
            }
        }
        item {
            Text(m.subject, color = Jarvis.Text, style = MaterialTheme.typography.titleMedium)
            Text("${m.name} · ${m.sender}", color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        }
        ui.error?.let { e -> item { Text(e, color = Jarvis.Error, style = MaterialTheme.typography.bodySmall) } }
        item {
            GlassCard(Modifier.fillMaxWidth()) {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    MonoLabel(stringResource(R.string.post_summary))
                    when {
                        ui.summarizing -> Text(stringResource(R.string.post_summarizing), color = Jarvis.TextMuted)
                        m.summary.isNotBlank() -> Text(m.summary, color = Jarvis.Text)
                        else -> TextButton(onClick = { post.summarize() }) { Text(stringResource(R.string.post_summarize)) }
                    }
                    if (ui.redacted.isNotBlank()) {
                        Text(stringResource(R.string.post_redacted, ui.redacted), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                if (m.id in ui.unsent) Pill(stringResource(R.string.post_continue_draft), strong = true) { post.resume(m.id) }
                else Pill(stringResource(if (ui.drafting) R.string.post_drafting else R.string.post_write_draft), strong = true, enabled = !ui.drafting) { post.draft() }
                Pill(stringResource(R.string.post_archive)) { post.archive(listOf(m.id)) }
                Pill(stringResource(R.string.post_done)) { post.done(m) }
            }
        }
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                MailLogic.CATEGORIES.filter { it != m.category }.forEach { c ->
                    TextButton(onClick = { post.move(m, c) }) { Text(stringResource(R.string.post_move_to, catLabel(c))) }
                }
                if (m.unsubscribe != null && ui.settings.unsubscribe) {
                    TextButton(onClick = { post.unsubscribe(m) }) { Text(stringResource(R.string.post_unsub)) }
                }
            }
        }
        item {
            MonoLabel(stringResource(R.string.post_original))
            Text(ui.body.ifBlank { stringResource(R.string.post_loading) }, color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium)
        }
    }
}

@Composable
private fun DraftEditor(ui: PostUi, post: PostController, onBack: () -> Unit) {
    val d = ui.draft ?: return
    LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = onBack) { Text(stringResource(R.string.post_back)) }
                MonoLabel(stringResource(R.string.post_draft_not_sent), Modifier.weight(1f), color = Jarvis.Warn)
            }
        }
        item { Text(stringResource(R.string.post_to, d.to), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) }
        item {
            TextField(d.subject, { post.editSubject(it) }, Modifier.fillMaxWidth(), singleLine = true, label = { Text(stringResource(R.string.post_subject)) })
        }
        item {
            TextField(d.body, { post.editDraft(it) }, Modifier.fillMaxWidth().heightIn(min = 200.dp))
        }
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Pill(stringResource(R.string.post_shorter), enabled = !ui.drafting) { post.draft("shorter") }
                Pill(stringResource(R.string.post_formal), enabled = !ui.drafting) { post.draft("formal") }
                Pill(stringResource(R.string.post_rewrite), enabled = !ui.drafting) { post.draft("rewrite") }
            }
        }
        if (ui.redacted.isNotBlank()) {
            item { Text(stringResource(R.string.post_sent_to_claude, ui.redacted), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) }
        }
        ui.error?.let { e -> item { Text(e, color = Jarvis.Error, style = MaterialTheme.typography.bodySmall) } }
        if (MailLogic.hasPlaceholder(d.body) || MailLogic.hasPlaceholder(d.subject)) {
            item { Text(stringResource(R.string.post_placeholder_left), color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall) }
        }
        item {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.clickable { post.setReviewed(!ui.reviewed) }) {
                Checkbox(ui.reviewed, { post.setReviewed(it) })
                Text(stringResource(R.string.post_reviewed), color = Jarvis.Text)
            }
        }
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                Pill(stringResource(R.string.post_send), strong = true, enabled = MailLogic.canSend(ui.reviewed, d)) { post.send() }
                TextButton(onClick = { post.deleteDraft() }) { Text(stringResource(R.string.post_discard_draft)) }
                Text(stringResource(R.string.post_send_hint), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}
