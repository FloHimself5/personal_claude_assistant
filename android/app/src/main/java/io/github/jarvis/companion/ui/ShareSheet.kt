package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.share.Destination
import io.github.jarvis.companion.share.ShareParser
import io.github.jarvis.companion.ui.kit.AlertDialog
import io.github.jarvis.companion.ui.kit.Button
import io.github.jarvis.companion.ui.kit.FilterChip
import io.github.jarvis.companion.ui.kit.TextField

/** Note + destination for shared files/text; Send uploads (with progress) and then shows the chat. */
@Composable
fun ShareSheet(draft: ShareDraft, upload: Float?, vm: AppViewModel) {
    val req = draft.request
    AlertDialog(
        onDismissRequest = { if (!draft.busy) vm.cancelShare() },
        title = { Text(stringResource(R.string.ui_send_to_jarvis)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                val what = buildList {
                    if (req.items.isNotEmpty()) add(if (req.items.size == 1) "1 file" else "${req.items.size} files")
                    if (req.text.isNotBlank()) add("text")
                }.joinToString(" + ")
                Text(what, style = MaterialTheme.typography.labelLarge)
                if (req.text.isNotBlank()) {
                    Text(req.text, style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
                }
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Destination.entries.forEach { d ->
                        FilterChip(
                            selected = draft.dest == d,
                            onClick = { vm.editShare(dest = d) },
                            label = { Text(d.label) },
                            enabled = !draft.busy,
                        )
                    }
                }
                TextField(
                    value = draft.note,
                    onValueChange = { vm.editShare(note = it) },
                    label = { Text(stringResource(R.string.ui_note_optional)) },
                    enabled = !draft.busy,
                    modifier = Modifier.fillMaxWidth(),
                    maxLines = 4,
                )
                val preview = ShareParser.message(draft.dest, draft.note, "")
                if (preview.isNotBlank() && draft.dest != Destination.ASK) {
                    Text(stringResource(R.string.ui_sends_preview, preview.lines().first()), style = MaterialTheme.typography.labelSmall)
                }
                if (ShareParser.toVault(draft.dest, draft.note, req.items.isNotEmpty())) {
                    Text(stringResource(R.string.vault_share_hint), style = MaterialTheme.typography.labelSmall)
                }
                if (draft.busy) {
                    if (upload != null) LinearProgressIndicator(progress = { upload }, modifier = Modifier.fillMaxWidth().padding(top = 4.dp))
                    else LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 4.dp))
                }
            }
        },
        confirmButton = {
            Button(onClick = { vm.submitShare() }, enabled = !draft.busy) { Text(stringResource(R.string.ui_send)) }
        },
        dismissButton = {
            TextButton(onClick = { vm.cancelShare() }, enabled = !draft.busy) { Text(stringResource(R.string.cancel)) }
        },
    )
}
