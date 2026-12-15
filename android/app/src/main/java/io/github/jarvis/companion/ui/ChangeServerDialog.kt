package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.ServerChange
import io.github.jarvis.companion.data.ServerChangeResult

/** "Change server": enter a new address, check it with the existing token, then switch without re-pairing. */
@Composable
fun ChangeServerDialog(vm: AppViewModel, onRepair: () -> Unit, onDismiss: () -> Unit) {
    val state by vm.state.collectAsStateWithLifecycle()
    val result by vm.serverChange.collectAsStateWithLifecycle()
    val busy by vm.serverChanging.collectAsStateWithLifecycle()
    var input by remember { mutableStateOf("") }
    DisposableEffect(Unit) { onDispose { vm.resetServerChange() } }

    val done = result is ServerChangeResult.Ok
    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text(stringResource(R.string.srv_change)) },
        text = {
            Column {
                val old = if (done) "" else ServerChange.hostLabel(state.serverUrl)
                if (!done) Text(stringResource(R.string.srv_change_current, old))
                if (!done) OutlinedTextField(
                    value = input, onValueChange = { input = it; vm.resetServerChange() },
                    label = { Text(stringResource(R.string.srv_change_hint)) }, singleLine = true, enabled = !busy,
                )
                val msg = when (val r = result) {
                    is ServerChangeResult.Ok -> stringResource(R.string.srv_change_done, ServerChange.hostLabel(r.url))
                    ServerChangeResult.Invalid -> stringResource(R.string.srv_change_invalid)
                    ServerChangeResult.Same -> stringResource(R.string.srv_change_same)
                    ServerChangeResult.NeedsRepair -> stringResource(R.string.srv_change_repair)
                    is ServerChangeResult.Failed -> stringResource(R.string.srv_change_failed, r.message)
                    null -> if (busy) stringResource(R.string.srv_change_checking) else null
                }
                msg?.let { Text(it) }
            }
        },
        confirmButton = {
            when {
                done -> TextButton(onClick = onDismiss) { Text(stringResource(R.string.srv_change_ok)) }
                result == ServerChangeResult.NeedsRepair -> TextButton(onClick = { onDismiss(); onRepair() }) { Text(stringResource(R.string.srv_repair)) }
                else -> TextButton(enabled = !busy && input.isNotBlank(), onClick = { vm.changeServer(input) }) { Text(stringResource(R.string.srv_change_test)) }
            }
        },
        dismissButton = { if (!done) TextButton(enabled = !busy, onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}
