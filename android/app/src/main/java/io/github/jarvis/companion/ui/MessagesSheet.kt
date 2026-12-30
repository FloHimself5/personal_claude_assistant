package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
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
import io.github.jarvis.companion.data.MessageLine
import io.github.jarvis.companion.data.MessagesLogic
import io.github.jarvis.companion.ui.kit.TextField

/** Write to the other Jarvis: the last message each way, a text field and Send (`/messages/latest`, `/messages/send`). */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
fun MessagesSheet(c: ToolSheetsController, onDismiss: () -> Unit) {
    val ui by c.messages.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { c.refreshMessages() }
    var text by rememberSaveable { mutableStateOf("") }
    var picked by rememberSaveable { mutableStateOf<String?>(null) }
    val view = ui.view
    val recipients = view?.to.orEmpty()
    val to = picked?.takeIf { it in recipients } ?: recipients.firstOrNull()
    ToolSheetFrame(stringResource(R.string.tool_messages_name), onDismiss, typed = text) {
        ui.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
        if (view != null && view.received == null && view.sent == null) {
            Text(stringResource(R.string.ts_msg_none), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
        }
        view?.received?.let { Line(stringResource(R.string.ts_msg_from, it.person), it) }
        view?.sent?.let { Line(stringResource(R.string.ts_msg_to, it.person), it) }
        if (view != null && recipients.isEmpty()) {
            Text(stringResource(R.string.ts_msg_nobody), Modifier.padding(top = 8.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        } else if (to != null) {
            if (recipients.size > 1) {
                FlowRow(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    recipients.forEach { p -> Pill(p, selected = p == to) { picked = p } }
                }
            }
            TextField(
                text, { text = it }, Modifier.fillMaxWidth().padding(top = 10.dp),
                placeholder = { Text(stringResource(R.string.ts_msg_hint, to), color = Jarvis.TextMuted) },
                minLines = 2,
            )
            ui.sentTo?.let { Text(stringResource(R.string.ts_msg_sent, it), Modifier.padding(top = 6.dp), color = Jarvis.Ok, style = MaterialTheme.typography.bodySmall) }
            Pill(stringResource(R.string.ts_msg_send), Modifier.padding(top = 8.dp), strong = true, enabled = MessagesLogic.canSend(text) && !ui.sending) {
                c.sendMessage(text, to) { text = "" }
            }
        }
    }
}

@Composable
private fun Line(label: String, m: MessageLine) {
    MonoLabel(label, Modifier.padding(top = 10.dp), color = if (m.unread) Jarvis.Accent else Jarvis.TextMuted)
    Text(m.text, color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium)
}
