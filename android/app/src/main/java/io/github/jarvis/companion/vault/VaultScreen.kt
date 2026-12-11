package io.github.jarvis.companion.vault

import android.app.Activity
import android.graphics.BitmapFactory
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.Checkbox
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.FileProvider
import io.github.jarvis.companion.R
import java.io.File

private fun human(n: Long) = when {
    n < 1024 -> "$n B"
    n < 1 shl 20 -> "${n / 1024} KB"
    else -> "%.1f MB".format(n / 1048576.0)
}

@Composable
fun VaultScreen(vm: VaultViewModel, activity: Activity, onDone: () -> Unit) {
    val ui by vm.ui.collectAsState()
    val view by vm.view.collectAsState()
    val ctx = LocalContext.current
    val keys = remember { VaultKeys(ctx) }

    LaunchedEffect(ui.importDone) {
        if (ui.importDone) {
            ui.message?.let { Toast.makeText(ctx, it, Toast.LENGTH_SHORT).show() }
            onDone()
        }
    }

    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(R.string.vault_title), style = MaterialTheme.typography.headlineSmall, modifier = Modifier.weight(1f))
            if (ui.phase == VaultPhase.UNLOCKED) TextButton(onClick = vm::lock) { Text(stringResource(R.string.vault_lock)) }
            TextButton(onClick = onDone) { Text(stringResource(R.string.vault_close)) }
        }
        ui.busy?.let {
            LinearProgressIndicator(Modifier.fillMaxWidth())
            Text(it, style = MaterialTheme.typography.bodySmall)
        }
        if (!ui.importDone) ui.message?.let { m ->
            Card(Modifier.fillMaxWidth()) {
                Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(m, Modifier.weight(1f))
                    TextButton(onClick = vm::dismissMessage) { Text(stringResource(R.string.ok)) }
                }
            }
        }
        if (ui.pending != null && ui.phase != VaultPhase.UNLOCKED) {
            Text(stringResource(R.string.vault_pending, ui.pending!!.uris.size.coerceAtLeast(1)), style = MaterialTheme.typography.bodyMedium)
        }
        when (ui.phase) {
            VaultPhase.LOADING -> LinearProgressIndicator(Modifier.fillMaxWidth())
            VaultPhase.NOT_PAIRED -> Text(stringResource(R.string.vault_not_paired))
            VaultPhase.OFFLINE -> OutlinedButton(onClick = vm::refresh) { Text(stringResource(R.string.vault_retry)) }
            VaultPhase.SETUP -> SetupPane(vm, ui.busy != null)
            VaultPhase.LOCKED -> LockedPane(vm, ui, ui.busy != null) {
                keys.authenticate(activity, ctx.getString(R.string.vault_title), ctx.getString(R.string.vault_bio_sub)) { ok, _ -> if (ok) vm.unlockQuick() }
            }
            VaultPhase.UNLOCKED -> UnlockedPane(vm, ui, keys, activity)
        }
    }
    view?.let { ViewerDialog(it, vm) }
}

@Composable
private fun PassField(value: String, onChange: (String) -> Unit, label: Int) {
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        label = { Text(stringResource(label)) },
        visualTransformation = PasswordVisualTransformation(),
        singleLine = true,
        modifier = Modifier.fillMaxWidth(),
    )
}

@Composable
private fun SetupPane(vm: VaultViewModel, busy: Boolean) {
    var pass by remember { mutableStateOf("") }
    var confirm by remember { mutableStateOf("") }
    var hint by rememberSaveable { mutableStateOf("") }
    var understood by rememberSaveable { mutableStateOf(false) }
    Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(stringResource(R.string.vault_setup_intro))
        Text(stringResource(R.string.vault_setup_warning), color = MaterialTheme.colorScheme.error)
        Text(stringResource(R.string.vault_setup_chat_note), style = MaterialTheme.typography.bodySmall)
        PassField(pass, { pass = it }, R.string.vault_passphrase)
        PassField(confirm, { confirm = it }, R.string.vault_passphrase_again)
        OutlinedTextField(hint, { hint = it }, label = { Text(stringResource(R.string.vault_hint)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
        Row(verticalAlignment = Alignment.CenterVertically) {
            Checkbox(understood, { understood = it })
            Text(stringResource(R.string.vault_understood))
        }
        Button(
            onClick = { vm.setup(pass.toCharArray(), confirm.toCharArray(), hint); pass = ""; confirm = "" },
            enabled = understood && !busy && pass.isNotEmpty(),
        ) { Text(stringResource(R.string.vault_create)) }
    }
}

@Composable
private fun LockedPane(vm: VaultViewModel, ui: VaultUi, busy: Boolean, onQuick: () -> Unit) {
    var pass by remember { mutableStateOf("") }
    var asked by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(ui.quickUnlock) {
        if (ui.quickUnlock && !asked) { asked = true; onQuick() }
    }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(stringResource(R.string.vault_locked))
        if (ui.hint.isNotBlank()) Text(stringResource(R.string.vault_hint_shown, ui.hint), style = MaterialTheme.typography.bodySmall)
        PassField(pass, { pass = it }, R.string.vault_passphrase)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { vm.unlock(pass.toCharArray()); pass = "" }, enabled = pass.isNotEmpty() && !busy) { Text(stringResource(R.string.vault_unlock)) }
            if (ui.quickUnlock) OutlinedButton(onClick = onQuick, enabled = !busy) { Text(stringResource(R.string.vault_unlock_bio)) }
        }
    }
}

@Composable
private fun UnlockedPane(vm: VaultViewModel, ui: VaultUi, keys: VaultKeys, activity: Activity) {
    val ctx = LocalContext.current
    var noteOpen by remember { mutableStateOf(false) }
    var changeOpen by remember { mutableStateOf(false) }
    var renaming by remember { mutableStateOf<VaultEntry?>(null) }
    var deleting by remember { mutableStateOf<VaultEntry?>(null) }
    var photo by remember { mutableStateOf<File?>(null) }
    val busy = ui.busy != null

    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris -> if (uris.isNotEmpty()) vm.addUris(uris) }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val f = photo
        photo = null
        if (f != null) { if (ok) vm.addPhoto(f) else VaultFiles.wipe(f) }
    }

    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Button(onClick = { pick.launch(arrayOf("*/*")) }, enabled = !busy) { Text(stringResource(R.string.vault_add_file)) }
        OutlinedButton(onClick = {
            val f = VaultFiles.newPhoto(ctx)
            photo = f
            camera.launch(FileProvider.getUriForFile(ctx, ctx.packageName + ".files", f))
        }, enabled = !busy) { Text(stringResource(R.string.vault_add_photo)) }
        OutlinedButton(onClick = { noteOpen = true }, enabled = !busy) { Text(stringResource(R.string.vault_add_note)) }
    }
    LazyColumn(Modifier.fillMaxWidth().heightIn(max = 2000.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (ui.items.isEmpty()) item { Text(stringResource(R.string.vault_empty), style = MaterialTheme.typography.bodyMedium) }
        items(ui.items, key = { it.id }) { e ->
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(12.dp)) {
                    Text("🔒 " + (e.name ?: stringResource(R.string.vault_hidden_item)) + if (e.hidden) "  " + stringResource(R.string.vault_hidden_tag) else "", style = MaterialTheme.typography.titleSmall)
                    Text("${human(e.size)} · ${e.createdAt.take(10)}", style = MaterialTheme.typography.bodySmall)
                    Row {
                        TextButton(onClick = { vm.open(e) }, enabled = !busy) { Text(stringResource(R.string.vault_open)) }
                        TextButton(onClick = { renaming = e }, enabled = !busy && e.name != null) { Text(stringResource(R.string.vault_rename)) }
                        TextButton(onClick = { deleting = e }, enabled = !busy) { Text(stringResource(R.string.vault_delete)) }
                    }
                }
            }
        }
        item {
            Column(Modifier.padding(top = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (keys.canQuickUnlock()) Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(R.string.vault_quick_toggle), Modifier.weight(1f))
                    Switch(ui.quickUnlock, { on ->
                        if (!on) vm.disableQuickUnlock()
                        else keys.authenticate(activity, ctx.getString(R.string.vault_title), ctx.getString(R.string.vault_bio_sub)) { ok, _ -> if (ok) vm.enableQuickUnlock() }
                    })
                }
                OutlinedButton(onClick = { changeOpen = true }, enabled = !busy) { Text(stringResource(R.string.vault_change_pass)) }
                Text(stringResource(R.string.vault_footer), style = MaterialTheme.typography.bodySmall)
            }
        }
    }

    if (noteOpen) NoteDialog(onDismiss = { noteOpen = false }) { t, body, hidden -> noteOpen = false; vm.addNote(t, body, hidden) }
    renaming?.let { e -> RenameDialog(e, onDismiss = { renaming = null }) { n, h -> renaming = null; vm.rename(e, n, h) } }
    deleting?.let { e ->
        AlertDialog(
            onDismissRequest = { deleting = null },
            title = { Text(stringResource(R.string.vault_delete_q, e.name ?: stringResource(R.string.vault_hidden_item))) },
            text = { Text(stringResource(R.string.vault_delete_body)) },
            confirmButton = { Button(onClick = { deleting = null; vm.delete(e) }) { Text(stringResource(R.string.vault_delete)) } },
            dismissButton = { TextButton(onClick = { deleting = null }) { Text(stringResource(R.string.cancel)) } },
        )
    }
    if (changeOpen) ChangePassDialog(onDismiss = { changeOpen = false }) { o, n, c -> changeOpen = false; vm.changePassphrase(o, n, c) }
}

@Composable
private fun NoteDialog(onDismiss: () -> Unit, onSave: (String, String, Boolean) -> Unit) {
    var title by remember { mutableStateOf("") }
    var body by remember { mutableStateOf("") }
    var hidden by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.vault_add_note)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(title, { title = it }, label = { Text(stringResource(R.string.vault_name)) }, singleLine = true)
                OutlinedTextField(body, { body = it }, label = { Text(stringResource(R.string.vault_note_text)) }, minLines = 4, maxLines = 10)
                Row(verticalAlignment = Alignment.CenterVertically) { Checkbox(hidden, { hidden = it }); Text(stringResource(R.string.vault_hide_name)) }
            }
        },
        confirmButton = { Button(onClick = { onSave(title, body, hidden) }, enabled = body.isNotBlank()) { Text(stringResource(R.string.vault_save)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}

@Composable
private fun RenameDialog(e: VaultEntry, onDismiss: () -> Unit, onSave: (String, Boolean) -> Unit) {
    var name by remember { mutableStateOf(e.name.orEmpty()) }
    var hidden by remember { mutableStateOf(e.hidden) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.vault_rename)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(name, { name = it }, label = { Text(stringResource(R.string.vault_name)) }, singleLine = true)
                Row(verticalAlignment = Alignment.CenterVertically) { Checkbox(hidden, { hidden = it }); Text(stringResource(R.string.vault_hide_name)) }
            }
        },
        confirmButton = { Button(onClick = { onSave(name, hidden) }, enabled = name.isNotBlank()) { Text(stringResource(R.string.vault_save)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}

@Composable
private fun ChangePassDialog(onDismiss: () -> Unit, onSave: (CharArray, CharArray, CharArray) -> Unit) {
    var old by remember { mutableStateOf("") }
    var new by remember { mutableStateOf("") }
    var confirm by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.vault_change_pass)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.vault_change_body), style = MaterialTheme.typography.bodySmall)
                PassField(old, { old = it }, R.string.vault_passphrase_old)
                PassField(new, { new = it }, R.string.vault_passphrase_new)
                PassField(confirm, { confirm = it }, R.string.vault_passphrase_again)
            }
        },
        confirmButton = { Button(onClick = { onSave(old.toCharArray(), new.toCharArray(), confirm.toCharArray()) }, enabled = old.isNotEmpty() && new.isNotEmpty()) { Text(stringResource(R.string.vault_save)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel)) } },
    )
}

/** Decrypted view: text or image from memory; "Save a copy" writes through SAF (no temp file). */
@Composable
private fun ViewerDialog(v: VaultView, vm: VaultViewModel) {
    val ctx = LocalContext.current
    val save = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument(v.entry.mime)) { uri ->
        if (uri != null) runCatching { ctx.contentResolver.openOutputStream(uri)?.use { it.write(v.bytes) } }
            .onSuccess { Toast.makeText(ctx, ctx.getString(R.string.vault_exported), Toast.LENGTH_SHORT).show() }
    }
    Dialog(onDismissRequest = vm::closeView, properties = DialogProperties(usePlatformDefaultWidth = false, securePolicy = androidx.compose.ui.window.SecureFlagPolicy.SecureOn)) {
        Card(Modifier.fillMaxSize().padding(12.dp)) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("🔒 " + v.name, style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
                    TextButton(onClick = vm::closeView) { Text(stringResource(R.string.vault_close)) }
                }
                Column(Modifier.weight(1f).verticalScroll(rememberScrollState())) {
                    val mime = v.entry.mime
                    when {
                        mime.startsWith("text/") || mime == "application/json" ->
                            SelectionContainer { Text(String(v.bytes, Charsets.UTF_8), fontFamily = FontFamily.Monospace) }
                        mime.startsWith("image/") -> {
                            val bmp = remember(v) { BitmapFactory.decodeByteArray(v.bytes, 0, v.bytes.size) }
                            if (bmp != null) Image(bmp.asImageBitmap(), v.name, Modifier.fillMaxWidth()) else Text(stringResource(R.string.vault_no_preview))
                        }
                        else -> Text(stringResource(R.string.vault_no_preview))
                    }
                }
                Row {
                    Button(onClick = { save.launch(v.name) }) { Text(stringResource(R.string.vault_export)) }
                    Spacer(Modifier.width(8.dp))
                    Text(stringResource(R.string.vault_export_note), style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }
}
