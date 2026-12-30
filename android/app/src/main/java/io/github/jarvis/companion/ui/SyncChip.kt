package io.github.jarvis.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.AsOfLogic
import io.github.jarvis.companion.data.OutboxItem
import io.github.jarvis.companion.data.OutboxLogic
import io.github.jarvis.companion.data.QueueTrouble
import kotlinx.coroutines.delay
import io.github.jarvis.companion.ui.kit.AlertDialog
import io.github.jarvis.companion.ui.kit.ModalBottomSheet

/** Which string a queued write's kind shows ("Message", "Shopping", ...). */
private fun kindRes(kind: String): Int = when {
    kind == "chat" || kind == "reply" || kind == "remind" -> R.string.sync_kind_chat
    kind == "shopping" || kind == "shop_edit" -> R.string.sync_kind_shopping
    kind == "capture" -> R.string.cap_title
    kind == "mail_archive" -> R.string.sync_kind_mail_archive
    kind == "note" || kind == "idea" || kind == "journal" -> R.string.sync_kind_note
    kind.startsWith("money") || kind == "expense" -> R.string.sync_kind_money
    kind.startsWith("upload") -> R.string.sync_kind_upload
    else -> R.string.sync_kind_other
}

/**
 * The one sync chip of the app: "3 waiting · synced 4 min ago"; tapping it opens the list of queued writes with
 * Retry / Discard per item. Hidden while nothing is queued.
 */
@Composable
fun SyncChip(vm: AppViewModel, modifier: Modifier = Modifier) {
    val offline by vm.offline.state.collectAsStateWithLifecycle()
    val money by vm.money.state.collectAsStateWithLifecycle()
    val uploads = vm.uploads.index.all().size
    // recomputed when any source's state changes (the keys), not on a timer
    val items = remember(offline.pending, money.pending, uploads) { vm.outbox.items() }
    val chip = OutboxLogic.chip(items, vm.outbox.lastSynced, System.currentTimeMillis()) ?: return
    var open by remember { mutableStateOf(false) }
    // a write that goes straight through is queued for a moment only: no chip flashing at every tick
    var waited by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { delay(1_500); waited = true }
    if (!waited && !open && chip.failed == 0) return
    val text = buildString {
        append(if (chip.failed > 0) stringResource(R.string.sync_chip_failed, chip.count, chip.failed) else stringResource(R.string.sync_chip, chip.count))
        append(" · ")
        append(chip.agoMin?.let { stringResource(R.string.sync_last, it) } ?: stringResource(R.string.sync_never))
    }
    Row(
        modifier.clip(RoundedCornerShape(50)).background(Jarvis.Panel).clickable { open = true }.padding(horizontal = 12.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) { MonoLabel(text, color = if (chip.failed > 0) MaterialTheme.colorScheme.error else Jarvis.Accent) }
    if (open) SyncSheet(items, onRetry = { vm.outbox.retry(it) }, onDiscard = { vm.outbox.discard(it) }, onRetryAll = { vm.outbox.retryAll() }) { open = false }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SyncSheet(items: List<OutboxItem>, onRetry: (OutboxItem) -> Unit, onDiscard: (OutboxItem) -> Unit, onRetryAll: () -> Unit, onDismiss: () -> Unit) {
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 16.dp).navigationBarsPadding(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
                Text(stringResource(R.string.sync_title), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
                if (items.isNotEmpty()) TextButton(onClick = onRetryAll) { Text(stringResource(R.string.sync_retry_all)) }
            }
            if (items.isEmpty()) Text(stringResource(R.string.sync_empty), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            items.forEach { item ->
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        MonoLabel(stringResource(kindRes(item.kind)) + if (item.failed) " · " + stringResource(R.string.sync_failed) else "", color = if (item.failed) MaterialTheme.colorScheme.error else Jarvis.TextMuted)
                        Text(item.label, color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium, maxLines = 2)
                    }
                    TextButton(onClick = { onRetry(item) }) { Text(stringResource(R.string.sync_retry)) }
                    TextButton(onClick = { onDiscard(item) }) { Text(stringResource(R.string.sync_discard)) }
                }
            }
        }
    }
}

/** "as of 14:32 · offline" under data that came from the cache because the server was unreachable; nothing for fresh data. */
@Composable
fun AsOfMarker(asOf: Long, stale: Boolean, modifier: Modifier = Modifier) {
    if (!AsOfLogic.visible(stale) || asOf <= 0) return
    MonoLabel(stringResource(R.string.asof_offline, AsOfLogic.hm(asOf)), modifier.padding(horizontal = 16.dp, vertical = 2.dp), color = Jarvis.TextMuted)
}

/**
 * Tells "no connection" apart from "nothing there": "as of 14:32 · offline" over data that is still shown, "Offline, not
 * loaded yet" when this phone never got any ([asOf] = 0). Nothing while the server answers.
 */
@Composable
fun OfflineNote(offline: Boolean, asOf: Long, modifier: Modifier = Modifier) {
    if (!offline) return
    if (asOf > 0) AsOfMarker(asOf, true, modifier)
    else MonoLabel(stringResource(R.string.offline_not_loaded), modifier.padding(horizontal = 16.dp, vertical = 2.dp), color = Jarvis.TextMuted)
}

/** Pairing with another person or server while unsent changes of the last one are on the phone. */
@Composable
fun PairAskDialog(count: Int, answer: (drop: Boolean) -> Unit) {
    AlertDialog(
        onDismissRequest = { answer(false) },
        title = { Text(stringResource(R.string.pair_ask_title)) },
        text = { Text(stringResource(R.string.pair_ask_text, count)) },
        confirmButton = { TextButton(onClick = { answer(true) }) { Text(stringResource(R.string.pair_ask_drop)) } },
        dismissButton = { TextButton(onClick = { answer(false) }) { Text(stringResource(R.string.cancel)) } },
    )
}

/** Unsent changes could not be read or not be written: said once, in a dialog that waits for the user. */
@Composable
fun QueueTroubleDialog() {
    val kind by QueueTrouble.state.collectAsStateWithLifecycle()
    val k = kind ?: return
    AlertDialog(
        onDismissRequest = QueueTrouble::seen,
        title = { Text(stringResource(R.string.queue_trouble_title)) },
        text = { Text(stringResource(if (k == QueueTrouble.Kind.DAMAGED) R.string.queue_damaged else R.string.queue_not_saved)) },
        confirmButton = { TextButton(onClick = QueueTrouble::seen) { Text(stringResource(android.R.string.ok)) } },
    )
}
