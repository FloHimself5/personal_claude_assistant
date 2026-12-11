package io.github.jarvis.companion.vault

import android.app.Activity
import android.graphics.BitmapFactory
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.SecureFlagPolicy
import androidx.core.content.FileProvider
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.glass
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.jarvisBackground
import java.io.File

/**
 * The vault, laid out like the other app pages: a top bar (title, lock, overflow), the item list with one "Add"
 * button, sheets for adding and for one item. Setup and unlock are their own calm screens. Every text uses the
 * Jarvis tokens (text / muted / accent on the gradient or the panel), so it reads in light and dark mode.
 */
@Composable
fun VaultScreen(vm: VaultViewModel, activity: Activity, onDone: () -> Unit) {
    val ui by vm.ui.collectAsState()
    val view by vm.view.collectAsState()
    val ctx = LocalContext.current
    val keys = remember { VaultKeys(ctx) }
    var about by remember { mutableStateOf(false) }
    var changeOpen by remember { mutableStateOf(false) }

    LaunchedEffect(ui.importDone) {
        if (ui.importDone) {
            ui.message?.let { Toast.makeText(ctx, it, Toast.LENGTH_SHORT).show() }
            onDone()
        }
    }
    val quick = { keys.authenticate(activity, ctx.getString(R.string.vault_title), ctx.getString(R.string.vault_bio_sub)) { ok, _ -> if (ok) vm.unlockQuick() } }

    Box(Modifier.fillMaxSize().jarvisBackground()) {
        CompositionLocalProvider(LocalContentColor provides Jarvis.Text) {
            Column(Modifier.fillMaxSize().safeDrawingPadding()) {
                TopBar(
                    unlocked = ui.phase == VaultPhase.UNLOCKED,
                    onBack = onDone,
                    onLock = vm::lock,
                    menu = { close ->
                        if (ui.phase == VaultPhase.UNLOCKED) {
                            MenuItem(R.string.vault_change_pass) { close(); changeOpen = true }
                            MenuItem(R.string.vault_lock_now) { close(); vm.lock() }
                            if (ui.canQuickUnlock) MenuItem(R.string.vault_quick_toggle, checked = ui.quickUnlock) {
                                close()
                                if (ui.quickUnlock) vm.disableQuickUnlock()
                                else keys.authenticate(activity, ctx.getString(R.string.vault_title), ctx.getString(R.string.vault_bio_sub)) { ok, _ -> if (ok) vm.enableQuickUnlock() }
                            }
                        }
                        MenuItem(R.string.vault_about) { close(); about = true }
                    },
                )
                Status(ui, vm)
                Box(Modifier.weight(1f).fillMaxWidth()) {
                    when (ui.phase) {
                        VaultPhase.LOADING -> Calm { LinearProgressIndicator(Modifier.fillMaxWidth(), color = Jarvis.Accent) }
                        VaultPhase.NOT_PAIRED -> Calm { Body(stringResource(R.string.vault_not_paired)) }
                        VaultPhase.OFFLINE -> Calm {
                            Body(stringResource(R.string.vault_err_offline))
                            OutlinedButton(onClick = vm::refresh) { Text(stringResource(R.string.vault_retry), color = Jarvis.Text) }
                        }
                        VaultPhase.SETUP -> SetupScreen(vm, ui.busy != null)
                        VaultPhase.LOCKED -> UnlockScreen(vm, ui, ui.busy != null, quick)
                        VaultPhase.UNLOCKED -> ItemsScreen(vm, ui)
                    }
                }
            }
        }
    }
    if (about) AboutDialog { about = false }
    if (changeOpen) ChangePassDialog(onDismiss = { changeOpen = false }) { o, n, c -> changeOpen = false; vm.changePassphrase(o, n, c) }
    view?.let { ViewerDialog(it, vm) }
}

// ---- frame ---------------------------------------------------------------------------------------

@Composable
private fun TopBar(unlocked: Boolean, onBack: () -> Unit, onLock: () -> Unit, menu: @Composable ColumnScope.(close: () -> Unit) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.vault_close), tint = Jarvis.Text) }
        Text(stringResource(R.string.vault_title), style = MaterialTheme.typography.headlineSmall, color = Jarvis.Text, modifier = Modifier.weight(1f))
        if (unlocked) IconButton(onClick = onLock) { Icon(Icons.Default.Lock, stringResource(R.string.vault_lock), tint = Jarvis.Accent) }
        Box {
            IconButton(onClick = { open = true }) { Icon(Icons.Default.MoreVert, stringResource(R.string.vault_more), tint = Jarvis.Text) }
            DropdownMenu(open, { open = false }, containerColor = Jarvis.Panel) { menu { open = false } }
        }
    }
}

@Composable
private fun MenuItem(label: Int, checked: Boolean? = null, onClick: () -> Unit) = DropdownMenuItem(
    text = { Text(stringResource(label), color = Jarvis.Text) },
    onClick = onClick,
    trailingIcon = if (checked == true) ({ Icon(Icons.Default.Check, null, tint = Jarvis.Accent) }) else null,
)

/** Busy line, a message (error / done) and files waiting for the unlock. */
@Composable
private fun Status(ui: VaultUi, vm: VaultViewModel) {
    Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        ui.busy?.let {
            LinearProgressIndicator(Modifier.fillMaxWidth(), color = Jarvis.Accent)
            Text(it, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        }
        if (!ui.importDone) ui.message?.let { m ->
            VaultCard(Modifier.fillMaxWidth(), padding = 4.dp) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(m, Modifier.weight(1f).padding(start = 10.dp), color = Jarvis.Text)
                    IconButton(onClick = vm::dismissMessage) { Icon(Icons.Default.Close, stringResource(R.string.ok), tint = Jarvis.TextMuted) }
                }
            }
        }
        if (ui.pending != null && ui.phase != VaultPhase.UNLOCKED) {
            Text(stringResource(R.string.vault_pending, ui.pending.uris.size.coerceAtLeast(1)), color = Jarvis.Accent, style = MaterialTheme.typography.bodyMedium)
        }
    }
}

/** A centred, narrow column: setup, unlock and the other non-list states. */
@Composable
private fun Calm(content: @Composable ColumnScope.() -> Unit) {
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 24.dp, vertical = 16.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(14.dp, Alignment.CenterVertically),
    ) {
        Column(Modifier.widthIn(max = 420.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(14.dp), content = content)
    }
}

/** Like the app's glass cards, but filled with the opaque panel: translucent glass near the top of the gradient
 *  drops muted text below 4.5:1 (VaultLookTest). */
@Composable
private fun VaultCard(modifier: Modifier = Modifier, padding: Dp = 14.dp, onClick: (() -> Unit)? = null, content: @Composable ColumnScope.() -> Unit) {
    Column(
        modifier.glass(fill = Jarvis.Panel).then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier).padding(padding),
        content = content,
    )
}

@Composable
private fun Badge(glyph: String = "🔒") {
    Box(Modifier.size(72.dp).background(Jarvis.SurfaceStrong, CircleShape), contentAlignment = Alignment.Center) { Text(glyph, fontSize = 32.sp) }
}

@Composable
private fun Title(text: String) = Text(text, style = MaterialTheme.typography.titleLarge, color = Jarvis.Text, textAlign = TextAlign.Center)

@Composable
private fun Body(text: String, modifier: Modifier = Modifier, center: Boolean = true) =
    Text(text, modifier, style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted, textAlign = if (center) TextAlign.Center else TextAlign.Start)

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
private fun accentButton() = ButtonDefaults.buttonColors(containerColor = Jarvis.Accent, contentColor = Jarvis.OnAccent)

// ---- setup / unlock ----------------------------------------------------------------------------------

@Composable
private fun SetupScreen(vm: VaultViewModel, busy: Boolean) {
    var pass by remember { mutableStateOf("") }
    var confirm by remember { mutableStateOf("") }
    var hint by rememberSaveable { mutableStateOf("") }
    var understood by rememberSaveable { mutableStateOf(false) }
    Calm {
        Badge()
        Title(stringResource(R.string.vault_setup_title))
        Body(stringResource(R.string.vault_setup_intro))
        PassField(pass, { pass = it }, R.string.vault_passphrase)
        PassField(confirm, { confirm = it }, R.string.vault_passphrase_again)
        OutlinedTextField(hint, { hint = it }, label = { Text(stringResource(R.string.vault_hint)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
        // the whole row (box and label) toggles; the label is the warning itself
        Row(
            Modifier.fillMaxWidth().toggleable(understood, role = Role.Checkbox, onValueChange = { understood = it }).padding(vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Checkbox(
                understood, null,
                colors = CheckboxDefaults.colors(checkedColor = Jarvis.Accent, uncheckedColor = Jarvis.TextMuted, checkmarkColor = Jarvis.OnAccent),
            )
            Spacer(Modifier.size(12.dp))
            Text(stringResource(R.string.vault_understood), Modifier.weight(1f), color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium)
        }
        Button(
            onClick = { vm.setup(pass.toCharArray(), confirm.toCharArray(), hint); pass = ""; confirm = "" },
            enabled = understood && !busy && pass.isNotEmpty(),
            colors = accentButton(),
            modifier = Modifier.fillMaxWidth(),
        ) { Text(stringResource(R.string.vault_create)) }
    }
}

@Composable
private fun UnlockScreen(vm: VaultViewModel, ui: VaultUi, busy: Boolean, onQuick: () -> Unit) {
    var pass by remember { mutableStateOf("") }
    var asked by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(ui.quickUnlock) {
        if (ui.quickUnlock && !asked) { asked = true; onQuick() }
    }
    Calm {
        Badge()
        Title(stringResource(R.string.vault_unlock_title))
        Body(stringResource(R.string.vault_unlock_sub))
        if (ui.hint.isNotBlank()) Body(stringResource(R.string.vault_hint_shown, ui.hint))
        PassField(pass, { pass = it }, R.string.vault_passphrase)
        Button(
            onClick = { vm.unlock(pass.toCharArray()); pass = "" },
            enabled = pass.isNotEmpty() && !busy,
            colors = accentButton(),
            modifier = Modifier.fillMaxWidth(),
        ) { Text(stringResource(R.string.vault_unlock)) }
        if (ui.quickUnlock) OutlinedButton(onClick = onQuick, enabled = !busy, modifier = Modifier.fillMaxWidth()) {
            Text(stringResource(R.string.vault_unlock_bio), color = Jarvis.Text)
        }
    }
}

// ---- items -------------------------------------------------------------------------------------

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ItemsScreen(vm: VaultViewModel, ui: VaultUi) {
    val ctx = LocalContext.current
    var adding by remember { mutableStateOf(false) }
    var noteOpen by remember { mutableStateOf(false) }
    var selected by remember { mutableStateOf<VaultEntry?>(null) }
    var photo by remember { mutableStateOf<File?>(null) }
    val busy = ui.busy != null

    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris -> if (uris.isNotEmpty()) vm.addUris(uris) }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val f = photo
        photo = null
        if (f != null) { if (ok) vm.addPhoto(f) else VaultFiles.wipe(f) }
    }

    Box(Modifier.fillMaxSize()) {
        if (ui.items.isEmpty()) EmptyState()
        else LazyColumn(
            Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 96.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(ui.items, key = { it.id }) { e -> ItemRow(e) { selected = e } }
            item { Text(stringResource(R.string.vault_footer), Modifier.padding(top = 8.dp), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted) }
        }
        ExtendedFloatingActionButton(
            onClick = { if (!busy) adding = true },
            icon = { Icon(Icons.Default.Add, null) },
            text = { Text(stringResource(R.string.vault_add)) },
            containerColor = Jarvis.Accent,
            contentColor = Jarvis.OnAccent,
            modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp),
        )
    }

    if (adding) {
        val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
        ModalBottomSheet(onDismissRequest = { adding = false }, sheetState = sheet, containerColor = Jarvis.Panel, contentColor = Jarvis.Text) {
            Column(Modifier.fillMaxWidth().padding(bottom = 24.dp)) {
                SheetTitle(stringResource(R.string.vault_add_sheet))
                SheetRow("📁", R.string.vault_add_file, R.string.vault_add_file_sub) { adding = false; pick.launch(arrayOf("*/*")) }
                SheetRow("📷", R.string.vault_add_photo, R.string.vault_add_photo_sub) {
                    adding = false
                    val f = VaultFiles.newPhoto(ctx)
                    photo = f
                    camera.launch(FileProvider.getUriForFile(ctx, ctx.packageName + ".files", f))
                }
                SheetRow("📝", R.string.vault_add_note, R.string.vault_add_note_sub) { adding = false; noteOpen = true }
            }
        }
    }
    selected?.let { e -> ItemSheet(e, vm, busy) { selected = null } }
    if (noteOpen) NoteDialog(onDismiss = { noteOpen = false }) { t, body, hidden -> noteOpen = false; vm.addNote(t, body, hidden) }
}

@Composable
private fun entryName(e: VaultEntry) = e.name ?: stringResource(R.string.vault_hidden_item)

@Composable
private fun ItemRow(e: VaultEntry, onClick: () -> Unit) {
    VaultCard(Modifier.fillMaxWidth(), padding = 12.dp, onClick = onClick) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(40.dp).background(Jarvis.SurfaceStrong, CircleShape), contentAlignment = Alignment.Center) {
                Text(VaultLook.glyph(e.mime), fontSize = 18.sp)
            }
            Spacer(Modifier.size(12.dp))
            Column(Modifier.weight(1f)) {
                Text(entryName(e), color = Jarvis.Text, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(stringResource(R.string.vault_item_meta, VaultLook.size(e.size), VaultLook.day(e.createdAt)), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                if (e.hidden && e.name != null) Text(stringResource(R.string.vault_hidden_tag), color = Jarvis.Accent, style = MaterialTheme.typography.labelSmall)
            }
        }
    }
}

@Composable
private fun EmptyState() {
    Calm {
        Badge()
        Title(stringResource(R.string.vault_empty_title))
        Body(stringResource(R.string.vault_empty_body))
        VaultCard(Modifier.fillMaxWidth()) {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Way("💬", R.string.vault_way_chat)
                Way("📎", R.string.vault_way_attach)
                Way("↗", R.string.vault_way_share)
            }
        }
        Body(stringResource(R.string.vault_way_add))
        Spacer(Modifier.height(72.dp))
    }
}

@Composable
private fun Way(glyph: String, text: Int) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(glyph, Modifier.widthIn(min = 28.dp), fontSize = 18.sp, color = Jarvis.Accent)
        Text(stringResource(text), color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable
private fun SheetTitle(text: String) =
    Text(text, Modifier.padding(horizontal = 20.dp, vertical = 8.dp), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)

@Composable
private fun SheetRow(glyph: String, title: Int, sub: Int? = null, color: Color = Jarvis.Text, enabled: Boolean = true, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable(enabled = enabled, onClick = onClick).padding(horizontal = 20.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(glyph, Modifier.widthIn(min = 36.dp), fontSize = 20.sp)
        Column(Modifier.weight(1f)) {
            Text(stringResource(title), color = if (enabled) color else Jarvis.TextMuted, style = MaterialTheme.typography.bodyLarge)
            sub?.let { Text(stringResource(it), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) }
        }
    }
}

/** One item: view, save a copy, rename, hide / show the name, delete. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ItemSheet(e: VaultEntry, vm: VaultViewModel, busy: Boolean, onClose: () -> Unit) {
    var renaming by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf(false) }
    val save = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument(e.mime)) { uri -> if (uri != null) vm.saveCopy(e, uri) }
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val name = entryName(e)
    ModalBottomSheet(onDismissRequest = onClose, sheetState = sheet, containerColor = Jarvis.Panel, contentColor = Jarvis.Text) {
        Column(Modifier.fillMaxWidth().padding(bottom = 24.dp)) {
            Row(Modifier.padding(horizontal = 20.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(VaultLook.glyph(e.mime), Modifier.widthIn(min = 36.dp), fontSize = 24.sp)
                Column(Modifier.weight(1f)) {
                    Text(name, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Text(stringResource(R.string.vault_item_meta, VaultLook.size(e.size), VaultLook.day(e.createdAt)), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                    if (e.hidden) Text(stringResource(R.string.vault_hidden_tag), style = MaterialTheme.typography.labelSmall, color = Jarvis.Accent)
                }
            }
            HorizontalDivider(color = Jarvis.BorderSoft)
            SheetRow("👁", R.string.vault_view, enabled = !busy) { onClose(); vm.open(e) }
            SheetRow("💾", R.string.vault_export, R.string.vault_export_note, enabled = !busy) { save.launch(e.name ?: "vault-item") }
            SheetRow("✏️", R.string.vault_rename, enabled = !busy && e.name != null) { renaming = true }
            SheetRow("🙈", if (e.hidden) R.string.vault_show_name else R.string.vault_hide_name, enabled = !busy && e.name != null) {
                onClose(); vm.rename(e, e.name.orEmpty(), !e.hidden)
            }
            SheetRow("🗑", R.string.vault_delete, color = Jarvis.Error, enabled = !busy) { deleting = true }
        }
    }
    if (renaming) RenameDialog(e, onDismiss = { renaming = false }) { n -> renaming = false; onClose(); vm.rename(e, n, e.hidden) }
    if (deleting) AlertDialog(
        onDismissRequest = { deleting = false },
        containerColor = Jarvis.Panel,
        title = { Text(stringResource(R.string.vault_delete_q, name), color = Jarvis.Text) },
        text = { Text(stringResource(R.string.vault_delete_body), color = Jarvis.TextMuted) },
        confirmButton = { TextButton(onClick = { deleting = false; onClose(); vm.delete(e) }) { Text(stringResource(R.string.vault_delete), color = Jarvis.Error) } },
        dismissButton = { TextButton(onClick = { deleting = false }) { Text(stringResource(R.string.cancel), color = Jarvis.Text) } },
    )
}

// ---- dialogs -----------------------------------------------------------------------------------

@Composable
private fun VaultDialog(title: Int, onDismiss: () -> Unit, confirm: @Composable () -> Unit, dismiss: (@Composable () -> Unit)? = null, body: @Composable () -> Unit) =
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = Jarvis.Panel,
        titleContentColor = Jarvis.Text,
        textContentColor = Jarvis.Text,
        title = { Text(stringResource(title)) },
        text = body,
        confirmButton = confirm,
        dismissButton = dismiss,
    )

@Composable
private fun AboutDialog(onDismiss: () -> Unit) = VaultDialog(
    R.string.vault_about, onDismiss,
    confirm = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.ok), color = Jarvis.Accent) } },
) {
    Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(stringResource(R.string.vault_setup_intro), color = Jarvis.Text)
        Text(stringResource(R.string.vault_setup_warning), color = Jarvis.Error)
        Text(stringResource(R.string.vault_setup_chat_note), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        Text(stringResource(R.string.vault_footer), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
    }
}

@Composable
private fun HideRow(hidden: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().toggleable(hidden, role = Role.Checkbox, onValueChange = onChange), verticalAlignment = Alignment.CenterVertically) {
        Checkbox(hidden, null, colors = CheckboxDefaults.colors(checkedColor = Jarvis.Accent, uncheckedColor = Jarvis.TextMuted, checkmarkColor = Jarvis.OnAccent))
        Spacer(Modifier.size(8.dp))
        Text(stringResource(R.string.vault_hide_name), color = Jarvis.Text)
    }
}

@Composable
private fun NoteDialog(onDismiss: () -> Unit, onSave: (String, String, Boolean) -> Unit) {
    var title by remember { mutableStateOf("") }
    var body by remember { mutableStateOf("") }
    var hidden by remember { mutableStateOf(false) }
    VaultDialog(
        R.string.vault_add_note, onDismiss,
        confirm = { TextButton(onClick = { onSave(title, body, hidden) }, enabled = body.isNotBlank()) { Text(stringResource(R.string.vault_save), color = if (body.isNotBlank()) Jarvis.Accent else Jarvis.TextMuted) } },
        dismiss = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel), color = Jarvis.Text) } },
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(title, { title = it }, label = { Text(stringResource(R.string.vault_name)) }, singleLine = true)
            OutlinedTextField(body, { body = it }, label = { Text(stringResource(R.string.vault_note_text)) }, minLines = 4, maxLines = 10)
            HideRow(hidden) { hidden = it }
        }
    }
}

@Composable
private fun RenameDialog(e: VaultEntry, onDismiss: () -> Unit, onSave: (String) -> Unit) {
    var name by remember { mutableStateOf(e.name.orEmpty()) }
    VaultDialog(
        R.string.vault_rename, onDismiss,
        confirm = { TextButton(onClick = { onSave(name) }, enabled = name.isNotBlank()) { Text(stringResource(R.string.vault_save), color = if (name.isNotBlank()) Jarvis.Accent else Jarvis.TextMuted) } },
        dismiss = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel), color = Jarvis.Text) } },
    ) {
        OutlinedTextField(name, { name = it }, label = { Text(stringResource(R.string.vault_name)) }, singleLine = true)
    }
}

@Composable
private fun ChangePassDialog(onDismiss: () -> Unit, onSave: (CharArray, CharArray, CharArray) -> Unit) {
    var old by remember { mutableStateOf("") }
    var new by remember { mutableStateOf("") }
    var confirm by remember { mutableStateOf("") }
    val ok = old.isNotEmpty() && new.isNotEmpty()
    VaultDialog(
        R.string.vault_change_pass, onDismiss,
        confirm = { TextButton(onClick = { onSave(old.toCharArray(), new.toCharArray(), confirm.toCharArray()) }, enabled = ok) { Text(stringResource(R.string.vault_save), color = if (ok) Jarvis.Accent else Jarvis.TextMuted) } },
        dismiss = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel), color = Jarvis.Text) } },
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(R.string.vault_change_body), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            PassField(old, { old = it }, R.string.vault_passphrase_old)
            PassField(new, { new = it }, R.string.vault_passphrase_new)
            PassField(confirm, { confirm = it }, R.string.vault_passphrase_again)
        }
    }
}

/** Decrypted view: text or image from memory; "Save a copy" writes through SAF (no temp file). */
@Composable
private fun ViewerDialog(v: VaultView, vm: VaultViewModel) {
    val ctx = LocalContext.current
    val save = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument(v.entry.mime)) { uri ->
        if (uri != null) runCatching { ctx.contentResolver.openOutputStream(uri)?.use { it.write(v.bytes) } }
            .onSuccess { Toast.makeText(ctx, ctx.getString(R.string.vault_exported), Toast.LENGTH_SHORT).show() }
    }
    Dialog(onDismissRequest = vm::closeView, properties = DialogProperties(usePlatformDefaultWidth = false, securePolicy = SecureFlagPolicy.SecureOn)) {
        Column(
            Modifier.fillMaxSize().background(Jarvis.Panel).safeDrawingPadding().padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("🔒 " + v.name, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text, modifier = Modifier.weight(1f))
                IconButton(onClick = vm::closeView) { Icon(Icons.Default.Close, stringResource(R.string.vault_close), tint = Jarvis.Text) }
            }
            Column(Modifier.weight(1f).verticalScroll(rememberScrollState())) {
                val mime = v.entry.mime
                when {
                    mime.startsWith("text/") || mime == "application/json" ->
                        SelectionContainer { Text(String(v.bytes, Charsets.UTF_8), fontFamily = FontFamily.Monospace, color = Jarvis.Text) }
                    mime.startsWith("image/") -> {
                        val bmp = remember(v) { BitmapFactory.decodeByteArray(v.bytes, 0, v.bytes.size) }
                        if (bmp != null) Image(bmp.asImageBitmap(), v.name, Modifier.fillMaxWidth()) else Text(stringResource(R.string.vault_no_preview), color = Jarvis.TextMuted)
                    }
                    else -> Text(stringResource(R.string.vault_no_preview), color = Jarvis.TextMuted)
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Button(onClick = { save.launch(v.name) }, colors = accentButton()) { Text(stringResource(R.string.vault_export)) }
                Spacer(Modifier.size(12.dp))
                Text(stringResource(R.string.vault_export_note), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            }
        }
    }
}
